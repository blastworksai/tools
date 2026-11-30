--!strict
-- Each window reads its local companion; source hosts collect without any block.
-- Unload releases this VM's lease; expiry covers unload/callback loss.
local companion = require("./companion")
local aggregate = require("./aggregate").new()
local view_layout = require("./view_layout")
local layouts = view_layout.new()
local refresh: any
local presentation = require("./presentation")
local setup_module = require("./setup")
local status_prefs = require("./status_preferences")
local status_settings = require("./status_settings")
local status_prompt = require("./status/status_prompt")
local BLOCK = "usage.accounts"
local DETAILS = "plugin.usage.details"
local DIAGNOSTICS = "plugin.usage.diagnostics"
local POLL_MS = 15000
local status_segments: { any } = {}
local problem: any = nil
local phase = "loading"
local timer: any = nil
local inflight = false
local ready = false
local window: string? = nil
local diagnostics_generation = 0
local unloaded = false
-- The status-bar choice (kv record, shared with the host half and other windows) and the
-- account ids behind the account segments as last drawn: a click resolves its slot here.
local kv_env = {
	get = function(key: string): any return tern.kv.get(key) end,
	set = function(key: string, value: any) tern.kv.set(key, value) end,
	exists = function(path: string): boolean return tern.fs.exists(path) end,
	data = tern.plugin.data,
}
-- Decided here, before any poll can create companion data, so fresh and retained installs differ.
local prefs: any = status_prefs.load(kv_env)
local rendered_ids: { string } = {}
local pushed: { [number]: string } = {}

local PROVIDER_LABELS: { [string]: string } = {
	claude = "Claude", openai = "OpenAI", kimi = "Kimi", muse = "Muse",
	antigravity = "Antigravity", grok = "Grok",
}
local SYNC_LABELS: { [string]: string } = {
	unpaired = "Unpaired", paired = "Paired", connected = "Connected", disconnected = "Disconnected", paused = "Paused",
}
local MEMBERSHIP_LABELS: { [string]: string } = { standalone = "Standalone", hub = "Hub", member = "Member" }

-- Only configured display names reach UI text. The routing keys stay in the
-- roster and preferences; sentinels such as paths or login strings get a fallback.
local function safe_name(value: any): string?
	if type(value) ~= "string" or #value > 96 or utf8.len(value) == nil
		or not value:find("%S") or value:find("[%c/@\\=:]") then return nil end
	if value:match("^sk%-") or value:match("^eyJ[%w_%-]+%.") or (value:match("^[%w_%-]+$") ~= nil and #value >= 32) then
		return nil
	end
	return value
end

local function display_model(model: any): any
	local safe = table.clone(model)
	safe.accounts = {}
	for index, row in presentation.ordered_accounts(model.accounts) do
		local account = table.clone(row)
		account.provider_label = safe_name(row.provider_label) or PROVIDER_LABELS[row.provider] or "Provider"
		account.account_label = safe_name(row.account_label) or "Account " .. tostring(index)
		if phase ~= "ready" then
			account.windows = {}
			for _, quota in row.windows do
				local retained = table.clone(quota)
				retained.freshness = "stale"
				table.insert(account.windows, retained)
			end
		end
		table.insert(safe.accounts, account)
	end
	safe.consumers = {}
	for index, row in model.consumers or {} do
		local consumer = table.clone(row)
		consumer.label = safe_name(row.label) or "OMP " .. tostring(index)
		table.insert(safe.consumers, consumer)
	end
	return safe
end

local function status_key(id: string): string
	return tern.sha256("usage-row:" .. id)
end

local function refresh_text(): string
	if refresh.problem ~= nil then return "Refresh unavailable. Try again." end
	return refresh:text()
end

-- True once a published snapshot carries SPAWN's roster. A successful display that arrives
-- before the host has published says nothing about which accounts exist.
local function roster_known(): boolean
	for _, published in aggregate.snapshots do
		if published.roster ~= nil then return true end
	end
	return false
end

-- Reads the shared record, and completes a pending migration once the roster has answered.
-- Not for formatters: it touches kv.
local function sync_prefs(model: any)
	prefs = status_prefs.load(kv_env)
	if not prefs.migration_complete and phase == "ready" and roster_known() then
		local ids: { string } = {}
		for _, account in presentation.ordered_accounts(model.accounts) do table.insert(ids, account.id) end
		local settled = status_prefs.complete_migration(prefs, ids)
		if status_prefs.save(kv_env, settled) then prefs = settled end
	end
end

local function render()
	if unloaded then return end
	local model = aggregate:project(math.floor(os.time() * 1000))
	local hold = setup_module.platform_hold()
	sync_prefs(model)
	-- Until the companion has answered, an empty model says nothing about SPAWN.
	local known = hold == nil and (#model.accounts > 0 or phase == "ready")
	status_segments, rendered_ids = presentation.segments(display_model(model), if known then prefs else nil)
	-- Every segment beyond the launcher, a platform hold and a missing setup included, is shown
	-- only when the owner turned the bar statistics on, so the default bar stays a lone
	-- launcher. Diagnostics and Setup always list the hold and the missing setup.
	if not prefs.enabled then
		-- launcher only
	elseif hold ~= nil then
		table.insert(status_segments, { text = "USAGE hold · " .. hold, icon = "gauge", tone = "warning", command = DIAGNOSTICS })
	elseif phase == "setup_required" then
		table.insert(status_segments, { text = "USAGE setup required", icon = "gauge", tone = "muted", command = DIAGNOSTICS })
	else
		if phase ~= "ready" then
			table.insert(status_segments, { text = if phase == "loading" then "USAGE loading" else "USAGE unavailable · last known",
				icon = "gauge", tone = "muted", command = DIAGNOSTICS })
		elseif aggregate.diagnostics ~= nil and (aggregate.diagnostics.stale_sources or 0) > 0 then
			table.insert(status_segments, { text = "USAGE partial · " .. tostring(aggregate.diagnostics.stale_sources) .. " sources not current",
				icon = "gauge", tone = "muted", command = DIAGNOSTICS })
		end
		if refresh ~= nil and (refresh.requesting or refresh.problem ~= nil or (refresh.progress and refresh.progress.state == "running")) then
			table.insert(status_segments, { text = refresh_text(), icon = "gauge", tone = "muted", command = DETAILS })
		end
	end
	tern.chrome.refresh()
end
refresh = require("./view_state").new(render)
local function set_problem(err: any?)
	problem = err
	local code = if err ~= nil then err.code else "companion_unavailable"
	phase = if code == "setup_required" or code == "python_required" or code == "migration_conflict" then "setup_required" else "unavailable"
end
local poll: (any?) -> ()
local details: (any?) -> ()

-- Sends the status-bar section's state to every open configuration block of this session
-- (`force` also re-sends an unchanged state, for a block that has just asked).
local function push_status(cx: any?, force: boolean?)
	if cx == nil or unloaded then return end
	local targets = {}
	for _, pane in cx.session:panes() do
		if pane.block == "usage.config" then table.insert(targets, pane.pane) end
	end
	if #targets == 0 then return end
	local projected = aggregate:project(math.floor(os.time() * 1000))
	local status = status_settings.snapshot(prefs, display_model(projected))
	for _, account in status.accounts do account.id = status_key(account.id) end
	for _, consumer in status.consumers do consumer.id = status_key(consumer.id) end
	local encoded = tern.json.encode(status)
	for _, id in targets do
		if force == true or pushed[id] ~= encoded then
			pushed[id] = encoded
			cx.session:event(id, { ev = "action", act = status_settings.ACTION, value = encoded })
		end
	end
end

-- A configuration block asked to change the status bar. The roster is read now, so a stale
-- checkbox for a removed or changed account is refused; nothing here reads a provider.
local function status_link(cx: any, request: any)
	if request.kind == "sync" then push_status(cx, true); return end
	local now = math.floor(os.time() * 1000)
	local model = aggregate:project(now)
	sync_prefs(model)
	if request.kind == "master" then
		local changed = status_prefs.with_enabled(prefs, request.on)
		if status_prefs.save(kv_env, changed) then
			prefs = changed
			cx:toast("success", if request.on then "USAGE status bar enabled" else "USAGE status bar disabled")
		else
			cx:toast("error", "Couldn’t save the USAGE status bar choice", "Try again.")
		end
	elseif not prefs.migration_complete then
		cx:toast("info", "USAGE is still loading accounts", "Your earlier status bar choice carries over once the account list arrives.")
	elseif not prefs.enabled then
		cx:toast("info", "Usage statistics are off", "Turn them on first; your selection is kept while they are off.")
	else
		local roster = status_prefs.roster_map(model.accounts)
		local id = request.id
		local target = "USAGE account"
		for _, account in display_model(model).accounts do
			if account.id == roster[id] or status_key(account.id) == id then
				id = account.id
				target = presentation.status_label(account)
				break
			end
		end
		local changed, why = status_prefs.with_selected(prefs, id, request.on, roster)
		if changed == nil then
			cx:toast("info", if why == "selection_full" then "Status bar selection is full" else "That account is no longer in SPAWN",
				if why == "selection_full" then "Untick another account first." else "The list below shows the current accounts.")
		elseif status_prefs.save(kv_env, changed) then
			prefs = changed
			cx:toast("success", if request.on then "Added " .. target .. " to the status bar" else "Removed " .. target .. " from the status bar")
		else
			cx:toast("error", "Couldn’t save the status bar choice for " .. target, "Try again.")
		end
	end
	render()
	push_status(cx, true)
end

-- A status-bar account segment: resolve its slot against the roster now, then show that account.
local function open_status_account(cx: any?, slot: number)
	if cx == nil then return end
	local id = rendered_ids[slot]
	local row = nil
	if id ~= nil then
		for _, candidate in aggregate:project(math.floor(os.time() * 1000)).accounts do
			if candidate.id == id then row = candidate; break end
		end
	end
	if row == nil then
		if id ~= nil then cx:toast("info", "That account is no longer in SPAWN", "USAGE shows the current accounts.") end
		details(cx)
		return
	end
	if not layouts:focus_account(cx, row.id) then details(cx) end
end
local setup = setup_module.new(function(cx) poll(cx) end, function(cx) layouts:config(cx) end)
local function schedule(delay: number)
	if timer ~= nil then timer:cancel() end
	if unloaded then return end
	timer = tern.timer(delay, function(cx)
		timer = nil
		poll(cx)
	end)
end
poll = function(cx: any?)
	if unloaded then return end
	if inflight then return end
	if cx == nil then schedule(250); return end
	if window == nil then
		window = cx:window_key()
		companion.set_client("window:" .. (window :: string), "window")
	end
	if timer ~= nil then timer:cancel(); timer = nil end
	inflight = true
	local function finished()
		if unloaded then return end
		inflight = false
		render()
		schedule(POLL_MS)
	end
	local function display()
		aggregate:refresh(function(ok, err, fresh)
			if unloaded then return end
			if ok then phase, problem = "ready", nil else set_problem(err) end
			finished()
			if ok then refresh:poll() end
			push_status(fresh, false)
		end)
	end
	if not ready then
		companion.ensure(function(value, err)
			if unloaded then return end
			if value == nil then set_problem(err); finished(); return end
			ready = true
			display()
		end)
	else
		companion.renew(function(value, err)
			if unloaded then return end
			if value == nil then ready = false; set_problem(err); finished(); return end
			display()
		end)
	end
end
details = function(cx: any?)
	if cx == nil then return end
	layouts:show(cx)
end
local function diagnostics(cx: any?)
	if cx == nil then return end
	diagnostics_generation += 1
	local request_generation = diagnostics_generation
	local function show(fresh: any, remote: any?, err: any?)
		if fresh == nil or request_generation ~= diagnostics_generation then return end
		local placed = false -- the Plugin segments widget (id "status") in the widget bar; an unreadable setting counts as off
		local read_ok, widgets = pcall(function() return fresh.settings:get("widgets") end)
		if read_ok and type(widgets) == "table" then
			for _, entry in widgets do
				if type(entry) == "table" and entry.id == "status" then placed = true end
			end
		end
		local hidden = not placed
		local items = {}
		for _, item in setup_module.diagnostic_items() do table.insert(items, item) end
		table.insert(items, { label = "Companion: " .. phase, detail = if problem ~= nil then "Open Setup to check the local companion."
			elseif setup_module.platform_hold() ~= nil then "Platform qualification is still required."
			else "Usage keeps the original measurement time." })
		table.insert(items, { label = refresh_text(), detail = "The companion runs headless usage reads." })
		table.insert(items, { label = if hidden then "Plugin segments off in the status bar" elseif prefs.enabled then "Usage statistics in status bar: on" else "Usage statistics in status bar: off",
			detail = "Choose which accounts show in USAGE Configuration. USAGE never adds Plugin segments to the status bar by itself; it asks once.", action = "status" })
		table.insert(items, { label = "Open USAGE Setup", detail = "Runtime, pairing, export and headless-read permission. Accounts come from SPAWN.", action = "setup" })
		if refresh.progress ~= nil then
			for _, failure in refresh.progress.failures or {} do
				if type(failure.code) == "string" then
					for _, item in setup_module.failure_diagnostics(nil, failure.code) do table.insert(items, item) end
				end
			end
		end
		if err ~= nil then table.insert(items, { label = "Local diagnostics unavailable", detail = "Try Diagnostics again or open Setup." }) end
		if type(remote) == "table" then
			local sync = remote.sync
			if type(sync) == "table" then
				table.insert(items, { label = "Sync: " .. (SYNC_LABELS[sync.state] or "Unavailable"),
					detail = if sync.error ~= nil then "The last sync reported an issue." else nil })
			end
			table.insert(items, { label = "Membership: " .. (MEMBERSHIP_LABELS[remote.role] or "Unavailable") })
			if remote.peer_listener_error ~= nil then
				table.insert(items, { label = "Peer listener unavailable", detail = "Open Share in USAGE Setup or choose Standalone." })
			end
			if remote.last_error ~= nil then
				table.insert(items, { label = "Companion reported an issue", detail = "Open Setup for recovery options." })
			end
		end
		fresh:pick({ placeholder = "USAGE Diagnostics", icon = "gauge", items = items }):next(function(item, _error, latest)
			if request_generation ~= diagnostics_generation or latest == nil or item == nil then return end
			if item.action == "setup" then setup:open(latest)
			elseif item.action == "status" then layouts:config(latest) end
		end)
	end
	companion.request("diagnostics", {}, function(remote, err, fresh)
		if request_generation ~= diagnostics_generation then return end
		show(fresh, remote, err)
	end)
end
tern.chrome.status(function(_pane: StatusPaneInfo) return status_segments end)
-- In a window attached to a remote host, that host is the source: its own USAGE block runs the
-- refresh (host.luau `refresh` action). Refresh never opens a pane for this.
local HOST_BLOCKS = { ["usage.accounts"] = true, ["usage.account"] = true, ["usage.config"] = true }
local function host_refresh(cx: any, host: string)
	local name = safe_name(host)
	local target = if name ~= nil then "host " .. name else "the attached host"
	for _, pane in cx.session:panes() do
		if HOST_BLOCKS[pane.block] then
			cx.session:event(pane.pane, { ev = "action", act = "refresh" })
			cx:toast("info", "Requested USAGE refresh on " .. target, "Follow progress in the USAGE pane.")
			return
		end
	end
	cx:toast("error", "Couldn’t refresh USAGE on " .. target, "Open USAGE Details, then Refresh.")
end

local function local_refresh()
	if unloaded then return end
	local previous = refresh.progress
	local previous_completed = if previous ~= nil then previous.last_completed_ms or 0 else 0
	local started = math.floor(os.time() * 1000)
	refresh:refresh(function(failure, fresh)
		if unloaded or fresh == nil then return end
		local receipt = refresh.progress
		if failure ~= nil then
			fresh:toast("error", "Couldn’t refresh USAGE on this host", "Try again or open USAGE Diagnostics.")
		elseif receipt == nil or receipt == previous then
			fresh:toast("info", "USAGE refresh outcome unknown on this host", "Check USAGE Details for progress.")
		elseif receipt.state == "running" then
			fresh:toast("info", "Requested USAGE refresh on this host", "Follow progress in USAGE Details.")
		elseif receipt.state == "idle" and type(receipt.last_completed_ms) == "number"
			and receipt.last_completed_ms > previous_completed
			and type(receipt.requested_at_ms) == "number" and receipt.requested_at_ms >= started
			and receipt.last_completed_ms >= receipt.requested_at_ms then
			if #(receipt.failures or {}) == 0 then
				fresh:toast("success", "Refreshed USAGE on this host")
			else
				fresh:toast("info", "USAGE refresh finished with issues on this host", "Open USAGE Details for the last readings.")
			end
		else
			fresh:toast("info", "USAGE refresh outcome unknown on this host", "Check USAGE Details for progress.")
		end
	end)
end

tern.command({ id = "refresh", title = "USAGE Refresh", icon = "gauge", group = "USAGE", run = function(cx)
	local host = setup_module.attached(cx)
	if host ~= nil then host_refresh(cx, host); return end
	local_refresh()
end })
tern.command({ id = "details", title = "USAGE Details", icon = "gauge", group = "USAGE", run = details })
-- Palette fallback for the status bar's account segments: one command per slot, listed only while its segment is drawn.
for slot = 1, presentation.MAX_ACCOUNT_SEGMENTS do
	tern.command({ id = "status_account_" .. tostring(slot), title = "USAGE Account " .. tostring(slot), icon = "gauge", group = "USAGE",
		available = function(_cx: any) return rendered_ids[slot] ~= nil end,
		run = function(cx) open_status_account(cx, slot) end })
end
tern.command({ id = "config", title = "USAGE Configuration", icon = "gauge", group = "USAGE", run = function(cx) layouts:config(cx) end })
local prompt_generation = 0
tern.route.link(function(link, cx)
	if link.url:sub(1, 8) ~= "usage://" then return nil end
	local origin = nil
	for _, pane in cx.session:panes() do if pane.pane == link.pane then origin = pane; break end end
	if origin == nil or (origin.block ~= BLOCK and origin.block ~= "usage.account" and origin.block ~= "usage.config") then
		return { handled = true }
	end
	local encoded = link.url:match("^usage://account/(.+)$")
	if encoded ~= nil then
		local account = view_layout.decode(encoded)
		if account ~= nil then layouts:account(cx, link.pane, account) end
	elseif link.url == "usage://config" then layouts:config(cx, link.pane)
	elseif origin.block == "usage.config" then
		local status = link.url:match("^usage://status/(.+)$")
		local change = if status ~= nil then status_settings.parse_link(status, view_layout.decode) else nil
		local mode = link.url:match("^usage://layout/(%a+)$")
		local interval = link.url:match("^usage://interval/(%d+)$")
		if status ~= nil then
			if change ~= nil then status_link(cx, change) end
		elseif link.url == "usage://config/close" then
			cx.layout:close(link.pane)
		elseif mode ~= nil then
			layouts:show(cx, mode, link.pane)
		elseif interval ~= nil then
			prompt_generation += 1
			cx.session:event(link.pane, { ev = "action", act = "interval", value = interval })
		elseif link.url == "usage://interval/custom" then
			prompt_generation += 1
			local request = prompt_generation
			cx:prompt({ placeholder = "Refresh interval: whole seconds, 60–86400", icon = "gauge" }):next(function(value, err, fresh)
				if request ~= prompt_generation or value == nil or fresh == nil then return end
				local present = false
				for _, pane in fresh.session:panes() do
					if pane.pane == link.pane and pane.block == "usage.config" then present = true; break end
				end
				if not present then return end
				local seconds = if value:match("^%d+$") then tonumber(value) else nil
				if err ~= nil or seconds == nil or seconds < 60 or seconds > 86400 then
					fresh.session:event(link.pane, { ev = "action", act = "config_error", value = "Enter whole seconds from 60 to 86400." })
					return
				end
				fresh.session:event(link.pane, { ev = "action", act = "interval", value = tostring(seconds) })
			end)
		end
	end
	return { handled = true }
end)
tern.command({ id = "diagnostics", title = "USAGE Diagnostics", icon = "gauge", group = "USAGE", run = diagnostics })
tern.command({ id = "setup", title = "USAGE Setup", icon = "gauge", group = "USAGE", run = function(cx) setup:open(cx) end })
tern.command({ id = "status_settings", title = "USAGE Status Bar Settings", icon = "gauge", group = "USAGE", run = function(cx) layouts:config(cx) end })
local function unload(_cx: any)
	unloaded = true
	diagnostics_generation += 1
	prompt_generation += 1
	if timer ~= nil then timer:cancel(); timer = nil end
	companion.unload()
end
-- First start path: the shared prompt asks once per install whether to turn on the status bar.
tern.on("window_start", function(cx)
	status_prompt.ensure(cx, "usage")
	poll(cx)
end)
render()
schedule(0)

require("./updater/window").register({ name = "USAGE", dir = "USAGE", title_prefix = "USAGE " })

companion.on_unload(unload)

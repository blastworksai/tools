-- Run in Tern: assert(loadstring(tern.fs.read(TEST_PATH)))(PLUGIN_DIR)
local root = ...
assert(type(root) == "string", "pass the plugin directory")
local modules, environment = {}, getfenv()
local module_runtime = tern
local function load(name)
	name = name:gsub("^%./", "")
	if modules[name] ~= nil then return modules[name] end
	local chunk = assert(loadstring(tern.fs.read(root .. "/" .. name .. ".luau"), name))
	setfenv(chunk, setmetatable({ require = load, tern = module_runtime }, { __index = environment }))
	modules[name] = chunk()
	return modules[name]
end
local presentation, snapshot = load("presentation"), load("snapshot")
local checks = 0
local function check(condition, message) assert(condition, message); checks += 1 end
local now = math.floor(os.time() * 1000)
local function window(key, used, pool)
	return { key = key, pool = pool or "default", used = used, remaining = 100 - used,
		observed_at_ms = now, resets_at_ms = now + 120000 }
end
local function reading(id, provider, windows)
	return { id = id, account_id = id, account_label = "Synthetic " .. id,
		provider = provider, provider_label = provider, source_label = "Synthetic desktop",
		usage_source = "Synthetic desktop", last_reading_at_ms = now, windows = windows }
end
local function configure(raw)
	local entries = tern.json.array()
	for _, item in raw.readings do
		if item.account_id ~= nil then
			table.insert(entries, { id = item.id, provider = item.provider, provider_label = item.provider_label,
				account_label = item.account_label, canonical_ids = tern.json.array(), reading_ids = { item.id } })
		end
	end
	raw.roster = { version = 1, scopes = { { id = "host:" .. raw.publisher, revision = "fixture",
		updated_at_ms = now, accounts = entries, consumers = tern.json.array() } } }
	return raw
end
local raw = { version = 3, publisher = "synthetic-publisher", as_of_ms = now, readings = {
	reading("muse", "muse", { window("window", 100) }),
	reading("claude", "claude", { window("five_hour", 12), window("seven_day", 72),
		window("seven_day", 19, "sonnet"), window("seven_day", 51, "opus") }),
	reading("openai", "openai", { window("seven_day", 0) }),
	reading("kimi", "kimi", tern.json.array()),
	reading("antigravity", "antigravity", { window("window", 83, "gemini"), window("window", 21, "claude_gpt") }),
} }
local source = assert(snapshot.decode(configure(raw)))
local model = snapshot.project({ [source.publisher] = source }, now)
local ordered = presentation.ordered_accounts(model.accounts)
local function everyone(accounts)
	local ids = {}
	for _, account in presentation.ordered_accounts(accounts) do table.insert(ids, account.id) end
	return { enabled = true, selected = ids }
end
local on = everyone(model.accounts)
local segments, segment_ids = presentation.segments(model, on)
local summary = presentation.summary(model)
check(summary.total_count == 5 and summary.current_count == 4
	and summary.header == "5 accounts · 4 current · 0 last-known · 1 unavailable",
	"configured counts distinguish numeric availability, including genuine zero")
check(#ordered == 5 and #segments == #ordered + 1 and #segment_ids == #ordered and summary.visible_count == nil and summary.overflow_count == nil,
	"the launcher plus one segment per selected account; no automatic overflow count")
check(segments[1].text == "USAGE" and segments[1].icon == "gauge" and segments[1].command == "plugin.usage.details",
	"the first segment is the fixed USAGE launcher")
check(segments[2].text == "claude: Synthetic claude  ◕ 72%" and segments[2].icon == "provider-anthropic",
	"an account segment reads Provider: Label, two spaces, ring and percentage, with the provider icon")
check(ordered[1].provider == "claude" and ordered[2].provider == "openai" and ordered[5].provider == "antigravity",
	"status uses the established provider ordering")
check(presentation.account_projection(ordered[1]).used == 72, "weekly default quota wins over the five-hour fallback")
check(presentation.account_projection(ordered[5]).used == 21, "multiple named pools use the reducer's deterministic first fallback")
local reversed = table.clone(ordered[5])
reversed.windows = { ordered[5].windows[2], ordered[5].windows[1] }
check(presentation.account_window(reversed).pool == presentation.account_window(ordered[5]).pool,
	"window selection does not depend on incoming pool order")
check(presentation.ring(nil) ~= presentation.ring(0) and presentation.ring(0) ~= presentation.ring(1)
	and presentation.ring(99) ~= presentation.ring(100), "missing, zero, positive and full quota have distinct glyphs")
check(presentation.account_projection(ordered[2]).used == 0 and presentation.account_projection(ordered[3]).used == nil
	and segments[3].text ~= segments[4].text and segments[4].text == "kimi: Synthetic kimi  —", "missing quota never appears as zero")
check(segments[2].tone == "warn" and segments[3].tone == "ok" and segments[4].tone == "muted"
	and presentation.account_projection(ordered[4]).tone == "error", "only supported status tones are emitted")
check(presentation.heat(0, "fresh") == "usage-heat-0" and presentation.heat(54, "fresh") == "usage-heat-50"
	and presentation.heat(55, "fresh") == "usage-heat-60" and presentation.heat(100, "fresh") == "usage-heat-100",
	"current usage maps onto the green-to-red gradient in 10% steps")
check(presentation.heat(nil, "fresh") == nil and presentation.heat(80, "stale") == nil and presentation.heat(80, "reset_passed") == nil
	and presentation.heat(80, "last_known") == nil, "missing and non-current usage is never coloured as live")
local stale = snapshot.project({ [source.publisher] = source }, now + 900001)
check(presentation.account_projection(stale.accounts[1]).state == "stale"
	and presentation.segments(stale, everyone(stale.accounts))[2].tone == "muted"
	and presentation.segments(stale, everyone(stale.accounts))[2].text:find("last-known", 1, true) ~= nil,
	"stale numeric observations are not current usage")
local expired = table.clone(ordered[1])
expired.windows = { window("weekly", 100) }
expired.windows[1].resets_at_ms = now - 1
local expired_value = presentation.account_projection(expired, now)
check(expired_value.state == "reset_passed" and expired_value.used == 100 and expired_value.tone == "muted" and expired_value.heat == nil
	and expired_value.text ~= presentation.account_projection(ordered[4]).text, "past reset preserves last known usage without presenting it as current")
check(select(2, expired_value.text:gsub("Reset passed", "")) == 1 and presentation.compact_countdown(expired_value, now) == nil,
	"an expired compact row states the passed reset exactly once")
local missing = table.clone(ordered[3])
missing.windows = { { key = "weekly", pool = "default", observed_at_ms = now, unavailable_reason = "not_yet_measured" } }
check(presentation.account_window(missing) == missing.windows[1] and presentation.account_projection(missing).used == nil,
	"unmeasured selected windows remain identifiable without inventing a quota")
local muse_waiting = table.clone(missing)
muse_waiting.provider = "muse"
local muse_known = table.clone(ordered[4])
muse_known.windows = { window("window", 0) }
muse_known.windows[1].freshness = "stale"
local availability = presentation.summary({ accounts = { muse_waiting, muse_known } }, now)
check(availability.current_count == 0 and availability.header == "2 accounts · 0 current · 1 last-known · 1 unavailable",
	"absent and retained measurements cannot count as current")
muse_known.windows[1].freshness = "fresh"
muse_known.windows[1].unavailable_reason = "not_yet_measured"
check(presentation.account_projection(muse_known, now).state == "last_known"
	and presentation.account_projection(muse_known, now).tone == "muted",
	"unavailable Muse refresh preserves a number as last-known even before its age threshold")
local retained = table.clone(ordered[1])
retained.windows = { window("weekly", 8) }
retained.windows[1].last_known_reason = "local_login_unavailable"
retained.windows[1].observed_at_ms = now - (26 * 3600 + 5 * 60) * 1000
local retained_value = presentation.account_projection(retained, now)
check(retained_value.state == "login" and retained_value.used == 8 and retained_value.heat == nil
	and retained.windows[1].observed_at_ms == now - (26 * 3600 + 5 * 60) * 1000,
	"failed headless refresh keeps a retained numeric observation without renewing its measurement time")
check(retained_value.text == "◔ 8% used · signed out · 1d 2h old" and retained_value.tone == "warn" and retained_value.style == "warning",
	"a failed login warns with its cause and age instead of reading as an ordinary last-known value")
retained.windows[1].last_known_reason = "web_login_expired"
retained.windows[1].freshness = "stale"
check(presentation.account_projection(retained, now).text == "◔ 8% used · login expired · 1d 2h old",
	"an expired login outranks age: waiting does not fix it")
local other_failure = table.clone(ordered[1])
other_failure.windows = { window("weekly", 35) }
other_failure.windows[1].last_known_reason = "server_sent_no_usage"
other_failure.windows[1].observed_at_ms = now - 5 * 60000
local other_value = presentation.account_projection(other_failure, now)
check(other_value.state == "last_known" and other_value.tone == "muted" and other_value.style == "muted"
	and other_value.text == "◔ 35% used last-known · 5m old" and presentation.login_problem(other_failure.windows[1]) == nil,
	"a non-login failure stays an ordinary muted last-known value with its age")
local failed_raw = { version = 3, publisher = "failed-publisher", as_of_ms = now, readings = {
	reading("grok-old", "grok", { window("window", 35) }) } }
failed_raw.readings[1].windows[1].resets_at_ms = now + 3600000
failed_raw.readings[1].windows[1].last_known_reason = "server_sent_no_usage"
local failed_source = assert(snapshot.decode(configure(failed_raw)))
local aged = presentation.account_projection(snapshot.project({ [failed_source.publisher] = failed_source }, now + 900001).accounts[1], now + 900001)
check(aged.state == "stale" and aged.text == "◔ 35% used last-known · stale · 15m old",
	"an old last-known value is stale whatever kept it")
local shuffled = table.clone(model)
shuffled.accounts = {}
for index = #ordered, 1, -1 do table.insert(shuffled.accounts, ordered[index]) end
check(tern.json.encode((presentation.segments(shuffled, on))) == tern.json.encode(segments),
	"account input order cannot alter status membership or order")
for count = 0, #ordered do
	local small = { accounts = {} }
	for index = 1, count do table.insert(small.accounts, ordered[index]) end
	local small_summary = presentation.summary(small)
	check(small_summary.total_count == count and #presentation.segments(small, everyone(small.accounts)) == (if count == 0 then 2 else count + 1),
		"empty roster adds only the SPAWN hint; otherwise launcher plus the selected accounts")
end
-- Selection invariants over every segment.
local off_segments = presentation.segments(model, { enabled = false, selected = on.selected })
check(#off_segments == 1 and off_segments[1].text == "USAGE", "master Off renders the launcher alone and keeps nothing else")
check(#(presentation.segments(model, nil)) == 1, "no preference record renders the launcher alone")
local partial = presentation.segments(model, { enabled = true, selected = { ordered[2].id, "gone-account", ordered[2].id } })
check(#partial == 2 and partial[2].text:find("openai: Synthetic openai", 1, true) == 1 and partial[2].text:find("○ 0%", 1, true) ~= nil,
	"only checked accounts render; an id no longer in the roster draws no fabricated row; a genuine zero keeps its zero")
local seen_commands = {}
for _, segment in segments do
	check(seen_commands[segment.command] == nil or segment == segments[1], "no two account segments share a command")
	seen_commands[segment.command] = true
end
check(segments[1].command ~= segments[2].command and segments[2].command == "plugin.usage.status_account_1" and segments[6].command == "plugin.usage.status_account_5",
	"account commands are deterministic slot numbers")
local renamed = table.clone(ordered[2])
renamed.account_label = "Renamed"
local after_rename = presentation.segments({ accounts = { renamed } }, { enabled = true, selected = { ordered[2].id } })
check(after_rename[2].text:find("openai: Renamed", 1, true) == 1, "a rename changes the text and keeps the selection (identity is the id)")
local aliased = table.clone(ordered[2])
aliased.id = "other-row-id"
aliased.also_configured = { { id = ordered[2].id, account_label = "Alias" } }
check(#presentation.segments({ accounts = { aliased } }, { enabled = true, selected = { ordered[2].id } }) == 2,
	"a selection saved under an id the row also answers to still renders it")
local conflicted = presentation.segments({ accounts = {}, roster_conflicts = { { scope_id = "x" } } }, on)
check(conflicted[2].tone == "warn" and conflicted[2].text == "Account list needs review" and #conflicted == 2,
	"an ambiguous roster shows its review segment, not the empty-roster hint")
local many = { accounts = {} }
local many_ids = {}
for index = 1, presentation.MAX_ACCOUNT_SEGMENTS + 5 do
	local extra = table.clone(ordered[1])
	extra.id, extra.account_label = "bulk-" .. string.format("%02d", index), "Bulk " .. index
	table.insert(many.accounts, extra)
	table.insert(many_ids, extra.id)
end
check(#presentation.segments(many, { enabled = true, selected = many_ids }) == presentation.MAX_ACCOUNT_SEGMENTS + 1,
	"account segments are bounded")
local last_known = table.clone(ordered[1])
last_known.windows = { window("weekly", 35) }
last_known.windows[1].last_known_reason = "server_sent_no_usage"
local last_text = presentation.segments({ accounts = { last_known } }, { enabled = true, selected = { last_known.id } })[2]
check(last_text.text:find("last-known", 1, true) ~= nil and last_text.tone == "muted", "a last-known value is never drawn as current")
local mixed = table.clone(ordered[1])
mixed.windows = { window("five_hour", 12), window("seven_day", 72) }
mixed.windows[2].freshness = "stale"
check(presentation.account_projection(mixed).window.key == "seven_day"
	and presentation.account_projection(mixed).state == "stale",
	"a fresher alternate window never silently substitutes for the selected weekly allowance")
-- Compact quota selection prefers a measured weekly window of any pool, and the
-- countdown comes from that same window.
local function quota(key, used, pool, resets_at_ms)
	return { key = key, pool = pool, used = used, observed_at_ms = now, resets_at_ms = resets_at_ms }
end
local countdown_ms = (3 * 86400 + 9 * 3600 + 32 * 60 + 55) * 1000
local codex = reading("codex", "openai", { quota("five_hour", 40, "codex", now + 3600000), quota("seven_day", 8, "codex", now + countdown_ms) })
local codex_value = presentation.account_projection(codex, now)
check(codex_value.window.key == "seven_day" and codex_value.used == 8,
	"Codex's weekly window (pool codex) wins over its five-hour window")
check(codex_value.text .. " · " .. presentation.compact_countdown(codex_value, now) == "◔ 8% used · Resets in 03d 09:32:55",
	"compact row shows percentage and countdown of the same selected window")
local grok = reading("grok", "grok", { quota("monthly_code", 90, "grok", now + 60000), quota("seven_day", 30, "grok", now + 120000) })
check(presentation.account_projection(grok, now).window.key == "seven_day", "Grok's weekly window (pool grok) wins over other keys")
local weeklies = reading("weeklies", "antigravity", { quota("seven_day", 50, "gemini"), quota("seven_day", 10, "claude_gpt"), quota("seven_day", 20, "default"), quota("five_hour", 5, "default") })
check(presentation.account_projection(weeklies, now).used == 20, "among weekly windows the account-wide pool wins")
table.remove(weeklies.windows, 3)
local first = presentation.account_projection(weeklies, now).window
weeklies.windows = { weeklies.windows[3], weeklies.windows[2], weeklies.windows[1] }
check(first.pool == "claude_gpt" and presentation.account_projection(weeklies, now).window == first,
	"named weekly pools are chosen deterministically, independent of input order")
local unmeasured_weekly = reading("unmeasured", "claude", { quota("seven_day", nil, "default", now + countdown_ms), quota("five_hour", 12, "default", now + 61000) })
local unmeasured_value = presentation.account_projection(unmeasured_weekly, now)
check(unmeasured_value.window.key == "five_hour" and presentation.compact_countdown(unmeasured_value, now) == "Resets in 00d 00:01:01",
	"an unmeasured weekly never lends its reset to another window's percentage")
check(presentation.compact_countdown(presentation.account_projection(reading("no-reset", "kimi", { quota("seven_day", 12, "default") }), now), now) == nil,
	"an unknown reset produces no countdown")
check(presentation.countdown(now + 1, now) ~= "Reset passed" and presentation.countdown(now, now) == "Reset passed",
	"Reset passed appears exactly when the window state flips")
-- Real host blocks, reducer and UI builders; provider requests remain controlled.
local defs, events, timers, requests, log = {}, {}, {}, {}, {}
local live = { { pane = 21 }, { pane = 22 }, { pane = 23 } }
local renders, writes, acquisitions, flushes, source_changed = 0, 0, 0, 0, nil
local display_sources = { source }
local interval = 0
local status_value = { state = "idle", completed = 0, total = 5 }
local collector_health = nil
local display_error = nil
local releases, collector_stops = 0, 0
modules.companion = {
	unload = function() releases += 1 end,
	request = function(operation, payload, done)
		table.insert(log, operation)
		if operation == "usage_refresh" then
			acquisitions += 1
			table.insert(requests, done)
		elseif operation == "usage_status" then done(status_value)
		elseif operation == "usage_preferences" then
			if payload.refresh_interval_seconds ~= nil then interval = payload.refresh_interval_seconds end
			done({ refresh_interval_seconds = interval })
		elseif operation == "display" then
			if display_error ~= nil then done(nil, display_error, nil); return end
			local parts = tern.json.array()
			for _, value in display_sources do
				local data = tern.json.encode(value)
				table.insert(parts, { publisher = value.publisher, index = 0, count = 1, size = #data, data = data })
			end
			done({ revision = "synthetic-display", parts = parts, complete = true }, nil, nil)
		else error("unexpected operation " .. operation) end
	end,
}
modules.source_collect = {
	start = function(callback) source_changed = callback end,
	stop = function() collector_stops += 1 end,
	flush = function() flushes += 1 end,
	state = function() return collector_health end,
}
-- Capacity, carrier and updater behavior have separate qualification; this fixture owns presentation.
modules.capacity = { install = function() end }
modules["updater/host"] = { register = function() end }
modules["channel/channel"] = { open = function() return nil, { code = "fixture_carrier_unavailable" } end }
local host_events = { spawn = true, command_started = true, command_finished = true,
	cwd = true, title = true, pane_exited = true, unload = true }
local kv_store = {}
local runtime = {
	ui = tern.ui, json = tern.json, sha256 = tern.sha256,
	runtime = { os = "linux" },
	plugin = { data = "/fixture/usage" },
	pane = { list = function() return live end },
	-- Only the status-bar records (selection, shared prompt) may live in kv; layout and cadence stay out.
	kv = { get = function(key)
			if key == "usage_status_prefs" or key:find("^status_prompt%.") then return kv_store[key] end
			error("host must not read a duplicate layout/interval registry")
		end,
		set = function(key, value)
			if key == "usage_status_prefs" or key:find("^status_prompt%.") then kv_store[key] = value; return end
			writes += 1; error("host must not replace companion preferences")
		end },
	fs = { exists = function() return false end },
	now = function() return 0 end,
	block = { define = function(id, value) defs[id] = value end },
	on = function(name, callback)
		assert(host_events[name], "unknown host event " .. name)
		events[name] = callback
	end,
	timer = function(delay, callback)
		local timer = { delay = delay, callback = callback, active = true }
		function timer:cancel() self.active = false end
		table.insert(timers, timer)
		return timer
	end,
}
local function context(pane)
	return { pane = pane, render = function() renders += 1 end, save = function() end,
		toast = function() error("account detail must never be a toast") end }
end
local cx, detail_cx, config_cx = context(21), context(22), context(23)
module_runtime = runtime
local lifecycle = assert(loadstring(tern.fs.read(root .. "/companion.luau"), "companion lifecycle"))
setfenv(lifecycle, setmetatable({ tern = runtime }, { __index = environment }))
modules.companion.on_unload = lifecycle().on_unload
local chunk = assert(loadstring(tern.fs.read(root .. "/host.luau"), "host"))
setfenv(chunk, setmetatable({ tern = runtime, require = load }, { __index = environment }))
chunk()
local def, detail_def, config_def = defs.accounts, defs.account, defs.config
local state = def.init(cx, {}, nil)
local function has_span(value, text, tone)
	if type(value) ~= "table" then return false end
	if value.t == text and (tone == nil or value.s == tone) then return true end
	for _, child in value do if has_span(child, text, tone) then return true end end
	return false
end
local function count_roles(value, role)
	if type(value) ~= "table" then return 0 end
	local count = if value.role == role then 1 else 0
	for _, child in value do count += count_roles(child, role) end
	return count
end
local function find_span(value, pattern)
	if type(value) ~= "table" then return nil end
	if type(value.t) == "string" and value.t:find(pattern) then return value.t end
	for _, child in value do
		local found = find_span(child, pattern)
		if found ~= nil then return found end
	end
	return nil
end
local function active(delay)
	local result = {}
	for _, timer in timers do if timer.active and timer.delay == delay then table.insert(result, timer) end end
	return result
end
-- Fires the timers armed so far; callbacks may arm new ones for the next call.
local function fire(delay)
	for _, timer in active(delay) do timer.active = false; timer.callback(nil) end
end
local function operations_since(mark)
	local seen = {}
	for index = mark + 1, #log do seen[log[index]] = (seen[log[index]] or 0) + 1 end
	return seen
end
local function publish(values)
	display_sources = values
	source_changed()
end
local function table_node(value)
	if type(value) ~= "table" then return nil end
	if value.k == "table" and value.p.key == "usage-accounts" then return value end
	for _, child in value.c or {} do
		local found = table_node(child)
		if found ~= nil then return found end
	end
	return nil
end
local function table_text(value)
	return tern.json.encode(assert(table_node(value)))
end
local opened_account, opened_window = nil, nil
cx.open = function(_self, url, opts)
	opened_account, opened_window = url, if opts ~= nil then opts.window else nil
end
local table_cols = load("view_layout").ACCOUNT_TABLE_COLS
local full_cols = table_cols + 16 -- includes the longest synthetic provider and account name
cx.cols = full_cols
local accounts = def.view(state, cx).main
check(def.title(state) == "USAGE" and not has_span(accounts, "USAGE")
	and has_span(accounts, "Configure") and tern.json.encode(accounts):find('"Refresh"', 1, true) ~= nil,
	"Accounts keeps the pane title, Refresh and Configure without a repeated body heading")
local account_table = assert(table_node(accounts))
local encoded_table = tern.json.encode(account_table)
check(#account_table.p.rows == #ordered and count_roles(accounts, "usage-account-card") == 0
	and account_table.p.cols[1].head == "Account" and account_table.p.cols[2].head == "Quota" and account_table.p.cols[3].head == "State",
	"compact starts with one native row per account and waits for a selection")
check(encoded_table:find('"0% used"', 1, true) and encoded_table:find("Unmeasured", 1, true)
	and encoded_table:find("Fresh", 1, true), "the native rows distinguish a measured zero from an unmeasured account")
check(not encoded_table:find(ordered[1].id, 1, true) and encoded_table:find("Synthetic claude", 1, true),
	"native row ids are opaque and the visible account label is identifiable")
local first_row, second_row = account_table.p.rows[1].id, account_table.p.rows[2].id
def.event(state, { ev = "select", id = "main.usage-accounts", item = first_row }, cx)
local selected = def.view(state, cx).main
check(table_node(selected).p.selected == first_row and count_roles(selected, "usage-account-card") == 1
	and has_span(selected, "72% used"), "native select draws one detail with the selected quota")
def.event(state, { ev = "activate", id = "main.usage-accounts", item = second_row }, cx)
check(table_node(def.view(state, cx).main).p.selected == second_row, "native activation opens the exact row")
def.event(state, { ev = "select", id = "usage-accounts", item = "unknown" }, cx)
check(table_node(def.view(state, cx).main).p.selected == second_row, "stale row events keep the current selection")
def.event(state, { ev = "action", act = "open_account", value = second_row, window = "fixture-second-window" }, cx)
check(opened_account == "usage://account/" .. load("view_layout").encode(ordered[2].id)
	and opened_window == nil, "the detail pop-out uses the block event's sender rather than its window key")
check(#active(1000) == 1, "an open narrow block arms the one-second countdown render")
local renders_before, log_before = renders, #log
fire(1000)
check(renders > renders_before and #log == log_before and #active(1000) == 1,
	"countdown ticks re-render cached data without companion requests, then re-arm")
local detail_state = detail_def.init(detail_cx, { ordered[1].id }, nil)
local detail = detail_def.view(detail_state, detail_cx).main
check(count_roles(detail, "usage-account-card") == 1, "account detail renders one card, not the entire inventory")
check(has_span(detail, "12% used") and has_span(detail, "72% used"), "detail preserves every actual quota pool/window")
check(has_span(detail, "7 days · Sonnet") and has_span(detail, "19% used")
	and has_span(detail, "7 days · Opus") and has_span(detail, "51% used"), "Claude's weekly model pools have distinct headings")
local saved_detail = detail_def.save(detail_state)
detail_state = detail_def.init(detail_cx, {}, saved_detail)
check(detail_state.account == ordered[1].id, "detail identity survives saved-block restoration")
state = def.init(cx, { "wide" }, nil)
cx.cols = 150
check(state.mode == "narrow" and table_node(def.view(state, cx).main) ~= nil, "an old Wide argument uses the standard account view")
def.event(state, { ev = "select", id = "main.usage-accounts", item = first_row }, cx)
local saved = def.save(state)
state = def.init(cx, {}, saved)
check(saved.mode == "wide" and state.mode == "narrow" and table_node(def.view(state, cx).main).p.selected == first_row,
	"saved Wide and selection survive reload while rendering the standard view")
cx.cols = 24
def.resize(state, 24, 40, cx)
local compact = def.view(state, cx).main
local compact_text = tern.json.encode(compact)
check(table_node(compact) == nil and count_roles(compact, "usage-compact-account") == #ordered
	and compact_text:find("Synthetic claude", 1, true) and compact_text:find("0% used", 1, true)
	and compact_text:find("Unmeasured", 1, true) and compact_text:find("Fresh", 1, true),
	"unusually narrow panes keep all three account facts and distinguish measured zero")
check(state.selected == first_row and count_roles(compact, "usage-account-card") == 1
	and has_span(compact, "7 days · Sonnet") and find_span(compact, "^Resets") ~= nil,
	"the selected detail and period/reset data survive in the compact view")
def.event(state, { ev = "action", act = "select_account", value = second_row }, cx)
check(state.selected == second_row, "the native compact account button selects its exact account")
def.event(state, { ev = "action", act = "open_account", value = second_row }, cx)
check(opened_account == "usage://account/" .. load("view_layout").encode(ordered[2].id),
	"the selected compact account opens the same pop-out")
cx.cols = full_cols
def.resize(state, full_cols, 40, cx)
check(table_node(def.view(state, cx).main).p.selected == second_row, "returning to table width keeps the selected account")
check(def.key(state, { name = "escape" }, cx) and count_roles(def.view(state, cx).main, "usage-account-card") == 0,
	"Escape returns to the account table")
check(def.key(state, { name = "enter" }, cx) and table_node(def.view(state, cx).main).p.selected == first_row,
	"Enter opens the first account from the table")
local config = config_def.init(config_cx, {}, nil)
local config_node = config_def.view(config, config_cx).main
local config_text = tern.json.encode(config_node)
local response_key = load("host_setup").NODE
local direct_response = false
for _, child in config_node.c do
	if child.p and child.p.key == response_key then direct_response = child.p.hidden == true end
end
check(direct_response, "the hidden Setup response has a stable key directly under the main native surface")
check(config_text:find("usage://layout/narrow", 1, true) and config_text:find("usage://layout/bottom", 1, true)
	and not config_text:find("usage://layout/wide", 1, true), "Configuration offers Accounts and Bottom")
config_def.event(config, { ev = "action", act = "interval", value = "300" }, config_cx)
check(interval == 300 and writes == 0, "configuration persists cadence only through companion operation")
config_def.event(config, { ev = "action", act = "interval", value = "59" }, config_cx)
check(interval == 300, "invalid interval cannot reach companion persistence")
-- Status-bar section of the configuration block: a view of what the window pushed, nothing more.
check(kv_store.usage_status_prefs ~= nil and kv_store.usage_status_prefs.enabled == false and kv_store.usage_status_prefs.migration_complete == true
	and #kv_store.usage_status_prefs.selected == 0, "host start on a fresh install records master Off with no selection, once")
local opened = {}
config_cx.open = function(_self, url) table.insert(opened, url) end
check(has_span(config_def.view(config, config_cx).main, "Loading status bar settings…"), "before the window answers the block says it is loading")
local function pushed(value)
	config_def.event(config, { ev = "action", act = "status_state", value = tern.json.encode(value) }, config_cx)
	return tern.json.encode(config_def.view(config, config_cx).main)
end
local settings_view = pushed({ version = 1, enabled = false, pending = false,
	accounts = { { id = "acct-1", label = "claude: One", selected = true, full = false }, { id = "acct-2", label = "openai: Two", selected = false, full = false } },
	consumers = { { id = "omp-1", label = "OMP: Orchestrator" } } })
check(settings_view:find("Show usage statistics in status bar?", 1, true) and settings_view:find("Per-Agent Status Bar selection:", 1, true)
	and settings_view:find("Don’t overcrowd your status bar.", 1, true), "settings show the master label, heading and the exact warning")
check(settings_view:find("claude: One", 1, true) and settings_view:find("openai: Two", 1, true), "every current account has a row")
check(settings_view:find("No independent usage allowance", 1, true) and settings_view:find("OMP: Orchestrator", 1, true), "an OMP record is listed with its reason")
local function disabled_count(text) return select(2, text:gsub('"disabled":true', "")) end
check(disabled_count(settings_view) == 3, "master Off greys every account row and OMP stays disabled")
local on_view = pushed({ version = 1, enabled = true, pending = false,
	accounts = { { id = "acct-1", label = "claude: One", selected = true, full = false }, { id = "acct-2", label = "openai: Two", selected = false, full = false } },
	consumers = { { id = "omp-1", label = "OMP: Orchestrator" } } })
check(disabled_count(on_view) == 1, "master On enables the account rows; only OMP stays disabled")
check(pushed({ version = 1, enabled = true, pending = false, accounts = { { id = "a", label = "x", selected = false, full = true } }, consumers = {} })
	:find("Selection full", 1, true) ~= nil, "a full selection disables unticked rows with its reason")
local before_bad = tern.json.encode(config_def.view(config, config_cx).main)
config_def.event(config, { ev = "action", act = "status_state", value = "{not json" }, config_cx)
config_def.event(config, { ev = "action", act = "status_state", value = tern.json.encode({ version = 1, enabled = "yes", pending = false, accounts = {}, consumers = {} }) }, config_cx)
check(tern.json.encode(config_def.view(config, config_cx).main) == before_bad, "a malformed push cannot change what the block shows")
config_def.event(config, { ev = "change", name = "status_master", checked = true }, config_cx)
config_def.event(config, { ev = "change", name = "status_account", value = "acct/1", checked = false }, config_cx)
config_def.event(config, { ev = "change", name = "status_omp", value = "omp-1", checked = true }, config_cx)
check(#opened == 2 and opened[1] == "usage://status/master/on" and opened[2] == "usage://status/account/acct%2F1/off",
	"a status checkbox asks the window through a link; an OMP control never does")
check(interval == 300 and writes == 0, "status changes never touch cadence or kv from the block")
collector_health = { code = "source_publication_failed" }
check(has_span(config_def.view(config, config_cx).main, "Source collection: could not publish refresh results; last readings retained.", "error"),
	"configuration shows collector health")
collector_health = nil
def.event(state, { ev = "action", act = "refresh" }, cx)
def.event(state, { ev = "action", act = "refresh" }, cx)
check(acquisitions == 1, "rapid host Refresh clicks share one outstanding acquisition request")
status_value = { state = "running", completed = 1, total = 5 }
requests[1]({ state = "running", completed = 0, total = 5 })
local mark = #log
fire(1000)
local polled = operations_since(mark)
check(polled.usage_status == 1 and polled.display == nil and polled.usage_preferences == nil,
	"a running refresh polls only its status each second")
mark = #log
status_value = { state = "idle", completed = 5, total = 5, last_completed_ms = now,
	failures = { { account = "claude", code = "source_timeout" }, { account = "private-unmatched", code = "source_timeout" } } }
fire(1000)
polled = operations_since(mark)
check(flushes == 1 and polled.display == 1, "refresh completion flushes the collector and reads the display once")
local refresh_view = config_def.view(config, config_cx).main
check(has_span(refresh_view, "claude · Synthetic claude · usage read timed out")
	and has_span(refresh_view, "Source account · usage read timed out"), "refresh failures resolve a bare ID to its known label and withhold unmatched IDs")
local crowded = { version = 3, publisher = "crowded", as_of_ms = now, readings = {} }
for index = 1, 11 do
	local quota = window("weekly", if index == 1 then 0 else index)
	if index == 2 then
		quota.used, quota.remaining = nil, nil
		quota.unavailable_reason = "source_metadata_disabled"
	elseif index == 3 then
		quota.observed_at_ms = now - 16 * 60 * 1000
	end
	table.insert(crowded.readings, reading("known-" .. tostring(index), "openai", { quota }))
end
configure(crowded)
crowded.roster.scopes[1].consumers = {
	{ id = "omp-unlinked", label = "OMP unlinked", reading_ids = tern.json.array() },
}
local crowded_source = assert(snapshot.decode(crowded))
publish({ crowded_source })
state = def.init(cx, { "wide" }, nil)
cx.cols = table_cols
local crowded_table = def.view(state, cx).main
local crowded_text = table_text(crowded_table)
check(#table_node(crowded_table).p.rows == 11 and crowded_text:find("0% used", 1, true)
	and crowded_text:find("Unavailable", 1, true), "the standard account table keeps all eleven rows, including zero and unavailable")
cx.cols = 24
local crowded_compact = def.view(state, cx).main
crowded_text = tern.json.encode(crowded_compact)
check(count_roles(crowded_compact, "usage-compact-account") == 11 and crowded_text:find("0% used", 1, true)
	and crowded_text:find("Unavailable", 1, true), "the compact account view keeps all eleven rows, including zero and unavailable")
cx.cols = table_cols
state = def.init(cx, { "bottom" }, nil)
local bottom = def.view(state, cx).main
local bottom_text = tern.json.encode(bottom)
check(def.title(state) == "USAGE" and not has_span(bottom, "USAGE")
	and has_span(bottom, "Configure") and bottom_text:find('"Refresh"', 1, true) ~= nil,
	"Bottom keeps the pane title, Refresh and Configure without a repeated body heading")
check(find_span(bottom, "11 accounts · 9 current · 1 last%-known · 1 unavailable · OMP uses underlying subscriptions$") ~= nil,
	"bottom toolbar reports the full current/last-known/unavailable counts")
check(count_roles(bottom, "usage-compact-account") == 11,
	"short Bottom view keeps all eleven accounts accessible")
check(has_span(bottom, "0%", "mono") and has_span(bottom, "3%", "mono") and has_span(bottom, "—", "muted")
	and bottom_text:find('"Fresh"', 1, true) and bottom_text:find('"Stale"', 1, true) and bottom_text:find('"Unavailable"', 1, true),
	"Bottom shows only compact values with visible states for fresh, stale and unavailable quota")
check(find_span(bottom, "Resets") == nil and find_span(bottom, " old$") == nil and find_span(bottom, "%% used$") == nil,
	"Bottom omits inline reset time, reading age and the used suffix")
local bottom_account = presentation.ordered_accounts(snapshot.project({ crowded = crowded_source }, now).accounts)[11]
local bottom_key = tern.sha256("usage-row:" .. bottom_account.id)
def.event(state, { ev = "action", act = "open_account", value = bottom_key }, cx)
check(opened_account == "usage://account/" .. load("view_layout").encode(bottom_account.id),
	"the last Bottom account still opens its PIP through the existing route")
local bottom_detail = detail_def.view(detail_def.init(detail_cx, { bottom_account.id }, nil), detail_cx).main
check(find_span(bottom_detail, "^Resets:") ~= nil and find_span(bottom_detail, "^Observed ") ~= nil,
	"the Bottom account pop-out keeps the reset and observation time")
state = def.init(cx, { "wide" }, nil)
publish({ { version = 2, publisher = "invalid" } })
check(#table_node(def.view(state, cx).main).p.rows == 11, "invalid aggregate retains complete prior inventory")
display_error = { code = "companion_unavailable", message = "/private/provider/error-sentinel" }
source_changed()
local retained_table = table_text(def.view(state, cx).main)
check(retained_table:find("Stale", 1, true) and retained_table:find("11% used", 1, true)
	and not retained_table:find("Fresh", 1, true)
	and not tern.json.encode(def.view(state, cx).main):find("error-sentinel", 1, true),
	"failed display read marks retained readings stale and keeps the raw error private")
display_error = nil
local waiting = configure({ version = 3, publisher = "waiting", as_of_ms = now,
	readings = { reading("waiting", "muse", {}) } })
publish({ waiting })
check(#table_node(def.view(state, cx).main).p.rows == 1
	and not table_text(def.view(state, cx).main):find("Stale", 1, true), "complete publication removes withdrawn accounts and clears transport staleness")
check(count_roles(detail_def.view(detail_state, detail_cx).main, "usage-account-card") == 0,
	"open detail cannot keep displaying a removed identity")
-- A PIP for a definition merged into another host scope's row (same login).
local function login_reading(id, used)
	local value = reading(id, "claude", { window("seven_day", used) })
	value.account_id, value.canonical_id = "claude:merged", "claude:merged"
	return value
end
local function host_scope(id, definition, reading_id)
	return { id = id, revision = "fixture", updated_at_ms = now, consumers = tern.json.array(), accounts = {
		{ id = definition, provider = "claude", provider_label = "Claude", account_label = "Configured " .. definition,
			canonical_ids = tern.json.array(), reading_ids = { reading_id } } } }
end
local merged = assert(snapshot.decode({ version = 3, publisher = "merged", as_of_ms = now,
	readings = { login_reading("merged-a", 30), login_reading("merged-b", 40) },
	roster = { version = 1, scopes = { host_scope("host:a", "desktop", "merged-a"), host_scope("host:b", "laptop", "merged-b") } } }))
local merged_row = snapshot.project({ merged = merged }, now).accounts[1]
local merged_id = merged_row.also_configured[1].id
check(type(merged_id) == "string" and merged_id ~= merged_row.id, "the merged definition keeps its own row id")
publish({ merged })
local merged_state = detail_def.init(detail_cx, { merged_id }, nil)
check(count_roles(detail_def.view(merged_state, detail_cx).main, "usage-account-card") == 1
	and detail_def.title(merged_state) == "USAGE · Claude · Configured laptop",
	"a PIP for a definition merged into another scope's row still shows that account")
local unsafe = reading("private-id", "openai", { window("seven_day", 0) })
unsafe.account_label, unsafe.provider_label = "/private/account-sentinel", "owner@example.test"
local unsafe_source = assert(snapshot.decode(configure({ version = 3, publisher = "private-host", as_of_ms = now, readings = { unsafe } })))
publish({ unsafe_source })
local safe_table = table_text(def.view(state, cx).main)
check(safe_table:find("OpenAI", 1, true) and safe_table:find("Account", 1, true)
	and not safe_table:find("account-sentinel", 1, true) and not safe_table:find("owner@example.test", 1, true),
	"table provides identifiable safe fallbacks for private labels and keeps raw identifiers out")
publish({ configure({ version = 3, publisher = "empty", as_of_ms = now, readings = {} }) })
local narrow_state = def.init(cx, {}, nil)
check(has_span(def.view(narrow_state, cx).main, presentation.EMPTY_TEXT), "an answered empty roster asks for SPAWN accounts")
display_error = { code = "companion_unavailable", message = "The local USAGE companion is unavailable." }
collector_health = { code = "companion_unavailable" }
source_changed()
local unavailable = def.view(narrow_state, cx).main
check(not has_span(unavailable, presentation.EMPTY_TEXT) and has_span(unavailable, "USAGE display unavailable.", "error")
	and find_span(unavailable, "^Source collection") == nil,
	"an unavailable companion is reported once and is not blamed on the SPAWN roster")
display_error, collector_health = nil, nil
local before = renders
live = {}
events.pane_exited({ pane = 21 })
events.pane_exited({ pane = 22 })
events.pane_exited({ pane = 23 })
publish({ source })
check(renders == before, "closed blocks receive no late source completion renders")
check(#active(1000) == 0 and #active(15000) == 0, "with no USAGE block open the host neither polls nor ticks")
live = { { pane = 21 } }
def.init(cx, {}, nil)
local logged = #log
events.unload(cx)
source_changed()
check(releases == 1 and collector_stops == 1 and #log == logged,
	"host unload releases its client, stops collection and rejects late source-driven requests")
check(#active(1000) == 0 and #active(15000) == 0, "host unload cancels its render and polling timers")
return "PASS presentation: " .. checks .. " checks"

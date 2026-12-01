--!strict
-- USAGE blocks, rendered by the host from its own authenticated companion.
local ui = tern.ui
local aggregate = require("./aggregate").new()
local companion = require("./companion")
local collector = require("./source_collect")
local host_setup = require("./host_setup")
local presentation = require("./presentation")
local view_layout = require("./view_layout")
local status_prefs = require("./status_preferences")
local status_settings = require("./status_settings")
local refresh: any
local channel_status: any = { state = "starting" }
type UsageWindow = any
type Account = any

local POLL_MS = 15000
-- While a refresh runs only its status is polled. Display data changes only
-- when the collector publishes, a refresh completes, or the idle poll runs.
local STATUS_MS = 1000
local RENDER_MS = 1000
local ACCOUNT_TABLE = "usage-accounts"
-- Measured against the 68-cell table with a mixed roster and stale quota ages.
-- Budget extra cells for longer labels so Tern does not hide a fact to fit them.
local TABLE_LABEL_BYTES = 28
local TABLE_QUOTA_BYTES = 23
local BUTTON_MIN = { h = "2lines" }
local ACCOUNT_COLUMNS: { Col } = {
	{ id = "account", head = "Account", grow = 1, priority = 3 },
	{ id = "quota", head = "Quota", priority = 2 },
	{ id = "freshness", head = "State", priority = 2 },
}

type BlockState = {
	kind: string,
	mode: string,
	legacy_wide: boolean?,
	account: string?,
	selected: string?,
	problem: string?,
	-- Config blocks only: host-run Setup for attached windows.
	setup: any?,
	-- Config blocks only: the window's last pushed status-bar state (status_settings.decode).
	status: any?,
}

local blocks: { [number]: { cx: BlockCx, state: BlockState } } = {}
local model: any? = nil
local problem: string? = nil
local loading = true
-- True while the latest display read succeeded: only then is an empty model an empty SPAWN roster.
local answered = false
local expiry_at_ms: number? = nil
local poll_timer: TimerHandle? = nil
local render_timer: TimerHandle? = nil
local poll_generation = 0
local render_generation = 0
local unloaded = false

local WINDOW_LABELS: { [string]: string } = {
	five_hour = "5 hours",
	seven_day = "7 days",
	window = "Window",
	subscription = "Subscription",
	monthly_code = "Monthly code",
}

local REASONS: { [string]: string } = {
	not_reported = "not reported",
	unparsed = "could not parse",
	unavailable = "unavailable",
	server_sent_no_usage = "provider sent no usage",
	source_unreachable = "source unreachable",
	not_yet_measured = "not measured yet",
	reset_passed = "reset passed",
	stale = "stale reading",
	web_login_expired = "provider login expired; open the provider's CLI once to renew it",
	local_login_unavailable = "usage credentials unavailable on source",
	source_metadata_disabled = "headless usage reads are off (USAGE Setup)",
	vendor_usage_unavailable = "provider usage endpoint unavailable",
	source_timeout = "usage read timed out",
	source_usage_unavailable = "usage source could not read this account",
	source_context_ambiguous = "account context could not be verified",
	source_profile_invalid = "account profile invalid",
	source_profile_unavailable = "account profile unavailable or signed out",
	source_remote = "runs on another machine over SSH; USAGE reads it only on that machine",
	api_key_login = "signed in with an API key; no subscription quota",
	web_login_forbidden = "provider refused usage access; sign in again with the provider's CLI",
	access_token_stale = "login valid; usage updates when the provider's CLI saves a fresh token",
}

local function platform_hold_node(): Node?
	local os = tern.runtime.os
	if os == "linux" then return nil end
	local children: { Node } = {}
	if os == "macos" or os == "windows" then
		local name = if os == "macos" then "macOS" else "Windows"
		table.insert(children, ui.text(ui.span("USAGE platform hold · " .. name .. " is not qualified", "error")))
		table.insert(children, ui.text(ui.span("Readings are withheld rather than presented as current or healthy. Catalog ready is catalog-only, not support evidence; real runtime and provider acceptance is still required.", "warning")))
		if os == "macos" then
			table.insert(children, ui.text("Claude: open Claude Code once as this OS user with the SPAWN-selected config directory. Unlock or sign in through macOS Keychain yourself; USAGE never unlocks it or changes its ACL."))
			table.insert(children, ui.text("Provider CLI: install and sign in as this OS user. GUI lookup includes /opt/homebrew/bin and /usr/local/bin; an absolute executable path in SPAWN avoids PATH ambiguity."))
			table.insert(children, ui.text("CA certificates: if python.org Python reports a TLS certificate failure, run Install Certificates.command in /Applications/Python 3.x, then retry. Never disable TLS verification."))
		else
			table.insert(children, ui.text("Provider CLI: install and sign in as this OS user. Prefer a native .exe or an absolute SPAWN executable path; GUI lookup also checks the resolved per-user npm directory before .cmd/.bat adapters."))
			table.insert(children, ui.text("Private-data ACL: the current OS user must own plugin-data/usage, with only that user's FullControl allow rules, no deny/other-user access and no reparse points. Repair ownership/ACLs without granting broad access, then retry Setup."))
			table.insert(children, ui.text("ACL/performance: repeated Setup or Display timeouts remain a hold. Real Windows ACL latency against the 30-second request deadline is still unqualified; do not weaken permission checks to make it pass."))
		end
	else
		table.insert(children, ui.text(ui.span("USAGE unsupported route · " .. tostring(os), "error")))
		table.insert(children, ui.text(ui.span("The USAGE companion is not supported here, and no reading is presented as healthy. Use a qualified Linux desktop source; iOS and Tern's web client cannot run the companion.", "warning")))
	end
	table.insert(children, ui.text(ui.span("Open USAGE Setup or USAGE Diagnostics from the command palette for setup guidance.", "muted")))
	return ui.node("col", { role = "usage-platform-hold", gap = "sm" }, children)
end

-- collector.state() codes: why the latest source publication did not land.
local COLLECTOR: { [string]: string } = {
	companion_unavailable = "local companion unavailable",
	host_lease_unavailable = "could not register with the local companion",
	source_usage_unavailable = "could not read refresh results",
	source_snapshot_rejected = "refresh results were rejected",
	source_publication_failed = "could not publish refresh results",
}

local USAGE_SOURCES: { [string]: string } = {
	headless = "headless read",
	["last-good"] = "last good read",
	SPAWN = "defined in SPAWN, not measured",
}

-- Drops blocks whose panes are gone; true while any USAGE block is open.
local function prune(): boolean
	local live: { [number]: boolean } = {}
	for _, pane in tern.pane.list() do
		live[pane.pane] = true
	end
	for pane in blocks do
		if not live[pane] then blocks[pane] = nil end
	end
	return next(blocks) ~= nil
end

local function cancel_poll()
	poll_generation += 1
	if poll_timer ~= nil then
		(poll_timer :: TimerHandle):cancel()
		poll_timer = nil
	end
end

local function cancel_render()
	render_generation += 1
	if render_timer ~= nil then
		(render_timer :: TimerHandle):cancel()
		render_timer = nil
	end
end

local function render_all()
	prune()
	for _, block in blocks do
		block.cx:render()
	end
end

local function wall_now(): number
	return math.floor(os.time() * 1000)
end

local function percent_text(value: number): string
	return tostring(math.floor(value + 0.5)) .. "%"
end

local function reason_text(code: string): string
	return REASONS[code] or "usage read unavailable"
end

-- A failed login warns; every other unavailable/last-known cause stays muted.
local function reason_span(code: string, prefix: string?): any
	return ui.span((prefix or "") .. reason_text(code), if presentation.LOGIN_REASONS[code] ~= nil then "warning" else "muted")
end

local PROVIDER_LABELS: { [string]: string } = {
	claude = "Claude", openai = "OpenAI", kimi = "Kimi", muse = "Muse",
	antigravity = "Antigravity", grok = "Grok",
}
local POOL_LABELS: { [string]: string } = {
	claude_gpt = "GPT / Claude", gemini = "Gemini", codex = "Codex", grok = "Grok",
	sonnet = "Sonnet", opus = "Opus",
}

local function safe_label(value: any): string?
	if type(value) ~= "string" or #value > 96 or utf8.len(value) == nil
		or not value:find("%S") or value:find("[%c/@\\=:]") then return nil end
	if value:match("^sk%-") or value:match("^eyJ[%w_%-]+%.") or (value:match("^[%w_%-]+$") ~= nil and #value >= 32) then
		return nil
	end
	return value
end

local function provider_label(account: Account): string
	return safe_label(account.provider_label) or PROVIDER_LABELS[account.provider] or "Provider"
end

local function account_label(account: Account, name: string?, index: number?): string
	return provider_label(account) .. " · " .. (safe_label(name) or (if index == nil then "Account" else "Account " .. tostring(index)))
end

local function row_key(id: string): string
	return tern.sha256("usage-row:" .. id)
end

local function window_name(window: UsageWindow): string
	local label = WINDOW_LABELS[window.key] or "Allowance"
	if window.pool ~= "default" then
		label ..= " · " .. (POOL_LABELS[window.pool] or "Scoped allowance")
	end
	return label
end

local function refresh_text(): string
	if refresh.problem ~= nil then return "Refresh unavailable. Try again." end
	return refresh:text()
end

local function receipt_label(id: any): string
	if type(id) ~= "string" then return "Source" end
	-- Receipts name source definitions, whose projected keys include the
	-- scope length and scope. Only a unique match can name a safe label.
	local function matches(key: string): boolean
		if key == id then return true end
		local length = key:match("^spawn:(%d+):")
		if length == nil then return false end
		local delimiter = 8 + #length + (tonumber(length) :: number)
		return key:sub(delimiter, delimiter) == ":" and key:sub(delimiter + 1) == id
	end
	local match: string? = nil
	for index, account in presentation.ordered_accounts(if model ~= nil then model.accounts else {}) do
		if matches(account.id) then
			if match ~= nil then return "Source account" end
			match = account_label(account, account.account_label, index)
		end
		for _, alias in account.also_configured or {} do
			if matches(alias.id) then
				if match ~= nil then return "Source account" end
				match = account_label(account, alias.account_label, index)
			end
		end
	end
	return match or "Source account"
end

local function collector_text(): string?
	local health = collector.state()
	if health == nil then return nil end
	-- The display problem already says the companion is unavailable.
	if health.code == "companion_unavailable" and problem ~= nil then return nil end
	local retained = model ~= nil and #(model :: any).accounts > 0
	return "Source collection: " .. (COLLECTOR[health.code] or "could not update readings") .. (if retained then "; last readings retained." else ".")
end

local function append_problems(children: { Node })
	if problem ~= nil then table.insert(children, ui.text(ui.span(problem, "error"))) end
	local health = collector_text()
	if health ~= nil then table.insert(children, ui.text(ui.span(health, "error"))) end
	if model ~= nil and #(model.roster_conflicts or {}) > 0 then
		table.insert(children, ui.text(ui.span("Account list needs review. Conflicting saved lists are hidden.", "warning")))
	end
end

-- Text for a model without accounts: the roster is empty only if the companion said so.
local function no_accounts_text(): string?
	if model ~= nil and #(model.roster_conflicts or {}) > 0 then return nil end
	if answered then return presentation.EMPTY_TEXT end
	return if loading then "Loading usage…" else nil
end

-- A detail block may name a definition merged into this row because the same
-- login is configured in another SPAWN host scope; returns the label it names.
local function selected_label(account: Account, selected: string?): string?
	if selected == nil then return nil end
	if account.id == selected then return account.account_label end
	for _, other in account.also_configured or {} do
		if other.id == selected then return other.account_label end
	end
	return nil
end

local FRESHNESS = {
	fresh = { "Fresh", "success" },
	stale = { "Stale", "warning" },
	last_known = { "Stale", "warning" },
	reset_passed = { "Stale", "warning" },
	login = { "Stale", "warning" },
	failed = { "Failed", "error" },
	unmeasured = { "Unmeasured", "muted" },
	unavailable = { "Unavailable", "muted" },
}
local UNAVAILABLE = {
	unavailable = true, api_key_login = true, source_metadata_disabled = true,
	source_remote = true, vendor_usage_unavailable = true,
}

local function quota_state(window: UsageWindow?, now_ms: number): string
	local state = presentation.window_state(window, now_ms)
	if state ~= "unavailable" then
		return if problem ~= nil and state == "fresh" then "stale" else state
	end
	local reason = if window ~= nil then window.unavailable_reason else nil
	if reason == nil or reason == "not_reported" or reason == "not_yet_measured" or reason == "server_sent_no_usage" then
		return "unmeasured"
	end
	return if UNAVAILABLE[reason] then "unavailable" else "failed"
end

local function quota_text(window: UsageWindow?, state: string, now_ms: number): { Span }
	if window == nil or window.used == nil then return { ui.span("—", "muted") } end
	local age = if state ~= "fresh" and window.observed_at_ms > 0
		then " · " .. presentation.elapsed(now_ms - window.observed_at_ms) .. " old" else ""
	return {
		ui.span(percent_text(window.used) .. " used", "mono"),
		ui.span(age, "muted"),
	}
end

local function timezone_label(value: any): string?
	if value == "UTC" or value == "GMT" then return value end
	if type(value) ~= "string" or not value:match("^[%a_]+/[%a_%-]+/?[%a_%-]*$") then return nil end
	local region = value:match("^[%a_]+")
	if region == "Africa" or region == "America" or region == "Antarctica" or region == "Asia"
		or region == "Atlantic" or region == "Australia" or region == "Europe" or region == "Indian"
		or region == "Pacific" then return value end
	return nil
end

local function window_detail_node(window: UsageWindow, now_ms: number, selected: boolean, provider: string): Node
	local state = quota_state(window, now_ms)
	local freshness = FRESHNESS[state]
	local children: { Node } = {
		ui.node("row", { role = "usage-quota-heading" }, {
			ui.text(ui.span(window_name(window) .. (if selected then " · summary" else ""), "strong")),
			ui.text(quota_text(window, state, now_ms)),
			ui.badge(freshness[1], freshness[2]),
		}),
	}
	if window.used ~= nil then
		table.insert(children, ui.meter(window.used / 100, {}))
	elseif provider == "muse" then
		table.insert(children, ui.text(ui.span(presentation.MUSE_WAITING, "muted")))
	end
	if window.resets_at_ms ~= nil then
		local resets_at_ms = window.resets_at_ms :: number
		table.insert(children, ui.text(ui.span("Resets: " .. os.date("%A %d %b at %H:%M %Z", math.floor(resets_at_ms / 1000)), "muted")))
		table.insert(children, ui.text(ui.span(presentation.countdown(resets_at_ms, now_ms), "muted")))
	elseif window.reset_label ~= nil then
		local label = safe_label((window.reset_label:gsub("(%d):(%d)", "%1∶%2")))
		if label ~= nil then table.insert(children, ui.text(ui.span(label:gsub("∶", ":"), "muted"))) end
	end
	local observed = if window.observed_at_ms > 0 then "Observed " .. presentation.elapsed(now_ms - window.observed_at_ms) .. " ago" else "Not yet observed"
	local timezone = if window.reset_calendar ~= nil then timezone_label(window.reset_calendar.timezone) else nil
	if timezone ~= nil then observed ..= " · Source timezone: " .. timezone end
	table.insert(children, ui.text(ui.span(observed, "muted")))
	local reason = window.unavailable_reason or window.last_known_reason
	if reason ~= nil then
		table.insert(children, ui.text(reason_span(reason, nil)))
	end
	return ui.node("col", { role = "usage-quota", gap = "xs" }, children)
end

local function account_detail(account: Account, now_ms: number, label: string, key: string?): Node
	local summary = presentation.account_window(account)
	local details: { Node } = {}
	local source = USAGE_SOURCES[account.usage_source]
	if source ~= nil then table.insert(details, ui.text(ui.span("Source: " .. source, "muted"))) end
	local aliases: { string } = {}
	for _, other in account.also_configured or {} do
		local alias = safe_label(other.account_label)
		if alias ~= nil then table.insert(aliases, alias) end
	end
	if #aliases > 0 then
		table.insert(details, ui.text(ui.span("Also configured as: " .. table.concat(aliases, ", "), "muted")))
	end
	if account.credit_balance ~= nil then
		table.insert(details, ui.text(ui.span("Last reported balance: " .. tostring(account.credit_balance) .. " credits remaining", "muted")))
	end
	for _, window in account.windows do
		table.insert(details, window_detail_node(window, now_ms, window == summary, account.provider))
	end
	if key ~= nil then
		table.insert(details, ui.node("row", { wrap = true, gap = "sm" }, {
			ui.button("Open account pop-out", { variant = "quiet", min = BUTTON_MIN, actions = { click = "open_account=" .. key } }),
			ui.button("Back", { variant = "quiet", min = BUTTON_MIN, actions = { click = "close_account" } }),
		}))
	end
	return ui.card(label, details, { role = "usage-account-card", key = "usage-detail",
		icon = presentation.icons[account.provider] or "gauge" })
end

local function controls(): Node
	return ui.node("row", { role = "usage-controls" }, {
		ui.text(ui.span("USAGE", "strong")),
		ui.button("Refresh", { min = BUTTON_MIN, busy = refresh.requesting, actions = { click = "refresh" }, title = "Request fresh headless provider reads" }),
		ui.text(ui.link("Configure", "usage://config")),
	})
end

local function summary_text(summary: any): string
	if problem == nil then return summary.header end
	local measured = 0
	for _, account in summary.accounts do
		local window = presentation.account_window(account)
		if window ~= nil and window.used ~= nil then measured += 1 end
	end
	return tostring(summary.total_count) .. " accounts · 0 current · " .. tostring(measured)
		.. " last-known · " .. tostring(summary.total_count - measured) .. " unavailable"
end

local function bottom_view(): Node
	local children: { Node } = { controls() }
	if model ~= nil then
		local now_ms = wall_now()
		local summary = presentation.summary(model, now_ms)
		local progress = if refresh.requesting or refresh.problem ~= nil or (refresh.progress ~= nil and refresh.progress.state == "running")
			then refresh_text() .. " · " else ""
		children[1] = ui.node("row", { role = "usage-bottom-toolbar" }, {
			controls(),
			ui.text(ui.span(progress .. summary_text(summary) .. " · OMP uses underlying subscriptions", "muted")),
		})
		local rows: { Node } = {}
		for index, account in summary.accounts do
			local window = presentation.account_window(account)
			local state = quota_state(window, now_ms)
			local badge = FRESHNESS[state]
			local key = row_key(account.id)
			local text = quota_text(window, state, now_ms)
			local countdown = if window ~= nil and window.used ~= nil and window.resets_at_ms ~= nil and state ~= "reset_passed"
				then presentation.countdown(window.resets_at_ms, now_ms, true) else nil
			if countdown ~= nil then table.insert(text, ui.span(" · " .. countdown, "muted")) end
			table.insert(rows, ui.node("row", { key = key, role = "usage-compact-account", gap = "xs" }, {
				ui.button(account_label(account, account.account_label, index), {
					variant = "quiet", size = "sm", min = BUTTON_MIN, icon = presentation.icons[account.provider] or "gauge",
					actions = { click = "open_account=" .. key },
				}),
				ui.text(text),
				ui.badge(badge[1], badge[2]),
			}))
		end
		table.insert(children, ui.node("row", { role = "usage-compact-list", gap = "xs" }, rows))
	end
	if model == nil or #model.accounts == 0 then
		local empty = no_accounts_text()
		if empty ~= nil then table.insert(children, ui.text(ui.span(empty, "muted"))) end
	end
	append_problems(children)
	return ui.node("col", { role = "usage-bottom-root", gap = "xs" }, children)
end

local function compact_account(row: any, selected: boolean): Node
	return ui.node("col", { key = row.id, role = "usage-compact-account", gap = "xs" }, {
		ui.button(row.cells.account.text, {
			variant = "quiet", size = "sm", min = BUTTON_MIN, icon = row.cells.account.icon,
			on = selected, actions = { click = "select_account=" .. row.id },
		}),
		ui.node("row", { wrap = true, gap = "sm" }, {
			ui.text(row.cells.quota.text),
			ui.badge(row.cells.freshness.badge.text, row.cells.freshness.badge.tone),
		}),
	})
end

local function accounts_view(state: BlockState, cols: number?): Node
	local children: { Node } = { controls(), ui.text(ui.span(refresh_text(), "muted")) }
	local now_ms = wall_now()
	local rows = {}
	local detail: Node? = nil
	local label_bytes, quota_bytes = TABLE_LABEL_BYTES, TABLE_QUOTA_BYTES
	local summary = if model ~= nil then presentation.summary(model, now_ms) else nil
	if summary ~= nil and #summary.accounts > 0 then
		table.insert(children, ui.text(ui.span(summary_text(summary), "muted")))
		for index, account in summary.accounts do
			local window = presentation.account_window(account)
			local quota_status = quota_state(window, now_ms)
			local freshness = FRESHNESS[quota_status]
			local key = row_key(account.id)
			local label = account_label(account, account.account_label, index)
			local quota = quota_text(window, quota_status, now_ms)
			local text_bytes = 0
			for _, span in quota do text_bytes += #span.t end
			label_bytes = math.max(label_bytes, #label)
			quota_bytes = math.max(quota_bytes, text_bytes)
			table.insert(rows, { id = key, cells = {
				account = { text = label, icon = presentation.icons[account.provider] or "gauge" },
				quota = { text = quota },
				freshness = { badge = { text = freshness[1], tone = freshness[2] } },
			} })
			if state.selected == key then detail = account_detail(account, now_ms, label, key) end
		end
	end
	append_problems(children)
	if #rows > 0 then
		local table_cols = view_layout.ACCOUNT_TABLE_COLS
			+ (label_bytes - TABLE_LABEL_BYTES) + (quota_bytes - TABLE_QUOTA_BYTES)
		if cols == nil or cols >= table_cols then
			table.insert(children, ui.node("table", {
				key = ACCOUNT_TABLE, role = "usage-account-table", cols = ACCOUNT_COLUMNS, rows = rows,
				selectable = true, selected = if detail ~= nil then state.selected else nil,
			}))
			if detail ~= nil then table.insert(children, detail) end
		else
			for _, row in rows do
				local selected = state.selected == row.id
				table.insert(children, compact_account(row, selected))
				if selected and detail ~= nil then table.insert(children, detail) end
			end
		end
	else
		local empty = no_accounts_text()
		if empty ~= nil then table.insert(children, ui.text(ui.span(empty, "muted"))) end
		if loading and model == nil then
			table.insert(children, ui.node("skeleton", { key = ACCOUNT_TABLE, basis = 1, shape = "rows", rows = 4 }))
		end
	end
	if model ~= nil and #(model.consumers or {}) > 0 then
		local consumers: { Node } = {}
		for index, consumer in model.consumers do
			local label = safe_label(consumer.label) or "OMP " .. tostring(index)
			local accounts: { string } = {}
			for _, name in consumer.account_labels or {} do
				local safe_name = safe_label(name)
				if safe_name ~= nil then table.insert(accounts, safe_name) end
			end
			table.insert(consumers, ui.text(ui.span(label .. (if #accounts > 0 then " · " .. table.concat(accounts, ", ") else ""), "muted")))
		end
		table.insert(children, ui.section("OMP · uses underlying subscriptions", consumers))
	end
	return ui.node("col", { role = "usage-details-root", gap = "sm" }, children)
end

local function detail_view(selected: string?): Node
	local children: { Node } = {}
	append_problems(children)
	local found = false
	for index, account in presentation.ordered_accounts(if model ~= nil then model.accounts else {}) do
		local label = selected_label(account, selected)
		if label ~= nil then
			table.insert(children, account_detail(account, wall_now(), account_label(account, label, index), nil))
			found = true
			break
		end
	end
	if not found then
		if answered then
			table.insert(children, ui.text(if model ~= nil and #(model.roster_conflicts or {}) > 0 then
				"This account cannot be resolved while its saved lists conflict." else "This account is no longer defined in SPAWN."))
		elseif loading then
			table.insert(children, ui.text("Loading usage…"))
		end
	end
	return ui.node("col", { role = "usage-details-root", gap = "sm" }, children)
end

local function config_view(state: BlockState): Node
	local preferences = refresh.preferences
	local interval = if preferences ~= nil then preferences.refresh_interval_seconds else nil
	local children: { Node } = {
		ui.node("row", { role = "usage-config-heading" }, {
			ui.text(ui.span("USAGE Configuration", "strong")),
			ui.button("", { icon = "x", title = "Close configuration", aria = "Close configuration", min = BUTTON_MIN, actions = { click = "close_config" } }),
		}),
		ui.node("row", { role = "usage-config-options" }, { ui.text("Layout:"), ui.text(ui.link("Accounts", "usage://layout/narrow")), ui.text(ui.link("Bottom", "usage://layout/bottom")) }),
		ui.text(if refresh.saving then "Saving refresh interval…" elseif interval == nil then "Loading refresh interval…" elseif interval == 0 then "Refresh: Manual only" else "Refresh: every " .. tostring(interval) .. " seconds"),
		ui.node("row", { role = "usage-config-options" }, { ui.text(ui.link("Manual", "usage://interval/0")), ui.text(ui.link("1 min", "usage://interval/60")), ui.text(ui.link("5 min", "usage://interval/300")), ui.text(ui.link("15 min", "usage://interval/900")), ui.text(ui.link("Custom…", "usage://interval/custom")) }),
		ui.text(ui.span("Refresh schedule is shared with the source. Layout choice is saved here.", "muted")),
		ui.text(ui.span(refresh_text(), "muted")),
		ui.button("Refresh now", { min = BUTTON_MIN, busy = refresh.requesting, actions = { click = "refresh" } }),
	}
	if channel_status.state == "held" then
		table.insert(children, ui.text(ui.span("ORCH+ usage connection unavailable.", "warning")))
	end
	local hold = platform_hold_node()
	if hold ~= nil then table.insert(children, 2, hold) end
	if refresh.progress ~= nil then
		for _, failure in refresh.progress.failures or {} do
			table.insert(children, ui.text(ui.span(receipt_label(failure.account) .. " · " .. reason_text(failure.code), "muted")))
		end
	end
	append_problems(children)
	if refresh.preference_problem ~= nil then table.insert(children, ui.text(ui.span(if refresh.preference_problem == "Enter whole seconds from 60 to 86400, or choose Manual." then refresh.preference_problem else "Refresh schedule could not be saved or read. Try again.", "error"))) end
	if state.problem ~= nil then table.insert(children, ui.text(ui.span(state.problem, "error"))) end
	table.insert(children, status_settings.view(state.status))
	if state.setup ~= nil then
		table.insert(children, ui.text(ui.span("Host Setup: USAGE Setup in a window attached to this machine configures this machine's companion, after you confirm each change there.", "muted")))
		table.insert(children, host_setup.response_node(state.setup))
	end
	return ui.node("col", { role = "usage-config-root", gap = "sm" }, children)
end

local function main_view(state: BlockState, cols: number?): Node
	local hold = platform_hold_node()
	if hold ~= nil then return hold end
	if state.mode == "bottom" then return bottom_view() end
	if state.kind == "account" then return detail_view(state.account) end
	return accounts_view(state, cols)
end

local fetch: () -> ()

local function rebuild_snapshot()
	model = aggregate:project(wall_now())
	expiry_at_ms = (model :: any).freshness.next_change_at_ms
	render_all()
end

-- Every accounts/account block shows a countdown (compact rows for their
-- selected window, cards for each window) while any reset is still ahead.
local function countdown_needed(): boolean
	if model == nil then return false end
	local shown = false
	for _, block in blocks do
		if block.state.kind ~= "config" then shown = true; break end
	end
	if not shown then return false end
	local now_ms = wall_now()
	for _, account in (model :: any).accounts do
		for _, window in account.windows do
			if window.resets_at_ms ~= nil and window.resets_at_ms > now_ms then return true end
		end
	end
	return false
end

-- Ticks re-render the cached model only; countdowns never request providers.
local function arm_render()
	if render_timer ~= nil or not prune() or not countdown_needed() then return end
	local generation = render_generation
	render_timer = tern.timer(RENDER_MS, function(_cx: WindowCx?)
		if generation ~= render_generation then return end
		render_timer = nil
		if expiry_at_ms ~= nil and wall_now() >= (expiry_at_ms :: number) then rebuild_snapshot() else render_all() end
		arm_render()
	end)
end

-- Idle while no USAGE block is open: the collector publishes on its own and
-- source_updated reads the display again.
local function rearm_poll()
	cancel_poll()
	if not prune() then return end
	local running = refresh.requesting or (refresh.progress ~= nil and refresh.progress.state == "running")
	local generation = poll_generation
	poll_timer = tern.timer(if running then STATUS_MS else POLL_MS, function(_cx: WindowCx?)
		if generation ~= poll_generation then return end
		poll_timer = nil
		if running then refresh:poll() else fetch() end
	end)
end

local completed_at: number? = nil
refresh = require("./view_state").new(function()
	if unloaded then return end
	render_all()
	rearm_poll()
	if refresh.progress == nil then return end
	local completed = refresh.progress.last_completed_ms or 0
	if completed == completed_at then return end
	local first = completed_at == nil
	completed_at = completed
	-- A finished refresh changes what the source publishes and what a hub
	-- displays; the first status seen is only the baseline.
	if not first then
		collector.flush()
		fetch()
	end
end)

local function source_updated() fetch() end
fetch = function()
	if unloaded then return end
	if aggregate.busy then return end
	cancel_poll()
	loading = true
	refresh:poll()
	for _, block in blocks do
		if block.state.kind == "config" then refresh:read_preferences(); break end
	end
	aggregate:refresh(function(ok, _err)
		if unloaded then return end
		loading = false
		answered = ok
		problem = if ok then nil
			elseif #aggregate:project(wall_now()).accounts > 0 then "USAGE display unavailable. Last readings retained."
			else "USAGE display unavailable."
		if ok and aggregate.diagnostics ~= nil then
			if aggregate.diagnostics.role == "member" then collector.stop()
			elseif aggregate.diagnostics.role == "hub" or aggregate.diagnostics.role == "standalone" then
				collector.start(source_updated)
			end
		end
		rebuild_snapshot()
		rearm_poll()
		arm_render()
	end)
end

local function account_for_key(key: any): Account?
	if type(key) ~= "string" or #key ~= 64 then return nil end
	for _, account in if model ~= nil then model.accounts else {} do
		if row_key(account.id) == key then return account end
	end
	return nil
end

local function select_account(state: BlockState, key: string?, cx: BlockCx)
	if state.selected == key then return end
	state.selected = key
	cx:save()
	cx:render()
end

local function on_key(state: BlockState, key: Key, cx: BlockCx): boolean?
	if key.ctrl or key.alt or key.meta then return false end
	if key.name == "r" or key.text == "r" then refresh:refresh(); return true end
	if state.kind ~= "accounts" or state.mode == "bottom" or model == nil or tern.runtime.os ~= "linux" then return false end
	if key.name == "escape" and state.selected ~= nil then
		select_account(state, nil, cx)
		return true
	end
	if key.name ~= "enter" and key.name ~= "up" and key.name ~= "down" then return false end
	local ordered = presentation.ordered_accounts(model.accounts)
	if #ordered == 0 then return false end
	local index = 0
	for row, account in ordered do
		if row_key(account.id) == state.selected then index = row; break end
	end
	local offset = if key.name == "up" then -1 elseif key.name == "down" then 1 else 0
	local next_index = math.clamp(index + offset, 1, #ordered)
	select_account(state, row_key(ordered[next_index].id), cx)
	return true
end

local function on_event(event: UiEvent, state: BlockState, cx: BlockCx)
	if state.kind == "accounts" and tern.runtime.os == "linux" then
		local table_event = event.id == ACCOUNT_TABLE or event.id == "main." .. ACCOUNT_TABLE
		local row_event = (event.ev == "select" or event.ev == "activate") and table_event
		local compact_event = event.ev == "action" and event.act == "select_account"
		if state.mode ~= "bottom" and (row_event or compact_event) then
			local key = if row_event then event.item else event.value
			local account = account_for_key(key)
			if account ~= nil then select_account(state, key, cx) end
			return
		end
		if event.ev == "action" and event.act == "close_account" and state.mode ~= "bottom" then
			select_account(state, nil, cx)
			return
		end
		if event.ev == "action" and event.act == "open_account" then
			local account = account_for_key(event.value)
			if account ~= nil and (state.mode == "bottom" or state.selected == event.value) then
				-- In a block event, open targets the sender. A window key can address several clients.
				cx:open("usage://account/" .. view_layout.encode(account.id))
			end
			return
		end
	end
	if event.ev == "change" and state.kind == "config" then
		-- A status-bar control: the window owns the choice and revalidates it against its roster.
		local url = status_settings.link_for_event(event, view_layout.encode)
		if url ~= nil then cx:open(url) end
		return
	end
	if event.ev ~= "action" then return end
	if event.act == status_settings.ACTION and state.kind == "config" then
		local decoded = status_settings.decode(event.value)
		if decoded ~= nil then state.status = decoded end
		cx:render()
		return
	end
	if event.act == host_setup.ACTION then
		-- A completed host change is picked up by this host's collector and display at once.
		if state.setup ~= nil then host_setup.event(state.setup, event, cx, function() collector.flush(); fetch() end) end
		return
	end
	if event.act == "close_config" and state.kind == "config" then
		cx:open("usage://config/close")
		return
	end
	if event.act == "refresh" then refresh:refresh()
	elseif event.act == "interval" and type(event.value) == "string" then
		local seconds = tonumber(event.value)
		if seconds ~= nil then state.problem = nil; refresh:set_interval(seconds) end
	elseif event.act == "config_error" then state.problem = "Enter whole seconds from 60 to 86400."
	elseif event.act == "pip_error" then state.problem = "Pop-out unavailable. Account detail is open in this split."
	end
	cx:render()
end

local function definition(kind: string): BlockDef<BlockState>
	return {
		font = "sans",
		init = function(cx: BlockCx, args: { string }, saved: any): BlockState
			local mode = if args[1] == "wide" or args[1] == "bottom" then args[1] else "narrow"
			local account = if kind == "account" then args[1] else nil
			local selected = nil
			if type(saved) == "table" then
				if saved.mode == "narrow" or saved.mode == "wide" or saved.mode == "bottom" then mode = saved.mode end
				if kind == "account" and type(saved.account) == "string" then account = saved.account end
				if kind == "accounts" and type(saved.selected) == "string" and saved.selected:match("^%x+$") and #saved.selected == 64 then
					selected = saved.selected
				end
			end
			local legacy_wide = kind == "accounts" and mode == "wide"
			if kind ~= "accounts" then mode = kind
			elseif legacy_wide then mode = "narrow" end
			local state: BlockState = { kind = kind, mode = mode, legacy_wide = legacy_wide, account = account,
				selected = selected, setup = if kind == "config" then host_setup.new() else nil }
			blocks[cx.pane] = { cx = cx, state = state }
			if kind == "config" then
				refresh:read_preferences()
				-- Ask the owning window for the status-bar state; it answers with a status_state event.
				pcall(function() cx:open("usage://status/sync") end)
			end
			fetch()
			arm_render()
			return state
		end,
		title = function(state: BlockState): string?
			if kind == "config" then return "USAGE Configuration" end
			if kind == "account" then
				for index, account in presentation.ordered_accounts(if model ~= nil then model.accounts else {}) do
					local label = selected_label(account, state.account)
					if label ~= nil then return "USAGE · " .. account_label(account, label, index) end
				end
				return "USAGE Account"
			end
			return "USAGE"
		end,
		view = function(state: BlockState, cx: BlockCx): BlockView
			local main = if kind == "config" then config_view(state) else main_view(state, cx.cols)
			if kind ~= "config" and state.problem ~= nil then
				main.c = main.c or {}
				table.insert(main.c, 1, ui.text(ui.span(state.problem, "error")))
			end
			return { main = main, dock = nil }
		end,
		key = on_key,
		resize = function(state: BlockState, _cols: number, _rows: number, cx: BlockCx)
			if state.kind == "accounts" and state.mode ~= "bottom" then cx:render() end
		end,
		event = function(state: BlockState, event: UiEvent, cx: BlockCx) on_event(event, state, cx) end,
		save = function(state: BlockState): any
			return { mode = if state.legacy_wide then "wide" else state.mode, account = state.account, selected = state.selected }
		end,
	}
end

tern.block.define("accounts", definition("accounts"))
tern.block.define("account", definition("account"))
tern.block.define("config", definition("config"))
require("./capacity").install()
require("./display").install(aggregate)

tern.on("pane_exited", function(event: PaneExitedEvent)
	blocks[event.pane] = nil
	if not prune() then
		cancel_poll()
		cancel_render()
	end
end)

local function unload(_cx: any)
	unloaded = true
	collector.stop()
	cancel_poll()
	cancel_render()
	companion.unload()
end

-- Before any companion data can exist: decides once whether this is a fresh or a retained
-- install (status_preferences.load), whichever half loads first.
status_prefs.load({
	get = function(key: string): any return tern.kv.get(key) end,
	set = function(key: string, value: any) tern.kv.set(key, value) end,
	exists = function(path: string): boolean return tern.fs.exists(path) end,
	data = tern.plugin.data,
})

-- Serves the shared "turn on the status bar?" prompt's one-time claim for this plugin's windows.
require("./status/status_prompt").host_serve()

-- The collector runs even when no USAGE block or desktop window is open.
collector.start(source_updated)
fetch()

-- The same host-local read carrier serves local and attached remote windows.
-- It never creates a pane, launches a provider or grants a consumer permission.
local channel_endpoint, channel_error = require("./channel/channel").open({
	plugin_id = "usage", plugin_data = tern.plugin.data,
	incarnation = string.format("usage-%d-%08x-%08x", os.time(), math.random(1, 2147483647), math.random(1, 2147483647)),
	fs = tern.fs, json = tern.json, base64 = tern.base64,
})
if channel_endpoint == nil then
	channel_status = { state = "held", code = if channel_error ~= nil then channel_error.code else "channel_unavailable" }
else
	local channel_reader = require("./usage_channel").new(aggregate, channel_endpoint)
	local function poll_channel()
		if unloaded then return end
		local ok = pcall(channel_reader.pump)
		local next_status = if ok then channel_reader.status() else { state = "held", code = "channel_adapter_failed" }
		if tern.json.encode(next_status) ~= tern.json.encode(channel_status) then
			channel_status = next_status
			render_all()
		end
		if ok then tern.timer(250, poll_channel) end
	end
	tern.timer(0, poll_channel)
end

require("./updater/host").register()

companion.on_unload(unload)

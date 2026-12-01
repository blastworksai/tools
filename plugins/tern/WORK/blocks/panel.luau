--!strict
local ui = tern.ui
local Config = require("../config")
local Launch = require("../launch")
local projects = require("../projects")
local orchestration = require("../orchestration")
local text_edit = require("../text_edit")

local CONFIG_MAX_BYTES = 32 * 1024
local CONTROL_MIN = { h = "2lines" }
local WORKSPACE_TABLE = "main.workspace-table"
local REQUEST_KEY = "work-on-request"
local REQUEST_ROLE = "work.launch.request"
local CLAIM_EXPIRY_MS = 3000
local WORKSPACE_KINDS = {
	coding = "Coding",
	content = "Content",
	operations = "Operations",
	backup = "Backup",
}

type Arg = { id: number, text: string, cursor: number, masked: boolean?, replacement_pending: boolean? }
type Setup = {
	kind: string,
	root: string,
	root_cursor: number,
	root_readonly: boolean,
	root_masked: boolean,
	args: { Arg },
	next_arg: number,
	focus: any,
	expected: any,
	hold: string?,
	undo: { [string]: any },
}
type State = {
	pane: number,
	catalog: any,
	selection: any,
	page_anchor: string?,
	page_number: number?,
	screen: "workspaces" | "setup",
	notice: string?,
	route_notice: boolean?,
	detail: boolean,
	request: any?,
	request_epoch: string,
	request_sequence: number,
	launch_outcome: string?,
	loading: boolean?,
	setup: Setup?,
	actions: { [string]: any },
	next_action: number,
	orchestration: any?,
	attempted: boolean?,
}

local function config_path(): string
	return tern.plugin.data .. "/config.json"
end

local function read_snapshot(): any
	local path = config_path()
	local exists_ok, exists = pcall(tern.fs.exists, path)
	if not exists_ok then return { error = "Could not inspect WORK configuration." } end
	if exists ~= true then return { exists = false } end
	local read_ok, text = pcall(tern.fs.read, path, CONFIG_MAX_BYTES)
	if not read_ok or type(text) ~= "string" then
		return { exists = true, error = "Could not read WORK configuration." }
	end
	return { exists = true, text = text }
end

local function default_argv(kind: string): { string }
	return if kind == "acp" then { "tern", "acp" } else { "claude" }
end

local function linked_root(): string?
	local plugin_dir = Config.normalize_root(tern.plugin.dir, tern.runtime.os)
	return if plugin_dir ~= nil then string.match(plugin_dir, "^(.*)/_local/[^/]+$") else nil
end

local function argument_rows(source: { string }, masked: boolean?): { Arg }
	local args = {}
	for index, argument in ipairs(source) do
		table.insert(args, { id = index, text = argument, cursor = #argument, masked = masked })
	end
	return args
end

local function new_setup(catalog: any): Setup
	local snapshot = read_snapshot()
	local existing = nil
	if snapshot.exists and snapshot.text ~= nil then
		existing = Config.decode(snapshot.text, tern.json.decode)
	end
	local configured = if existing ~= nil then Config.validate(existing, tern.runtime.os) else nil
	local agent = if configured ~= nil then configured.agent elseif type(catalog.agent) == "table" then catalog.agent else nil
	local kind = if agent ~= nil and (agent.kind == "acp" or agent.kind == "cli") then agent.kind else "acp"
	local source = if agent ~= nil and type(agent.argv) == "table" and #agent.argv > 0 then agent.argv else default_argv(kind)
	local existing_root = if existing ~= nil and type(existing.glitch_root) == "string" and existing.glitch_root ~= "" then existing.glitch_root else nil
	local root = existing_root or catalog.root or linked_root() or ""
	local args = argument_rows(source, agent ~= nil)
	return {
		kind = kind,
		root = root,
		root_cursor = #root,
		root_readonly = existing_root ~= nil,
		root_masked = root ~= "",
		args = args,
		next_arg = #args + 1,
		focus = nil,
		expected = snapshot,
		hold = snapshot.error,
		undo = {},
	}
end

local function set_kind(setup: Setup, kind: string)
	if setup.kind == kind then return end
	setup.kind = kind
	setup.args = argument_rows(default_argv(kind))
	setup.next_arg = #setup.args + 1
	setup.focus = nil
	setup.undo = {}
end

local function config_problem(notice: string?): boolean
	return notice == "setup_required" or notice == "config_invalid"
		or (type(notice) == "string" and (string.match(notice, "^setup_required:") ~= nil or string.match(notice, "^config_invalid:") ~= nil))
end

local function needs_setup(catalog: any, notice: string?): boolean
	return config_problem(notice) or (notice == nil and catalog.agent == nil)
end

local function load_workspaces(): (any, string?)
	local catalog, notice = projects.load()
	-- A known root can still supply its workspace list before an agent is configured.
	if catalog.root ~= nil and type(notice) == "string" and string.match(notice, "^setup_required") then
		local readable, registry_problem = projects.load(true)
		if registry_problem == nil then return readable, notice end
		return catalog, registry_problem
	end
	return catalog, notice
end

local function save_selection(state: State)
	projects.save_selection(state.selection)
end

local function action(state: State, kind: string, payload: any): string
	local token = tostring(state.next_action)
	state.next_action += 1
	state.actions[token] = { kind = kind, payload = payload }
	return token
end

local function host_agent(state: State): any?
	if state.notice ~= nil or type(state.catalog.agent) ~= "table"
		or Config.normalize_root(state.catalog.root, tern.runtime.os) == nil then return nil end
	local payload = {
		kind = state.catalog.agent.kind,
		argv = state.catalog.agent.argv,
		os = tern.runtime.os,
	}
	local valid = Launch.validate_agent(payload)
	return valid
end

local function request_node(request: any): any
	local node = ui.text(tern.json.encode(request))
	node.p.key, node.p.role, node.p.hidden = REQUEST_KEY, REQUEST_ROLE, true
	return node
end

local function selected_request(state: State, item: any, agent: any): any
	local request = state.request
	if request ~= nil then return request end
	state.request_sequence += 1
	request = {
		v = 1,
		token = "work-" .. state.request_epoch .. "-" .. tostring(state.request_sequence),
		workspace = item.id,
		cwd = state.catalog.root,
		agent = agent,
	}
	state.request = request
	return request
end

local function button(state: State, label: string, kind: string, variant: string?, disabled: boolean?): any
	return ui.button(label, {
		key = kind, variant = variant, min = CONTROL_MIN, disabled = disabled,
		actions = if disabled then nil else { click = kind .. "=" .. action(state, kind, nil) },
	})
end

local function workspace_index(catalog: any, id: string?): number?
	for index, item in ipairs(catalog.items) do
		if item.id == id then return index end
	end
	return nil
end

local function github_link(item: any): string?
	if type(item.remote) ~= "string" then return nil end
	local owner, repo = item.remote:match("^https://github%.com/([%w][%w%-]*)/([%w_.%-]+)$")
	if owner == nil or repo == "." or repo == ".." then return nil end
	return "https://github.com/" .. owner .. "/" .. repo
end

type WorkspacePage = { number: number, count: number, capacity: number, first: number, last: number }

local function page_range(state: State, rows: number, cols: number): WorkspacePage
	local total = #state.catalog.items
	local selected = workspace_index(state.catalog, state.selection.workspace_id)
	local item = if state.detail and selected ~= nil then state.catalog.items[selected] else nil
	-- Block dimensions are in terminal cells. Reserve rows for the list controls,
	-- table heading and spacing, then for the detail actually needed by this selection.
	local chrome_rows = if cols < 34 then 9 else 6
	if state.route_notice then chrome_rows += 2 end
	if host_agent(state) == nil then chrome_rows += 2 end
	local detail_rows = 2
	if item ~= nil then
		detail_rows = 12 + math.max(0, math.ceil(#item.id / math.max(1, cols - 6)) - 1)
		if github_link(item) ~= nil then detail_rows += 2 end
		if state.launch_outcome == "unknown" then detail_rows += 2 end
	end
	-- Native table rows have padding in addition to the one line of text.
	local capacity = math.max(1, math.floor((rows - chrome_rows - detail_rows) / 1.6))
	if total > capacity then
		local pagination_rows = if cols < 34 then 5 else 3
		capacity = math.max(1, math.floor((rows - chrome_rows - detail_rows - pagination_rows) / 1.6))
	end
	local count = math.max(1, math.ceil(total / capacity))
	local anchor = if state.page_anchor ~= nil then workspace_index(state.catalog, state.page_anchor) else selected
	local number = if anchor ~= nil then math.ceil(anchor / capacity) else math.clamp(state.page_number or 1, 1, count)
	return { number = number, count = count, capacity = capacity,
		first = (number - 1) * capacity + 1, last = math.min(number * capacity, total) }
end

local function visible_index(state: State, page: WorkspacePage, id: string?): number?
	local index = workspace_index(state.catalog, id)
	return if index ~= nil and index >= page.first and index <= page.last then index else nil
end

local function change_page(state: State, page: WorkspacePage, step: number)
	local number = math.clamp(page.number + step, 1, page.count)
	if number == page.number then return end
	state.page_number = number
	local selected = workspace_index(state.catalog, state.selection.workspace_id)
	local first = (number - 1) * page.capacity + 1
	state.page_anchor = if selected ~= nil and selected >= first and selected < first + page.capacity
		then nil else state.catalog.items[first].id
	if state.request ~= nil and state.request.owner == nil then state.request = nil end
end

local function workspace_detail(state: State, item: any, agent: any): any
	local details = {
		ui.node("kv", { items = {
			{ k = "Kind", v = WORKSPACE_KINDS[item.kind] or "Workspace" },
			{ k = "Agent", v = if agent == nil then "Setup required" elseif agent.kind == "acp" then "Configured ACP agent" else "Configured CLI agent" },
			{ k = "Execution", v = "WORK host" },
		} }),
	}
	local remote = github_link(item)
	if remote ~= nil then table.insert(details, ui.text({ ui.link("GitHub", remote, "link") })) end
	if agent == nil then
		return ui.card(item.id, details, { key = "workspace-detail" })
	elseif state.request ~= nil and state.request.owner ~= nil then
		table.insert(details, ui.text("Opening workspace…"))
	elseif state.launch_outcome ~= nil then
		if state.launch_outcome == "unknown" then
			table.insert(details, ui.text("Check the agent pane before trying again."))
		end
		local label = if state.launch_outcome == "refused" then "Retry" else "Prepare another launch"
		table.insert(details, button(state, label, "prepare-launch", "quiet"))
	else
		local request = selected_request(state, item, agent)
		table.insert(details, ui.node("row", { key = "work-on", role = "omp.btn", min = CONTROL_MIN }, {
			ui.text({ ui.link("Work On", "tern://work?request=" .. request.token, "link") }),
		}))
	end
	return ui.card(item.id, details, { key = "workspace-detail" })
end

local function workspace_picker(state: State, page: WorkspacePage, agent: any): { any }
	local selected = visible_index(state, page, state.selection.workspace_id)
	local item = if state.detail and selected ~= nil then state.catalog.items[selected] else nil
	local rows = {}
	for index = page.first, page.last do
		local workspace = state.catalog.items[index]
		table.insert(rows, { id = workspace.id, cells = { workspace = { text = workspace.id } } })
	end
	local content = {}
	if page.count > 1 then
		table.insert(content, ui.node("row", { key = "workspace-pages", gap = "sm", align = "center", wrap = true }, {
			button(state, "Previous", "workspace-previous", "quiet", page.number == 1),
			ui.text("Page " .. page.number .. " of " .. page.count),
			button(state, "Next", "workspace-next", "quiet", page.number == page.count),
		}))
	end
	table.insert(content, ui.node("table", {
		key = "workspace-table",
		cols = { { id = "workspace", head = "Workspace", grow = 1 } },
		rows = rows,
		selectable = true,
		selected = if selected ~= nil then state.selection.workspace_id else nil,
	}))
	if item ~= nil then
		table.insert(content, workspace_detail(state, item, agent))
	else
		table.insert(content, ui.text({ ui.span("Select a workspace to open its details.", "muted") }))
	end
	return content
end

local function utf16_length(value: string): number
	local length = 0
	for _, codepoint in utf8.codes(value) do length += if codepoint >= 65536 then 2 else 1 end
	return length
end

local function at_defaults(setup: Setup): boolean
	local defaults = default_argv(setup.kind)
	if #setup.args ~= #defaults then return false end
	for index, argument in ipairs(setup.args) do
		if argument.text ~= defaults[index] then return false end
	end
	return true
end

local function setup_control(state: State, label: string, kind: string, payload: any): any
	return ui.button(label, {
		variant = "quiet",
		min = CONTROL_MIN,
		actions = { click = kind .. "=" .. action(state, kind, payload) },
	})
end

local function setup_view(state: State, setup: Setup): any
	local root_control = if setup.root_masked then ui.text("Folder configured")
		else ui.node("input", {
			key = "setup-root",
			text = setup.root,
			cursor = utf16_length(setup.root:sub(1, setup.root_cursor)),
			placeholder = "Absolute path to your Glitch folder",
			aria = "Glitch root on the execution host",
			mono = true,
		})
	local root_row = { ui.node("field", { label = if setup.root_readonly then "Glitch root (preserved)" else "Glitch root", grow = 1 }, { root_control }) }
	if setup.root_masked and not setup.root_readonly then
		table.insert(root_row, setup_control(state, "Replace folder", "setup-replace-root", nil))
	end
	local rows = {
		ui.text({ ui.span("WORK Setup", "title") }),
		ui.text({ ui.span("Choose which agent opens when you click Work On.", "muted") }),
		ui.node("row", { key = "setup-root-row", gap = "sm", wrap = true }, root_row),
		ui.node("field", { label = "Agent kind" }, {
			ui.node("select", {
				key = "setup-kind",
				value = setup.kind,
				options = {
					{ value = "acp", label = "ACP - Recommended" },
					{ value = "cli", label = "CLI - Manual Paste Req." },
				},
			}),
		}),
	}
	for position, argument in ipairs(setup.args) do
		local label = if position == 1 then "Command" else "Option " .. (position - 1)
		local control = if argument.masked then ui.text("Saved value") else ui.node("input", {
			key = "setup-arg-" .. argument.id,
			text = argument.text,
			cursor = utf16_length(argument.text:sub(1, argument.cursor)),
			placeholder = if position == 1 then "Executable on the WORK host" else "Argument",
			aria = label,
			grow = 1,
		})
		local controls = { ui.node("field", { label = label, grow = 1 }, { control }) }
		if argument.masked then
			table.insert(controls, setup_control(state, "Replace " .. label:lower(), "setup-replace-arg", argument.id))
		end
		if #setup.args > 1 then
			table.insert(controls, setup_control(state, "Remove", "setup-remove", argument.id))
		end
		table.insert(rows, ui.node("row", { key = "setup-arg-row:" .. argument.id, gap = "sm", wrap = true }, controls))
	end
	if at_defaults(setup) then
		table.insert(rows, ui.text({ ui.span(if setup.kind == "acp" then "Starts Tern's own agent pane." else "Starts Claude Code in a terminal.", "muted") }))
	end
	table.insert(rows, ui.row({
		ui.button("Add option", { variant = "quiet", min = CONTROL_MIN, actions = { click = "setup-add=" .. action(state, "setup-add", nil) } }),
		ui.button("Save Setup", { variant = "primary", min = CONTROL_MIN, actions = { click = "setup-save=" .. action(state, "setup-save", nil) } }),
	}))
	if setup.hold ~= nil then table.insert(rows, ui.text({ ui.span(setup.hold, "error") })) end
	return ui.node("col", { key = "work-setup", gap = "sm" }, rows)
end

local function view(state: State, rows_available: number, cols: number): any
	if state.orchestration ~= nil then return orchestration.view(state.orchestration) end
	state.actions = {}
	local rows = { orchestration.context_node(nil) }
	if state.route_notice then table.insert(rows, ui.text("WORK ON uses its own context picker.")) end
	local setup = state.setup
	if state.screen == "setup" and setup ~= nil then
		table.insert(rows, ui.node("row", { gap = "sm", wrap = true }, {
			button(state, "Back to Workspaces", "setup-back", "quiet"),
			button(state, "Refresh", "refresh", "quiet"),
		}))
		if state.notice ~= nil and not state.attempted and string.match(state.notice, "^setup_required") ~= nil then
			table.insert(rows, ui.text("Choose a Glitch folder and an agent below, then select Save Setup."))
		elseif config_problem(state.notice) then
			table.insert(rows, ui.card("WORK configuration needs attention", {}, { tone = "error" }))
		end
		table.insert(rows, setup_view(state, setup))
	else
		local agent = host_agent(state)
		if not state.loading then
			local controls = { button(state, "Setup", "setup-open", "quiet") }
			if state.notice == nil then table.insert(controls, 1, button(state, "Refresh", "refresh", "quiet")) end
			table.insert(rows, ui.node("row", { key = "work-controls", gap = "sm", wrap = true }, controls))
		end
		if state.loading then
			table.insert(rows, ui.node("shimmer", { text = "Loading workspaces…" }))
			table.insert(rows, ui.node("skeleton", { key = "workspace-state", shape = "rows", rows = 4 }))
		elseif #state.catalog.items > 0 then
			if agent == nil then table.insert(rows, ui.text("Complete Setup to enable Work On.")) end
			for _, node in ipairs(workspace_picker(state, page_range(state, rows_available, cols), agent)) do table.insert(rows, node) end
		elseif config_problem(state.notice) then
			table.insert(rows, ui.card("Workspaces unavailable", { ui.text("Check the Glitch folder and agent in Setup.") }, { key = "workspace-state", tone = "error" }))
		elseif state.notice ~= nil then
			table.insert(rows, ui.card("Couldn’t load workspaces", { button(state, "Retry", "refresh", nil) }, { key = "workspace-state", tone = "error" }))
		else
			table.insert(rows, ui.node("empty", { key = "workspace-state", title = "No workspaces found" }))
		end
		if agent ~= nil and state.request ~= nil then table.insert(rows, request_node(state.request)) end
	end
	return ui.node("col", { gap = "sm" }, rows)
end

local function refresh(state: State, reset_setup: boolean)
	state.request = nil
	state.launch_outcome = nil
	state.route_notice = nil
	local selected = state.selection.workspace_id
	state.catalog, state.notice = load_workspaces()
	state.selection = projects.selection(state.catalog, state.selection)
	if state.selection.workspace_id ~= selected then state.detail = false end
	if reset_setup then state.setup = new_setup(state.catalog) end
end

local function select_workspace(state: State, id: string, detail: boolean)
	if not state.detail or state.selection.workspace_id ~= id then
		state.request, state.launch_outcome = nil, nil
	end
	state.selection = { workspace_id = id }
	state.page_anchor, state.page_number = nil, nil
	state.detail = detail
	if detail then save_selection(state) end
end

local function close_setup(state: State, setup: Setup)
	setup.focus = nil
	state.screen = "workspaces"
end

local function hold(setup: Setup, message: string)
	setup.hold = message
end

local function decoded_snapshot(snapshot: any): any?
	if not snapshot.exists then return {} end
	local value = Config.decode(snapshot.text, tern.json.decode)
	return value
end

local function same_agent(left: any, right: any): boolean
	if type(left) ~= "table" or type(right) ~= "table" or left.kind ~= right.kind or type(left.argv) ~= "table" or type(right.argv) ~= "table" then return false end
	if #left.argv ~= #right.argv then return false end
	for index, argument in ipairs(left.argv) do if right.argv[index] ~= argument then return false end end
	return true
end

local function save_setup(state: State)
	local setup = state.setup
	if setup == nil then return end
	state.attempted = true
	local current = read_snapshot()
	if current.error ~= nil then hold(setup, current.error); return end
	if current.exists ~= setup.expected.exists or (current.exists and current.text ~= setup.expected.text) then
		hold(setup, "WORK configuration changed outside Setup. Refresh before saving; no file was written.")
		return
	end
	local existing = decoded_snapshot(current)
	if existing == nil then hold(setup, "Existing WORK JSON is invalid. Repair it as JSON recovery, then Refresh; no file was written."); return end
	if current.exists and (type(existing.glitch_root) ~= "string" or existing.glitch_root == "") then
		hold(setup, "Existing WORK configuration has no usable glitch_root to preserve. Use JSON recovery; no file was written.")
		return
	end
	if current.exists then
		local valid_existing, existing_problem = Config.validate(existing, tern.runtime.os)
		if valid_existing == nil and existing_problem ~= "setup_required" then
			hold(setup, "Existing WORK configuration is incomplete or invalid. Use JSON recovery, then Refresh; no file was written.")
			return
		end
	end
	local root = setup.root
	if current.exists and root ~= existing.glitch_root then
		hold(setup, "Setup must preserve the existing glitch_root. Refresh before editing the agent; no file was written.")
		return
	end
	if type(root) ~= "string" or root == "" then
		hold(setup, "Enter the absolute Glitch folder on this host in Glitch root.")
		return
	end
	local argv = {}
	for _, argument in ipairs(setup.args) do
		if argument.replacement_pending then
			hold(setup, "Enter a replacement for the saved value or remove the row.")
			return
		end
		table.insert(argv, argument.text)
	end
	local candidate = { glitch_root = root, agent = { kind = setup.kind, argv = argv } }
	local normalized, problem = Config.validate(candidate, tern.runtime.os)
	if normalized == nil then hold(setup, tostring(problem)); return end
	if not current.exists then
		-- A first root is committed only after its host registry reads; a typo must not lock Setup read-only.
		local registry_ok, registry_problem = projects.registry_ok(normalized.glitch_root)
		if not registry_ok then hold(setup, tostring(registry_problem) .. " No file was written."); return end
	end
	local document = {
		glitch_root = root,
		agent = { kind = normalized.agent.kind, argv = tern.json.array(normalized.agent.argv) },
	}
	local encoded = tern.json.encode(document, true)
	if #encoded > CONFIG_MAX_BYTES then
		hold(setup, "WORK configuration exceeds the 32 KiB read limit. Shorten the arguments; no file was written.")
		return
	end
	local write_ok = pcall(function()
		tern.fs.write(config_path(), encoded)
		return true
	end)
	if not write_ok then hold(setup, "Could not write WORK configuration."); return end
	local saved = read_snapshot()
	local readback = if saved.error == nil then decoded_snapshot(saved) else nil
	local valid_readback = if readback ~= nil then Config.validate(readback, tern.runtime.os) else nil
	if readback == nil or valid_readback == nil or readback.glitch_root ~= root or not same_agent(valid_readback.agent, normalized.agent) then
		hold(setup, "WORK wrote but could not verify the configuration read-back. Inspect external edits before retrying.")
		return
	end
	state.catalog, state.notice = projects.load()
	state.selection = projects.selection(state.catalog, state.selection)
	if needs_setup(state.catalog, state.notice) then
		setup.expected = saved
		hold(setup, "WORK saved configuration. Refresh to check the host settings.")
		return
	end
	state.setup = nil
	state.screen = "workspaces"
end

local function claim_request(state: State, event: any, cx: any)
	local request = state.request
	if request == nil or event.id ~= "main." .. REQUEST_KEY or event.value ~= request.token then return end
	if event.act == "work-claim" then
		local owner = event.owner
		if request.owner == nil and type(owner) == "string" and #owner <= 96 and owner:match("^work%-click%-[%w%-]+$") then
			request.owner = owner
			tern.timer(CLAIM_EXPIRY_MS, function()
				if state.request ~= request then return end
				state.request, state.launch_outcome = nil, "unknown"
				cx:render()
			end)
		end
	elseif event.act == "work-result" and request.owner ~= nil and event.owner == request.owner then
		state.request = nil
		state.launch_outcome = if event.outcome == "refused" then "refused" else "finished"
	end
end

local function on_event(state: State, event: any, cx: any)
	if event.ev == "action" and type(event.act) == "string" then
		local act, token = event.act:match("^([%w%-]+)=(%d+)$")
		if act ~= nil then
			event = table.clone(event)
			event.act, event.value = act, token
		end
	end
	if event.ev == "action" and event.act == "orch-open" and state.orchestration == nil then
		state.route_notice = true
		return
	end
	if state.orchestration ~= nil then
		local context = state.orchestration
		if event.ev == "action" and event.act == "orch-standalone" and context.result ~= nil and (context.result.phase == "accepted" or context.result.phase == "cancelled") then
			local entry = context.actions[event.value]
			if entry ~= nil and entry.kind == "orch-standalone" then state.orchestration = nil; refresh(state, false) end
			return
		end
		orchestration.event(context, event, cx)
		return
	end
	if event.ev == "action" and (event.act == "work-claim" or event.act == "work-result") then
		claim_request(state, event, cx)
		return
	end
	local setup = if state.screen == "setup" then state.setup else nil
	if setup == nil and not state.loading and event.id == WORKSPACE_TABLE
		and (event.ev == "select" or event.ev == "activate") and type(event.item) == "string" then
		if visible_index(state, page_range(state, cx.rows, cx.cols), event.item) ~= nil then
			select_workspace(state, event.item, true)
		end
		return
	end
	if setup ~= nil and (event.ev == "edit" or event.ev == "undo") and type(event.id) == "string" then
		local root = event.id:match("setup%-root$") ~= nil
		local selected = nil
		local id = tonumber(event.id:match("setup%-arg%-(%d+)$") or "")
		for _, argument in ipairs(setup.args) do if argument.id == id then selected = argument; break end end
		if (root and (setup.root_readonly or setup.root_masked)) or (not root and (selected == nil or selected.masked)) then return end
		local field = if root then "root" else tostring(id)
		local value = if root then setup.root else selected.text
		local cursor = if root then setup.root_cursor else selected.cursor
		local history = setup.undo[field] or {}; setup.undo[field] = history
		local next_value, next_cursor
		if event.ev == "undo" then
			local old = table.remove(history)
			if old ~= nil then next_value, next_cursor = old.text, old.cursor end
		else
			next_value, next_cursor = text_edit.apply(value, event, 4096)
			if next_value ~= nil and next_value ~= value then text_edit.remember(history, value, cursor) end
		end
		if next_value ~= nil and next_cursor ~= nil then
			if root then setup.root, setup.root_cursor, setup.focus = next_value, next_cursor, "root"
			else
				if next_value ~= value then selected.replacement_pending = nil end
				selected.text, selected.cursor, setup.focus = next_value, next_cursor, id
			end
		end
		return
	end
	if setup ~= nil and event.ev == "change" and type(event.id) == "string" and string.match(event.id, "setup%-kind$") ~= nil then
		if event.value == "acp" or event.value == "cli" then set_kind(setup, event.value) end
		return
	end
	if setup ~= nil and event.ev == "focus" and type(event.id) == "string" then
		if string.match(event.id, "setup%-root$") ~= nil and not setup.root_readonly and not setup.root_masked then
			setup.focus = "root"
			setup.root_cursor = #setup.root
			cx:frame({ { "focus", event.id } })
			return
		end
		local id = tonumber(string.match(event.id, "setup%-arg%-(%d+)$") or "")
		for _, argument in ipairs(setup.args) do
			if argument.id == id and not argument.masked then
				setup.focus = id
				argument.cursor = #argument.text
				cx:frame({ { "focus", event.id } })
				return
			end
		end
	end
	if event.ev ~= "action" or type(event.value) ~= "string" then return end
	local entry = state.actions[event.value]
	if entry == nil or entry.kind ~= event.act then return end
	if entry.kind == "refresh" then
		state.attempted = true
		if state.loading then return end
		state.request = nil
		if setup ~= nil then
			refresh(state, true)
		else
			state.loading = true
			tern.timer(1, function()
				refresh(state, false)
				state.loading = false
				cx:render()
			end)
		end
		return
	end
	if setup == nil and not state.loading and (entry.kind == "workspace-previous" or entry.kind == "workspace-next") then
		change_page(state, page_range(state, cx.rows, cx.cols), if entry.kind == "workspace-previous" then -1 else 1)
		return
	end
	if state.screen == "workspaces" and entry.kind == "setup-open" then
		state.request = nil
		state.setup = state.setup or new_setup(state.catalog)
		state.screen = "setup"
		return
	end
	if entry.kind == "setup-back" and setup ~= nil then close_setup(state, setup); return end
	if entry.kind == "prepare-launch" and setup == nil then state.launch_outcome = nil; return end
	if entry.kind == "setup-add" and setup ~= nil then
		table.insert(setup.args, { id = setup.next_arg, text = "", cursor = 0 })
		setup.next_arg += 1
		return
	end
	if entry.kind == "setup-replace-root" and setup ~= nil and setup.root_masked and not setup.root_readonly then
		setup.root, setup.root_cursor, setup.root_masked = "", 0, false
		setup.focus = nil
		return
	end
	if entry.kind == "setup-replace-arg" and setup ~= nil then
		for _, argument in ipairs(setup.args) do
			if argument.id == entry.payload and argument.masked then
				argument.text, argument.cursor, argument.masked, argument.replacement_pending = "", 0, false, true
				setup.focus = nil
				break
			end
		end
		return
	end
	if entry.kind == "setup-remove" and setup ~= nil then
		for index, argument in ipairs(setup.args) do
			if argument.id == entry.payload and #setup.args > 1 then table.remove(setup.args, index); break end
		end
		return
	end
	if entry.kind == "setup-save" and setup ~= nil then save_setup(state); return end
end

local function previous_offset(value: string, cursor: number): number?
	if cursor <= 0 then return nil end
	local offset = utf8.offset(value, -1, cursor + 1)
	return if offset ~= nil then offset - 1 else nil
end

local function next_offset(value: string, cursor: number): number
	if cursor >= #value then return #value end
	local offset = utf8.offset(value, 2, cursor + 1)
	return if offset ~= nil then offset - 1 else #value
end

local function edit_value(value: string, cursor: number, key: any): (string, number, boolean)
	if key.name == "backspace" then
		local previous = previous_offset(value, cursor)
		if previous == nil then return value, cursor, true end
		return string.sub(value, 1, previous) .. string.sub(value, cursor + 1), previous, true
	elseif key.name == "delete" then
		local following = next_offset(value, cursor)
		return string.sub(value, 1, cursor) .. string.sub(value, following + 1), cursor, true
	elseif key.name == "left" then
		return value, previous_offset(value, cursor) or cursor, true
	elseif key.name == "right" then
		return value, next_offset(value, cursor), true
	elseif key.name == "home" then
		return value, 0, true
	elseif key.name == "end" then
		return value, #value, true
	elseif (key.name == "paste" or key.text ~= nil) and key.text ~= nil and key.text ~= "" and not key.ctrl and not key.alt and not key.meta then
		return string.sub(value, 1, cursor) .. key.text .. string.sub(value, cursor + 1), cursor + #key.text, true
	end
	return value, cursor, false
end

local function on_key(state: State, key: any, rows: number, cols: number): boolean
	if state.orchestration ~= nil then return orchestration.key(state.orchestration, key, edit_value) end
	local setup = if state.screen == "setup" then state.setup else nil
	if setup == nil then
		if state.detail and key.name == "escape" then
			state.detail, state.request, state.launch_outcome = false, nil, nil
			return true
		end
		if state.loading or #state.catalog.items == 0 or key.ctrl or key.alt or key.meta then return false end
		local page = page_range(state, rows, cols)
		if page.count > 1 and (key.name == "page_up" or key.name == "page_down") then
			change_page(state, page, if key.name == "page_up" then -1 else 1)
			return true
		end
		local selected = visible_index(state, page, state.selection.workspace_id)
		if not state.detail or selected == nil then
			if key.name == "up" or key.name == "down" then
				local step = if key.name == "up" then -1 else 1
				local target = if selected ~= nil then math.clamp(selected + step, page.first, page.last)
					elseif step == 1 then page.first else page.last
				select_workspace(state, state.catalog.items[target].id, false)
				return true
			end
			if key.name == "enter" then
				select_workspace(state, state.catalog.items[selected or page.first].id, true)
				return true
			end
		end
		return false
	end
	if key.name == "escape" then
		if setup.focus ~= nil then setup.focus = nil else close_setup(state, setup) end
		return true
	end
	if setup.focus == nil then return false end
	if setup.focus == "root" then
		if setup.root_readonly or setup.root_masked then return false end
		local value, cursor, handled = edit_value(setup.root, setup.root_cursor, key)
		if value ~= setup.root then
			local history = setup.undo.root or {}; setup.undo.root = history
			text_edit.remember(history, setup.root, setup.root_cursor)
		end
		setup.root, setup.root_cursor = value, cursor
		return handled
	end
	local selected = nil
	for _, argument in ipairs(setup.args) do
		if argument.id == setup.focus then selected = argument; break end
	end
	if selected == nil or selected.masked then return false end
	local value, cursor, handled = edit_value(selected.text, selected.cursor, key)
	if value ~= selected.text then
		selected.replacement_pending = nil
		local field = tostring(selected.id)
		local history = setup.undo[field] or {}; setup.undo[field] = history
		text_edit.remember(history, selected.text, selected.cursor)
	end
	selected.text, selected.cursor = value, cursor
	return handled
end

local definition: BlockDef<State> = {
	font = "sans",
	features = { "edit", "undo" },
	init = function(cx: BlockCx, args: { string }, saved: any): State
		local context = orchestration.new(args, saved)
		local catalog, problem
		if context ~= nil then catalog, problem = context.catalog, context.notice
		else catalog, problem = load_workspaces() end
		local setup_needed = context == nil and needs_setup(catalog, problem)
		local selection = if context ~= nil then {} elseif type(saved) == "table" and type(saved.selection) == "table" then projects.selection(catalog, saved.selection) else projects.load_selection(catalog)
		return {
			pane = cx.pane,
			catalog = catalog,
			selection = selection,
			notice = problem,
			detail = context == nil and type(saved) == "table" and saved.detail == true
				and type(saved.selection) == "table" and saved.selection.workspace_id == selection.workspace_id,
			request_epoch = string.format("%08x%08x", math.random(1, 2147483647), math.random(1, 2147483647)),
			request_sequence = 0,
			screen = if setup_needed then "setup" else "workspaces",
			setup = if setup_needed then new_setup(catalog) else nil,
			orchestration = context,
			actions = {},
			next_action = 1,
		}
	end,
	title = function(_state: State): string return "WORK" end,
	view = function(state: State, cx: BlockCx): BlockView return { main = view(state, cx.rows, cx.cols) } end,
	event = function(state: State, event: UiEvent, cx: BlockCx) on_event(state, event, cx) end,
	key = function(state: State, key: Key, cx: BlockCx): boolean return on_key(state, key, cx.rows, cx.cols) end,
	save = function(state: State) return { mode = if state.orchestration == nil then "standalone" else "orchestration", selection = state.selection, detail = state.detail, orchestration = if state.orchestration ~= nil then orchestration.save(state.orchestration) else nil } end,
}

return definition

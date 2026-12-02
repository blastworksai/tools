--!strict
local root = ...
assert(type(root) == "string", "pass the plugin directory")
local environment = getfenv()
local modules = {}
local function load(name: string, runtime: any): any
	name = string.gsub(name, "^%.%./", "")
	name = string.gsub(name, "^%./", "")
	if modules[name] ~= nil then return modules[name] end
	local chunk = assert(loadstring(tern.fs.read(root .. "/" .. name .. ".luau"), name))
	setfenv(chunk, setmetatable({
		tern = runtime,
		require = function(child: string) return load(child, runtime) end,
	}, { __index = environment }))
	local module = chunk()
	modules[name] = module
	return module
end

local Launch = load("launch", tern)
local Spawn = load("spawn", tern)
local projects = load("projects", tern)
local function check(condition: boolean, message: string)
	if not condition then error(message) end
end

local function agent(kind: string, os: string, argv: { string }): any
	return { kind = kind, os = os, argv = argv }
end

local simple = assert(Launch.validate_agent(agent("acp", "linux", { "tern", "acp" })))
check(simple.kind == "acp" and simple.argv[2] == "acp", "valid ACP agent normalizes")
check(Launch.validate_agent(agent("other", "linux", { "tern" })) == nil, "unknown agent kind refused")
check(Launch.validate_agent(agent("cli", "ios", { "claude" })) == nil, "client-only or unknown execution OS refused")
check(Launch.validate_agent(agent("cli", "linux", {})) == nil, "empty argv refused")
check(Launch.validate_agent(agent("cli", "linux", { " " })) == nil, "blank executable refused")
check(Launch.validate_agent(agent("cli", "linux", { "claude", "bad\narg" })) == nil, "control characters refused")
check(Launch.validate_agent(agent("cli", "linux", { "claude", string.char(255) })) == nil, "invalid UTF-8 refused")
check(Launch.validate_agent(agent("cli", "linux", { [1] = "claude", [3] = "gap" })) == nil, "sparse argv refused")
local empty = assert(Launch.validate_agent(agent("cli", "linux", { "claude", "" })))
check(empty.argv[2] == "", "empty argument is retained")
check(Launch.decode_agent("{", tern.json.decode) == nil, "malformed host payload refused")
local decoded = assert(Launch.decode_agent(tern.json.encode(simple), tern.json.decode))
check(decoded.kind == "acp" and decoded.os == "linux", "host payload decodes and revalidates")

local posix = assert(Launch.command(agent("cli", "linux", {
	"agent", "", "two words", "single'quote", 'double"quote', "雪😀", "trailing\\",
}), tern.json.encode))
check(posix == "agent '' 'two words' 'single'\\''quote' 'double\"quote' '雪😀' 'trailing\\'", "POSIX argv stays literal: " .. posix)
local macos = assert(Launch.command(agent("cli", "macos", { "/opt/My Agent/run", "C:\\literal\\" }), tern.json.encode))
check(macos == "'/opt/My Agent/run' 'C:\\literal\\'", "macOS backslashes and spaces stay literal")
check(assert(Launch.command(simple, tern.json.encode)) == "tern acp", "ACP native command remains distinct")

check(Launch.windows_argument("") == '""', "Windows empty argument")
check(Launch.windows_argument("two words") == '"two words"', "Windows spaces")
check(Launch.windows_argument('a"b') == '"a\\"b"', "Windows quote")
check(Launch.windows_argument("a\\") == '"a\\\\"', "Windows trailing backslash doubles")
check(Launch.windows_argument('a\\"b') == '"a\\\\\\"b"', "Windows backslashes before quote")
local windows_argv = { "C:\\Program Files\\Agent\\agent.exe", "", "two words", 'a"b', "雪😀", "trailing\\", "%PATH% & ^ < > | ! ( )" }
local windows = assert(Launch.command(agent("cli", "windows", windows_argv), tern.json.encode))
check(string.match(windows, "^powershell%.exe %-NoLogo %-NoProfile %-EncodedCommand [A-Za-z0-9+/=]+$") ~= nil, "Windows outer command contains encoded data only")
check(string.find(windows, "雪", 1, true) == nil and string.find(windows, "two words", 1, true) == nil, "Windows argv never enters shell source")

for _, extension in ipairs({ ".cmd", ".bat", ".CMD" }) do
	for _, argument in ipairs({ "%PATH%", "&", "^", "<", ">", "|", "!", '"', "(", ")", "\r", "\n" }) do
		check(Launch.command(agent("cli", "windows", { "agent" .. extension, argument }), tern.json.encode) == nil,
			"batch launch fails closed for " .. extension .. " argument " .. string.format("%q", argument))
	end
end

local function work_url(request: any): string
	return "tern://work?request=" .. request.token
end

local function request_fixture(value: any, workspace: string?, cwd: string?): any
	return { v = 1, token = "work-aabb-1", workspace = workspace or "alpha", cwd = cwd or "/glitch", agent = value }
end

local function request_surface(request: any): any
	if request == nil then return nil end
	return {
		surface = { role = "plugin.tern-work.panel" },
		main = { id = "main.work-on-request", k = "text", p = {
			role = "work.launch.request", hidden = true, spans = { { t = tern.json.encode(request) } },
		} },
	}
end

local function spawn_record(id: string, fields: any?): any
	local value = {
		id = id, provider = if id == "seat" then "Seat" else "Claude", account_label = "Work",
		backend = "local-terminal", enabled = true, command = if id == "seat" then "seat-launcher work" else "claude", arguments = {},
	}
	for key, field in pairs(fields or {}) do value[key] = field end
	return value
end

local function spawn_snapshot(): any
	return {
		version = 2, ready = true, host_key = "host:test", host_os = "linux", config_revision = 7,
		records = { spawn_record("claude-work"), spawn_record("seat"), spawn_record("default") },
	}
end

local function spawn_url(id: string, delivery: string, revision: number?): string
	return projects.work_on_url("alpha", "/glitch", {
		agent = id, label = id, delivery = delivery,
		command = tern.json.encode({ host_key = "host:test", host_os = "linux", config_revision = revision or 7 }),
	})
end

local function new_window(name: string, panel_tab: number?): any
	local window = {
		name = name, splits = {}, agents = {}, copies = {}, toasts = {}, runs = {}, focuses = {}, next_pane = 100,
		exit_created = false, spawn_snapshot = spawn_snapshot(), surface_reads = 0, timers = {},
		request_carrier = {},
		handlers = {}, commands = {}, file_buttons = {}, panels = 0, prompts = {}, closed = {}, moves = {}, focused = 12,
	}
	local panes = {
		[11] = { pane = 11, block = "tern-work.panel", kind = "plugin", title = "WORK", tab = panel_tab or 2 },
		[12] = { pane = 12, block = nil, kind = "terminal", title = "shell", tab = 1 },
		[20] = { pane = 20, block = "spawn.spawner", kind = "plugin", title = "SPAWN A" },
		[21] = { pane = 21, block = "spawn.spawner", kind = "plugin", title = "SPAWN B" },
	}
	local fake_tern = {
		json = tern.json,
		on = function(event: string, handler: any) window.handlers[event] = handler end,
		route = { link = function(handler: any) window.route = handler end },
		command = function(def: any) window.commands[def.id] = def end,
		files = { button = function(def: any) table.insert(window.file_buttons, def) end },
		chrome = { status = function(fn: any) window.status = fn end },
		timer = function(_ms: number, callback: any) table.insert(window.timers, callback) end,
	}
	local cx: any = { session = {}, layout = {}, agents = {} }
	function cx.session:pane(id: number): any return panes[id] end
	function cx.session:panes(): { any }
		local result = {}
		for _, pane in pairs(panes) do table.insert(result, pane) end
		return result
	end
	function cx.session:tabs(): { any } return {} end
	function cx.session:tab_of(id: number): number? return if panes[id] ~= nil then panes[id].tab else nil end
	function cx.session:focused(): number return window.focused end
	function cx.session:layout(tab: number): any
		return if tab == panes[11].tab and window.root ~= nil then { root = window.root } else nil
	end
	function cx.session:block_types(): { any } return { { kind = "spawn.spawner" } } end
	function cx.session:surface(pane: number, options: any): any
		window.surface_reads += 1
		assert(panes[pane] ~= nil and panes[pane].block == "tern-work.panel", "record comes from the clicked WORK pane")
		assert(options.root == "main.work-on-request", "read only the launch record")
		return request_surface(window.request_carrier.record)
	end
	function cx.session:event(pane: number, event: any)
		assert(pane == 11 and event.id == "main.work-on-request", "claim goes to the clicked pane and launch record")
		local current = window.request_carrier.record
		if current == nil or current.token ~= event.value or window.hold_claim then return end
		if event.act == "work-claim" and current.owner == nil then current.owner = event.owner end
		if event.act == "work-result" and current.owner == event.owner then window.request_carrier.record = nil end
	end
	function cx.layout:focus(pane: number)
		assert(panes[pane] ~= nil, "focus target exists")
		table.insert(window.focuses, pane)
		window.focused = pane
	end
	function cx.layout:close(pane: number) table.insert(window.closed, pane) end
	function cx.layout:split(target: number, direction: string, launch: any): number
		assert(panes[target] ~= nil and direction == "right", "split origin is live and explicit")
		window.next_pane += 1
		local pane = window.next_pane
		panes[pane] = { pane = pane, kind = "terminal", exited = if window.exit_created then 1 else nil }
		table.insert(window.splits, { target = target, launch = launch, pane = pane })
		return pane
	end
	function cx.agents:start(options: any): number
		window.next_pane += 1
		local pane = window.next_pane
		assert(window.focused == 11, "ACP starts at the clicked WORK pane after approval")
		panes[pane] = { pane = pane, kind = "agent", tab = panes[11].tab, exited = if window.exit_created then 1 else nil }
		table.insert(window.agents, { options = options, pane = pane })
		local pair = { split = "right", { pane = 11 }, { pane = pane } }
		if window.displace_agent then
			panes[99] = { pane = 99, kind = "agent", tab = panes[11].tab }
			window.root = { split = "down", { pane = 11 }, { split = "right", { pane = 99 }, { pane = pane } } }
		else
			window.root = pair
		end
		return if window.wrong_agent_pane then 12 else pane
	end
	function cx.layout:move(pane: number, target: number, direction: string, reveal: any): boolean
		table.insert(window.moves, { pane = pane, target = target, direction = direction, focus = reveal.focus })
		if window.fail_move then return false end
		if not window.ignore_move then
			window.root = { split = "down", { split = "right", { pane = target }, { pane = pane } }, { pane = 99 } }
		end
		return true
	end
	function cx:copy(text: string) table.insert(window.copies, text) end
	function cx:toast(level: string, text: string, sub: string?) table.insert(window.toasts, { level = level, text = text, sub = sub }) end
	function cx:run(pane: number, text: string) table.insert(window.runs, { pane = pane, text = text }) end
	function cx:window_key(): string return name end
	function cx:new_block(kind: string, _args: any, how: string, opts: any): number?
		window.panels += 1
		window.open_args = { kind = kind, how = how, target = opts and opts.target, dir = opts and opts.dir }
		return nil
	end
	window.cx = cx
	local chunk = assert(loadstring(tern.fs.read(root .. "/window.luau"), "work-window-entry-" .. name))
	setfenv(chunk, setmetatable({
		tern = fake_tern,
		require = function(name: string)
			if name == "./launch" then return Launch end
			if name == "./spawn" then return Spawn end
			if name == "./status/status_prompt" then
				return { ensure = function(_cx: any, id: string) table.insert(window.prompts, id) end }
			end
			if name == "./updater/window" then return { register = function() end } end
			error("unexpected require " .. name)
		end,
	}, { __index = environment }))
	chunk()
	assert(type(window.route) == "function", "window route registered")
	return window
end

local status_window = new_window("status")
check(#status_window.file_buttons == 0, "WORK registers no Files-pane button")
check(status_window.commands.show_projects ~= nil and status_window.commands.show_projects.title == "WORK", "palette command WORK is kept")
local segments = status_window.status({})
check(#segments == 1 and segments[1].text == "WORK" and segments[1].icon == "list", "one WORK status segment with the list icon")
check(segments[1].command == "plugin.tern-work.show_projects", "segment runs the WORK command")
status_window.handlers.window_start(status_window.cx)
check(#status_window.prompts == 1 and status_window.prompts[1] == "tern-work", "status-bar prompt ensured once on window start for tern-work")
status_window.commands.show_projects.run(status_window.cx)
check(status_window.panels == 1 and status_window.open_args.kind == "tern-work.panel"
	and status_window.open_args.how == "beside" and status_window.open_args.target == 12
	and status_window.open_args.dir == "left", "segment opens WORK once to the left of the active pane")
check(status_window.toasts[#status_window.toasts].level == "error", "open_panel reports an unavailable host honestly")

local held = new_window("panel-in-tab", 1)
held.handlers.window_start(held.cx)
held.focused = 11
held.commands.show_projects.run(held.cx)
check(held.panels == 0 and #held.closed == 1 and held.closed[1] == 11
	and held.focused == 12, "toggle closes WORK and restores the previous pane in its tab")

local function follow(window: any, url: string, pane: number?): any
	return window.route({ url = url, pane = pane, mods = {} }, window.cx)
end

local function timers(window: any)
	local ticks = 0
	while #window.timers > 0 do
		ticks += 1
		assert(ticks <= 50, "WORK claim receipt wait stays bounded")
		table.remove(window.timers, 1)(window.cx)
	end
end

local function launch(window: any, value: any): any
	local request = request_fixture(value)
	window.request_carrier.record = request
	local decision = follow(window, work_url(request), 11)
	timers(window)
	return decision
end

local first, second = new_window("first"), new_window("second")
local decision = launch(first, agent("acp", "linux", { "tern", "acp" }))
check(decision.handled == true, "WORK route handled in clicking window")
check(#first.agents == 1 and #first.splits == 0, "ACP uses native agent start exactly once")
check(first.agents[1].options.prompt == "/work-on alpha", "ACP prompt uses native ready queue")
check(first.agents[1].options.command == "tern acp", "ACP execution command comes from host argv")
check(first.agents[1].options.cwd == "/glitch", "execution cwd is the preserved Glitch root")
check(first.focuses[1] == 11, "ACP placement uses clicked pane, not focused pane authorization")
check(#first.copies == 0 and #second.copies == 0 and #second.agents == 0 and #second.splits == 0, "other window receives no launch or clipboard")
check(#first.runs == 0 and #first.moves == 0, "ACP already beside WORK needs no move or terminal typing")

first = new_window("acp-move")
first.displace_agent = true
local drift_request = request_fixture(agent("acp", "linux", { "tern", "acp" }))
first.request_carrier.record = drift_request
first.focused = 11
follow(first, work_url(drift_request), 11)
first.focused = 12
timers(first)
follow(first, work_url(drift_request), 11)
local move = first.moves[1]
check(#first.agents == 1 and #first.moves == 1 and move.pane == first.agents[1].pane
	and move.target == 11 and move.direction == "right" and move.focus
	and first.cx.session:pane(99) ~= nil, "after focus drift, only the returned agent moves beside the clicked WORK pane")

for _, outcome in ipairs({ "fail_move", "ignore_move", "wrong_agent_pane" }) do
	first = new_window(outcome)
	first.displace_agent, first[outcome] = true, true
	first.request_carrier.record = request_fixture(agent("acp", "linux", { "tern", "acp" }))
	local launch_url = work_url(first.request_carrier.record)
	follow(first, launch_url, 11)
	timers(first)
	local toast = first.toasts[#first.toasts]
	follow(first, launch_url, 11)
	check(#first.agents == 1 and #first.moves == (if outcome == "wrong_agent_pane" then 0 else 1)
		and toast.level == "error" and string.find(toast.sub, "may already be open", 1, true) ~= nil,
		outcome .. " reports uncertain placement and prevents a second start")
end

first, second = new_window("cli-first"), new_window("cli-second")
launch(first, agent("cli", "linux", { "claude", "--label", "two words" }))
check(#first.splits == 1 and first.splits[1].target == 11 and #first.agents == 0, "CLI splits to the right of the clicked WORK pane")
check(first.splits[1].launch.command == "claude --label 'two words'", "CLI command uses host argv")
check(first.splits[1].launch.cwd == "/glitch", "CLI also starts at the Glitch root")
check(#first.copies == 1 and first.copies[1] == "/work-on alpha", "CLI prompt goes to clicking-window clipboard")
check(#second.copies == 0 and #second.splits == 0, "CLI fallback does not broadcast")
check(#first.runs == 0, "CLI fallback never types or presses Enter")

first = new_window("windows-cli")
launch(first, agent("cli", "windows", windows_argv))
check(#first.splits == 1 and #first.copies == 1, "Windows CLI launches on host command and copies locally")

first, second = new_window("foreign"), new_window("foreign-other")
local request = request_fixture(agent("cli", "linux", { "claude" }))
first.request_carrier.record = request
follow(first, work_url(request), 12)
check(#first.splits == 0 and #first.agents == 0 and #first.copies == 0 and first.surface_reads == 0, "crafted foreign-pane link refused")
check(first.toasts[#first.toasts].level == "error", "foreign origin has visible refusal")

first = new_window("duplicate")
first.request_carrier.record = request
follow(first, work_url(request) .. "&cwd=%2Fevil", 11)
check(#first.splits == 0 and #first.copies == 0 and first.surface_reads == 0, "token links reject extra query fields")

first = new_window("bad-agent")
launch(first, agent("cli", "linux", {}))
check(#first.splits == 0 and #first.agents == 0, "invalid structured host agent refused")

first = new_window("exited")
first.exit_created = true
launch(first, agent("cli", "linux", { "claude" }))
check(#first.splits == 1 and #first.copies == 0, "exited pane is rechecked before clipboard write")
check(first.toasts[#first.toasts].level == "error", "exited pane fallback is honest")

first = new_window("no-receipt")
first.hold_claim = true
launch(first, agent("cli", "linux", { "claude" }))
check(#first.splits == 0 and #first.copies == 0 and first.toasts[#first.toasts].level == "error", "missing claim receipt times out without launch")

local function spawn_hold(window: any, name: string)
	check(#window.splits == 0 and #window.agents == 0 and #window.copies == 0 and #window.runs == 0, name .. " has no launch or clipboard effect")
	check(window.surface_reads == 0, name .. " never trusts a rendered Config snapshot")
	check(window.toasts[#window.toasts].level == "error", name .. " has a visible hold")
end

first = new_window("spawn-argument-held")
follow(first, spawn_url("claude-work", "argument"), 11)
spawn_hold(first, "SPAWN argument link")

first, second = new_window("spawn-copy-held"), new_window("spawn-copy-other")
follow(first, spawn_url("seat", "clipboard"), 11)
spawn_hold(first, "SPAWN clipboard link")
check(#second.copies == 0 and #second.splits == 0, "SPAWN hold has no other-window effect")

first = new_window("spawn-old-type")
local old_type = projects.work_on_url("alpha", "/glitch", {
	agent = "seat", label = "Seat", delivery = "type", command = "seat-launcher work",
})
follow(first, old_type, 11)
spawn_hold(first, "legacy settled-screen typing route")


first = new_window("spawn-windows")
first.spawn_snapshot.host_os = "windows"
local windows_spawn = projects.work_on_url("alpha", "/glitch", {
	agent = "claude-work", label = "Claude", delivery = "argument",
	command = tern.json.encode({ host_key = "host:test", host_os = "windows", config_revision = 7 }),
})
follow(first, windows_spawn, 11)
spawn_hold(first, "Windows SPAWN")


local function walk(node: any, visit: (any) -> ())
	if type(node) ~= "table" then return end
	visit(node)
	for _, child in ipairs(node.c or {}) do walk(child, visit) end
	for _, span in ipairs(if type(node.p) == "table" then node.p.spans or {} else {}) do walk(span, visit) end
end

local function action(definition: any, state: any, kind: string, cx: any)
	for token, entry in pairs(state.actions) do
		if entry.kind == kind then
			definition.event(state, { ev = "action", act = kind, value = token }, cx)
			return
		end
	end
	error("missing panel action " .. kind)
end

local files: { [string]: string } = {}
local writes = 0
local path = "/work-data/config.json"
local catalog = {
	root = "/glitch/",
	agent = { kind = "acp", argv = { "tern", "acp" } },
	items = {
		{ id = "alpha", name = "alpha", kind = "coding", path = "/glitch/workspaces/alpha" },
		{ id = "zeta", name = "zeta", kind = "coding", path = "/glitch/workspaces/zeta" },
	},
}
local projects_stub = {}
local catalog_notice: string? = nil
function projects_stub.load(context_only: boolean?): (any, string?)
	local current = { root = catalog.root, agent = catalog.agent, items = catalog.items }
	if files[path] ~= nil then
		local configured = tern.json.decode(files[path])
		current.root = configured.glitch_root
		current.agent = configured.agent
	end
	if catalog_notice ~= nil and not context_only then current.items = {} end
	return current, if context_only then nil else catalog_notice
end
function projects_stub.load_selection(current: any): any return projects.selection(current, nil) end
function projects_stub.selection(current: any, selected: any): any return projects.selection(current, selected) end
function projects_stub.save_selection() end
projects_stub.find = projects.find
local registry_roots: { [string]: boolean } = { ["/fresh/glitch"] = true }
function projects_stub.registry_ok(root: string): (boolean, string?)
	if registry_roots[root] then return true, nil end
	return false, "That folder has no valid Glitch workspace registry."
end
local spawn_stub = {}
function spawn_stub.load(): any
	return {
		host_key = "host:test", host_os = "linux", config_revision = 7,
		agents = {
			{ id = "default", label = "Claude default", record = spawn_record("default") },
			{ id = "configured", label = "Claude configured", record = spawn_record("configured") },
		},
	}
end
local expired_claims = {}
local panel_tern = {
	ui = tern.ui,
	json = tern.json,
	plugin = { data = "/work-data", dir = "/native/plugins/tern-work" },
	runtime = { os = "linux" },
	timer = function(ms: number, callback: any)
		if ms == 1 then callback() else table.insert(expired_claims, callback) end
	end,
	fs = {
		exists = function(target: string): boolean return files[target] ~= nil end,
		read = function(target: string, maximum: number): string
			assert(files[target] ~= nil, "missing panel fixture " .. target)
			assert(#files[target] <= maximum, "file exceeds read bound")
			return files[target]
		end,
		write = function(target: string, text: string)
			writes += 1
			files[target] = text
		end,
	},
}
local panel_chunk = assert(loadstring(tern.fs.read(root .. "/blocks/panel.luau"), "work-panel"))
setfenv(panel_chunk, setmetatable({
	tern = panel_tern,
	require = function(name: string)
		if name == "../config" then return load("config", tern) end
		if name == "../launch" then return Launch end
		if name == "../projects" then return projects_stub end
		if name == "../spawn" then return spawn_stub end
		if name == "../orchestration" then return load("orchestration", panel_tern) end
		if name == "../text_edit" then return load("text_edit", panel_tern) end
		error("unexpected panel require " .. name)
	end,
}, { __index = environment }))
local panel = panel_chunk()
local block_cx = { pane = 11, cols = 70, rows = 42, frames = {} }
function block_cx:frame(ops: any) table.insert(self.frames, ops) end
function block_cx:render() end
local state = panel.init(block_cx, {}, nil)
local function workspace_view(): any
	local main = panel.view(state, block_cx).main
	local found = { hrefs = {}, keys = {}, order = {}, surface = main.p.role }
	for _, child in ipairs(main.c or {}) do
		if child.p and child.p.key == "work-on-request" then found.root_record = child.p end
		if child.p and child.p.key == "orch-context" then found.root_context = child.p end
	end
	walk(main, function(node: any)
		if node.p and node.p.key ~= nil then table.insert(found.order, node.p.key) end
		if node.k == "scroll" and node.p.key == "workspace-scroll" then found.scroll = node end
		if node.k == "table" and node.p.key == "workspace-table" then found.table = node.p end
		if node.k == "card" and node.p.key == "workspace-detail" then found.detail = node.p end
		if type(node.p) == "table" and node.p.key == "work-on-request" then found.record = node.p end
		if type(node.href) == "string" then table.insert(found.hrefs, node.href) end
	end)
	if found.table ~= nil then
		for _, row in ipairs(found.table.rows) do table.insert(found.keys, row.id) end
	end
	table.sort(found.keys)
	return found
end

local old_view = workspace_view()
check(old_view.table.selectable and old_view.detail == nil and #old_view.hrefs == 0, "native selection precedes Work On")
check(old_view.root_context and old_view.root_context.hidden and old_view.root_context.role == "work.orch.context"
	and tern.json.decode(old_view.root_context.spans[1].t).mode == "standalone",
	"a populated standalone picker exposes the cancellation handoff at main.orch-context")
local table_id = "main.workspace-picker.workspace-scroll.workspace-table"
panel.event(state, { ev = "select", id = table_id, item = "zeta" }, block_cx)
local selected = workspace_view()
check(selected.detail ~= nil and selected.table.selected == "zeta" and #selected.hrefs == 1, "pointer selection opens one selected detail and one Work On")
catalog.items = { catalog.items[2], catalog.items[1] }
action(panel, state, "refresh", block_cx)
local refreshed = workspace_view()
check(table.concat(refreshed.keys, ",") == "alpha,zeta" and refreshed.table.selected == "zeta", "stable workspace selection survives native refresh and reorder")
block_cx.cols = 150
local function detail_below_list(nodes: any): boolean
	return table.find(nodes.order, "workspace-scroll") < table.find(nodes.order, "workspace-detail")
		and nodes.detail.basis == nil and nodes.detail.grow == nil
end
check(detail_below_list(workspace_view()), "wide WORK keeps natural-height details below the list")
block_cx.cols = 70
check(detail_below_list(workspace_view()), "compact WORK keeps natural-height details below the list")

catalog.root = "/fixture-private-root"
catalog.agent = agent("cli", "linux", { "claude", "--fixture-private-argument" })
action(panel, state, "refresh", block_cx)
panel.event(state, { ev = "activate", id = table_id, item = "alpha" }, block_cx)
local current = workspace_view()
local link = current.hrefs[1]
check(#current.hrefs == 1 and link:match("^tern://work%?request=work%-[a-f0-9]+%-%d+$") ~= nil, "activate shares the selection path and exposes only an opaque launch token")
local record = tern.json.decode(current.record.spans[1].t)
local visible = {}
walk(panel.view(state, block_cx).main, function(node: any)
	if type(node.p) == "table" and node.p.hidden ~= true then table.insert(visible, tern.json.encode(node.p)) end
end)
local visible_text = table.concat(visible)
check(current.record.hidden == true and record.cwd == "/fixture-private-root" and record.agent.argv[2] == "--fixture-private-argument"
	and not visible_text:find("fixture-private-", 1, true), "synthetic root and argv travel only in the hidden launch record")

-- Exercise the real panel handlers and route against one shared surface. A
-- second click or a second window cannot turn the same selection into two launches.
first, second = new_window("connected-first"), new_window("connected-second")
for _, clicking_window in ipairs({ first, second }) do
	function clicking_window.cx.session:surface(pane: number, options: any): any
		assert(pane == 11 and options.root == "main.work-on-request")
		return request_surface(state.request)
	end
	function clicking_window.cx.session:event(pane: number, event: any)
		assert(pane == 11)
		panel.event(state, event, block_cx)
	end
end
follow(first, selected.hrefs[1], 11)
check(#first.splits == 0 and #first.timers == 0, "refresh and reselection invalidate the previous token")
follow(first, link, 11)
follow(first, link, 11)
follow(second, link, 11)
timers(second)
timers(first)
follow(first, link, 11)
check(#first.splits == 1 and #first.copies == 1 and #second.splits == 0 and #second.copies == 0, "one shared request launches once in the claiming window")
workspace_view()
action(panel, state, "prepare-launch", block_cx)
local refreshed_link = workspace_view().hrefs[1]
check(refreshed_link ~= link, "another launch requires explicit preparation and a new token")
follow(first, refreshed_link, 11)
for _, expire in ipairs(expired_claims) do expire() end
timers(first)
check(#first.splits == 1 and state.launch_outcome == "unknown", "an abandoned claim expires with no late launch")
catalog.items = { catalog.items[1] }
workspace_view()
action(panel, state, "refresh", block_cx)
check(workspace_view().detail == nil and workspace_view().table.selected == "zeta", "removing the selected record closes its detail")
catalog.items = {
	{ id = "alpha", name = "alpha", kind = "coding", path = "/glitch/workspaces/alpha" },
	{ id = "zeta", name = "zeta", kind = "coding", path = "/glitch/workspaces/zeta" },
}
catalog.root = "/glitch/"
catalog.agent = { kind = "acp", argv = { "tern", "acp" } }
workspace_view()
action(panel, state, "refresh", block_cx)

local small_catalog = catalog.items
catalog.items = {}
for index = 1, 36 do
	local id = string.format("fixture-%02d", index)
	table.insert(catalog.items, { id = id, name = id, kind = "coding" })
end
action(panel, state, "refresh", block_cx)
local scroll_catalog = workspace_view()
check(#scroll_catalog.keys == 36 and scroll_catalog.keys[1] == "fixture-01"
	and scroll_catalog.keys[36] == "fixture-36" and scroll_catalog.scroll.p.max == nil
	and scroll_catalog.surface == "work-workspace-surface" and scroll_catalog.scroll.p.role == "work-workspace-list"
	and scroll_catalog.scroll.c[1].p == scroll_catalog.table and scroll_catalog.table.selectable,
	"all workspace IDs are in the native scroll table without a fixed height cap")
panel.event(state, { ev = "select", id = "main.workspace-scroll.workspace-table", item = "fixture-36" }, block_cx)
panel.event(state, { ev = "activate", id = table_id, item = "absent-workspace" }, block_cx)
check(workspace_view().table.selected == "fixture-01" and state.request == nil,
	"the old table ID and an unknown workspace ID cannot open details or prepare a launch")
for index = 2, 36 do
	check(panel.key(state, { name = "down" }, block_cx), "Down reaches each workspace")
	check(state.selection.workspace_id == string.format("fixture-%02d", index), "Down selects the exact workspace ID")
end
local keyed_last = workspace_view()
check(keyed_last.table.selected == "fixture-36" and keyed_last.detail == nil
	and keyed_last.record == nil and #keyed_last.hrefs == 0,
	"keyboard selection reaches the last workspace without preparing a launch")
check(panel.key(state, { name = "up" }, block_cx) and state.selection.workspace_id == "fixture-35", "Up moves to the previous workspace")
check(panel.key(state, { name = "home" }, block_cx) and state.selection.workspace_id == "fixture-01", "Home moves to the first workspace")
check(panel.key(state, { name = "end" }, block_cx) and state.selection.workspace_id == "fixture-36", "End moves to the last workspace")
check(panel.key(state, { name = "enter" }, block_cx), "Enter opens the highlighted workspace details")
local keyed_detail = workspace_view()
check(keyed_detail.detail ~= nil and keyed_detail.table.selected == "fixture-36"
	and #keyed_detail.hrefs == 1 and tern.json.decode(keyed_detail.record.spans[1].t).workspace == "fixture-36",
	"Enter prepares only the selected workspace's explicit Work On link")
panel.key(state, { name = "home" }, block_cx)
check(workspace_view().record == nil and state.request == nil,
	"keyboard movement from open details invalidates their launch request")
panel.event(state, { ev = "select", id = table_id, item = "fixture-36" }, block_cx)
local final_detail = workspace_view()
check(final_detail.table.selected == "fixture-36" and final_detail.detail ~= nil and #final_detail.hrefs == 1
	and state.request.workspace == "fixture-36" and final_detail.root_record == final_detail.record
	and final_detail.root_context and final_detail.root_context.hidden
	and tern.json.decode(final_detail.root_context.spans[1].t).mode == "standalone",
	"pointer selection opens the last workspace details and keeps the launch receipt at the root")

block_cx.cols = 150
local wide_catalog = workspace_view()
block_cx.rows = 31
local short_catalog = workspace_view()
block_cx.rows = 12
local minimum_catalog = workspace_view()
for _, view in ipairs({ wide_catalog, short_catalog, minimum_catalog }) do
	check(#view.keys == 36 and view.table.selected == "fixture-36" and view.scroll.p.max == nil
		and table.find(view.order, "work-controls") < table.find(view.order, "workspace-scroll")
		and detail_below_list(view) and view.hrefs[1] == final_detail.hrefs[1],
		"width-only and height-only resize preserve controls, scroll, selection and details")
end
block_cx.cols = 70
block_cx.rows = 42

do
	local root_only = tern.json.encode({ glitch_root = "/glitch/" })
	files[path] = root_only
	catalog_notice = "setup_required: Agent is missing."
	local missing = panel.init(block_cx, {}, { selection = { workspace_id = "fixture-36" }, detail = true })
	panel.view(missing, block_cx)
	local draft = missing.setup
	draft.args[1].text = "incomplete-draft"
	action(panel, missing, "setup-back", block_cx)
	local returned = tern.json.encode(panel.view(missing, block_cx).main)
	check(missing.screen == "workspaces" and missing.selection.workspace_id == "fixture-36"
		and returned:find("fixture-36", 1, true) and returned:find("Complete Setup", 1, true)
		and not returned:find("work-on-request", 1, true), "Back shows readable workspaces and gates launch with missing settings")

	catalog.items = table.clone(catalog.items)
	table.insert(catalog.items, { id = "new-workspace", name = "new-workspace", kind = "coding" })
	local external_edit = root_only .. "\n"
	files[path] = external_edit
	action(panel, missing, "refresh", block_cx)
	local reloaded = tern.json.encode(panel.view(missing, block_cx).main)
	check(missing.screen == "workspaces" and missing.selection.workspace_id == "fixture-36"
		and reloaded:find("new-workspace", 1, true) and reloaded:find("Complete Setup", 1, true)
		and not reloaded:find("tern://work?request=", 1, true) and missing.request == nil,
		"workspace Refresh loads new entries and keeps Work On gated")
	action(panel, missing, "setup-open", block_cx)
	check(missing.setup == draft and missing.setup.args[1].text == "incomplete-draft" and writes == 0,
		"the Setup draft survives workspace Refresh without a write")
	panel.view(missing, block_cx)
	action(panel, missing, "setup-save", block_cx)
	check(writes == 0 and files[path] == external_edit and draft.hold:find("changed outside Setup", 1, true),
		"workspace Refresh preserves Setup's original snapshot for the external edit check")
	panel.view(missing, block_cx)
	action(panel, missing, "refresh", block_cx)
	check(missing.screen == "setup" and missing.setup ~= draft and missing.setup.args[1].text == "tern"
		and missing.setup.expected.text == external_edit and writes == 0,
		"explicit Setup Refresh resets the draft and reads the new snapshot")
	files[path], catalog_notice = nil, nil
end

catalog.items = small_catalog
action(panel, state, "refresh", block_cx)

panel.view(state, block_cx)
action(panel, state, "setup-open", block_cx)
panel.event(state, { ev = "change", id = "main.setup-kind", value = "cli" }, block_cx)
panel.event(state, { ev = "focus", id = "main.setup-arg-1" }, block_cx)
local original_argument = state.setup.args[1].text
panel.key(state, { name = "home", ctrl = false, alt = false, meta = false }, block_cx)
panel.key(state, { name = "paste", text = "/opt/", ctrl = false, alt = false, meta = false }, block_cx)
check(state.setup.args[1].text == "/opt/" .. original_argument, "target-kind argv remains natively editable")
panel.event(state, { ev = "change", id = "main.setup-kind", value = "acp" }, block_cx)

local function edit_argument(text: string, keys: { string }): (string, number)
	state.setup.args[1].text = text
	panel.event(state, { ev = "focus", id = "main.setup-arg-1" }, block_cx)
	for _, key in ipairs(keys) do
		panel.key(state, { name = key, ctrl = false, alt = false, meta = false }, block_cx)
	end
	return state.setup.args[1].text, state.setup.args[1].cursor
end
local edited, cursor = edit_argument("abc", { "backspace" })
check(edited == "ab" and cursor == 2, "backspace removes exactly one ASCII character")
edited, cursor = edit_argument("a雪😀z", { "left", "backspace" })
check(edited == "a雪z" and cursor == #"a雪", "backspace removes one Unicode character before the cursor")
edited, cursor = edit_argument("a雪z", { "home", "right", "delete" })
check(edited == "az" and cursor == 1, "delete removes one Unicode character after the cursor")
state.setup.args[1].text, state.setup.args[1].cursor = "A😀雪Z", #"A😀雪Z"
panel.event(state, { ev = "edit", id = "main.setup-arg-1", from = 1, to = 4, text = "é", cursor = 2, len = 5 }, block_cx)
check(state.setup.args[1].text == "AéZ" and state.setup.args[1].cursor == #"Aé", "standalone setup accepts native Unicode selection replacement")
panel.event(state, { ev = "edit", id = "main.setup-arg-1", from = 0, to = 3, text = "stale", cursor = 5, len = 5 }, block_cx)
check(state.setup.args[1].text == "AéZ", "standalone setup refuses stale native edit lengths")
panel.event(state, { ev = "undo", id = "main.setup-arg-1" }, block_cx)
check(state.setup.args[1].text == "A😀雪Z", "standalone setup native undo restores the draft")

catalog.root, catalog.agent = nil, nil
state.catalog.root, state.catalog.agent = nil, nil
state.setup, state.screen = nil, "workspaces"
panel.view(state, block_cx)
action(panel, state, "setup-open", block_cx)
check(state.setup.root == "" and state.setup.root_readonly == false, "fresh installed Setup starts with an editable empty root")
panel.event(state, { ev = "focus", id = "main.setup-root" }, block_cx)
panel.key(state, { name = "paste", text = "/typo/glitch", ctrl = false, alt = false, meta = false }, block_cx)
panel.view(state, block_cx)
action(panel, state, "setup-save", block_cx)
check(writes == 0 and files[path] == nil and state.setup ~= nil and state.setup.hold ~= nil, "a first root without a readable registry is held and nothing is written")
state.setup.root, state.setup.root_cursor = "", 0
panel.event(state, { ev = "focus", id = "main.setup-root" }, block_cx)
panel.key(state, { name = "paste", text = "/fresh/glitch", ctrl = false, alt = false, meta = false }, block_cx)
panel.view(state, block_cx)
action(panel, state, "setup-save", block_cx)
check(writes == 1 and state.setup == nil, "fresh install validates, writes and reads back without JSON")
local saved = tern.json.decode(files[path])
check(saved.glitch_root == "/fresh/glitch" and saved.agent.kind == "acp" and saved.agent.argv[2] == "acp", "native root and structured argv persist")

files[path] = tern.json.encode({ glitch_root = "/preserved/" })
catalog.root, catalog.agent = nil, nil
state.catalog.root, state.catalog.agent = nil, nil
state.setup, state.screen = nil, "workspaces"
panel.view(state, block_cx)
action(panel, state, "setup-open", block_cx)
check(state.setup.root == "/preserved/" and state.setup.root_readonly == true, "root-only upgrade preserves and locks its existing root")
panel.view(state, block_cx)
action(panel, state, "setup-save", block_cx)
saved = tern.json.decode(files[path])
check(writes == 2 and saved.glitch_root == "/preserved/" and state.setup == nil, "root-only upgrade completes agent Setup without changing root")

panel.view(state, block_cx)
action(panel, state, "setup-open", block_cx)
local old_text = files[path]
files[path] = tern.json.encode({ glitch_root = "/elsewhere", agent = { kind = "cli", argv = { "claude" } } })
panel.view(state, block_cx)
action(panel, state, "setup-save", block_cx)
check(writes == 2 and files[path] ~= old_text and state.setup.hold ~= nil, "external edit becomes visible hold without a second write")

local function open_config(document: any)
	files[path] = tern.json.encode(document)
	state.setup, state.screen = nil, "workspaces"
	panel.view(state, block_cx)
	action(panel, state, "setup-open", block_cx)
	panel.view(state, block_cx)
end
open_config({ glitch_root = "/preserved/", unknown = "must remain" })
local protected_text, protected_writes = files[path], writes
action(panel, state, "setup-save", block_cx)
check(files[path] == protected_text and writes == protected_writes and state.setup.hold ~= nil,
	"invalid root-only configuration remains byte-for-byte untouched")

for _, document in ipairs({
	{ glitch_root = "/preserved/", unknown = tern.json.null },
	{ glitch_root = "/preserved/", agent = tern.json.null },
	{ glitch_root = "/preserved/", agent = { kind = "cli", argv = { "agent" }, unknown = tern.json.null } },
}) do
	open_config(document)
	protected_text, protected_writes = files[path], writes
	action(panel, state, "setup-save", block_cx)
	check(files[path] == protected_text and writes == protected_writes and state.setup.hold ~= nil,
		"null members cannot disappear through native decoding and authorize a destructive rewrite")
end

open_config({ glitch_root = "/preserved/" })
protected_text, protected_writes = files[path], writes
state.setup.args = { { id = 1, text = "agent", cursor = 5 } }
for index = 2, 10 do
	table.insert(state.setup.args, { id = index, text = string.rep("a", 4096), cursor = 4096 })
end
action(panel, state, "setup-save", block_cx)
check(files[path] == protected_text and writes == protected_writes and state.setup.hold ~= nil,
	"oversized valid argv is refused before replacing readable configuration")

state.catalog = { items = {} }
open_config({ glitch_root = "/preserved/", agent = { kind = "cli", argv = { "/opt/custom agent", "--profile", "private" } } })
action(panel, state, "setup-save", block_cx)
saved = tern.json.decode(files[path])
check(saved.agent.kind == "cli" and #saved.agent.argv == 3
	and saved.agent.argv[1] == "/opt/custom agent" and saved.agent.argv[2] == "--profile" and saved.agent.argv[3] == "private",
	"registry failure cannot replace the configured agent with Setup defaults")

open_config({
	glitch_root = "/fixture-private-root",
	agent = { kind = "cli", argv = { "/fixture-private-executable", "--fixture-private-option" } },
})
local masked_setup = tern.json.encode(panel.view(state, block_cx).main)
check(not masked_setup:find("fixture-private-", 1, true) and masked_setup:find("Saved value", 1, true) ~= nil,
	"opening Setup masks all stored root and argv values")
panel.event(state, { ev = "edit", id = "main.setup-arg-1", from = 0, to = 0, text = "ignored", cursor = 7, len = 0 }, block_cx)
check(state.setup.args[1].text == "/fixture-private-executable", "a forged edit cannot change a masked saved value")
for token, entry in pairs(state.actions) do
	if entry.kind == "setup-replace-arg" and entry.payload == 1 then
		panel.event(state, { ev = "action", act = "setup-replace-arg=" .. token }, block_cx)
		break
	end
end
panel.event(state, { ev = "edit", id = "main.setup-arg-1", from = 0, to = 0, text = "agent", cursor = 5, len = 0 }, block_cx)
panel.view(state, block_cx)
action(panel, state, "setup-save", block_cx)
saved = tern.json.decode(files[path])
check(saved.glitch_root == "/fixture-private-root" and saved.agent.argv[1] == "agent" and saved.agent.argv[2] == "--fixture-private-option",
	"explicit replacement saves only the chosen value and preserves masked bytes and positions")
panel.view(state, block_cx)
action(panel, state, "setup-open", block_cx)
panel.view(state, block_cx)
for token, entry in pairs(state.actions) do
	if entry.kind == "setup-replace-arg" and entry.payload == 2 then
		panel.event(state, { ev = "action", act = "setup-replace-arg=" .. token }, block_cx)
		break
	end
end
panel.view(state, block_cx)
protected_text, protected_writes = files[path], writes
action(panel, state, "setup-save", block_cx)
check(files[path] == protected_text and writes == protected_writes and state.setup.hold ~= nil,
	"an unfinished replacement cannot erase a saved option")
panel.event(state, { ev = "edit", id = "main.setup-arg-2", from = 0, to = 0, text = "x", cursor = 1, len = 0 }, block_cx)
panel.event(state, { ev = "edit", id = "main.setup-arg-2", from = 0, to = 1, text = "", cursor = 0, len = 1 }, block_cx)
panel.view(state, block_cx)
action(panel, state, "setup-save", block_cx)
saved = tern.json.decode(files[path])
check(writes == protected_writes + 1 and #saved.agent.argv == 2 and saved.agent.argv[2] == "",
	"explicitly editing a replacement to empty preserves its argv position")

local literal_arguments = { "agent", "null", 'quoted "null"', "backslash\\", '\\\"null' }
open_config({ glitch_root = "/null/glitch/", agent = { kind = "cli", argv = literal_arguments } })
protected_writes = writes
action(panel, state, "setup-save", block_cx)
saved = tern.json.decode(files[path])
check(writes == protected_writes + 1 and state.setup == nil and saved.glitch_root == "/null/glitch/",
	"literal null text and escaped strings allow a validated Setup save with root preserved")
for index, argument in ipairs(literal_arguments) do
	check(saved.agent.argv[index] == argument, "Setup preserves escaped literal argument content")
end

-- SKILLS-193: Setup wording, labels, hints and calm first-run message.
local function setup_encoded(): string
	return tern.json.encode(panel.view(state, block_cx).main)
end
local function has(encoded: string, needle: string): boolean
	return string.find(encoded, needle, 1, true) ~= nil
end
local function reopen_fresh()
	files[path] = nil
	catalog.root, catalog.agent = nil, nil
	state.catalog.root, state.catalog.agent = nil, nil
	state.setup, state.screen = nil, "workspaces"
	state.attempted = nil
	state.notice = nil
	panel.view(state, block_cx)
	action(panel, state, "setup-open", block_cx)
end
reopen_fresh()
local fresh = setup_encoded()
check(has(fresh, '"ACP - Recommended"'), "SKILLS-193 item 1: ACP label is exact")
check(has(fresh, '"CLI - Manual Paste Req."'), "SKILLS-193 item 1: CLI label is exact")
check(not has(fresh, "native ready signal") and not has(fresh, "clipboard fallback"), "SKILLS-193 item 1: old kind labels are gone")

-- item 2: untouched Setup is calm; a failed attempt shows the red error
state.notice = "setup_required: Glitch folder not configured. Set glitch_root and an ACP or CLI agent argv in " .. path .. " on this host, then Refresh."
local calm = setup_encoded()
check(not has(calm, "setup_required") and not has(calm, "Glitch folder not configured"), "SKILLS-193 item 2: untouched Setup hides the red setup_required line")
check(has(calm, "Choose a Glitch folder and an agent below, then select Save Setup."), "SKILLS-193 item 2: untouched Setup shows the calm instruction")
action(panel, state, "setup-save", block_cx)
local failed = setup_encoded()
check(state.setup ~= nil and state.setup.hold ~= nil and has(failed, "Enter the absolute Glitch folder on this host in Glitch root."), "SKILLS-193 item 2: failed save keeps its error")
check(has(failed, "WORK configuration needs attention") and not has(failed, path) and not has(failed, "Choose a Glitch folder and an agent below"), "SKILLS-193 item 2: attempted save displays a safe configuration notice")
reopen_fresh()
state.notice = "setup_required: Glitch folder not configured."
action(panel, state, "refresh", block_cx)
check(state.attempted == true, "SKILLS-193 item 2: a refresh counts as an attempt")

-- item 3: argv row labels and the add button
reopen_fresh()
local rows = setup_encoded()
check(has(rows, '"Command"') and has(rows, '"Option 1"') and not has(rows, '"Option 2"'), "SKILLS-193 item 3: row 1 is Command, row 2 is Option 1")
check(has(rows, '"Add option"') and not has(rows, "Add argument"), "SKILLS-193 item 3: add button reads Add option")
action(panel, state, "setup-add", block_cx)
check(has(setup_encoded(), '"Option 2"'), "SKILLS-193 item 3: a third row is Option 2")

-- item 4: hint only while rows equal the kind's defaults
reopen_fresh()
check(has(setup_encoded(), "Starts Tern's own agent pane."), "SKILLS-193 item 4: ACP default shows its hint")
panel.event(state, { ev = "change", id = "main.setup-kind", value = "cli" }, block_cx)
local cli_hint = setup_encoded()
check(has(cli_hint, "Starts Claude Code in a terminal.") and not has(cli_hint, "Starts Tern's own agent pane."), "SKILLS-193 item 4: CLI default shows its hint")
panel.event(state, { ev = "focus", id = "main.setup-arg-1" }, block_cx)
panel.key(state, { name = "paste", text = "x", ctrl = false, alt = false, meta = false }, block_cx)
local edited_hint = setup_encoded()
check(not has(edited_hint, "Starts Claude Code in a terminal.") and not has(edited_hint, "Starts Tern's own agent pane."), "SKILLS-193 item 4: an edited command hides the hint")
panel.event(state, { ev = "change", id = "main.setup-kind", value = "acp" }, block_cx)
action(panel, state, "setup-add", block_cx)
check(not has(setup_encoded(), "Starts Tern's own agent pane."), "SKILLS-193 item 4: an added option hides the hint")

-- item 5: Glitch root placeholder
reopen_fresh()
local placeholder = nil
walk(panel.view(state, block_cx).main, function(node: any)
	if type(node.p) == "table" and type(node.p.key) == "string" and string.match(node.p.key, "setup%-root$") ~= nil then placeholder = node.p.placeholder end
end)
check(placeholder == "Absolute path to your Glitch folder", "root placeholder describes the path without machine examples")

-- item 6: intro line and removed recovery line
reopen_fresh()
local intro = setup_encoded()
check(has(intro, "Choose which agent opens when you click Work On."), "SKILLS-193 item 6: new intro line")
check(not has(intro, "Configure the agent on this execution host"), "SKILLS-193 item 6: old intro line is gone")
check(not has(intro, "recovery only") and not has(intro, "Setup checks for external edits") and not has(intro, "config.json"), "SKILLS-193 item 6: config.json line is removed from the screen")
return true

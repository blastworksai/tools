--!strict
local Launch = require("./launch")
local status_prompt = require("./status/status_prompt")

local PANEL_BLOCK = "tern-work.panel"
local REQUEST_NODE = "main.work-on-request"
local REQUEST_ROLE = "work.launch.request"
local REQUEST_BYTES = 64 * 1024
local CLAIM_DELAY_MS = 25
local CLAIM_ATTEMPTS = 40
local pending: { [number]: string } = {}
local previous_non_panel: { [number]: number } = {}

local function pane_info(cx: any, pane_id: number): any?
	local ok, pane = pcall(function() return cx.session:pane(pane_id) end)
	if ok then return pane end
	return nil
end

local function panel_pane(cx: any, pane_id: number?): number?
	if pane_id == nil then return nil end
	local pane = pane_info(cx, pane_id)
	if pane ~= nil and pane.block == PANEL_BLOCK and pane.exited == nil then return pane.pane end
	return nil
end

local function origin_ok(cx: any, pane_id: any): boolean
	return type(pane_id) == "number" and panel_pane(cx, pane_id) == pane_id
end

-- TabInfo.panes is only a count; PaneInfo.tab and SessionCx:tab_of name a pane's tab.
local function panel_in_focused_tab(cx: any): number?
	local focused = cx.session:focused()
	if focused == nil then return nil end
	local tab = cx.session:tab_of(focused)
	if tab == nil then return nil end
	for _, pane in ipairs(cx.session:panes()) do
		if pane.tab == tab and pane.block == PANEL_BLOCK and pane.exited == nil then return pane.pane end
	end
	return nil
end

local function remember_focus(cx: WindowCx, pane: number?)
	if pane == nil or panel_pane(cx, pane) ~= nil then return end
	local tab = cx.session:tab_of(pane)
	if tab ~= nil then previous_non_panel[tab] = pane end
end

tern.on("window_start", function(cx)
	-- Offers the status bar once per install when it is off (WORK's launcher lives there).
	status_prompt.ensure(cx, "tern-work")
	remember_focus(cx, cx.session:focused())
end)

tern.on("focus", function(event, cx)
	remember_focus(cx, event.pane)
end)

local function valid_request(workspace_id: any, cwd: any): boolean
	if type(workspace_id) ~= "string" or workspace_id:match("^[a-z0-9][a-z0-9%-]*$") == nil then return false end
	if type(cwd) ~= "string" or cwd:find("%.%.") ~= nil or cwd:find("%c") ~= nil then return false end
	return cwd:match("^/") ~= nil or cwd:match("^%a:[/\\]") ~= nil or cwd:match("^\\\\") ~= nil
end

local function refuse(cx: any, workspace: string?, detail: string)
	cx:toast("error", if workspace then "Couldn’t open " .. workspace else "Couldn’t open workspace", detail)
end

local function read_request(cx: any, pane: number, token: string): any?
	if not origin_ok(cx, pane) then return nil end
	local ok, tree = pcall(function()
		return cx.session:surface(pane, { as = "table", root = REQUEST_NODE, nodes = 4, depth = 2, max_chars = REQUEST_BYTES })
	end)
	if not ok or type(tree) ~= "table" or type(tree.surface) ~= "table"
		or tree.surface.role ~= "plugin." .. PANEL_BLOCK or (tree.more ~= nil and tree.more ~= 0) then return nil end
	local node = tree.main
	if type(node) ~= "table" or node.id ~= REQUEST_NODE or node.k ~= "text" or type(node.p) ~= "table"
		or node.p.role ~= REQUEST_ROLE or node.p.hidden ~= true or (node.more ~= nil and node.more ~= 0) then return nil end
	local spans = node.p.spans
	if type(spans) ~= "table" or #spans ~= 1 then return nil end
	local span = spans[1]
	local raw = if type(span) == "table" then span.t else span
	if type(raw) ~= "string" or #raw > REQUEST_BYTES then return nil end
	local decoded, request = pcall(tern.json.decode, raw)
	if not decoded or type(request) ~= "table" or request.v ~= 1 or request.token ~= token
		or not valid_request(request.workspace, request.cwd) then return nil end
	local agent = Launch.validate_agent(request.agent)
	if agent == nil then return nil end
	request.agent = agent
	return request
end

local function is_right_pair(tree: TabTree?, work_pane: number, agent_pane: number): boolean
	if tree == nil or tree.split == nil then return false end
	local left, right = tree[1], tree[2]
	if tree.split == "right" and left ~= nil and right ~= nil
		and left.pane == work_pane and right.pane == agent_pane then return true end
	return is_right_pair(left, work_pane, agent_pane) or is_right_pair(right, work_pane, agent_pane)
end

local function live_agent(cx: WindowCx, pane: number): boolean
	local info = pane_info(cx, pane)
	return info ~= nil and info.pane == pane and info.kind == "agent" and info.exited == nil
end

local function agent_is_beside_work(cx: WindowCx, work_pane: number, agent_pane: number): boolean
	local tab = cx.session:tab_of(work_pane)
	if tab == nil or cx.session:tab_of(agent_pane) ~= tab then return false end
	local layout = cx.session:layout(tab)
	return layout ~= nil and is_right_pair(layout.root, work_pane, agent_pane)
end

local function place_acp(cx: WindowCx, work_pane: number, agent_pane: number): boolean
	if not origin_ok(cx, work_pane) or not live_agent(cx, agent_pane) then return false end
	if agent_is_beside_work(cx, work_pane, agent_pane) then return true end
	if not origin_ok(cx, work_pane) or not live_agent(cx, agent_pane) then return false end
	return cx.layout:move(agent_pane, work_pane, "right", { focus = true })
		and origin_ok(cx, work_pane) and live_agent(cx, agent_pane)
		and agent_is_beside_work(cx, work_pane, agent_pane)
end

local function start_acp(command: string, request: any, work_pane: number, cx: WindowCx): boolean
	local focused, at_origin = pcall(function()
		cx.layout:focus(work_pane)
		return cx.session:focused() == work_pane and origin_ok(cx, work_pane)
	end)
	if not focused or not at_origin then
		refuse(cx, request.workspace, "The WORK pane is no longer available.")
		return false
	end
	local started, pane = pcall(function()
		return cx.agents:start({ prompt = "/work-on " .. request.workspace, cwd = request.cwd, command = command, how = "split" })
	end)
	local checked, placed = pcall(function()
		return started and type(pane) == "number" and place_acp(cx, work_pane, pane)
	end)
	if not checked or not placed then
		cx:toast("error", "Couldn’t place the agent beside WORK", "An agent for " .. request.workspace .. " may already be open. Check its pane before trying again.")
		return true
	end
	cx:toast("success", "Opened " .. request.workspace, "Tern queued the workspace prompt for the ACP agent.")
	return true
end

local function start_cli(command: string, request: any, work_pane: number, cx: any): boolean
	local ok, pane = pcall(function()
		return cx.layout:split(work_pane, "right", { command = command, cwd = request.cwd })
	end)
	local info = if ok and type(pane) == "number" then pane_info(cx, pane) else nil
	if info == nil or info.exited ~= nil then
		cx:toast("error", "Couldn’t confirm " .. request.workspace .. " opened", "Check the terminal before trying again.")
		return true
	end
	if not origin_ok(cx, work_pane) or not pcall(function() cx:copy("/work-on " .. request.workspace) end) then
		cx:toast("error", "Prompt unavailable for " .. request.workspace, "The CLI agent opened. Enter the workspace prompt when the agent is ready.")
		return true
	end
	cx:toast("success", "Opened " .. request.workspace, "Paste the copied workspace prompt when the CLI agent is ready.")
	return true
end

local function start_request(request: any, pane: number, cx: any): boolean
	local command, problem = Launch.command(request.agent, tern.json.encode)
	if command == nil then refuse(cx, request.workspace, problem or "Check the configured agent in Setup."); return false end
	if not origin_ok(cx, pane) then refuse(cx, request.workspace, "The WORK pane is no longer available."); return false end
	if request.agent.kind == "acp" then return start_acp(command, request, pane, cx) end
	return start_cli(command, request, pane, cx)
end

local function request_event(cx: any, pane: number, act: string, token: string, owner: string, outcome: string?): boolean
	if not origin_ok(cx, pane) then return false end
	return pcall(function()
		cx.session:event(pane, { ev = "action", id = REQUEST_NODE, act = act, value = token, owner = owner, outcome = outcome })
	end)
end

local function same_request(left: any, right: any): boolean
	if left.workspace ~= right.workspace or left.cwd ~= right.cwd
		or left.agent.kind ~= right.agent.kind or left.agent.os ~= right.agent.os
		or #left.agent.argv ~= #right.agent.argv then return false end
	for index, argument in ipairs(left.agent.argv) do
		if right.agent.argv[index] ~= argument then return false end
	end
	return true
end

local function await_claim(cx: any, pane: number, request: any, owner: string, attempts: number)
	if pending[pane] ~= owner then return end
	local current = read_request(cx, pane, request.token)
	if attempts > 0 and (current == nil or current.owner == nil) and origin_ok(cx, pane) then
		tern.timer(CLAIM_DELAY_MS, function(fresh)
			await_claim(fresh, pane, request, owner, attempts - 1)
		end)
		return
	end
	if current ~= nil and current.owner == owner and same_request(current, request) then
		local launched = start_request(current, pane, cx)
		request_event(cx, pane, "work-result", request.token, owner, if launched then "finished" else "refused")
	else
		request_event(cx, pane, "work-result", request.token, owner, "refused")
		refuse(cx, request.workspace, "Select the workspace again to request a new launch.")
	end
	pending[pane] = nil
end

tern.route.link(function(link, cx)
	if link.url ~= "tern://work" and not link.url:match("^tern://work%?") then return nil end
	local token = link.url:match("^tern://work%?request=(work%-[a-f0-9]+%-%d+)$")
	local pane = link.pane
	if not origin_ok(cx, pane) then
		refuse(cx, nil, "Open Work On from a live WORK pane.")
	elseif token == nil or #token > 64 then
		refuse(cx, nil, "Select the workspace to get a current Work On action.")
	elseif pending[pane] == nil then
		local request = read_request(cx, pane, token)
		if request == nil or request.owner ~= nil then
			refuse(cx, nil, "Select the workspace to get a current Work On action.")
		else
			local owner = "work-click-" .. string.format("%08x%08x", math.random(1, 2147483647), math.random(1, 2147483647))
			pending[pane] = owner
			if request_event(cx, pane, "work-claim", token, owner, nil) then
				tern.timer(CLAIM_DELAY_MS, function(fresh) await_claim(fresh, pane, request, owner, CLAIM_ATTEMPTS) end)
			else
				pending[pane] = nil
				refuse(cx, request.workspace, "The WORK pane could not accept the launch request.")
			end
		end
	end
	return { handled = true }
end)

local function open_panel(cx: WindowCx)
	local active = cx.session:focused()
	remember_focus(cx, active)
	local pane = if active ~= nil then cx:new_block(PANEL_BLOCK, {}, "beside", { target = active, dir = "left" }) else nil
	if pane == nil then cx:toast("error", "WORK unavailable", "WORK must run on the Glitch host that owns workspaces/registry.json.") end
end

tern.command({
	id = "show_projects",
	title = "WORK",
	icon = "list",
	group = "Glitch",
	keys = {},
	run = function(cx)
		local existing = panel_in_focused_tab(cx)
		if existing ~= nil then
			local tab = cx.session:tab_of(existing)
			local previous = if tab ~= nil then previous_non_panel[tab] else nil
			cx.layout:close(existing)
			if previous ~= nil and cx.session:tab_of(previous) == tab and panel_pane(cx, previous) == nil then
				cx.layout:focus(previous)
			end
			return
		end
		open_panel(cx)
	end,
})

-- The launcher lives in the status bar; the segment runs the WORK command above.
tern.chrome.status(function(_pane: StatusPaneInfo)
	return { { icon = "list", text = "WORK", command = "plugin.tern-work.show_projects" } }
end)

require("./updater/window").register({
	name = "WORK", dir = "WORK", title_prefix = "WORK ",
	background_ready = function(cx)
		-- Background discovery must not spawn helpers while the user is working
		-- in this panel, including Setup. Explicit updater commands still run.
		local focused = cx.session:focused()
		if focused == nil then return true end
		local pane = pane_info(cx, focused)
		return pane ~= nil and (pane.block ~= PANEL_BLOCK or pane.exited ~= nil)
	end,
})

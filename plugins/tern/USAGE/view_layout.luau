--!strict
-- Window-local ownership: never close, replace, move or type into an owner pane.
local layout = {}
-- Native reference: at 1280 CSS px, 156 cells are available across the tab.
-- The Account, Quota and State columns fit together at 68 cells. Leave two
-- cells for the pane frame when deriving the initial split.
local REFERENCE_COLUMNS = 156
local CONFIG_COLUMNS = 40
local MAX_OWNER_SHARE = 0.62
layout.ACCOUNT_TABLE_COLS = 68
local MODES = {
	narrow = { dir = "right", ratio = (layout.ACCOUNT_TABLE_COLS + 2) / REFERENCE_COLUMNS },
	bottom = { dir = "down", ratio = 0.22 },
}

-- Tern's ratio is local to the target leaf. A sibling pane can already have
-- claimed part of the tab. Account for it without moving or resizing that pane.
local function width_share(node: any, id: number, share: number): number?
	if node == nil then return nil end
	if node.pane ~= nil then return if node.pane == id then share else nil end
	local ratio = if node.split == "right" then node.ratio else nil
	local left = if type(ratio) == "number" then share * ratio else share
	local right = if type(ratio) == "number" then share * (1 - ratio) else share
	return width_share(node[1], id, left) or width_share(node[2], id, right)
end

local function right_ratio(cx: any, owner: any, ratio: number): number
	local tab = if owner.tab ~= nil then cx.session:layout(owner.tab) else nil
	local share = if tab ~= nil then width_share(tab.root, owner.pane, 1) else nil
	return math.min(MAX_OWNER_SHARE, ratio / (share or 1))
end
function layout.mode(): string
	-- A retained Wide preference reads as Accounts until the user picks a layout.
	local value = tern.kv.get("usage_layout")
	return if type(value) == "string" and MODES[value] ~= nil then value else "narrow"
end
function layout.encode(value: string): string
	return (value:gsub("([^%w%-_%.~])", function(char) return string.format("%%%02X", string.byte(char)) end))
end
function layout.decode(value: string): string?
	if value:gsub("%%[%x][%x]", ""):find("%%") then return nil end
	return (value:gsub("%%([%x][%x])", function(hex) return string.char(tonumber(hex, 16) :: number) end))
end
function layout.new()
	local self: any = { owners = {}, details = {} }
	local function pane(cx: any, id: number?): any?
		for _, item in cx.session:panes() do if item.pane == id then return item end end
		return nil
	end
	local function owned(cx: any, id: number?, kind: string): boolean
		local item = pane(cx, id)
		return item ~= nil and item.block == kind
	end
	function self:owner(cx: any, origin: number): number?
		local source = pane(cx, origin)
		if source == nil then return nil end
		if source.block == nil or source.block:sub(1, 6) ~= "usage." then return origin end
		local remembered = self.owners[origin]
		local target = pane(cx, remembered)
		if target ~= nil and target.tab == source.tab then return target.pane end
		for _, item in cx.session:panes() do
			if item.tab == source.tab and item.pane ~= origin and not item.floating and not item.parked
				and (item.block == nil or item.block:sub(1, 6) ~= "usage.") then return item.pane end
		end
		return origin
	end
	function self:show(cx: any, requested: string?, origin: number?): number?
		local mode = requested or layout.mode()
		if MODES[mode] == nil then return nil end
		local anchor = origin or cx.session:focused()
		if anchor == nil then return nil end
		local anchor_info = pane(cx, anchor)
		local old = nil
		for _, item in cx.session:panes() do
			if item.block == "usage.accounts" and anchor_info ~= nil and item.tab == anchor_info.tab then old = item.pane; break end
		end
		if old ~= nil and requested == nil then cx.layout:focus(old); return old end
		local target = self:owner(cx, old or anchor)
		if target == nil then return nil end
		local options = MODES[mode]
		local owner = pane(cx, target)
		if owner == nil then return nil end
		local ratio = if mode == "bottom" then options.ratio else right_ratio(cx, owner, options.ratio)
		local fresh = cx:new_block("usage.accounts", { mode }, "beside", { target = target, dir = options.dir, ratio = ratio, focus = false })
		if fresh == nil then return nil end
		self.owners[fresh] = target
		if old ~= nil and owned(cx, old, "usage.accounts") then cx.layout:close(old); self.owners[old] = nil end
		if requested ~= nil then tern.kv.set("usage_layout", mode) end
		cx.layout:focus(fresh)
		return fresh
	end
	-- The account's detail pane beside `owner`, floated; an open one for this tab is focused.
	local function open_detail(cx: any, owner: number, tab: any, account: string): boolean
		local key = tostring(tab) .. ":" .. account
		local existing = self.details[key]
		if owned(cx, existing, "usage.account") then cx.layout:focus(existing); return true end
		local detail = cx:new_block("usage.account", { account }, "beside", { target = owner, dir = "right", ratio = 0.4, focus = false })
		if detail == nil then return false end
		self.details[key], self.owners[detail] = detail, owner
		-- Target-addressed float: no deferred focus or external ctl process.
		local ok, reason = cx.layout:float(detail, owner, "br", { focus = true, size = { 60, 22 } })
		if not ok then
			-- A real detail split remains accessible; never pretend an overlay is a PIP.
			cx.session:event(detail, { ev = "action", act = "pip_error", value = reason or "PIP unavailable; account detail remains in a split." })
		end
		return true
	end
	function self:account(cx: any, origin: number, account: string)
		if not owned(cx, origin, "usage.accounts") and not owned(cx, origin, "usage.account") then return end
		local owner = self:owner(cx, origin)
		if owner == nil then return end
		local source = pane(cx, origin)
		open_detail(cx, owner, source.tab, account)
	end
	-- A status-bar click: the account's detail from whatever pane has focus, no list pane needed.
	function self:focus_account(cx: any, account: string): boolean
		local anchor = cx.session:focused()
		local source = if anchor ~= nil then pane(cx, anchor) else nil
		if source == nil then return false end
		local owner = self:owner(cx, anchor :: number)
		if owner == nil then return false end
		return open_detail(cx, owner, source.tab, account)
	end
	function self:config(cx: any, origin: number?, focus: boolean?): number?
		local target = origin or cx.session:focused()
		local current = pane(cx, target)
		if current == nil then return nil end
		for _, item in cx.session:panes() do
			if item.block == "usage.config" and item.tab == current.tab then
				if focus ~= false then cx.layout:focus(item.pane) end
				return item.pane
			end
		end
		local owner = pane(cx, self:owner(cx, current.pane))
		if owner == nil then return nil end
		local ratio = right_ratio(cx, owner, CONFIG_COLUMNS / REFERENCE_COLUMNS)
		local fresh = cx:new_block("usage.config", {}, "beside", {
			target = owner.pane, dir = "right", ratio = ratio, focus = focus ~= false,
		})
		if fresh ~= nil then self.owners[fresh] = owner.pane end
		return fresh
	end
	return self
end
return layout

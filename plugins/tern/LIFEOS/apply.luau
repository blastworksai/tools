--!strict
-- Pure state transitions for the Life OS panel. No `tern` global, no I/O.
-- `apply` mutates `state` in place and reports whether anything changed.

export type State = {
	page: string,
	scroll: number,
	listening: boolean,
	last_heard: string?,
}

local PAGES = { "today", "week", "notes" }

local function index_of(page: string): number?
	for i, id in ipairs(PAGES) do
		if id == page then return i end
	end
	return nil
end

local function go_to(state: State, page: string): (boolean, string?)
	if state.page == page then return false, nil end
	state.page = page
	state.scroll = 0
	return true, page
end

-- Moves by `delta` pages and clamps at both ends (no wrap).
local function step(state: State, delta: number): (boolean, string?)
	local at = index_of(state.page) or 1
	local to = math.max(1, math.min(#PAGES, at + delta))
	return go_to(state, PAGES[to])
end

local function apply(state: State, action: string, args: { [string]: any }?): (boolean, string?)
	if action == "show_page" then
		local id = if args ~= nil then args.page else nil
		if type(id) ~= "string" or index_of(id) == nil then return false, nil end
		return go_to(state, id)
	elseif action == "next_page" then
		return step(state, 1)
	elseif action == "previous_page" then
		return step(state, -1)
	elseif action == "scroll_down" then
		state.scroll += 1
		return true, nil
	elseif action == "scroll_up" then
		if state.scroll <= 0 then return false, nil end
		state.scroll -= 1
		return true, nil
	end
	return false, nil
end

return {
	PAGES = PAGES,
	apply = apply,
}

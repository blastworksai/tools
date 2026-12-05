--!strict
-- Life OS panel block. A later task adds a 300 ms timer that reads the voice
-- inbox, calls `Apply.apply` on the block state and then `cx:render()`.
local ui = tern.ui
local Apply = require("./apply")

type State = Apply.State

local LABELS: { [string]: string } = { today = "Today", week = "Week", notes = "Notes" }

local KEY_ACTIONS: { [string]: { action: string, args: { [string]: any }? } } = {
	left = { action = "previous_page" },
	right = { action = "next_page" },
	up = { action = "scroll_up" },
	down = { action = "scroll_down" },
	["1"] = { action = "show_page", args = { page = "today" } },
	["2"] = { action = "show_page", args = { page = "week" } },
	["3"] = { action = "show_page", args = { page = "notes" } },
}

local function body(state: State): { any }
	local page = state.page
	if page == "today" then
		return {
			ui.card("Morning plan", {
				ui.kv({
					{ { "Focus" }, { "Write the sample report" } },
					{ { "Next up" }, { "Call with Alex at 10:30" } },
				}),
			}),
			ui.card("Reminders", { ui.text({ "Water the plants" }) }),
		}
	elseif page == "week" then
		return {
			ui.card("This week", {
				ui.kv({
					{ { "Mon" }, { "Planning" } },
					{ { "Wed" }, { "Review with Sam" } },
					{ { "Fri" }, { "Demo day" } },
				}),
			}),
		}
	end
	return { ui.node("empty", { key = "notes-empty", title = "No notes yet" }) }
end

local function status_line(state: State): any?
	if state.listening then
		return ui.text({ ui.span("Listening…", "muted") })
	end
	if state.last_heard ~= nil then
		return ui.text({ ui.span('Heard: "' .. state.last_heard .. '"', "muted") })
	end
	return nil
end

local function view(state: State, _cx: any): any
	local children: { any } = {
		ui.node("tabs", {
			key = "tabs",
			active = state.page,
			items = {
				{ id = "today", label = LABELS.today },
				{ id = "week", label = LABELS.week },
				{ id = "notes", label = LABELS.notes },
			},
		}),
	}
	local rows = body(state)
	-- Scroll drops that many leading body rows; the body is short, so it stops at the last one.
	local first = math.min(state.scroll, math.max(0, #rows - 1)) + 1
	for i = first, #rows do table.insert(children, rows[i]) end
	local status = status_line(state)
	if status ~= nil then table.insert(children, status) end
	return { main = ui.col(children) }
end

tern.block.define("panel", {
	init = function(_cx: any, _args: { string }, saved: any): State
		local page = if type(saved) == "table" and type(saved.page) == "string" then saved.page else "today"
		if table.find(Apply.PAGES, page) == nil then page = "today" end
		return { page = page, scroll = 0, listening = false, last_heard = nil }
	end,
	view = view,
	title = function(_state: State): string?
		return "Life OS"
	end,
	key = function(state: State, key: any, _cx: any): boolean?
		local map = KEY_ACTIONS[key.name]
		if map == nil or key.ctrl or key.alt or key.meta then return false end
		local changed = Apply.apply(state, map.action, map.args)
		return if changed then true else false
	end,
	event = function(state: State, ev: any, _cx: any)
		if ev.ev == "select" and type(ev.item) == "string" then
			Apply.apply(state, "show_page", { page = ev.item })
		end
	end,
	save = function(state: State): any
		return { page = state.page }
	end,
})

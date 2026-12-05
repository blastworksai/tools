--!strict
-- Life OS panel block. A 300 ms timer reads the voice inbox, calls `Apply.apply`
-- on the open block's state and then `cx:render()`.
local ui = tern.ui
local Apply = require("./apply")
local VoiceInbox = require("./voice_inbox")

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

-- The one open panel the timer drives (the most recent one), by pane id.
local live_blocks: { [number]: { state: State, cx: any } } = {}
local latest_pane: number? = nil

tern.block.define("panel", {
	init = function(cx: any, _args: { string }, saved: any): State
		local page = if type(saved) == "table" and type(saved.page) == "string" then saved.page else "today"
		if table.find(Apply.PAGES, page) == nil then page = "today" end
		local state: State = { page = page, scroll = 0, listening = false, last_heard = nil }
		live_blocks[cx.pane] = { state = state, cx = cx }
		latest_pane = cx.pane
		return state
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

tern.on("pane_exited", function(ev: any)
	live_blocks[ev.pane] = nil
	if latest_pane == ev.pane then
		latest_pane = nil
		for pane in pairs(live_blocks) do latest_pane = pane end
	end
end)

-- Voice inbox wiring. Every host call stays far inside the 2 s budget: one
-- directory listing, at most 8 small files and one state read per tick.
local TICK_MS = 300
local HEARD_MS = 15000

local manifest_text: string = ""
local ok_manifest, text = pcall(tern.fs.read, "voice-commands.json")
if ok_manifest and type(text) == "string" then manifest_text = text end

local inbox = VoiceInbox.new({
	fs = tern.fs,
	kv = tern.kv,
	json = tern.json,
	known = VoiceInbox.known_from_manifest(tern.json, manifest_text),
})

local published_root: string? = nil
-- Opaque id of the last_heard seen, and when this clock first saw it.
local heard_id: number? = nil
local heard_first_seen: number = 0

local function publish_once(root: string)
	if published_root == root then return end
	if manifest_text ~= "" and inbox.publish_manifest(root, manifest_text) then
		published_root = root
	end
end

local function tick()
	local root = VoiceInbox.spool_root(tern.kv)
	if root == nil then return end
	publish_once(root)
	local pane = latest_pane
	local block = if pane ~= nil then live_blocks[pane] else nil
	if block == nil then return end
	local state, cx = block.state, block.cx
	local dirty = false
	inbox.poll(state, root, Apply.apply, function()
		dirty = true
	end)

	local read = inbox.read_state(root)
	local listening = read ~= nil and read.listening == true
	if state.listening ~= listening then
		state.listening = listening
		dirty = true
	end

	local now = tern.now()
	local heard = if read ~= nil then read.last_heard else nil
	if heard ~= nil and heard.at ~= heard_id then
		heard_id = heard.at
		heard_first_seen = now
		state.last_heard = heard.text
		dirty = true
	elseif heard ~= nil and state.last_heard ~= nil and now - heard_first_seen >= HEARD_MS then
		state.last_heard = nil
		dirty = true
	elseif heard == nil and heard_id ~= nil then
		heard_id = nil
		if state.last_heard ~= nil then
			state.last_heard = nil
			dirty = true
		end
	end
	if dirty then cx:render() end
end

local function periodic()
	local ok, err = pcall(tick)
	if not ok then tern.log.warn("lifeos tick: " .. tostring(err)) end
	tern.timer(TICK_MS, periodic)
end

-- Publish the manifest at host start when the spool is already chosen.
local start_root = VoiceInbox.spool_root(tern.kv)
if start_root ~= nil then publish_once(start_root) end
tern.timer(TICK_MS, periodic)

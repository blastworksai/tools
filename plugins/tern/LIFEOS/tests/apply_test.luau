--!strict
local root = ...
assert(type(root) == "string", "pass the plugin directory")
local chunk = assert(loadstring(tern.fs.read(root .. "/apply.luau"), "apply.luau"))
local Apply = chunk() :: any
local apply = Apply.apply

local function fresh(): any
	return { page = "today", scroll = 0, listening = false, last_heard = nil }
end

-- show_page
local s = fresh()
local changed, page = apply(s, "show_page", { page = "week" })
assert(changed == true and page == "week" and s.page == "week", "show_page week")
changed, page = apply(s, "show_page", { page = "week" })
assert(changed == false and page == nil, "show_page same page is unchanged")
changed = apply(s, "show_page", { page = "nope" })
assert(changed == false and s.page == "week", "unknown page leaves state")
changed = apply(s, "show_page", {})
assert(changed == false, "missing page arg")
changed = apply(s, "show_page", nil)
assert(changed == false, "nil args")

-- next/previous clamp
s = fresh()
changed, page = apply(s, "next_page", nil)
assert(changed and page == "week", "next from today")
changed, page = apply(s, "next_page", nil)
assert(changed and page == "notes", "next from week")
changed, page = apply(s, "next_page", nil)
assert(changed == false and s.page == "notes", "next clamps at notes")
apply(s, "previous_page", nil)
apply(s, "previous_page", nil)
assert(s.page == "today", "previous twice")
changed = apply(s, "previous_page", nil)
assert(changed == false and s.page == "today", "previous clamps at today")

-- scroll: stays inside the page; today has 2 rows (last position 1), week and notes 1 row (position 0)
s = fresh()
assert(apply(s, "scroll_up", nil) == false and s.scroll == 0, "scroll_up clamps at 0")
assert(apply(s, "scroll_down", nil) == true and s.scroll == 1, "scroll_down to the last position")
assert(apply(s, "scroll_down", nil) == false and s.scroll == 1, "scroll_down stops at the last position")
for _ = 1, 5 do apply(s, "scroll_down", nil) end
assert(s.scroll == 1, "repeated Down never passes the last position")
assert(apply(s, "scroll_up", nil) == true and s.scroll == 0, "one Up after repeated Down shows the previous row")
s = fresh()
s.page = "week"
assert(apply(s, "scroll_down", nil) == false and s.scroll == 0, "a one-row page does not scroll")
s.scroll = 5 -- a restored or corrupt offset is pulled back, and one Up still moves
assert(apply(s, "scroll_up", nil) == true and s.scroll == 0, "out-of-range offset is clamped by Up")
s = fresh()
s.scroll = 9
assert(apply(s, "scroll_down", nil) == true and s.scroll == 1, "out-of-range offset is clamped by Down")

-- scroll reset on page change
s = fresh()
s.scroll = 1
apply(s, "next_page", nil)
assert(s.scroll == 0, "scroll resets on next_page")
s.scroll = 0
s.page = "today"
s.scroll = 1
apply(s, "show_page", { page = "week" })
assert(s.scroll == 0, "scroll resets on show_page")
s.page = "today"
s.scroll = 1
apply(s, "show_page", { page = "today" })
assert(s.scroll == 1, "no reset when the page does not change")
s.page = "notes"
s.scroll = 0
apply(s, "next_page", nil)
assert(s.scroll == 0 and s.page == "notes", "no reset when clamped")

-- unknown action
s = fresh()
changed, page = apply(s, "dance", nil)
assert(changed == false and page == nil, "unknown action")
assert(s.page == "today" and s.scroll == 0, "unknown action leaves state")

return true

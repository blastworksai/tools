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

-- scroll
s = fresh()
assert(apply(s, "scroll_up", nil) == false and s.scroll == 0, "scroll_up clamps at 0")
assert(apply(s, "scroll_down", nil) == true and s.scroll == 1, "scroll_down step 1")
apply(s, "scroll_down", nil)
assert(s.scroll == 2, "scroll twice")
assert(apply(s, "scroll_up", nil) == true and s.scroll == 1, "scroll_up")

-- scroll reset on page change
s.scroll = 3
apply(s, "next_page", nil)
assert(s.scroll == 0, "scroll resets on next_page")
s.scroll = 2
apply(s, "show_page", { page = "today" })
assert(s.scroll == 0, "scroll resets on show_page")
s.scroll = 2
apply(s, "show_page", { page = "today" })
assert(s.scroll == 2, "no reset when the page does not change")
s.page = "notes"
s.scroll = 2
apply(s, "next_page", nil)
assert(s.scroll == 2, "no reset when clamped")

-- unknown action
s = fresh()
changed, page = apply(s, "dance", nil)
assert(changed == false and page == nil, "unknown action")
assert(s.page == "today" and s.scroll == 0, "unknown action leaves state")

return true

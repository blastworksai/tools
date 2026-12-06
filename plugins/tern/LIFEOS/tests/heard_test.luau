--!strict
-- Unit tests for heard.luau: the transcript and its 15 s expiry, kept apart from pane state.
local root = ...
assert(type(root) == "string", "pass the plugin directory")
local Heard = assert(loadstring(tern.fs.read(root .. "/heard.luau"), "heard.luau"))() :: any

local WINDOW = 15000
local function said(text: string, at: number): any
	return { listening = false, last_heard = { text = text, at = at, matched = true } }
end
local none: any = { listening = false }

-- shows a new transcript, drops it 15 s after first seen, and never brings the same id back
do
	local h = Heard.new(WINDOW)
	assert(h.observe(none, 0) == nil, "nothing heard")
	assert(h.observe(said("show week", 100), 1000) == "show week", "shown when first seen")
	assert(h.observe(said("show week", 100), 15999) == "show week", "still shown just before 15 s")
	assert(h.observe(said("show week", 100), 16000) == nil, "gone at 15 s")
	assert(h.observe(said("show week", 100), 20000) == nil, "the same id does not return")
	assert(h.observe(said("show notes", 101), 21000) == "show notes", "a new id shows again")
end

-- a failed read keeps both the text and the clock (it must not clear it or give it 15 more seconds)
do
	local h = Heard.new(WINDOW)
	assert(h.observe(said("show week", 100), 0) == "show week", "shown")
	assert(h.observe(nil, 5000) == "show week", "failed read keeps the text")
	assert(h.observe(said("show week", 100), 10000) == "show week", "same id after the failed read")
	assert(h.observe(nil, 15000) == nil, "expiry is measured from the first sighting, not the failed read")
	assert(h.observe(said("show week", 100), 15500) == nil, "same transcript is not shown a second time")
end

-- the result is not pane state: a panel opened later is handed the text that is still live
do
	local h = Heard.new(WINDOW)
	h.observe(said("show week", 100), 0)
	local second_panel: any = { last_heard = nil }
	second_panel.last_heard = h.observe(said("show week", 100), 7000)
	assert(second_panel.last_heard == "show week", "second panel gets the live transcript")
end

-- clearing the transcript on the voice side clears it here, and the clock restarts for a new id
do
	local h = Heard.new(WINDOW)
	h.observe(said("show week", 100), 0)
	assert(h.observe(none, 1000) == nil, "cleared by the voice side")
	assert(h.observe(said("show week", 100), 2000) == "show week", "an id seen again after a clear is new")
end

-- two different transcripts in the same second are two utterances: the second replaces the first and restarts the clock
do
	local h = Heard.new(WINDOW)
	assert(h.observe(said("show week", 100), 0) == "show week", "first shown")
	assert(h.observe(said("show notes", 100), 10000) == "show notes", "same at, new text replaces the shown text")
	assert(h.observe(said("show notes", 100), 24999) == "show notes", "expiry restarts from the new text's first sighting")
	assert(h.observe(said("show notes", 100), 25000) == nil, "gone 15 s after the second text")
	assert(h.observe(said("show notes", 100), 30000) == nil, "same at and text does not return")
	-- the first text expired before the second arrived: the second still shows
	local g = Heard.new(WINDOW)
	g.observe(said("show week", 100), 0)
	assert(g.observe(said("show week", 100), 16000) == nil, "first expired")
	assert(g.observe(said("show notes", 100), 17000) == "show notes", "new text at the same at shows after an expiry")
end

return true

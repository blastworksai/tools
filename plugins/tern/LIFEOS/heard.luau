--!strict
-- Tracks the last transcript the voice side reported. Pure module: the caller
-- passes the result of `read_state` and a monotonic clock in milliseconds.
--
-- An utterance is the pair (`last_heard.at`, `last_heard.text`); `at` is an opaque
-- integer. Any change of `at` or `text` is a new utterance: it shows its text and
-- restarts the clock. The text is dropped `window_ms` after this clock first saw that
-- utterance, and the same utterance never comes back.
-- A failed read (nil) changes nothing, so a partial `state.json` neither clears the
-- text nor restarts the clock. The result is the text to show, not pane state, so
-- any panel can draw it, including one opened while the text is on screen.
local M = {}

function M.new(window_ms: number): any
	local id: number? = nil
	local seen_text: string? = nil
	local text: string? = nil
	local first = 0
	local expired = false
	local self: any = {}

	function self.observe(read: any, now: number): string?
		if read ~= nil then
			local heard = read.last_heard
			if heard == nil then
				id, seen_text, text, expired = nil, nil, nil, false
			elseif heard.at ~= id or heard.text ~= seen_text then
				id, seen_text, text, first, expired = heard.at, heard.text, heard.text, now, false
			end
		end
		if text ~= nil and not expired and now - first >= window_ms then expired = true end
		if expired then return nil end
		return text
	end

	return self
end

return M

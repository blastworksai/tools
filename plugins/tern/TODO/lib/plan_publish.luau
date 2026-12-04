--!strict
-- The plan a TODO panel last detected, as the text of ONE hidden node in the panel's own view (key `plan-sync`).
-- The window reads that node through the pane surface (lib/plan_read), so it works wherever the session runs: plugin
-- KV is per machine, a pane surface is not. A failed read, a closed panel or a fresh start removes the plan, so a
-- window never syncs a stale success.
-- The text is JSON {v = 2, rev, open, set, on, plan?, too_large?}. `rev` changes whenever the plan changes (the window's
-- "already synced" gate compares it). `open`, `set` and `on` count the view's Open board, Settings and Turn on clicks:
-- the window acts when a count rises (cx.board, TODO Settings and the settings store are window-only), and a count
-- never moves `rev`, so a click never re-syncs.
-- v 1 (TODO 0.10.x) also carried a `wait` flag for publication waits; that road is gone, and plan_read refuses v 1.
-- A plan whose JSON passes LIMIT is never cut: the node carries `too_large` instead. Blastworks.ai; MIT.
local publication = {}

publication.KEY = "plan-sync"
publication.ROLE = "todo.plan"
publication.VERSION = 2
publication.LIMIT = 60000 -- bytes of node text; the surface read is capped at 64000 characters

export type Publisher = {
    publish: (plan: any?) -> (),
    clear: () -> (),
    requestOpen: () -> (),
    requestSettings: () -> (),
    requestTurnOn: () -> (),
    payload: () -> string,
}

function publication.new(encode: (value: any) -> string, now: () -> number): Publisher
    local encoded: string? = nil
    local rev = 0
    local open, settingsClicks, turnOn = 0, 0, 0
    local self = {} :: Publisher
    local function bump() rev = math.max(rev + 1, math.floor(now())) end
    function self.publish(plan: any?)
        local text = if plan then encode(plan) else nil
        if text == encoded then return end
        encoded = text
        bump()
    end
    -- A fresh start publishes nothing, whatever an earlier instance of this panel showed.
    function self.clear()
        encoded = nil
        bump()
    end
    function self.requestOpen() open += 1 end
    function self.requestSettings() settingsClicks += 1 end
    function self.requestTurnOn() turnOn += 1 end
    function self.payload(): string
        local head = '{"v":2,"rev":' .. string.format("%.0f", rev) .. ',"open":' .. string.format("%.0f", open)
            .. ',"set":' .. string.format("%.0f", settingsClicks) .. ',"on":' .. string.format("%.0f", turnOn)
        if encoded == nil then return head .. "}" end
        local text = head .. ',"plan":' .. encoded .. "}"
        if #text > publication.LIMIT then return head .. ',"too_large":true}' end
        return text
    end
    return self
end

return publication

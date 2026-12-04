-- The window and host lifecycles behind board sync, driven through the same libraries window.luau and host.luau call.
local settings = require("../lib/settings")
local sync_pane = require("../lib/sync_pane")
local selection = require("../lib/host_selection")
local sync_gate = require("../lib/sync_gate")
local sync_status = require("../lib/sync_status")
local function cand(pane, remote) return { pane = pane, label = "p" .. pane, remote = remote, live = true } end
local cands = { cand(1, false), cand(2, false) }
local ui = {
    el = function(tag, props) return { tag = tag, props = props } end,
    row = function(c) return { row = c } end, col = function(c) return { col = c } end,
    text = function(spans) return { text = spans } end, span = function(t) return t end, rule = function() return { rule = true } end,
}
local function flat(node, out)
    out = out or {}
    if type(node) ~= "table" then table.insert(out, tostring(node)); return out end
    if node.props and node.props.text then table.insert(out, node.props.text) end
    for _, key in { "col", "row", "text" } do for _, child in node[key] or {} do flat(child, out) end end
    return out
end
-- One shared plugin KV, as every window sees it.
local function sharedKv() local d = {}; return { get = function(k) return d[k] end, set = function(k, v) d[k] = v end } end
-- A window's settings pane, drawn the way window.luau paints it.
local function pane(kv, memo)
    local s = settings.load(kv)
    memo.observe(s, if s.attach then true else nil)
    return table.concat(flat(settings.draw(ui, s, settings.eligible(s, cands), nil, memo.extra(s, cands))), "\n")
end
-- A bare memo wired the way window.luau wires it (gate + repaint request + status clear).
local function newMemo() return sync_pane.new({ gate = sync_gate.new(), repaint = function() end, clear = function() end }) end
local function change(kv, act, value)
    local before = settings.load(kv)
    settings.save(kv, settings.apply(before, act, value, cands), before)
end

-- A window as window.luau builds it: the real status line (zero-delay repaint timers), memo and gate, a pane that
-- draws from them, and `tick` running the same start -> decide -> succeeded path as syncTick. `async = true` leaves a
-- pass pending (as the real board claim and read are) until `finish`, so a repaint can run before it completes.
local function windowFixture(kv)
    local f = { timers = {}, paints = 0, shown = "", async = false }
    f.gate = sync_gate.new()
    f.memo = sync_pane.new({ gate = f.gate, repaint = function() f.status.check() end, clear = function() f.status.set(nil) end })
    f.status = sync_status.new({
        timer = function(_ms, fn) table.insert(f.timers, fn) end,
        pane = function(_cx) return 9 end,
        paint = function(_cx, _pane) f.paints += 1; f.draw(); f.status.drawn() end,
        key = function() return f.memo.renderKey(settings.load(kv)) end,
    })
    function f.draw()
        local s = settings.load(kv)
        f.shown = table.concat(flat(settings.draw(ui, s, settings.eligible(s, cands), f.status.get(), f.memo.extra(s, cands))), "\n")
    end
    function f.flush() local queued = f.timers; f.timers = {}; for _, fn in queued do fn({}) end end
    f.syncs = 0
    function f.finish()
        local p = f.pending; f.pending = nil; f.busy = false
        f.memo.succeeded(p.attach, p.key, p.rev, p.gen, 0, p.now, p.title, "/boards/" .. p.title .. ".md")
        f.status.set("Board \"" .. p.title .. "\" synced \xc2\xb7 0 change(s)")
    end
    -- session -> { panel, entry | read, title } for sessions whose view is open; a session missing from it has no view.
    function f.tick(views, now)
        local s = settings.load(kv)
        local target
        for _, c in settings.eligible(s, cands) do if c.pane == s.attach then target = c end end
        local on = f.memo.start(s, target) -- before every early return, as syncTick does
        if not on or f.busy then return end
        local v = target and views[target.pane]
        local read = if v then (v.read or (if v.entry then { kind = "entry", entry = v.entry } else { kind = "waiting" })) else nil
        local verdict, detail = f.memo.decide(s, target, if v then "match" else "none", if v then v.panel else nil, read, now, false)
        if verdict == "blocked" then f.status.set(detail); return end
        if verdict == "skip" then return end
        f.syncs += 1
        f.pending = { attach = target.pane, key = detail, rev = v.entry.rev, gen = f.gate.generation(), now = now, title = v.title }
        f.busy = true
        if not f.async then f.finish() end
    end
    return f
end
local function planOf(id)
    return { schema = 2, plan_id = id, title = id, current = "impl", checkpoints = {
        { id = "ui", text = "UI", state = "active", tasks = { { id = "impl", text = "Implement", state = "active", items = {
            { id = "impl-step", kind = "step", text = "Do it", state = "pending" } } } } } } }
end

return {
    {"a board that is gone because another window moved the attachment is repainted away even when the blocker text is identical", function()
        local kv = sharedKv()
        change(kv, "glitch", "on"); change(kv, "sync", "on"); change(kv, "attach", "1")
        local a = windowFixture(kv)
        local x = { panel = 10, entry = { rev = 1, plan = planOf("plan-0123456789ab") }, title = "Plan X" }
        a.tick({ [1] = x }, 1000)
        a.draw()
        assert(a.shown:find("Plan X", 1, true) and a.shown:find("Open board", 1, true), a.shown)
        -- X's plan is no longer readable: the blocker is the no-plan notice; the cached board stays beside it.
        a.tick({ [1] = { panel = 10, entry = nil, title = "Plan X" } }, 2000); a.flush(); a.draw()
        assert(a.status.get():find("No plan has been detected in this session yet", 1, true), tostring(a.status.get()))
        assert(a.shown:find("Open board", 1, true), a.shown)
        change(kv, "attach", "2") -- window B selects unpublished Y
        a.tick({ [2] = { panel = 11, entry = nil, title = "Plan Y" } }, 3000) -- same blocker text as before
        local before = a.paints
        a.flush()
        assert(a.paints > before, "the stale board was never repainted away")
        assert(not a.shown:find("Plan X", 1, true) and not a.shown:find("Open board", 1, true), a.shown)
    end},
    {"returning to an unchanged, previously synced session brings its board and success status back", function()
        local kv = sharedKv()
        change(kv, "glitch", "on"); change(kv, "sync", "on"); change(kv, "attach", "1")
        local a = windowFixture(kv)
        local x = { panel = 10, entry = { rev = 1, plan = planOf("plan-0123456789ab") }, title = "Plan X" }
        a.tick({ [1] = x }, 1000)
        assert(a.syncs == 1)
        a.tick({ [1] = x }, 2000)
        assert(a.syncs == 1, "an unchanged revision must not sync again")
        change(kv, "attach", "2")
        a.tick({ [2] = { panel = 11, entry = nil, title = "Plan Y" } }, 3000) -- blocker for unpublished Y
        change(kv, "attach", "1") -- X again, its plan unchanged
        a.tick({ [1] = x }, 4000)
        assert(a.syncs == 2, "the revision gate still matched: the board was never restored")
        a.flush(); a.draw()
        assert(a.status.get():find("synced", 1, true), tostring(a.status.get()))
        assert(a.shown:find("Board: Plan X", 1, true) and a.shown:find("Open board", 1, true), a.shown)
    end},
    {"a view that closes and returns for the same session restores the success status", function()
        local kv = sharedKv()
        change(kv, "glitch", "on"); change(kv, "sync", "on"); change(kv, "attach", "1")
        local a = windowFixture(kv)
        local x = { panel = 10, entry = { rev = 1, plan = planOf("plan-0123456789ab") }, title = "Plan X" }
        a.tick({ [1] = x }, 1000)
        a.tick({}, 2000) -- the view is closed: "No plan view is open"
        assert(a.status.get():find("No plan view", 1, true))
        a.tick({ [1] = x }, 3000) -- reopened, plan unchanged
        assert(a.syncs == 2 and a.status.get():find("synced", 1, true), tostring(a.status.get()))
    end},
    {"another window moving the shared attachment never leaves this window showing the old session's board", function()
        local kv = sharedKv()
        change(kv, "glitch", "on"); change(kv, "sync", "on"); change(kv, "attach", "1")
        local a = newMemo()
        a.record(1, "Plan X", "/boards/x.md")
        local shown = pane(kv, a)
        assert(shown:find("Board: Plan X", 1, true) and shown:find("Open board", 1, true))
        change(kv, "attach", "2") -- window B attaches session 2, which has no plan yet
        local after = pane(kv, a)
        assert(not after:find("Plan X", 1, true) and not after:find("Open board", 1, true), after)
        assert(a.boardFor(settings.load(kv)) == nil)
        change(kv, "attach", "1") -- back to session 1: its board is shown again only after this window syncs it again
        assert(not pane(kv, a):find("Open board", 1, true))
        a.record(1, "Plan X", "/boards/x.md")
        assert(pane(kv, a):find("Board: Plan X", 1, true))
    end},
    {"a closed attachment forgets the board, and sync turned off hides it", function()
        local kv = sharedKv()
        change(kv, "glitch", "on"); change(kv, "sync", "on"); change(kv, "attach", "1")
        local a = newMemo()
        a.record(1, "Plan X", "/boards/x.md")
        a.observe(settings.load(kv), nil) -- the attached session closed
        assert(a.boardFor(settings.load(kv)) == nil)
        a.record(1, "Plan X", "/boards/x.md")
        change(kv, "sync", "off")
        assert(a.boardFor(settings.load(kv)) == nil)
    end},
    {"sync is a source switch now: the view polls only while visible, whatever the sync setting", function()
        local kv = sharedKv()
        change(kv, "glitch", "on"); change(kv, "attach", "1") -- sync Off
        assert(settings.sources(settings.load(kv)).sync == false and settings.sources(settings.load(kv)).plan == true)
        change(kv, "sync", "on")
        assert(settings.sources(settings.load(kv)).sync == true)
        change(kv, "glitch", "off") -- sync needs Glitch: no plan is detected for the board
        assert(settings.sources(settings.load(kv)).sync == false and settings.mode(settings.load(kv)) ~= "glitch-sync")
        -- Visibility alone keeps a host polling; sync On or Off never does (lib/host_selection).
        local view = {}
        assert(not selection.isVisible(view, 1000))
        selection.renewVisible(view, "w1", 1000)
        assert(selection.isVisible(view, 1000 + selection.VISIBLE_MS) and not selection.isVisible(view, 1001 + selection.VISIBLE_MS))
    end},
    {"the missing-view blocker tells the owner what to do", function()
        local s = { glitch = true, sync = true, board = true, attach = 1 }
        local msg = settings.syncBlocker(s, cand(1, false), "none", false)
        assert(msg:find("Pick the session again in TODO Settings", 1, true), msg)
    end},
    {"an async pass whose status text repeats still repaints the restored board (repaint ran before it finished)", function()
        local kv = sharedKv()
        change(kv, "glitch", "on"); change(kv, "sync", "on"); change(kv, "attach", "1")
        local a = windowFixture(kv)
        local x = { panel = 10, entry = { rev = 1, plan = planOf("plan-0123456789ab") }, title = "Plan X" }
        a.tick({ [1] = x }, 1000); a.flush(); a.draw()
        assert(a.shown:find("Open board", 1, true) and a.status.get():find("synced", 1, true), a.shown)
        -- another window's work makes this one forget its board while the success text stays on screen
        a.memo.forget(); a.status.check(); a.flush()
        assert(not a.shown:find("Open board", 1, true), "the forgotten board was not repainted away")
        local same = a.status.get()
        -- the pass runs again, asynchronously: the repaint happens BEFORE it completes
        a.gate.reset(); a.async = true
        a.tick({ [1] = x }, 2000)
        a.flush()
        assert(a.pending and not a.shown:find("Open board", 1, true))
        a.finish() -- records the board; the status text is identical to the one already shown
        assert(a.status.get() == same, "the test needs an identical success text")
        a.flush()
        assert(a.shown:find("Board: Plan X", 1, true) and a.shown:find("Open board", 1, true), "restored board stayed invisible: " .. a.shown)
    end},
    {"another window turning sync Off clears the board and the success line here at the next tick, even mid-pass", function()
        local kv = sharedKv()
        change(kv, "glitch", "on"); change(kv, "sync", "on"); change(kv, "attach", "1")
        local a = windowFixture(kv)
        local x = { panel = 10, entry = { rev = 1, plan = planOf("plan-0123456789ab") }, title = "Plan X" }
        a.tick({ [1] = x }, 1000); a.flush(); a.draw()
        assert(a.shown:find("Open board", 1, true) and a.shown:find("synced", 1, true))
        change(kv, "sync", "off") -- window B
        a.tick({ [1] = x }, 2000); a.flush()
        assert(not a.shown:find("Open board", 1, true) and not a.shown:find("synced", 1, true) and not a.shown:find("Plan X", 1, true), a.shown)
        assert(a.status.get() == nil)
        -- turning it on again repeats the pass: nothing remembered from before survives
        change(kv, "sync", "on")
        local before = a.syncs
        a.tick({ [1] = x }, 2500)
        assert(a.syncs == before + 1, "the revision gate still matched after sync was off")
        -- and with a pass still running (busy returns early too)
        a.async = true; a.gate.reset(); a.tick({ [1] = x }, 3000)
        assert(a.busy)
        change(kv, "sync", "off")
        a.tick({ [1] = x }, 4000); a.flush()
        assert(not a.shown:find("Open board", 1, true) and a.status.get() == nil, a.shown)
    end},
    {"a closed pane drops its view instance and withdraws its plan", function()
        local view = { panel = 5 }
        local instances, withdrawn = { [5] = view }, 0
        local publish = function(_state, plan) if plan == nil then withdrawn += 1 end end
        assert(selection.live(view, instances, { { pane = 5, program = "todo.list" } }, "todo.list", publish) == true)
        assert(instances[5] == view)
        assert(selection.live(view, instances, { { pane = 6, program = "todo.list" } }, "todo.list", publish) == false)
        assert(instances[5] == nil and withdrawn == 1, "the closed pane's entry leaked")
    end},
    {"only the window's sync-wake action re-reads the pane", function()
        assert(selection.wakeEvent({ ev = "action", id = "main", act = "sync-wake", value = "" }))
        assert(not selection.wakeEvent({ ev = "action", id = "main", act = "sync-wait", value = "on" }))
        assert(not selection.wakeEvent({ ev = "key", id = "main", act = "sync-wake" }))
    end},
}

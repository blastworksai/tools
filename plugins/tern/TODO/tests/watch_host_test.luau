-- The host's pane watcher (lib/host_selection watcher), driven with a fake runner, clock and timers: the same
-- functions host.luau wires to tern.process.run, tern.timer and the hidden plan-sync node. Blastworks.ai; MIT.
local selection = require("../lib/host_selection")
local plan_view = require("../lib/plan_view")
local plan_publish = require("../lib/plan_publish")
local attach = require("../lib/attach")
local sections = require("../lib/sections")

local function planOf(id)
    return { schema = 2, plan_id = id, title = id, current = "impl", checkpoints = {
        { id = "ui", text = "UI", state = "active", tasks = { { id = "impl", text = "Implement", state = "active", items = {
            { id = "impl-step", kind = "step", text = "Do it", state = "pending" } } } } } } }
end
-- A closed reader result (bin/adapters/CONTRACT.md) as watch.py prints it.
local function out(fields)
    local value = { status = "ok", adapter = "claude", session_ref = "S1", proof = "exact",
        todos = { status = "ok", items = { { text = "Write the test", state = "active" } } },
        plan = { status = "none", path = nil, label = nil, view = nil }, observed_at = "2026-12-04T10:00:00Z",
        agent = { pid = 5000, birth = "linux:b:1", owner = "claudekk" }, board = nil }
    for key, v in fields or {} do value[key] = v end
    return value
end
local function detected(plan)
    return { status = "ok", path = "/glitch/plans/x.md", label = "Executing", view = { kind = "checkpoints", plan = plan } }
end
local function result(value) return { status = 0, stdout = tern.json.encode(value), stderr = "", timed_out = false } end

local FULL = "linux:0123abcd-4567-89ef-0123-456789abcdef:111"
local DEFAULT = { glitch = true, board = true, cross = false }
-- One view's host state wired to fakes. `f.runs` holds every pending read {argv, done}; nothing completes until
-- the test calls f.finish(index, value).
local function fixture(pid, birth)
    local f = { runs = {}, timers = {}, published = {}, changes = 0, clock = 1000, alive = true, births = {} }
    f.state = { pane_pid = pid, pane_birth = birth }
    f.births[pid or 0] = birth
    f.watcher = selection.watcher(f.state, {
        run = function(arguments, done) table.insert(f.runs, { argv = arguments, done = done }) end,
        timer = function(ms, fn) table.insert(f.timers, { ms = ms, fn = fn }) end,
        now = function() return f.clock end,
        decode = function(text) return tern.json.decode(text) end,
        live = function() return f.alive end,
        changed = function() f.changes += 1 end,
        publish = function(plan) table.insert(f.published, plan or false) end,
        birth = function(p) return f.births[p] end,
        script = "/plugin/bin/watch.py",
    }, plan_view.validate)
    function f.finish(index, value) f.runs[index].done(if value == nil then nil else result(value), nil) end
    -- Fire every timer that is due now (each poll tick re-arms itself once).
    function f.fire()
        local due = f.timers; f.timers = {}
        for _, t in due do t.fn() end
    end
    function f.lease(rid, prefs, board) f.watcher.lease(rid or "w1", prefs or DEFAULT, board) end
    return f
end
local function has(argv, word, value)
    for index, w in argv do if w == word and (value == nil or argv[index + 1] == value) then return true end end
    return false
end

return {
    {"a view no window has configured yet follows the defaults: cross-account reading On, so the first read asks sudo -n", function()
        assert(selection.DEFAULT_PREFS.cross == true)
        assert(has(selection.watchArgs("/plugin/bin/watch.py", 4242, nil, selection.DEFAULT_PREFS.cross, true, nil), "--cross-account", "on"))
    end},
    {"watch: nothing is read until a window says the view is visible; then one read per tick", function()
        local f = fixture(4242, "linux:111")
        f.watcher.kick()
        assert(#f.runs == 0, "polled with no visibility lease")
        f.lease()
        assert(#f.runs == 1 and f.runs[1].argv[2] == "/plugin/bin/watch.py" and has(f.runs[1].argv, "--pane-pid", "4242"))
        assert(#f.timers == 1 and f.timers[1].ms == selection.POLL_MS)
        f.finish(1, out())
        f.clock += 2000; f.lease(); f.fire()
        assert(#f.runs == 2, "the 2 s tick did not read again")
    end},
    {"watch: the poll stops when no window renews its lease, and restarts on the next lease", function()
        local f = fixture(4242, "linux:111")
        f.lease()
        f.finish(1, out())
        for _ = 1, 2 do f.clock += selection.POLL_MS; f.fire(); f.finish(#f.runs, out()) end
        local reads = #f.runs
        f.clock += selection.VISIBLE_MS + 1; f.fire()
        assert(#f.runs == reads and #f.timers == 0 and f.state.polling == false, "a hidden view kept polling")
        f.clock += 60000; f.fire()
        assert(#f.runs == reads)
        f.lease("w2")
        assert(#f.runs == reads + 1, "a fresh lease did not restart the poll")
    end},
    {"watch: two windows' leases keep ONE poller; each renewal refreshes it", function()
        local f = fixture(4242, "linux:111")
        f.lease("winA"); f.lease("winB"); f.lease("winA")
        assert(#f.runs == 1 and #f.timers == 1, "a second window started a second poll chain")
        f.finish(1, out())
        -- window A stops showing it; window B keeps renewing
        for _ = 1, 5 do f.clock += selection.POLL_MS; f.lease("winB"); f.fire(); if f.state.reading then f.finish(#f.runs, out()) end end
        assert(#f.timers == 1 and #f.runs == 6, "one chain, one read per tick: " .. #f.runs)
    end},
    {"watch: one read in flight per attachment; a slow read is never doubled", function()
        local f = fixture(4242, "linux:111")
        f.lease()
        f.clock += selection.POLL_MS; f.fire()
        f.clock += selection.POLL_MS; f.fire()
        assert(#f.runs == 1, "a second read started while the first was running")
        f.finish(1, out())
        f.clock += selection.POLL_MS; f.fire()
        assert(#f.runs == 2)
    end},
    {"generation guard: a result from before a reattach is dropped; the view and sync node were cleared first", function()
        local f = fixture(4242, "linux:111")
        f.lease()
        f.watcher.reattach()
        assert(f.published[#f.published] == false, "the sync node was not cleared on reattach")
        assert(#f.runs == 2, "the reattach did not look again at once")
        f.finish(1, out({ plan = detected(planOf("plan-0123456789ab")) })) -- the OLD read
        assert(f.state.watch == nil and f.published[#f.published] == false, "a stale result reached the view or the sync node")
        f.finish(2, out({ session_ref = "S2" }))
        assert(f.state.watch.session_ref == "S2")
    end},
    {"generation guard: a cross-account change drops the in-flight result and reads again with the new setting", function()
        local f = fixture(4242, "linux:111")
        f.lease()
        f.finish(1, out())
        f.clock += selection.POLL_MS; f.fire()
        assert(not has(f.runs[2].argv, "--cross-account"))
        local before = #f.published
        f.lease("w1", { glitch = true, board = true, cross = true })
        assert(f.state.watch == nil and f.published[before + 1] == false, "the setting change did not clear the view first")
        assert(#f.runs == 3 and has(f.runs[3].argv, "--cross-account", "on"))
        f.finish(2, out({ status = "sudo_not_enabled", session_ref = nil, proof = nil })) -- read with the OLD setting
        assert(f.state.watch == nil, "a result read with the old cross-account setting was shown")
        f.finish(3, out())
        assert(f.state.watch.status == "ok")
    end},
    {"cross-account and board flag mapping: On adds the flag, Off adds nothing", function()
        local on = selection.watchArgs("/w.py", 7, nil, true, true)
        local off = selection.watchArgs("/w.py", 7, nil, false, false)
        assert(table.concat(on, " ") == "-I /w.py --pane-pid 7 --cross-account on --board on", table.concat(on, " "))
        assert(table.concat(off, " ") == "-I /w.py --pane-pid 7", table.concat(off, " "))
        local f = fixture(9, "linux:1")
        f.lease("w1", { glitch = false, board = false, cross = true })
        assert(has(f.runs[1].argv, "--cross-account", "on") and not has(f.runs[1].argv, "--board"))
        local g = fixture(9, "linux:1")
        g.lease("w1", { glitch = false, board = true, cross = false })
        assert(has(g.runs[1].argv, "--board", "on"), "the board setting did not reach watch.py")
    end},
    {"hint: passed back only after an exact proof, for the same pane process, and only while results stay readable", function()
        local f = fixture(4242, "linux:111")
        f.lease()
        assert(not has(f.runs[1].argv, "--hint"), "a hint before any proof")
        f.finish(1, out({ adapter = "kimi", session_ref = "K1", proof = "exact" }))
        f.clock += selection.POLL_MS; f.fire()
        assert(has(f.runs[2].argv, "--hint", "K1") and has(f.runs[2].argv, "--hint-pid", "5000")
            and has(f.runs[2].argv, "--hint-birth", "linux:b:1"), "the hint went back without its agent process")
        f.finish(2, out({ adapter = "kimi", session_ref = "K1", proof = "last_seen" })) -- idle: the hint was accepted
        f.clock += selection.POLL_MS; f.fire()
        assert(has(f.runs[3].argv, "--hint", "K1"), "a last_seen answer must keep the hint")
        f.finish(3, out({ status = "no_agent", adapter = nil, session_ref = nil, proof = nil })) -- the agent quit
        f.clock += selection.POLL_MS; f.fire()
        assert(not has(f.runs[4].argv, "--hint"), "the hint outlived the agent")
    end},
    {"hint: another adapter, another agent process or another birth never gets it", function()
        local hint = selection.nextHint(nil, out({ adapter = "kimi", session_ref = "K1" }))
        assert(hint and hint.ref == "K1" and hint.pid == 5000 and hint.birth == "linux:b:1")
        assert(selection.nextHint(hint, out({ adapter = "grok", session_ref = "K1", proof = "last_seen" })) == nil, "another adapter")
        assert(selection.nextHint(hint, out({ adapter = "kimi", session_ref = "K9", proof = "last_seen" })) == nil, "a last_seen of another ref")
        assert(selection.nextHint(hint, out({ adapter = "kimi", session_ref = "K1", proof = "last_seen",
            agent = { pid = 5001, birth = "linux:b:1" } })) == nil, "another agent pid")
        local anonymous = out({ adapter = "kimi" }); anonymous.agent = nil
        assert(selection.nextHint(nil, anonymous) == nil, "no agent named: nothing to bind to")
        for _, status in { "error", "ambiguous", "session_unknown", "sudo_refused" } do
            assert(selection.nextHint(hint, out({ status = status, adapter = "kimi", session_ref = "K1", proof = nil })) == nil, status)
        end
        -- a fresh attach to another pane process forgets it
        local f = fixture(4242, "linux:111")
        f.lease(); f.finish(1, out({ adapter = "kimi", session_ref = "K1" }))
        f.births[5151] = "linux:aaaa:999"
        f.watcher.attach(5151, "linux:aaaa:999")
        assert(not has(f.runs[#f.runs].argv, "--hint") and has(f.runs[#f.runs].argv, "--pane-pid", "5151"))
    end},
    {"a reused pane pid (another birth) is never followed: the view says the pane ended and stops", function()
        local f = fixture(4242, "linux:111")
        f.lease(); f.finish(1, out())
        f.births[4242] = "linux:777"
        f.clock += selection.POLL_MS; f.fire()
        assert(#f.runs == 1, "watch.py ran against a reused pid")
        assert(f.state.ended and f.state.error == selection.PANE_ENDED and f.state.watch == nil)
        f.clock += selection.POLL_MS; f.lease(); f.fire()
        assert(#f.runs == 1 and #f.timers == 0)
    end},
    {"watch: the pane birth travels to watch.py as --pane-birth, and only when known", function()
        local f = fixture(4242, "linux:111")
        f.lease()
        assert(has(f.runs[1].argv, "--pane-birth", "linux:111"), "the birth never reached watch.py")
        assert(not has(selection.watchArgs("/w.py", 7, nil, false, false), "--pane-birth"))
        assert(not has(selection.watchArgs("/w.py", 7, nil, false, false, ""), "--pane-birth"))
        assert(has(selection.watchArgs("/w.py", 7, nil, false, false, "linux:5"), "--pane-birth", "linux:5"))
    end},
    {"watch: a result is dropped when the pane pid was reused while watch.py ran", function()
        local f = fixture(4242, "linux:111")
        f.lease()
        assert(#f.runs == 1)
        f.births[4242] = "linux:777" -- the pane exits and Linux hands its pid to another process mid-read
        f.finish(1, out())
        assert(f.state.ended and f.state.error == selection.PANE_ENDED, "a reused pid's result was accepted")
        assert(f.state.watch == nil and f.published[#f.published] == false, "its result stayed on screen or in the sync node")
    end},
    {"watch: a birth unknown at attach is never adopted later: the view stays closed to reads", function()
        local f = fixture(4242, nil)
        f.births[4242] = ""
        f.watcher.attach(4242, "")
        assert(f.state.ended and f.state.error == selection.PANE_UNVERIFIED, "an unverifiable pane was accepted")
        f.births[4242] = FULL
        f.lease()
        for _ = 1, 3 do f.clock += selection.POLL_MS; f.lease(); f.fire() end
        assert(#f.runs == 0 and f.state.pane_birth == "", "a later birth was adopted or the pane was read")
        -- a birth that is not whole (no boot id) proves nothing either
        local g = fixture(4242, nil)
        g.watcher.attach(4242, "linux:111")
        g.lease()
        assert(#g.runs == 0 and g.state.error == selection.PANE_UNVERIFIED)
    end},
    {"watch: a full birth attaches and is sent whole as --pane-birth", function()
        local f = fixture(4242, nil)
        f.births[4242] = FULL
        f.watcher.attach(4242, FULL)
        assert(not f.state.ended and f.state.error == nil)
        f.lease()
        assert(#f.runs == 1 and has(f.runs[1].argv, "--pane-birth", FULL))
    end},
    {"watch: restore drops a save with an empty or partial birth, with a notice", function()
        for _, birth in { "", "linux:111", "darwin:1:2" } do
            local r = selection.restoreWatch({ schema = 3, pane_pid = 4242, pane_birth = birth })
            assert(r.notice == selection.UNVERIFIED_NOTICE and r.pane_pid == nil, "a save with birth '" .. birth .. "' was restored")
        end
        -- an absent birth field is a drop on Linux too; only a host without births (not Linux) may restore without one
        local absent = selection.restoreWatch({ schema = 3, pane_pid = 4242 }, true)
        assert(absent.notice == selection.UNVERIFIED_NOTICE and absent.pane_pid == nil, "a save with no birth was restored on Linux")
        assert(selection.restoreWatch({ schema = 3, pane_pid = 4242 }).notice == selection.UNVERIFIED_NOTICE, "the default is strict")
        local elsewhere = selection.restoreWatch({ schema = 3, pane_pid = 4242 }, false)
        assert(elsewhere.pane_pid == 4242 and elsewhere.notice == nil)
        local whole = selection.restoreWatch({ schema = 3, pane_pid = 4242, pane_birth = FULL })
        assert(whole.pane_pid == 4242 and whole.pane_birth == FULL and whole.notice == nil)
        -- the notice itself is not saved again
        assert(selection.restoreWatch(selection.saveWatch({ notice = selection.UNVERIFIED_NOTICE })).notice == nil)
    end},
    {"plan_publish is fed from a detected checkpoints plan, and only that, only with Glitch on", function()
        local plan = planOf("plan-0123456789ab")
        assert(selection.syncPlan(out({ plan = detected(plan) }), true, plan_view.validate) == plan)
        assert(selection.syncPlan(out({ plan = detected(plan) }), false, plan_view.validate) == nil, "Glitch off")
        local outline = { status = "ok", path = "/p.md", label = "Executing", view = { kind = "outline", title = "T", start_here = {}, checkpoints = {}, progress = {} } }
        assert(selection.syncPlan(out({ plan = outline }), true, plan_view.validate) == nil, "an outline is not checkpoint state")
        assert(selection.syncPlan(out({ plan = detected({ schema = 2, plan_id = "x", title = "T", checkpoints = {} }) }), true, plan_view.validate) == nil, "invalid block")
        assert(selection.syncPlan(out({ status = "sudo_refused", plan = detected(plan) }), true, plan_view.validate) == nil)
        -- end to end: the watcher's publish carries it into the real plan-sync node
        local node = plan_publish.new(tern.json.encode, function() return 5 end)
        local f = fixture(4242, "linux:111")
        f.lease()
        f.finish(1, out({ plan = detected(plan) }))
        local last = f.published[#f.published]
        assert(type(last) == "table" and last.plan_id == "plan-0123456789ab", "the detected plan never reached the sync node")
        node.publish(last)
        local text = tern.json.decode(node.payload())
        assert(text.v == 2 and text.plan.plan_id == "plan-0123456789ab" and text.wait == nil)
        -- the plan goes away (a session without a plan): the node is cleared
        f.clock += selection.POLL_MS; f.fire(); f.finish(2, out())
        assert(f.published[#f.published] == false)
    end},
    {"a new agent session clears the view and the sync node before its own result is shown", function()
        local f = fixture(4242, "linux:111")
        f.lease()
        f.finish(1, out({ session_ref = "S1", plan = detected(planOf("plan-0123456789ab")) }))
        f.state.checkpoint = { plan_id = "plan-0123456789ab", checkpoint_id = "ui" }
        local gen = f.state.attach_gen
        f.clock += selection.POLL_MS; f.fire()
        local before = #f.published
        f.finish(2, out({ session_ref = "S2" })) -- /clear: a new session, no plan
        assert(f.published[before + 1] == false and f.state.checkpoint == nil and f.state.attach_gen == gen + 1)
        assert(f.state.watch.session_ref == "S2")
    end},
    {"a failed or unreadable watcher answer is a visible error code, never a silent empty", function()
        local decode = function(text) return tern.json.decode(text) end
        assert(selection.outcome(nil, "no python", decode).error_code == "reader_failed")
        assert(selection.outcome({ status = -1, stdout = "", stderr = "", timed_out = true }, nil, decode).error_code == "reader_timeout")
        assert(selection.outcome({ status = 0, stdout = "not json", stderr = "", timed_out = false }, nil, decode).error_code == "bad_output")
        assert(selection.outcome({ status = 0, stdout = '{"status":"made_up"}', stderr = "", timed_out = false }, nil, decode).error_code == "bad_output")
        assert(selection.outcome(result(out()), nil, decode).status == "ok")
    end},
    {"a 0.10.x saved binding is dropped with a one-time notice; the new save is schema 3", function()
        for _, old in { { schema = 2, source = { path = "/p.md", publication = { pid = 1 } }, plan_id = "plan-abc" },
            { schema = 2, discover_pid = 4242, birth = "linux:boot:1", leases = { "w1" } }, { schema = 1 } } do
            local r = selection.restoreWatch(old)
            assert(r.notice == selection.LEGACY_NOTICE and r.pane_pid == nil, "an old save was misread")
        end
        local saved = selection.saveWatch({ pane_pid = 4242, pane_birth = FULL, label = "Local · host" })
        assert(saved.schema == 3)
        local r = selection.restoreWatch(saved)
        assert(r.pane_pid == 4242 and r.pane_birth == FULL and r.label == "Local · host" and r.notice == nil)
        -- after the notice the view saves an empty schema 3: the next reload shows nothing old and no notice again
        local again = selection.restoreWatch(selection.saveWatch({ notice = selection.LEGACY_NOTICE }))
        assert(again.notice == nil and again.pane_pid == nil)
        assert(next(selection.restoreWatch(nil)) == nil)
        assert(selection.restoreWatch({ schema = 3, pane_pid = -4 }).pane_pid == nil)
    end},
    {"the lease event carries the requester, the three settings and a bounded board summary", function()
        local decode = function(text) return tern.json.decode(text) end
        local function ev(value) return { ev = "action", id = "main", act = "todo-lease", value = tern.json.encode(value) } end
        local l = selection.leaseEvent(ev({ r = "ab-12", g = true, b = false, x = true, bd = { path = "/w/TODO.md", remote = false, lanes = { { title = "Doing", count = 2 } } } }), decode)
        assert(l and l.rid == "ab-12" and l.prefs.glitch and not l.prefs.board and l.prefs.cross and l.board.lanes[1].count == 2)
        assert(selection.leaseEvent(ev({ r = "bad id!", g = true, b = true, x = false }), decode) == nil)
        assert(selection.leaseEvent(ev({ r = "w1", g = "yes", b = true, x = false }), decode) == nil)
        assert(selection.leaseEvent({ ev = "action", id = "main", act = "sync-wait", value = "on:w1" }, decode) == nil, "the old wait lease is not a visibility lease")
        assert(selection.leaseEvent({ ev = "action", id = "main", act = "todo-lease", value = string.rep("x", 16001) }, decode) == nil)
    end},
    {"window visibility: only TODO views in the focused pane's tab, not parked, not behind a zoomed pane", function()
        local panes = {
            { pane = 1, tab = 10, kind = "agent" }, { pane = 2, tab = 10, block = "todo.list" },
            { pane = 3, tab = 11, block = "todo.list" }, { pane = 4, block = "todo.list", parked = true },
            { pane = 5, tab = 10, block = "other.list" },
        }
        local layout = { tab = 10, root = {}, floats = {}, zoomed = false, focus = 1 }
        assert(table.concat(attach.visibleViews(panes, 1, layout, "todo.list"), ",") == "2")
        assert(table.concat(attach.visibleViews(panes, 3, nil, "todo.list"), ",") == "3")
        assert(#attach.visibleViews(panes, nil, nil, "todo.list") == 0, "no focused pane: nothing is shown")
        layout.zoomed = true
        assert(#attach.visibleViews(panes, 1, layout, "todo.list") == 0, "a zoomed agent pane hides the view")
        layout.focus = 2
        assert(table.concat(attach.visibleViews(panes, 2, layout, "todo.list"), ",") == "2")
    end},
    {"hint: dropped when the agent's birth changes, even in the same pane (an agent restarted in the gap)", function()
        local f = fixture(4242, "linux:111")
        f.lease()
        f.finish(1, out({ adapter = "kimi", session_ref = "K1", proof = "exact" }))
        f.clock += selection.POLL_MS; f.fire()
        assert(has(f.runs[2].argv, "--hint-birth", "linux:b:1"))
        -- same pane pid and birth, same adapter and ref, but a new agent process birth answering last_seen
        f.finish(2, out({ adapter = "kimi", session_ref = "K1", proof = "last_seen", agent = { pid = 5000, birth = "linux:b:2", owner = "claudekk" } }))
        assert(f.state.hint == nil, "the hint survived an agent restart")
        f.clock += selection.POLL_MS; f.fire()
        assert(not has(f.runs[3].argv, "--hint"), "the old hint went to the new agent process")
        assert(f.state.pane_pid == 4242 and not f.state.ended, "the pane itself did not change")
    end},
    {"owner: the agent's account from watch.py reaches the sudo sentences", function()
        local f = fixture(4242, "linux:111")
        f.lease()
        f.finish(1, out({ status = "sudo_not_enabled", session_ref = nil, proof = nil, todos = { status = "none", items = {} },
            agent = { pid = 5000, birth = "linux:b:1", owner = "claudekk" } }))
        local input = selection.viewInput(f.state)
        assert(input.owner == "claudekk")
        local model = sections.build(input)
        local todos = model[#model]
        assert(todos.kind == "todos" and todos.status == sections.sudoNotEnabled("claudekk") and todos.status:find("runs as claudekk", 1, true))
        f.clock += selection.POLL_MS; f.fire()
        f.finish(2, out({ status = "sudo_refused", session_ref = nil, proof = nil, todos = { status = "none", items = {} }, agent = { pid = 5000, birth = "linux:b:1", owner = nil } }))
        assert(selection.viewInput(f.state).owner == nil)
        assert(sections.build(selection.viewInput(f.state))[2].status:find("runs as another account", 1, true))
    end},
    {"waiting: attached and never read is waiting; a read, an ended pane or no pane is not", function()
        local f = fixture(4242, "linux:111")
        f.lease()
        assert(selection.viewInput(f.state).waiting == true, "attached and unread")
        f.finish(1, out({}))
        assert(selection.viewInput(f.state).waiting == false, "after a read result")
        local g = fixture(4242, "linux:111")
        g.lease()
        g.state.ended = true
        assert(selection.viewInput(g.state).waiting == false, "ended")
        assert(selection.viewInput({ prefs = selection.DEFAULT_PREFS }).waiting == false, "no pane pid")
    end},
    {"board: a remote pane gets watch.py's TODO.md summary (no Open board); a local pane's live summary wins", function()
        local f = fixture(4242, "linux:111")
        f.lease("w1", { glitch = false, board = true, cross = false }) -- a remote pane: the window sends no summary
        assert(has(f.runs[1].argv, "--board", "on"))
        f.finish(1, out({ board = { path = "/srv/work/TODO.md", lanes = { { title = "Doing", count = 2 }, { title = nil, count = 1 } }, partial = false } }))
        local model = sections.build(selection.viewInput(f.state))
        local board = model[#model]
        assert(board.kind == "board" and board.source == "/srv/work/TODO.md" and board.canOpen == false, "remote board section")
        assert(#board.lanes == 2 and board.lanes[1].count == 2 and board.lanes[2].title == "Untitled lane")
        -- a local pane: the window's live cx.board summary wins and offers Open board
        f.lease("w1", { glitch = false, board = true, cross = false }, { path = "/work/local/TODO.md", remote = false, lanes = { { title = "Live", count = 7 } } })
        board = sections.build(selection.viewInput(f.state))[2]
        assert(board.source == "/work/local/TODO.md" and board.lanes[1].count == 7 and board.canOpen == true, "local summary did not win")
        -- board setting off: no board section at all
        f.lease("w1", { glitch = false, board = false, cross = false })
        local last = sections.build(selection.viewInput(f.state))
        assert(last[#last].kind ~= "board")
        assert(selection.outcome(result(out({ board = { path = 1, lanes = {} } })), nil, function(t) return tern.json.decode(t) end).error_code == "bad_output")
    end},
    {"manual fallback: Browse plans is offered only with Glitch on and nothing detected", function()
        local function planOfModel(watch, glitch)
            local model = sections.build({ watch = watch, glitch = glitch })
            return if model[1] and model[1].kind == "plan" then model[1] else nil
        end
        assert(planOfModel(out(), true).browse == true, "no invocation: browse offered")
        assert(planOfModel(out({ plan = { status = "unresolved", path = nil, label = nil, view = nil } }), true).browse == true, "unresolved")
        local bare = out({ status = "no_agent" }); bare.adapter = nil; bare.session_ref = nil; bare.proof = nil; bare.agent = nil
        local noAgent = planOfModel(bare, true)
        assert(noAgent and noAgent.browse == true and noAgent.status == sections.PLAN.no_read, "no agent: browse offered")
        assert(planOfModel(out({ plan = detected(planOf("plan-0123456789ab")) }), true).browse == nil, "detected: no browse")
        assert(planOfModel(out({ plan = { status = "unreadable", path = "/p.md", label = nil, view = nil } }), true).browse == nil, "a detected but unreadable plan wins too")
        assert(planOfModel(out(), false) == nil, "Glitch off: no plan section")
        local f = fixture(4242, "linux:111")
        f.lease()
        assert(not selection.canBrowse(f.state), "not read yet")
        f.finish(1, out())
        assert(selection.canBrowse(f.state))
        f.clock += selection.POLL_MS; f.fire(); f.finish(2, out({ plan = detected(planOf("plan-0123456789ab")) }))
        assert(not selection.canBrowse(f.state), "offered while a plan is detected")
        f.lease("w1", { glitch = false, board = true, cross = false })
        f.finish(3, out())
        assert(not selection.canBrowse(f.state), "offered with Glitch off")
    end},
    {"manual fallback: a chosen plan shows \"Chosen by you\" and feeds sync until detection replaces it", function()
        local mine, found = planOf("plan-aaaaaaaaaaaa"), planOf("plan-bbbbbbbbbbbb")
        local f = fixture(4242, "linux:111")
        f.lease()
        f.finish(1, out())
        f.watcher.choose("/glitch/plans/mine.md", mine)
        assert(f.published[#f.published] == mine, "the chosen plan did not reach the sync node")
        local section = sections.build(selection.viewInput(f.state))[1]
        assert(section.title == sections.CHOSEN and section.source == "mine.md" and section.view.plan == mine and section.browse)
        -- nothing detected on the next read: the choice stays
        f.clock += selection.POLL_MS; f.fire(); f.finish(2, out())
        assert(f.state.chosen ~= nil and f.published[#f.published] == mine)
        -- the watcher detects an invocation: detection wins and the choice is forgotten
        f.clock += selection.POLL_MS; f.fire(); f.finish(3, out({ plan = detected(found) }))
        local last = f.published[#f.published]
        assert(f.state.chosen == nil and type(last) == "table" and last.plan_id == found.plan_id, "detection did not replace the chosen plan")
        section = sections.build(selection.viewInput(f.state))[1]
        assert(section.title == "Executing" and section.view.plan.plan_id == found.plan_id and section.browse == nil)
        -- the detection goes away again: the old choice does not come back
        f.clock += selection.POLL_MS; f.fire(); f.finish(4, out())
        assert(f.published[#f.published] == false and sections.build(selection.viewInput(f.state))[1].title == "Glitch plan")
    end},
    {"manual fallback: a reattach drops the chosen plan", function()
        local f = fixture(4242, "linux:111")
        f.lease(); f.finish(1, out())
        f.watcher.choose("/glitch/plans/mine.md", planOf("plan-aaaaaaaaaaaa"))
        f.watcher.reattach()
        assert(f.state.chosen == nil and f.published[#f.published] == false)
        -- a choice from an older attachment generation is never shown
        f.state.chosen = { path = "/p.md", plan = planOf("plan-aaaaaaaaaaaa"), gen = f.state.attach_gen - 1 }
        f.finish(2, out())
        assert(selection.viewInput(f.state).chosen == nil and f.published[#f.published] == false)
    end},
}

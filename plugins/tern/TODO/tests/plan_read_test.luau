-- The window's read of a plan view through the pane surface: one path for a local and a remote session. Blastworks.ai; MIT.
local read = require("../lib/plan_read")
local publication = require("../lib/plan_publish")
local sync_pane = require("../lib/sync_pane")
local sync_gate = require("../lib/sync_gate")
local settings = require("../lib/settings")
local BLOCK = "todo.list"
local function planOf(id)
    return { schema = 2, plan_id = id, title = id, current = "impl", checkpoints = {
        { id = "ui", text = "UI", state = "active", tasks = { { id = "impl", text = "Implement", state = "active", items = {
            { id = "impl-step", kind = "step", text = "Do it", state = "pending" } } } } } } }
end
-- The tree a pane returns for `main.plan-sync`, shaped like the TSP wire form ORCH+ reads.
local function tree(text, role)
    return { surface = { id = "s", role = "plugin." .. BLOCK, mode = "block" },
        main = { id = "main", k = "col", c = { { id = "main.plan-sync", k = "text", p = { role = role or "todo.plan", hidden = true, spans = { text } } } } } }
end
-- A window context whose session holds `panes[panel] = { block, tree }`; `reads` counts surface calls.
local function fakeCx(panes)
    local f = { reads = 0, last = nil }
    f.session = {}
    function f.session:pane(panel) local p = panes[panel]; return p and { pane = panel, block = p.block } end
    function f.session:surface(panel, opts)
        f.reads += 1; f.last = opts
        local p = panes[panel]
        if p.fail then error("surface unavailable") end
        return p.tree
    end
    return f
end
local function payload(plan, clicks, settingsClicks, turnOnClicks)
    local p = publication.new(tern.json.encode, function() return 7 end)
    if plan then p.publish(plan) end
    for _ = 1, clicks or 0 do p.requestOpen() end
    for _ = 1, settingsClicks or 0 do p.requestSettings() end
    for _ = 1, turnOnClicks or 0 do p.requestTurnOn() end
    return p.payload()
end
local decode = function(text: string): any return tern.json.decode(text) end
return {
    {"a session on another machine is read through the pane surface, never through plugin KV", function()
        local cx = fakeCx({ [5] = { block = BLOCK, tree = tree(payload(planOf("plan-0123456789ab"), 3)) } })
        local r = read.plan(cx, 5, BLOCK, decode)
        assert(r.kind == "entry" and r.entry.plan.plan_id == "plan-0123456789ab" and r.entry.rev == 7 and r.open == 3, r.kind)
        assert(cx.last.root == "main.plan-sync" and cx.last.max_chars == 64000)
    end},
    {"a view with no plan reads as waiting, and its Open board count comes back", function()
        local r = read.plan(fakeCx({ [5] = { block = BLOCK, tree = tree(payload(nil, 1)) } }), 5, BLOCK, decode)
        assert(r.kind == "waiting" and r.open == 1 and r.entry == nil and r.wait == nil)
    end},
    {"a TODO 0.10.x node (version 1, with its publication wait flag) is unreadable, never misread", function()
        local plan = planOf("plan-0123456789ab")
        local old = tern.json.encode({ v = 1, rev = 7, wait = true, plan = plan })
        assert(read.parse(old, decode).kind == "unreadable")
        assert(read.parse(tern.json.encode({ v = 1, rev = 7, wait = false }), decode).kind == "unreadable")
        assert(read.parse(tern.json.encode({ v = 2, rev = 7, open = 0, wait = true, plan = plan }), decode).kind == "unreadable", "a v2 node with a wait flag is not one TODO writes")
        assert(read.parse(tern.json.encode({ v = 2, rev = 7, plan = plan }), decode).kind == "unreadable", "the open count is required")
        assert(read.parse(tern.json.encode({ v = 2, rev = 7, open = -1, plan = plan }), decode).kind == "unreadable")
        assert(read.parse(tern.json.encode({ v = 2, rev = 7, open = 0, set = 0, on = 0, plan = plan }), decode).kind == "entry")
        -- A host on an earlier 0.11.0 build sends `open` only: still readable, with no Settings or Turn on clicks.
        local earlier = read.parse(tern.json.encode({ v = 2, rev = 7, open = 2, plan = plan }), decode)
        assert(earlier.kind == "entry" and earlier.open == 2 and earlier.set == 0 and earlier.on == 0, "an earlier 0.11.0 host stays readable")
        for _, bad in { { set = -1, on = 0 }, { set = 0, on = 1.5 }, { set = "1", on = 0 }, { set = 0, on = -2 }, { set = -3 } } do
            local node = { v = 2, rev = 7, open = 0, plan = plan }
            for key, value in bad do node[key] = value end
            assert(read.parse(tern.json.encode(node), decode).kind == "unreadable", "a Settings or Turn on count that is present is a non-negative whole number")
        end
    end},
    {"the window learns which of Open board, Settings and Turn on rose since its last look", function()
        local r = read.plan(fakeCx({ [5] = { block = BLOCK, tree = tree(payload(nil, 1, 2, 3)) } }), 5, BLOCK, decode)
        assert(r.open == 1 and r.set == 2 and r.on == 3)
        local none = read.rises(nil, r)
        assert(not none.open and not none.set and not none.on, "a first look never acts on a count it did not see rise")
        local seen = { open = 1, set = 1, on = 3 }
        local rose = read.rises(seen, r)
        assert(rose.set == true and not rose.open and not rose.on)
        assert(seen.open == 1 and seen.set == 1, "rises never writes the caller's table")
        local next = read.counts(r)
        local again = read.rises(next, r)
        assert(not again.open and not again.set and not again.on, "one click acts once")
        assert(read.counts({ kind = "unreadable" }) == nil and not read.rises(next, { kind = "unreadable" }).set)
    end},
    {"a plan over the cap reads as too_large, not as a cut document", function()
        local huge = planOf("plan-0123456789ab"); huge.title = string.rep("x", publication.LIMIT)
        local r = read.plan(fakeCx({ [5] = { block = BLOCK, tree = tree(payload(huge)) } }), 5, BLOCK, decode)
        assert(r.kind == "too_large")
        -- text the host never could have written (over the cap, or cut mid-document) is unreadable
        assert(read.plan(fakeCx({ [5] = { block = BLOCK, tree = tree(string.rep("x", publication.LIMIT + 1)) } }), 5, BLOCK, decode).kind == "unreadable")
        local whole = payload(planOf("plan-0123456789ab"))
        assert(read.parse(whole:sub(1, #whole - 9), decode).kind == "unreadable")
    end},
    {"every failed read is unreadable", function()
        local good = payload(planOf("plan-0123456789ab"))
        local cases = {
            { "surface raises", { block = BLOCK, fail = true } },
            { "pane of another block", { block = "other.list", tree = tree(good) } },
            { "wrong role", { block = BLOCK, tree = tree(good, "orchplus.x") } },
            { "no surface", { block = BLOCK, tree = nil } },
            { "omitted nodes", { block = BLOCK, tree = (function() local t = tree(good); t.more = 3; return t end)() } },
            { "not JSON", { block = BLOCK, tree = tree("hello") } },
            { "invalid plan", { block = BLOCK, tree = tree(payload({ schema = 2, plan_id = "x", title = "T", checkpoints = {} })) } },
        }
        for _, case in cases do
            local r = read.plan(fakeCx({ [5] = case[2] }), 5, BLOCK, decode)
            assert(r.kind == "unreadable", case[1] .. " -> " .. r.kind)
        end
        assert(read.plan(fakeCx({}), 9, BLOCK, decode).kind == "unreadable", "a closed pane")
    end},
    {"the fallback wording appears for a remote session only after the node stayed unreadable, and never for a local one", function()
        local kv = {}
        kv["settings.glitch"] = true; kv["settings.sync"] = true; kv["settings.attach"] = 2
        local s = settings.load({ get = function(k) return kv[k] end, set = function(k, v) kv[k] = v end })
        local memo = sync_pane.new({ gate = sync_gate.new(), repaint = function() end, clear = function() end })
        local remote, localCand = { pane = 2, remote = true, live = true }, { pane = 2, remote = false, live = true }
        local gone = { kind = "unreadable" }
        for tick = 1, 2 do
            local verdict, text = memo.decide(s, remote, "match", 11, gone, tick * 1000, false)
            assert(verdict == "blocked" and text:find("has been detected", 1, true), "a view just opened has no node for a moment: " .. tostring(text))
        end
        local verdict, text = memo.decide(s, remote, "match", 11, gone, 9000, false) -- the third unreadable tick in a row
        assert(verdict == "blocked" and text == "Board sync for this session works only when the session runs on this window's machine.", text)
        -- a readable answer ends the streak at once
        assert(select(2, memo.decide(s, remote, "match", 11, { kind = "waiting" }, 9100, false)):find("has been detected", 1, true))
        local local1 = sync_pane.new({ gate = sync_gate.new(), repaint = function() end, clear = function() end })
        for tick = 1, 6 do
            local _, t = local1.decide(s, localCand, "match", 11, gone, tick * 1000, false)
            assert(t:find("has been detected", 1, true), "a local session never gets the remote limit: " .. tostring(t))
        end
        local _, big = memo.decide(s, remote, "match", 11, { kind = "too_large" }, 9200, false)
        assert(big == settings.REMOTE_TOO_LARGE and big:find("works only when the session runs on this window's machine", 1, true), big)
        local _, bigLocal = memo.decide(s, localCand, "match", 11, { kind = "too_large" }, 9200, false)
        assert(bigLocal == settings.TOO_LARGE)
    end},
    {"a readable remote plan runs a sync pass exactly like a local one", function()
        local kv = {}
        kv["settings.glitch"] = true; kv["settings.sync"] = true; kv["settings.attach"] = 2
        local s = settings.load({ get = function(k) return kv[k] end, set = function(k, v) kv[k] = v end })
        local memo = sync_pane.new({ gate = sync_gate.new(), repaint = function() end, clear = function() end })
        local cx = fakeCx({ [11] = { block = BLOCK, tree = tree(payload(planOf("plan-0123456789ab"))) } })
        local verdict, key = memo.decide(s, { pane = 2, remote = true, live = true }, "match", 11, read.plan(cx, 11, BLOCK, decode), 1000, false)
        assert(verdict == "run" and key == "11:plan-0123456789ab", tostring(verdict))
    end},
}

-- The plan-sync node text: one JSON document, never a cut one. Blastworks.ai; MIT.
local publication = require("../lib/plan_publish")
local clock = 40
local function new() return publication.new(tern.json.encode, function() clock += 1; return clock end) end
local plan = { schema = 2, plan_id = "plan-0123456789ab", title = "T", checkpoints = {} }
local function parsed(p) return tern.json.decode(p.payload()) end
return {
    {"a view with no plan says so, at version 2, with no publication wait flag", function()
        local p = new()
        local v = parsed(p)
        assert(v.v == 2 and v.plan == nil and v.too_large == nil and v.wait == nil and v.open == 0 and v.set == 0 and v.on == 0 and type(v.rev) == "number")
    end},
    {"publish carries the plan and a revision; an unchanged plan keeps its revision, a changed one moves it", function()
        local p = new()
        p.publish(plan)
        local first = parsed(p)
        assert(first.plan.plan_id == plan.plan_id and type(first.rev) == "number")
        p.publish(plan)
        assert(parsed(p).rev == first.rev, "an unchanged plan must not look new")
        p.publish({ schema = 2, plan_id = "plan-0123456789ab", title = "Changed", checkpoints = {} })
        assert(parsed(p).rev > first.rev)
    end},
    {"an Open board click counts up in the node and never moves the revision (no re-sync)", function()
        local p = new()
        p.publish(plan)
        local before = parsed(p)
        p.requestOpen(); p.requestOpen()
        local after = parsed(p)
        assert(after.open == 2 and after.rev == before.rev and after.plan.plan_id == plan.plan_id)
        p.publish(nil)
        assert(parsed(p).open == 2, "clearing the plan keeps the click count the window compares")
    end},
    {"a Settings click and a Turn on click count up in the node and never move the revision", function()
        local p = new()
        p.publish(plan)
        local before = parsed(p)
        p.requestSettings(); p.requestSettings(); p.requestTurnOn()
        local after = parsed(p)
        assert(after.set == 2 and after.on == 1 and after.open == 0 and after.rev == before.rev and after.plan.plan_id == plan.plan_id)
        p.publish(nil)
        assert(parsed(p).set == 2 and parsed(p).on == 1, "clearing the plan keeps the counts the window compares")
    end},
    {"a failed read or a fresh start removes the plan, and the revision moves so the window sees the change", function()
        local p = new()
        p.publish(plan)
        local with = parsed(p)
        p.publish(nil)
        local without = parsed(p)
        assert(without.plan == nil and without.rev > with.rev)
        local reloaded = new()
        reloaded.clear()
        assert(parsed(reloaded).plan == nil)
    end},
    {"a plan over the cap is never sent cut: the node says too_large and is still valid JSON", function()
        local huge = { schema = 2, plan_id = "plan-0123456789ab", title = string.rep("x", publication.LIMIT), checkpoints = {} }
        local p = new()
        p.publish(huge)
        local text = p.payload()
        assert(#text < 200, #text)
        local v = tern.json.decode(text)
        assert(v.too_large == true and v.plan == nil and v.v == 2)
        p.publish(plan)
        assert(parsed(p).too_large == nil, "a smaller plan must be sent again")
    end},
    {"a plan right under the cap is sent whole", function()
        local p = new()
        local head = #'{"v":2,"rev":41,"open":0,"set":0,"on":0,"plan":}'
        local base = #tern.json.encode({ schema = 2, plan_id = "plan-0123456789ab", title = "", checkpoints = {} })
        local fit = { schema = 2, plan_id = "plan-0123456789ab", title = string.rep("x", publication.LIMIT - head - base - 4), checkpoints = {} }
        p.publish(fit)
        local text = p.payload()
        assert(#text <= publication.LIMIT and tern.json.decode(text).plan ~= nil, #text)
    end},
}

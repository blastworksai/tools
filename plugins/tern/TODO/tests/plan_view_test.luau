-- Active view contract: explicit current/blocked state and no stale success on error.
-- Blastworks.ai, COMMANDER-993.
local view = require("../lib/plan_view")
local polling = require("../lib/polling")
local ui = {
    node=function(kind,props,children) return {kind=kind,props=props,children=children} end,
    el=function(tag,props,children) return {kind=tag,props=props,children=children} end,
    text=function(value) return {text=value} end,
    span=function(text,style) return {text=text,style=style} end,
    col=function(children) return {children=children} end,
    section=function(head,children) return {head=head,children=children} end,
    card=function(head,children,props) return {kind="card",head=head,children=children,props=props} end,
    button=function(text,props) return {kind="button",text=text,props=props} end,
}
local function detailed(tweak)
    local p={schema=2,plan_id="plan-0123456789ab",title="Detailed",current="impl",checkpoints={
        {id="model",text="Model",state="done",tasks={{id="parse",text="Parser",state="done",items={
            {id="parse-file",kind="file",path="bin/todo.py",text="Edit validate",state="done"},
            {id="parse-step",kind="step",text="Nest ids",state="done"},
            {id="parse-check",kind="validation",text="Tests pass",state="done"}}}}},
        {id="ui",text="UI",state="pending",tasks={{id="impl",text="Implement",state="active",items={
            {id="impl-file",kind="file",path="window.luau",text="Segment",state="pending"},
            {id="impl-wait",kind="step",text="Owner choice",state="blocked",reason="Waiting for owner"}}}}},
        {id="ship",text="Ship",state="pending"}}}
    if tweak then tweak(p) end
    return p
end
-- Every checklist row of a drawn view, by stable id; fails on a duplicate id.
local function rows(card)
    local seen,order={},{}
    local function visit(node)
        for _,phase in (node.props and node.props.phases) or {} do
            for _,item in phase.items do
                assert(seen[item.id]==nil,"duplicate row "..item.id)
                seen[item.id]=item; table.insert(order,item.id)
            end
        end
        for _,child in node.children or {} do visit(child) end
    end
    for _,child in card.main.children do visit(child) end
    return seen,order
end
local function selectors(card)
    local block = card.main.children[2]
    return if block.kind == "row" then block.children[1].children else block.children
end
local function selected(card)
    for _, button in selectors(card) do
        if button.props.attrs["aria-pressed"] == "true" then return button end
    end
    return nil
end
return {
    {"SSH errors back off without penalizing local or recovered sources",function()
        assert(polling.delay(false, 20) == 1500 and polling.delay(true, 0) == 15000)
        assert(polling.delay(true, 1) >= 60000 and polling.delay(true, 2) > polling.delay(true, 1))
        assert(polling.delay(true, 1000) == 300000 and polling.delay(true, 0) == 15000)
    end},
    {"current blocked checkpoint remains visible",function()
        local plan={plan_id="plan-0123456789ab",title="Task",current="cp1",checkpoints={{id="cp1",text="Review",state="blocked",reason="Owner approval required"}}}
        local card=view.draw(ui,plan,"Local",nil,"now")
        local item=selected(card)
        assert(item.children[1].text[1].text=="Current · Review" and item.children[1].text[2].text==" · Blocked")
        assert(card.main.children[3].children[1].text=="Owner approval required")
    end},
    {"parallel builders: several active entities are valid and all draw as active",function()
        local plan=detailed(function(p)
            p.checkpoints[2].tasks[1].items[1].state="active"
            p.checkpoints[3].state="active"
        end)
        assert(view.validate(plan)==nil,tostring(view.validate(plan)))
        local seen=rows(view.draw(ui,plan,"Local",nil,"now"))
        assert(seen["impl"].status=="active" and seen["impl-file"].status=="active")
        local ship=selectors(view.draw(ui,plan,"Local",nil,"now"))[3]
        assert(seen["impl"].text:find("Current · ",1,true)==1 and ship.children[1].text[2].text==" · Active")
        plan.current=nil
        assert(view.validate(plan)==nil,"current may be null while entities are active")
        plan.current="parse"
        assert(view.validate(plan)~=nil,"current naming a done entity is refused")
        plan.current="ghost"
        assert(view.validate(plan)~=nil,"current naming an unknown id is refused")
    end},
    {"failed source does not draw prior success",function()
        local plan={title="Old success",checkpoints={{id="cp1",text="Old work",state="done"}}}
        local region=view.draw(ui,plan,"Local","Source lost: /private/fixtures/plan.md",nil).main
        local visible={}
        local function visit(node)
            for _,phase in (node.props and node.props.phases) or {} do
                for _,item in phase.items do visible[item.id]=item end
            end
            for _,child in node.children or {} do visit(child) end
        end
        -- Block region roots are not drawn; only their children reach the UI.
        for _,child in region.children or {} do visit(child) end
        assert(visible.error and visible.error.status=="blocked")
        assert(visible.error.note=="Check the plan source and your access.")
        assert(visible.cp1==nil, "Failed source retained an old success checkpoint")
        assert(view.readError("This file now belongs to a different plan. /private/fixtures/plan.md")==
            "The source has a different plan. Attach the intended plan.")
    end},
    {"one action per checkpoint in plan order; only selected child rows appear",function()
        local card=view.draw(ui,detailed(),"Local",nil,"now")
        local buttons=selectors(card)
        assert(#buttons==3 and buttons[1].props.key=="checkpoint-model" and buttons[2].props.key=="checkpoint-ui" and buttons[3].props.key=="checkpoint-ship")
        local seen,order=rows(card)
        assert(table.concat(order,",")=="impl,impl-file,impl-wait" and not seen["parse-file"])
        assert(seen["impl"].status=="active" and seen["impl-wait"].status=="blocked" and seen["impl-file"].status=="pending")
    end},
    {"hierarchy keeps ownership: tasks and items sit under their checkpoint's group, current and reasons show",function()
        local card=view.draw(ui,detailed(),"Local",nil,"now")
        local group=card.main.children[3].children[1].props.phases[1]
        assert(group.id=="ui" and selected(card).props.key=="checkpoint-ui")
        local items=group.items
        assert(items[1].text:find("Current · ",1,true)==1 and items[2].text:find("File · Segment",1,true))
        assert(items[2].note=="window.luau" and items[3].note=="Waiting for owner")
        local progress=card.main.children[1].text
        assert(progress[1].text:find("Checkpoints 1/3",1,true) and progress[1].text:find("Tasks 1/2",1,true) and progress[1].text:find("Files 1/2",1,true) and progress[1].text:find("Checks 1/1",1,true))
    end},
    {"the plan title stays in the pane chrome and the body starts with progress",function()
        local plan=detailed()
        local card=view.draw(ui,plan,"Garden team: /private/fixtures/plan.md",nil,"2026-04-10 10:20:30 UTC")
        assert(view.displayTitle(plan,"/private/fixtures/plan.md")=="Detailed")
        assert(card.main.children[1].text[1].text:find("Checkpoints",1,true)==1)
        assert(card.main.children[2].kind=="col")
        assert(card.dock.children[1].text[1].text=="Source · Garden team")
        assert(card.dock.children[2].text[1].text=="Last read 2026-04-10 10:20:30 UTC")
        local unlabeled=view.draw(ui,detailed(),"Local: /private/fixtures/plan.md",nil,nil)
        assert(unlabeled.dock.children[1].text[1].text=="Source · Local")
    end},
    {"checkpoint detail follows the selected id at both pane widths and uses safe actions",function()
        local private="/private/fixtures/checkpoint-sentinel.md"
        local wrapped=string.rep("A longer label ", 12) .. "that must fit on several lines"
        local plan=detailed(function(p)
            p.checkpoints[1].text=wrapped
            p.checkpoints[3].text="Check "..private
            p.checkpoints[3].state="blocked"
            p.checkpoints[3].reason="Waiting on "..private
        end)
        local compact=view.draw(ui,plan,"Local: "..private,nil,nil,nil,"ship",false).main.children
        local wide=view.draw(ui,plan,"Local: "..private,nil,nil,nil,"ship",true).main.children[2]
        assert(compact[2].kind=="col" and compact[3].kind=="card" and wide.kind=="row",
            "compact puts detail below the checkpoints and wide puts it beside them")
        for _,body in { { compact[2], compact[3] }, wide.children } do
            local column,detail=body[1],body[2]
            local active=column.children[3]
            assert(column.props.key=="checkpoints" and detail.props.key=="checkpoint-detail" and detail.head=="Details")
            assert(#detail.children==1 and detail.children[1].text=="Blocked reason withheld" and active.children[1].text[1].text=="Checkpoint")
            assert(active.props.attrs["aria-pressed"]=="true" and active.props.actions.click=="todo-checkpoint=plan-0123456789ab:ship")
            assert(column.children[1].children[1].text[1].text==wrapped, "checkpoint text was cut")
        end
    end},
    {"checkpoint detail falls back to the current item's parent, then the first checkpoint",function()
        local plan=detailed(function(p) p.current="impl-wait" end)
        local stale=view.draw(ui,plan,"Local",nil,nil,nil,"missing",false)
        assert(selected(stale).props.key=="checkpoint-ui")
        plan.current=nil
        local first=view.draw(ui,plan,"Local",nil,nil)
        assert(selected(first).props.key=="checkpoint-model")
    end},
    {"an ordinary file reference does not hide the rest of a blocker",function()
        local plan=detailed(function(p)
            p.checkpoints[3].state="blocked"
            p.checkpoints[3].reason="Waiting for a fix in (src/checks/validate.py). Retry afterward."
        end)
        local drawn=view.draw(ui,plan,"Local: /private/plan.md",nil,nil,nil,"ship",false)
        local expected="Waiting for a fix in ([file path withheld]). Retry afterward."
        assert(drawn.main.children[3].children[1].text==expected)
    end},
    {"rename and reorder update rows in place: same ids, no stale or duplicate rows",function()
        local _,before=rows(view.draw(ui,detailed(),"L",nil,"t"))
        local renamed=detailed(function(p) p.checkpoints[2].tasks[1].text="Implement v2" end)
        local seen,after=rows(view.draw(ui,renamed,"L",nil,"t"))
        assert(#after==#before and seen["impl"].text:find("Implement v2",1,true))
        local reordered=detailed(function(p) local i=p.checkpoints[2].tasks[1].items; i[1],i[2]=i[2],i[1] end)
        local _,order=rows(view.draw(ui,reordered,"L",nil,"t"))
        assert(#order==#before and order[2]=="impl-wait" and order[3]=="impl-file")
        local removed=detailed(function(p) table.remove(p.checkpoints[2].tasks[1].items,1) end)
        local gone=rows(view.draw(ui,removed,"L",nil,"t"))
        assert(gone["impl-file"]==nil)
    end},
    {"a failed read never leaves the detailed plan on screen",function()
        local seen=rows(view.draw(ui,detailed(),"L","Source lost",nil))
        assert(seen.error and seen.error.note=="Check the plan source and your access." and seen.model==nil and seen["parse-file"]==nil)
    end},
    {"validate accepts schema 1 and 2 and every kind and state",function()
        assert(view.validate(detailed())==nil)
        local legacy={schema=1,plan_id="plan-4d31a4dc1f2e",title="Old",checkpoints={{id="a",text="A",state="pending"},{id="b",text="B",state="blocked",reason="r"}},current="b"}
        assert(view.validate(legacy)==nil)
        assert(view.validate({schema=1,plan_id="plan-123456abcdef",title="T",current=false,checkpoints={}})~=nil)
    end},
    {"validate refuses duplicates, bad states, bad nesting, multiple active, unreasoned blocks, unknown fields",function()
        local function bad(tweak,why) local r=view.validate(detailed(tweak)); assert(r~=nil,why) end
        bad(function(p) p.checkpoints[3].id="parse" end,"duplicate id across levels")
        bad(function(p) p.checkpoints[1].tasks[1].state="finished" end,"state")
        bad(function(p) p.checkpoints[1].tasks[1].items[1].kind="note" end,"kind")
        bad(function(p) p.checkpoints[1].tasks[1].items[2].path="x" end,"path on a step")
        bad(function(p) p.checkpoints[1].tasks[1].items[1].path=nil end,"file without path")
        bad(function(p) p.checkpoints[1].tasks[1].items[1].items={} end,"item children")
        bad(function(p) p.checkpoints[1].tasks[1].tasks={} end,"task children")
        bad(function(p) p.checkpoints[2].tasks[1].items[2].reason=nil end,"blocked without reason")
        bad(function(p) p.checkpoints[2].tasks[1].items[1].reason="x" end,"reason without block")
        bad(function(p) p.current="ship" end,"current names a pending entity")
        bad(function(p) p.current="model" end,"current names a done entity")
        bad(function(p) p.extra=1 end,"unknown top-level field")
        bad(function(p) p.schema=3 end,"schema")
        bad(function(p) p.plan_id="plan-xyz" end,"plan id")
        bad(function(p) p.checkpoints[1].text=string.rep("x",241) end,"long text")
        bad(function(p) p.checkpoints[1].tasks[1].items[1].path=string.rep("x",241) end,"long path")
        bad(function(p) local t={} for i=1,21 do t[i]={id="t"..i,text="t",state="pending"} end p.checkpoints[3].tasks=t end,"task count")
    end},
    {"validate counts characters, not bytes, and caps total entities",function()
        assert(view.validate(detailed(function(p) p.checkpoints[3].text=string.rep("\u{1F600}",240) end))==nil)
        -- Python str.strip() removes Unicode whitespace: edge U+00A0/U+3000/U+2003 must not count as content.
        local nb="\u{00A0}"
        assert(view.validate(detailed(function(p) p.checkpoints[3].text=nb..string.rep("a",240)..nb end))==nil)
        assert(view.validate(detailed(function(p) p.checkpoints[3].text="\u{3000}\u{2003}"..string.rep("a",240).."\u{2028}" end))==nil)
        assert(view.validate(detailed(function(p) p.checkpoints[3].text=nb..string.rep("a",241)..nb end))~=nil)
        assert(view.validate(detailed(function(p) p.checkpoints[3].text=nb..nb end))~=nil)
        assert(view.validate(detailed(function(p) p.checkpoints[3].text=string.rep("\u{1F600}",241) end))~=nil)
        local p=detailed(function(p) p.checkpoints={} for c=1,30 do local t={} for i=1,20 do t[i]={id="t"..c.."x"..i,text="t",state="pending"} end p.checkpoints[c]={id="c"..c,text="c",state="pending",tasks=t} end p.current=nil end)
        assert(view.validate(p)~=nil)
    end},
    {"ids that look like the validator's own bookkeeping ('count', 'seen') are valid and render",function()
        local legacy={schema=1,plan_id="plan-4d31a4dc1f2e",title="Old",current="count",checkpoints={{id="count",text="Count",state="blocked",reason="r"},{id="seen",text="Seen",state="pending"}}}
        assert(view.validate(legacy)==nil,view.validate(legacy))
        local buttons=selectors(view.draw(ui,legacy,"L",nil,"t"))
        assert(buttons[1].props.key=="checkpoint-count" and buttons[2].props.key=="checkpoint-seen")
        legacy.checkpoints[2].id="count"
        assert(view.validate(legacy)~=nil,"a real duplicate is still refused")
    end},
    {"every state of the view carries the one hidden plan-sync node, and only when asked",function()
        local function nodes(card)
            local found={}
            local function visit(n) if type(n)=="table" then if n.p and n.p.key=="plan-sync" then table.insert(found,n) end for _,c in n.children or {} do visit(c) end end end
            visit(card.main)
            return found
        end
        local p=detailed()
        local simple={schema=1,plan_id="plan-0123456789ab",title="S",current=nil,checkpoints={{id="a",text="A",state="pending"}}}
        for _,card in {
            view.draw(ui,p,"src",nil,"now","TEXT"),
            view.draw(ui,simple,"src",nil,"now","TEXT"),
            view.draw(ui,nil,"src",nil,nil,"TEXT"),
            view.draw(ui,nil,"src","broken",nil,"TEXT"),
        } do
            local found=nodes(card)
            assert(#found==1 and found[1].text=="TEXT" and found[1].p.role=="todo.plan" and found[1].p.hidden==true)
        end
        assert(#nodes(view.draw(ui,p,"src",nil,"now"))==0)
    end},
}

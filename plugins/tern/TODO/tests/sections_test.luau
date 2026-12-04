-- Stacked TODO pane contract: order, absent sources, plain status sentences, plan kinds, board. SKILLS-360.
local sections = require("../lib/sections")
local ui = {
    node = function(kind, props, children) return { kind = kind, props = props, children = children } end,
    el = function(tag, props, children) return { kind = tag, props = props, children = children } end,
    text = function(value) return { text = value } end,
    span = function(text, style) return { text = text, style = style } end,
    col = function(children) return { children = children } end,
    row = function(children) return { children = children } end,
    card = function(head, children, props) return { kind = "card", head = head, children = children, props = props } end,
}
-- Every visible string of a drawn view, in order, plus ACT:<click> for actions and ROW:<status>:<text> for checklist rows.
local function flatten(node, out)
    out = out or {}
    if type(node) == "string" then table.insert(out, node); return out end
    if type(node) ~= "table" then return out end
    if node.head then for _, span in node.head do flatten(span, out) end end
    if type(node.text) == "string" then table.insert(out, node.text) elseif type(node.text) == "table" then
        if node.text.text then flatten(node.text, out) else for _, span in node.text do flatten(span, out) end end
    end
    if node.props then
        if node.props.text then table.insert(out, node.props.text) end
        if node.props.actions then table.insert(out, "ACT:" .. node.props.actions.click) end
        for _, phase in node.props.phases or {} do
            for _, item in phase.items do
                table.insert(out, "ROW:" .. item.status .. ":" .. item.text .. (if item.note then ":" .. item.note else ""))
            end
        end
    end
    for _, child in node.children or {} do flatten(child, out) end
    return out
end
local function shown(input, opts) return table.concat(flatten(sections.draw(ui, sections.build(input), opts).main), "\n") end
local function kinds(model) local k = {} for _, s in model do table.insert(k, s.kind) end return table.concat(k, ",") end

local CHECKPOINTS = { schema = 1, plan_id = "plan-0123456789ab", title = "Watch the pane", current = "cp2", checkpoints = {
    { id = "cp1", text = "Probe", state = "done" }, { id = "cp2", text = "Build", state = "active" } } }
local function watch(over)
    local w = {
        status = "ok", adapter = "claude", session_ref = "s1", proof = "exact",
        todos = { status = "ok", items = { { text = "Read plan", state = "done" }, { text = "Write view", state = "active" } } },
        plan = { status = "ok", path = "/opt/glitch/plans/watch-the-pane.md", label = "Executing",
            view = { kind = "checkpoints", plan = CHECKPOINTS } },
        observed_at = "2026-12-04T10:00:00Z",
    }
    for k, v in over or {} do w[k] = v end
    return w
end
local BOARD = { path = "/home/u/proj/TODO.md", remote = false, lanes = { { title = "Todo", count = 3 }, { title = "Done", count = 5 } } }

return {
    {"sections come in the fixed order plan, agent todos, board", function()
        local model = sections.build({ watch = watch(), glitch = true, board = BOARD })
        assert(kinds(model) == "plan,todos,board", kinds(model))
        local text = shown({ watch = watch(), glitch = true, board = BOARD })
        local p, t, b = text:find("Executing", 1, true), text:find("Claude", 1, true), text:find("TODO.md board", 1, true)
        assert(p and t and b and p < t and t < b, text)
    end},
    {"a message that needs a setting carries its own one-click button; a refusal does not", function()
        local off = shown({ watch = { status = "sudo_not_enabled", adapter = "claude" }, owner = "claudekk", glitch = false })
        assert(off:find("This agent runs as claudekk.", 1, true) and off:find("Turn on\nACT:" .. sections.TURN_ON, 1, true), off)
        local refused = shown({ watch = { status = "sudo_refused", adapter = "claude" }, owner = "claudekk", glitch = false })
        assert(refused:find("sudo refused the read", 1, true) and not refused:find("Turn on", 1, true) and not refused:find(sections.TURN_ON, 1, true), refused)
        assert(not shown({ watch = watch(), glitch = false }):find("Turn on", 1, true), "an ordinary read has no Turn on")
    end},
    {"every TODO view has a Settings button on its own row, top right, before every section", function()
        local drawn = sections.toolbar(ui)
        local text = table.concat(flatten(drawn), "\n")
        assert(text == "Settings\nACT:" .. sections.SETTINGS, text)
        assert(drawn.props.key == "todo-toolbar" and drawn.props.justify == "end", "its own keyed row, pushed to the end")
        assert(drawn.children[1].props.key == "todo-settings")
    end},
    {"absent sources are left out", function()
        assert(kinds(sections.build({ watch = watch(), glitch = false, board = BOARD })) == "todos,board", "Glitch off: no plan")
        assert(kinds(sections.build({ watch = watch(), glitch = true })) == "plan,todos", "no TODO.md: no board")
        assert(kinds(sections.build({ glitch = true, board = BOARD })) == "board", "pane not read yet: no agent or plan")
        assert(kinds(sections.build({})) == "" and kinds(sections.build(nil)) == "")
        assert(shown({}):find(sections.NOTHING, 1, true))
        -- A failed agent read has no detected plan: with Glitch on, the plan section offers only the manual
        -- fallback (Browse plans, CP4c); the board stays.
        local failed = sections.build({ watch = watch({ status = "no_agent" }), glitch = true, board = BOARD })
        assert(kinds(failed) == "plan,todos,board" and failed[1].browse == true and failed[1].view == nil)
        assert(kinds(sections.build({ watch = watch({ status = "no_agent" }), glitch = false, board = BOARD })) == "todos,board")
    end},
    {"waiting: an unread attached pane says why, never Nothing to show", function()
        local text = shown({}, { waiting = true })
        assert(text:find(sections.WAITING, 1, true) and not text:find(sections.NOTHING, 1, true), text)
        assert(sections.WAITING:find("0.11.0", 1, true))
        local plain = shown({}, { waiting = false })
        assert(plain:find(sections.NOTHING, 1, true) and not plain:find(sections.WAITING, 1, true), plain)
        local withBoard = shown({ board = BOARD }, { waiting = true })
        assert(withBoard:find("TODO.md board", 1, true) and not withBoard:find(sections.WAITING, 1, true), withBoard)
    end},
    {"every reader status has one plain sentence", function()
        local expect = {
            no_agent = "No agent recognised in this pane.",
            ambiguous = "More than one agent runs in this pane, so TODO will not guess which one to show.",
            session_unknown = "Agent detected, session not identifiable.",
            format_changed = "This agent's file format changed; TODO can't read it safely.",
            reader_missing = "The TODO reader is not installed, or is out of date. An administrator installs it again; see TODO Settings.",
            not_supported_os = "Agent tracking is Linux-only in this version.",
            sudo_not_enabled = "This agent runs as claudekk. Reading another account's session needs the TODO reader installed and allowed for sudo. See TODO Settings.",
            sudo_refused = "This agent runs as claudekk, and sudo refused the read. Reading another account's session needs the TODO reader installed and allowed for sudo. See TODO Settings.",
        }
        for status, sentence in expect do
            local w = watch({ status = status })
            if status == "format_changed" then w.todos = { status = "format_changed", items = {} } end
            local text = shown({ watch = w, owner = "claudekk" })
            assert(text:find(sentence, 1, true), status .. ": " .. text)
        end
        assert(sections.statusSentence(watch(), nil) == nil and sections.statusSentence(watch({ status = "ok_empty" }), nil) == nil)
        assert(sections.statusSentence({ status = "made_up" }) == sections.ERRORS.internal, "an unknown status never shows raw")
    end},
    {"every error_code has one plain sentence; an unknown code says internal error", function()
        for _, code in { "tree_too_large", "process_ended", "reader_failed", "reader_timeout", "bad_output", "home_lookup", "os_error", "internal" } do
            local sentence = sections.ERRORS[code]
            assert(type(sentence) == "string" and sentence:match("%.$"), code)
            assert(shown({ watch = watch({ status = "error", error_code = code }) }):find(sentence, 1, true), code)
        end
        local odd = shown({ watch = watch({ status = "error", error_code = "/etc/shadow leaked" }) })
        assert(odd:find(sections.ERRORS.internal, 1, true) and not odd:find("shadow", 1, true))
    end},
    {"cross-account sentences never show an unsafe account name", function()
        assert(sections.sudoNotEnabled("bad name; rm") :find("runs as another account.", 1, true))
        assert(sections.sudoRefused(nil):find("runs as another account,", 1, true))
        assert(sections.sudoNotEnabled("seat-kk"):find("runs as seat-kk.", 1, true))
    end},
    {"todo states: none, empty, list with every state, last seen suffix", function()
        assert(shown({ watch = watch({ todos = { status = "none", items = {} } }) }):find("This agent keeps no todo list.", 1, true))
        for _, adapter in { "codex", "kimi", "grok", "agy", "muse", "omp", "opencode" } do
            local text = shown({ watch = watch({ adapter = adapter, todos = { status = "none", items = {} } }) })
            assert(text:find("No todo list in this session yet.", 1, true), adapter)
            assert(not text:find("keeps no todo list", 1, true), adapter)
        end
        assert(not shown({ watch = watch({ todos = { status = "none", items = {} } }) }):find("in this session yet", 1, true))
        assert(shown({ watch = watch({ status = "ok_empty", todos = { status = "ok_empty", items = {} } }) }):find("The todo list is empty.", 1, true))
        for _, adapter in { "codex", "kimi", "grok", "agy", "muse", "omp", "opencode" } do
            for _, todoStatus in { "ok", "ok_empty" } do
                local text = shown({ watch = watch({ adapter = adapter, status = "ok_empty", todos = { status = todoStatus, items = {} } }) })
                assert(text:find("No todo list in this session yet.", 1, true) and not text:find("is empty", 1, true), adapter .. " " .. todoStatus .. "\n" .. text)
            end
        end
        local items = {}
        for _, state in { "pending", "active", "done", "blocked", "cancelled" } do table.insert(items, { text = "Item " .. state, state = state }) end
        table.insert(items, { text = "Bogus", state = "weird" })
        local text = shown({ watch = watch({ todos = { status = "ok", items = items } }) })
        for _, row in { "ROW:pending:Item pending", "ROW:active:Item active", "ROW:done:Item done", "ROW:blocked:Item blocked",
            "ROW:done:Item cancelled:Cancelled" } do assert(text:find(row, 1, true), row .. "\n" .. text) end
        assert(not text:find("Bogus", 1, true), "an unknown state is dropped")
        local seen = shown({ watch = watch({ adapter = "kimi", proof = "last_seen" }) })
        assert(seen:find("Kimi", 1, true) and seen:find("last seen during a turn", 1, true), seen)
        assert(not shown({ watch = watch() }):find("last seen", 1, true))
    end},
    {"agent headers name the agent; ambiguous lists the candidates", function()
        for adapter, name in { claude = "Claude", codex = "Codex", kimi = "Kimi", grok = "Grok", agy = "Antigravity", muse = "Muse", omp = "omp", opencode = "OpenCode" } do
            assert(shown({ watch = watch({ adapter = adapter }) }):find(name, 1, true), adapter)
        end
        assert(sections.agentName(nil) == "Agent")
        local text = shown({ watch = watch({ status = "ambiguous", adapter = nil, candidates = { { pid = 11, adapter = "claude" }, { pid = 12, adapter = "codex" } } }) })
        assert(text:find("Claude (process 11)", 1, true) and text:find("Codex (process 12)", 1, true), text)
    end},
    {"format_changed todos still show a detected plan", function()
        local w = watch({ status = "format_changed", todos = { status = "format_changed", items = {} } })
        local model = sections.build({ watch = w, glitch = true })
        assert(kinds(model) == "plan,todos" and model[1].view.kind == "checkpoints")
        assert(model[2].status == sections.STATUS.format_changed)
    end},
    {"checkpoint plans reuse the plan view and carry their label and file name", function()
        local text = shown({ watch = watch(), glitch = true })
        assert(text:find("Executing", 1, true) and text:find(" · watch-the-pane.md", 1, true), text)
        assert(text:find("Watch the pane", 1, true) and text:find("Checkpoints 1/2", 1, true), text)
        assert(text:find("ACT:todo-checkpoint=plan-0123456789ab:cp2", 1, true), "plan_view's checkpoint selectors are reused")
        assert(not text:find("/opt/glitch", 1, true), "only the file name is shown")
        local requested = shown({ watch = watch({ plan = { status = "ok", path = "/p/x.md", label = "Last requested plan",
            view = { kind = "checkpoints", plan = CHECKPOINTS } } }), glitch = true })
        assert(requested:find("Last requested plan", 1, true) and not requested:find("Executing", 1, true))
        local bad = table.clone(CHECKPOINTS); bad.plan_id = "nope"
        local invalid = sections.build({ watch = watch({ plan = { status = "ok", path = "/p/x.md", label = "Executing",
            view = { kind = "checkpoints", plan = bad } } }), glitch = true })
        assert(invalid[1].status == sections.PLAN.invalid and invalid[1].view == nil)
    end},
    {"outline plans show title, START HERE, checkpoints and progress, marked from the plan's text", function()
        local w = watch({ plan = { status = "ok", path = "/opt/glitch/plans/old.md", label = "Last requested plan", view = {
            kind = "outline", title = "Old plan", start_here = { "Next: CP2" }, checkpoints = { "CP1 — Probe", "CP2 — Build" },
            progress = { "CP1 done" }, source = "plan text" } } })
        local text = shown({ watch = w, glitch = true })
        for _, part in { "Last requested plan", "old.md", "Old plan", "From the plan's text", "START HERE", "Next: CP2",
            "ROW:pending:CP1 — Probe", "ROW:pending:CP2 — Build", "Latest progress", "CP1 done" } do
            assert(text:find(part, 1, true), part .. "\n" .. text)
        end
        local mt, pt = text:find("From the plan's text", 1, true), text:find("START HERE", 1, true)
        assert(mt < pt, "the outline mark comes before its content")
    end},
    {"plan statuses: none, unresolved, unreadable; not_supported_os shows in plan and agent", function()
        assert(shown({ watch = watch({ plan = { status = "none" } }), glitch = true }):find("No plan invocation in the recent session.", 1, true))
        assert(shown({ watch = watch({ plan = { status = "unresolved" } }), glitch = true }):find("The requested plan is not in the Glitch plans folder.", 1, true))
        assert(shown({ watch = watch({ plan = { status = "unreadable", path = "/p/y.md" } }), glitch = true }):find("The requested plan can't be read.", 1, true))
        local model = sections.build({ watch = watch({ status = "not_supported_os" }), glitch = true, board = BOARD })
        assert(kinds(model) == "plan,todos,board" and model[1].status == sections.STATUS.not_supported_os
            and model[2].status == sections.STATUS.not_supported_os and model[3].status == nil)
    end},
    {"an unconfirmed plan shows the path as typed, never opened, with the owner", function()
        local w = watch({ plan = { status = "unconfirmed", path = "plans/x.md", label = "Requested in the prompt" } })
        local text = shown({ watch = w, glitch = true, owner = "claudekk" })
        assert(text:find("plans/x.md", 1, true), text)
        assert(text:find("Requested in the prompt \u{2014} not opened for another account (claudekk).", 1, true), text)
        -- Only the plan section is checked: the agent's own todo section below it has rows of its own.
        local planText = text:sub(1, (text:find("\nClaude\n", 1, true) or (#text + 1)) - 1)
        assert(planText ~= text, "the agent section follows the plan section")
        assert(not planText:find("Executing", 1, true) and not planText:find("ROW:", 1, true) and not planText:find("Checkpoints", 1, true), planText)
        local model = sections.build({ watch = w, glitch = true, owner = "bad name; x" })
        assert(model[1].kind == "plan" and model[1].view == nil and model[1].status == "Requested in the prompt \u{2014} not opened for another account.", model[1].status)
    end},
    {"board section: lane counts, partial marker, path header", function()
        local text = shown({ board = BOARD })
        assert(text:find("TODO.md board", 1, true) and text:find("/home/u/proj/TODO.md", 1, true) and text:find("Todo 3 · Done 5", 1, true), text)
        assert(not text:find("partial", 1, true))
        local partial = { path = BOARD.path, remote = false, lanes = BOARD.lanes, partial = true }
        assert(shown({ board = partial }):find("Todo 3 · Done 5\n · partial", 1, true))
        assert(shown({ board = { path = "/x/TODO.md", remote = false, lanes = {} } }):find(sections.NO_LANES, 1, true))
    end},
    {"Open board appears only for a local pane", function()
        assert(shown({ board = BOARD }):find("ACT:" .. sections.OPEN_BOARD, 1, true))
        local remote = { path = BOARD.path, remote = true, lanes = BOARD.lanes }
        assert(not shown({ board = remote }):find("Open board", 1, true))
        local unknown = { path = BOARD.path, lanes = BOARD.lanes }
        assert(not shown({ board = unknown }):find("Open board", 1, true), "an unknown location is never treated as local")
    end},
    {"a board snapshot becomes lane counts, partial when cards or lanes were left out", function()
        local snap = { path = "/w/TODO.md", phase = "x", open = 2, done = 1, first = 1, total = 3, more = 0, lanes = {
            { id = "a", title = "Todo", complete = false, more = 0, cards = { { id = "1" }, { id = "2" } } },
            { id = "b", title = "Done", complete = true, more = 0, cards = { { id = "3" } } } } }
        local b = sections.boardFromSnapshot(snap, false)
        assert(b.lanes[1].count == 2 and b.lanes[2].count == 1 and b.partial == false and b.remote == false)
        snap.lanes[1].more = 4
        b = sections.boardFromSnapshot(snap, false)
        assert(b.lanes[1].count == 6 and b.partial == true)
        snap.lanes[1].more = 0; snap.more = 2
        assert(sections.boardFromSnapshot(snap, true).partial == true)
        assert(sections.boardFromSnapshot(nil, false) == nil)
    end},
    {"control characters never reach the screen and the hidden sync node survives", function()
        local w = watch({ todos = { status = "ok", items = { { text = "a\27[31mred\nline", state = "pending" } } } })
        local drawn = sections.draw(ui, sections.build({ watch = w }), { sync = "{}" })
        local text = table.concat(flatten(drawn.main), "\n")
        assert(not text:find("\27", 1, true) and text:find("a [31mred line", 1, true), text)
        local last = drawn.main.children[#drawn.main.children]
        assert(last.text == "{}" and last.p and last.p.key == "plan-sync" and last.p.hidden == true)
    end},
}

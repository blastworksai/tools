-- Stacked TODO pane: Glitch plan -> agent todos -> TODO.md board. Blastworks.ai; MIT. SKILLS-360.
-- Pure: build() turns the watcher's closed reader output (bin/adapters/CONTRACT.md) and a board summary
-- into a view model; draw() renders that model with the ui table it is given. No Tern calls here
-- beyond the drawing plan_view already does.
--
-- build(input) where input = {
--   watch = reader output table or nil (nil: the pane has not been read yet; agent and plan are left out),
--   glitch = boolean (TODO Settings "Do you use Glitch?": show the detected plan),
--   board = nil (no TODO.md, or the board setting is off) or
--           { path = string, remote = boolean, lanes = {{ title = string?, count = number }}, partial = boolean? },
--   owner = string? (the account the agent runs as, watch.py `agent.owner`; only used in the cross-account sentences),
--   chosen = { path = string, plan = validated checkpoint plan }? (a plan the owner chose by hand; shown only while
--            no plan is detected),
-- }
local view = require("./plan_view")

local sections = {}

local AGENT_NAMES = {
    claude = "Claude", codex = "Codex", kimi = "Kimi", grok = "Grok", agy = "Antigravity", muse = "Muse", omp = "omp",
    opencode = "OpenCode",
}
local TODO_STATES = { pending = true, active = true, done = true, blocked = true, cancelled = true }
local PLAN_LABELS = { ["Last requested plan"] = true, Executing = true }  -- the reader's; "Chosen by you" is the host's
local MAX_TEXT, MAX_TODOS, MAX_LANES = 240, 100, 50

-- One plain sentence per reader status. The two cross-account sentences name the account.
sections.STATUS = {
    no_agent = "No agent recognised in this pane.",
    ambiguous = "More than one agent runs in this pane, so TODO will not guess which one to show.",
    session_unknown = "Agent detected, session not identifiable.",
    format_changed = "This agent's file format changed; TODO can't read it safely.",
    reader_missing = "The TODO reader is not installed, or is out of date. An administrator installs it again; see TODO Settings.",
    not_supported_os = "Agent tracking is Linux-only in this version.",
}
-- The fixed error_code vocabulary of watch.py; an unknown code uses `internal`.
sections.ERRORS = {
    tree_too_large = "This pane runs too many processes for TODO to check.",
    process_ended = "The agent process ended while TODO was reading it.",
    reader_failed = "The TODO reader failed.",
    reader_timeout = "The TODO reader took too long and was stopped.",
    bad_output = "The TODO reader returned something TODO can't trust, so nothing is shown.",
    home_lookup = "TODO could not find the home folder of the agent's account.",
    os_error = "The system refused a read TODO needed.",
    internal = "TODO hit an internal error while reading this agent.",
}
sections.TODOS = {
    none = "This agent keeps no todo list.",
    none_yet = "No todo list in this session yet.",
    ok_empty = "The todo list is empty.",
    format_changed = sections.STATUS.format_changed,
}
sections.PLAN = {
    none = "No plan invocation in the recent session.",
    unresolved = "The requested plan is not in the Glitch plans folder.",
    unreadable = "The requested plan can't be read.",
    invalid = "The plan's checkpoint block is not valid, so TODO can't show it.",
}
sections.PLAN.no_read = "No plan detected for this pane."
sections.CHOSEN = "Chosen by you"
sections.BROWSE = "browse-plans"
sections.LAST_SEEN = "last seen during a turn"
sections.OUTLINE_MARK = "From the plan's text"
sections.PARTIAL = "partial"
sections.NO_LANES = "The board has no lanes."
sections.NOTHING = "Nothing to show for this pane yet."
sections.WAITING = "Waiting for the first read of this pane. If this stays, update TODO to 0.11.0 or later on the computer you are viewing from."
sections.OPEN_BOARD = "todo-open-board"
sections.SETTINGS = "todo-settings"
sections.TURN_ON = "todo-turn-on"

-- Text for display: control characters removed, trimmed, capped. Nil when nothing is left.
local function clean(value: any, limit: number?): string?
    if type(value) ~= "string" or utf8.len(value) == nil then return nil end
    local out = value:gsub("%c", " "):match("^%s*(.-)%s*$")
    if out == "" then return nil end
    local cap = limit or MAX_TEXT
    if utf8.len(out) > cap then out = out:sub(1, utf8.offset(out, cap + 1) - 1) .. "…" end
    return out
end

local function accountName(owner: any): string
    if type(owner) == "string" and #owner <= 32 and owner:match("^[%a_][%w_.%-]*$") then return owner end
    return "another account"
end

function sections.sudoNotEnabled(owner: any): string
    return "This agent runs as " .. accountName(owner)
        .. ". Reading another account's session needs the TODO reader installed and allowed for sudo. See TODO Settings."
end
function sections.sudoRefused(owner: any): string
    return "This agent runs as " .. accountName(owner)
        .. ", and sudo refused the read. Reading another account's session needs the TODO reader installed and allowed for sudo. See TODO Settings."
end

-- The plain sentence for a reader result's top status; nil for ok and ok_empty.
function sections.statusSentence(watch: any, owner: any): string?
    local status = if type(watch) == "table" then watch.status else nil
    if status == "ok" or status == "ok_empty" then return nil end
    if status == "sudo_not_enabled" then return sections.sudoNotEnabled(owner) end
    if status == "sudo_refused" then return sections.sudoRefused(owner) end
    if status == "error" then return sections.ERRORS[watch.error_code] or sections.ERRORS.internal end
    return sections.STATUS[status] or sections.ERRORS.internal
end

function sections.agentName(adapter: any): string
    return AGENT_NAMES[adapter] or "Agent"
end

local function fileName(path: any): string
    local name = if type(path) == "string" then path:match("([^/\\]+)$") else nil
    return clean(name, 120) or "plan"
end

local function textList(list: any, max: number): { string }
    local out = {}
    if type(list) ~= "table" then return out end
    for _, line in list do
        local value = clean(line)
        if value then table.insert(out, value) end
        if #out >= max then break end
    end
    return out
end

local READABLE = { ok = true, ok_empty = true, format_changed = true }
-- Did the watcher detect a plan invocation that names a plan? (A plan that resolved, even if it can't be read.)
-- An unresolved argument or no invocation is not a detection: the manual fallback stays offered.
-- An `unconfirmed` plan is deliberately NOT detected: it is a weak mention (as typed, never opened),
-- so a plan the user picked by hand (input.chosen) wins over it; the notice shows only when nothing was chosen.
function sections.detected(watch: any): boolean
    if type(watch) ~= "table" or not READABLE[watch.status] or type(watch.plan) ~= "table" then return false end
    return watch.plan.status == "ok" or watch.plan.status == "unreadable"
end

local function chosenSection(chosen: any): any?
    if type(chosen) ~= "table" or type(chosen.path) ~= "string" or view.validate(chosen.plan) ~= nil then return nil end
    return { kind = "plan", title = sections.CHOSEN, source = fileName(chosen.path), browse = true,
        view = { kind = "checkpoints", plan = chosen.plan } }
end

function sections.unconfirmedSentence(owner: any): string
    local name = accountName(owner)
    return "Requested in the prompt \u{2014} not opened for " .. (if name == "another account" then name else "another account (" .. name .. ")") .. "."
end

local function planSection(watch: any, owner: any): any?
    local status = watch.status
    if status == "not_supported_os" then
        return { kind = "plan", title = "Glitch plan", status = sections.STATUS.not_supported_os }
    end
    if status ~= "ok" and status ~= "ok_empty" and status ~= "format_changed" then return nil end
    local plan = if type(watch.plan) == "table" then watch.plan else {}
    if plan.status == "unconfirmed" then
        -- Shown as typed, never opened. Two causes, both in another account: a skill_read mention (weakly confirmed: the model read the skill file, never opened for another account), or a relative operand with no recorded working folder to resolve against.
        return { kind = "plan", title = "Glitch plan", source = clean(plan.path, 400), status = sections.unconfirmedSentence(owner) }
    end
    if plan.status ~= "ok" then
        return { kind = "plan", title = "Glitch plan", source = if plan.path then fileName(plan.path) else nil,
            status = sections.PLAN[plan.status] or sections.PLAN.none }
    end
    local out = {
        kind = "plan",
        title = if PLAN_LABELS[plan.label] then plan.label else "Last requested plan",
        source = fileName(plan.path),
    }
    local pv = plan.view
    if type(pv) == "table" and pv.kind == "checkpoints" and view.validate(pv.plan) == nil then
        out.view = { kind = "checkpoints", plan = pv.plan }
    elseif type(pv) == "table" and pv.kind == "outline" then
        out.view = {
            kind = "outline",
            title = clean(pv.title) or "Plan",
            start_here = textList(pv.start_here, 12),
            checkpoints = textList(pv.checkpoints, 30),
            progress = textList(pv.progress, 5),
        }
    else
        out.status = sections.PLAN.invalid
    end
    return out
end

local function agentSection(watch: any, owner: any): any
    local out = { kind = "todos", title = sections.agentName(watch.adapter), source = "todo list" }
    if watch.proof == "last_seen" then out.suffix = sections.LAST_SEEN end
    local top = sections.statusSentence(watch, owner)
    -- The one message whose fix is a setting carries its own button; sudo_refused is not fixed by turning anything on.
    out.turnOn = watch.status == "sudo_not_enabled"
    if watch.status == "ambiguous" then
        local names = {}
        for _, c in (if type(watch.candidates) == "table" then watch.candidates else {}) do
            if type(c) == "table" then
                local pid = if type(c.pid) == "number" and c.pid % 1 == 0 then string.format(" (process %.0f)", c.pid) else ""
                table.insert(names, sections.agentName(c.adapter) .. pid)
            end
            if #names >= 16 then break end
        end
        out.candidates = names
    end
    if top and watch.status ~= "format_changed" then
        out.status = top
        return out
    end
    local todos = if type(watch.todos) == "table" then watch.todos else {}
    if todos.status == "ok" then
        local items = {}
        for _, item in (if type(todos.items) == "table" then todos.items else {}) do
            local text = if type(item) == "table" then clean(item.text) else nil
            if text and TODO_STATES[item.state] then table.insert(items, { text = text, state = item.state }) end
            if #items >= MAX_TODOS then break end
        end
        out.items = items
        if #items == 0 then
            -- Claude: an empty valid list reads "empty"; any other agent may simply not have written one yet.
            out.status = if watch.adapter == "claude" then sections.TODOS.ok_empty else sections.TODOS.none_yet
        end
    else
        -- Claude keeps no list unless its todo tools are on; every other agent with an empty valid list has simply not written one yet.
        local emptyText = if watch.adapter == "claude" then sections.TODOS.none else sections.TODOS.none_yet
        out.status = if todos.status == "none" or (todos.status == "ok_empty" and watch.adapter ~= "claude") then emptyText else (sections.TODOS[todos.status] or top or sections.TODOS.none)
    end
    return out
end

local function boardSection(board: any): any?
    if type(board) ~= "table" then return nil end
    local lanes = {}
    for _, lane in (if type(board.lanes) == "table" then board.lanes else {}) do
        if type(lane) == "table" and type(lane.count) == "number" and lane.count >= 0 and lane.count % 1 == 0 then
            table.insert(lanes, { title = clean(lane.title, 80) or "Untitled lane", count = lane.count })
        end
        if #lanes >= MAX_LANES then break end
    end
    return {
        kind = "board",
        title = "TODO.md board",
        source = clean(board.path, 400) or "TODO.md",
        lanes = lanes,
        partial = board.partial == true,
        -- cx.board opens only a file on this machine: a remote (or unknown) pane gets no Open board.
        canOpen = board.remote == false,
        status = if #lanes == 0 then sections.NO_LANES else nil,
    }
end

-- The view model: the present sections, always in the order plan -> todos -> board.
function sections.build(input: any): { any }
    local out = {}
    local watch = if type(input) == "table" and type(input.watch) == "table" then input.watch else nil
    if watch and input.glitch == true then
        local found = sections.detected(watch)
        -- Detection always wins; otherwise a plan chosen by hand, else the reason plus "Browse plans".
        local plan = if found then planSection(watch, input.owner) else chosenSection(input.chosen)
        if not found and plan == nil then
            plan = planSection(watch, input.owner) or { kind = "plan", title = "Glitch plan", status = sections.PLAN.no_read }
            plan.browse = true
        end
        if plan then table.insert(out, plan) end
    end
    if watch then table.insert(out, agentSection(watch, input.owner)) end
    local board = boardSection(if type(input) == "table" then input.board else nil)
    if board then table.insert(out, board) end
    return out
end

-- A BoardSnapshot (cx.board:read) as the board input: lane counts include each lane's omitted cards,
-- and the summary is partial whenever the snapshot left any card or lane out.
function sections.boardFromSnapshot(snapshot: any, remote: boolean): any?
    if type(snapshot) ~= "table" or type(snapshot.lanes) ~= "table" then return nil end
    local lanes, partial = {}, type(snapshot.more) == "number" and snapshot.more > 0
    for _, lane in snapshot.lanes do
        local more = if type(lane.more) == "number" and lane.more > 0 then lane.more else 0
        if more > 0 then partial = true end
        local cards = if type(lane.cards) == "table" then #lane.cards else 0
        table.insert(lanes, { title = lane.title, count = cards + more })
    end
    return { path = snapshot.path, remote = remote, lanes = lanes, partial = partial }
end

-- ---------------------------------------------------------------- drawing

-- Checklist rows know pending/active/blocked/done; a cancelled todo is no longer open work, so it
-- is drawn as done with a "Cancelled" note.
local function todoRow(index: number, item: any): any
    local status = if item.state == "cancelled" then "done" else item.state
    return { id = "todo-" .. index, text = item.text, status = status, note = if item.state == "cancelled" then "Cancelled" else nil }
end

local function head(ui, section: any): any
    local meta = section.source
    if section.suffix then meta = (if meta then meta .. " · " else "") .. section.suffix end
    local spans = { ui.span(section.title, "strong") }
    if meta then table.insert(spans, ui.span(" · " .. meta, "muted")) end
    return spans
end

local function muted(ui, text: string): any
    return ui.text({ ui.span(text, "muted") })
end

local function drawPlan(ui, section: any, opts: any): { any }
    local body = {}
    if section.status then table.insert(body, muted(ui, section.status)) end
    local pv = section.view
    if pv and pv.kind == "checkpoints" then
        table.insert(body, ui.text({ ui.span(view.displayTitle(pv.plan, nil), "strong") }))
        local drawn = view.draw(ui, pv.plan, "Local", nil, nil, nil, opts.selectedCheckpoint, opts.wide, false)
        table.insert(body, drawn.main)
    elseif pv and pv.kind == "outline" then
        table.insert(body, ui.text({ ui.span(pv.title, "strong") }))
        table.insert(body, muted(ui, sections.OUTLINE_MARK))
        if #pv.start_here > 0 then
            table.insert(body, ui.text({ ui.span("START HERE", "strong") }))
            for _, line in pv.start_here do table.insert(body, ui.text(line)) end
        end
        if #pv.checkpoints > 0 then
            local items = {}
            for index, line in pv.checkpoints do table.insert(items, { id = "outline-" .. index, text = line, status = "pending" }) end
            table.insert(body, ui.text({ ui.span("Checkpoints", "strong") }))
            table.insert(body, ui.node("checklist", { key = "outline-checkpoints", mode = "full", phases = { { id = "outline", items = items } } }))
        end
        if #pv.progress > 0 then
            table.insert(body, ui.text({ ui.span("Latest progress", "strong") }))
            for _, line in pv.progress do table.insert(body, ui.text(line)) end
        end
    end
    if section.browse then
        table.insert(body, ui.el("button", { key = "browse-plans", text = "Browse plans", actions = { click = sections.BROWSE } }))
    end
    return body
end

local function drawTodos(ui, section: any): { any }
    local body = {}
    if section.status then table.insert(body, muted(ui, section.status)) end
    for _, name in section.candidates or {} do table.insert(body, muted(ui, "· " .. name)) end
    if section.turnOn then
        table.insert(body, ui.el("button", { key = "turn-on-cross-account", text = "Turn on", actions = { click = sections.TURN_ON } }))
    end
    if section.items and #section.items > 0 then
        local rows = {}
        for index, item in section.items do table.insert(rows, todoRow(index, item)) end
        table.insert(body, ui.node("checklist", { key = "agent-todos", mode = "full", phases = { { id = "todos", items = rows } } }))
    end
    return body
end

local function drawBoard(ui, section: any): { any }
    local body = {}
    if section.status then table.insert(body, muted(ui, section.status)) end
    local parts = {}
    for _, lane in section.lanes do table.insert(parts, lane.title .. " " .. string.format("%.0f", lane.count)) end
    if #parts > 0 then
        local spans = { ui.span(table.concat(parts, " · ")) }
        if section.partial then table.insert(spans, ui.span(" · " .. sections.PARTIAL, "muted")) end
        table.insert(body, ui.text(spans))
    end
    if section.canOpen then
        table.insert(body, ui.el("button", { key = "open-board", text = "Open board", actions = { click = sections.OPEN_BOARD } }))
    end
    return body
end

-- The row at the top right of every TODO view: one Settings button, on its own row so it covers nothing.
function sections.toolbar(ui): any
    return ui.node("row", { key = "todo-toolbar", justify = "end" }, {
        ui.el("button", { key = "todo-settings", text = "Settings", actions = { click = sections.SETTINGS } }),
    })
end

-- model: sections.build(...). opts (optional): { sync = hidden plan-sync node text, selectedCheckpoint, wide,
-- waiting = the pane is attached but not read yet (an empty model then says so, not "Nothing to show") }.
-- Returns { main = node }, like plan_view.draw, so the host can set it as the pane's view.
function sections.draw(ui, model: { any }, opts: any?): any
    local o = opts or {}
    local children = {}
    for _, section in model do
        local body
        if section.kind == "plan" then body = drawPlan(ui, section, o)
        elseif section.kind == "todos" then body = drawTodos(ui, section)
        else body = drawBoard(ui, section) end
        table.insert(children, ui.card(head(ui, section), body, { key = "section-" .. section.kind }))
    end
    if #children == 0 then table.insert(children, muted(ui, if o.waiting == true then sections.WAITING else sections.NOTHING)) end
    if o.sync then table.insert(children, view.syncNode(ui, o.sync)) end
    return { main = ui.col(children) }
end

return sections

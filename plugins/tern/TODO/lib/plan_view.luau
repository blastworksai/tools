-- English-first native checklist, derived from Felipe Carneiro's MIT session-list renderer.
-- Interactive plans only. Blastworks.ai, COMMANDER-993.
-- Schema 1 is checkpoints only. Schema 2 nests checkpoint -> task -> file/step/validation item.
-- validate() is the host-side twin of bin/todo.py validate(): the host draws only a plan that
-- passes it, so a helper that drifts cannot put an unchecked shape on screen.
local view = {}

local STATES = { pending = true, active = true, blocked = true, done = true }
local STATE_LABELS = { pending = "Pending", active = "Active", blocked = "Blocked", done = "Done" }
local KINDS = { file = "File", step = "Step", validation = "Check" }
local MAX_CHECKPOINTS, MAX_TASKS, MAX_ITEMS, MAX_ENTITIES = 30, 20, 30, 500
local PLAN_ID = "^plan%-%x%x%x%x%x%x%x%x%x%x%x%x$"
local ENTITY_ID = "^[a-z][a-z0-9_%-]*$"
view.MAX_ENTITIES = MAX_ENTITIES

local function known(entity, allowed)
    for key in entity do if not allowed[key] then return false end end
    return true
end
-- Code points Python's str.strip() removes (str.isspace), so schema-1 text length agrees with
-- bin/todo.py: the Lua %s class is ASCII-only and would count a U+00A0 edge as content.
local function isSpace(cp: number): boolean
    return (cp >= 9 and cp <= 13) or (cp >= 0x1C and cp <= 0x20) or cp == 0x85 or cp == 0xA0 or cp == 0x1680
        or (cp >= 0x2000 and cp <= 0x200A) or cp == 0x2028 or cp == 0x2029 or cp == 0x202F or cp == 0x205F or cp == 0x3000
end
local function text(value, limit)
    if type(value) ~= "string" or utf8.len(value) == nil then return false end
    local first, last, count = nil, nil, 0
    for _, cp in utf8.codes(value) do
        count += 1
        if not isSpace(cp) then
            if first == nil then first = count end
            last = count
        end
    end
    if first == nil then return false end
    local length = last - first + 1
    return length >= 1 and length <= limit
end
local function entity(item, label, extra, ids, active)
    if type(item) ~= "table" or type(item.id) ~= "string" or not item.id:match(ENTITY_ID) or #item.id > 40 or ids.seen[item.id] ~= nil then
        return label .. " ids must be stable and unique across the whole plan"
    end
    local allowed = { id = true, text = true, state = true, reason = true }
    for key in extra do allowed[key] = true end
    if not known(item, allowed) then return label .. " has an unsupported field" end
    if not text(item.text, 240) then return label .. " text must contain 1-240 characters" end
    if type(item.state) ~= "string" or not STATES[item.state] then return "unsupported " .. label .. " state" end
    if item.reason ~= nil and not text(item.reason, 400) then return "blocked reason must contain 1-400 characters" end
    if (item.state == "blocked") ~= (item.reason ~= nil) then return "only blocked " .. label .. "s carry a required reason" end
    if ids.count >= MAX_ENTITIES then return "too many checkpoints, tasks and steps" end
    ids.seen[item.id] = item.state; ids.count += 1
    if item.state == "active" then table.insert(active, item.id) end
    return nil
end

-- Returns nil when the plan is a valid closed shape, else the first reason.
function view.validate(plan: any): string?
    if type(plan) ~= "table" or type(plan.checkpoints) ~= "table" then return "Source returned an invalid checkpoint report." end
    if type(plan.plan_id) ~= "string" or not plan.plan_id:match(PLAN_ID) or not text(plan.title, 160) then
        return "Source returned an invalid checkpoint report."
    end
    if plan.schema ~= 1 and plan.schema ~= 2 then return "unsupported checkpoint schema" end
    if not known(plan, { schema = true, plan_id = true, title = true, current = true, checkpoints = true }) then return "checkpoint block has an unsupported field" end
    if #plan.checkpoints < 1 or #plan.checkpoints > MAX_CHECKPOINTS then return "use 1-30 agreed checkpoints" end
    -- Ids live in their own table: a plan id such as "count" must not collide with the counter.
    local ids: any, active = { count = 0, seen = {} }, {}
    for _, checkpoint in plan.checkpoints do
        local problem = entity(checkpoint, "checkpoint", if plan.schema == 2 then { tasks = true } else {}, ids, active)
        if problem then return problem end
        local tasks = checkpoint.tasks or {}
        if type(tasks) ~= "table" or #tasks > MAX_TASKS then return "a checkpoint holds at most 20 tasks" end
        for _, task in tasks do
            problem = entity(task, "task", { items = true }, ids, active)
            if problem then return problem end
            local items = task.items or {}
            if type(items) ~= "table" or #items > MAX_ITEMS then return "a task holds at most 30 items" end
            for _, item in items do
                if type(item) ~= "table" or not KINDS[item.kind] then return "an item needs kind file, step or validation" end
                problem = entity(item, "item", { kind = true, path = true }, ids, active)
                if problem then return problem end
                if (item.kind == "file") ~= (item.path ~= nil) then return "only file items carry a required path" end
                if item.path ~= nil and not text(item.path, 240) then return "file path must contain 1-240 characters" end
            end
        end
    end
    local current = plan.current
    if current ~= nil and (type(current) ~= "string" or (ids.seen[current] ~= "active" and ids.seen[current] ~= "blocked")) then
        return "current must name an active/blocked entity, or be null"
    end
    -- Parallel builders may leave several entities active at once; current is optional focus on one active/blocked entity.
    return nil
end

-- Flat, ordered list of every entity: { id, kind, parent, depth, text, state, reason, path }.
-- kind is checkpoint | task | file | step | validation. Order is plan order; ids are the identity.
function view.entities(plan: any): { any }
    local out = {}
    for _, cp in plan.checkpoints do
        table.insert(out, { id = cp.id, kind = "checkpoint", depth = 1, text = cp.text, state = cp.state, reason = cp.reason })
        for _, task in cp.tasks or {} do
            table.insert(out, { id = task.id, kind = "task", parent = cp.id, depth = 2, text = task.text, state = task.state, reason = task.reason })
            for _, item in task.items or {} do
                table.insert(out, { id = item.id, kind = item.kind, parent = task.id, depth = 3, text = item.text, state = item.state, reason = item.reason, path = item.path })
            end
        end
    end
    return out
end

-- Per-kind { done, total } so the header shows real progress, never an inferred one.
function view.totals(plan: any): any
    local totals = {}
    for _, kind in { "checkpoint", "task", "file", "step", "validation" } do totals[kind] = { done = 0, total = 0 } end
    for _, e in view.entities(plan) do
        totals[e.kind].total += 1
        if e.state == "done" then totals[e.kind].done += 1 end
    end
    return totals
end

local function progress(plan: any): string
    local totals = view.totals(plan)
    local parts = { "Checkpoints " .. totals.checkpoint.done .. "/" .. totals.checkpoint.total }
    for _, pair in { { "task", "Tasks" }, { "file", "Files" }, { "step", "Steps" }, { "validation", "Checks" } } do
        local t = totals[pair[1]]
        if t.total > 0 then table.insert(parts, pair[2] .. " " .. t.done .. "/" .. t.total) end
    end
    return table.concat(parts, " · ")
end

-- The host gives this view a combined caption and path. Execution host names and addresses
-- are routing data, so only keep the transport name for the host-generated captions.
local function sourceDisplay(source: string): (string, string?)
    local caption, path = source:match("^(.-): (.+)$")
    if not caption then
        if source == "Local" or source == "SSH" then return source, nil end
        return "Plan source", source:match("[/\\]") and source or nil
    end
    if caption == "Local" or caption:match("^Local ·") then return "Local", path end
    if caption == "SSH" or caption:match("^SSH ") then return "SSH", path end
    -- A second separator makes a custom caption ambiguous. A label must be plain text.
    if path:find(": ", 1, true) == nil and #caption <= 80 and caption:match("^[%w][%w _%-]*$") then
        return caption, path
    end
    return "Plan source", path
end

local function safeText(value: string, fallback: string, sourcePath: string?): string
    if value:find("[%c/\\@`$=]") or value:find("%.env%f[%W]") or value:find("%.sock%f[%W]") or value:find("%f[%S]%-%-[%w]")
        or (sourcePath ~= nil and sourcePath ~= "" and value:find(sourcePath, 1, true)) then
        return fallback
    end
    return value
end

function view.displayTitle(plan: any, sourcePath: string?): string
    return if plan then safeText(plan.title, "Plan", sourcePath) else "TODO"
end

local PRIVATE_PATH_PARTS = {
    home = true, users = true, root = true, private = true, tmp = true, var = true, run = true, opt = true,
    secrets = true, credentials = true, id_rsa = true, id_ed25519 = true,
    ["memory-private"] = true, ["glitch-mem"] = true, ["plugin-data"] = true,
}

local function safeRelativePath(path: string, sourcePath: string?): string?
    local relative = path:gsub("^%./", "")
    if relative == "" or relative:find("//", 1, true) or relative:sub(1, 1) == "/" or relative:sub(-1) == "/" then return nil end
    if sourcePath and (sourcePath == path or sourcePath == relative) then return nil end
    for part in relative:gmatch("[^/]+") do
        local lower = part:lower()
        if not part:match("^[%w_][%w_.%-]*$") or PRIVATE_PATH_PARTS[lower]
            or lower:match("%.sock$") or lower:match("%.pem$") or lower:match("%.key$") then return nil end
    end
    return relative
end

local function safeReason(reason: string, sourcePath: string?): string
    -- Keep prose around ordinary file references without exposing the file names from free text.
    local redacted = reason:gsub("%S+", function(token)
        local before, path, after = token:match("^([%(\"']*)([%w_./%-]*/[%w_./%-]*%.[%w_%-]+)([%)\"',:!?;%.]*)$")
        if path and safeRelativePath(path, sourcePath) then return before .. "[file path withheld]" .. after end
        return token
    end)
    return safeText(redacted, "Blocked reason withheld", sourcePath)
end

local PREFIX = { "", "  ▸ ", "      · " }
local function row(plan: any, e: any, label: string, sourcePath: string?): any
    if e.depth == 3 then label = KINDS[e.kind] .. " · " .. label end
    local note = if e.reason then safeReason(e.reason, sourcePath) else nil
    local path = if e.path then safeRelativePath(e.path, sourcePath) else nil
    if path then note = if note then note .. " · " .. path else path end
    return { id = e.id, text = (if plan.current == e.id then "Current · " else "") .. PREFIX[e.depth] .. label, status = e.state, note = note }
end

-- Match known reader conditions and render fixed copy. Raw errors can include paths,
-- process diagnostics or command output, even when they start with a familiar message.
local READ_ERRORS = {
    { "No plan is attached.", "No plan is attached. Close this panel and attach a plan." },
    { "this session is not working on a published plan", "This session is not working on a published plan." },
    { "the publishing agent process has ended", "The publishing agent process ended or changed. Attach the plan again." },
    { "the publishing session identity changed", "The publishing session changed. Attach the plan again." },
    { "this session published a different plan", "A different plan is published. Attach the intended plan." },
    { "This file now belongs to a different plan.", "The source has a different plan. Attach the intended plan." },
    { "the published file now belongs to a different plan", "The source has a different plan. Attach the intended plan." },
    { "SSH plan read timed out.", "The SSH plan read timed out." },
    { "The plan read timed out.", "The plan read timed out." },
    { "PLAN checkpoint block exceeds", "The checkpoint block exceeds 1 MiB." },
    { "PLAN needs one explicit TERN-SESSION checkpoint block", "The plan needs one explicit checkpoint block." },
    { "Source returned an invalid checkpoint report", "The source returned an invalid checkpoint report." },
    { "Could not start the read-only source reader", "Could not start the source reader. Check Python 3 and Tern." },
}

function view.readError(errorText: string): string
    local remotePrefix = "Remote PLAN: "
    if errorText:sub(1, #remotePrefix) == remotePrefix then errorText = errorText:sub(#remotePrefix + 1) end
    for _, message in READ_ERRORS do
        if errorText:sub(1, #message[1]) == message[1] then return message[2] end
    end
    return "Check the plan source and your access."
end

-- Return the pane's surviving choice, the checkpoint containing the current
-- entity, or the first checkpoint. Keyboard and draw use the same order.
function view.checkpointIndex(plan: any, selected: string?): number
    local current = plan.current
    local default = 1
    for index, checkpoint in plan.checkpoints do
        if checkpoint.id == selected then return index end
        if checkpoint.id == current then default = index end
        for _, task in checkpoint.tasks or {} do
            if task.id == current then default = index end
            for _, item in task.items or {} do
                if item.id == current then default = index end
            end
        end
    end
    return default
end

local function checkpointDetail(ui, plan, checkpoint, sourcePath, wide)
    local details, items = {}, {}
    if checkpoint.reason then
        table.insert(details, ui.text(safeReason(checkpoint.reason, sourcePath)))
    end
    for _, task in checkpoint.tasks or {} do
        table.insert(items, row(plan, { id = task.id, depth = 2, state = task.state, reason = task.reason },
            safeText(task.text, "Task", sourcePath), sourcePath))
        for _, item in task.items or {} do
            table.insert(items, row(plan, {
                id = item.id, depth = 3, kind = item.kind, state = item.state, reason = item.reason, path = item.path,
            }, safeText(item.text, "Description withheld", sourcePath), sourcePath))
        end
    end
    if #items > 0 then
        table.insert(details, ui.node("checklist", {
            key = "checkpoint-children", mode = "full", phases = { { id = checkpoint.id, items = items } },
        }))
    end
    if #details == 0 then return nil end
    return ui.card("Details", details, { key = "checkpoint-detail", basis = if wide then 0.5 else nil })
end

-- The one hidden, keyed node the window reads through the pane surface (lib/plan_publish says what it holds).
-- It is a node of this view, so it is read the same way whichever machine the session runs on.
function view.syncNode(ui, text: string)
    local node = ui.text(text)
    node.p = node.p or {}
    node.p.key = "plan-sync"
    node.p.role = "todo.plan"
    node.p.hidden = true
    return node
end

-- `sync` is the optional text of the hidden plan-sync node, drawn in every state.
-- An explicit checkpoint id takes precedence over the checkpoint containing the current item.
function view.draw(ui, plan, source, errorText, updated, sync, selectedCheckpointId, wide, canChoosePlan)
    local function main(children, dock)
        if sync then table.insert(children, view.syncNode(ui, sync)) end
        return { main = ui.col(children), dock = dock }
    end
    if errorText then
        local fallback = if canChoosePlan then ui.el("button", {
            key = "browse-plans", text = "Browse plans", actions = { click = "browse-plans" },
        }) else nil
        if errorText:match("^No plan is published for this session yet%.") then
            return main({ ui.node("progress", { key = "checkpoints", label = "Waiting for a plan…" }), fallback })
        end
        if errorText:match("^Waiting for a plan is paused") then
            return main({ ui.text("Waiting for a plan is paused."), fallback })
        end
        return main({
            ui.node("checklist", {
                key = "checkpoints", mode = "full",
                phases = {{ id = "error", items = {{ id = "error", text = "Couldn’t load plan", status = "blocked", note = view.readError(errorText) }} }},
            }),
            fallback,
        })
    end
    if not plan then
        return main({
            ui.text({ ui.span("Loading plans…", "title") }),
            ui.node("skeleton", { key = "checkpoints", shape = "rows", rows = 4 }),
        })
    end
    local sourceLabel, sourcePath = sourceDisplay(source)
    local currentIndex = view.checkpointIndex(plan, nil)
    local selected = plan.checkpoints[if selectedCheckpointId then view.checkpointIndex(plan, selectedCheckpointId) else currentIndex]
    local selectors = {}
    for _, checkpoint in plan.checkpoints do
        local label = safeText(checkpoint.text, "Checkpoint", sourcePath)
        local current = if plan.current == checkpoint.id then "Current · " else ""
        local active = selected.id == checkpoint.id
        -- The native button chip is measured at its full label width. A
        -- button-role action row gives the text the pane's wrapping width.
        table.insert(selectors, ui.el("div", {
            key = "checkpoint-" .. checkpoint.id, class = "todo-checkpoint", min = { h = "2lines" },
            attrs = { role = "button", tabindex = "0", ["aria-pressed"] = if active then "true" else "false" },
            actions = { click = "todo-checkpoint=" .. plan.plan_id .. ":" .. checkpoint.id },
        }, { ui.text({
            ui.span(current .. label, if active then "strong" else nil),
            ui.span(" · " .. STATE_LABELS[checkpoint.state], "muted"),
        }) }))
    end
    local sourceInfo = { ui.text({ ui.span("Source · " .. sourceLabel, "muted") }) }
    if type(updated) == "string" and updated:match("^%d%d%d%d%-%d%d%-%d%d %d%d:%d%d:%d%d UTC$") then
        table.insert(sourceInfo, ui.text({ ui.span("Last read " .. updated, "muted") }))
    end
    local children = {
        ui.text({ ui.span(view.displayTitle(plan, sourcePath), "title") }),
        ui.text({ ui.span(progress(plan), "muted") }),
    }
    local detail = checkpointDetail(ui, plan, selected, sourcePath, wide)
    local checkpoints = ui.node("col", { key = "checkpoints", basis = if wide and detail then 0.5 else nil }, selectors)
    if wide and detail then
        table.insert(children, ui.node("row", { key = "plan-body", gap = "sm", align = "start" }, { checkpoints, detail }))
    else
        table.insert(children, checkpoints)
        if detail then table.insert(children, detail) end
    end
    return main(children, ui.col(sourceInfo))
end

return view

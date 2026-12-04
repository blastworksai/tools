--!strict
-- Stacked TODO view: the Glitch plan, the agent's todo list and the TODO.md board of one pane. Blastworks.ai; MIT.
-- TODO 0.11.0 (SKILLS-360): the host watches the attached pane through bin/watch.py (read-only, any agent CLI)
-- instead of waiting for the agent to publish a plan. The view follows the pane's process; never another pane number.
local view = require("./lib/plan_view")
local sections = require("./lib/sections")
local selection = require("./lib/host_selection")
local plan_publish = require("./lib/plan_publish")
local status_prompt = require("./status/status_prompt")
local board_claim = require("./lib/board_claim")
local picker = require("./lib/plan_picker")
local KIND = tern.plugin.id .. ".list"
local WATCH = tern.plugin.dir .. "/bin/watch.py"
local TODO_PY = tern.plugin.dir .. "/bin/todo.py"

type Selection = { mode: string, label: string, request: string, cwd: string? }
type CheckpointSelection = { plan_id: string, checkpoint_id: string }
type State = {
    panel: number,
    selection: Selection?,
    selectionStarted: boolean?,
    finished: boolean?,
    label: string?,
    pane_pid: number?,
    pane_birth: string?,
    ended: boolean?,
    notice: string?,
    error: string?,
    watch: any?,
    board: any?,
    prefs: selection.Prefs?,
    checkpoint: CheckpointSelection?,
    publisher: plan_publish.Publisher,
    watcher: selection.Watcher?,
    -- watcher bookkeeping (lib/host_selection): generation, read token, poll chain, leases, hint, session
    attach_gen: number?,
    reading: any?,
    polling: boolean?,
    chain: number?,
    visible: { [string]: number }?,
    hint: selection.Hint?,
    session: string?,
    -- the manual fallback (Browse plans): the open plan list, and the plan chosen from it
    picker: picker.Catalog?,
    picker_revision: number?,
    choosing: number?,
    chosen: selection.Chosen?,
}
local instances: { [number]: State } = {}
local pythonApi: selection.InterpreterApi = {
    run = function(argv: { string }, options: selection.RunOptions, callback: (result: ProcessResult) -> ())
        tern.process.run(argv, options, function(result: ProcessResult) callback(result) end)
    end,
}
local python = selection.interpreter(pythonApi, tern.runtime.os)

-- The pane process's birth, `linux:<boot id>:<start ticks>` (/proc stat field 22 plus the boot id), so a reused
-- pid is never followed. "" when unreadable on Linux; nil elsewhere.
local function paneBirth(pid: number): string?
    if tern.runtime.os ~= "linux" then return nil end
    local booted, boot = pcall(tern.fs.read, "/proc/sys/kernel/random/boot_id", 256)
    if not booted or type(boot) ~= "string" then return "" end
    boot = boot:gsub("%s+", "")
    if boot == "" or boot:find("[^0-9a-f%-]") then return "" end
    local ok, text = pcall(tern.fs.read, "/proc/" .. string.format("%.0f", pid) .. "/stat", 4096)
    if not ok or type(text) ~= "string" then return "" end
    local rest = text:match("^.*%)%s+(.*)$")
    if rest == nil then return "" end
    local index = 2 -- the first field after the command name is field 3
    for word in rest:gmatch("%S+") do
        index += 1
        if index == 22 then
            if not word:find("^[0-9]+$") then return "" end
            return "linux:" .. boot .. ":" .. word
        end
    end
    return ""
end

local function hasCheckpoint(plan: any, id: string): boolean
    for _, checkpoint in plan.checkpoints do
        if checkpoint.id == id then return true end
    end
    return false
end
-- The checkpoint plan this view shows (and syncs), when there is one.
local function shownPlan(state: State): any?
    local prefs = state.prefs or selection.DEFAULT_PREFS
    return selection.syncFor(state, prefs.glitch, view.validate)
end
local function publish(state: State, plan: any?)
    state.publisher.publish(plan)
end
local function live(state: State): boolean
    return selection.live(state, instances, tern.pane.list(), KIND, publish)
end
local function redraw(state: State, cx: BlockCx)
    if live(state) then pcall(function() cx:render() end) end
end
local function chooseCheckpoint(state: State, cx: BlockCx, value: string): boolean
    local plan = shownPlan(state)
    if not plan or cx.pane ~= state.panel or not live(state) then return false end
    local planId, checkpointId = value:match("^([^:]+):([^:]+)$")
    if planId ~= plan.plan_id or not checkpointId or not hasCheckpoint(plan, checkpointId) then return false end
    state.checkpoint = { plan_id = plan.plan_id, checkpoint_id = checkpointId }
    return true
end

local function watcherFor(state: State, cx: BlockCx): selection.Watcher
    local existing = state.watcher
    if existing then return existing end
    local made = selection.watcher(state, {
        run = function(arguments: { string }, done: (result: ProcessResult?, problem: string?) -> ())
            python.run(arguments, { timeout_ms = selection.WATCH_TIMEOUT_MS }, done)
        end,
        timer = function(ms: number, fn: () -> ()) tern.timer(ms, function() fn() end) end,
        now = function(): number return tern.now() end,
        decode = function(text: string): any return tern.json.decode(text) end,
        live = function(): boolean return live(state) end,
        changed = function() redraw(state, cx) end,
        publish = function(plan: any?) publish(state, plan) end,
        birth = paneBirth,
        script = WATCH,
    }, view.validate)
    state.watcher = made
    return made
end

-- The manual fallback: list this host's checkpoint plans (todo.py plans), as the host did before 0.11.0.
local function offerPlans(state: State, cx: BlockCx)
    local revision = (state.picker_revision or 0) + 1
    state.picker_revision = revision
    local pending: picker.Catalog = { revision = revision }
    state.picker = pending
    redraw(state, cx)
    python.run({ "-I", TODO_PY, "plans" }, { timeout_ms = 6000 }, function(result, problem)
        if not live(state) or state.picker ~= pending then return end
        if result then
            local ok, envelope = pcall(tern.json.decode, result.stdout or "")
            state.picker = picker.catalog(revision, result.status, if ok then envelope else nil)
        else
            state.picker = { revision = revision, error = problem or "Could not list plans on this host." }
        end
        redraw(state, cx)
    end)
end
-- Read one chosen plan (todo.py source, revalidated against the catalog's Glitch root) and show it "Chosen by you".
local function readChosen(state: State, cx: BlockCx, path: string, root: string)
    local gen = state.attach_gen
    local mine = (state.choosing or 0) + 1
    state.choosing = mine
    python.run({ "-I", TODO_PY, "source", "--plan", path, "--glitch-root", root }, { timeout_ms = 6000 }, function(result, problem)
        if not live(state) or state.choosing ~= mine or state.attach_gen ~= gen then return end
        local ok, envelope = pcall(tern.json.decode, if result then result.stdout or "" else "")
        local plan = if ok and type(envelope) == "table" and envelope.ok == true then envelope.plan else nil
        if result == nil or result.status ~= 0 or plan == nil or view.validate(plan) ~= nil then
            cx:toast("error", "Could not read the chosen plan.", problem)
            return
        end
        watcherFor(state, cx).choose(path, plan)
    end)
end

tern.block.define("list", {
    font = "sans",
    init = function(cx: BlockCx, args: { string }, saved: any): State
        local state: State = { panel = cx.pane, publisher = plan_publish.new(tern.json.encode, tern.now) }
        -- A plan an earlier instance of this panel published must not outlive a reload.
        state.publisher.clear()
        local restored = selection.restoreWatch(saved, tern.runtime.os == "linux")
        if restored.notice then
            state.notice = restored.notice
        elseif restored.pane_pid then
            state.pane_pid = restored.pane_pid; state.pane_birth = restored.pane_birth; state.label = restored.label
        elseif saved == nil and type(args[1]) == "string" then
            local ok, source = pcall(tern.json.decode, args[1])
            if ok and type(source) == "table" and source.mode == "selected" and type(source.request) == "string" and #source.request <= 128
                and type(source.label) == "string" and #source.label <= 400 then
                state.selection = source
                state.label = source.label
            end
        end
        if not state.pane_pid and not state.selection and not state.notice then state.error = selection.NOT_ATTACHED end
        instances[cx.pane] = state
        watcherFor(state, cx)
        if state.selection then
            tern.timer(3000, function()
                if live(state) and not state.selectionStarted then
                    state.finished = true; instances[state.panel] = nil
                    cx:toast("error", "The selected split could not be confirmed. Attach again."); cx:exit(1)
                end
            end)
        end
        -- A restored view resumes when a window shows it (its lease kicks the poll).
        return state
    end,
    view = function(state: State, cx: BlockCx): BlockView
        local sync = state.publisher.payload()
        local toolbar = sections.toolbar(tern.ui)
        if state.picker then
            local listed = picker.draw(tern.ui, state.picker, view.syncNode(tern.ui, sync))
            return { main = tern.ui.col({ toolbar, listed.main :: Node }), dock = listed.dock }
        end
        local plan = shownPlan(state)
        local checkpoint = state.checkpoint
        local selectedCheckpoint = if plan and checkpoint and checkpoint.plan_id == plan.plan_id then checkpoint.checkpoint_id else nil
        local cols = if cx then cx.cols else nil
        local input = selection.viewInput(state)
        local model = sections.build(input)
        local drawn = sections.draw(tern.ui, model, { selectedCheckpoint = selectedCheckpoint, wide = type(cols) == "number" and cols >= 112, waiting = input.waiting })
        local message = state.notice or state.error
        local children = { toolbar }
        if message then table.insert(children, tern.ui.text({ tern.ui.span(message, "muted") })) end
        if message == nil or #model > 0 then table.insert(children, drawn.main) end
        table.insert(children, view.syncNode(tern.ui, sync))
        return { main = tern.ui.col(children) }
    end,
    title = function(state: State): string
        local watch = state.watch
        if type(watch) == "table" and type(watch.adapter) == "string" then return "TODO · " .. sections.agentName(watch.adapter) end
        return "TODO"
    end,
    save = function(state: State): any
        return selection.saveWatch(state)
    end,
    key = function(state: State, key: Key, cx: BlockCx): boolean
        if key.ctrl or key.alt or key.meta or key.shift or (key.name ~= "up" and key.name ~= "down") then return false end
        local plan = shownPlan(state)
        if not plan or #plan.checkpoints < 2 then return false end
        local choice = state.checkpoint
        local position = view.checkpointIndex(plan, if choice and choice.plan_id == plan.plan_id then choice.checkpoint_id else nil)
        local nextPosition = position + (if key.name == "up" then -1 else 1)
        local checkpoint = plan.checkpoints[nextPosition]
        if not checkpoint then return false end
        return chooseCheckpoint(state, cx, plan.plan_id .. ":" .. checkpoint.id)
    end,
    event = function(state: State, event: UiEvent, cx: BlockCx)
        local literalCheckpoint = if event.ev == "action" and event.value == nil and type(event.act) == "string"
            then event.act:match("^todo%-checkpoint=(.*)$") else nil
        if event.ev == "action" and (event.act == "todo-checkpoint" or literalCheckpoint) then
            local value = literalCheckpoint or event.value
            if type(value) == "string" and chooseCheckpoint(state, cx, value) then
                pcall(function() cx:render() end)
            end
            return
        end
        if event.ev == "action" and event.act == sections.BROWSE then
            if live(state) and selection.canBrowse(state) then offerPlans(state, cx) end
            return
        end
        local catalog = state.picker
        if catalog and event.ev == "action" and type(event.act) == "string" then
            if not live(state) then return end
            if event.act == "refresh-plans" then offerPlans(state, cx); return end
            if event.act == "close-plans" then state.picker = nil; redraw(state, cx); return end
            local literal = if event.value == nil then event.act:match("^choose%-plan=(.*)$") else nil
            local value = literal or (if event.act == "choose-plan" then event.value else nil)
            local chosen = if type(value) == "string" then picker.selected(catalog, value) else nil
            if chosen and catalog.root then
                state.picker = nil
                redraw(state, cx)
                readChosen(state, cx, chosen.path, catalog.root)
                return
            end
        end
        if event.ev == "action" and (event.act == sections.SETTINGS or event.act == sections.TURN_ON) then
            -- TODO Settings and the settings store are window-only: the click is counted in the hidden sync node.
            if live(state) then
                if event.act == sections.SETTINGS then state.publisher.requestSettings() else state.publisher.requestTurnOn() end
                redraw(state, cx)
            end
            return
        end
        if event.ev == "action" and event.act == sections.OPEN_BOARD then
            -- cx.board is window-only: the click is counted in the hidden sync node, and the window opens the board.
            if live(state) then state.publisher.requestOpen(); redraw(state, cx) end
            return
        end
        -- A window shows this view: its lease (with its settings and the board summary) keeps the poll running.
        local lease = selection.leaseEvent(event, function(text: string): any return tern.json.decode(text) end)
        if lease ~= nil then
            if live(state) then watcherFor(state, cx).lease(lease.rid, lease.prefs, lease.board) end
            return
        end
        if selection.wakeEvent(event) then
            -- The window selected the session this view serves again: clear and look again now.
            if live(state) then watcherFor(state, cx).reattach() end
            return
        end
        local selected = state.selection
        if not selected or state.selectionStarted or not live(state) or event.ev ~= "action" or event.id ~= "main" or event.act ~= "confirm-selection" or event.value ~= selected.request then return end
        state.selectionStarted = true
        local ok = pcall(function()
            -- SKILLS-174: the attach args carry no client window key (it is not host identity). "" names this daemon's own first
            -- window; the resolver then walks every window key this daemon itself lists.
            selection.resolve(state.panel, "", function() return live(state) end, function(pid: number?, why: string?)
                if not live(state) then return end
                if pid == nil then
                    state.finished = true; instances[state.panel] = nil
                    cx:toast("error", why or "Could not identify the selected native session."); cx:exit(1); return
                end
                state.selection = nil
                watcherFor(state, cx).attach(pid, paneBirth(pid))
                pcall(function() cx:save() end)
            end)
        end)
        if not ok then
            state.finished = true; instances[state.panel] = nil
            cx:toast("error", "Could not inspect the selected native session."); cx:exit(1)
        end
    end,
    -- No checkpoint editing, canonical writes, prompt sending or work adoption.
})

require("./updater/host").register()
status_prompt.host_serve()
-- One host per daemon serialises board writes: only one window at a time may add cards to a board.
board_claim.host_serve({ kv = tern.kv, now = os.time, timer = function(ms: number, fn: (any?) -> ()) return tern.timer(ms, fn) end, token = function(): string return "host" end })

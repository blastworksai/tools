--!strict
-- Interactive-plan view. Blastworks.ai, COMMANDER-993, MIT.
-- Identity is the explicitly selected source + immutable plan_id, never another pane number.
local view = require("./lib/plan_view")
local polling = require("./lib/polling")
local selection = require("./lib/host_selection")
local picker = require("./lib/plan_picker")
local settings = require("./lib/settings")
local plan_publish = require("./lib/plan_publish")
local status_prompt = require("./status/status_prompt")
local board_claim = require("./lib/board_claim")
local KIND = tern.plugin.id .. ".list"

type Source = {
    path: string,
    plan_id: string?,
    publication: { [string]: any }?,
    ssh: string?,
    label: string?,
    manual_root: string?,
}
type Selection = { mode: string, label: string, request: string, cwd: string? }
type Plan = { schema: number?, plan_id: string, title: string, current: string?, checkpoints: { any } }
type CheckpointSelection = { plan_id: string, checkpoint_id: string }
type State = {
    panel: number,
    source: Source?,
    plan_id: string?,
    bindingSaved: boolean?,
    waitSaved: boolean?,
    selection: Selection?,
    selectionStarted: boolean?,
    discover_pid: number?,
    discover_birth: string?,
    patient: boolean?,
    leases: { [string]: number }?,
    hadWait: boolean?,
    dormant: boolean?,
    discovery_label: string?,
    discovery_cwd: string?,
    picker: picker.Catalog?,
    picker_revision: number?,
    finished: boolean?,
    reading: boolean?,
    plan: Plan?,
    checkpoint: CheckpointSelection?,
    error: string?,
    updated: string?,
    terminal: boolean?,
    failures: number?,
    publisher: plan_publish.Publisher,
}
local instances: { [number]: State } = {}
local pythonApi: selection.InterpreterApi = {
    run = function(argv: { string }, options: selection.RunOptions, callback: (result: ProcessResult) -> ())
        tern.process.run(argv, options, function(result: ProcessResult) callback(result) end)
    end,
}
local python = selection.interpreter(pythonApi, tern.runtime.os)
local setupPython = selection.interpreter(pythonApi, tern.runtime.os, 11)

local HOOK_SETUP_POLL_MS = 1000
local HOOK_SETUP_TIMEOUT_MS = 12000

local function hookSetupResult(result: ProcessResult?, problem: string?)
    if result == nil then
        tern.log.warn("TODO hook setup: " .. (problem or "Could not start Python 3."))
        return
    end
    if result.timed_out then
        tern.log.warn("TODO hook setup: timed out. The next eligible load can retry.")
        return
    end
    local decoded, envelope = pcall(tern.json.decode, result.stdout)
    if not decoded or type(envelope) ~= "table" or type(envelope.message) ~= "string"
        or type(envelope.state) ~= "string" then
        tern.log.warn("TODO hook setup: the installer did not return a result.")
        return
    end
    local message = "TODO hook setup (" .. envelope.state .. "): " .. envelope.message
    if result.status == 0 and envelope.ok == true then
        tern.log.info(message)
    else
        tern.log.warn(message)
    end
end

local function serveHookSetup()
    local plugin = tern.plugin
    local directory = plugin.dir:gsub("\\", "/")
    local data = plugin.data:gsub("\\", "/")
    local config = directory:match("^(.+)/plugins/[^/]+$")
    if config == nil or directory ~= config .. "/plugins/" .. plugin.id
        or data ~= config .. "/plugin-data/" .. plugin.id then return end
    local wasEnabled = false
    local pending = false
    local running = false
    local function step()
        local enabled = settings.load(tern.kv).glitch == true
        if enabled ~= wasEnabled then pending = enabled end
        wasEnabled = enabled
        if pending and not running then
            pending = false
            running = true
            local helper = plugin.dir .. "/integrations/glitch-plan-session-view/install_hooks.py"
            setupPython.run({ "-I", helper, "--plugin-data", plugin.data }, { timeout_ms = HOOK_SETUP_TIMEOUT_MS }, function(result, problem)
                running = false
                hookSetupResult(result, problem)
            end)
        end
        tern.timer(HOOK_SETUP_POLL_MS, step)
    end
    tern.timer(0, step)
end

local function sourceValid(source: any): boolean
    return type(source) == "table" and type(source.path) == "string" and source.path ~= ""
        and (source.ssh == nil or (type(source.ssh) == "string" and source.ssh ~= ""))
        and (source.label == nil or (type(source.label) == "string" and #source.label <= 400))
        and (source.manual_root == nil or (type(source.manual_root) == "string" and source.manual_root ~= ""
            and source.ssh == nil and source.publication == nil))
end
local function hasCheckpoint(plan: Plan, id: string): boolean
    for _, checkpoint in plan.checkpoints do
        if checkpoint.id == id then return true end
    end
    return false
end
-- The window half reads the last plan this panel validated from this view's own hidden node (board sync), through
-- the pane surface, so it works whichever machine the session runs on (lib/plan_publish, lib/plan_read).
-- A failed read, a closed panel or a fresh start removes it, so a window never syncs a stale success.
local function publish(state: State, plan: Plan?)
    -- A plan chosen for display does not become the session's automatic sync source.
    state.publisher.publish(if state.source and state.source.manual_root then nil else plan)
end
local function live(state: State): boolean
    return selection.live(state, instances, tern.pane.list(), KIND, publish)
end
local function later(state: State, ms: number, fn: () -> ())
    selection.schedule(state, function(delay: number, f: () -> ()) return tern.timer(delay, f) end, ms, fn)
end
local function redraw(state: State, cx: BlockCx)
    if live(state) then pcall(function() cx:render() end) end
end
local function chooseCheckpoint(state: State, cx: BlockCx, value: string): boolean
    local plan = state.plan
    if not plan or state.plan_id ~= plan.plan_id or state.picker or cx.pane ~= state.panel or not live(state) then return false end
    local planId, checkpointId = value:match("^([^:]+):([^:]+)$")
    if planId ~= plan.plan_id or not checkpointId or not hasCheckpoint(plan, checkpointId) then return false end
    state.checkpoint = { plan_id = plan.plan_id, checkpoint_id = checkpointId }
    return true
end
local function canBrowse(state: State): boolean
    return state.source == nil and state.selection == nil and state.error ~= nil
end
local function offerPlans(state: State, cx: BlockCx)
    if state.picker then return end
    local revision = (state.picker_revision or 0) + 1
    state.picker_revision = revision
    local pending: picker.Catalog = { revision = revision }
    state.picker = pending
    redraw(state, cx)
    local arguments = { "-I", tern.plugin.dir .. "/bin/todo.py", "plans" }
    if state.discovery_cwd then table.insert(arguments, "--cwd"); table.insert(arguments, state.discovery_cwd) end
    python.run(arguments, { timeout_ms = 6000 }, function(result, problem)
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
local function helperArguments(state: State, helper: string): { string }
    if state.discover_pid then
        local arguments = { "-I", helper, "discover", "--parent-pid", tostring(state.discover_pid), "--with-identity" }
        -- The process this view first saw: a PID reused by another process ends the wait instead of being followed.
        if state.discover_birth then table.insert(arguments, "--parent-birth"); table.insert(arguments, state.discover_birth) end
        return arguments
    end
    local source = state.source
    if source == nil then return {} end
    if source.publication then
        local binding = { path = source.path, plan_id = state.plan_id, publication = source.publication }
        return { "-I", helper, "published", "--binding", tern.json.encode(binding) }
    end
    local arguments = { "-I", helper, "source", "--plan", source.path }
    if source.ssh then table.insert(arguments, "--ssh"); table.insert(arguments, source.ssh) end
    if source.manual_root then table.insert(arguments, "--glitch-root"); table.insert(arguments, source.manual_root) end
    return arguments
end
local function refresh(state: State, cx: BlockCx)
    if not live(state) or not selection.hasWork(state) or state.reading then return end
    state.reading = true
    local discovering = state.discover_pid ~= nil
    local helper = tern.plugin.dir .. "/bin/todo.py"
    python.run(helperArguments(state, helper), { timeout_ms = 6000 }, function(result, problem)
        if not live(state) then return end
        state.reading = false
        if discovering and not state.discover_pid then refresh(state, cx); return end
        if result == nil or result.timed_out then
            state.plan = nil; publish(state, nil)
            state.error = if result then "The plan read timed out." else
                problem or "Could not start the read-only source reader. Tern 0.9.8+ and Python 3 are required."
            state.failures = (state.failures or 0) + 1
            redraw(state, cx)
            later(state, selection.retryDelay(state, polling.delay(state.source ~= nil and state.source.ssh ~= nil, state.failures), tern.now()), function() refresh(state, cx) end)
            return
        end
        local decoded, envelope = pcall(tern.json.decode, result.stdout or "")
        if state.discover_pid then
            if decoded and type(envelope) == "table" and type(envelope.parent_birth) == "string" and state.discover_birth == nil then
                state.discover_birth = envelope.parent_birth
            end
            -- Sync on and this view serves the attached session: wait for the plan instead of closing. The window says
            -- so by event (it holds the settings and the binding; this machine's plugin store is not the window's).
            local outcome = selection.discoveryStep(result.status, decoded, envelope, selection.patience(state, tern.now()), state.hadWait)
            local delay = selection.settle(state, outcome)
            if outcome.action == "wait" then
                publish(state, nil)
                -- Persist the waiting view (selection.saveState) so a plugin reload resumes it.
                if not state.waitSaved then state.waitSaved = pcall(function() cx:save() end) end
                redraw(state, cx)
                later(state, delay :: number, function() refresh(state, cx) end)
                return
            end
            if outcome.action == "dormant" then
                -- No window asked recently: keep the binding and the open view, say so, and poll slowly (the same
                -- discovery step) so a later plan is found, a closed pane is dropped and an ended process ends the view.
                publish(state, nil)
                redraw(state, cx)
                later(state, delay :: number, function() refresh(state, cx) end)
                return
            end
            if outcome.action == "none" then
                state.error = selection.WAITING
                publish(state, nil)
                redraw(state, cx)
                later(state, selection.WAIT_MS, function() refresh(state, cx) end)
                return
            end
            if outcome.action == "active" then
                local discovered: Source = outcome.source
                discovered.label = state.discovery_label
                state.source = discovered
                state.picker = nil
                state.plan_id = discovered.plan_id; state.discover_pid = nil
                state.error = nil; state.terminal = false; state.failures = 0; state.dormant = false
                refresh(state, cx); return
            end
            local message = outcome.error or "Could not resolve this session's plan publication."
            state.plan = nil; publish(state, nil); state.error = message
            if outcome.action == "terminal" then
                state.finished = true; instances[state.panel] = nil
                pcall(function() cx:toast("error", view.readError(message)) end)
                cx:exit(1); return
            end
            state.terminal = false
            state.failures = (state.failures or 0) + 1
            redraw(state, cx)
            later(state, selection.retryDelay(state, polling.delay(false, state.failures), tern.now()), function() refresh(state, cx) end)
            return
        end
        state.terminal = decoded and type(envelope) == "table" and envelope.terminal == true
        local plan = if decoded and type(envelope) == "table" then envelope.plan else nil
        local invalid = if type(plan) == "table" then view.validate(plan) else nil
        if result.status ~= 0 or not decoded or type(envelope) ~= "table" or envelope.ok ~= true or type(plan) ~= "table" then
            state.plan = nil; publish(state, nil)
            state.error = if decoded and type(envelope) == "table" and type(envelope.error) == "string" then envelope.error else "Could not read the selected source. Check its location, access and Python 3."
        elseif invalid ~= nil then
            state.plan = nil; publish(state, nil); state.error = "Source returned an invalid checkpoint report: " .. invalid
        elseif state.plan_id ~= nil and state.plan_id ~= plan.plan_id then
            state.plan = nil; publish(state, nil); state.error = "This file now belongs to a different plan. Close this panel and explicitly attach the intended plan."
        else
            local needsSave = not state.bindingSaved
            state.plan_id = plan.plan_id
            state.plan = plan
            local checkpoint = state.checkpoint
            if checkpoint and (checkpoint.plan_id ~= plan.plan_id or not hasCheckpoint(plan, checkpoint.checkpoint_id)) then
                state.checkpoint = nil
            end
            publish(state, plan)
            state.error = nil
            state.updated = os.date("!%Y-%m-%d %H:%M:%S UTC")
            if needsSave then
                local saved = pcall(function() cx:save() end)
                state.bindingSaved = saved
            end
        end
        state.failures = if state.error then (state.failures or 0) + 1 else 0
        redraw(state, cx)
        if not state.terminal then
            later(state, polling.delay(state.source ~= nil and state.source.ssh ~= nil, state.failures), function() refresh(state, cx) end)
        end
    end)
end

tern.block.define("list", {
    font = "sans",
    init = function(cx: BlockCx, args: { string }, saved: any): State
        local state: State = { panel = cx.pane, publisher = plan_publish.new(tern.json.encode, tern.now) }
        -- A plan an earlier instance of this panel published must not outlive a reload.
        state.publisher.clear()
        -- A saved binding can only read the same selected source and stable plan id.
        -- Legacy bare-pane saves/args are deliberately not migrated or followed.
        local restored = selection.restoreState(saved, sourceValid, tern.now())
        if restored.source then
            state.source = restored.source; state.plan_id = restored.plan_id; state.bindingSaved = true
        elseif restored.discover_pid then
            -- Only a view that waits for a plan is saved with a session, so it was patient; the window says otherwise by event.
            state.discover_pid = restored.discover_pid; state.discover_birth = restored.discover_birth
            state.discovery_label = restored.discovery_label; state.discovery_cwd = restored.discovery_cwd
            state.waitSaved = true; state.leases = restored.leases; state.hadWait = true
        elseif saved == nil and type(args[1]) == "string" then
            local ok, source = pcall(tern.json.decode, args[1])
            if ok and type(source) == "table" and source.mode == "selected" and type(source.request) == "string" and #source.request <= 128 and type(source.label) == "string" and #source.label <= 400 then
                state.selection = source
                state.discovery_cwd = selection.validCwd(source.cwd)
            elseif ok and sourceValid(source) then
                state.source = source
                if type(args[2]) == "string" and #args[2] <= 80 and args[2]:match("^plan%-%x+$") then state.plan_id = args[2] end
            end
        end
        if not state.source and not state.discover_pid and not state.selection then state.error = "No plan is attached. Close this panel and use TODO: attach to this panel." end
        instances[cx.pane] = state
        if state.selection then
            tern.timer(3000, function()
                if live(state) and not state.selectionStarted then
                    state.finished = true; instances[state.panel] = nil
                    cx:toast("error", "The selected split could not be confirmed. Attach again."); cx:exit(1)
                end
            end)
        end
        later(state, 1, function() refresh(state, cx) end)
        return state
    end,
    view = function(state: State, cx: BlockCx): BlockView
        local sync = state.publisher.payload(selection.patience(state, tern.now()))
        if state.picker then return picker.draw(tern.ui, state.picker, view.syncNode(tern.ui, sync)) end
        local selected = state.source
        local source = if selected then (if selected.label then selected.label .. ": " elseif selected.ssh then "SSH " .. selected.ssh .. ": " else "Local: ") .. selected.path else ""
        local checkpoint = state.checkpoint
        local selectedCheckpoint = if state.plan and checkpoint and checkpoint.plan_id == state.plan.plan_id then checkpoint.checkpoint_id else nil
        local cols = if cx then cx.cols else nil
        return view.draw(tern.ui, state.plan, source, state.error, state.updated, sync, selectedCheckpoint,
            type(cols) == "number" and cols >= 112, canBrowse(state))
    end,
    title = function(state: State): string
        return view.displayTitle(state.plan, state.source and state.source.path)
    end,
    save = function(state: State): any
        return selection.saveState(state)
    end,
    key = function(state: State, key: Key, cx: BlockCx): boolean
        if key.ctrl or key.alt or key.meta or key.shift or (key.name ~= "up" and key.name ~= "down") then return false end
        local plan = state.plan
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
        if event.ev == "action" and event.act == "browse-plans" and canBrowse(state) and live(state) then
            offerPlans(state, cx)
            return
        end
        local catalog = state.picker
        if catalog and event.ev == "action" and live(state) then
            if event.act == "refresh-plans" then
                state.picker = nil
                offerPlans(state, cx)
                return
            end
            local chosen = if event.act == "choose-plan" and type(event.value) == "string" then picker.selected(catalog, event.value) else nil
            if chosen and catalog.root then
                state.source = { path = chosen.path, manual_root = catalog.root, label = state.discovery_label }
                state.plan_id = chosen.plan_id
                state.picker = nil; state.discover_pid = nil
                state.error = nil; state.failures = 0; state.terminal = false
                redraw(state, cx)
                refresh(state, cx)
                return
            end
        end
        -- The window tells this view whether to keep waiting for a plan; it is shown back in the plan-sync node.
        local lease = selection.waitLease(event)
        if lease ~= nil then
            if live(state) then
                local changed = selection.applyLease(state, lease, tern.now())
                if lease.on and state.dormant then
                    state.dormant = false; state.error = selection.WAITING; changed = true
                    later(state, 1, function() refresh(state, cx) end)
                end
                if changed then redraw(state, cx) end
            end
            return
        end
        if selection.wakeEvent(event) then
            if live(state) and (selection.wake(state) or (state.source ~= nil and state.source.publication ~= nil and state.terminal)) then
                -- A deliberate reattach can retry the exact source after a clear.
                -- The reader still refuses a different process, path or plan id.
                later(state, 1, function() refresh(state, cx) end)
            end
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
                state.discover_pid = pid; state.discovery_label = selected.label; state.selection = nil
                refresh(state, cx)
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
serveHookSetup()
-- One host per daemon serialises board writes: only one window at a time may add cards to a board.
board_claim.host_serve({ kv = tern.kv, now = os.time, timer = function(ms: number, fn: (any?) -> ()) return tern.timer(ms, fn) end, token = function(): string return "host" end })

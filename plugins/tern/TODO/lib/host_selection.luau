--!strict
-- Resolve only through the owning host's native split and process inventory.
-- Blastworks.ai; MIT. Native CLI transport is shared with the estate's SPAWN design.
local Native=require("./native_cli")
local binding=require("./selected_binding")
local sections=require("./sections")
local selection={}

export type ProcessResult = {
    status: number,
    stdout: string,
    stderr: string,
    timed_out: boolean,
}
-- Native process options retain a required deadline for TODO helper calls.
export type RunOptions = {
    cwd: string?,
    env: { [string]: string }?,
    stdin: string?,
    timeout_ms: number,
}
export type InterpreterApi = {
    run: (argv: { string }, options: RunOptions, callback: (result: ProcessResult) -> ()) -> (),
}
export type HelperCallback = (result: ProcessResult?, problem: string?) -> ()
export type Interpreter = {
    run: (arguments: { string }, options: RunOptions, callback: HelperCallback) -> (),
}

local INTERPRETERS: { { string } } = { { "py", "-3" }, { "python" }, { "python3" } }
local VERSION_PROBE = "import sys;print('TODO_PYTHON_3={}.{}'.format(*sys.version_info[:2]));sys.exit(sys.version_info.major != 3)"

local function argvWith(prefix: { string }, suffix: { string }): { string }
    local argv = table.clone(prefix)
    for _, value in suffix do table.insert(argv, value) end
    return argv
end

local function python3Version(result: ProcessResult): number?
    if result.status ~= 0 or result.timed_out then return nil end
    local output = result.stdout:gsub("\r\n", "\n"):gsub("\n$", "")
    return tonumber(output:match("^TODO_PYTHON_3=3%.(%d+)$"))
end

-- Only an unsuccessful probe selects another interpreter. Once a real Python 3
-- answers, the helper runs once and its own result is returned without fallback.
function selection.interpreter(api: InterpreterApi, operatingSystem: string?, minimumMinor: number?): Interpreter
    local selectedPrefix: { string }? = nil
    local candidates = table.clone(INTERPRETERS)
    if operatingSystem == "macos" then
        table.insert(candidates, { "/opt/homebrew/bin/python3" })
        table.insert(candidates, { "/usr/local/bin/python3" })
    end

    local function probe(index: number, done: (prefix: { string}?) -> ())
        local candidate = candidates[index]
        if candidate == nil then done(nil); return end
        local finished = false
        local started = pcall(function()
            api.run(argvWith(candidate, { "-I", "-c", VERSION_PROBE }), { timeout_ms = 3000 }, function(result)
                if finished then return end
                finished = true
                local version = python3Version(result)
                if version ~= nil and version >= (minimumMinor or 0) then done(candidate) else probe(index + 1, done) end
            end)
        end)
        if not started and not finished then finished = true; probe(index + 1, done) end
    end

    local function execute(prefix: { string }, arguments: { string }, options: RunOptions, callback: HelperCallback)
        local finished = false
        local started, problem = pcall(function()
            api.run(argvWith(prefix, arguments), options, function(result)
                if finished then return end
                finished = true
                callback(result, nil)
            end)
        end)
        if not started and not finished then
            finished = true
            selectedPrefix = nil
            callback(nil, "Could not start the Python 3 helper: " .. tostring(problem))
        end
    end

    return {
        run = function(arguments, options, callback)
            local function withPrefix(prefix: { string }?)
                if prefix == nil then
                    local problem = if minimumMinor then "Python 3." .. tostring(minimumMinor) .. " or later is required."
                        else "Python 3 is required. Tried py -3, python and python3; Microsoft Store aliases are not Python installations."
                    callback(nil, problem)
                else
                    execute(prefix, arguments, options, callback)
                end
            end
            if selectedPrefix ~= nil then
                withPrefix(selectedPrefix)
            else
                probe(1, function(prefix)
                    selectedPrefix = prefix
                    withPrefix(prefix)
                end)
            end
        end,
    }
end

export type NativeResult = { status: number, stdout: string }
export type NativeApi = {
    inspect: (window: string, options: RunOptions, callback: (result: NativeResult?, problem: string?) -> ()) -> (),
    process: (window: string, session: number, pane: number, options: RunOptions, callback: (result: NativeResult?, problem: string?) -> ()) -> (),
}
export type SelectionApi = {
    native: NativeApi,
    now: () -> number,
    timer: (ms: number, callback: () -> ()) -> any,
    decode: (text: string) -> any,
}
export type Resolver = {
    resolve: (panel: number, window: string, alive: () -> boolean, callback: (pid: number?, problem: string?) -> ()) -> (),
}

function selection.new(api: SelectionApi): Resolver
    local resolver = {} :: Resolver
    function resolver.resolve(panel: number, window: string, alive: () -> boolean, callback: (pid: number?, problem: string?) -> ())
        local deadline = api.now() + 8000
        local finished = false
        local function active(): boolean return not finished and alive() end
        local function finish(pid: number?, problem: string?)
            if finished or not alive() then return end
            finished = true
            callback(pid, problem)
        end
        api.timer(8000, function() if active() then finish(nil, "Native session inspection timed out.") end end)
        local function inspect(key: string, done: (inventory: any?, problem: string?) -> ())
            if not active() then return end
            local remaining = math.floor(deadline - api.now())
            if remaining <= 0 then finish(nil, "Native session inspection timed out."); return end
            local started = pcall(function()
                api.native.inspect(key, { timeout_ms = math.min(remaining, 2500) }, function(result, problem)
                    if not active() then return end
                    if problem or not result or result.status ~= 0 then done(nil, problem or "Could not inspect the selected execution host."); return end
                    local ok, value = pcall(api.decode, result.stdout or "")
                    done(if ok then value else nil, if ok then nil else "Invalid native host inventory.")
                end)
            end)
            if not started then finish(nil, "Could not start native host inspection.") end
        end
        local function locate(done: (found: binding.Binding?, problem: string?) -> ())
            inspect(window, function(first, problem)
                if not first then done(nil, problem); return end
                local keys: { string } = { window }
                local seen: { [string]: boolean } = { [window] = true }
                for _, client in first.clients or {} do
                    local key = client.window
                    if type(key) == "string" and #key <= 256 and not key:find("%c") and not seen[key] then
                        seen[key] = true; table.insert(keys, key)
                    end
                end
                if #keys > 8 then done(nil, "Too many native windows to identify this attach safely."); return end
                local matches: { binding.Binding } = {}
                local function accept(inventory: any, key: string): string?
                    local found, why = binding.resolve(inventory, panel)
                    if found then found.window = key; table.insert(matches, found)
                    elseif why ~= "pending" then return why end
                    return nil
                end
                local bad = accept(first, window)
                if bad then done(nil, bad); return end
                local function nextKey(index: number)
                    if index > #keys then
                        if #matches == 1 then done(matches[1])
                        elseif #matches == 0 then done(nil, "pending")
                        else done(nil, "The TODO panel belongs to multiple native windows.") end
                        return
                    end
                    inspect(keys[index], function(inventory, why)
                        if not inventory then done(nil, why); return end
                        local rejected = accept(inventory, keys[index])
                        if rejected then done(nil, rejected) else nextKey(index + 1) end
                    end)
                end
                nextKey(2)
            end)
        end
        local function start()
            locate(function(first, problem)
                if not first then
                    if problem == "pending" and api.now() < deadline then api.timer(100, start)
                    else finish(nil, problem) end
                    return
                end
                locate(function(second, why)
                    if not binding.same(first, second) or first.window ~= (second and second.window) then finish(nil, why or "The selected native split changed."); return end
                    local processWindow = first.window
                    if processWindow == nil then finish(nil, "The selected native split changed."); return end
                    local started = pcall(function()
                        api.native.process(processWindow, first.session, first.target, { timeout_ms = math.max(1, math.min(2500, deadline - api.now())) }, function(result, processProblem)
                            if not active() then return end
                            local ok, value = pcall(api.decode, if result then result.stdout or "" else "")
                            if processProblem or not result or result.status ~= 0 or not ok or type(value) ~= "table" or value.pane ~= first.target or type(value.child) ~= "table" or type(value.child.pid) ~= "number" or value.child.pid <= 0 or value.child.pid % 1 ~= 0 then
                                finish(nil, processProblem or "Could not identify the selected native process."); return
                            end
                            locate(function(last, changed)
                                if not binding.same(first, last) or first.window ~= (last and last.window) then finish(nil, changed or "The selected native split changed.")
                                else finish(value.child.pid) end
                            end)
                        end)
                    end)
                    if not started then finish(nil, "Could not start the native process inspection.") end
                end)
            end)
        end
        start()
    end
    return resolver
end
-- The most window leases (visible-view requesters) a view keeps; the oldest is dropped first.
selection.MAX_LEASES = 16
-- Is this view still the live one of its pane? A dropped or closed one is removed from `instances`, and the
-- plan it published is withdrawn.
function selection.live(state: any, instances: { [number]: any }, panes: { any }, kind: string, publish: (any, any) -> ()): boolean
    if state.finished or instances[state.panel] ~= state then publish(state, nil); return false end
    for _, pane in panes do
        if pane.pane == state.panel then return pane.program == kind end
    end
    instances[state.panel] = nil
    publish(state, nil)
    return false
end
-- The window's explicit re-attach of the session this view already serves: look again now.
function selection.wakeEvent(event: any): boolean
    return type(event) == "table" and event.ev == "action" and event.id == "main" and event.act == "sync-wake"
end
-- A requester id: a window's own random token.
function selection.validRequester(rid: any): boolean
    return type(rid) == "string" and #rid >= 1 and #rid <= 40 and rid:match("^[%w%-]+$") ~= nil
end
-- ---------------------------------------------------------------- watching the pane (TODO 0.11.0, SKILLS-360)
-- The host runs bin/watch.py for the attached pane's child process every POLL_MS while a window reports the TODO
-- view visible. Pure apart from the api it is given, so the suites drive it with fake timers and a fake runner.
--   * One read in flight per attachment. Each read carries a token: the attachment generation, the pane pid and
--     the cross-account setting it ran with. A result whose token no longer matches is dropped.
--   * A reattach, a settings change (Glitch or cross-account) and a change of agent session clear the view and the
--     hidden sync node before anything new is shown.
--   * The hint (CONTRACT.md) is the session ref last proven exactly, bound to the agent process that proved it:
--     watch.py's `agent` (pid + birth) and adapter. It goes back with --hint-pid/--hint-birth, and watch.py forwards
--     it only to that same process. A result naming another agent (a restart in the same pane) drops it.
--   * With Glitch on and no plan detected, the plan section offers "Browse plans" (lib/plan_picker, todo.py plans and
--     todo.py source, the road the host used before 0.11.0). A chosen plan is shown "Chosen by you" until a plan is
--     detected or the attachment changes: detection always wins.
--   * Polling runs only while a visibility lease is fresh. Each window renews its own lease every tick (requester
--     id, as the old wait leases), so two windows showing the view still make one poller.
selection.POLL_MS = 2000
selection.VISIBLE_MS = 6000
selection.WATCH_TIMEOUT_MS = 5800
selection.LEASE_ACT = "todo-lease"
selection.LEGACY_NOTICE = "This TODO view was saved by an older TODO, which waited for a published plan. TODO now follows the pane by itself: close this view and open TODO again from the status bar."
selection.NOT_ATTACHED = "No pane is attached. Close this view and open TODO from the status bar."
selection.PANE_ENDED = "The attached pane's process ended. Close this view and open TODO again."
selection.PANE_UNVERIFIED = "TODO cannot verify this pane's process, so it reads nothing. Close this view and attach again."
selection.UNVERIFIED_NOTICE = "TODO cannot verify which process this saved view followed, so it reads nothing. Close this view and open TODO again."

-- A pane birth the host can compare for good: `linux:<boot id>:<start ticks>`. Anything else is not proof.
function selection.fullBirth(birth: any): boolean
    return type(birth) == "string" and #birth <= 160 and string.match(birth, "^linux:[0-9a-f%-]+:[0-9]+$") ~= nil
end
selection.DEFAULT_PREFS = { glitch = false, board = true, cross = false }

local READER_STATUSES = {
    ok = true, ok_empty = true, no_agent = true, ambiguous = true, session_unknown = true, format_changed = true,
    sudo_refused = true, sudo_not_enabled = true, reader_missing = true, not_supported_os = true, error = true,
}
local READABLE = { ok = true, ok_empty = true, format_changed = true }

export type Prefs = { glitch: boolean, board: boolean, cross: boolean }
export type Hint = { key: string, ref: string, pid: number, birth: string }
-- A plan the owner chose by hand (the manual fallback), for the attachment generation it was chosen in.
export type Chosen = { path: string, plan: any, gen: number }
export type WatchApi = {
    -- Runs `python -I <arguments>`; done gets the process result or a problem sentence.
    run: (arguments: { string }, done: (result: ProcessResult?, problem: string?) -> ()) -> (),
    timer: (ms: number, fn: () -> ()) -> (),
    now: () -> number,
    decode: (text: string) -> any,
    -- Is this view still the live one of its pane?
    live: () -> boolean,
    -- Re-render the view.
    changed: () -> (),
    -- The hidden plan-sync node: the detected checkpoint plan, or nil.
    publish: (plan: any?) -> (),
    -- The pane process birth now ("" when unknown); nil api: births are not checked.
    birth: ((pid: number) -> string?)?,
    script: string,
}
export type Watcher = {
    kick: () -> (),
    choose: (path: string, plan: any) -> (),
    lease: (rid: string, prefs: Prefs, board: any?) -> (),
    attach: (pid: number, birth: string?) -> (),
    reattach: () -> (),
}

-- A synthetic closed result for a failure the host saw itself (the reader never ran or said nothing usable).
function selection.failure(code: string): any
    return { status = "error", adapter = nil, session_ref = nil, proof = nil, error_code = code,
        todos = { status = "none", items = {} }, plan = { status = "none" } }
end

-- The watcher's process result as a reader result: a table with a known status, else a fixed error code.
function selection.outcome(result: ProcessResult?, problem: string?, decode: (string) -> any): any
    if result == nil then return selection.failure("reader_failed") end
    if result.timed_out then return selection.failure("reader_timeout") end
    local ok, value = pcall(decode, result.stdout or "")
    if not ok or type(value) ~= "table" or type(value.status) ~= "string" or not READER_STATUSES[value.status] then
        return selection.failure("bad_output")
    end
    if value.adapter ~= nil and type(value.adapter) ~= "string" then return selection.failure("bad_output") end
    if value.session_ref ~= nil and (type(value.session_ref) ~= "string" or #value.session_ref > 200) then
        return selection.failure("bad_output")
    end
    local agent = value.agent
    if agent ~= nil and (type(agent) ~= "table" or type(agent.pid) ~= "number" or type(agent.birth) ~= "string"
        or (agent.owner ~= nil and type(agent.owner) ~= "string")) then
        return selection.failure("bad_output")
    end
    local board = value.board
    if board ~= nil and (type(board) ~= "table" or type(board.path) ~= "string" or type(board.lanes) ~= "table" or #board.lanes > 50) then
        return selection.failure("bad_output")
    end
    return value
end

-- The checkpoint plan the hidden sync node carries for this result: only a detected plan whose view is a
-- validated TERN-SESSION block, and only with Glitch on. `validate` is plan_view.validate.
function selection.syncPlan(watch: any, glitch: boolean, validate: (any) -> string?): any?
    if not glitch or type(watch) ~= "table" or not READABLE[watch.status] then return nil end
    local plan = watch.plan
    if type(plan) ~= "table" or plan.status ~= "ok" or type(plan.view) ~= "table" or plan.view.kind ~= "checkpoints" then return nil end
    local body = plan.view.plan
    if type(body) ~= "table" or validate(body) ~= nil then return nil end
    return body
end

-- The hint key: the agent process a result names (watch.py `agent`: pid + birth) and its adapter.
function selection.hintKey(agent: any, adapter: string?): string?
    if type(agent) ~= "table" or type(agent.pid) ~= "number" or type(agent.birth) ~= "string" or agent.birth == ""
        or type(adapter) ~= "string" then return nil end
    return string.format("%.0f", agent.pid) .. "|" .. agent.birth .. "|" .. adapter
end
-- The hint after one result. Only an exact proof sets it; a last_seen answer from the SAME agent process keeps it;
-- anything else (another pid or birth, another adapter, an unreadable result) drops it.
function selection.nextHint(hint: Hint?, result: any): Hint?
    if type(result) ~= "table" or not READABLE[result.status] then return nil end
    local key = selection.hintKey(result.agent, result.adapter)
    if key == nil then return nil end
    if result.proof == "exact" and type(result.session_ref) == "string" then
        return { key = key, ref = result.session_ref, pid = result.agent.pid, birth = result.agent.birth }
    end
    if result.proof == "last_seen" and hint ~= nil and hint.key == key and result.session_ref == hint.ref then return hint end
    return nil
end

-- The watch.py argument list (after the interpreter) for one read. The hint carries the agent process it was
-- proven for; watch.py hands it to the reader only when that process is still the one it chose.
function selection.watchArgs(script: string, pid: number, hint: Hint?, cross: boolean, board: boolean?, birth: string?): { string }
    local arguments = { "-I", script, "--pane-pid", string.format("%.0f", pid) }
    -- The pane process's birth: watch.py refuses a pid that is no longer that process (a reused pid).
    if type(birth) == "string" and birth ~= "" then
        table.insert(arguments, "--pane-birth"); table.insert(arguments, birth)
    end
    if hint ~= nil then
        table.insert(arguments, "--hint"); table.insert(arguments, hint.ref)
        table.insert(arguments, "--hint-pid"); table.insert(arguments, string.format("%.0f", hint.pid))
        table.insert(arguments, "--hint-birth"); table.insert(arguments, hint.birth)
    end
    if cross then table.insert(arguments, "--cross-account"); table.insert(arguments, "on") end
    if board then table.insert(arguments, "--board"); table.insert(arguments, "on") end
    return arguments
end

-- The chosen plan still in force: same attachment generation, Glitch on, and nothing detected since.
function selection.chosenPlan(state: any, glitch: boolean): Chosen?
    local chosen = state.chosen
    if not glitch or type(chosen) ~= "table" or chosen.gen ~= state.attach_gen or sections.detected(state.watch) then return nil end
    return chosen
end
-- What the hidden sync node carries: the detected checkpoint plan, else a plan the owner chose by hand.
function selection.syncFor(state: any, glitch: boolean, validate: (any) -> string?): any?
    local detected = selection.syncPlan(state.watch, glitch, validate)
    if detected then return detected end
    local chosen = selection.chosenPlan(state, glitch)
    return if chosen then chosen.plan else nil
end
-- The sections.build input for this view: the agent's account for the sudo sentences, the window's live board
-- summary for a local pane (it wins when present), else watch.py's summary of the pane host's TODO.md (remote: no
-- Open board), and the chosen plan.
function selection.viewInput(state: any): any
    local prefs = state.prefs or selection.DEFAULT_PREFS
    local watch = state.watch
    local agent = if type(watch) == "table" and type(watch.agent) == "table" then watch.agent else nil
    local board = nil
    if prefs.board then
        board = state.board
        if board == nil and type(watch) == "table" and type(watch.board) == "table" then
            board = { path = watch.board.path, lanes = watch.board.lanes, partial = watch.board.partial == true, remote = true }
        end
    end
    local chosen = selection.chosenPlan(state, prefs.glitch)
    local waiting = type(state.pane_pid) == "number" and watch == nil and not state.ended and state.error == nil
    return {
        waiting = waiting,
        watch = watch, glitch = prefs.glitch, board = board,
        owner = if agent and type(agent.owner) == "string" then agent.owner else nil,
        chosen = if chosen then { path = chosen.path, plan = chosen.plan } else nil,
    }
end
-- May the view offer "Browse plans"? Glitch on, the pane read at least once, and no plan detected.
function selection.canBrowse(state: any): boolean
    local prefs = state.prefs or selection.DEFAULT_PREFS
    return prefs.glitch == true and type(state.watch) == "table" and not sections.detected(state.watch)
end

-- A visibility lease: `{ev = "action", id = "main", act = "todo-lease", value = <json>}` where the JSON is
-- {r = requester, g = glitch, b = board setting, x = cross-account, bd = board summary or absent}.
function selection.leaseEvent(event: any, decode: (string) -> any): any?
    if type(event) ~= "table" or event.ev ~= "action" or event.id ~= "main" or event.act ~= selection.LEASE_ACT
        or type(event.value) ~= "string" or #event.value > 16000 then return nil end
    local ok, value = pcall(decode, event.value)
    if not ok or type(value) ~= "table" or not selection.validRequester(value.r) then return nil end
    if type(value.g) ~= "boolean" or type(value.b) ~= "boolean" or type(value.x) ~= "boolean" then return nil end
    local board = if type(value.bd) == "table" and type(value.bd.lanes) == "table" and #value.bd.lanes <= 50 then value.bd else nil
    return { rid = value.r, prefs = { glitch = value.g, board = value.b, cross = value.x }, board = board }
end

-- Visible while any window's lease is fresh; stale leases are dropped. At most MAX_LEASES are kept.
function selection.renewVisible(state: any, rid: string, now: number)
    local leases = state.visible or {}
    state.visible = leases
    leases[rid] = now
    local count = 0
    for _ in leases do count += 1 end
    while count > selection.MAX_LEASES do
        local oldest, oldestAt = nil, math.huge
        for other, at in leases do if other ~= rid and at < oldestAt then oldest, oldestAt = other, at end end
        if oldest == nil then break end
        leases[oldest] = nil; count -= 1
    end
end
function selection.isVisible(state: any, now: number): boolean
    local any = false
    if type(state.visible) == "table" then
        for rid, at in state.visible do
            if type(at) == "number" and now - at <= selection.VISIBLE_MS then any = true else state.visible[rid] = nil end
        end
    end
    return any
end

-- The view's persisted binding: the pane process it follows. A 0.10.x save (schema 2: a publication binding or a
-- discovery wait) is dropped and answered with a one-time notice; the next save is schema 3, so it never repeats.
function selection.saveWatch(state: any): any
    if type(state.pane_pid) == "number" then
        return { schema = 3, pane_pid = state.pane_pid, pane_birth = state.pane_birth, label = state.label }
    end
    return { schema = 3 }
end
function selection.restoreWatch(saved: any, linux: boolean?): any
    if type(saved) ~= "table" then return {} end
    if saved.schema ~= 3 then return { notice = selection.LEGACY_NOTICE } end
    local pid = saved.pane_pid
    if type(pid) ~= "number" or pid <= 0 or pid % 1 ~= 0 then return {} end
    -- A save that cannot prove it still names the same process is dropped, with a notice: on Linux the birth must
    -- be present and whole (empty, partial and absent all fail); only a host that has no births may go without.
    if saved.pane_birth ~= nil or linux ~= false then
        if not selection.fullBirth(saved.pane_birth) then return { notice = selection.UNVERIFIED_NOTICE } end
    end
    local birth = saved.pane_birth
    local label = if type(saved.label) == "string" and #saved.label <= 400 then saved.label else nil
    return { pane_pid = pid, pane_birth = birth, label = label }
end

-- Clear what the view shows and the sync node, and open a new attachment generation.
local function clearView(state: any, api: WatchApi)
    state.attach_gen = (state.attach_gen or 0) + 1
    state.watch = nil
    state.session = nil
    state.checkpoint = nil
    state.reading = nil
    state.chosen = nil
    api.publish(nil)
end

function selection.watcher(state: any, api: WatchApi, validate: (any) -> string?): Watcher
    local self = {} :: Watcher
    state.attach_gen = state.attach_gen or 0
    state.prefs = state.prefs or table.clone(selection.DEFAULT_PREFS)
    local function prefs(): Prefs return state.prefs end
    local function read()
        if state.reading ~= nil or type(state.pane_pid) ~= "number" or state.ended then return end
        local pid: number = state.pane_pid
        local function ended()
            state.ended = true; state.error = selection.PANE_ENDED
            clearView(state, api); api.changed()
        end
        if state.pane_birth == "" then
            -- A birth that proves nothing is never adopted later: the view stays closed to reads.
            state.ended = true; state.error = selection.PANE_UNVERIFIED
            clearView(state, api); api.changed(); return
        end
        if api.birth and state.pane_birth ~= nil and api.birth(pid) ~= state.pane_birth then ended(); return end
        local token = { gen = state.attach_gen, pid = pid, cross = prefs().cross, birth = state.pane_birth }
        state.reading = token
        api.run(selection.watchArgs(api.script, pid, state.hint, token.cross, prefs().board, token.birth), function(result, problem)
            if state.reading == token then state.reading = nil end
            if not api.live() then return end
            -- Stale: another attachment, another pane process or another cross-account setting since it started.
            if token.gen ~= state.attach_gen or token.pid ~= state.pane_pid or token.cross ~= prefs().cross then return end
            -- The pane process must still be the one this view attached to: a result read from a reused pid is dropped.
            if api.birth and state.pane_birth ~= nil and api.birth(pid) ~= state.pane_birth then
                ended(); return
            end
            local out = selection.outcome(result, problem, api.decode)
            local session = (out.adapter or "") .. "|" .. (out.session_ref or "")
            if state.session ~= nil and READABLE[out.status] and state.session ~= session then
                -- Another agent session: nothing of the old one may stay on screen or in the sync node.
                clearView(state, api)
            end
            if READABLE[out.status] then state.session = session end
            state.hint = selection.nextHint(state.hint, out)
            state.watch = out
            state.error = nil
            -- Detection always wins over a plan chosen by hand: the choice is forgotten, not just hidden.
            if sections.detected(out) then state.chosen = nil end
            api.publish(selection.syncFor(state, prefs().glitch, validate))
            api.changed()
        end)
    end
    local function tick(chain: number)
        if state.chain ~= chain then return end
        if not api.live() or not selection.isVisible(state, api.now()) or state.ended then state.polling = false; return end
        read()
        api.timer(selection.POLL_MS, function() tick(chain) end)
    end
    -- Start the poll chain when a window shows the view and nothing polls yet. Never doubles a chain.
    function self.kick()
        if state.polling or type(state.pane_pid) ~= "number" or state.ended then return end
        if not api.live() or not selection.isVisible(state, api.now()) then return end
        state.polling = true
        state.chain = (state.chain or 0) + 1
        tick(state.chain)
    end
    -- The owner chose a plan by hand (validated checkpoint plan): shown until a plan is detected.
    function self.choose(path: string, plan: any)
        state.chosen = { path = path, plan = plan, gen = state.attach_gen }
        api.publish(selection.syncFor(state, prefs().glitch, validate))
        api.changed()
    end
    function self.lease(rid: string, incoming: Prefs, board: any?)
        local before = prefs()
        selection.renewVisible(state, rid, api.now())
        state.board = board
        if before.glitch ~= incoming.glitch or before.cross ~= incoming.cross then
            state.prefs = table.clone(incoming)
            clearView(state, api)
            state.hint = nil
            -- The next read runs now, with the new setting; the old chain is retired.
            state.polling = false
            self.kick()
        else
            state.prefs = table.clone(incoming)
            self.kick()
        end
        api.changed()
    end
    -- A new pane process (the attach flow resolved it): a new generation, nothing old kept.
    function self.attach(pid: number, birth: string?)
        state.pane_pid = pid; state.pane_birth = birth; state.ended = nil; state.error = nil; state.notice = nil
        state.hint = nil
        clearView(state, api)
        state.polling = false
        if birth ~= nil and not selection.fullBirth(birth) then
            -- The birth could not be read (or is not whole): this view can never tell the pane from a reused pid.
            state.ended = true; state.error = selection.PANE_UNVERIFIED
            api.changed()
            return
        end
        self.kick()
        api.changed()
    end
    -- The window selected the same session again: clear and look again now.
    function self.reattach()
        if type(state.pane_pid) ~= "number" then return end
        clearView(state, api)
        state.polling = false
        self.kick()
        api.changed()
    end
    return self
end

function selection.resolve(panel: number, window: string, alive: () -> boolean, callback: (pid: number?, problem: string?) -> ())
    return selection.new({
        native = Native,
        now = function(): number return tern.now() end,
        timer = function(ms: number, fn: () -> ()) return tern.timer(ms, function() fn() end) end,
        decode = function(text: string): any return tern.json.decode(text) end,
    }).resolve(panel, window, alive, callback)
end
return selection

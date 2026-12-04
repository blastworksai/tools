-- English-first native connection detection, status entry, settings pane and optional board sync.
-- TODO 0.11.0: the window tells each visible TODO view, by event, that it is shown (a lease that keeps the host's
-- poll running), with this window's settings and the pane's TODO.md summary; and acts on the view's clicks: Open board,
-- Settings (opens TODO Settings) and Turn on (switches cross-account reading on).
-- Blastworks.ai; MIT.
local status_prompt = require("./status/status_prompt")
local settings = require("./lib/settings")
local board_sync = require("./lib/board_sync")
local plan_view = require("./lib/plan_view")
local board_claim = require("./lib/board_claim")
local sync_gate = require("./lib/sync_gate")
local sync_status = require("./lib/sync_status")
local sync_pane = require("./lib/sync_pane")
local plan_read = require("./lib/plan_read")
local sections = require("./lib/sections")
local attach = require("./lib/attach")
local KIND = tern.plugin.id .. ".list"
local TITLE = "TODO Settings"
local SYNC_MS, RETRY_MS = 2000, 10000

-- This window's own requester id (random, once per load): a host keeps one visibility lease per requester, so two
-- windows showing one view keep ONE poller alive between them. Tern gives an event no sender identity to use instead.
local requester = string.format("%x-%x", math.floor(tern.now()) % 0x7fffffff, math.random(1, 0x7fffffff))
-- The TODO.md summary this window last read for each view panel (lib/sections boardFromSnapshot), sent with the lease.
local boardSummaries: { [number]: any } = {}
-- The Open board, Settings and Turn on click counts each view panel showed when this window last looked (lib/plan_publish).
local clicksSeen: { [number]: { open: number, set: number, on: number } } = {}
-- One lease: "this window shows the view", plus the settings the host must follow (its own plugin store may be on
-- another machine) and the board summary. The host polls while any window's lease is fresh (lib/host_selection).
local function sendLease(cx: any, panel: number, s: any)
    local value = tern.json.encode({ r = requester, g = s.glitch == true, b = s.board == true, x = s.crossAccount == true, bd = boardSummaries[panel] })
    pcall(function() cx.session:event(panel, { ev = "action", id = "main", act = "todo-lease", value = value }) end)
end

local controller = attach.new({
    plugin = { id = tern.plugin.id },
    now = function(): number return tern.now() end,
    timer = function(ms: number, callback: (WindowCx?) -> ()) return tern.timer(ms, callback) end,
    -- The window remembers which session each view serves; both halves of this binding live in this window's own store.
    bind = function(panel: number, target: number) pcall(tern.kv.set, "target/" .. string.format("%.0f", panel), target) end,
    -- The view's host may run on another machine: it is told by event, never through this machine's plugin store.
    configure = function(cx: WindowCx, panel: number, target: number, direct: boolean?)
        local current = settings.load(tern.kv)
        -- A confirmed split can initialize an enabled sync. An existing choice still owns sync.
        if direct and settings.sources(current).sync and current.attach == nil then
            local initial = table.clone(current)
            initial.attach = target
            settings.save(tern.kv, initial, current)
            current = settings.load(tern.kv)
        end
        -- The view learns this window's settings and that it is shown before it resolves the pane.
        sendLease(cx, panel, current)
    end,
    -- Selecting the session a view already serves wakes it: the host clears the view and looks again at once.
    wake = function(cx: WindowCx, panel: number, target: number)
        local ok, bound = pcall(tern.kv.get, "target/" .. string.format("%.0f", panel))
        if not ok or bound ~= target then return end
        sendLease(cx, panel, settings.load(tern.kv))
        pcall(function() cx.session:event(panel, { ev = "action", id = "main", act = "sync-wake", value = "" }) end)
    end,
    json = { encode = function(value: any): string return tern.json.encode(value) end },
})

-- Live agent/terminal panes on connected hosts, as the settings model wants them.
local function candidates(cx: any): { any }
    local hosts, out = {}, {}
    for _, host in cx.hosts:list() do
        if host.state == "connected" then for _, id in host.panes do hosts[id] = host end end
    end
    for _, pane in cx.session:panes() do
        local host = hosts[pane.pane]
        if host and pane.tab and not pane.parked and pane.exited == nil and (pane.kind == "agent" or pane.kind == "terminal") then
            table.insert(out, {
                pane = pane.pane, tab = pane.tab, host = host.id, cwd = pane.cwd, live = true, remote = host.kind == "remote",
                title = pane.title,
                agent = pane.kind == "agent",
                label = (if pane.title ~= "" and pane.title ~= nil then pane.title else pane.program or "Terminal") .. " · " .. string.format("%.0f", pane.pane),
                detail = (host.address or host.name) .. " · " .. (pane.program or "Terminal"),
            })
        end
    end
    table.sort(out, function(a, b) return a.label < b.label end)
    return out
end

local function directTarget(cx: WindowCx, s: any, origin: attach.Origin): any
    for _, pane in settings.eligible(s, candidates(cx)) do
        if pane.pane == origin.target and pane.tab == origin.tab and pane.host == origin.host then return pane end
    end
    return nil
end

-- The TODO view in the target's tab, and whether it serves the target ("match") or another
-- session of that tab ("other"). The attach controller records the target per panel.
local function viewPanel(cx: any, target: number): (string, number?)
    return controller.viewFor(cx, target, function(panel: number): number?
        local ok, value = pcall(tern.kv.get, "target/" .. string.format("%.0f", panel))
        return if ok and type(value) == "number" then value else nil
    end)
end

local syncStatus: any -- assigned below, once paint and settingsPane exist
local synced = sync_gate.new()
local failedAt = -RETRY_MS
local busy = false

local boardMemo: any -- assigned below, once syncStatus exists
local function drawExtra(s: any, cands: { any }): any
    local extra = boardMemo.extra(s, cands)
    extra.pluginDir = tern.plugin.dir
    return extra
end
local function paint(cx: any, pane: number)
    local s = settings.load(tern.kv)
    local before = settings.load(tern.kv)
    local cands = candidates(cx)
    local eligible = settings.eligible(s, cands)
    if s.attach and not settings.isEligible(s, eligible, s.attach) then s.attach = nil; settings.save(tern.kv, s, before) end
    cx.canvas:set(pane, { view = settings.draw(tern.ui, s, eligible, syncStatus.get(), drawExtra(s, cands)) })
    syncStatus.drawn()
end
local function settingsPane(cx: any): number?
    for _, info in cx.canvas:list() do
        if info.owner == tern.plugin.id and info.title == TITLE then return info.pane end
    end
    return nil
end
syncStatus = sync_status.new({
    timer = function(ms: number, fn: (any?) -> ()) return tern.timer(ms, fn) end,
    pane = settingsPane,
    paint = paint,
    -- Everything the pane draws besides the status text: a repaint is due whenever this or the status changes.
    key = function(): string return boardMemo.renderKey(settings.load(tern.kv)) end,
})
-- The board this window last synced, shown only while its session is still attached; one key (the attachment)
-- keeps it, the revision gate and the repaint in step (lib/sync_pane).
boardMemo = sync_pane.new({ gate = synced, repaint = function() syncStatus.check() end, clear = function() syncStatus.set(nil) end })
local function openSettings(cx: any)
    local pane = settingsPane(cx)
    if pane then paint(cx, pane); cx.layout:focus(pane); return end
    local s = settings.load(tern.kv)
    local cands = candidates(cx)
    local opened, problem = cx.canvas:open({
        title = TITLE,
        view = settings.draw(tern.ui, s, settings.eligible(s, cands), syncStatus.get(), drawExtra(s, cands)),
        about = "TODO settings: which session to attach to, Glitch integration, the board and plan sync. A click changes TODO's own settings only; it never edits a plan.",
        focus = true,
    })
    if opened then syncStatus.drawn() else cx:toast("error", "Could not open TODO Settings.", problem) end
end

-- Native board: open or select Tern's ordinary board in the attached pane's folder.
local function openBoard(cx: any, pane: any, direct: attach.Origin?)
    if not pane.cwd or pane.cwd == "" then cx:toast("info", "The attached session has no folder to hold a board."); return end
    if direct and not controller.sameSingle(cx, direct) then cx:toast("error", attach.CHANGED); return end
    local prefix = pane.cwd .. "/"
    cx.board:boards():next(function(list: any, _err: any, fresh: any)
        if direct then
            if not fresh then return end
            local current = settings.load(tern.kv)
            local target = if settings.sources(current).board then directTarget(fresh, current, direct) else nil
            if not target or target.cwd ~= pane.cwd or not controller.sameSingle(fresh, direct) then
                fresh:toast("error", attach.CHANGED)
                return
            end
        end
        local live = fresh or cx
        for _, entry in list or {} do
            if entry.path:sub(1, #prefix) == prefix then live.board:open(entry.path); return end
        end
        live.board:open(prefix .. "TODO.md")
    end)
end

local function openTodo(cx: WindowCx)
    local origin = controller.singlePane(cx)
    if not origin then openSettings(cx); return end
    local s = settings.load(tern.kv)
    local target = directTarget(cx, s, origin)
    if not target then openSettings(cx); return end
    -- One stacked view for every source (plan, agent todos, TODO.md board): the board is a section, not a mode.
    controller.start(cx, false, target.pane, origin)
end

local function attached(cx: any, s: any): any
    for _, c in settings.eligible(s, candidates(cx)) do if c.pane == s.attach then return c end end
    return nil
end

-- Counts settings changes. A delayed replacement is stamped with the count at scheduling time and
-- dropped when a later change (another session, or the mode turned off) has superseded it.
local changeGen = 0

-- One settings change: revalidate against the panes as they are now, then act.
local function changed(cx: any, before: any, after: any, act: string)
    changeGen += 1
    local gen = changeGen
    local target = attached(cx, after)
    if act == "attach" and not target and after.attach == nil then
        cx:toast("error", "That session is no longer eligible. Pick another.")
        return
    end
    if not target then return end
    -- Only choosing a session opens or replaces a view; a toggle reaches open views with the next lease.
    if act ~= "attach" then return end
    local view, panel = viewPanel(cx, target.pane)
    if view == "other" and panel then
        -- The tab's view belongs to another session. Replace it, never keep showing it.
        cx.layout:close(panel)
        tern.timer(300, function(fresh: WindowCx?)
            if not fresh or gen ~= changeGen then return end
            if settings.load(tern.kv).attach == target.pane then controller.start(fresh, false, target.pane) end
        end)
    else
        controller.start(cx, false, target.pane) -- "match" wakes the existing view; "none" opens one
    end
end

local function boundTarget(panel: number): number?
    local ok, value = pcall(tern.kv.get, "target/" .. string.format("%.0f", panel))
    return if ok and type(value) == "number" then value else nil
end

-- The pane's TODO.md lane counts for the view's board section. Only a local pane: cx.board reads this machine's
-- files. Bounded before it is sent, so the lease event stays small.
local function refreshBoard(cx: any, panel: number, s: any, target: any)
    if not s.board or not target or target.remote or type(target.cwd) ~= "string" or target.cwd == "" then
        boardSummaries[panel] = nil; return
    end
    local path = target.cwd .. "/TODO.md"
    local ok, exists = pcall(tern.fs.exists, path)
    if not ok or not exists then boardSummaries[panel] = nil; return end
    pcall(function()
        cx.board:read(path, { rows = 100 }):next(function(snapshot: any, err: any)
            local summary = if err == nil then sections.boardFromSnapshot(snapshot, false) else nil
            if summary then
                local lanes = {}
                for index, lane in summary.lanes do
                    if index > 50 then summary.partial = true; break end
                    local title = if type(lane.title) == "string" then lane.title:sub(1, 120) else nil
                    table.insert(lanes, { title = title, count = lane.count })
                end
                summary.lanes = lanes
                summary.path = if type(summary.path) == "string" then summary.path:sub(1, 400) else path:sub(1, 400)
            end
            boardSummaries[panel] = summary
        end)
    end)
end

-- The view's Turn on: cross-account reading On, exactly as the settings pane's own control does.
local function turnOnCrossAccount(cx: any)
    local before = settings.load(tern.kv)
    local after = settings.apply(before, "crossAccount", "on", candidates(cx))
    settings.save(tern.kv, after, before)
    local pane = settingsPane(cx)
    if pane then paint(cx, pane) end
end

-- Every tick: lease each visible TODO view (lib/attach visibleViews), send it this window's settings and its
-- board summary, and act on the clicks its counts show since the last look: Open board, Settings, Turn on.
local function leaseTick(cx: any)
    local s = settings.load(tern.kv)
    local cands = candidates(cx)
    local focused = cx.session:focused()
    local shown = if focused then cx.session:pane(focused) else nil
    local layout = if shown and shown.tab then cx.session:layout(shown.tab) else nil
    local keep: { [number]: boolean } = {}
    for _, panel in attach.visibleViews(cx.session:panes(), focused, layout, KIND) do
        keep[panel] = true
        local targetId = boundTarget(panel)
        local target = nil
        for _, c in cands do if c.pane == targetId then target = c end end
        local read = plan_read.plan(cx, panel, KIND, function(text: string): any return tern.json.decode(text) end)
        local counts = plan_read.counts(read)
        if counts then
            local rose = plan_read.rises(clicksSeen[panel], read)
            clicksSeen[panel] = counts
            -- Open board is local-only: a remote pane's view never offers it.
            if rose.open and target and not target.remote then openBoard(cx, target) end
            if rose.set then openSettings(cx) end
            if rose.on then
                turnOnCrossAccount(cx)
                s = settings.load(tern.kv)
            end
        end
        refreshBoard(cx, panel, s, target)
        sendLease(cx, panel, s)
    end
    for panel in boardSummaries do if not keep[panel] then boardSummaries[panel] = nil end end
    for panel in clicksSeen do if not keep[panel] then clicksSeen[panel] = nil end end
end

tern.on("canvas_action", function(ev: any, cx: any): boolean?
    if ev.owner ~= tern.plugin.id or ev.title ~= TITLE then return nil end
    if ev.act == "openboard" then
        local shown = boardMemo.boardFor(settings.load(tern.kv))
        if shown then cx.board:open(shown.path) end
        return true
    end
    local before = settings.load(tern.kv)
    local after = settings.apply(before, ev.act, ev.value, candidates(cx))
    synced.settingsChanged(before, after)
    settings.save(tern.kv, after, before)
    if settings.mode(after) ~= "glitch-sync" or before.attach ~= after.attach then syncStatus.set(nil); boardMemo.forget() end
    paint(cx, ev.pane)
    changed(cx, before, after, ev.act)
    leaseTick(cx) -- open views follow the new settings now, not at the next tick
    return true
end)

-- Glitch -> Tern board sync, one way. Reads the plan the TODO view validated, from the view's own hidden node
-- (lib/plan_read), so a session on another machine works like a local one; never reads or writes the canonical plan.
local function syncTick(cx: any)
    local s = settings.load(tern.kv)
    local target = attached(cx, s)
    -- Before any early return (sync turned off elsewhere, a pass still running): derive what is shown from the
    -- settings as they are now, and repaint when what is drawn differs.
    local on = boardMemo.start(s, target)
    local view, panel = "none", nil
    if target then view, panel = viewPanel(cx, target.pane) end
    local read: any = nil
    if panel and view ~= "none" then
        read = plan_read.plan(cx, panel, KIND, function(text: string): any return tern.json.decode(text) end)
    end
    if not on or busy then return end
    local entry: any = if read and read.kind == "entry" then read.entry else nil
    -- Never silent: say what is missing instead of leaving the pane as it was.
    local verdict, detail = boardMemo.decide(s, target, view, panel, read, tern.now(), tern.now() - failedAt < RETRY_MS)
    if verdict == "blocked" then syncStatus.set(detail); return end
    if verdict == "skip" then return end
    local key = detail :: string
    if #plan_view.entities(entry.plan) > board_sync.MAX_SYNC_ENTITIES then
        syncStatus.set(board_sync.TOO_BIG)
        return
    end
    local path = board_sync.boardPath(tern.plugin.data, entry.plan.plan_id)
    local title = board_sync.initialMarkdown(entry.plan):match("^# ([^\n]*)") or "TODO"
    local prepared = pcall(function()
        if not tern.fs.exists(path) then
            tern.fs.mkdir(tern.plugin.data .. "/boards")
            tern.fs.write(path, board_sync.initialMarkdown(entry.plan))
        end
    end)
    if not prepared then syncStatus.set("Could not create the TODO board file."); failedAt = tern.now(); return end
    busy = true
    local gen = synced.generation()
    local function stillOn(): boolean
        local now = settings.load(tern.kv)
        return settings.mode(now) == "glitch-sync" and now.attach == target.pane
    end
    local env = {
        kv = tern.kv, now = os.time, timer = function(ms: number, fn: (any?) -> ()) return tern.timer(ms, fn) end,
        token = function(): string return string.format("%.0f-%.0f", tern.now(), math.random(1, 2147483646)) end,
    }
    -- The board is written by one window at a time (lib/board_claim, granted by the host half).
    board_claim.acquire(env, cx, path, function(fresh: any, token: string, release: () -> ())
        local function owned(): boolean return stillOn() and board_claim.holds(env, path, token) end
        board_sync.apply(fresh, path, entry.plan, function(ok: boolean, problem: string?, count: number)
            release()
            busy = false
            if ok then
                boardMemo.succeeded(target.pane, key, entry.rev, gen, count, tern.now(), title, path)
                syncStatus.set("Board \"" .. title .. "\" synced · " .. tostring(count) .. " change(s)")
            elseif stillOn() then
                failedAt = tern.now(); syncStatus.set(problem)
            end
        end, owned)
    end, function(reason: string)
        busy = false
        if stillOn() then failedAt = tern.now(); syncStatus.set(reason) end
    end)
end
local function schedule()
    tern.timer(SYNC_MS, function(cx: WindowCx?)
        schedule()
        if cx then pcall(leaseTick, cx); pcall(syncTick, cx) end
    end)
end

tern.on("window_start", function(cx: WindowCx)
    status_prompt.ensure(cx, tern.plugin.id)
    schedule()
end)

tern.command({ id = "show", title = "TODO: attach to this panel", icon = "list-checks", run = function(cx: WindowCx) controller.start(cx, false) end })
tern.command({ id = "settings", title = "TODO: Open Settings", icon = "list-checks", run = function(cx: WindowCx) openSettings(cx) end })
tern.command({ id = "open", title = "TODO: Open", icon = "list-checks", run = openTodo })

-- The status segment is TODO's one launcher (it is no longer in the Files pane).
tern.chrome.status(function(_pane: StatusPaneInfo)
    return { { icon = "list-checks", text = "TODO", tone = "muted", command = "plugin." .. tern.plugin.id .. ".open" } }
end)

require("./updater/window").register({ name = "TODO", dir = "TODO", title_prefix = "TODO: " })

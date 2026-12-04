-- TODO settings: closed model, eligibility and the pane view. Blastworks.ai; MIT.
-- Pure apart from load/save (plugin KV). The window owns every effect.
local settings = {}

settings.KEY = "settings"
-- The sources are additive: the agent's own todo list always shows; Glitch adds the detected plan
-- (and its board sync); board adds the session's TODO.md board section. crossAccount opts in to
-- reading an agent that runs as another OS account through sudo -n and the installed reader.
settings.GLITCH_NOTE_TEXT = "Shows the plan an agent pane is running with /glitch-execute, and can sync it to a Tern Board."
settings.CROSS_ACCOUNT_LABEL = "Read agents that run as another account?"
-- The install steps name a root-owned clone, never the plugin folder, so the argument is unused.
function settings.crossAccountNote(_pluginDir: string?): string
    return "Needed only when Tern launches agents under a different operating-system account, as the Blastworks estate does with sudo -iu <seat>. "
        .. "TODO then reads that account's session with sudo -n through a fixed reader, which an administrator installs once from a root-owned clone of the release, never from this folder: "
        .. "sudo git clone --branch <tag> --depth 1 https://github.com/blastworksai/tools /usr/local/src/tern-tools, then "
        .. "sudo python3 -I -S /usr/local/src/tern-tools/plugins/tern/TODO/bin/install_reader.py --source /usr/local/src/tern-tools/plugins/tern/TODO/bin; "
        .. "it prints the one sudoers line to add (the reader's path alone, which works on classic sudo and on sudo-rs), and you paste exactly that line. "
        .. "Under sudo the reader ignores session hints, so an idle Kimi session may show session not identifiable. "
        .. "Most installs never need this."
end
-- A fresh installation: Glitch off, native board on, no sync, cross-account reads on (sudo -n fails fast, never
-- prompts, when the account has no sudo right), nothing attached. A saved Off stays Off.
settings.DEFAULTS = { schema = 1, glitch = false, board = true, sync = false, crossAccount = true }
local BOOLEANS = { "glitch", "board", "sync", "crossAccount" }

-- Closed validation with safe defaults: unknown keys are dropped, a wrong type falls back.
-- A settings table saved by an older version (no crossAccount, retired keys) loads with the defaults.
function settings.normalize(raw: any): any
    local out = { schema = 1 }
    for _, key in BOOLEANS do out[key] = settings.DEFAULTS[key] end
    if type(raw) ~= "table" then return out end
    for _, key in BOOLEANS do
        if type(raw[key]) == "boolean" then out[key] = raw[key] end
    end
    local attach = raw.attach
    if type(attach) == "number" and attach >= 1 and attach <= 9007199254740991 and attach % 1 == 0 then out.attach = attach end
    return out
end

-- Storage: one KV key per field ("settings.<field>"), over the legacy whole-object key
-- "settings" that earlier versions wrote. Two windows changing different fields therefore
-- never overwrite each other: a save writes only the fields its change touched.
-- A cleared attach is stored as false (a missing key would fall back to the legacy object).
local FIELDS = { "glitch", "board", "sync", "crossAccount", "attach" }
local function fieldKey(name: string): string return settings.KEY .. "." .. name end

function settings.load(kv: any): any
    local ok, raw = pcall(kv.get, settings.KEY)
    local merged = {}
    if ok and type(raw) == "table" then for key, value in raw do merged[key] = value end end
    for _, name in FIELDS do
        local fok, value = pcall(kv.get, fieldKey(name))
        if fok and value ~= nil then merged[name] = if value == false and name == "attach" then nil else value end
    end
    return settings.normalize(merged)
end
-- `before` is the settings the change started from. With it, only fields that differ from
-- `before` are written; without it every field is written.
function settings.save(kv: any, value: any, before: any?): boolean
    local after = settings.normalize(value)
    local base = if before ~= nil then settings.normalize(before) else nil
    return (pcall(function()
        for _, name in FIELDS do
            if base == nil or after[name] ~= base[name] then
                local stored = after[name]
                if name == "attach" and stored == nil then stored = false end
                kv.set(fieldKey(name), stored)
            end
        end
    end))
end

-- Which sections the stacked pane shows. The agent's todo list has no switch: it is always shown.
function settings.sources(s: any): any
    return { plan = s.glitch == true, todos = true, board = s.board == true, sync = s.glitch == true and s.sync == true }
end
-- Board-sync state, read by lib/sync_gate and lib/sync_pane: "glitch-sync" | "glitch" | "native-board" | "none".
-- It names the sync state only; with additive sources, Glitch and the board section can both be on.
function settings.mode(s: any): string
    if s.glitch then return if s.sync then "glitch-sync" else "glitch" end
    return if s.board then "native-board" else "none"
end

-- candidates: { pane, title?, remote, live } built by the window from current panes.
-- Stale and closed panes never come back. Every live pane is eligible, local or remote: the agent
-- section always applies, and a remote TODO.md is summarised on its own host (only Open board is local).
function settings.eligible(s: any, candidates: { any }): { any }
    local out = {}
    for _, c in candidates do
        if c.live then table.insert(out, c) end
    end
    return out
end
-- How many live sessions the settings leave out (none today; kept so the pane can say why a list is short).
function settings.hiddenCount(s: any, candidates: { any }): number
    local live = 0
    for _, c in candidates do if c.live then live += 1 end end
    return live - #settings.eligible(s, candidates)
end
-- Multi-device: the window reads a remote session's plan through the plan view's own pane (lib/plan_read). When it
-- cannot, the one honest thing to say is the limit.
settings.REMOTE_ONLY = "Board sync for this session works only when the session runs on this window's machine."
settings.TOO_LARGE = "This plan is too large to sync to the board."
settings.REMOTE_TOO_LARGE = "This plan is too large to read from another machine. " .. settings.REMOTE_ONLY
settings.NO_VIEW = "No plan view is open for this session. Pick the session again in TODO Settings to open it."
local NO_ATTACH = "Sync is on. Pick a session in TODO Settings; its plan goes to the board."
local ATTACH_CLOSED = "The attached session is no longer open. Pick another in TODO Settings."
local WRONG_VIEW = "This tab's plan view serves another session. Select the session again in TODO Settings."
local WAITING = "No plan has been detected in this session yet. TODO shows it as soon as the session works on one."
-- Why sync is not producing a board right now, in plain words; nil when nothing blocks it.
-- target: the attached candidate (or nil); view: "none" | "match" | "other"; planSeen: this window holds a valid plan;
-- why: with no plan, "too_large" (the view's plan passes the node cap) or "unreadable" (the view's node could not be read).
function settings.syncBlocker(s: any, target: any, view: string, planSeen: boolean, why: string?): string?
    if not s.attach then return NO_ATTACH end
    if not target then return ATTACH_CLOSED end
    if view == "other" then return WRONG_VIEW end
    if view ~= "match" then return settings.NO_VIEW end
    if not planSeen then
        if why == "too_large" then return if target.remote then settings.REMOTE_TOO_LARGE else settings.TOO_LARGE end
        if why == "unreadable" and target.remote then return settings.REMOTE_ONLY end
        return WAITING
    end
    return nil
end
function settings.isEligible(s: any, candidates: { any }, pane: any): boolean
    if type(pane) ~= "number" then return false end
    for _, c in settings.eligible(s, candidates) do if c.pane == pane then return true end end
    return false
end

-- Pure transition for a canvas action. A control never changes more than its own field, and an
-- attach that the new mode makes ineligible is dropped here, not after the user selects it.
function settings.apply(s: any, act: string, value: string?, candidates: { any }): any
    local out = settings.normalize(s)
    out.attach = s.attach
    local on = value == "on"
    if act == "glitch" then out.glitch = on
    elseif act == "board" then out.board = on
    elseif act == "sync" then out.sync = on
    elseif act == "crossAccount" then out.crossAccount = on
    elseif act == "attach" then out.attach = tonumber(value) end
    if not settings.isEligible(out, candidates, out.attach) then out.attach = nil end
    return out
end

local function choice(ui: any, label: string, current: boolean, act: string, settingName: string): any
    local function button(text: string, selected: boolean, value: string): any
        return ui.el("button", {
            text = (if selected then "● " else "○ ") .. text,
            actions = { click = act .. "=" .. value },
            attrs = {
                ["aria-label"] = settingName .. " " .. text,
                ["aria-pressed"] = if selected then "true" else "false",
            },
        })
    end
    local heading = if act == "sync" or act == "crossAccount" then {
        ui.span(label, "strong"),
        ui.span(if current then " Current setting: On" else " Current setting: Off", "muted"),
    } else { ui.span(label, "strong") }
    return ui.row({ ui.text(heading), button("On", current, "on"), button("Off", not current, "off") })
end

local function boardLabel(title: any): string
    -- The board title comes from the plan. Keep ordinary words and use a fixed label
    -- for names with punctuation that can carry paths, account IDs or commands.
    if type(title) ~= "string" then return "Synced board" end
    local name = (title:match("^TODO · (.+)$") or title):match("^[%w][%w ]*$")
    return if name and #name <= 80 then title else "Synced board"
end

local SAFE_STATUS = {
    [NO_ATTACH] = true,
    [ATTACH_CLOSED] = true,
    [WRONG_VIEW] = true,
    [settings.NO_VIEW] = true,
    [settings.TOO_LARGE] = true,
    [settings.REMOTE_TOO_LARGE] = true,
    [settings.REMOTE_ONLY] = true,
    [WAITING] = true,
    ["Board synced"] = true,
    ["Could not create the TODO board file."] = true,
    ["The board is busy in another window."] = true,
    ["The window closed before the board was free."] = true,
    ["A board sync is already running."] = true,
    ["Board sync was turned off."] = true,
    ["The board holds more cards than one read returns; TODO will not sync it."] = true,
    ["The board kept changing while TODO synced it; it will retry."] = true,
    ["This plan has more than 250 checkpoints, tasks and steps, so TODO will not sync it to a board. Viewing it still works."] = true,
}

local function statusLabel(status: string): string
    if SAFE_STATUS[status] then return status end
    local count = status:match('^Board ".*" synced · (%d+) change%(s%)$')
    if count then return "Board synced · " .. count .. " change(s)" end
    -- Transport errors can include file paths and caller details.
    if status:match("^Could not read the board: ") then return "Could not read the board." end
    if status:match("^Could not claim the board: ") then return "Could not claim the board." end
    if status:match("^Board write failed after ") then return "Could not write to the board." end
    return "Could not sync the board."
end

settings.SYNC_LIST_HEADING = "Sync this session's plan to the board:"
-- The board-sync session list: agent sessions only. A candidate with no `agent` field is kept (nothing says it is not one).
local function syncList(ui: any, s: any, eligible: { any }, hidden: number): { any }
    local nodes = {}
    table.insert(nodes, ui.text({ ui.span(settings.SYNC_LIST_HEADING, "strong") }))
    local agents = {}
    -- The current sync target always stays listed, agent or not, so it can be seen and changed.
    for _, c in eligible do if c.agent ~= false or c.pane == s.attach then table.insert(agents, c) end end
    if #agents == 0 then
        local empty = "No agent session is open."
        if hidden > 0 then empty = "No eligible agent session is open. " .. string.format("%.0f", hidden) .. " session(s) are left out." end
        table.insert(nodes, ui.text({ ui.span(empty, "muted") }))
    else
        for _, c in agents do
            local picked = s.attach == c.pane
            local pane = string.format("%.0f", c.pane)
            local label = (if c.remote then "Remote session " else "Local session ") .. pane
            local title = if type(c.title) == "string" then c.title:match("^ *(.-) *$") else nil
            if title and #title <= 80 and title:match("^[%a%d][%a%d _'%(%)!?,%-]*$") and not title:find(" -", 1, true) then
                label = title .. " · " .. label
            end
            table.insert(nodes, ui.el("button", {
                text = (if picked then "● " else "○ ") .. label,
                actions = { click = "attach=" .. pane },
                attrs = {
                    ["aria-label"] = label,
                    ["aria-pressed"] = if picked then "true" else "false",
                },
            }))
        end
    end
    return nodes
end

-- The settings pane. `candidates` are already filtered by settings.eligible; the session list shows only while board
-- sync is on. extra (optional): hidden = sessions the settings leave out; board = { title, path } of the synced board;
-- pluginDir = the installed plugin folder, shown in the cross-account install command.
function settings.draw(ui: any, s: any, eligible: { any }, status: string?, extra: any?): any
    local hidden = if extra and type(extra.hidden) == "number" then extra.hidden else 0
    local nodes = {}
    table.insert(nodes, choice(ui, "Do you use Glitch?", s.glitch, "glitch", "Glitch integration"))
    table.insert(nodes, ui.text({ ui.span(settings.GLITCH_NOTE_TEXT, "muted") }))
    if s.glitch then
        table.insert(nodes, choice(ui, "Sync Glitch Plan to Tern Board?", s.sync, "sync", "Glitch Plan Sync"))
    end
    table.insert(nodes, choice(ui, "Show the session's folder as a Tern Board?", s.board, "board", "Session Tern Board"))
    table.insert(nodes, ui.text({ ui.span("Adds the session's TODO.md board below the agent's todo list.", "muted") }))
    table.insert(nodes, choice(ui, settings.CROSS_ACCOUNT_LABEL, s.crossAccount, "crossAccount", "Cross-account reading"))
    table.insert(nodes, ui.text({ ui.span(settings.crossAccountNote(if extra then extra.pluginDir else nil), "muted") }))
    if s.glitch and s.sync then for _, node in syncList(ui, s, eligible, hidden) do table.insert(nodes, node) end end
    if s.glitch and s.sync and extra and extra.board then
        table.insert(nodes, ui.text({ ui.span("Board: " .. boardLabel(extra.board.title), "strong") }))
        table.insert(nodes, ui.el("button", { text = "Open board", actions = { click = "openboard=go" } }))
    end
    if status then table.insert(nodes, ui.text({ ui.span(statusLabel(status), "muted") })) end
    return ui.col(nodes)
end

return settings

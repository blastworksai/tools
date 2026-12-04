--!strict
-- Choose an explicit source in the native TODO pane on the execution host. TODO 0.11.0: the manual fallback when
-- the pane watcher detects no plan (lib/host_selection canBrowse); the listing is todo.py plans, the read todo.py source.
local picker = {}

export type Entry = { path: string, name: string, title: string, plan_id: string }
export type Catalog = { revision: number, root: string?, plans: { Entry }?, error: string?, truncated: boolean? }

function picker.catalog(revision: number, status: number, envelope: any): Catalog
    if status == 0 and type(envelope) == "table" and envelope.ok == true
        and type(envelope.root) == "string" and type(envelope.plans) == "table" then
        local plans: { Entry } = {}
        for _, plan in envelope.plans do
            if type(plan) == "table" and type(plan.path) == "string" and type(plan.name) == "string"
                and type(plan.title) == "string" and type(plan.plan_id) == "string" and plan.plan_id:match("^plan%-%x+$") then
                table.insert(plans, plan)
            end
        end
        return { revision = revision, root = envelope.root, plans = plans, truncated = envelope.truncated == true }
    end
    local errorText = if type(envelope) == "table" and type(envelope.error) == "string" then envelope.error
        else "Could not list plans on this host."
    return { revision = revision, error = errorText }
end

function picker.selected(catalog: Catalog, value: string): Entry?
    local revision, index = value:match("^(%d+):(%d+)$")
    if tonumber(revision) ~= catalog.revision or not catalog.plans then return nil end
    local position = tonumber(index)
    return if position then catalog.plans[position] else nil
end

local MAX_LABEL_LENGTH = 120

local function safeLabel(value: string, plan: Entry, root: string?): string?
    local label = value:match("^ *(.-) *$")
    if not label or label == root or label == plan.path or label == plan.plan_id then return nil end
    -- Only show plain labels. Path separators, dots, addresses and command options stay in catalog data.
    if #label > MAX_LABEL_LENGTH or not label:match("^[%a%d][%a%d _'%(%)!?,%-]*$") or label:find(" -", 1, true) then
        return nil
    end
    return (label:gsub(" +", " "))
end

local function planButtons(ui: any, plans: { Entry }, revision: number, root: string?): { Node }
    local labels: { string? } = {}
    local counts: { [string]: number } = {}
    local stems: { string? } = {}
    local stemCounts: { [string]: number } = {}
    for index, plan in plans do
        local stem = plan.name:match("^([^/\\]+)%.[mM][dD]$")
        local safeStem = if stem then safeLabel(stem, plan, root) else nil
        local label = safeLabel(plan.title, plan, root) or safeStem
        labels[index] = label
        if label then
            local key = label:lower()
            counts[key] = (counts[key] or 0) + 1
            if safeStem then
                local stemKey = key .. " · " .. safeStem:lower()
                stems[index] = safeStem
                stemCounts[stemKey] = (stemCounts[stemKey] or 0) + 1
            end
        end
    end

    local buttons: { Node } = {}
    for index in plans do
        local base = labels[index]
        local stem = stems[index]
        -- Reserve # for catalog row numbers so the generated labels cannot collide with titles.
        local label = if not base then string.format("Plan #%d", index)
            elseif counts[base:lower()] == 1 then base
            elseif stem and stemCounts[base:lower() .. " · " .. stem:lower()] == 1 then base .. " · " .. stem
            else string.format("%s (#%d)", base, index)
        table.insert(buttons, ui.el("button", {
            text = label,
            actions = { click = string.format("choose-plan=%d:%d", revision, index) },
            attrs = { ["aria-label"] = "Open " .. label },
        }))
    end
    return buttons
end

function picker.draw(ui: any, catalog: Catalog, sync: Node): BlockView
    local nodes: { Node } = { ui.text({ ui.span("Choose a plan", "title") }) }
    local plans = catalog.plans
    if catalog.error then
        table.insert(nodes, ui.card("Couldn’t load plans", {}, { tone = "bad" }))
    elseif plans == nil then
        table.insert(nodes, ui.node("progress", { label = "Loading plans…" }))
    else
        if #plans == 0 then
            table.insert(nodes, ui.text("No plans found"))
        else
            for _, button in planButtons(ui, plans, catalog.revision, catalog.root) do
                table.insert(nodes, button)
            end
        end
        if catalog.truncated then table.insert(nodes, ui.text("Some plans are outside this list.")) end
    end
    -- The TODO pane's manual fallback: leave the list without choosing.
    table.insert(nodes, ui.el("button", { text = "Back", actions = { click = "close-plans" } }))
    table.insert(nodes, sync)
    return {
        main = ui.col(nodes),
        dock = ui.el("button", { text = "Refresh", actions = { click = "refresh-plans" } }),
    }
end

return picker

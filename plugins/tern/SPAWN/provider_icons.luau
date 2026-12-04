--!strict
-- The host and window share SPAWN's provider icons and safe account labels.
local Codec = require("./wire/codec")
local M = {}
M.ICONS = {
	claude = "provider-anthropic",
	codex = "provider-openai-codex",
	kimi = "provider-kimi-code",
	muse = "provider-meta",
	agy = "provider-google-antigravity",
	grok = "provider:xai",
	omp = "pi-mark",
	opencode = "provider-opencode",
} :: { [string]: string }
-- An unknown provider keeps a generic mark instead of a blank cell.
M.FALLBACK = "sparkle"
function M.for_provider(provider: any): string
	if type(provider) ~= "string" then return M.FALLBACK end
	return M.ICONS[string.lower(provider)] or M.FALLBACK
end

local PRIVATE_LABEL_FIELDS = {
	"command", "executable", "cwd", "root", "host", "user", "key_path", "prompt", "initial_prompt",
	"model", "effort", "ticket", "token", "session_key", "fresh_executable", "profile", "variant_id", "capacity_binding",
}
local PRIVATE_ARGUMENT_FIELDS = { "arguments", "fresh_arguments", "ssh_arguments" }
function M.is_private_label(value: string, record: any, except: string?): boolean
	for _, field in ipairs(PRIVATE_LABEL_FIELDS) do
		if field ~= except and record[field] == value then return true end
	end
	for _, field in ipairs(PRIVATE_ARGUMENT_FIELDS) do
		local arguments = record[field]
		if type(arguments) == "table" then
			for _, argument in ipairs(arguments) do if argument == value then return true end end
		elseif arguments == value then return true end
	end
	return false
end

function M.safe_label(value: any, record: any): string?
	if type(value) ~= "string" or #value > 48 or not value:match("^[%a%d][%a%d _%-]*$")
		or value:find(" %-") or M.is_private_label(value, record) then return nil end
	return value
end

local function account_reference(id: string): string
	return "Account [" .. Codec.sha256("SPAWN account:" .. id):sub(1, 12) .. "]"
end

local function display_parts(record: any, fallback: string?): (string, string, string?)
	local provider = if type(record.provider) == "string" and M.ICONS[string.lower(record.provider)]
		then record.provider else M.safe_label(record.provider, record) or fallback or "Custom"
	local account = M.safe_label(record.account_label, record)
	if not account and type(record.id) == "string" and record.id ~= "" then
		account = account_reference(record.id)
	end
	return if account and account ~= provider then provider .. " — " .. account else provider, provider, account
end

function M.agent_display(record: any, fallback: string?, roster: { any }?): (string, string, string?)
	local label, provider, account = display_parts(record, fallback)
	if roster and type(record.id) == "string" and record.id ~= "" and M.safe_label(record.account_label, record) then
		for _, other in ipairs(roster) do
			if other.id ~= record.id and display_parts(other, fallback) == label then
				local reference = account_reference(record.id)
				return label .. " · " .. reference, provider, if account then account .. " · " .. reference else reference
			end
		end
	end
	return label, provider, account
end
function M.agent_label(record: any, fallback: string?, roster: { any }?): (string, string)
	local label, provider = M.agent_display(record, fallback, roster)
	return label, provider
end
return M

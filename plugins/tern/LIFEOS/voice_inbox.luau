--!strict
-- Voice inbox: the plugin side of the spool contract in SPOOL.md.
-- Pure module. `fs`, `kv` and `json` are injected (the real tern.fs, tern.kv,
-- tern.json in the plugin; fakes or the real ones in tests). No tern global here.
--
--   local inbox = VoiceInbox.new({ fs = tern.fs, kv = tern.kv, json = tern.json, known = set })
--   inbox.publish_manifest(root, manifest_text)
--   inbox.poll(state, root, apply, render)   -- -> number handled
--   inbox.read_state(root)                   -- -> { listening, last_heard } | nil
--
-- apply(state, action, args) -> (changed: boolean, page: string?)
-- Only actions in `known` reach apply; anything else is unknown_action.
local M = {}

local MAX_PER_TICK = 8
local MAX_FILE = 65536
local SEEN_KEY = "lifeos.seen"
local SPOOL_KEY = "lifeos.spool"
local SEEN_LIMIT = 200
local NAME_PATTERN = "^%d%d%d%d%d%d%d%d%d%d%d%d%-[%x%-]+%.json$"

-- The set of action names a manifest declares.
function M.known_from_manifest(json: any, manifest_text: string): { [string]: boolean }
	local known: { [string]: boolean } = {}
	local ok, doc = pcall(json.decode, manifest_text)
	if ok and type(doc) == "table" and type(doc.commands) == "table" then
		for _, entry in ipairs(doc.commands) do
			if type(entry) == "table" and type(entry.action) == "string" then
				known[entry.action] = true
			end
		end
	end
	return known
end

-- The spool root chosen by the member, from the plugin key-value store.
function M.spool_root(kv: any): string?
	local ok, value = pcall(kv.get, SPOOL_KEY)
	if ok and type(value) == "string" and value ~= "" then
		return (value:gsub("/+$", ""))
	end
	return nil
end

function M.new(deps: any): any
	local fs, kv, json = deps.fs, deps.kv, deps.json
	local known: { [string]: boolean } = deps.known or {}
	local self: any = {}

	function self.publish_manifest(root: string, manifest_text: string): boolean
		pcall(fs.mkdir, root)
		local ok = pcall(fs.write, root .. "/manifest.json", manifest_text)
		return ok
	end

	local function load_seen(): { string }
		local ok, value = pcall(kv.get, SEEN_KEY)
		local seen: { string } = {}
		if ok and type(value) == "table" then
			for _, id in ipairs(value) do
				if type(id) == "string" then table.insert(seen, id) end
			end
		end
		return seen
	end

	local function result_text(request_id: string, status: string, page: any, err: any): string
		local out: { [string]: any } = { v = 1, request_id = request_id, status = status }
		if type(page) == "string" and page ~= "" then out.page = page end
		if type(err) == "string" and err ~= "" then out.error = err end
		return json.encode(out)
	end

	local function write_outbox(root: string, request_id: string, status: string, page: any, err: any)
		pcall(fs.write, root .. "/outbox/" .. request_id .. ".json", result_text(request_id, status, page, err))
	end

	-- Claim = remove. A failed remove means the voice side took the request back.
	local function claim(path: string): boolean
		local exists_ok, there = pcall(fs.exists, path)
		if not exists_ok or not there then return false end
		return (pcall(fs.remove, path))
	end

	function self.poll(state: any, root: string, apply: any, render: any): number
		local inbox_dir = root .. "/inbox"
		local ok_list, names = pcall(fs.list, inbox_dir)
		if not ok_list or type(names) ~= "table" then return 0 end

		local seen: { string }? = nil
		local handled = 0
		local attempts = 0
		local changed_any = false

		for _, name in ipairs(names) do
			if attempts >= MAX_PER_TICK then break end
			if type(name) == "string" and name:match(NAME_PATTERN) then
				local path = inbox_dir .. "/" .. name
				local ok_read, text = pcall(fs.read, path, MAX_FILE)
				if not ok_read then
					-- Over the cap (or unreadable while present): drop it. Gone already: nothing to do.
					attempts += 1
					local there = select(2, pcall(fs.exists, path))
					if there == true then pcall(fs.remove, path) end
				elseif type(text) ~= "string" or #text > MAX_FILE then
					attempts += 1
					pcall(fs.remove, path)
				else
					local ok_dec, req = pcall(json.decode, text)
					-- Partial or invalid: leave it for the next tick.
					if ok_dec and type(req) == "table" then
						attempts += 1
						local id = req.request_id
						local id_ok = type(id) == "string" and #id >= 1 and #id <= 64 and id:match("^[%w%-]+$") ~= nil
						if not claim(path) then
							-- PA took it back; nothing to answer.
						elseif not id_ok then
							-- Claimed but unanswerable: an unsafe id never becomes a filename.
							handled += 1
						else
							handled += 1
							if seen == nil then seen = load_seen() end
							local seen_list: { string } = seen :: any
							local dup = false
							for _, s in ipairs(seen_list) do
								if s == id then dup = true break end
							end
							if dup then
								write_outbox(root, id, "duplicate", nil, nil)
							elseif req.v ~= 1 then
								table.insert(seen_list, id)
								write_outbox(root, id, "failed", nil, "bad_version")
							elseif type(req.action) ~= "string" or (req.args ~= nil and type(req.args) ~= "table") then
								table.insert(seen_list, id)
								write_outbox(root, id, "failed", nil, "bad_request")
							else
								table.insert(seen_list, id)
								while #seen_list > SEEN_LIMIT do table.remove(seen_list, 1) end
								-- Store the id BEFORE applying: a crash after this line never applies twice.
								local stored = pcall(kv.set, SEEN_KEY, seen_list)
								if not stored then
									write_outbox(root, id, "failed", nil, "store_failed")
								elseif not known[req.action] then
									write_outbox(root, id, "unknown_action", nil, nil)
								else
									local ok_apply, changed, page = pcall(apply, state, req.action, req.args or {})
									if not ok_apply then
										write_outbox(root, id, "failed", nil, "apply_failed")
									else
										if changed then changed_any = true end
										if changed_any then pcall(render) changed_any = false end
										write_outbox(root, id, "applied", page, nil)
									end
								end
							end
						end
					end
				end
			end
		end
		return handled
	end

	function self.read_state(root: string): any
		local ok, text = pcall(fs.read, root .. "/state.json", MAX_FILE)
		if not ok or type(text) ~= "string" then return nil end
		local ok_dec, doc = pcall(json.decode, text)
		if not ok_dec or type(doc) ~= "table" then return nil end
		local out: { [string]: any } = { listening = doc.listening == true }
		local lh = doc.last_heard
		if type(lh) == "table" and type(lh.text) == "string" and type(lh.at) == "number" then
			out.last_heard = { text = lh.text, at = lh.at, matched = lh.matched == true }
		end
		return out
	end

	return self
end

return M

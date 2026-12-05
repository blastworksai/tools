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
-- render() redraws once a command changed state; it runs before that command's result is written.
-- Only actions in `known` reach apply; anything else is unknown_action.
local M = {}

local MAX_PER_TICK = 8
local MAX_FIRST_RESERVE = 6
local MAX_FILE = 65536
local SEEN_KEY = "lifeos.seen"
local SPOOL_KEY = "lifeos.spool"
local SEEN_LIMIT = 200
local MAX_PAUSE = 32
local NAME_PATTERN = "^%d%d%d%d%d%d%d%d%d%d%d%d%-[%x%-]+%.json$"

-- The actions a manifest declares. The value is `true`, or for an action with
-- slots a table `{ [slot name]: { [canonical id]: true } }` that its args must satisfy.
function M.known_from_manifest(json: any, manifest_text: string): { [string]: any }
	local known: { [string]: any } = {}
	local ok, doc = pcall(json.decode, manifest_text)
	if ok and type(doc) == "table" and type(doc.commands) == "table" then
		for _, entry in ipairs(doc.commands) do
			if type(entry) == "table" and type(entry.action) == "string" then
				local spec: any = true
				if type(entry.slots) == "table" then
					spec = {}
					for slot, ids in pairs(entry.slots) do
						if type(slot) == "string" and type(ids) == "table" then
							local allowed: { [string]: boolean } = {}
							for id in pairs(ids) do
								if type(id) == "string" then allowed[id] = true end
							end
							spec[slot] = allowed
						end
					end
				end
				known[entry.action] = spec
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

	-- The stored ids, an empty list only when nothing was ever stored (absence), nil
	-- when the store cannot be read or holds anything but a NON-EMPTY dense array of
	-- strings: the caller then stops, so a failed or odd read never becomes an empty
	-- history. The plugin writes the seen-set only after adding an id, so it never
	-- stores an empty one; an empty table read back is damage, not history.
	local function load_seen(): { string }?
		local ok, value = pcall(kv.get, SEEN_KEY)
		if not ok then return nil end
		local seen: { string } = {}
		if value == nil then return seen end
		if type(value) ~= "table" or next(value) == nil then return nil end
		local total = 0
		for key, id in pairs(value) do
			if type(key) ~= "number" or type(id) ~= "string" then return nil end
			total += 1
		end
		for i = 1, total do
			local id = value[i]
			if type(id) ~= "string" then return nil end -- a hole, or keys that are not 1..n
			seen[i] = id
		end
		return seen
	end

	-- A slot value that is not a canonical id from the manifest is refused, never applied.
	local function args_ok(spec: any, args: any): boolean
		if type(spec) ~= "table" then return true end
		for slot, allowed in pairs(spec) do
			local value = if type(args) == "table" then args[slot] else nil
			if type(value) ~= "string" or allowed[value] ~= true then return false end
		end
		return true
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

	-- Names whose file could not be read as a complete request: how often, and the
	-- first poll that reads them again. A pause that grows keeps a stuck file from
	-- eating the batch; the plugin never removes such a file (see SPOOL.md).
	local parked: { [string]: { tries: number, retry_at: number, last: number } } = {}
	local polls = 0

	local function park(name: string)
		local hold = parked[name]
		local tries = (if hold ~= nil then hold.tries else 0) + 1
		parked[name] = { tries = tries, retry_at = polls + math.min(2 ^ tries, MAX_PAUSE), last = polls }
	end

	function self.poll(state: any, root: string, apply: any, render: any): number
		polls += 1
		local inbox_dir = root .. "/inbox"
		local ok_list, names = pcall(fs.list, inbox_dir)
		if not ok_list or type(names) ~= "table" then return 0 end

		local present: { [string]: boolean } = {}
		for _, name in ipairs(names) do
			if type(name) == "string" then present[name] = true end
		end
		for name in pairs(parked) do
			if not present[name] then parked[name] = nil end
		end

		-- First attempts keep at least six of the eight reads while any remain; parked
		-- retries share the rest, the longest-waiting first (oldest last attempt, then
		-- filename), so none starves.
		local untried: { string } = {}
		local due: { string } = {}
		for _, name in ipairs(names) do
			if type(name) == "string" and name:match(NAME_PATTERN) then
				local hold = parked[name]
				if hold == nil then
					table.insert(untried, name)
				elseif polls >= hold.retry_at then
					table.insert(due, name)
				end
			end
		end
		table.sort(due, function(x: string, y: string): boolean
			local hx, hy = parked[x], parked[y]
			if hx.last ~= hy.last then return hx.last < hy.last end
			return x < y
		end)
		local retry_take = math.min(#due, MAX_PER_TICK - math.min(#untried, MAX_FIRST_RESERVE))
		local untried_take = math.min(#untried, MAX_PER_TICK - retry_take)
		local chosen: { [string]: boolean } = {}
		for i = 1, retry_take do chosen[due[i]] = true end
		for i = 1, untried_take do chosen[untried[i]] = true end

		local seen: { string }? = nil
		local handled = 0
		local reads = 0

		for _, name in ipairs(names) do
			if reads >= MAX_PER_TICK then break end
			if type(name) == "string" and chosen[name] == true then
				reads += 1 -- every read counts, whatever it returns
				local path = inbox_dir .. "/" .. name
				local req: any = nil
				local ok_read, text = pcall(fs.read, path, MAX_FILE)
				if ok_read and type(text) == "string" and #text <= MAX_FILE then
					local ok_dec, doc = pcall(json.decode, text)
					if ok_dec and type(doc) == "table" then req = doc end
				end
				local id: any = if req ~= nil then req.request_id else nil
				local id_ok = type(id) == "string" and #id >= 1 and #id <= 64 and id:match("^[%w%-]+$") ~= nil
				if req == nil or not id_ok then
					-- Partial, invalid, over the cap, not a plain file, gone, or no usable
					-- request_id (nothing to answer, and an unsafe id never becomes a filename):
					-- leave it where it is, unclaimed.
					park(name)
				else
					parked[name] = nil
					if seen == nil then
						seen = load_seen()
						-- Fail closed: with no readable history nothing is claimed.
						if seen == nil then break end
					end
					if not claim(path) then
						-- PA took it back; nothing to answer.
					else
						handled += 1
						local seen_list: { string } = seen :: any
						local dup = false
						for _, s in ipairs(seen_list) do
							if s == id then dup = true break end
						end
						if dup then
							write_outbox(root, id, "duplicate", nil, nil)
						else
							-- Persist the id before any result or action: a crash after this
							-- line never applies the request twice.
							local next_seen: { string } = table.clone(seen_list)
							table.insert(next_seen, id)
							while #next_seen > SEEN_LIMIT do table.remove(next_seen, 1) end
							if not pcall(kv.set, SEEN_KEY, next_seen) then
								write_outbox(root, id, "failed", nil, "store_failed")
							else
								seen = next_seen
								local spec = known[req.action]
								if req.v ~= 1 then
									write_outbox(root, id, "failed", nil, "bad_version")
								elseif type(req.action) ~= "string" or (req.args ~= nil and type(req.args) ~= "table") then
									write_outbox(root, id, "failed", nil, "bad_request")
								elseif spec == nil then
									write_outbox(root, id, "unknown_action", nil, nil)
								elseif not args_ok(spec, req.args) then
									write_outbox(root, id, "failed", nil, "bad_args")
								else
									local prev_page, prev_scroll = state.page, state.scroll
									local ok_apply, changed, page = pcall(apply, state, req.action, req.args or {})
									if not ok_apply then
										write_outbox(root, id, "failed", nil, "apply_failed")
									elseif changed and not pcall(render) then
										-- The result is published only after the redraw happened, and the
										-- state goes back to what is on screen.
										state.page, state.scroll = prev_page, prev_scroll
										write_outbox(root, id, "failed", nil, "render_failed")
									else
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
		if not ok_dec or type(doc) ~= "table" or #doc > 0 then return nil end -- not an object
		for key in pairs(doc) do
			if type(key) ~= "string" then return nil end
		end
		-- The decoder maps [] and {} to the same empty table, so a missing `listening`
		-- is a failed read. The voice side always writes it (SPOOL.md, spool.py write_state).
		if type(doc.listening) ~= "boolean" then return nil end
		local out: { [string]: any } = { listening = doc.listening }
		local lh = doc.last_heard
		if lh ~= nil then
			-- A wrong shape is a failed read, never "nothing heard".
			if type(lh) ~= "table" or type(lh.text) ~= "string" or type(lh.at) ~= "number"
				or lh.at ~= math.floor(lh.at) or type(lh.matched) ~= "boolean" then
				return nil
			end
			out.last_heard = { text = lh.text, at = lh.at, matched = lh.matched }
		end
		return out
	end

	return self
end

return M

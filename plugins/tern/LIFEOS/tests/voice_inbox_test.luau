--!strict
-- Unit tests for voice_inbox.luau with an in-memory fs and kv, and the real tern.json.
local root = ...
assert(type(root) == "string", "pass the plugin directory")
local json = tern.json
local VoiceInbox = assert(loadstring(tern.fs.read(root .. "/voice_inbox.luau"), "voice_inbox.luau"))()

local SPOOL = "/spool"
local KNOWN = { show_page = true, next_page = true, previous_page = true, scroll_down = true, scroll_up = true }

local function fake_fs()
	local files: { [string]: string } = {}
	local removes: { string } = {}
	local fs: any = {}
	function fs.read(path: string, max: number?): string
		local text = files[path]
		if text == nil then error("no such file: " .. path) end
		if max ~= nil and #text > max then error("too large: " .. path) end
		return text
	end
	function fs.write(path: string, text: string) files[path] = text end
	function fs.exists(path: string): boolean return files[path] ~= nil end
	function fs.mkdir(_path: string) end
	function fs.remove(path: string)
		if files[path] == nil then error("no such file: " .. path) end
		files[path] = nil
		table.insert(removes, path)
	end
	function fs.list(dir: string): { string }
		local out: { string } = {}
		local prefix = dir .. "/"
		for path in pairs(files) do
			if path:sub(1, #prefix) == prefix and not path:sub(#prefix + 1):find("/", 1, true) then
				table.insert(out, path:sub(#prefix + 1))
			end
		end
		table.sort(out)
		return out
	end
	return fs, files, removes
end

local function fake_kv()
	local store: { [string]: any } = {}
	local kv: any = {}
	function kv.get(key: string): any return store[key] end
	function kv.set(key: string, value: any) store[key] = value end
	return kv, store
end

local function make()
	local fs, files, removes = fake_fs()
	local kv, store = fake_kv()
	local inbox = VoiceInbox.new({ fs = fs, kv = kv, json = json, known = KNOWN })
	return inbox, fs, files, kv, store, removes
end

local function seq_name(n: number, id: string): string
	return string.format("%012d-%s.json", n, id)
end

local function put_request(files: any, n: number, id: string, action: string?, extra: any?)
	local req: any = { v = 1, request_id = id, action = action or "show_page", args = { page = "week" }, lang = "en" }
	if extra then for k, v in pairs(extra) do req[k] = v end end
	files[SPOOL .. "/inbox/" .. seq_name(n, id)] = json.encode(req)
end

local function outbox(files: any, id: string): any
	local text = files[SPOOL .. "/outbox/" .. id .. ".json"]
	if text == nil then return nil end
	return json.decode(text)
end

local function count(files: any, dir: string): number
	local n = 0
	local prefix = SPOOL .. "/" .. dir .. "/"
	for path in pairs(files) do if path:sub(1, #prefix) == prefix then n += 1 end end
	return n
end

local function recorder()
	local calls: { any } = {}
	local renders = { n = 0 }
	local function apply(_state: any, action: string, args: any): (boolean, string?)
		table.insert(calls, { action = action, args = args })
		return true, args.page
	end
	local function render() renders.n += 1 end
	return calls, renders, apply, render
end

local function deep_equal(a: any, b: any): boolean
	if type(a) ~= type(b) then return false end
	if type(a) ~= "table" then return a == b end
	for k, v in pairs(a) do if not deep_equal(v, b[k]) then return false end end
	for k in pairs(b) do if a[k] == nil then return false end end
	return true
end

local checks = 0
local function check(cond: any, msg: string)
	checks += 1
	assert(cond, msg)
end

-- applied: file claimed, id stored, render called, outbox written with page
do
	local inbox, _, files, _, store = make()
	local calls, renders, apply, render = recorder()
	put_request(files, 1, "aaaaaaaa-0001")
	local n = inbox.poll({}, SPOOL, apply, render)
	check(n == 1, "applied: handled 1")
	check(#calls == 1 and calls[1].action == "show_page" and calls[1].args.page == "week", "applied: apply args")
	check(renders.n == 1, "applied: render called")
	check(count(files, "inbox") == 0, "applied: inbox claimed")
	local out = outbox(files, "aaaaaaaa-0001")
	check(out and out.v == 1 and out.status == "applied" and out.page == "week", "applied: outbox")
	check(store["lifeos.seen"][1] == "aaaaaaaa-0001", "applied: id stored")
end

-- duplicate: second send of the same id is answered duplicate and not applied
do
	local inbox, _, files = make()
	local calls, _, apply, render = recorder()
	put_request(files, 1, "aaaaaaaa-0002")
	inbox.poll({}, SPOOL, apply, render)
	put_request(files, 2, "aaaaaaaa-0002")
	inbox.poll({}, SPOOL, apply, render)
	check(#calls == 1, "duplicate: applied once")
	local out = outbox(files, "aaaaaaaa-0002")
	check(out.status == "duplicate" and out.page == nil, "duplicate: status")
	check(count(files, "inbox") == 0, "duplicate: inbox claimed")
end

-- claim lost: PA removes the file between read and remove; nothing applied, nothing written
do
	local inbox, fs, files = make()
	local calls, renders, apply, render = recorder()
	put_request(files, 1, "aaaaaaaa-0003")
	local real_read = fs.read
	fs.read = function(path: string, max: number?)
		local text = real_read(path, max)
		files[path] = nil -- PA's remove lands right after our read
		return text
	end
	local n = inbox.poll({}, SPOOL, apply, render)
	check(n == 0 and #calls == 0 and renders.n == 0, "claim lost: nothing applied")
	check(count(files, "outbox") == 0, "claim lost: no outbox")
	-- and a remove that raises on a still-listed file is also a lost claim
	local inbox2, fs2, files2 = make()
	local calls2, _, apply2, render2 = recorder()
	put_request(files2, 1, "aaaaaaaa-0004")
	fs2.remove = function(_p: string) error("gone") end
	check(inbox2.poll({}, SPOOL, apply2, render2) == 0 and #calls2 == 0, "claim lost: raising remove")
end

-- partial inbox file: left in place, retried, handled when it completes
do
	local inbox, _, files = make()
	local calls, _, apply, render = recorder()
	local name = SPOOL .. "/inbox/" .. seq_name(1, "aaaaaaaa-0005")
	files[name] = '{"v": 1, "request_id": "aaaaaaaa-0005", "act'
	check(inbox.poll({}, SPOOL, apply, render) == 0, "partial: not handled")
	check(files[name] ~= nil, "partial: left in place")
	put_request(files, 1, "aaaaaaaa-0005")
	check(inbox.poll({}, SPOOL, apply, render) == 1 and #calls == 1, "partial: handled once complete")
end

-- dot files and staging files are ignored
do
	local inbox, _, files = make()
	local calls, _, apply, render = recorder()
	files[SPOOL .. "/inbox/.000000000001-aaaaaaaa-0006.json"] = "{}"
	files[SPOOL .. "/inbox/.000000000001-aaaaaaaa-0006.json.tmp"] = "{}"
	files[SPOOL .. "/inbox/.abcdef.tmp"] = "{"
	files[SPOOL .. "/inbox/notes.txt"] = "x"
	files[SPOOL .. "/inbox/1-short.json"] = "{}"
	check(inbox.poll({}, SPOOL, apply, render) == 0 and #calls == 0, "ignored: nothing handled")
	check(count(files, "inbox") == 5, "ignored: all files untouched")
end

-- unknown action: answered unknown_action, apply not called, render not called
do
	local inbox, _, files = make()
	local calls, renders, apply, render = recorder()
	put_request(files, 1, "aaaaaaaa-0007", "launch_rockets")
	check(inbox.poll({}, SPOOL, apply, render) == 1, "unknown: handled")
	check(#calls == 0 and renders.n == 0, "unknown: not applied")
	check(outbox(files, "aaaaaaaa-0007").status == "unknown_action", "unknown: status")
end

-- a known action that changes nothing is still applied, and does not redraw
do
	local inbox, _, files = make()
	local renders = 0
	put_request(files, 1, "aaaaaaaa-0008", "scroll_down")
	inbox.poll({}, SPOOL, function() return false end, function() renders += 1 end)
	check(outbox(files, "aaaaaaaa-0008").status == "applied" and renders == 0, "no change: applied, no render")
end

-- more than 8 files: 8 handled per tick, oldest first, rest on the next tick
do
	local inbox, _, files = make()
	local calls, _, apply, render = recorder()
	for i = 1, 11 do put_request(files, i, string.format("bbbbbbbb-%04d", i)) end
	check(inbox.poll({}, SPOOL, apply, render) == 8, "batch: 8 handled")
	check(count(files, "inbox") == 3, "batch: 3 left")
	check(outbox(files, "bbbbbbbb-0008") ~= nil and outbox(files, "bbbbbbbb-0009") == nil, "batch: oldest first")
	check(inbox.poll({}, SPOOL, apply, render) == 3 and #calls == 11, "batch: rest next tick")
end

-- a stuck partial file at the head does not starve the files behind it
do
	local inbox, _, files = make()
	local calls, _, apply, render = recorder()
	files[SPOOL .. "/inbox/" .. seq_name(1, "cccccccc-0001")] = "{"
	for i = 2, 12 do put_request(files, i, string.format("cccccccc-%04d", i)) end
	check(inbox.poll({}, SPOOL, apply, render) == 8 and #calls == 8, "starve: 8 behind a partial")
end

-- oversize: removed, skipped, nothing applied
do
	local inbox, _, files = make()
	local calls, _, apply, render = recorder()
	local name = SPOOL .. "/inbox/" .. seq_name(1, "dddddddd-0001")
	files[name] = string.rep("x", 65537)
	check(inbox.poll({}, SPOOL, apply, render) == 0 and #calls == 0, "oversize: not handled")
	check(files[name] == nil, "oversize: removed")
end

-- crash between claim and outbox: id in kv, file gone; a re-send is never applied twice
do
	local _, _, _, kv = make()
	local calls, _, apply, render = recorder()
	kv.set("lifeos.seen", { "eeeeeeee-0001" }) -- stored before apply, then the plugin died
	-- restart: a fresh module and a fresh fs over the same kv; the outbox is empty
	local fs2, files2 = fake_fs()
	local again = VoiceInbox.new({ fs = fs2, kv = kv, json = json, known = KNOWN })
	put_request(files2, 1, "eeeeeeee-0001")
	again.poll({}, SPOOL, apply, render)
	check(#calls == 0, "crash: not applied twice")
	check(outbox(files2, "eeeeeeee-0001").status == "duplicate", "crash: answered duplicate")
end

-- seen-set keeps the last 200 ids
do
	local inbox, _, files, _, store = make()
	local _, _, apply, render = recorder()
	for round = 1, 26 do
		for i = 1, 8 do
			put_request(files, (round - 1) * 8 + i, string.format("ffffffff-%04d", (round - 1) * 8 + i))
		end
		inbox.poll({}, SPOOL, apply, render)
	end
	local seen = store["lifeos.seen"]
	check(#seen == 200, "seen: capped at 200")
	check(seen[200] == "ffffffff-0208" and seen[1] == "ffffffff-0009", "seen: newest kept")
end

-- version and shape errors
do
	local inbox, _, files = make()
	local calls, _, apply, render = recorder()
	put_request(files, 1, "99999999-0001", "show_page", { v = 2 })
	put_request(files, 2, "99999999-0002", nil, { args = "oops" })
	inbox.poll({}, SPOOL, apply, render)
	local a, b = outbox(files, "99999999-0001"), outbox(files, "99999999-0002")
	check(a.status == "failed" and a.error == "bad_version", "version: bad_version")
	check(b.status == "failed" and b.error == "bad_request", "shape: bad_request")
	check(#calls == 0, "version: not applied")
end

-- unsafe request id never becomes a filename
do
	local inbox, _, files = make()
	local calls, _, apply, render = recorder()
	put_request(files, 1, "../../escape")
	inbox.poll({}, SPOOL, apply, render)
	check(#calls == 0 and count(files, "outbox") == 0, "unsafe id: dropped")
end

-- result encoding: no null members, empty fields left out
do
	local inbox, _, files = make()
	local _, _, apply, render = recorder()
	put_request(files, 1, "88888888-0001", "next_page")
	put_request(files, 2, "88888888-0002", "launch_rockets")
	inbox.poll({}, SPOOL, apply, function() end)
	for _, id in ipairs({ "88888888-0001", "88888888-0002" }) do
		local text = files[SPOOL .. "/outbox/" .. id .. ".json"]
		check(not text:find("null", 1, true), "encoding: no null in " .. id)
		check(not text:find('"error"', 1, true) and not text:find('"page":""', 1, true), "encoding: empty left out")
	end
	local apply_empty = function() return true, "" end
	put_request(files, 3, "88888888-0003")
	inbox.poll({}, SPOOL, apply_empty, render)
	check(not files[SPOOL .. "/outbox/88888888-0003.json"]:find('"page"', 1, true), "encoding: empty page left out")
end

-- manifest publishing is one write; known set derives from the manifest
do
	local inbox, _, files = make()
	local manifest = tern.fs.read(root .. "/voice-commands.json")
	check(inbox.publish_manifest(SPOOL, manifest) == true, "manifest: published")
	check(files[SPOOL .. "/manifest.json"] == manifest, "manifest: copied whole")
	local known = VoiceInbox.known_from_manifest(json, manifest)
	check(known.show_page and known.next_page and known.scroll_up and not known.launch_rockets, "manifest: known set")
end

-- read_state tolerates missing and partial files
do
	local inbox, _, files = make()
	check(inbox.read_state(SPOOL) == nil, "state: missing")
	files[SPOOL .. "/state.json"] = '{"listening": tr'
	check(inbox.read_state(SPOOL) == nil, "state: partial")
	files[SPOOL .. "/state.json"] = '{"listening": true, "last_heard": {"text": "show week", "at": 1760000000, "matched": true}}'
	local st = inbox.read_state(SPOOL)
	check(st.listening == true and st.last_heard.text == "show week" and st.last_heard.at == 1760000000 and st.last_heard.matched == true, "state: full")
	files[SPOOL .. "/state.json"] = '{"listening": false, "last_heard": null}'
	st = inbox.read_state(SPOOL)
	check(st.listening == false and st.last_heard == nil, "state: null last_heard")
	files[SPOOL .. "/state.json"] = "[1]"
	check(inbox.read_state(SPOOL) ~= nil, "state: array tolerated")
end

-- spool_root from kv
do
	local _, _, _, kv = make()
	check(VoiceInbox.spool_root(kv) == nil, "spool: unset")
	kv.set("lifeos.spool", "/srv/voice/")
	check(VoiceInbox.spool_root(kv) == "/srv/voice", "spool: trailing slash trimmed")
end

-- real example files through the real tern.json
do
	local req = json.decode(tern.fs.read(root .. "/examples/request.json"))
	check(req.v == 1 and req.action == "show_page" and req.args.page == "week" and req.lang == "nl", "example: request decodes")
	local inbox, _, files = make()
	local calls, _, apply, render = recorder()
	files[SPOOL .. "/inbox/" .. seq_name(1, req.request_id)] = tern.fs.read(root .. "/examples/request.json")
	inbox.poll({}, SPOOL, apply, render)
	check(#calls == 1, "example: request applied")
	local got = json.decode(files[SPOOL .. "/outbox/" .. req.request_id .. ".json"])
	local want = json.decode(tern.fs.read(root .. "/examples/result.json"))
	check(deep_equal(got, want), "example: result equals examples/result.json")
end

print("voice_inbox_test: " .. checks .. " checks")

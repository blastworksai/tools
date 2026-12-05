--!strict
-- Unit tests for voice_inbox.luau with an in-memory fs and kv, and the real tern.json.
local root = ...
assert(type(root) == "string", "pass the plugin directory")
local json = tern.json
local VoiceInbox = assert(loadstring(tern.fs.read(root .. "/voice_inbox.luau"), "voice_inbox.luau"))()

local SPOOL = "/spool"
local KNOWN: { [string]: any } = {
	show_page = { page = { today = true, week = true, notes = true } },
	next_page = true,
	previous_page = true,
	scroll_down = true,
	scroll_up = true,
}

local function fake_fs()
	local files: { [string]: string } = {}
	local dirs: { [string]: boolean } = {}
	local removes: { string } = {}
	local reads = { n = 0 }
	local fs: any = {}
	function fs.read(path: string, max: number?): string
		reads.n += 1
		if dirs[path] then error("expected a regular, non-symlink file: " .. path) end
		local text = files[path]
		if text == nil then error("no such file: " .. path) end
		if max ~= nil and #text > max then error("too large: " .. path) end
		return text
	end
	function fs.write(path: string, text: string) files[path] = text end
	function fs.exists(path: string): boolean return files[path] ~= nil or dirs[path] == true end
	function fs.mkdir(_path: string) end
	-- Like the real tern.fs.remove: it removes a directory and everything in it.
	function fs.remove(path: string)
		if files[path] == nil and not dirs[path] then error("no such file: " .. path) end
		files[path] = nil
		dirs[path] = nil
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
		for path in pairs(dirs) do
			if path:sub(1, #prefix) == prefix then table.insert(out, path:sub(#prefix + 1)) end
		end
		table.sort(out)
		return out
	end
	return fs, files, removes, dirs, reads
end

local function fake_kv()
	local store: { [string]: any } = {}
	local kv: any = {}
	function kv.get(key: string): any return store[key] end
	function kv.set(key: string, value: any) store[key] = value end
	return kv, store
end

local function make()
	local fs, files, removes, dirs, reads = fake_fs()
	local kv, store = fake_kv()
	local inbox = VoiceInbox.new({ fs = fs, kv = kv, json = json, known = KNOWN })
	return inbox, fs, files, kv, store, removes, dirs, reads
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

-- partial inbox file: left in place, read again after a pause, handled when it completes
do
	local inbox, _, files = make()
	local calls, _, apply, render = recorder()
	local name = SPOOL .. "/inbox/" .. seq_name(1, "aaaaaaaa-0005")
	files[name] = '{"v": 1, "request_id": "aaaaaaaa-0005", "act'
	check(inbox.poll({}, SPOOL, apply, render) == 0, "partial: not handled")
	check(files[name] ~= nil, "partial: left in place")
	put_request(files, 1, "aaaaaaaa-0005")
	local handled = 0
	for _ = 1, 4 do handled += inbox.poll({}, SPOOL, apply, render) end
	check(handled == 1 and #calls == 1, "partial: handled once complete")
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
	-- the partial file takes one of the eight reads, so seven requests behind it are handled
	check(inbox.poll({}, SPOOL, apply, render) == 7 and #calls == 7, "starve: 7 behind a partial")
	check(inbox.poll({}, SPOOL, apply, render) == 4 and #calls == 11, "starve: the rest on the next tick")
end

-- oversize file: never applied, never removed by the plugin (no stat, so it cannot tell it from a directory)
do
	local inbox, _, files, _, _, removes = make()
	local calls, _, apply, render = recorder()
	local name = SPOOL .. "/inbox/" .. seq_name(1, "dddddddd-0001")
	files[name] = string.rep("x", 65537)
	check(inbox.poll({}, SPOOL, apply, render) == 0 and #calls == 0, "oversize: not handled")
	check(files[name] ~= nil and #removes == 0, "oversize: left alone")
end

-- a directory named like a request is never removed (tern.fs.remove would delete its contents)
do
	local inbox, _, files, _, _, removes, dirs = make()
	local calls, _, apply, render = recorder()
	local dir = SPOOL .. "/inbox/" .. seq_name(1, "dddddddd-0002")
	dirs[dir] = true
	files[dir .. "/keep.txt"] = "precious"
	for _ = 1, 40 do inbox.poll({}, SPOOL, apply, render) end
	check(dirs[dir] == true and files[dir .. "/keep.txt"] == "precious", "directory: untouched")
	check(#removes == 0 and #calls == 0, "directory: nothing removed or applied")
end

-- every read counts toward the batch of eight; stuck files pause so later requests progress
do
	local inbox, _, files, _, _, _, _, reads = make()
	local calls, _, apply, render = recorder()
	for i = 1, 12 do
		files[SPOOL .. "/inbox/" .. seq_name(i, string.format("12121212-%04d", i))] = "{"
	end
	put_request(files, 13, "12121212-0013")
	reads.n = 0
	inbox.poll({}, SPOOL, apply, render)
	check(reads.n == 8, "reads: at most 8 per tick, partials included (got " .. reads.n .. ")")
	local handled = 0
	for _ = 1, 4 do handled += inbox.poll({}, SPOOL, apply, render) end
	check(handled == 1 and #calls == 1, "reads: the request behind 12 stuck files is handled within a few ticks")
	-- the stuck files keep a bounded read rate afterwards
	reads.n = 0
	for _ = 1, 64 do inbox.poll({}, SPOOL, apply, render) end
	check(reads.n < 64 * 12 / 4, "reads: stuck files are read less and less often (got " .. reads.n .. ")")
end

-- crash: the claim and the persisted id happen BEFORE apply; a restart never applies twice
do
	local inbox, fs, files, kv, store = make()
	put_request(files, 1, "eeeeeeee-0001")
	local inbox_path = SPOOL .. "/inbox/" .. seq_name(1, "eeeeeeee-0001")
	local seen_inside, claimed_inside = false, false
	local function crashing_apply(_state: any, _action: string, _args: any): (boolean, string?)
		claimed_inside = files[inbox_path] == nil
		local ids = store["lifeos.seen"]
		seen_inside = type(ids) == "table" and table.find(ids, "eeeeeeee-0001") ~= nil
		error("daemon died")
	end
	-- the plugin dies in apply: no outbox is written by this process
	fs.write = function(_p: string, _t: string) error("process gone") end
	inbox.poll({}, SPOOL, crashing_apply, function() end)
	check(claimed_inside, "crash: inbox file already claimed inside apply")
	check(seen_inside, "crash: id already persisted inside apply")
	-- restart: a fresh module and a fresh fs over the same kv
	local fs2, files2 = fake_fs()
	local again = VoiceInbox.new({ fs = fs2, kv = kv, json = json, known = KNOWN })
	local calls, _, apply, render = recorder()
	put_request(files2, 2, "eeeeeeee-0001")
	again.poll({}, SPOOL, apply, render)
	check(#calls == 0, "crash: not applied twice")
	check(outbox(files2, "eeeeeeee-0001").status == "duplicate", "crash: answered duplicate")
end

-- a failed seen-set read fails closed: nothing is claimed, applied or written
do
	local inbox, _, files, kv, store = make()
	local calls, _, apply, render = recorder()
	store["lifeos.seen"] = { "keep-0001", "keep-0002" }
	local good_get = kv.get
	kv.get = function(_k: string): any error("store unreadable") end
	put_request(files, 1, "ffff0000-0001")
	check(inbox.poll({}, SPOOL, apply, render) == 0 and #calls == 0, "store read: nothing applied")
	check(files[SPOOL .. "/inbox/" .. seq_name(1, "ffff0000-0001")] ~= nil, "store read: request left unclaimed")
	check(count(files, "outbox") == 0, "store read: no result")
	check(#store["lifeos.seen"] == 2, "store read: history not replaced")
	kv.get = good_get
	check(inbox.poll({}, SPOOL, apply, render) == 1 and #calls == 1, "store read: handled once readable")
	check(#store["lifeos.seen"] == 3 and store["lifeos.seen"][1] == "keep-0001", "store read: history kept and extended")
	-- a stored value of the wrong shape is also unreadable, not empty
	store["lifeos.seen"] = "garbage"
	put_request(files, 2, "ffff0000-0002")
	check(inbox.poll({}, SPOOL, apply, render) == 0 and #calls == 1, "store shape: fails closed")
end

-- every claimed valid id is persisted before its result, bad version and bad shape included
do
	local inbox, _, files, _, store = make()
	local _, _, apply, render = recorder()
	local function stored(id: string): boolean
		local ids = store["lifeos.seen"]
		return type(ids) == "table" and table.find(ids, id) ~= nil
	end
	put_request(files, 1, "99990000-0001", "show_page", { v = 2 })
	inbox.poll({}, SPOOL, apply, render)
	check(stored("99990000-0001"), "persist: bad_version id stored on its own")
	put_request(files, 2, "99990000-0002", nil, { args = "oops" })
	inbox.poll({}, SPOOL, apply, render)
	check(stored("99990000-0002"), "persist: bad_request id stored on its own")
	put_request(files, 3, "99990000-0003", "launch_rockets")
	inbox.poll({}, SPOOL, apply, render)
	check(stored("99990000-0003"), "persist: unknown_action id stored on its own")
	-- a re-send after a restart is a duplicate, not a second failure
	put_request(files, 4, "99990000-0001")
	inbox.poll({}, SPOOL, apply, render)
	check(outbox(files, "99990000-0001").status == "duplicate", "persist: bad_version id is a duplicate")
end

-- a failed persist answers store_failed and does not apply
do
	local inbox, _, files, kv = make()
	local calls, _, apply, render = recorder()
	kv.set = function(_k: string, _v: any) error("disk full") end
	put_request(files, 1, "77770000-0001")
	inbox.poll({}, SPOOL, apply, render)
	check(#calls == 0 and outbox(files, "77770000-0001").error == "store_failed", "persist: store_failed")
end

-- render runs before the result exists; a render error is a failed result
do
	local inbox, _, files = make()
	local seen_result_during_render = nil
	local function apply(_s: any, _a: string, _args: any): (boolean, string?) return true, "week" end
	put_request(files, 1, "66660000-0001")
	inbox.poll({}, SPOOL, apply, function()
		seen_result_during_render = files[SPOOL .. "/outbox/66660000-0001.json"]
	end)
	check(seen_result_during_render == nil, "render: result not yet published during the redraw")
	check(outbox(files, "66660000-0001").status == "applied", "render: applied afterwards")
	put_request(files, 2, "66660000-0002")
	inbox.poll({}, SPOOL, apply, function() error("render failed") end)
	local out = outbox(files, "66660000-0002")
	check(out.status == "failed" and out.error == "render_failed" and out.page == nil, "render: failure is a failed result")
end

-- a slot that is missing or not a canonical id is refused before apply
do
	local inbox, _, files = make()
	local calls, _, apply, render = recorder()
	put_request(files, 1, "55550000-0001", "show_page", { args = {} })
	put_request(files, 2, "55550000-0002", "show_page", { args = { page = "nope" } })
	put_request(files, 3, "55550000-0003", "show_page", { args = { page = 7 } })
	put_request(files, 4, "55550000-0004", "show_page", { args = { page = "notes" } })
	inbox.poll({}, SPOOL, apply, render)
	for i = 1, 3 do
		local out = outbox(files, "55550000-000" .. i)
		check(out.status == "failed" and out.error == "bad_args" and out.page == nil, "slot: refused " .. i)
	end
	check(#calls == 1 and calls[1].args.page == "notes", "slot: only the valid page applied")
	check(outbox(files, "55550000-0004").status == "applied", "slot: valid page applied")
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
	check(#calls == 0 and count(files, "outbox") == 0, "unsafe id: no action, no result")
	check(count(files, "inbox") == 1, "unsafe id: file parked, not removed")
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
	for _, bad in ipairs({ "[1]", '{"last_heard": []}', '{"last_heard": 5}', '{"last_heard": {"text": 1, "at": 2}}',
		'{"last_heard": {"text": "x"}}', '{"listening": "yes"}', '"text"', "7",
		"{}", '{"listening": false, "last_heard": {"text": "x", "at": 2}}',
		'{"listening": false, "last_heard": {"text": "x", "at": 2.5, "matched": true}}',
		'{"listening": false, "last_heard": {"text": "x", "at": 2, "matched": "yes"}}',
		'{"listening": false, "last_heard": {"at": 2, "matched": true}}' }) do
		files[SPOOL .. "/state.json"] = bad
		check(inbox.read_state(SPOOL) == nil, "state: invalid shape is a failed read: " .. bad)
	end
	files[SPOOL .. "/state.json"] = "{}"
	check(inbox.read_state(SPOOL) == nil, "state: empty table (no listening) is a failed read")
	files[SPOOL .. "/state.json"] = "[]"
	check(inbox.read_state(SPOOL) == nil, "state: [] is a failed read")
	files[SPOOL .. "/state.json"] = '{"listening": true}'
	check(inbox.read_state(SPOOL) ~= nil, "state: listening alone is valid")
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

-- seen-set: only a dense array of strings is history; anything else fails closed, never empty history
do
	local Bad: { any } = {
		{ a = "x-0001" },
		{ "x-0001", 7 },
		{ [1] = "x-0001", [3] = "x-0003" },
		{ "x-0001", y = "x-0002" },
		{ [2] = "x-0002" },
	}
	for i, bad in ipairs(Bad) do
		local inbox, _, files, _, store = make()
		local calls, _, apply, render = recorder()
		store["lifeos.seen"] = bad
		put_request(files, 1, "5e5e0000-000" .. i)
		check(inbox.poll({}, SPOOL, apply, render) == 0 and #calls == 0, "seen shape " .. i .. ": nothing applied")
		check(count(files, "inbox") == 1 and count(files, "outbox") == 0, "seen shape " .. i .. ": unclaimed, no result")
		check(store["lifeos.seen"] == bad, "seen shape " .. i .. ": stored value untouched")
	end
	local inbox, _, files, _, store = make()
	local calls, _, apply, render = recorder()
	store["lifeos.seen"] = { "keep-1", "keep-2" }
	put_request(files, 1, "5e5e0000-0100")
	check(inbox.poll({}, SPOOL, apply, render) == 1 and #calls == 1, "seen shape: a dense string array still works")
	put_request(files, 2, "5e5e0000-0101")
	check(inbox.poll({}, SPOOL, apply, render) == 1, "seen shape: dense array extended")
	-- absence is a fresh history; an empty table read back is not
	local inbox2, _, files2, _, store2 = make()
	local calls2, _, apply2, render2 = recorder()
	put_request(files2, 1, "5e5e0000-0200")
	check(inbox2.poll({}, SPOOL, apply2, render2) == 1 and #store2["lifeos.seen"] == 1, "seen shape: absence is a fresh history")
	store2["lifeos.seen"] = {}
	put_request(files2, 2, "5e5e0000-0201")
	check(inbox2.poll({}, SPOOL, apply2, render2) == 0 and #calls2 == 1, "seen shape: empty table fails closed")
	check(count(files2, "inbox") == 1 and next(store2["lifeos.seen"]) == nil, "seen shape: empty table unclaimed and untouched")
end

-- a request without a usable id is parked before claim: not removed, no result, no seen-set read
do
	local inbox, _, files, kv, _, removes = make()
	local calls, _, apply, render = recorder()
	local gets = 0
	local real_get = kv.get
	kv.get = function(k: string): any gets += 1 return real_get(k) end
	files[SPOOL .. "/inbox/" .. seq_name(1, "aaaa0000-0001")] = "{}"
	files[SPOOL .. "/inbox/" .. seq_name(2, "aaaa0000-0002")] = '{"v": 1, "request_id": 5, "action": "next_page"}'
	files[SPOOL .. "/inbox/" .. seq_name(3, "aaaa0000-0003")] = '{"v": 1, "request_id": "", "action": "next_page"}'
	for _ = 1, 3 do check(inbox.poll({}, SPOOL, apply, render) == 0, "no id: not handled") end
	check(count(files, "inbox") == 3 and #removes == 0 and count(files, "outbox") == 0, "no id: kept, no result")
	check(#calls == 0 and gets == 0, "no id: nothing applied, store untouched")
	-- a usable id keeps its error result
	put_request(files, 4, "aaaa0000-0004", "show_page", { v = 3 })
	inbox.poll({}, SPOOL, apply, render)
	check(outbox(files, "aaaa0000-0004").error == "bad_version", "no id: a usable id still gets its error result")
end

-- 40 older invalid files cannot starve the valid request behind them
do
	local inbox, _, files = make()
	local calls, _, apply, render = recorder()
	for i = 1, 40 do
		files[SPOOL .. "/inbox/" .. seq_name(i, string.format("40404040-%04d", i))] = "{"
	end
	put_request(files, 41, "40404040-0041")
	local first = 0
	for p = 1, 12 do
		inbox.poll({}, SPOOL, apply, render)
		if #calls == 1 and first == 0 then first = p end
	end
	check(first >= 1 and first <= 7, "starve40: valid request handled by poll 7 (got " .. first .. ")")
end

-- first attempts keep six of the eight reads; parked retries rotate, none starves
do
	local inbox, _, files, _, _, _, _, reads = make()
	local calls, _, apply, render = recorder()
	for i = 1, 30 do
		files[SPOOL .. "/inbox/" .. seq_name(i, string.format("30303030-%04d", i))] = "{"
	end
	for _ = 1, 6 do inbox.poll({}, SPOOL, apply, render) end -- all 30 tried
	for i = 1, 20 do put_request(files, 100 + i, string.format("30303031-%04d", i)) end
	reads.n = 0
	local handled = inbox.poll({}, SPOOL, apply, render)
	check(reads.n == 8, "reserve: eight reads")
	check(handled >= 6, "reserve: at least six first attempts handled while retries are due (got " .. handled .. ")")
	check(#calls == handled, "reserve: only requests applied")
end

-- retries rotate: with nothing new, every parked file is read again, none is skipped for good
do
	local inbox, fs, files = make()
	local _, _, apply, render = recorder()
	for i = 1, 30 do
		files[SPOOL .. "/inbox/" .. seq_name(i, string.format("30303030-%04d", i))] = "{"
	end
	local read_count: { [string]: number } = {}
	local real_read = fs.read
	fs.read = function(path: string, max: number?): string
		read_count[path] = (read_count[path] or 0) + 1
		return real_read(path, max)
	end
	for _ = 1, 80 do inbox.poll({}, SPOOL, apply, render) end
	local least = math.huge
	for path in pairs(files) do least = math.min(least, read_count[path] or 0) end
	check(least >= 2, "rotate: every parked file was read at least twice in 80 polls (least " .. least .. ")")
end

-- retries go to the longest-waiting file: oldest last attempt first, then filename
do
	local inbox, fs, files = make()
	local _, _, apply, render = recorder()
	local order: { string } = {}
	local real_read = fs.read
	fs.read = function(path: string, max: number?): string
		table.insert(order, path)
		return real_read(path, max)
	end
	local function stuck(n: number): string return SPOOL .. "/inbox/" .. seq_name(n, string.format("7a7a0000-%04d", n)) end
	-- X (sorts last) is parked at poll 1 and again at poll 3, so it is next due at poll 7.
	files[stuck(90)] = "{"
	inbox.poll({}, SPOOL, apply, render) -- 1
	inbox.poll({}, SPOOL, apply, render) -- 2
	inbox.poll({}, SPOOL, apply, render) -- 3
	-- Four files first tried at poll 4 are due at poll 6.
	for n = 10, 13 do files[stuck(n)] = "{" end
	inbox.poll({}, SPOOL, apply, render) -- 4
	inbox.poll({}, SPOOL, apply, render) -- 5
	-- Poll 6: seven fresh files keep six reads, so only two of the four are read; two stay overdue.
	for n = 20, 26 do files[stuck(n)] = "{" end
	inbox.poll({}, SPOOL, apply, render) -- 6
	-- Poll 7: X and the two overdue files are due, six untried files keep six reads, two retry slots.
	for n = 30, 35 do files[stuck(n)] = "{" end
	order = {}
	inbox.poll({}, SPOOL, apply, render) -- 7
	local read_at_7: { [string]: boolean } = {}
	for _, path in ipairs(order) do read_at_7[path] = true end
	check(read_at_7[stuck(90)] == true, "retry order: the file waiting since poll 3 is read at poll 7")
	check(read_at_7[stuck(12)] == true and read_at_7[stuck(13)] ~= true, "retry order: ties by last attempt go by filename, the rest wait")
end

-- a failed redraw puts back the page and scroll the apply changed
do
	local inbox, _, files = make()
	local state: any = { page = "today", scroll = 0 }
	local function apply(s: any, _a: string, args: any): (boolean, string?)
		s.page, s.scroll = args.page, 1
		return true, args.page
	end
	put_request(files, 1, "77770000-0001")
	inbox.poll(state, SPOOL, apply, function() error("render failed") end)
	check(outbox(files, "77770000-0001").error == "render_failed", "restore: render_failed")
	check(state.page == "today" and state.scroll == 0, "restore: page and scroll put back")
	inbox.poll(state, SPOOL, apply, function() end)
	put_request(files, 2, "77770000-0002")
	inbox.poll(state, SPOOL, apply, function() end)
	check(state.page == "week" and state.scroll == 1, "restore: a good render keeps the change")
end

-- the heard tracker keeps its text and timer across an invalid state.json
do
	local Heard = assert(loadstring(tern.fs.read(root .. "/heard.luau"), "heard.luau"))() :: any
	local inbox, _, files = make()
	local h = Heard.new(15000)
	files[SPOOL .. "/state.json"] = '{"listening": false, "last_heard": {"text": "show week", "at": 5, "matched": true}}'
	check(h.observe(inbox.read_state(SPOOL), 0) == "show week", "heard: shown")
	for _, bad in ipairs({ "[1]", '{"last_heard": 5}', "[]", "{}" }) do
		files[SPOOL .. "/state.json"] = bad
		check(h.observe(inbox.read_state(SPOOL), 5000) == "show week", "heard: kept across " .. bad)
	end
	files[SPOOL .. "/state.json"] = '{"listening": false, "last_heard": {"text": "show week", "at": 5, "matched": true}}'
	check(h.observe(inbox.read_state(SPOOL), 15000) == nil, "heard: timer was not restarted")
end

print("voice_inbox_test: " .. checks .. " checks")

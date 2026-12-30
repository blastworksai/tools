local native = tern
local dependencies = require
local environment = getfenv()

local function fixture()
	local base = native.plugin.data .. "/window-" .. tostring(native.now())
	local plugins_dir = base .. "/plugins"
	local plugin_dir = base .. "/plugin"
	local data = base .. "/data"
	local pkg = plugins_dir .. "/updater-fixture"
	native.fs.mkdir(pkg)
	native.fs.write(pkg .. "/plugin.toml", 'id = "updater-fixture"\nversion = "1.0.0"\n')
	native.fs.mkdir(plugin_dir)
	native.fs.write(plugin_dir .. "/plugin.toml", 'id = "updater-fixture"\nversion = "1.0.0"\n')
	native.fs.mkdir(data)

	local timers, commands, notices = {}, {}, {}
	local fetches, held = 0, nil
	local clock = { now = 1000000 }
	local cx = { toast = function(_, level) table.insert(notices, level) end }
	local owner = { window = "one", conn = 1, since = 100, route = { socket = false, config = false } }
	local runtime = {
		context = "window",
		runtime = { os = "linux" },
		plugin = { id = "updater-fixture", dir = plugin_dir, data = data },
		fs = native.fs,
		json = { encode = native.json.encode, decode = native.json.decode },
		kv = { get = function() return nil end, set = function() end },
		now = function() return 100 end,
		log = { info = function() end },
		command = function(command) commands[command.id] = command end,
		on = function() end,
		timer = function(delay, callback) table.insert(timers, { delay = delay, callback = callback }) end,
		fetch = function(url, _, cb)
			if url:find("requires.json", 1, true) then cb({ status = 404 }, nil)
			else fetches += 1; cb({ status = 200, body = 'id = "updater-fixture"\nversion = "1.1.0"\n' }, nil) end
		end,
	}
	local cli = {
		executable = function(cb)
			if held ~= nil then table.insert(held, cb) else cb("/usr/bin/tern", nil, nil) end
		end,
		identity = function(_, context, cb) cb(owner, nil, context) end,
		plugins_dir = function(_, _, cb) cb(plugins_dir, nil, nil) end,
		linked = function() return false end,
	}
	local function load()
		local source = native.fs.read(native.plugin.dir .. "/updater/window.luau", 131072)
		local chunk = assert(loadstring(source, "updater window"))
		setfenv(chunk, setmetatable({ tern = runtime, os = { time = function() return clock.now end }, require = function(name)
			if name == "./cli" then return cli end
			return dependencies("../" .. name:sub(3))
		end }, { __index = environment }))
		chunk().register({ name = "Fixture", dir = "WORK" })
	end
	load()
	return {
		check = function() commands.check_updates.run(cx) end,
		resolve = function() commands.resolve_update.run(cx) end,
		hold = function() held = {} end,
		release = function(index, err)
			local callback = assert(table.remove(assert(held, "lookups are not held"), index), "no such held lookup")
			callback(if err == nil then "/usr/bin/tern" else nil, err, cx)
		end,
		held_count = function() return #assert(held, "lookups are not held") end,
		reload = function()
			for index = #timers, 1, -1 do table.remove(timers, index) end
			fetches = 0
			load()
		end,
		initialize = function()
			for index, timer in ipairs(timers) do
				if timer.delay == 1000 then table.remove(timers, index); timer.callback(cx); return end
			end
			error("no initialize timer scheduled")
		end,
		tick = function()
			for index, timer in ipairs(timers) do
				if timer.delay == 60000 or timer.delay == 3600000 then
					table.remove(timers, index); timer.callback(cx); return
				end
			end
			error("no background tick timer scheduled")
		end,
		advance = function(seconds) clock.now = clock.now + seconds end,
		fetch_count = function() return fetches end,
		update_available = function() return commands.install_update.available() end,
		notices = notices,
	}
end

return {
	{ "a reload restores the saved check and defers the background check until it is due", function()
		local f = fixture()
		f.check()
		assert(f.update_available(), "live check should reveal the Update command")
		assert(#f.notices == 1, "live check should announce the update once")
		f.reload()
		f.initialize()
		assert(f.update_available(), "reload should restore the known update")
		assert(#f.notices == 1, "reload must not re-announce the update")
		-- The first background tick is inside the six-hour interval: the restored
		-- timestamp, not an empty cache, holds it off, so it must not fetch or
		-- announce.
		f.tick()
		assert(f.fetch_count() == 0, "the first background tick within the interval must not fetch")
		assert(#f.notices == 1, "the first background tick must not announce")
		-- Past the interval the tick fetches once, but the already announced
		-- version is not repeated.
		f.advance(6 * 3600 + 1)
		f.tick()
		assert(f.fetch_count() == 1, "a due background tick fetches once")
		assert(#f.notices == 1, "the already announced version is not re-announced")
	end },
	{ "a startup that overlaps Resolve still restores Update", function()
		local f = fixture()
		f.check()
		f.reload()
		f.hold()
		f.resolve()
		f.initialize()
		f.release(2)
		f.release(1)
		assert(f.update_available(), "Update must be available once Resolve finds nothing pending")
		f.hold()
		f.tick()
		assert(f.held_count() == 0 and f.fetch_count() == 0, "the restored check must hold off the background check")
	end },
	{ "a failed startup lookup keeps the guard of the command that is still open", function()
		local f = fixture()
		f.hold()
		f.resolve()
		f.initialize()
		f.release(2, "fixture lookup failed")
		assert(f.notices[#f.notices] == "error", "the failed startup lookup must be reported")
		f.check()
		assert(f.held_count() == 1, "a second command must not start while Resolve is open")
		assert(f.notices[#f.notices] == "info", "the second command must be refused with a notice")
		f.release(1)
		f.check()
		assert(f.held_count() == 1, "the guard must open again when Resolve ends")
	end },
	{ "a failed startup lookup neither repeats the check nor loses Update", function()
		local f = fixture()
		f.check()
		f.reload()
		f.hold()
		f.initialize()
		f.release(1, "fixture lookup failed")
		local before = #f.notices
		f.tick()
		f.release(1)
		assert(f.fetch_count() == 0, "the background tick must read the saved check before it fetches")
		assert(#f.notices == before, "the background tick must not announce again")
		assert(f.update_available(), "the background tick must restore the known update")
	end },
}

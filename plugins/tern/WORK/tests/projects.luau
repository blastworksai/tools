--!strict
local root = ...
assert(type(root) == "string", "pass the plugin directory")
local modules = {}
local environment = getfenv()
local function load(name)
	name = name:gsub("^%./", "")
	if modules[name] ~= nil then return modules[name] end
	local chunk = assert(loadstring(tern.fs.read(root .. "/" .. name .. ".luau"), name))
	setfenv(chunk, setmetatable({ require = load }, { __index = environment }))
	local module = chunk()
	modules[name] = module
	return module
end
local projects = load("./projects")

local function check(condition: boolean, message: string)
	if not condition then error(message) end
end

local registry = {
	workspaces = {
		["zeta-project"] = {
			status = "active",
			kind = "coding",
			path = "zeta-project",
			remote = "https://github.com/example/zeta-project.git",
		},
		["alpha-project"] = {
			status = "active",
			kind = "operations",
			path = "alpha-project",
			remote = "https://github.com/example/alpha-project",
		},
		["alpha-project--task"] = {
			status = "worktree",
			kind = "worktree-of:alpha-project",
			path = "alpha-project--task",
		},
		["hidden-project"] = {
			status = "failed",
			kind = "coding",
			path = "hidden-project",
		},
	},
}

local test_root = "/glitch"
local catalog, problem = projects.decode_registry(registry, test_root)
check(catalog ~= nil and problem == nil, "decode active registry")
check(#catalog.items == 2, "only active workspaces are listed")
check(catalog.items[1].id == "alpha-project", "active workspaces are sorted")
check(catalog.items[1].remote == "https://github.com/example/alpha-project", "remote normalized")
check(catalog.items[2].path == test_root .. "/workspaces/zeta-project", "workspace path resolved")

local selected = projects.selection(catalog, { workspace_id = "zeta-project" })
check(selected.workspace_id == "zeta-project", "selection retained")
local fallback = projects.selection(catalog, { workspace_id = "missing" })
check(fallback.workspace_id == "alpha-project", "stale selection falls back")
check(projects.selection(projects.empty(), nil).workspace_id == nil, "empty selection")

local invalid = projects.decode_registry({ workspaces = "bad" }, test_root)
check(invalid == nil, "reject malformed registry")
local invalid_path = projects.decode_registry({
	workspaces = {
		bad = { status = "active", path = "../outside" },
	},
}, test_root)
check(invalid_path ~= nil and #invalid_path.items == 0, "reject unsafe workspace path")

-- Exercise discovery through the public loader, including installed packages
-- whose source directory has no relationship to the Glitch folder.
local config_path = "/native-data/tern-work/config.json"
local registry_text = tern.json.encode(registry)
local function fixture(plugin_dir: string, files: any, unreadable: string?)
	local fake_tern = {
		plugin = { dir = plugin_dir, data = "/native-data/tern-work" },
		json = tern.json,
		fs = {
			exists = function(path: string): boolean return files[path] ~= nil end,
			read = function(path: string, maximum: number): string
				if path == unreadable then error("permission denied") end
				local text = files[path]
				assert(type(text) == "string", "missing fixture file: " .. path)
				assert(#text <= maximum, "file exceeds read bound")
				return text
			end,
		},
	}
	local chunk = assert(loadstring(tern.fs.read(root .. "/projects.luau"), "work-discovery"))
	setfenv(chunk, setmetatable({ tern = fake_tern }, { __index = environment }))
	return chunk()
end

local installed = "/native/plugins/tern-work"
local files = {
	[config_path] = tern.json.encode({ glitch_root = "/glitch/" }),
	["/glitch/workspaces/registry.json"] = registry_text,
}
local discovery = fixture(installed, files)
local found, found_problem = discovery.load()
check(found_problem == nil and #found.items == 2, "installed package reads configured host registry")
check(found.root == "/glitch" and found.items[1].path == "/glitch/workspaces/alpha-project", "catalog binds normalized root")
files[config_path] = tern.json.encode({ glitch_root = "/another-brain" })
check(found.root == "/glitch", "loaded catalog retains its root when configuration changes")
local changed, changed_problem = discovery.load()
check(changed_problem ~= nil and #changed.items == 0, "missing configured registry fails instead of retaining another catalog")

local legacy = fixture("/glitch/_local/tern-projects", { ["/glitch/workspaces/registry.json"] = registry_text })
local legacy_catalog, legacy_problem = legacy.load()
check(legacy_problem == nil and legacy_catalog.root == "/glitch", "linked legacy layout still discovers Glitch")
local missing, missing_problem = fixture(installed, {}).load()
check(missing_problem ~= nil and missing.root == nil and #missing.items == 0, "installed package requires host configuration")

for _, configured in ipairs({ "{", "false", "[]", "{}", '{"glitch_root":"relative"}', '{"glitch_root":"/bad/../root"}', '{"glitch_root":"/bad\\nroot"}' }) do
	local invalid_catalog, invalid_problem = fixture("/glitch/_local/tern-projects", {
		[config_path] = configured,
		["/glitch/workspaces/registry.json"] = registry_text,
	}).load()
	check(invalid_problem ~= nil and invalid_catalog.root == nil and #invalid_catalog.items == 0, "invalid explicit config must not fall back to linked root")
end

local precedence, precedence_problem = fixture("/old/_local/tern-projects", {
	[config_path] = tern.json.encode({ glitch_root = "/glitch" }),
	["/glitch/workspaces/registry.json"] = registry_text,
}).load()
check(precedence_problem == nil and precedence.root == "/glitch", "explicit config overrides legacy inference")
local unreadable, unreadable_problem = fixture("/glitch/_local/tern-projects", {
	[config_path] = "{}",
	["/glitch/workspaces/registry.json"] = registry_text,
}, config_path).load()
check(unreadable_problem ~= nil and #unreadable.items == 0, "unreadable config does not fall back")

for _, host_root in ipairs({ "C:\\Users\\einh\\Glitch\\", "\\\\server\\share\\Glitch\\" }) do
	local normalized = host_root:gsub("\\", "/"):gsub("/+$", "")
	local windows, windows_problem = fixture("C:/native/plugins/tern-work", {
		[config_path] = tern.json.encode({ glitch_root = host_root }),
		[normalized .. "/workspaces/registry.json"] = registry_text,
	}).load()
	check(windows_problem == nil and windows.root == normalized, "Windows host roots are normalized independently of package location")
	check(windows.items[2].path == normalized .. "/workspaces/zeta-project", "Windows workspace path uses configured host root")
end

for _, contents in ipairs({ "{", '{"workspaces":false}' }) do
	local broken, broken_problem = fixture(installed, {
		[config_path] = tern.json.encode({ glitch_root = "/glitch" }),
		["/glitch/workspaces/registry.json"] = contents,
	}).load()
	check(broken_problem ~= nil and #broken.items == 0, "invalid registry is an error, not an empty registry")
end
local empty, empty_problem = fixture(installed, {
	[config_path] = tern.json.encode({ glitch_root = "/glitch" }),
	["/glitch/workspaces/registry.json"] = '{"workspaces":{}}',
}).load()
check(empty_problem == nil and #empty.items == 0 and empty.root == "/glitch", "valid empty registry is successful")

return true

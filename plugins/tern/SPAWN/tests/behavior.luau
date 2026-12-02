-- Run owned code in Tern's Lua runtime; the only argument is the package root.
local root = ...
assert(type(root) == "string", "pass the package directory")
local runtime, environment = tern, getfenv()
local modules = {}
local function load(name)
	name = name:gsub("^%./", "")
	if modules[name] ~= nil then return modules[name] end
	local chunk = assert(loadstring(runtime.fs.read(root .. "/" .. name .. ".luau"), name))
	setfenv(chunk, setmetatable({ require = load, tern = runtime }, { __index = environment }))
	local result = chunk()
	modules[name] = result
	return result
end
local config, lifecycle = load("config"), load("launch_state")
local checks = 0
local function check(condition, message)
	assert(condition, message)
	checks += 1
end
local function copy(value)
	if type(value) ~= "table" then return value end
	local result = {}
	for key, item in pairs(value) do result[key] = copy(item) end
	return result
end
local function equal(left, right)
	if type(left) ~= type(right) then return false end
	if type(left) ~= "table" then return left == right end
	for key, item in pairs(left) do if not equal(item, right[key]) then return false end end
	for key in pairs(right) do if left[key] == nil then return false end end
	return true
end
local function same(left, right, message) check(equal(left, right), message) end
local function record(id, fields)
	local result = {
		id = id, provider = "custom", account_label = id, backend = "local-terminal",
		command = "ordinary-cli", arguments = {}, enabled = true,
		placement = "tab",
	}
	for key, value in pairs(fields or {}) do result[key] = value end
	return result
end
local function migrate(records)
	local result, err = config.migrate({ schema = 1, agents = records }, "host-A")
	assert(result, tostring(err))
	return result
end
local function refused(saved, message)
	local before = copy(saved)
	local result, err = config.migrate(saved, "host-A")
	check(result == nil and type(err) == "string", message)
	same(saved, before, message .. " leaves source untouched")
end

-- Migration is a candidate transformation, never an in-place repair.
local fresh = assert(config.migrate(nil, "host-A"))
check(fresh.changed and #fresh.records == 0, "cold start has no seeded accounts")
check(not assert(config.migrate(fresh.store, "host-A")).changed, "empty store is idempotent")
do
	local legacy = record("retired-bulk", { include_all = true, provider = "Codex" })
	local converted = migrate({ legacy })
	check(converted.records[1].include_all == nil and converted.records[1].provider_family == nil and config.provider_family(converted.records[1].provider,nil)=="openai", "migration retires bulk policy without inventing a saved provider declaration; catalog defaults stay derivable")
	check(legacy.include_all == true and legacy.provider_family == nil, "migration preserves its original input for backup")
	check(not assert(config.migrate(converted.store, "host-A")).changed, "provider metadata migration is idempotent")
	local wrapper = assert(config.validate_record(record("wrapper", { provider = "OMP", backend = "native-agent", command = "omp", provider_family = " Anthropic " })))
	check(wrapper.provider_family == "anthropic", "wrapper underlying provider declaration is normalized")
	check(assert(config.validate_record(record("explicit-provider", { provider = "Claude", provider_family = "meta" }))).provider_family=="meta", "an explicit underlying-provider declaration overrides the client label for configured wrappers")
	check(config.validate_record(record("invalid-family", { provider_family = "bad\nfamily" })) == nil, "control-bearing family declaration refuses")
	local custom = assert(config.validate_record(record("new-provider", { provider_family = "my-provider" })))
	check(custom.provider_family == "my-provider" and custom.command == "ordinary-cli", "open family vocabulary does not change executable identity")
end
local original_record = record("preserved", {
	command = "/opt/My Tools/custom-cli", arguments = { "", "two words", "--", "acp", "$(not executed)" },
	cwd = "/work/a directory/'quoted'", prompt = "  Keep this prompt.\nSecond line: $HOME `literal`  ",
	enabled = false, placement = "split",
	host = "remote.example", user = "account", key_path = "/keys/my key",
})
local sentinel = { schema = 1, agents = { record("foreign") }, extension = { exact = "untouched" } }
local saved = { schema = 2, hosts = { ["host-A"] = { schema = 1, agents = { original_record }, note = "bucket" }, ["host-B"] = sentinel }, extension = { preserve = true } }
local before = copy(saved)
local migrated = assert(config.migrate(saved, "host-A"))
same(migrated.records[1], original_record, "canonical account fields survive migration exactly")
same(saved, before, "migration does not mutate original before durable commit")
same(migrated.store.hosts["host-B"], sentinel, "other host bucket is preserved")
same(migrated.store.extension, saved.extension, "store metadata is preserved")
check(migrated.store.hosts["host-A"].note == "bucket", "active bucket metadata is preserved")
local second = assert(config.migrate(migrated.store, "host-A"))
check(not second.changed, "second migrated load needs no write")
same(second.store, migrated.store, "second load preserves exact canonical store")
do
	local flat = { schema = 2, hosts = {}, agents = { record("legacy-flat") } }
	local adopted = assert(config.migrate(flat, "host-A"))
	check(adopted.records[1].id == "legacy-flat" and adopted.store.agents == nil, "the only saved roster is adopted by the first real host")
	check(flat.agents[1].id == "legacy-flat" and next(flat.hosts) == nil, "adopting the flat roster preserves the original through readback")
	local existing = adopted.store.hosts["host-A"]
	local duplicated = { schema = 2, hosts = { ["host-A"] = existing }, agents = flat.agents }
	local new_host = assert(config.migrate(duplicated, "host-B"))
	check(#new_host.records == 0 and new_host.store.agents == nil, "a new host does not inherit another host's duplicated roster")
	same(new_host.store.hosts["host-A"], existing, "reconciling a duplicate leaves its owning host unchanged")
	check(not assert(config.migrate(new_host.store, "host-B")).changed, "the new host is stable on the next reload")
	duplicated.agents = { record("different-flat") }
	check(config.migrate(duplicated, "host-B") == nil, "an unowned conflicting roster still requires explicit review")
end
refused({ schema = 99, agents = {} }, "future root refuses downgrade")
refused({ schema = 2, hosts = { ["host-B"] = { schema = 99, agents = {} } } }, "future foreign bucket refuses replacement")
refused({ schema = 2, hosts = false }, "corrupt host map refuses reset")
refused({ schema = 1, agents = { record("same"), record("same") } }, "duplicate account identities refuse migration")
refused({ schema = 1, agents = { [1] = record("first"), [3] = record("third") } }, "sparse roster refuses truncation")
refused({ schema = 1, agents = { record("bad", { arguments = { [1] = "a", [3] = "b" } }) } }, "sparse argv refuses truncation")
local full = {}
for index = 1, 32 do full[index] = record("account-" .. tostring(index)) end
check(#migrate(full).records == 32, "full supported roster is retained")
full[33] = record("account-33")
refused({ schema = 1, agents = full }, "overflow roster refuses instead of keeping first 32")
full[33] = record("account-33", { command = "unterminated '" })
refused({ schema = 2, hosts = { ["host-B"] = { schema = 1, agents = full } } }, "inactive host overflow also refuses replacement")
local twin = record("pair", {
	backend = "native-agent", provider = "claude", command = "claude-agent-acp", arguments = { "--server-only" },
	cli_command = "/opt/bin/claude", cli_arguments = { "", "--profile", "work account" },
	acp_enabled = true, include_cli_twin = true, cwd = "/project", prompt = "exact prompt",
})
local paired = migrate({ twin }).records[1]
check(paired.backend == "local-terminal" and not paired.review_required, "proven server and ordinary pair selects one terminal launch")
check(paired.command == twin.cli_command, "explicit ordinary executable survives")
same(paired.arguments, twin.cli_arguments, "alternate argv stays paired with alternate executable")
check(paired.cwd == twin.cwd and paired.prompt == twin.prompt, "pair migration retains cwd and prompt")
check(paired.cli_command == nil and paired.acp_enabled == nil and paired.include_cli_twin == nil, "canonical record drops retired launch fields")
local ambiguous = record("ambiguous", { backend = "native-agent", command = "custom-a", arguments = { "one" }, cli_command = "custom-b", cli_arguments = { "two" } })
local blocked = migrate({ ambiguous }).records[1]
check(blocked.review_required and blocked.command == "custom-a", "ambiguous ordinary pair blocks without guessing")
same(blocked.arguments, { "one" }, "ambiguous pair preserves original argv")
local blocked_reload = assert(config.migrate(migrate({ ambiguous }).store, "host-A"))
check(not blocked_reload.changed and blocked_reload.records[1].review_required, "review blocking survives reload idempotently")
for index, invocation in ipairs({
	{ "claude-agent-acp", {} }, { "'C:\\tools\\codex-acp.cmd'", {} }, { "kimi", { "acp" } },
	{ "gemini", { "--experimental-acp" } }, { "sh", { "-c", "exec claude-agent-acp; echo done" } },
	{ "env", { "KEY=value", "codex-acp" } }, { "omp", { "--profile", "work", "acp" } },
}) do
	local item = record("server-" .. tostring(index), { command = invocation[1], arguments = invocation[2] })
	local converted = migrate({ item }).records[1]
	check(converted.review_required, "server-shaped or ambiguous invocation requires review " .. tostring(index))
	check(converted.command == item.command, "blocked executable is preserved " .. tostring(index))
	same(converted.arguments, item.arguments, "blocked argv is preserved " .. tostring(index))
	check(config.validate_record(item) == nil, "unreviewed server cannot be saved as launchable " .. tostring(index))
end
local omp = migrate({ record("omp", { provider = "omp", backend = "native-agent", command = "omp", arguments = { "acp", "message", "acp", "" } }) }).records[1]
check(not omp.review_required and omp.command == "omp", "direct native OMP server mode converts")
same(omp.arguments, { "message", "acp", "" }, "only proven immediate OMP subcommand is removed")
local embedded = migrate({ record("omp-command", { provider = "omp", backend = "native-agent", command = 'omp acp message --profile "work account"', arguments = { "acp" } }) }).records[1]
same(assert(config.parse_arguments(embedded.command)), { "omp", "message", "--profile", "work account" }, "embedded immediate subcommand removal retains command token boundaries")
same(embedded.arguments, { "acp" }, "embedded removal does not strip separate argument values")
for _, command in ipairs({ "custom-cli", "claude", "omp" }) do
	local ordinary = migrate({ record(command, { command = command, arguments = { "message", "mention claude-agent-acp", "acp" } }) }).records[1]
	check(not ordinary.review_required, "ordinary argument values are not mistaken for server mode: " .. command)
end
local argv = { "", " ", "two words", "single'quote", 'double"quote', "back\\slash", "$HOME", "`literal`", "a;b", "line\nbreak", "--", "雪" }
same(assert(config.parse_arguments(config.render_arguments(argv))), argv, "argument render/parse round trip preserves every boundary")
same(assert(config.parse_arguments([[one '' "" 'a\b' two\ words pre"mid"post]])), { "one", "", "", "a\\b", "two words", "premidpost" }, "editor parser preserves empty quoted and concatenated tokens")
check(config.parse_arguments("unfinished\\") == nil, "trailing escape refuses save")
check(config.parse_arguments("'unfinished") == nil, "unterminated quote refuses save")
check(config.parse_arguments("bad\0argument") == nil, "null byte refuses save")
local many = {}
for index = 1, 256 do many[index] = "x" end
check(#assert(config.parse_arguments(table.concat(many, " "))) == 256, "argument count accepts boundary")
table.insert(many, "x")
check(config.parse_arguments(table.concat(many, " ")) == nil, "argument count refuses overflow")

-- The same renderer used by the host preserves canonical argv and never makes
-- an ordinary terminal prompt into an implicit provider message.
local executor, native = load("host_executor"), load("native_cli")
local ordinary_render = record("render", { command = "'/opt/My Tools/custom-cli'", arguments = copy(argv), prompt = "not an implicit ordinary-terminal message" })
local render_before = copy(ordinary_render)
local PWD_EXPANSION_TEXT = [==["$(printf %s "$PWD" | od -An -v -to1 | tr -s ' \n' '\n\n' | sed '/^$/d;s/^/\\/' | tr -d '\n')"]==]
local rendered = assert(executor.render(ordinary_render, "/bin/bash", "linux"))
-- POSIX lines carry one provider command-name word; the rest is the exact argv.
local function argv_of(line, provider)
	-- The folder word is a shell expansion that holds quotes of its own; it is checked separately and parsed here as a token.
	local at, finish = line:find(PWD_EXPANSION_TEXT, 1, true)
	if at ~= nil then line = line:sub(1, at - 1) .. "@PWD@" .. line:sub(finish + 1) end
	local words = assert(config.parse_arguments(line))
	check(words[1] == "SPAWN_PROVIDER=" .. provider, "POSIX launch line begins with its provider command name")
	table.remove(words, 1)
	return words
end
local rendered_words = argv_of(rendered, "custom")
local expected_words = { "/opt/My Tools/custom-cli" }
for _, value in ipairs(argv) do table.insert(expected_words, value) end
same(rendered_words, expected_words, "host POSIX rendering preserves empty, quoted, newline and Unicode argv")
same(ordinary_render, render_before, "host rendering does not mutate the approved record")
-- SKILLS-208: an OS-user launch takes the owner's manual road: `sudo -i -u <user>`, then cd, then exec. sudo -i
-- escapes every byte except letters, digits, `_`, `-` and `$` (and leaves `$` live), so the approved program and
-- arguments travel as ONE word of octal-encoded shell text that a constant /bin/sh script decodes and evals.
local LOGIN_SCRIPT = [==[eval "$(printf "${1}")"]==]
local LOGIN_SCRIPT_PWD = [==[d=$(printf "${1}x"); [ "${d}" != x ] || exit 1; cd -- "${d%x}" || exit 1; eval "$(printf "${2}")"]==]
-- The pane's folder is octal-encoded by the typing shell itself, before sudo sees it.
local PWD_EXPANSION = PWD_EXPANSION_TEXT
local function sq(word) return "'" .. word:gsub("'", "'\\''") .. "'" end
local function octal(text) return (text:gsub("[\\$%%\n]", function(c) return string.format("\\%03o", c:byte()) end)) end
-- The decoder the login script performs (printf's octal escapes), reimplemented to prove the round trip.
local function decode(word) return (word:gsub("\\(%d%d%d)", function(d) return string.char(tonumber(d, 8)) end)) end
local function with_login(prefix, rest)
	local out = {}
	for _, v in ipairs(prefix) do table.insert(out, v) end
	local quoted = {}
	for _, v in ipairs(rest) do table.insert(quoted, sq(v)) end
	for _, v in ipairs({ "/bin/sh", "-c", LOGIN_SCRIPT_PWD, "spawn-login", "@PWD@", octal("exec " .. table.concat(quoted, " ")) }) do table.insert(out, v) end
	return out
end
local approved_prompt = "  Exact approved prompt.\nQuotes: ' \" $HOME `literal`  "
local native_record = record("native-render", { provider = "omp", backend = "native-agent", command = "omp", arguments = { "--profile", "work account" }, prompt = "saved greeting", user = "account" })
rendered = assert(executor.render(native_record, "/bin/zsh", "macos", approved_prompt))
same(argv_of(rendered, "omp"), with_login({ "sudo", "-i", "-u", "account", "--" }, { "omp", "--profile", "work account", approved_prompt }), "ordinary OMP explicit prompt override remains one exact argv after approved arguments")
check(native_record.prompt == "saved greeting" and #native_record.arguments == 2, "ordinary prompt override does not mutate persisted argv")
native_record.user = ""
same(argv_of(assert(executor.render(native_record, "/bin/bash", "linux")), "omp"), { "omp", "--profile", "work account", "saved greeting" }, "ordinary native launch uses its approved stored prompt")
local wrapped = record("wrapped", { command = "sudo -u explicit -- ordinary-cli", user = "explicit", arguments = { "one" } })
same(argv_of(assert(executor.render(wrapped, "/bin/bash", "linux")), "custom"), with_login({ "sudo", "-i", "-u", "explicit", "--" }, { "ordinary-cli", "one" }), "explicit sudo wrapper is preserved rather than nested, and enters the account's login shell")
local hostile = record("hostile", { command = "sudo -n -H -u seat -- /usr/bin/claude", user = "seat", arguments = { "--flag", "; touch /tmp/pwned $(id) `id`", "it's" } })
same(argv_of(assert(executor.render(hostile, "/bin/bash", "linux")), "custom"), with_login({ "sudo", "-i", "-n", "-H", "-u", "seat", "--" }, { "/usr/bin/claude", "--flag", "; touch /tmp/pwned $(id) `id`", "it's" }), "the real literal sudo shape keeps -n and every argument exact inside the login wrapper")
local already = record("already", { command = "sudo -n -i -u seat -- claude", user = "seat" })
same(argv_of(assert(executor.render(already, "/bin/bash", "linux")), "custom"), { "sudo", "-n", "-i", "-u", "seat", "--", "claude" }, "an explicit sudo -i is already a login shell and is not wrapped again")
check(LOGIN_SCRIPT:find("getent", 1, true) == nil and LOGIN_SCRIPT_PWD:find("getent", 1, true) == nil and LOGIN_SCRIPT:find("PATH", 1, true) == nil, "the login shell comes from sudo -i itself: no shell discovery and no forced PATH remain in the wrapper")
-- A record that selects its account only through literal sudo arguments (every record of a guided result) is wrapped too.
local selector_only = record("selector-only", { command = "sudo", arguments = { "-n", "-H", "-u", "user-a", "--", "/usr/bin/claude", "--flag" } })
same(argv_of(assert(executor.render(selector_only, "/bin/bash", "linux")), "custom"), with_login({ "sudo", "-i", "-n", "-H", "-u", "user-a", "--" }, { "/usr/bin/claude", "--flag" }), "a record without a user field but with literal sudo selectors enters the login shell on ordinary launch")
do
	-- Every record of the anonymised guided result selects its account by literal sudo arguments only.
	local fixture = assert(runtime.json.decode(runtime.fs.read(root .. "/tests/setup_result_fixture.json")))
	check(#fixture.agents == 12, "the guided-result fixture has twelve records")
	for _, agent in ipairs(fixture.agents) do
		local source = table.clone(agent)
		if source.startup_prompt ~= nil then source.prompt = source.startup_prompt; source.startup_prompt = nil end
		local line = assert(executor.render(source, "/bin/bash", "linux"), "fixture record renders: " .. tostring(agent.id))
		local at, finish = line:find(PWD_EXPANSION_TEXT, 1, true)
		if at ~= nil then line = line:sub(1, at - 1) .. "@PWD@" .. line:sub(finish + 1) end
		local words = assert(config.parse_arguments(line))
		table.remove(words, 1)
		local at = table.find(words, "--")
		check(words[1] == "sudo" and words[2] == "-i" and words[3] == "-n" and words[at + 1] == "/bin/sh" and words[at + 2] == "-c" and words[at + 4] == "spawn-login" and words[at + 5] == "@PWD@",
			"ordinary launch of " .. agent.id .. " enters the login shell without a configured user field")
		check(decode(words[at + 6]):find("exec '" .. source.arguments[table.find(source.arguments, "--") + 1] .. "'", 1, true) == 1, "the approved program is carried exactly for " .. agent.id)
	end
end
-- Exact argv shape of a cross-account launch (pinned literally), hostile data, and the same-account path.
do
	local simple = record("simple", { command = "claude", user = "seat", arguments = { "--flag" } })
	same(argv_of(assert(executor.render(simple, "/bin/bash", "linux")), "custom"),
		{ "sudo", "-i", "-u", "seat", "--", "/bin/sh", "-c", 'd=$(printf "${1}x"); [ "${d}" != x ] || exit 1; cd -- "${d%x}" || exit 1; eval "$(printf "${2}")"', "spawn-login", "@PWD@", "exec 'claude' '--flag'" },
		"a cross-account launch is `sudo -i -u <user> -- /bin/sh -c <script> spawn-login <encoded pane folder> <text>`, with no -H and no forced PATH")
	local line = assert(executor.render(simple, "/bin/bash", "linux"))
	check(line:find(" " .. PWD_EXPANSION .. " ", 1, true) ~= nil, "the folder word is the typing shell's own octal encoding of $PWD, computed before sudo sees it")
	check(PWD_EXPANSION:find("od -An -v -to1", 1, true) ~= nil and (line:gsub(PWD_EXPANSION_TEXT:gsub("%p", "%%%0"), "")):find("$PWD", 1, true) == nil, "the raw $PWD is never handed to sudo -i, whose login shell would expand a dollar in a folder name")
	local nasty = { "; touch /tmp/pwned $(id) `id` ${HOME} $HOME", "it's", "two\nlines % \\ \\n \"q\"", "$", "x" }
	local hostile2 = record("hostile2", { command = "claude", user = "seat", arguments = nasty })
	local words = argv_of(assert(executor.render(hostile2, "/bin/bash", "linux")), "custom")
	local encoded = words[#words]
	check(encoded:find("[$\n%%]") == nil, "the encoded word carries no live dollar, no newline and no percent for sudo -i or printf to act on")
	check(encoded:gsub("\\%d%d%d", ""):find("\\", 1, true) == nil, "every backslash in the encoded word starts an octal escape")
	local expected = { "exec 'claude'" }
	for _, v in ipairs(nasty) do table.insert(expected, sq(v)) end
	same(decode(encoded), table.concat(expected, " "), "the encoded word decodes to exactly the single-quoted approved argv, so a hostile argument stays data")
	local own = record("own", { command = "claude", arguments = { "--flag" } })
	same(argv_of(assert(executor.render(own, "/bin/bash", "linux")), "custom"), { "claude", "--flag" }, "a launch with no other account never goes through sudo")
end
-- An executable literally named like an option would be read by exec as one.
for _, bad in ipairs({
	record("dash-direct", { command = "-a", user = "seat" }),
	record("dash-literal", { command = "sudo", arguments = { "-n", "-H", "-u", "seat", "--", "-a", "x" }, user = "seat" }),
	record("dash-unconfigured", { command = "sudo", arguments = { "-n", "-H", "-u", "seat", "--", "-a", "x" } }),
}) do
	check(select(2, config.validate_record(bad)) ~= nil, "a record whose program name starts with - is refused at validation: " .. bad.id)
end
-- The leading-dash check reads sudo only up to sudo's own target, with the same parser launch uses.
for _, good in ipairs({
	record("printf-sep-args", { command = "sudo -n -u seat /usr/bin/printf", arguments = { "--", "-x" }, user = "seat" }),
	record("printf-sep-literal", { command = "sudo -n -u seat -- /usr/bin/printf", arguments = { "--", "-x" }, user = "seat" }),
	record("printf-sep-unconfigured", { command = "sudo -n -u seat /usr/bin/printf", arguments = { "--", "-x" } }),
}) do
	local valid, why = config.validate_record(good)
	check(valid ~= nil, "a valid record whose target program has its own -- is accepted: " .. good.id .. " " .. tostring(why))
end
check(select(2, config.validate_record(record("sudo-dash-target", { command = "sudo -n -u seat -- -a", user = "seat" }))) ~= nil, "a target after sudo's own -- that starts with - is refused")
-- `sudo -n -u seat -a`: -a is a sudo option SPAWN does not know. Validation leaves it to launch, as before; launch
-- refuses it for a configured user and keeps the argv unchanged without one (same parser, so they cannot disagree).
local unknown_option = record("sudo-unknown-option", { command = "sudo -n -u seat -a", user = "seat" })
check(config.parse_sudo ~= nil and select(4, config.parse_sudo({ "-n", "-u", "seat", "-a" })) ~= nil, "the shared parser reports sudo's unknown option")
local resolved_unknown = { record = unknown_option, executable = "sudo", arguments = { "-n", "-u", "seat", "-a" } }
check(not load("launch_resolution").select_user(resolved_unknown, "posix", true), "launch refuses a configured user's unknown sudo option")
local dash_guard = load("launch_resolution")
for _, guarded in ipairs({ { executable = "sudo", arguments = { "-n", "-u", "seat", "--", "-a" }, user = "seat" }, { executable = "-a", arguments = {}, user = "seat" } }) do
	local resolved = { record = { backend = "local-terminal", user = guarded.user }, executable = guarded.executable, arguments = table.clone(guarded.arguments) }
	local ok = dash_guard.select_user(resolved, "posix", true)
	check(not ok, "the wrapper itself refuses a program name starting with - " .. guarded.executable)
end
local odd_sudo = record("odd-sudo", { command = "sudo", arguments = { "-g", "group", "--", "/usr/bin/claude" } })
same(argv_of(assert(executor.render(odd_sudo, "/bin/bash", "linux")), "custom"), { "sudo", "-g", "group", "--", "/usr/bin/claude" }, "an unreviewed sudo form without a configured user keeps its argv unchanged")
local shelled = record("shelled", { command = "sudo -n -H -u seat -- /bin/bash", user = "seat", arguments = { "-c", "x" } })
same(argv_of(assert(executor.render(shelled, "/bin/bash", "linux")), "custom"), { "sudo", "-n", "-H", "-u", "seat", "--", "/bin/bash", "-c", "x" }, "an explicit shell target is not wrapped in a second shell")

wrapped.user = "saved-user"
check(executor.render(wrapped, "/bin/bash", "linux") == nil, "explicit sudo wrapper cannot override the exact configured account identity")
local remote_record = record("remote-render", { backend = "ssh-command", host = "example.test", user = "remote-user", key_path = "/keys/a key", cwd = "~/project 'quoted'", arguments = { "", "two words", "$HOME" } })
local remote_words = argv_of(assert(executor.render(remote_record, "/bin/bash", "linux")), "custom")
check(not remote_words[#remote_words]:find("SPAWN_PROVIDER", 1, true), "provider command name stays on the local outer line, never in the remote command")
local tricky = { "two words", "it's", 'say "hi"', "$HOME", "", "if", "done", "a=b", "plain-word_1.0,/x:y@z+%", "{", "!" }
local tricky_line = assert(executor.render(record("tricky", { provider = "Kimi Code!", command = "ordinary-cli", arguments = copy(tricky) }), "/bin/bash", "linux"))
local tricky_expected = { "ordinary-cli" }
for _, value in ipairs(tricky) do table.insert(tricky_expected, value) end
same(argv_of(tricky_line, "kimicode"), tricky_expected, "render/parse round trip preserves spaces, quotes, $, empty, reserved and simple words")
check(tricky_line:find(" if ", 1, true) == nil and tricky_line:find(" 'if' ", 1, true) ~= nil, "reserved words stay quoted")
same(argv_of(assert(executor.render(record("assign", { command = "FOO=bar", arguments = { "x" } }), "/bin/bash", "linux")), "custom"), { "FOO=bar", "x" }, "a command word with = is never an assignment")
same({ remote_words[1], remote_words[2], remote_words[3], remote_words[4], remote_words[5], remote_words[6] }, { "ssh", "-t", "-i", "/keys/a key", "--", "remote-user@example.test" }, "host SSH wrapper retains destination and key argument boundaries")
check(executor.render(ordinary_render, "/bin/fish", "linux") == nil, "unsupported host shell refuses invocation")
check(executor.render(native_record, "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe", "windows") == nil, "unverified Windows native OMP launch refuses before prompt submission")
local windows_record = record("windows-render", { command = "C:\\Program Files\\Vendor\\tool.cmd", arguments = { "", "two words", "trailing\\", 'a"b', "%NAME%", "!literal!" } })
local windows_render = assert(executor.render(windows_record, "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe", "windows"))
check(windows_render:find("C:\\Program Files\\Vendor\\tool.cmd", 1, true) ~= nil, "Windows executable path is literal rather than POSIX backslash parsing")
check(windows_render:find("SPAWN_PROVIDER", 1, true) == nil, "PowerShell launch lines never carry the POSIX provider command name")
local spawn_spec = { program = "/bin/bash", args = { "-l", "-c", "exit 125 # SPAWN:known" }, cwd = "/tmp", env = { TERN_EXE = "/owned/tern", TERN_PANE_SOCKET = "/owned/daemon.sock", TERN_WINDOW_KEY = "", TERN_PANE = "17" } }
local routed = assert(native.from_spawn(spawn_spec))
same(routed, { executable = "/owned/tern", socket = "/owned/daemon.sock", window = "", pane = 17 }, "fresh native routing uses only the exact host-issued spawn identities")
for _, change in ipairs({
	{ "TERN_EXE", "tern" }, { "TERN_PANE_SOCKET", "relative.sock" }, { "TERN_PANE", "0" },
	{ "TERN_PANE", "1.5" }, { "TERN_WINDOW_KEY", "bad\nwindow" }, { "TERN_EXE", "/owned/tern\nother" },
}) do
	local invalid_spec = copy(spawn_spec)
	invalid_spec.env[change[1]] = change[2]
	check(native.from_spawn(invalid_spec) == nil, "invalid fresh route is refused: " .. change[1] .. " " .. change[2])
end
check(native.from_spawn({ env = {} }) == nil, "missing native routing cannot borrow the VM's inherited pane")
local windows_spawn = copy(spawn_spec)
windows_spawn.env.TERN_EXE, windows_spawn.env.TERN_PANE_SOCKET = "C:\\Tern\\tern.com", "\\\\.\\pipe\\owned-tern"
check(native.from_spawn(windows_spawn) ~= nil, "fresh Windows console executable and named-pipe routing are accepted without PATH discovery")

local ticket = "exit 125 # SPAWN:exact-ticket"
for _, args in ipairs({ { "-c", ticket }, { "-l", "-c", ticket }, { "-NoLogo", "-Command", ticket } }) do
	check(executor.ticket_argument({ args = args }) == ticket, "ticket matching accepts native shell command shapes without a fixed arity")
end
for _, args in ipairs({ { "-c", ticket .. " extra" , ticket }, { ticket }, { "-c", "echo " .. ticket }, { "-c", ticket, "extra" } }) do
	check(executor.ticket_argument({ args = args }) == nil, "ticket matching refuses unrelated or ambiguous command arguments")
end
check(executor.render(record("controls", { arguments = { "control\3key" } }), "/bin/bash", "linux") == nil, "literal terminal control keys are refused before pane input")

-- Effect-boundary fixtures exercise the actual executor with deterministic
-- native observations and Authority persistence. They are not runtime evidence.
local executor_source = runtime.fs.read(root .. "/host_executor.luau")
local function execution_fixture(saved_job, options)
	options = options or {}
	local binding = { session_key = "host-A/session-4", authority_id = "authority-A", host_key = "host-A", native_session = 4 }
	local job = copy(saved_job or {
		id = "attempt-1", attempt_id = "attempt-1", native_session = 4, session_key = binding.session_key,
		ticket = ticket, stage = "admitted", pane_reused = false, admitted_at = os.time(),
		provider = "custom", account_label = "effect", backend = "local-terminal", placement = "tab", cwd = "~",
	})
	local approved = record("effect", { arguments = { "--exact", "two words" } })
	local fixture = { job = job, hooks = {}, timers = {}, writes = {}, probes = 0, claims = 0, changes = {}, active = options.active == true }
	local fake = { runtime = { os = "linux" }, json = runtime.json }
	fake.on = function(name, fn) fixture.hooks[name] = fn end
	fake.timer = function(ms, fn) table.insert(fixture.timers, { ms = ms, fn = fn }); return {} end
	local function response(value, callback)
		fixture.probes += 1
		callback({ status = 0, stdout = runtime.json.encode(value), stderr = "", timed_out = false }, nil)
	end
	local adapter = {
		from_spawn = native.from_spawn,
		epoch = function() return if options.other_epoch then "daemon-2" else "daemon-1" end,
		process_identity = function(pid) return "provider:" .. tostring(pid) end,
		inspect = function(window, opts, callback)
			check(window == "" and opts.route.socket == "/owned/daemon.sock", "execution observation uses its fresh bound native route")
			response({ sessions = { { id = if options.wrong_session then 5 else 4, tabs = { { id = 6, blocks = {
				{ id = 17, command = ticket, program = "/bin/bash", args = {}, live = true },
			} } } } } }, callback)
		end,
		wait_prompt = function(route, session, pane, _opts, callback)
			check(route.pane == 17 and session == 4 and pane == 17, "readiness never substitutes a Window SDK identity")
			response({ block = 17 }, callback)
		end,
		process = function(_route, _session, _pane, _opts, callback)
			response({ pane = 17, child = { pid = 10, name = "bash", argv = if options.name_only then {} else { "/bin/bash", "--rcfile", "/owned/kitty.bash" } }, foreground = { pid = if fixture.active then 20 else 10 } }, callback)
		end,
	}
	local authority = {}
	authority.execution_bindings = function() return { binding } end
	authority.ADMISSION_SECONDS = 30
	authority.execution_jobs = function() return { copy(job) } end
	authority.execution_record = function() if options.deny_record then return nil, "approval-revision-changed" end return copy(approved) end
	authority.execution_job = function(_binding, id) return if id == job.id then copy(job) else nil end
	authority.claim_execution = function(_binding, _id, info)
		fixture.claims += 1
		if options.deny_claim or job.stage ~= "admitted" then return nil, "claim-refused" end
		job.native, job.stage = copy(info), "claimed"
		return copy(job)
	end
	authority.update_execution = function(_binding, _id, expected, patch, observation)
		if expected ~= job.stage then return nil, "stage-race" end
		if patch.stage == "submission_intent" and options.deny_intent then return nil, "approval-revision-changed" end
		for name, value in pairs(patch) do job[name] = copy(value) end
		if observation ~= nil then job.observation = copy(observation) end
		return copy(job)
	end
	fake.pane = { write = function(pane, text)
		check(job.stage == "submission_intent" and job.command .. "\r" == text and pane == 17, "durable exact submission intent precedes every provider effect")
		table.insert(fixture.writes, text)
		if options.write_error then error("uncertain pane write") end
		fixture.active = true
		fixture.hooks.command_started({ pane = pane, line = job.command })
		if options.finish ~= nil then
			fixture.active = false
			fixture.hooks.command_finished({ pane = pane, line = job.command, status = options.finish })
		end
	end }
	local chunk = assert(loadstring(executor_source, "host-executor-effects"))
	setfenv(chunk, setmetatable({ tern = fake, require = function(name)
		if name == "./config" then return config end
		if name == "./native_cli" then return adapter end
		if name == "./launch_resolution" then return load("launch_resolution") end
		if name == "./backend" then return load("backend") end
		error("Unexpected executor dependency: " .. name)
	end }, { __index = environment }))
	local subject = chunk()
	if options.slow_store then
		for name, operation in pairs(authority) do
			if type(operation) == "function" then
				authority[name] = function(...)
					if fixture.filter_active then error("Native 50 ms filter deadline exceeded by storage") end
					return operation(...)
				end
			end
		end
	end
	subject.install(authority, function(_binding, err) table.insert(fixture.changes, err or "changed") end)
	fixture.drain = function()
		local turns = 0
		while true do
			local index = nil
			for position, pending in ipairs(fixture.timers) do if pending.ms <= 50 then index = position; break end end
			if index == nil then return end
			turns += 1
			assert(turns <= 32, "Executor startup callbacks must be bounded")
			table.remove(fixture.timers, index).fn()
		end
	end
	fixture.spawn = function()
		local spec = copy(spawn_spec)
		spec.args = { "-l", "-c", ticket }
		fixture.filter_active = true
		local result = fixture.hooks.spawn(spec)
		fixture.filter_active = false
		return result, spec
	end
	return fixture
end
local successful = execution_fixture()
successful.drain()
local expiry = nil
for _, pending in ipairs(successful.timers) do if pending.ms > 50 then expiry = pending end end
check(expiry ~= nil and expiry.ms >= 30000 and expiry.ms <= 31000, "a prepared ticket schedules its own expiry one second after the admission deadline")
local changes_before = #successful.changes
expiry.fn()
check(#successful.changes == changes_before + 1, "the expiry timer runs the reload path without any other refresh")
local filtered = successful.spawn()
check(filtered ~= nil and #filtered.args == 0 and filtered.program == "/bin/bash", "host filter preserves the actual shell and clears only its command arguments")
check(successful.spawn() == nil, "reentered ticket cannot allocate another execution")
successful.drain()
check(#successful.writes == 1 and successful.job.stage == "running" and successful.job.process_identity == "provider:20", "host submission occurs once and genuine start captures provider identity")
local active_saved = copy(successful.job)
successful.hooks.command_finished({ pane = 17, line = successful.job.command, status = 23 })
check(successful.job.stage == "completed" and successful.job.observation.phase == "Failed" and successful.job.observation.exit_status == 23, "actual nonzero host completion records failure")
successful.hooks.pane_exited({ pane = 17, status = 0 })
check(successful.job.stage == "completed" and successful.job.observation.exit_status == 23, "later retained-shell exit cannot erase provider completion")
successful.hooks.command_started({ pane = 17, line = "unrelated user command" })
check(successful.job.pane_reused and successful.job.stage == "completed", "pane reuse survives even after completion without resurrecting the provider")
local immediate_finish = execution_fixture(nil, { finish = 0 })
immediate_finish.drain(); immediate_finish.spawn(); immediate_finish.drain()
check(#immediate_finish.writes == 1 and immediate_finish.job.stage == "completed", "completion racing the post-write submitted update wins")
local name_only = execution_fixture(nil, { name_only = true, finish = 23 })
name_only.drain(); name_only.spawn(); name_only.drain()
check(#name_only.writes == 1 and name_only.job.stage == "completed" and name_only.job.observation.exit_status == 23, "native process name without argv permits the verified shell and preserves provider failure")
local refused_claim = execution_fixture(nil, { deny_claim = true })
refused_claim.drain()
refused_claim.spawn(); refused_claim.drain()
check(#refused_claim.writes == 0 and refused_claim.job.stage == "failed", "deferred claim refusal retains the shell without provider input")
local refused_intent = execution_fixture(nil, { deny_intent = true })
refused_intent.drain(); refused_intent.spawn(); refused_intent.drain()
check(#refused_intent.writes == 0 and refused_intent.job.stage == "failed", "approval fence refusal before durable intent blocks the provider effect")
local refused_record = execution_fixture(nil, { deny_record = true })
refused_record.drain(); refused_record.spawn(); refused_record.drain()
check(#refused_record.writes == 0 and refused_record.job.stage == "failed", "submission reads the approved record from current configuration and refuses when it changed")
local wrong_scope = execution_fixture(nil, { wrong_session = true })
wrong_scope.drain(); wrong_scope.spawn(); wrong_scope.drain()
check(#wrong_scope.writes == 0 and wrong_scope.job.stage == "failed", "native membership in another session is not an execution permission")
local reused_before_input = execution_fixture()
reused_before_input.drain(); reused_before_input.spawn()
reused_before_input.hooks.command_started({ pane = 17, line = "user command before submission" })
reused_before_input.drain()
check(#reused_before_input.writes == 0 and reused_before_input.job.stage == "failed" and reused_before_input.job.pane_reused, "a reused retained shell is refused before any provider input")
local uncertain_write = execution_fixture(nil, { write_error = true })
uncertain_write.drain(); uncertain_write.spawn(); uncertain_write.drain()
check(#uncertain_write.writes == 1 and uncertain_write.job.stage == "unknown", "an uncertain pane write remains blocking and is never repeated")
check(uncertain_write.spawn() == nil and #uncertain_write.writes == 1, "the old ticket cannot retry an uncertain submission")
local recovered_execution = execution_fixture(active_saved, { active = true })
recovered_execution.drain()
check(#recovered_execution.writes == 0 and recovered_execution.job.stage == "running", "same-epoch same-provider recovery only observes and never resends")
local different_epoch = execution_fixture(active_saved, { active = true, other_epoch = true })
different_epoch.drain()
different_epoch.hooks.command_started({ pane = 17, line = "command in a reused numeric pane alias" })
check(not different_epoch.job.pane_reused, "a stale daemon epoch cannot borrow a new pane's events")
recovered_execution.hooks.command_started({ pane = 17, line = recovered_execution.job.command })
recovered_execution.hooks.command_finished({ pane = 17, line = recovered_execution.job.command, status = 0 })
check(recovered_execution.job.pane_reused and recovered_execution.job.stage == "unknown", "a later identical manual command cannot supply the original provider's completion")
check(#different_epoch.writes == 0 and different_epoch.probes == 0 and different_epoch.job.stage == "unknown", "different daemon epoch refuses even an observational pane-identity guess")
check(different_epoch.job.observation.diagnostic == "Host restarted (daemon epoch changed): lost; execution will not be repeated" and different_epoch.job.observation.error_category == "host-unavailable", "a known different daemon epoch names the host restart")
local lost_completion = execution_fixture(active_saved)
lost_completion.drain()
check(#lost_completion.writes == 0 and lost_completion.job.stage == "unknown", "an idle retained shell after reload cannot invent successful provider completion")
local claimed_gap = copy(active_saved)
claimed_gap.stage, claimed_gap.epoch, claimed_gap.command, claimed_gap.process_identity = "claimed", nil, nil, nil
local recovered_gap = execution_fixture(claimed_gap)
recovered_gap.drain()
check(#recovered_gap.writes == 0 and recovered_gap.job.stage == "unknown", "claim-before-submission reload is observation-only rather than a deferred retry")
check(recovered_gap.job.observation.diagnostic == "The daemon epoch is different or unverifiable after reload; execution will not be repeated" and recovered_gap.job.observation.error_category == "host-unavailable", "an unrecorded epoch keeps the unverifiable message")
local slow_store = execution_fixture(nil, { slow_store = true })
slow_store.drain()
check(slow_store.spawn() ~= nil, "slow journal storage cannot trip the native spawn-filter deadline")
check(slow_store.spawn() == nil, "a pending deferred claim cannot be consumed twice")
slow_store.drain()
check(#slow_store.writes == 1 and slow_store.claims == 1 and slow_store.job.stage == "running", "deferred persistence admits exactly one provider invocation")

-- A pending window request is cleared automatically only by its own definitive refusal.
do
	local pending = { request_id = "window-1:22", op = "launch_record" }
	local refusal = { request_id = "window-1:22", observer_id = "window-1", ok = false, error = "disabled" }
	check(lifecycle.refused_pending(pending, refusal, "window-1"), "a matching ok=false reply clears its pending request")
	local admitted_reply = copy(refusal); admitted_reply.ok, admitted_reply.error = true, nil
	check(not lifecycle.refused_pending(pending, admitted_reply, "window-1"), "an admitted reply keeps manual transport review")
	check(not lifecycle.refused_pending(pending, nil, "window-1"), "a missing reply may still be in flight")
	local other_request = copy(refusal); other_request.request_id = "window-1:23"
	check(not lifecycle.refused_pending(pending, other_request, "window-1"), "a reply for another request never clears this one")
	check(not lifecycle.refused_pending(pending, refusal, "window-2"), "a reply for another observer never clears this one")
	check(not lifecycle.refused_pending({ op = "launch_record" }, refusal, "window-1") and not lifecycle.refused_pending("window-1:22", refusal, "window-1"), "a malformed pending journal is never cleared")
end

-- Real lifecycle mutations: no simulated launch results or wiring assertions.
local state = lifecycle.new()
local account = assert(config.validate_record(record("launch")))
local function reserve(target, item, scope, observer)
	local attempt, err = lifecycle.reserve(target, item, scope or "host-A/session-1", observer or "window-1")
	assert(attempt, tostring(err))
	return attempt
end
-- The host executor is the only observer; Launch advances the sequence itself.
local function observe(target, attempt, _sequence, observation)
	local ok, err = lifecycle.observe(target, attempt.id, observation)
	check(ok, "accept observation " .. observation.phase .. ": " .. tostring(err))
end
local function reject_observation(target, attempt, observer, sequence, observation, reason)
	local snapshot = copy(target)
	local ok, err = lifecycle.observe(target, attempt.id, observation)
	check(not ok and err == reason, "reject observation: " .. reason)
	same(target, snapshot, "rejected observation leaves all state unchanged: " .. reason)
end
local first = reserve(state, account)
check(first.phase == "Starting" and first.unresolved, "reservation is starting, not proof of execution")
-- Cold start: a second launch of the same record always gets its own attempt.
local cold = lifecycle.new()
local cold_a = reserve(cold, account, first.scope, "window-1")
local cold_b = reserve(cold, account, first.scope, "window-2")
check(cold_a.id ~= cold_b.id and cold_b.phase == "Starting" and cold.next_attempt == 3, "a second launch of the same record always gets its own attempt (cold start)")
observe(state, first, 1, { phase = "Running", pane = 42 })
observe(state, first, 2, { phase = "Waiting for input" })
check(first.error_category == nil and first.unresolved, "waiting input is not fabricated authentication failure")
observe(state, first, 3, { phase = "Unknown" })
check(first.unresolved, "close or disconnect keeps the attempt uncertain until host evidence settles it")
local steady = copy(state)
local steady_second = reserve(steady, account, first.scope, "window-2")
check(steady_second.id ~= first.id and #steady.attempts == 2, "a second launch of the same record always gets its own attempt (steady state)")
reject_observation(state, first, first.observer_id, 4, { phase = "Running", pane = 42, scope = "host-A/reused-session-alias" }, "scope-mismatch")
reject_observation(state, first, first.observer_id, 4, { phase = "Running", pane = 43 }, "pane-mismatch")
local recovered = assert(lifecycle.validate(copy(state)))
local recovered_first = recovered.attempts[1]
observe(recovered, recovered_first, 4, { phase = "Running", pane = 42, scope = first.scope })
check(recovered_first.phase == "Running" and recovered_first.unresolved, "same observer may reconnect with proven same pane membership")
local other_scope = reserve(recovered, account, "host-B/session-1", "window-1")
observe(recovered, other_scope, 1, { phase = "Running", pane = 42 })
check(other_scope.id ~= first.id, "same numeric pane alias on another host/session is independent")
observe(recovered, recovered_first, 5, { phase = "Exited", exit_status = 0 })
local batch = { recovered_first.id, recovered_first.id, { outcome = "Skipped", reason = "disabled" }, { outcome = "Blocked", reason = "review" } }
local counts = lifecycle.aggregate(recovered, batch)
check(counts.Exited == 1 and counts.total == 3 and counts.Skipped == 1 and counts.Blocked == 1, "batch deduplicates attempts and distinguishes admission outcomes")
observe(recovered, recovered_first, 6, { phase = "Failed", exit_status = 23, error_category = "command-exit", diagnostic = "late failure" })
counts = lifecycle.aggregate(recovered, batch)
check(counts.Exited == 0 and counts.Failed == 1, "late failure corrects the existing batch result")
observe(recovered, recovered_first, 7, { phase = "Unknown" })
check(recovered_first.phase == "Failed" and recovered_first.exit_status == 23 and recovered_first.diagnostic == "late failure", "failed retained shell cannot erase provider failure on close")
reject_observation(recovered, recovered_first, recovered_first.observer_id, 8, { phase = "Running", pane = 42 }, "illegal-transition")
reject_observation(recovered, recovered_first, recovered_first.observer_id, 8, { phase = "Exited", exit_status = 0 }, "illegal-transition")
local replacement = reserve(recovered, account, first.scope, "window-2")
observe(recovered, replacement, 1, { phase = "Running", pane = 42 })
check(replacement.id ~= recovered_first.id, "new observer may reuse a terminal alias only as a new attempt")
local immediate = reserve(recovered, record("immediate"))
observe(recovered, immediate, 1, { phase = "Exited", exit_status = 127, diagnostic = "command unavailable" })
check(immediate.phase == "Failed" and immediate.error_category == "command-exit" and not immediate.unresolved, "nonzero immediate exit is failure, not successful submission")
local ssh = reserve(recovered, record("ssh", { backend = "ssh-command", host = "example" }))
observe(recovered, ssh, 1, { phase = "Exited", exit_status = 255 })
check(ssh.phase == "Failed" and ssh.error_category == "command-exit", "SSH 255 alone does not invent connectivity or authentication evidence")

-- Delayed completion supersedes connectivity uncertainty, not actual exit evidence.
for _, category in ipairs({ "host-unavailable", "host-mismatch" }) do
	for _, status in ipairs({ 0, 23 }) do
		local delayed_state = lifecycle.new()
		local delayed = reserve(delayed_state, record("delayed"))
		observe(delayed_state, delayed, 1, { phase = "Running", pane = 73 })
		observe(delayed_state, delayed, 2, { phase = "Unknown", error_category = category, diagnostic = "membership unavailable" })
		check(delayed.unresolved and delayed.error_category == category, "disconnect retains uncertain reservation")
		observe(delayed_state, delayed, 3, { phase = if status == 0 then "Exited" else "Failed", exit_status = status })
		check(delayed.phase == (if status == 0 then "Exited" else "Failed") and delayed.exit_status == status and not delayed.unresolved, "delayed completion releases reservation with actual status")
		check(delayed.error_category == (if status == 0 then nil else "command-exit"), "terminal evidence supersedes stale connectivity category")
		check(delayed.diagnostic == nil, "terminal evidence discards stale connectivity diagnostic")
		observe(delayed_state, delayed, 4, { phase = "Unknown", error_category = category, diagnostic = "membership lost again" })
		check(delayed.phase == (if status == 0 then "Exited" else "Failed") and delayed.exit_status == status and delayed.diagnostic == nil, "later disconnect preserves verified terminal evidence without connectivity diagnostic")
		check(delayed.error_category == (if status == 0 then nil else "command-exit") and not delayed.unresolved, "later disconnect cannot replace terminal category or reacquire reservation")
	end
end
local metadata_state = lifecycle.new()
local metadata = reserve(metadata_state, record("terminal-metadata"))
observe(metadata_state, metadata, 1, { phase = "Unknown", error_category = "host-unavailable", diagnostic = "old connectivity" })
observe(metadata_state, metadata, 2, { phase = "Failed", exit_status = 23, error_category = "permission-denied", diagnostic = "verified permission failure" })
check(metadata.error_category == "permission-denied" and metadata.diagnostic == "verified permission failure", "explicit terminal metadata replaces connectivity evidence")
observe(metadata_state, metadata, 3, { phase = "Failed" })
check(metadata.error_category == "permission-denied" and metadata.diagnostic == "verified permission failure" and metadata.exit_status == 23, "repeated failure without evidence retains meaningful terminal metadata")
observe(metadata_state, metadata, 4, { phase = "Failed", exit_status = 24 })
check(metadata.error_category == "command-exit" and metadata.exit_status == 24 and metadata.diagnostic == "verified permission failure", "new nonzero exit defaults category while retaining terminal diagnostic")
observe(metadata_state, metadata, 5, { phase = "Unknown", error_category = "host-mismatch", diagnostic = "later connectivity" })
check(metadata.error_category == "command-exit" and metadata.exit_status == 24 and metadata.diagnostic == "verified permission failure", "later unknown cannot overwrite retained terminal metadata")

local parallel = record("parallel")
local parallel_a = reserve(recovered, parallel)
local parallel_b = reserve(recovered, parallel)
check(parallel_a.id ~= parallel_b.id, "a second launch of the same record always gets its own attempt")
observe(recovered, parallel_a, 1, { phase = "Running", pane = 90 })
reject_observation(recovered, parallel_b, parallel_b.observer_id, 1, { phase = "Running", pane = 90 }, "pane-already-bound")
observe(recovered, parallel_b, 1, { phase = "Running", pane = 91 })
check(lifecycle.settle(recovered, replacement.id, "Exited", "Pane closed"), "settlement releases a live attempt whose pane is gone")
check(replacement.phase == "Exited" and not replacement.unresolved and replacement.exit_status == nil and replacement.diagnostic == "Pane closed", "settlement does not invent an exit status")
reject_observation(recovered, replacement, replacement.observer_id, 2, { phase = "Running", pane = 42 }, "illegal-transition")
local settled_snapshot = copy(recovered)
local resettled, resettle_error = lifecycle.settle(recovered, replacement.id, "Exited", "Pane closed")
check(not resettled and resettle_error == "terminal-attempt", "settlement refuses an already terminal attempt")
same(recovered, settled_snapshot, "refused settlement leaves all state unchanged")
local next_id = recovered.next_attempt
local removed = lifecycle.clear_history(recovered)
check(removed == 4, "history clear removes only the four terminal attempts")
check(#recovered.attempts == 3 and recovered.attempts[1].id == other_scope.id and recovered.attempts[2].id == parallel_a.id and recovered.attempts[3].id == parallel_b.id, "clear preserves live attempts and original order")
check(recovered.next_attempt == next_id, "clear preserves ID continuity")
check(lifecycle.aggregate(recovered, { replacement.id }).missing == 1, "cleared result is missing, never successful")
local after_clear = reserve(recovered, account, first.scope, "window-2")
check(after_clear.id == "attempt-" .. tostring(next_id), "new reservation after clear never reuses old identity")
check(lifecycle.validate(recovered) == recovered, "mutated lifecycle remains a valid persisted value")
local unknown = reserve(recovered, record("unknown"))
observe(recovered, unknown, 1, { phase = "Unknown" })
check(lifecycle.clear_history(recovered) == 0 and unknown.unresolved, "clear cannot release unresolved unknown reservations")
check(lifecycle.reserve(recovered, record("disabled", { enabled = false }), first.scope, "window-1") == nil, "disabled account cannot reserve")
check(lifecycle.reserve(recovered, blocked, first.scope, "window-1") == nil, "review-required migration cannot reserve")
check(reserve(recovered, record("explicit-only")).phase == "Starting", "explicit reviewed records can launch independently")
local full_state = lifecycle.new()
for index = 1, 128 do reserve(full_state, record("capacity-" .. tostring(index))) end
local snapshot = copy(full_state)
local overflow, capacity = lifecycle.reserve(full_state, record("overflow"), first.scope, "window-1")
check(overflow == nil and capacity == "capacity", "full history refuses rather than evicting reservations")
same(full_state, snapshot, "capacity refusal preserves all history")
for _, invalid in ipairs({ { version = 99, next_attempt = 1, revision = 0, attempts = {} }, { version = 1, next_attempt = 1, revision = 0, attempts = { [2] = copy(first) } } }) do
	local preserved = copy(invalid)
	check(lifecycle.validate(invalid) == nil, "future or corrupt lifecycle refuses reset")
	same(invalid, preserved, "invalid persisted lifecycle stays untouched")
end

-- R3 grid: host evidence settles ordinary and setup attempts automatically.
local PANE_CLOSED, HOST_RESTARTED = "Pane closed", "Host restarted"
local READOPTED, NEVER_STARTED = "Re-adopted after host restart (Tern reran the agent command)", "Never started (ticket not claimed)"
local EVIDENCE = {
	present = { pane_present = true },
	absent = { pane_present = false },
	-- Host restart: Tern restores panes after the host loads, so nothing ends before grace.
	restart = { epoch_changed = true, pane_present = true, grace_used = true },
	restart_gone = { epoch_changed = true, pane_present = false, grace_used = true },
	restart_grace = { epoch_changed = true, pane_present = true },
	restart_gone_grace = { epoch_changed = true, pane_present = false },
	readopt = { epoch_changed = true, pane_present = true, readopt = true },
	ticket = { ticket_expired = true },
	none = {},
}
local SETTLED = {
	absent = { "Exited", PANE_CLOSED }, restart = { "Exited", HOST_RESTARTED },
	restart_gone = { "Exited", HOST_RESTARTED }, readopt = { "Running", READOPTED },
	ticket = { "Failed", NEVER_STARTED },
}
local function attempt_in(phase, purpose, bound)
	local target = lifecycle.new()
	local item = assert(config.validate_record(record("grid", if purpose == "setup" then { provider = "omp", backend = "native-agent", command = "omp" } else nil)))
	local attempt, err = lifecycle.reserve(target, item, "host-A/session-1", "host-executor", purpose)
	assert(attempt, tostring(err))
	if phase == "Starting" then
		if bound then observe(target, attempt, 1, { phase = "Starting", pane = 50 }) end
	else
		observe(target, attempt, 1, { phase = "Running", pane = 50 })
		if phase == "Waiting for input" or phase == "Unknown" then observe(target, attempt, 2, { phase = phase }) end
		if phase == "Exited" then observe(target, attempt, 2, { phase = "Exited", exit_status = 0 }) end
		if phase == "Failed" then observe(target, attempt, 2, { phase = "Failed", exit_status = 1 }) end
	end
	return target, attempt
end
local function expect_cell(label, phase, purpose, bound, evidence_name, expected)
	local target, attempt = attempt_in(phase, purpose, bound)
	local before = copy(target)
	local result, diagnostic = lifecycle.classify(attempt, EVIDENCE[evidence_name])
	same(target, before, label .. ": classify is pure")
	if expected == nil then
		check(result == nil and diagnostic == nil, label .. ": unchanged")
		return
	end
	check(result == expected[1] and diagnostic == expected[2], label .. ": classified " .. tostring(expected[1]) .. ", got " .. tostring(result) .. " / " .. tostring(diagnostic))
	local ok, err = lifecycle.settle(target, attempt.id, result, diagnostic)
	check(ok, label .. ": settles: " .. tostring(err))
	check(attempt.phase == result and attempt.diagnostic == diagnostic and attempt.exit_status == nil, label .. ": records phase and diagnostic")
	check(lifecycle.validate(target) == target, label .. ": settled lifecycle stays a valid persisted value")
	if result == "Running" then
		check(attempt.unresolved and attempt.pane == 50, label .. ": re-adopted attempt stays live on its pane")
	else
		check(not attempt.unresolved and lifecycle.clear_history(copy(target)) == 1, label .. ": settled attempt moves to history")
	end
end
for _, purpose in ipairs({ "launch", "setup" }) do
	for _, phase in ipairs({ "Starting", "Running", "Waiting for input" }) do
		for _, name in ipairs({ "present", "absent", "restart", "restart_gone", "restart_grace", "restart_gone_grace", "readopt", "none" }) do
			expect_cell(purpose .. " " .. phase .. " / " .. name, phase, purpose, true, name, SETTLED[name])
		end
	end
	expect_cell(purpose .. " unclaimed Starting / ticket", "Starting", purpose, false, "ticket", SETTLED.ticket)
	expect_cell(purpose .. " unclaimed Starting / no observer", "Starting", purpose, false, "none", nil)
	-- Legacy unresolved Unknown from stores written before automatic settlement.
	for _, name in ipairs({ "absent", "restart", "restart_gone", "restart_grace", "restart_gone_grace", "readopt", "ticket", "none" }) do
		expect_cell(purpose .. " legacy Unknown / " .. name, "Unknown", purpose, true, name, SETTLED[name])
	end
	expect_cell(purpose .. " legacy Unknown / present", "Unknown", purpose, true, "present", { "Running", nil })
	for _, phase in ipairs({ "Exited", "Failed" }) do
		for name in pairs(EVIDENCE) do expect_cell(purpose .. " " .. phase .. " / " .. name, phase, purpose, true, name, nil) end
	end
end
for _, phase in ipairs({ "Starting", "Running", "Waiting for input", "Unknown", "Exited" }) do
	for name in pairs(EVIDENCE) do expect_cell("managed " .. phase .. " / " .. name, phase, "managed", true, name, nil) end
end

-- settle refuses managed and terminal attempts, and anything that is not a settlement.
for _, case in ipairs({
	{ "Running", "managed", "Exited", "managed-attempt" }, { "Unknown", "managed", "Exited", "managed-attempt" },
	{ "Starting", "managed", "Failed", "managed-attempt" }, { "Exited", "launch", "Failed", "terminal-attempt" },
	{ "Failed", "launch", "Exited", "terminal-attempt" }, { "Running", "launch", "Unknown", "invalid-phase" },
}) do
	local target, attempt = attempt_in(case[1], case[2], true)
	local before = copy(target)
	local ok, err = lifecycle.settle(target, attempt.id, case[3], "Pane closed")
	check(not ok and err == case[4], "settle refuses " .. case[2] .. " " .. case[1] .. " -> " .. case[3] .. ": " .. tostring(err))
	same(target, before, "refused settlement leaves " .. case[2] .. " " .. case[1] .. " unchanged")
end
do
	local target, attempt = attempt_in("Starting", "launch", false)
	local before = copy(target)
	local ok, err = lifecycle.settle(target, attempt.id, "Running", nil)
	check(not ok and err == "unbound-live-attempt", "settlement never makes an unclaimed attempt live")
	same(target, before, "refused unbound settlement leaves state unchanged")
	check(select(2, lifecycle.settle(target, "attempt-99", "Exited", PANE_CLOSED)) == "missing-attempt", "settlement of a missing attempt is refused")
end
-- A legacy Unknown a user already released is history: never revived, still endable.
do
	local legacy_store = assert(lifecycle.validate({ version = 1, next_attempt = 2, revision = 3, attempts = {
		{ id = "attempt-1", record_id = "grid", scope = "host-A/session-1", observer_id = "host-executor", sequence = 2, mode = "Terminal", phase = "Unknown", unresolved = false, pane = 50 },
	} }))
	local released = legacy_store.attempts[1]
	check(lifecycle.classify(released, EVIDENCE.present) == nil and lifecycle.classify(released, EVIDENCE.readopt) == nil, "released legacy Unknown is never revived")
	local result, diagnostic = lifecycle.classify(released, EVIDENCE.absent)
	check(result == "Exited" and diagnostic == PANE_CLOSED and lifecycle.settle(legacy_store, released.id, result, diagnostic), "released legacy Unknown settles to Exited when its pane is gone")
	check(released.phase == "Exited" and not released.unresolved and lifecycle.validate(legacy_store) == legacy_store, "settled legacy store remains valid")
end

-- Retired duplicate_policy is stripped at every restore/import boundary, never rejected.
do
	local stored = record("legacy-skip"); stored.duplicate_policy = "skip"
	local legacy_saved = { schema = 2, hosts = { ["host-A"] = { schema = 2, agents = { stored } } } }
	local legacy_before = copy(legacy_saved)
	local restored = assert(config.migrate(legacy_saved, "host-A"))
	check(restored.records[1].duplicate_policy == nil and restored.store.hosts["host-A"].agents[1].duplicate_policy == nil, "restore strips a stored duplicate_policy")
	check(restored.changed, "restore that strips duplicate_policy is persisted")
	same(legacy_saved, legacy_before, "stripping does not mutate the original before durable commit")
	check(not assert(config.migrate(restored.store, "host-A")).changed, "stripped store is idempotent")
	local relaunch_state = lifecycle.new()
	local stripped = restored.records[1]
	check(reserve(relaunch_state, stripped).id ~= reserve(relaunch_state, stripped).id, "a restored former skip record launches as many times as asked")
	for _, value in ipairs({ "allow", "skip", "bogus", false }) do
		local imported = record("import"); imported.duplicate_policy = value
		local canonical = config.validate_record(imported)
		check(canonical ~= nil and canonical.duplicate_policy == nil, "import strips duplicate_policy=" .. tostring(value))
	end
	local context={result_path="/data/quote' Ω/result.json",binding="immutable-binding",native_session=4,host_config_pane=10,window="window' quoted",config_dir="/private config/quote'"}
	local backend=load("backend")
	local skill=runtime.fs.read(root.."/skills/setup/SKILL.md",32000)
	local prompt = assert(backend.setup_prompt({}, "run-1", "host-A", "host-A/session-1",context,skill,"posix"))
	local helper=assert(prompt:match("submission command once:\n([^\n]+)"))
	local words=assert(config.parse_arguments(helper))
	local offset=#words-7
	same({words[offset+1],words[offset+2],words[offset+3],words[offset+5],words[offset+6],words[offset+7]},{"send","4/10","paste","--window",context.window,"--json"},"submission helper preserves exact native target/window through POSIX quoting")
	check(words[1]=="TERN_DAEMON_SOCKET=${TERN_PANE_SOCKET:?Native Tern daemon socket is missing}"
		and words[2]=="TERN_CONFIG_DIR="..context.config_dir and words[3]=="${TERN_EXE:?Native Tern executable is missing}","helper refuses missing native endpoint and never falls back to PATH/default daemon")
	local envelope=assert(config.decode_setup_json(words[offset+4]))
	check(envelope.path==context.result_path and envelope.binding==context.binding and envelope.setup_run_id=="run-1","shell-safe helper contains exact per-run path and binding")
	local withScript=copy(context);withScript.questions_script="/plugin dir/structuredquestions.sh"
	check(assert(backend.setup_prompt({},"run-1","host-A","host-A/session-1",withScript,skill,"posix")):find('"questions_script":"/plugin dir/structuredquestions.sh"',1,true)~=nil,"the helper context carries the shipped question script path")
	local powershell=assert(backend.setup_prompt({},"run-1","host-A","host-A/session-1",context,skill,"powershell"))
	check(powershell:find("$start.FileName=$env:TERN_EXE",1,true)~=nil and powershell:find("$start.EnvironmentVariables['TERN_DAEMON_SOCKET']=$env:TERN_PANE_SOCKET",1,true)~=nil
		and powershell:find("window'' quoted",1,true)~=nil and powershell:find("$start.Arguments=",1,true)~=nil,"PowerShell helper uses native executable/socket, literal shell quoting and the existing Windows argv serializer")
	check(backend.setup_prompt({},"run-1","host-A","host-A/session-1",context,skill,"cmd")==nil,"unqualified helper shell is refused rather than misquoted")
	local oversized=copy(context);oversized.result_path="/"..string.rep("x",4200)
	check(backend.setup_prompt({},"run-1","host-A","host-A/session-1",oversized,skill,"posix")==nil,"an undeliverable small envelope is refused before native admission")
	for _,raw in ipairs({
		'{"schema":2,"unknown":null}', '{"schema":2,"agents":[null]}',
		'{"schema":2} trailing', '{"schema":2} {"schema":2}',
		string.rep(" ",120001), '{"schema":2,"value":"\0"}',
	}) do check(config.decode_setup_json(raw)==nil,"raw setup JSON refuses dropped null, partial/trailing or over-bound data") end
	local quoted=assert(config.decode_setup_json('{"value":"literal null \\"quoted\\" \\\\ null"}'))
	check(quoted.value=='literal null "quoted" \\ null',"raw null guard preserves literal quoted text and escapes")
	local resolution=load("launch_resolution")
	for _,command in ipairs({"non-OMP --opaque '$VALUE'","sudo -u explicit -- custom","ssh existing-host custom","runas /user:existing custom"}) do
		local route=assert(resolution.setup_default(command,"/work","linux"))
		check(route.command==command and route.cwd=="/work","user-trusted native default stays opaque without blacklist or argv reinterpretation")
	end
	local missing,why=resolution.setup_default(" \t","/work","linux")
	check(missing==nil and why=="Set a default agent in Tern settings, then try setup again.","missing effective default produces exact settings guidance")
	check(resolution.setup_default("default","~","linux")==nil,"setup requires resolved host cwd rather than guessed home expansion")
	local windows_default=assert(resolution.setup_default("opaque default","C:/work","windows"))
	check(windows_default.shell=="powershell" and windows_default.command=="opaque default","Windows helper names PowerShell explicitly without inferring shell/provider from ComSpec")
	local setup_state=lifecycle.new()
	local bootstrap={id="setup-default",backend="setup-default",provider="Tern default"}
	local setup_attempt=assert(lifecycle.reserve(setup_state,bootstrap,"host-A/session-1","host-A/executor","setup"))
	check(setup_attempt.mode=="Setup default" and lifecycle.validate(setup_state)~=nil,"setup bootstrap has explicit lifecycle meaning without relabeling ordinary Native OMP")
	check(lifecycle.reserve(lifecycle.new(),bootstrap,"host-A/session-1","host-A/executor","launch")==nil,"setup bootstrap cannot be an ordinary launch record")
	check(config.validate_record(record("fake",{backend="setup-default"}))==nil,"setup-only backend cannot enter saved configuration")
end
-- Platform setup paths come from the native execution-host plugin, never a
-- conventional home or the connected desktop's LOCALAPPDATA. These are boundary
-- fixtures only; real helper Unicode/lifetime checks are in setup_route.py.
do
	local setupSource=runtime.fs.read(root.."/managed_setup.luau")
	local prerequisiteSource=runtime.fs.read(root.."/prereq.luau")
	for _,platform in ipairs({
		{os="linux",data="/srv/nondefault home Ω/plugin data",dir="/srv/tools 雪/SPAWN"},
		{os="macos",data="/Volumes/Work Ω/home/Library/Application Support/Tern/data",dir="/Volumes/Work Ω/tools/SPAWN"},
		{os="windows",data="D:\\Users\\Work Ω\\plugin data",dir="E:\\Tools 雪\\SPAWN"},
	}) do
		local calls={}
		local fake=setmetatable({
			runtime={os=platform.os},plugin={data=platform.data,dir=platform.dir},
			getenv=function()error("Setup path must not be guessed from environment")end,
			process={run=function(argv,_options,callback)
				table.insert(calls,copy(argv));callback({status=0,stdout="worker Ω 雪\r\n",stderr="",timed_out=false})
			end},
		},{__index=runtime})
		local chunk=assert(loadstring(setupSource,"managed_setup_platform"))
		setfenv(chunk,setmetatable({tern=fake,require=load},{__index=environment}))
		local managed=chunk()
		local currentFolder=platform.data.."/current folder Ω"
		local draft=managed.defaults(currentFolder)
		check(draft.root==platform.data.."/managed","setup uses exact native data root on "..platform.os)
		check(draft.cwd==currentFolder and draft.user=="","setup uses native current folder and same user on "..platform.os)
		check(managed.defaults("relative").cwd=="","unavailable native folder remains an explicit choice, never a guessed home")
		local existing=record("local-default")
		check(managed.from_record(existing,currentFolder).cwd==currentFolder,"ordinary records without a folder inherit the observed folder only in the setup draft")
		existing.cwd=currentFolder.."/chosen"
		check(managed.from_record(existing,platform.data).cwd==existing.cwd,"explicit saved working folder is never replaced by the default")
		draft.cwd="relative folder";draft.executable="worker"
		local refused
		managed.prepare(draft,{host_os=platform.os,host_shell=if platform.os=="windows" then "powershell" else "posix"},function(candidate,probe,why)
			check(candidate==nil and probe==nil,"relative working folder cannot reach a setup probe")
			refused=why
		end)
		check(refused and #calls==0,"relative working folder refuses before resource effects on "..platform.os)
		local prerequisites=assert(loadstring(prerequisiteSource,"prereq_platform"))
		setfenv(prerequisites,setmetatable({tern=fake,require=load},{__index=environment}))
		local observed
		prerequisites().identity("",function(value,why)check(why==nil,"identity fixture succeeds");observed=value end)
		check(observed=="worker Ω 雪" and #calls==1,"same-user identity retains Unicode without sudo on "..platform.os)
		if platform.os=="windows" then
			check(calls[1][#calls[1]]:find("OutputEncoding",1,true)~=nil,"Windows identity explicitly emits UTF-8")
		else same(calls[1],{"id","-un"},"POSIX identity uses exact argv without home expansion") end
	end
end
return "PASS " .. tostring(checks) .. " SPAWN behavior checks"

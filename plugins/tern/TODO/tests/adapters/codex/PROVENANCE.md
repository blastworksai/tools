# Codex adapter fixtures — provenance

- CLI: codex-cli 0.173.0 (`sudo -iu codexbwai codex --version`; `/usr/bin/codex` without a login shell is 0.169.0). Exe is the native musl binary `~/.local/lib/node_modules/@openai/codex/node_modules/@openai/codex-linux-x64/vendor/x86_64-unknown-linux-musl/bin/codex`, parent is sudo directly (no node process stays in the chain); comm `codex`.
- Captured: 4 Dec 2026, Linux VM dev-blastworks, seat codexbwai, model `gpt-6-luna`, effort low.
- Launch modes (python pty driver, not a Tern pane; chain driver -> sudo (root) -> sudo (root, new pty) -> codex (codexbwai)):
  1. `codex -m gpt-6-luna -c model_reasoning_effort=low -c features.hooks=false`: the TUI ran the core IN-PROCESS and held its own thread-writer flocks.
  2. `codex resume <id>` and 3. plain `codex` (the estate's launch forms): the TUI is a thin client of the codexbwai app-server daemon (pid 19724, parent systemd --user, outside the pane tree). The DAEMON holds every thread-writer flock and the rollout fds; the client holds none.
- Files:
  - `rollout-thread1-todo-and-skill.jsonl`: thread 01a23e64-86be…: session_meta (base_instructions and creator ids replaced), the todo prompt, the model's `exec` custom_tool_call searching ALL_TOOLS for "plan" -> `[]` (no update_plan tool exists in this session), the typed `$glitch-execute  <path>` user `input_text`, the `item_completed` UserMessage with `{type:"skill", name, path}` content, and the injected `<skill>` message (`provenance.type:"skills"`).
  - `rollout-thread2-after-new.jsonl`: the new thread after `/new`: new file, new session_meta id; the old rollout gets no boundary record.
  - `proc-locks-in-process.txt`: mode 1, after `/new` (+~1 min): flock lines for the agent pid, inode -> lock path, fd -> rollout path.
  - `state_5-threads-visibility.json`: the same thread ids queried with `?immutable=1` (0 rows: rows still in the WAL) vs `?mode=ro` (rows present).
  - `proc-locks-daemon.txt`: modes 2/3: all locks under the daemon pid, including those of exited clients.
- Dropped: AGENTS.md/developer messages, additional_tools, world_state, turn_context, token records, assistant messages, item_completed AgentMessage. Kept records re-serialised compact; only the named fields were replaced. User text is synthetic probe text.
- Not observed: any `update_plan` function_call (none on this estate: zero hits in all 4397 codexbwai rollouts searched; every cataloged model has `tool_mode: code_mode_only`).

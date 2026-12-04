# Kimi Code fixture provenance

- CLI: Kimi Code 2.7.3 (`kimi --version`), installed at `~/.local/lib/node_modules/@moonshot-ai/kimi-code/dist/main.mjs` of the run account.
- Captured: 4 Dec 2026, VM dev-blastworks (Linux), by probe helper B.
- Launch mode: interactive TUI in a Python pty (not a Tern pane): `python3 pty driver (claudekk) -> sudo (root) -> sudo -> kimi-code (run account)`, model `kimi-code/kimi-for-coding-highspeed`, cwd `/var/tmp/claudekk-todo-probes/kimi-<name>`.
- Run account: the human operator account that runs Kimi on the estate (Kimi seats run there via the `kimi-bwai` wrapper). Its name is replaced by `probeuser` in every path and file name here (`/home/<name>` -> `/home/probeuser`, `kimi-<name>` -> `kimi-probeuser`). No other byte is changed.
- Process identity: `/proc/<pid>/exe` = `/usr/bin/node`; `comm` = `kimi-code`; `cmdline` = `kimi-code` followed by NUL padding (Kimi rewrites its process title, so the original argv is gone).
- `locks/sessions/session_8be169a9-….lock`: copied while a turn was running (`sleep 25`). Kimi 2.7.3 removes the lock about 3 s after the session goes idle (`SESSION_LOCK_RELEASE_DELAY_MS = 3e3`), so an idle interactive Kimi has NO lock file. `startedAt` is the claim time (`Date.now()` at claim), not the process start.
- `locks/sessions/session_98e0187a-….lock`: a stale lock left by a dead pid (left on disk by an older crashed run), kept as a negative case.
- `proc-1633055-stat-field22.txt` + `host-btime.txt`: the live process start (clock ticks since boot) and boot time, for the `startedAt >= birth` check (birth = 1796342870940 ms; lock startedAt = 1796343012693 ms).
- `session_index.jsonl`: the two index lines for the probe sessions (maps `sessionId` -> `sessionDir`).
- `session_8be169a9-…/agents/main/wire.jsonl`: excerpt of the first session. Kept: `metadata`, `turn.prompt`, user `context.append_message`, `TodoList` `tool.call` and its `tool.result`, `tools.update_store` (key `todo`), `turn.ended`, `prompt.completed`. Dropped: `profile.bind` (system prompt), `changeNotifier.snapshot`, `plugin.session_start`, `llm.tools_snapshot`, thinking/content parts, usage and token-count records, the date-reminder injection, and the bash tool call of the `sleep 25` turn.
- `session_32b06c5d-…/agents/main/wire.jsonl`: the first three records of the new session that `/clear` created (session boundary = new session directory; nothing is written to the old wire).
- `state.json`: the first session's metadata as Kimi wrote it (Kimi itself redacts `lastPrompt`).
- Redaction grep hits: `"token"` in the two lock files is Kimi's ownership nonce `<pid>:<random uuid>`, not a credential.

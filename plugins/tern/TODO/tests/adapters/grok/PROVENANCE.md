# Grok fixture provenance

- CLI: Grok Build 1.0.97 [stable] (`grok --version`: `grok 1.0.97 (945b2101f8a1) [stable]`); v1.0.100 was offered but not installed.
- Captured: 4 Dec 2026, VM dev-blastworks (Linux), by probe helper B.
- Launch mode: interactive TUI in a Python pty (not a Tern pane): `python3 pty driver (claudekk) -> sudo (root) -> sudo -> grok (run account)`, `grok -m grok-4.7-build-fast`, cwd `/var/tmp/claudekk-todo-probes/grok-<name>`.
- Run account: the human operator account (Grok runs there on the estate). Its name is replaced by `probeuser` in every path and directory name (`/home/<name>` -> `/home/probeuser`, `grok-<name>` -> `grok-probeuser`, including the url-encoded session folder). No other byte is changed.
- Process identity: `/proc/<pid>/exe` = `/opt/agents/grok/.grok/downloads/grok-1.0.97-linux-x86_64` (versioned binary behind the `grok` symlink); `comm` = `grok`; `cmdline` = `grok -m grok-4.7-build-fast`.
- `active_sessions.one-session.json`: `~/.grok/active_sessions.json` right after start (re-typed from the captured `cat` output, same layout). `pid_start` equals `/proc/<pid>/stat` field 22 exactly (`proc-1677128-stat-field22.txt`).
- `active_sessions.after-clear.json`: after `/clear` there are TWO entries with the same pid and pid_start; the old session stays registered (Grok keeps it switchable via `/dashboard`). `opened_at` differs.
- `active_sessions.after-exit.json`: after SIGTERM to the grok pid both entries are removed (`[]`).
- `logs-unified.pid-excerpt.jsonl`: the `src:"grok-pager"` lines of `~/.grok/logs/unified.jsonl` for the probe pid (`session.create.done`, `prompt.acp_send.start`, `turn.complete`); each carries `pid` and the foreground `sid`. Other lines and other processes' lines dropped.
- `sessions/…/01a23e64-…/updates.jsonl`: excerpt. Kept: `user_message_chunk`, `todo_write` `tool_call` / `tool_call_update`, the `Todo` rawOutput updates, `plan` updates, `turn_completed`. Dropped: hook executions, thought and message chunks.
- `sessions/…/01a23e64-…/chat_history.jsonl`: only the two `<user_query>` user records (the todo request and the `/glitch-execute` skill expansion). Dropped: system prompt, user rules, skill list reminder, MCP reminder, assistant/reasoning/tool records.
- `sessions/…/01a23e66-…/updates.jsonl`: first three records of the session created by `/clear`.
- Not captured: `system_prompt.txt`, `tool_definitions.json`, `prompt_context.json`, `signals.json`, `usage.json`, `summary.json`, `events.jsonl`.
- The redaction grep is clean for this folder.

## CP6 F1 capture: mid-sentence /glitch-execute (tests/grok_midtext_test.py)

- CLI: Grok Build 1.0.100 (the run account's own `grok` launcher, `grok 1.0.100 (a43f92cc35ed) [stable]`), interactive TUI in a Python pty, run account einh, cwd `/var/tmp/claudekk-todo-probes-f-grok`, `-m grok-4.7-build-fast`, one model turn.
- Typed: `Please run /glitch-execute plans/cp6-harmless-probe.md now`.
- Finding: Grok writes a plain `user_message_chunk` (no `_meta.displayAsSkill`) and no skill-load record. The model then reads `/opt/glitch/.agents/skills/glitch-execute/SKILL.md` with read_file; Grok records it as `tool_call_update` `kind:"read"` `locations[].path`. The same kind of record shows the plan read (plan_touch).
- `sessions/%2Fvar%2Ftmp%2Fclaudekk-todo-probes-f-grok/01a240f6-0000-7000-8000-000000000b01/updates.jsonl`: 7 records kept (user chunk, skill read call + update, plan read call + update, `plan`, `turn_completed`). Session, prompt and tool-call ids replaced by synthetic values; outer per-record `_meta` dropped except on the user record. Dropped: hooks, thoughts, messages, other tool calls.

## CP6 r14 rework (F11), 4 Dec 2026: a REAL run with its result records

- CLI: Grok Build, the pane showed 1.0.100; no file of the capture records a version (`summary.json` and `events.jsonl` carry model `grok-4.7-build-fast`, agent `grok-build-plan`). Account einh, Tern pane, cwd /opt/glitch, typed `/glitch-execute plans/cp6-harmless-probe.md` (a skill command: `displayAsSkill: true`), plan plans/cp6-harmless-probe.md (probe alpha, beta, gamma only).
- `sessions/%2Fopt%2Fglitch/01a242c2-b804-7c13-8713-ba42f47f86c4/updates.jsonl`: 9 of the 46 original `updates.jsonl` lines, in this order: the user chunk (3), a read of the session-start note (call, info update, completed result: lines 6, 8, 25), the plan read (call, info update, completed result: 18, 20, 27), the `plan` update (43), `turn_completed` (46).
- Trimmed: per-record `_meta` blocks and `timestamp_us` dropped; the result texts cut to 420 characters; `usage` removed from `turn_completed`. Dropped: hook executions, thoughts, messages, the other read calls, the terminal call, `todo_write`, and every other file of the session folder (system prompt, tool definitions, chat history, signals, usage, summary).
- Real result shape: the plan read's result is a bare `tool_call_update` with `status: "completed"`, `content` and `rawOutput.FileContent`; it arrives after the info update and after other calls' results. No failed read was captured, so the failure twin in `tests/grok_midtext_test.py` (`status: failed`) is a guess.
- Scrub: only probe content; `tests/redact_gate.py` 0 hits.

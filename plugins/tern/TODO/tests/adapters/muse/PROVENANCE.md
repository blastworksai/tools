# Muse Code fixtures — provenance

- CLI: Muse Code 1.4.25 (1.4.25-R9361.1); `/usr/bin/muse` is a bash launcher that execs `/opt/agents/muse/muse-bin-1.4.25-R9361.1`.
- Captured: 4 Dec 2026, 01:08–01:11 Europe/Brussels, by CP1 probe helper C (ClaudeKK) on dev-blastworks (Linux).
- Launch mode: interactive TUI in a headless Tern 0.9.22 pane of claudekk's own private daemon.
- Pane chain: Tern pane child `sudo -iu einh sh -c 'cd /var/tmp/claudekk-todo-probes/muse-einh && exec muse --reasoning-effort low'` (root, pid 1634586) → inner `sudo` (root, pid 1634602, new pty) → `muse-bin-1.4.25-R9361.1` (einh, pid 1634603).
- Seat: einh (MuseKK runs as unix einh; musekk is being retired).
- Workspace: `/var/tmp/claudekk-todo-probes/muse-einh`, trusted at the TUI trust prompt; stub skill at `.agents/skills/glitch-execute/SKILL.md` (the project skill root Muse lists).
- Turn: todo list of three items, then "probe alpha" done; then `/glitch-execute /var/tmp/claudekk-todo-probes/muse-einh/plan-probe.md`; then `/clear`.

## Files

- `session-1.jsonl`: whole original lines from `~/.local/share/muse/sessions/2026/12/04/01a23e61-51b1-7e33-821e-7c153b34bd11/session.jsonl`, file lines 1, 3, 14, 15, 35, 41, 60, 66, 100, 101, 106, 134, 136.
  Line 1 is the only nested `children[].record_json` frame (permission transaction); every other record is a plain JSON line.
  Dropped: the system prompt (`base_instructions`), model streaming, task bookkeeping, reminders.
- `session-2-after-clear.jsonl`: lines 2 and 6 of the session `/clear` created (`01a23e63-85a0-7f20-ae70-561b7bac7ce3`); they carry `previous_session_stream` and `activation_source: "clear"`.
- `locator/runtime-sessions-*.json`: the registry file `~/.local/share/muse/runtime/muse/sessions/<session_id>.json` before and after `/clear` (pid only, as `process_generation_hint: "pid=N"`; no start time).
- `locator/session.lock.after-clear`: content of `<session dir>/.session.lock` (`pid=N`, `host=...`).
- `locator/proc-locks.txt`: `/proc/locks` FLOCK WRITE by the agent pid on the `.session.lock` inode, with the inode mapping and the `/proc/<pid>/fd` links, before and after `/clear`.
- `locator/muse-sessions.json`: `muse sessions --json` output (no pid in it).

## Scrub

Only synthetic probe text.
The redaction grep hits nothing in this folder.
The account name einh appears in paths; it is the seat account that runs Muse.

## CP6 additions (F2), 4 Dec 2026, 13:07-13:11 Europe/Brussels, ClaudeKK

- Muse Code 1.4.25 run headless as einh (`muse exec --json`, `--trust-workspace` for two of three), one model turn each, in `/var/tmp/claudekk-todo-probes-f-einh/muse` (the shared probe folder is claudekk-owned 0700, so einh made a sibling).
- `derived/session-midtext-trusted.jsonl`: `Please run /glitch-execute plans/cp6-harmless-probe.md now`, the model's `read_skill`, the CLI's `skill_read_observed`, a `read_file` with the RELATIVE path `plans/cp6-harmless-probe.md`, a `write_todos` snapshot.
- `derived/session-midtext-untrusted.jsonl`: the same prompt in an untrusted workspace (project skills skipped): no skill read.
- `derived/session-edit-file.jsonl`: an `edit_file` call, args `{find, path (relative), replace}`.
- Trimmed to the records the adapter reads (command intake, started, tool calls, skill_read_observed, snapshot); every id replaced by a synthetic value built from parts; the evidence hash is a placeholder.
- `tests/muse_plan_touch_test.py` reads the adapter directly because the shared case schema has no plan_touch key; run it by hand (see its docstring).

## CP6 F10 additions, 4 Dec 2026

- The real captures (session-1.jsonl and the F2 files) hold no tool-result record: the trim kept only the records the adapter read, and the original logs are einh's, unreadable from this seat. Muse writes one: strings of the 1.4.25 binary show the event kinds `tool_result_batch_committed`, `tool_results_committed`, `tool_result_committed`, and Muse's bundled session-log reader treats `results[]` entries with `tool_call_id` and text as the per-call result. No failure shape is documented.
- `derived/session-parallel-read.jsonl`, `session-midtext-trusted.jsonl`, `session-edit-file.jsonl` now carry a synthetic `tool_result_batch_committed` record (`outcome: success`) after the call. `session-parallel-read-failed.jsonl` (`is_error` true) and `session-parallel-read-no-result.jsonl` (none) are its twins. All synthetic: a live `muse exec --json` capture of a successful and a failed read is owed.

## CP6 r14 rework (F11), 4 Dec 2026: a REAL run with its result records

- `session-cp6-real.jsonl`: Muse Code 1.4.25 (`build.semver` 1.4.25, sha 277a7fe7b7), account einh, run in a Tern pane in /opt/glitch on 4 Dec 2026 (about 21:13 Europe/Brussels) as a typed `/glitch-execute plans/cp6-harmless-probe.md`, plan plans/cp6-harmless-probe.md (probe alpha, beta, gamma only).
- 8 original lines of the 118-line `session.jsonl`, in order: session-start command intake (line 4), run `started` prompt (16), `skill_read_observed` (22; evidence_kind `skill_body_context`, a typed command has no read_skill call), `assistant_tool_calls_committed` with the plan `read_file` and a `bash` call (38), its `tool_result_batch_committed` (65), the `write_todos` call (80), `todo_snapshot_updated` (86), its result batch (90).
- Trimmed: the plan read's result text keeps its first 10 lines (header plus plan head); `estimated_prompt_tokens` dropped from result entries; the tool-call `id` fields dropped. Dropped records: permission frame, system prompt, model requests and streaming, tasks, usage, reminders.
- Real result shape: each `results[]` entry is `{text, tool_call_id, tool_call_index}`, no `is_error`, `outcome` or `status`. A success text starts `Read text file`; the bash call failed with `tool failed: environment failure: bubblewrap ...` (a real failure form; a failed `read_file` was not captured).
- The earlier `derived/session-*` files with a synthetic `outcome: success` result stay as synthetic variants.
- Scrub: only probe content; `tests/redact_gate.py` 0 hits.

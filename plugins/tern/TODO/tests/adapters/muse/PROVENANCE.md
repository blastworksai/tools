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

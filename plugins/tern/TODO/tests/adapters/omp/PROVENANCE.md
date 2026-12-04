# omp fixtures — provenance

- CLI: omp 19.4.1 (`omp --version`; session records carry `runtime.version: "19.4.1"`).
  The running executable is `/opt/omp/18.14.0/omp` (`/usr/local/bin/omp` links there; the folder name is stale, the binary is 19.4.1).
- Captured: 4 Dec 2026, 01:13–01:17 Europe/Brussels, by CP1 probe helper C (ClaudeKK) on dev-blastworks (Linux).
- Launch mode: interactive TUI in a headless Tern 0.9.22 pane of claudekk's own private daemon.
- Pane chain: `sudo -iu ompkk sh -c 'cd /var/tmp/claudekk-todo-probes/omp-ompkk && exec /usr/local/bin/omp --thinking low'` (root) → inner `sudo` (root, new pty /dev/pts/52) → `omp` (ompkk, pid 1719263).
- Seat: ompkk.
  einh is the most recent omp user, but einh's omp refused to start: `~/.omp/run/session-owners` "is not a private directory owned by this user" (it has a group r-x bit and a named ACL entry).
  ompkk's own PATH resolves `~/.local/bin/omp` 18.22.0, so the probe called `/usr/local/bin/omp` explicitly.
- Workspace: `/var/tmp/claudekk-todo-probes/omp-ompkk`; stub skill at `.omp/skills/glitch-execute/SKILL.md`.
- Turn: todo list of three items, then "probe alpha" done; then `/skill:glitch-execute /var/tmp/claudekk-todo-probes/omp-ompkk/plan-probe.md`; then `/new`.

## Files

- `session-1.jsonl`: original lines 2, 7, 9, 11, 12, 13, 14, 21 of `~/.omp/agent/sessions/--var-tmp-claudekk-todo-probes-omp-ompkk--/2026-12-04T00-13-21-942Z_01a23e66-0096-7015-af00-b30df1270b26.jsonl`.
  Line 9 (the assistant message with the two `todo` tool calls) was re-serialised with its `thinking` text and `thinkingSignature` replaced by `[redacted]`; every other line is byte-faithful.
  Dropped: title, model and usage records, the credential pin, reminders, assistant prose.
- `session-2-after-new.jsonl`: the first three lines of the file `/new` created (`01a23e68-fc13-7434-b642-2d3b2978cd17`); no record links it to the previous session.
- `locator/terminal-sessions-pts-52.before-new` and `.after-new`: the pointer file `~/.omp/agent/terminal-sessions/pts-52` (line 1 cwd, line 2 session path, line 3 `cwdstat <dev> <ino>`).
  The before-new copy was transcribed from a read taken during the probe (same 205 bytes); the after-new copy was copied from disk.
- `locator/proc-evidence.txt`: process start, pointer mtimes, `/proc/<pid>/fd` links to the session jsonl and to `~/.omp/run/session-owners/<id>.lock`, and that lock's OFD lock line (owner pid shows as -1 in `/proc/locks`; `/proc/<pid>/fdinfo/<fd>` shows it).

## Scrub

Only synthetic probe text.
The redaction grep hits nothing in this folder.

## v18 captures (CP6 fix F4)

- CLI: omp 18.22.0 (`~/.local/bin/omp` of ompkk; session records carry `runtime.version: "18.22.0"`; `/usr/local/bin/omp` now reports 19.4.2).
- Captured: 4 Dec 2026, 13:07–13:12 Europe/Brussels, by builder B4 (ClaudeKK) on dev-blastworks (Linux).
- Launch mode: interactive TUI in a python pty, `sudo -n -u ompkk -H sh -c 'cd /var/tmp/claudekk-todo-probes-f/omp && exec ~/.local/bin/omp --thinking low'`; the folder holds a stub skill `.omp/skills/glitch-execute/SKILL.md` and a copy of `plans/cp6-harmless-probe.md`.
- Finding: omp 18 does not parse `/glitch-execute <arg>` as a command and writes no `skill-prompt` record for it.
  The line is a plain `message` (role user, attribution user).
  The model then calls `read` on `skill://glitch-execute` and the result text opens `[Skill file: <dir>/glitch-execute/SKILL.md]`.
  The model's `read` of the plan uses a path relative to the session cwd (`plans/cp6-harmless-probe.md`).
  `/skill:glitch-execute <arg>` still writes the `custom_message` `skill-prompt` record (seen in the same capture).
- `v18/session-v18-typed.jsonl`: records 1, 5, 7, 11, 12, 15 of the first capture session (typed `/glitch-execute plans/cp6-harmless-probe.md`).
- `v18/session-v18-midtext.jsonl`: records 1, 5, 7, 11, 12, 15, 17, 18, 20, 21 of a second session (`Please run /glitch-execute plans/cp6-harmless-probe.md now`, then the todo tool).
- Trimmed: thinking blocks, usage, response and credential ids, context snapshots and the plan text beyond its first lines are dropped.
  Session, record and tool-call ids are synthetic values built from parts.
  Everything else is byte-faithful.

## v19/ parallel-read capture (CP6 F8)

- CLI: omp 19.4.2 as ompkk (`/usr/local/bin/omp`), 4 Dec 2026, CP6 check 4; the session records themselves carry `runtime.version: "18.22.0"` (the capture came from ompkk's `~/.local/bin/omp`).
  Source: `/var/tmp/claudekk-cp6-f8/omp-v18-parallel-read.jsonl` (25 records), typed `/glitch-execute plans/cp6-harmless-probe.md`.
- Finding: the model read `skill://glitch-execute` and `plans/cp6-harmless-probe.md` in ONE assistant message (two `toolCall` blocks); both `toolResult` records follow.
- `v19/session-parallel-read.jsonl`: original records 2 (session), 6 (user), 8, 12, 13, 16, 18, 20, 21 (assistant, results, todo calls and results, final stop).
  Dropped: `title`, `model_change`, `thinking_level_change`, `custom` (date-cwd-reminder, system-prompt-digest, tool_execution_start), `credential_pin`, `model_usage`, `title_change`, the developer reminder and the last assistant message.
  Trimmed: thinking blocks, usage, response and credential ids, `requestControls`, `contextSnapshot`, `runtime`, tool-call `intent` and `i` arguments; skill text cut to its header line and plan text to its first lines; record and tool-call ids made synthetic.
- `v19/session-parallel-read-plan-failed.jsonl`: the same, with the plan read's `toolResult` set to `isError: true` (negative twin).

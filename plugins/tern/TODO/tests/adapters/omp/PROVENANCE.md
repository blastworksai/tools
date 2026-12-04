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

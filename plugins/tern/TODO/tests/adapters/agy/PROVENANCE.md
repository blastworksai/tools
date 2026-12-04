# Antigravity CLI (agy) fixture provenance

- CLI: agy 1.5.22 (seat copy `~/.local/bin/agy` of the agykk seat). Other installs seen the same day: agybwai 1.5.23, operator account `/usr/bin/agy` 1.5.19.
- Captured: 4 Dec 2026, VM dev-blastworks (Linux), by probe helper B.
- Launch mode: interactive TUI in a Python pty (not a Tern pane): `python3 pty driver (claudekk) -> sudo (root) -> sudo -> agy (agykk)`, `agy --model gemini-4-hydrogen-low`, cwd `/var/tmp/claudekk-todo-probes/agy-agykk`. The agybwai seat was tried first and refused turns (account not eligible), so the probe ran as agykk.
- Process identity: `/proc/<pid>/exe` = `/home/agykk/.local/bin/agy`; `comm` = `agy`; `cmdline` = `agy --model gemini-4-hydrogen-low`.
- `proc-locks.before-clear.txt`: `/proc/locks` lines for the agy pid during the first conversation: an exclusive `FLOCK ADVISORY WRITE` on inode 793791 = `presence/eff32d8e-….lock`, plus a POSIX read lock on that conversation's `.db` (not used by the locator).
- `proc-locks.after-clear.txt`: after `/clear`, the only FLOCK is on inode 793900 = `presence/7dfbf093-….lock` (the new conversation); the old flock is released.
- `presence-inodes.txt`: inode -> path map read with `stat` at capture time. Presence lock files stay on disk after release (hundreds of 0-byte files), so only the live flock in `/proc/locks` proves ownership.
- No flock exists before the first prompt (no conversation yet).
- `brain/eff32d8e-…/.system_generated/logs/transcript.jsonl`: the whole transcript of the first conversation, unchanged (8 records: two user inputs, `update_steps` calls, step outputs, replies).
- `brain/7dfbf093-…/`: the conversation `/clear` created had no `transcript.jsonl` yet (only `scratch/` and `.user_uploaded/`); `.keep` stands in for the empty folder.
- Redaction grep hits: `input_tokens`, `output_tokens`, `cache_read_tokens` are token-count fields, not credentials.

## CP6 additions (4 Dec 2026, F3)

- CLI: agy 1.5.22 (`/home/agykk/.local/bin/agy`), account agykk, interactive TUI in a Python pty (`python3 pty driver (claudekk) -> sudo -n -u agykk -H -> agy --model gemini-4-hydrogen-low`), cwd a private probe folder holding a copy of the harmless probe plan (and, for the last run, stub Glitch root markers).
- `derived/transcript-midtext-skill-read.jsonl`: the first two turns of the real transcript for the typed text `Please run /glitch-execute plans/cp6-harmless-probe.md now`. There is NO skill block in the user record. The model opened `.../glitch-execute/SKILL.md` and the plan with `read_file`, argument field `Path`, value a JSON-encoded string. Step outputs trimmed to a stub; token counts and the settings-change note removed; the plan path is the probe folder.
- `derived/transcript-leading-relative-read.jsonl`: the first two records for the typed command `/glitch-execute plans/cp6-harmless-probe.md` (the CLI's own `[Slash Command]` skill block, skill text trimmed to its path line). The model's `read_file` names the plan RELATIVE (`"plans/cp6-harmless-probe.md"`); agy records no cwd. HISTORICAL: the r8 reader read /proc/<pid>/cwd; that road was removed in r9 on einh's ruling (follow-up SKILLS-368).
- HISTORICAL (r8 head, /proc/<pid>/cwd road, since removed): live end-to-end under sudo gave plan ok, label Executing. Current behaviour (r9 on): under another account agy shows the requested path as typed, status unconfirmed, label "Requested in the prompt", and nothing is opened; a same-account run resolves against the Glitch root fallback.
- Redaction note: the account email shown in the TUI header never entered a fixture.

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

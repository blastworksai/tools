# OpenCode fixtures — provenance

- CLI: OpenCode v2.4.4 (`opencode --version`), `~/.opencode/bin/opencode`, OpenCode Go plan, model minimax-m4.
- Captured: 4 Dec 2026, 13:07-13:12 Europe/Brussels, by CP6 builder B6 (ClaudeKK) on dev-blastworks (Linux), account einh.
- Launch: TUI in a python pty as einh (`sudo -n -u einh -H`), working folders `/var/tmp/claudekk-todo-probes-f-einh/opencode` and `.../t2`. The second folder held an `opencode.json` with `experimental.todo: true`, because `todowrite` is off by default. One model turn each: the typed `/glitch-execute plans/cp6-harmless-probe.md`, then `Please run /glitch-execute plans/cp6-harmless-probe.md now`.
- Process facts (live, not fixtured as files): TUI comm `opencode`, argv `opencode` only. Its fds: pty, eventpoll, inotify, `~/.local/share/opencode/log/opencode.log` (append) and sockets: loopback TCP to the service daemon (`opencode serve --service`, same comm, no tty, outside the pane tree) and TLS out. No database fd, no lock. The daemon holds `opencode.db`, `-wal`, `-shm`. Log lines carry `run=<8 hex>` per process and no pid or session id. Environment holds nothing OpenCode-specific.
- Result: no pid-to-session link exists. The adapter is unknown-only.
- `session-records.jsonl`: the record shapes seen in `session_message` and `session_part`, trimmed, ids synthetic, paths under `/home/probeuser`. Typed and mid-sentence commands are identical plain `user` messages (`data.text`); there is no skill-load record (OpenCode has no `glitch-execute` skill here). `read` tool part: `state.input.path`. `todowrite`: `state.input.todos[{content, status: completed|in_progress|pending}]`. Not observed: `edit`/`write` tool shapes, a boundary record, `cancelled`.
- `derived/build_db.py` builds `derived/opencode.db` (session_v2, session_message, session_part only; never the account, control_account, credential or kv tables) from those records.

## Scrub

Only synthetic probe text. One probe model turn printed the service's own password file into its tool output; that session was deleted with `opencode session delete` and nothing of it is in any fixture.

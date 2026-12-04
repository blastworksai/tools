# Adapter contract (TODO 0.11.0, SKILLS-360)

Binding for bin/adapters/*.py, bin/reader.py, bin/watch.py and tests. Linux only. Python stdlib only; Python 3.11+.

## Modules
- `bin/adapters/common.py`: shared helpers (below). Imports stdlib only.
- `bin/adapters/<name>.py`: one per CLI: claude, codex, kimi, grok, agy, muse, omp, opencode. Imports stdlib and `common` only (`import common`). No sibling adapter imports.
- `bin/plan_source.py`: plan reading moved out of todo.py unchanged in behaviour: `read_plan`, `validate`, `verify_glitch_root`, `resolve_execute_plan`, `catalog_root(cwd)` (was `_catalog_root`) and their private helpers/constants. todo.py imports them from there. Stdlib only.
- `bin/plan_outline.py`: `outline(path) -> dict` for a plan without a TERN-SESSION block.
- The reader's module set (reader.py, plan_source.py, plan_outline.py, adapters/common.py, adapters/<name>.py) never imports process_identity, watch or todo.

## Process record (input to adapters)
`proc = {pid:int, ppid:int, owner:str(uid), birth:str, comm:str, argv:list[str] (from /proc/<pid>/cmdline, may be a rewritten title), start_ticks:int (stat field 22), pgrp:int, tpgid:int, tty_nr:int}`.
`exe` is NOT provided: another account cannot read it. Identify by `comm` and `argv` only.

## ProcView (the only way adapters touch /proc)
`common.ProcView` (real) and the tests' fake implement:
- `locks() -> list[{pid:int, kind:'FLOCK'|'POSIX'|'OFDLCK', mode:'READ'|'WRITE', dev:str 'MM:mm', inode:int}]` from /proc/locks.
- `fd_targets(pid) -> list[str]` readlink of /proc/<pid>/fd/* (same account only; [] on EACCES).
- `fdinfo_locks(pid) -> list[{fd:int, target:str}]` fds whose fdinfo has a `lock:` line.
- `children_tree(pid) -> list[proc]` (watch.py only).
- `home(owner) -> Path` the owner's home directory (pwd lookup; fail closed on KeyError).
- `stat_dev_inode(path) -> (dev 'MM:mm', inode)` for matching /proc/locks.

## Adapter API
```
NAME: str                      # 'claude'
def identify(proc) -> bool     # exact rule on comm/argv only
def locate(proc, view, hint: str|None) -> dict
def read(session: dict, view, limits: common.Limits) -> dict
```
`locate` returns `{status, ref, proof, cwd, files}`:
- status: `ok` | `session_unknown` | `ambiguous` | `no_session_yet`.
- ref: opaque session id string (<=200 chars) or null.
- proof: `exact` (the CLI's own pid evidence now) | `last_seen` (hint accepted, see below) | null.
- cwd: agent working directory as recorded by the CLI, or null.
- files: dict of absolute paths the reader may open for this session (each under that CLI's own home folders).
- Never "newest file in the folder". Evidence must tie pid + start time (or the live lock/fd held by that pid) to the session.
- `hint`: the ref this same pid+birth was last proven with (passed back by the host). Accept it with proof `last_seen` only when there is no exact proof now, the session files still exist, and no newer exact evidence names another session. Used by Kimi (lock is a turn-scoped lease) and Grok (two registry entries after /clear, when the grok-pager log line cannot decide).

`read` returns `{todo_status, todos, invocations, boundary_seen, plan_touch}`:
- todo_status: `ok` | `ok_empty` | `none` (CLI keeps no list in this session) | `format_changed`.
- todos: `[{text:str<=240, state:'pending'|'active'|'done'|'blocked'|'cancelled'}]` max 100, the CLI's latest FULL list (never a merge delta).
- invocations: trusted glitch-execute invocations after the latest session boundary, oldest first: `[{arg:str<=1024, source:'user_command'|'skill_load'|'user_text'|'skill_read', seq:int}]`. Trusted = user-typed command at text start or a CLI record carrying the operand (`user_command`/`skill_load`), `user_text`, or the weak `skill_read`. `user_text`: the user's own `/glitch-execute <arg>` typed in a plain prompt (the arg is the user's, never the model's), trusted only with the CLI's own confirmation. Claude: the model ran it as a Skill call with equal args, confirmed by the CLI's commandName result. `skill_read` (Grok, agy, omp v18, Muse) is emitted only when the prompt holds exactly one `/glitch-execute` token (a command word followed by whitespace or the end; `/glitch-execute-preview` is not a token; two or more, or a token after "don't|do not|never|not" in the same sentence, emit nothing; a period between digits does not end a sentence) and the CLI's own records back it with a read of `.../glitch-execute/SKILL.md` in the same turn. The turn end clears pending and each pending request is consumed once. The evidence is what each parser uses, not a proof of success: Grok, a `read_file` tool call plus a read update with the same `toolCallId` (attempt evidence until a failure capture exists; a later update for that id with a non-completed status before `turn_completed` cancels it); agy, a `read_file` call in a planner step whose status is explicitly `DONE` (a missing status is not confirmed); omp v18, a toolResult opening `[Skill file: <dir>/glitch-execute/SKILL.md]` before the next prompt; Muse, the CLI's own `skill_read_observed` event in the same `run_id` as the `started` prompt that holds the token. A token alone, or a skill read alone, is never trusted. Never model-written free text. A skill read the model started itself is exactly the weak `skill_read` source above: it shows the plan as a mention, never confirmed, and is never opened across accounts. The tail scan stops only at a confirmed invocation or a session boundary, never at an unconfirmed mention.
- boundary_seen: bool.
- plan_touch: list of `{path:str, seq:int}` for tool calls of this session that read or edited a file (paths only), used for the "Executing" label.
  A plan touch is dated by the record that proves it succeeded (its tool result), and a skill-read invocation is dated by the skill CALL (its result must still succeed).
  So a plan read sent in the same message as the skill read, whatever order the results land in, counts as after the invocation.
- A record shape the adapter expects but cannot parse (renamed field, changed tool name) yields `format_changed`, never an empty list.

## common.py helpers
- `Limits(tail_bytes=2*1024*1024, max_bytes=32*1024*1024, max_todos=100, max_text=240)`.
- `open_regular(path, allowed_roots) -> fd`: NOTHING is resolved on a read path (no realpath, no Path.resolve). The literal absolute path (empty and `.` components dropped, any `..` refused) must have an allowed root as a component-prefix; then "/" is opened once and every component, the root's own folders included, is opened relative to the one before it with O_NOFOLLOW|O_DIRECTORY, the leaf with O_NOFOLLOW|O_NONBLOCK, fstat regular file. A link ANYWHERE in the path is refused (OSError); a path outside every root is ValueError; a missing folder is FileNotFoundError. `open_folder` is the same walk for a folder, `open_in_folder(fd, name)` opens a file inside an open folder. plan_source uses the same walk (`open_beneath`, `resolve_literal_plan`, `verify_literal_root`): the Glitch root, its plans folder and the plan are named by literal components and opened without following a link; `plans/archive` is searched through open folder descriptors, never entering a link.
- `scan_folder(path, allowed_roots)` lists entries from the checked folder descriptor. Lock checks use metadata from that descriptor or a checked lock-file descriptor.
- `validate_output` checks the checkpoint view recursively: closed key sets, bounded strings, the plan's own limits; an extra key anywhere is refused.
- `tail_jsonl(path, allowed_roots, limits, until) -> list[dict]`: reads the last `tail_bytes`, extends backwards in doubling steps until `until(records)` is true or `max_bytes`; drops the partial first line; skips undecodable lines.
- `normalise_state(word) -> state` mapping: pending/todo/not_started -> pending; in_progress/active/running -> active; completed/done/complete -> done; blocked -> blocked; cancelled/canceled/deleted -> cancelled; unknown word -> raises FormatChanged.
- `class FormatChanged(Exception)`.
- `extract_plan_arg(text) -> str|None`: the argument of `/glitch-execute`, `$glitch-execute` or `/skill:glitch-execute`, quoted or bare, whitespace-tolerant (`\s+`).
- `OUTPUT_KEYS`, `STATUSES`, `validate_output(obj)` for the closed reader output below.

## Reader output (closed; the only stdout)
`{status, adapter, session_ref, proof, todos:{status, items:[{text,state}]}, plan:{status, path, label, view}, observed_at}` (watch.py adds `agent` and `board`, below).
- status: `ok` | `ok_empty` | `no_agent` | `ambiguous` | `session_unknown` | `format_changed` | `sudo_refused` | `sudo_not_enabled` | `reader_missing` | `not_supported_os` | `error`.
- plan.status: `ok` | `none` (no invocation in scanned range) | `unresolved` (arg not resolvable in the Glitch plans area) | `unreadable` | `unconfirmed` (under sudo: a `skill_read` invocation, or a relative `user_command` whose session records no cwd: `{path: <operand as typed>, label: "Requested in the prompt", status: "unconfirmed", view: null}`, never opened; same-account it opens as today with label `Last requested plan`).
- Precedence: an `unconfirmed` plan is a weak mention and does not count as detected; a plan the user chose by hand wins over it, and the requested-plan notice shows only when no valid plan was chosen. `ok` and `unreadable` plans count as detected.
- plan.label: `Last requested plan` | `Requested in the prompt` (unconfirmed only) | `Executing` (only with a plan_touch on that plan path after the invocation).
- plan.view: `{kind:'checkpoints', plan:<validated TERN-SESSION object>}` or `{kind:'outline', ...outline()}`.
- watch.py adds `candidates:[{pid, adapter}]` only for `ambiguous` and `error_code` (fixed vocabulary) for `error`.
- watch.py always adds two keys of its own (the reader never prints them; `validate_output(obj, watch=True)` requires them):
  - `agent`: `{pid:int, birth:'linux:<boot>:<ticks>', owner:str|null}` for every status where one agent was chosen (including `sudo_not_enabled`, `sudo_refused`, `reader_missing` and an `error` after the choice), else null. `owner` is the account name from `pwd` (`[A-Za-z_][A-Za-z0-9_.-]{0,31}`); an unknown uid or odd name is null (fail closed). The host binds the hint to `agent.pid` + `agent.birth` and passes them back as `--hint-pid`/`--hint-birth`; watch.py forwards `--hint` to the same-account reader only when both name the agent chosen now.
  The cross-account sudo argv never carries a hint: it is exactly `sudo -n -u <owner> <prefix>/reader.py --pid N --birth B --adapter A`.
  - `board`: with `--board on`, `{path, lanes:[{title:str|null <=120, count:int>=0}] <=50, partial:bool}` for `TODO.md` in the pane process's working folder (`/proc/<pane pid>/cwd`, read as watch.py's own account), else null. Opened relative to that folder with O_NOFOLLOW (a symlinked TODO.md is refused), fstat regular file, at most 256 KiB read (a longer file is parsed up to its last whole line and is `partial`). Lanes are `## ` headings; each top-level list item (`-`, `*`, `+`, boxed or not) is one card; front matter and fenced code are skipped; `%% kanban:settings` ends the board; cards above the first heading form one untitled lane (title null); more than 50 lanes is `partial`. Only titles and counts leave the process.
- Nothing else: no argv, stderr, file text, exception text.

## Agent choice (watch.py)
Walk the pane child pid and all descendants. A recognised process matches an adapter's `identify`. Drop any recognised process that has a recognised ancestor below the pane. Keep those with a controlling terminal and their own `tpgid == pgrp`. Several give `ambiguous`. None gives `no_agent`.
For one candidate, the reader confirms foreground membership and terminal I/O as the agent owner. At least one of stdin and stdout must refer to the controlling terminal. An ACP stdio child with pipes can inherit the foreground group. The reader refuses it before session lookup.

## Rulings that bind adapters (einh, 4 Dec 2026)
- Codex TUI (thin client of the seat app-server daemon): `session_unknown`. Open state_5.sqlite with `mode=ro` as the owner, never `immutable=1`.
- kimi acp: `session_unknown`.
- OpenCode TUI (thin client of the `opencode serve --service` daemon, which holds the database; the client holds no database fd, no lock, and its environment, argv and the shared log name no session): always `session_unknown`, no proof, no hint, nothing opened (unknown-only: the client holds no session evidence of its own; the daemon holds it and may serve several sessions). `identify` is comm/argv `opencode` without a non-TUI subcommand (`serve`, `acp`, `run`, `mini` and the rest). A later proof must come from a pid-bound record, never from the folder or the newest session.
- Kimi idle: `hint` -> `last_seen`. Grok after /clear: the latest `src:"grok-pager"` line in ~/.grok/logs/unified.jsonl for that pid names the foreground sid (exact); else hint.
- Claude: todos from ~/.claude/tasks/<sessionId>/*.json when that folder exists; else todo_status `none`.

## Arguments never widen a read (cross-account)
A direct `sudo -n -u <seat> <installed reader.py> ...` caller (the reader is executable, shebang `#!<python> -IS`) controls every argument, so the reader decides from its own evidence.
- The run is cross-account when `SUDO_UID` (set by sudo itself) differs from the reader's uid, or when the reader runs from the installed (root-owned) copy.
- Cross-account: `--hint` is ignored (an idle Kimi or a Grok that needs the hint gives its normal no-proof state: `session_unknown`) and `--glitch-root` and `GLITCH_ROOT` are ignored. The plan resolves only against a Glitch root that is the agent's own working folder (`cwd` from its session evidence) or one of its ancestors, reached without any link, and only a `.md` file in that root's `plans/` folder is read.
- An adapter that never records a `cwd` (agy) has no folder to resolve a relative invocation operand against under another account. The reader takes no folder from the process or from an install-time list: such an invocation is plan `{status: "unconfirmed", path: <operand as typed>, label: "Requested in the prompt", view: null}`, never opened (a folder-held version is a planned follow-up). The typed operand must still pass the resolver's lexical checks (ends `.md`, no control characters, bounded), else plan status `none`. Relative plan touches resolve against the recorded cwd through `common.safe_join(cwd, rel)`, which refuses empty or relative cwd, URLs, `..` and NUL; the result must be a strict descendant. Muse and omp use it. Same-account runs keep the hint and the root options, but agy no longer has a process cwd to resolve against: its relative operands resolve against the Glitch root fallback (`--glitch-root`, else `GLITCH_ROOT`, else `~/glitch`, `~/Glitch`, `~/.glitch`, `/opt/glitch`), and its relative plan touches give no Executing evidence (only absolute touch paths count).
- Plan reading looks at no more than 4 MiB of a file; a larger plan is plan status `unreadable`, never a full scan.
- Codex counts plan touches from structured evidence. An `apply_patch` header can name the plan. An exec call can name the plan as a file operand in the argument list of a supported reader or editor. Recognised options consume their own values. For sed and awk, the program is also skipped. Shell text and argument lists with unsupported options leave the label at "Last requested plan" unless another call proves a touch.
- Codex opens the SQLite database folder, `state_5.sqlite`, `-wal` and `-shm` by the walk from "/". SQLite receives the main descriptor. After the query, each newly open descriptor must match a checked device and inode. The main database must be among them. A mismatch gives `session_unknown`. The reader uses `mode=ro` to see WAL rows.
- Agy: a latest `update_steps` call with `steps` null or not a JSON list/string is `format_changed`.
- Installing: `bin/install_reader.py` (stdlib only, byte copy, never imports the files it copies) run by root from a root-owned clone of the release. It refuses unless its own file, `--source`, every file it copies and every folder above them up to `/` are real, root-owned, not group/other-writable (mode bits) and without a POSIX ACL; it copies a FIXED list (the four modules plus the `ADAPTERS` tuple), never every `.py`, and prints each sha256. The installed `reader.py` is mode 0755 with its first line rewritten to `#!<python> -IS`; the host compares it against its own copy with the same first-line rewrite. The printed sudoers line is the reader path alone, valid on classic sudo and on sudo-rs. `todo.py install-reader` only prints the root-owned-clone road.
- Output validator bounds are plan_source's trimmed limits: a plan the source accepts passes.

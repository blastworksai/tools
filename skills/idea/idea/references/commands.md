# Deterministic command reference

Python 3.10+ and PyYAML 6.0.3 (MIT) are required. Linux is exercised; native Windows and macOS are not yet qualified. The installer (`install.py`) can create a per-skill venv offline and checks the pinned PyYAML, but it never downloads: when the dependency is missing it fails with `runtime_prerequisite` and prints the exact `pip install` command for the operator to run. Use the helper inside the loaded skill. From this repository's root:

```bash
idea_tool='idea/scripts/idea.py'
python3 "$idea_tool" list
```

For an installed copy, derive `idea_tool` from the actual loaded `SKILL.md` location: its sibling `scripts/idea.py`. For the default Codex installation, `idea_tool="$HOME/.codex/skills/idea/scripts/idea.py"`. Source config lookup is `<skill-dir>/config.json`, otherwise `<repository-root>/config.json`. A recognized installation requires its generated `<skill-dir>/config.json`; loss of that file stops the helper rather than switching stores. Relative configured store paths resolve against the config directory. Without configuration the source default is `<repository-root>/ideas`. `--store /absolute/path` before the command overrides the store; use an isolated path for demonstrations.

Each invocation returns one JSON object on stdout. Check `ok` and process exit status. Expected errors have a nonzero exit. Ideas are returned under `idea`; `list` returns `backlog_revision`, `order` and `ideas`. Use the actual ID/revision fields in the output, never invented IDs. Idea revisions and backlog revisions are different counters.

## Source browser launch and resume

The browser flow has eight steps: Capture, Priorities, Methods, Discovery, Exploration, Visualize, Assess, Review, with saved drafts and selected-panel recovery. Linux is exercised; native Windows and macOS are not yet qualified.

```bash
python3 "$idea_tool" --store /absolute/demo-ideas browser-open --browser system
python3 "$idea_tool" --store /absolute/demo-ideas session-open --resume binding_ID_FROM_OUTPUT
```

`browser-open` opens a dedicated tab at `<origin>/#pair=<code>` (the code is exactly 32 lowercase hex characters). The page reads the fragment, removes it from the address bar before anything else and redeems the code itself, so the operator types nothing. The returned `browser.url` stays the root-only origin. The result also carries `pairing_code` and `fallback_line`: "Only if the tab did not open paired: type <code> within 60 s." Show that line only when the operator reports the tab did not open paired; inside the code's 60 seconds a repeat pairs one more tab of the same session (Tern mirrors the page into each window of a session); after them, typing a code already redeemed invalidates the session (`pairing_replay_session_invalidated`). Ready first: before a typed code is ever issued (plain `session-open`, or `session-open --resume binding_ID` after an expired or failed pairing), ask the operator ONE question, "ready to type a code?", and run the verb only on their yes, giving the origin and fresh code in the same message that carries it (60 seconds: measured 12 seconds at the box, expired when the code travels through a prompt first). The page's own sentence is: "This link's pairing code has expired. Ask your terminal for a new code (it runs session-open --resume)." Plain `session-open` launches no browser, so the operator opens the origin and types the code. Only the initiating helper prints this code. Keep `binding_id` from the result or browser URL: `--resume` rotates credentials while retaining that binding's durable save receipts and selected idea. A browser-open error that includes `resume_required` also carries the binding reference; resume it explicitly instead of creating another session. A lost or uncertain NEW result is never retried automatically. With `--browser orca`, a resume creates the new tab first and then closes the page recorded for that binding (`orca tab close --page <id> --worktree id:<worktree>`); the result's `browser.previous_page_closed` says whether it did, with `previous_page_close_error` on a failure, which never fails the reconnect. System-browser mode cannot close a tab. An old tab still open elsewhere is told it was replaced by a newer one (error code `session_superseded`).

**Link mode.** `--browser link` opens no tab. It prints the page link for the operator to click, which is how a remote pane reaches the page when no pane road is available. Omit `--browser` on a seat whose config sets `browser_mode`: the flag wins, else the configured mode, else the Tern pane road inside a Tern pane, else the error `browser_mode_required`. The result's `browser` is `{mode: 'link', url, link}`. `browser.url` is the root-only origin. `browser.link` is `<origin>/#pair=<code>`, so it carries the pairing code (32 lowercase hex characters, valid 60 seconds from issue; every click inside that time pairs a tab of this one session): show it alone on its own line, and show `pairing_code` and `fallback_line` only if the operator says the click did not pair. A missed or expired click is fixed with `browser-open --browser link --resume binding_ID`, which returns a fresh `browser.link`. Link mode refuses Orca selectors and `--reconnect` with `usage`.

**Tern pane.** `--browser tern` (or config `browser_mode: "tern"`) opens the page inside the Tern pane the helper runs in.
It needs the Tern plugin on the Tern that shows the window.
Default rule: when neither the flag nor `browser_mode` is set, the helper picks `tern` by itself when it finds a terminal among its ancestors and either `TERN_PANE` is set or an ancestor process is named `tern`.
Under an agent whose commands do not run under the pane (today Codex, recognised by `CODEX_THREAD_ID`), it also picks `tern` when this account's own agent front end sits in a Tern pane; the page then opens above that pane when it is focused, else beside the focused pane.
Otherwise it refuses with `browser_mode_required` as before.
An explicit `browser_mode` (for example `"link"`) always wins.
On success `browser` is `{mode: 'tern', url, opened: true, how}`: `url` is the origin only and `how` is `above` or `beside`.
There is no link and no code in the result, and the operator is shown no link.
On failure the result carries the top-level warning `tern_open_failed` and `browser` is `{mode: 'tern', url, opened: false, link, failure}`.
Show `browser.link` on its own line as in link mode and name `browser.failure` once in plain words.
Never run `browser-open` again to try once more: the session is the same one.
`browser.failure` is one of five fixed reasons:
- `no_terminal`: the helper found no terminal it may write to, so it is not running inside a pane.
- `plugin_no_answer`: nothing claimed the request in time. The Tern plugin is not installed, its window half has not started since install or update, the page port is not reachable from the computer showing the window, or this is not Tern.
- `open_failed`: the plugin took the request but Tern could not open the page.
- `no_result`: the plugin took the request and reported nothing.
- `offer_failed`: the helper could not hand the link to its own idea service.

A browser on another computer than the helper: inside a Tern pane use this road, with the page port reachable from the window's computer under the same port number (a standing tunnel the operator sets up once, with a fixed `browser_port`). Otherwise use link mode.

For Orca use explicit initiating selectors; system-browser mode does not substitute for Orca's routing:

```bash
python3 "$idea_tool" --store /absolute/demo-ideas browser-open --browser orca --orca-worktree 'ACTUAL_UUID::ACTUAL_WORKTREE_PATH' --orca-terminal ACTUAL_TERMINAL_HANDLE --orca-host ACTUAL_EXECUTION_HOST
```

Orca can rebuild a tab's page and reload its saved address: after the operator has switched away through more than four other worktrees, or when the SSH route to this host reconnects. The cookie survives, the tab secret does not, so the page lands on "Connect this browser" with a line saying the terminal reconnects it. Re-pair that same tab in place with the same Orca selectors:

```bash
python3 "$idea_tool" --store /absolute/demo-ideas browser-open --browser orca --orca-worktree 'ACTUAL_UUID::ACTUAL_WORKTREE_PATH' --orca-terminal ACTUAL_TERMINAL_HANDLE --orca-host ACTUAL_EXECUTION_HOST --reconnect binding_ID
```

`--reconnect` reads the pairing mark of the page recorded for that binding (`orca eval`, read-only). Only a page marked unpaired is touched: the service retires its browser credentials and issues a fresh pairing code for the same agent generation, and `orca goto --page` loads `<origin>/#pair=<code>` into that same page, which pairs itself. No tab is created or closed, the agent keeps its credential and lease, and the code is never printed. A paired page returns `browser.reconnected: false` with `reason: tab_still_paired`, and a page still loading returns `tab_not_unpaired`; neither changes anything. `tab_not_recorded` (no Orca page recorded for the binding) and `tab_unreadable` (Orca could not read it, for example the operator closed it) change nothing either: say so in one line and use `--resume` only on the operator's word. `--reconnect` is Orca-only and refuses `--resume`, `--idea-id` and the system browser (`usage`).

`session-open` performs the same trusted binding operation without opening a tab. Both verbs accept `--runtime-root /absolute/private-directory`, `--runtime-python /absolute/python`, `--readiness-timeout 5`, `--resume binding_ID`, and `--idea-id idea_ID`. Readiness is bounded to five seconds; a binding operation has its own five-second budget. Source execution defaults to the current Python interpreter and `.local/state/glitch-idea` under the OS account's home as the system records it (on macOS and Linux the password-database home, not `$HOME`); when that home chain is shared (group- or world-writable), the default falls back by itself to `$XDG_RUNTIME_DIR/glitch-idea` (when that is your own 0700 directory, reason `home_not_private`), and otherwise, when the home itself is private, to a `.glitch-idea` folder directly in that home (created 0700 if absent; an existing one must be a real directory owned by this account with mode 0700 and is never re-moded; reason `home_state_not_private`); either way it prints one plain line saying so and reports `runtime_root_fallback` in the result, while an explicit or configured runtime root is used exactly as given. A configured runtime directory must be outside the skill package. Launcher paths reject symlink components before normalization. Actor identity comes from the service's OS account.

**Prefill the project for Capture.** `session-open` and `browser-open` accept `--workspace-name NAME` and `--workspace-path /absolute/folder`: the project the asking terminal is working in. Pass both or neither; one alone is `usage`. The page's Capture step then offers that project instead of the configured `default_workspace`, for this one session only. It is a prefill: nothing moves, and the idea only gets that workspace if the operator confirms it in Capture. The path must be an absolute, existing, readable folder and the name one line of at most 100 characters. A bad value is refused as `workspace_unavailable` before any service starts or session exists. A path equal to the configured default folder is fine. The two flags only go with a new session: together with `--resume` or `--reconnect` they are `usage`, and a resumed session keeps the value it was opened with. The state the page reads carries `session_workspace`, either `null` or `{name, path}`, beside `default_workspace`. If the running service was started by an older release, a session opened with these flags fails with `invalid_control` and nothing is created: restart that service onto the current release, then run the verb again. Going back to an older release after using these flags: the older release does not know the `session_workspace` key in a session record and reports `runtime_corrupt` for the whole runtime, not only that session. Ideas and receipts are untouched. Upgrade again, or set aside the session records that carry the key (each costs only its own browser session).

A recognized installed copy requires explicit or configured `runtime_python` (error `runtime_python_required`), normally written by `install.py --venv` or `--runtime-python`; the helper itself installs nothing. Run `serve` and the agent verbs with exactly that interpreter (`runtime_interpreter_mismatch` otherwise). Runtime settings are launch-only, so legacy commands such as `list` and `capture` do not need them. The runtime root must be absolute, outside the skill package, free of symlink components, owned by you and mode 0700 (`runtime_not_private` otherwise). Windows currently refuses launch with `privacy_unqualified` until native owner ACL support is qualified.

For foreground source operation:

```bash
python3 "$idea_tool" --store /absolute/demo-ideas serve --runtime-root /absolute/private-directory
```

Foreground `serve` keeps running and emits no pairing code. On normal interruption or authenticated shutdown it stops admission and drains active saves before releasing ownership. The service also exits after 15 minutes without authenticated activity and with no active requests. Saved Markdown and binding metadata survive; browser credentials require fresh pairing after restart. Native source agent verbs are described below; the owned source service supports the private event/reply path. 

A store keeps at most eight sessions (bindings). Resume an existing binding when continuing work. When a new open needs room, a session whose idea reached Review (its Review step is saved) and that has no open browser tab or terminal agent is freed automatically, the least recently used first; its ideas and receipts are untouched. A session that is unfinished or still open is never freed automatically: the open is refused with `binding_capacity` and the JSON error carries a `sessions` list. An ambiguous partial private write reports `runtime_recovery_conflict` and preserves the bytes for explicit recovery. An ambiguous partial private write reports `runtime_recovery_conflict` and preserves the bytes for explicit recovery. Domain recovery and supported Markdown edits are described in [the Markdown format](https://github.com/blastworksai/tools/tree/main/skills/idea/docs/markdown-format.md).

## Remote browsers, Orca recovery and the planning prompt

When the browser runs on a different computer from the helper, inside a Tern pane run `browser-open` with no `--browser` (the Tern pane road above); otherwise use link mode with a standing tunnel on the seat's fixed port. Either way the port is the same on both computers, because the Tern plugin claims the link on it. The page may then run on Tern's own proxy port; the service accepts that, and only `127.0.0.1` origins. System-browser mode opens a browser on the machine running the helper and is not a remote road.

Fixed-port and mode errors, all raised before any session exists:

- `port_in_use`: the seat's configured `browser_port` is held by another process. The error carries `port`. Free it (`ss -ltnp "sport = :<port>"`) and rerun; do not change the port.
- `port_mismatch`: a service is already running on a different port than the seat's configured `browser_port` (it was started before the port was set). The error carries `port`. Wait for it to idle out (15 minutes) or stop it, then open again. `port_in_use` is reported only after the readiness budget runs out, because a starting owner may hold the port briefly.
- `prototype_port_in_use`: the same for the configured `prototype_port` on `prototype-serve`.
- `store_not_shared`: a store command was refused permission on the store or on a file inside it, as happens to a second account on a store that was never converted for sharing. The error carries `path` (what was refused), `store` and `fix`: the four commands the store's owner runs to convert it. Show the operator the message as it is, name the owner, and never run the commands yourself or replace them with a blanket recursive group-write, which would unseal the store's read-only evidence files. Launch verbs (`browser-open`, `session-open`) keep their fixed errors; when one fails on a shared store, run `list` to get this error with its path.
- `invalid_config` with `account_ports_file` set: the seat's two ports come from the registry row named for the account the helper runs as, as if they were written in the config. It is refused, naming the registry path (and the account for a missing row), when the key is not an absolute path, the system is Windows, `browser_port` or `prototype_port` is also in the config, the registry cannot be read, is over 64 KiB, is not `{"schema": 1, "seats": {...}}`, has a row that is not exactly two ports from 1024 to 65535, uses a port twice anywhere in the file, or has no row for the account. Each helper run resolves the configuration, and so the registry, once. The launcher verbs normally reduce every error message to its code; this diagnostic is the one exception, because it holds only the registry path and the account name, both checked as clean text (no control characters or lone surrogates, which are refused as `invalid_config` without being echoed).
- `browser_mode_required`: no `--browser` flag, no `browser_mode` in the config and not inside a Tern pane. Pass `--browser` or set the key.

Missing or malformed Orca selectors fail with `origin_missing` (and selectors in system mode with `usage`) before any session exists; fix the arguments and rerun without `--resume`. Later Orca failures happen after the session exists, so the error carries `binding_id`, `session_id` and `resume_required: true`, but not the origin: run `session-open --resume binding_ID` to get the origin and a fresh pairing code. The typed codes are `origin_missing`, `identity_mismatch`, `runtime_unavailable`, `route_unavailable`, `orca_error`, `cli_missing`, `cli_unavailable`, `cli_timeout`, `cli_failed`, `unsupported_payload` and `unsafe_url`. For a post-session failure, recovery is to fix the Orca connection or selector and rerun `browser-open` with `--resume binding_ID` from that error, or to run `session-open --resume binding_ID` and open the origin it prints in a system browser (through the standing tunnel when remote). The helper never falls back silently. Other launcher codes include `system_browser_unavailable`, `service_readiness_timeout` (the helper waits up to 30 seconds for a service it started itself, so this means the service did not come up; report it and run `doctor` rather than rerunning blindly, and never rerun after `owner_unavailable`), `service_spawn_failed`, `session_capacity_exhausted`, `binding_capacity` (a ninth session while all eight are unfinished or still open; the error carries `sessions`, rows of `binding_id`, `selected_idea_id`, `title`, `finished` and `in_use`, and never a credential or pairing code; resume one with `--resume`, or discard one with `session-discard`) and `binding_not_found`.

The browser Review step's **Generate planning prompt** then **Copy planning prompt** produces the planning prompt carrying the idea trace. For an idea with no method stage the prompt starts `/glitch-plan` and, unless the prompt would then exceed the size limit, carries a `## Method` section (the chosen method's contract); see the runbook. For a method idea the prompt starts with its first stage's method skill (`/idea-bmad`, `/idea-fixed-budget` or `/idea-experiment`): the browser route is the only road that renders it, and at the size limit the `## Method` block is never dropped for it, the response is the capacity error instead. The `handoff` verb below is the command-line equivalent that returns the trace for a planner, trace only: never plan a method idea from that trace alone.

## Source native agent commands

These fixed client verbs retrieve the current agent
credential over the owner-private runtime channel. They require exactly one
existing binding for the durable `session_id` from an explicit session-open or
resume result. They never start a service, create a binding or resume a session.
Reusable credentials are internal to the helper and are never printed or passed
as arguments. OwnerService composition is implemented and checked against real
loopback HTTP/Markdown. Native Windows, native macOS and Orca interaction are
not yet qualified.

```bash
python3 "$idea_tool" --store /absolute/demo-ideas events --session session_ID_FROM_OUTPUT --after 0 --timeout 25
python3 "$idea_tool" --store /absolute/demo-ideas respond --session session_ID_FROM_OUTPUT --request REQUEST_ID_FROM_EVENT --payload /absolute/native-response.json
python3 "$idea_tool" --store /absolute/demo-ideas session-close --session session_ID_FROM_OUTPUT
```

All three accept `--runtime-root /absolute/private-directory`,
`--runtime-python /absolute/python` and optional `--generation agent_ID` to pin
an already-known incarnation. Config lookup and store/runtime defaults follow
the launch commands above. An installed copy requires its explicit configured
runtime interpreter, and the agent command must run with that interpreter.
No interpreter or dependency installation happens here.

`events` requires a nonnegative integer cursor and a finite timeout from 0 to
25 seconds. It returns the broker's bounded event batch; use its actual sequence
for the next cursor. The client waits up to the timeout plus 22 seconds for the
answer: the service takes the session's lock before and after the wait (10
seconds each at most, then it answers `busy`), and the page saving a fill holds
that lock meanwhile. An answer later than that returns `agent_transport_timeout`,
never `agent_unavailable`: the answer was late, the agent was not refused. Run
`events` again from the same cursor; it is not a stop. Without `--follow`, this command performs one wait per invocation and does not schedule
a heartbeat loop or model call.

Right after launch, start one background shell loop that runs `events` again by itself each time a wait returns (advancing the cursor) and writes each result to a file, so the lease never lapses between turns; it exits, waking the agent, only when a request is delivered or a stop code comes back. That loop is the helper's own: `session-open`, `browser-open` and `events` take `--follow FILE`, and then the helper runs the waits itself in that same process, adding each result as one compact JSON line to FILE (a launch writes its open result as line one) and stopping on a delivered request, a `paused` or `disconnected` status, or a refusal; that last result is also its output (a launch returns its open result with the last one under `follow`, so a loop failure never hides a successful open). `agent_transport_timeout` and `busy` are waited again from the same cursor, up to three in a row. FILE is opened append-only, created 0600 and never followed, and must be an absolute path. A launch needs a new FILE, so its open result is line one: an existing one is `follow_exists`, before any session opens; `events --follow` appends to an existing one. With `--follow`, `--timeout` must be at least 1 second (`invalid_agent_input`), so every wait really waits. The loop writes its file in a folder under this account's home that only this account can read (mode 0700), never a shared temp folder, and never the runtime folder, whose contents the service checks; before a session opens or the owner is contacted, a folder another account can open, a symlink, the runtime folder and a relative path are refused (`follow_not_private`; `usage` for the last two), and so is `--follow` on a system without POSIX descriptor checks, such as native Windows, where these checks do not exist (`follow_unsupported`). Without `--follow`, `events` waits once, as before. In Orca mode `--follow` is `usage`, as it is with `--reconnect`: there, one background shell loop runs `events` and then `browser-open --reconnect <binding_id>` after every wait returns; it is a no-op on a paired tab, re-pairs a rebuilt one in place without waking the agent, and the loop only records its result. The lease starts at open, which is why `--follow` runs the loop in the open's own process; in Orca mode start the loop within the first call after `session-open`, never minutes later (`agent_unavailable` right after `session-open` means the loop started too late). On delivery, restart the loop at once, in the same turn you start composing: `events --session <id> --after <sequence> --follow FILE` in the background, so the lease never lapses; the server keeps a composing agent through a supersede until its next call. A `request_cancelled` on a fill means the operator moved on: read the next request from the loop's file, never resume the session. Never re-run waits by hand turn by turn to keep the lease alive (that wakes the model every 25 seconds); empty waits never reset the idle clock, so a forgotten session still pauses after 600 seconds.

Once `events` has delivered a request, the 35-second lease holds for up to 10 minutes (600 seconds) while the agent composes that answer.
`respond` (or a cancel) ends that window, and re-reading the same event never extends it.
After 600 seconds with no reply and no wait, the agent is disconnected and the request is cancelled.

The agent idle pause is 600 seconds.
Empty waits do not reset it.
The human's saves, pairing and the page's "still here" pings, and the connected agent's accepted fills, do reset it, so keep waiting while the human is working.
A human who walks away still pauses the agent after 600 seconds.

The native UTF-8 response file is bounded to 1 MiB, with duplicate JSON keys and
nonfinite numbers refused. Its exact keys are `request_id`, `session_id`,
`idea_id`, `accepted_revision`, `draft_version`, `operation`, `source_digest`
and `proposal`. Copy correlation from the actual event; `--request` and
`--session` must match it. The operation's typed `proposal` is suggestion data;
a response does not accept workflow fields or change human ratings/order.
The file path is native CLI input and is never sent as a browser or HTTP path.

Method, Discovery, Exploration and Assess are answered with `fill` only. `respond` is for `visual_brief` only.
A fill alone is enough: the page shows it at once and no request waits for a `respond`; the next step's request replaces the open one.
Review sends no request; after the planning prompt the service may end, and `agent_unavailable` there means the run is over, not an error. To tell that end from a failure: once Assess is accepted the next `events` may return `agent_unavailable`; a read-only `show` of the idea with `workflow.current_step` `review` and `workflow.steps.assess.acceptance` set means the run is over; otherwise follow the stop list in SKILL.md.

`fill` sends fields the operator agreed in the terminal for the page to apply to the open step.
Never send `null` as a fill field value (it is refused `invalid_fill`): leave out `investment` and `experiment` when the method does not need them. No top-level fill field may be null; nested nulls are allowed only where documented: `preferred_method` inside the memory line and a sketch item's `method`.
Its UTF-8 JSON file has the same correlation keys as a `respond` file plus `fields` instead of `proposal`: only the agreed fields of that step (operation `discovery`: `problem`, `audience`, `workaround`, `evidence`, `kill_criteria`, `challenges`, `prior_art` (at most 8 rows of `{name, link, does, differs, licence}`, all text), `prior_art_none` (boolean), `prior_art_searched` (text, where it was looked); accept needs one or more rows with name, differs and licence filled and `prior_art_none` false, or `prior_art_none` true with no rows and `prior_art_searched` filled; "Not stated" is a valid licence; operation `exploration`: `outcome`, `alternatives`, `assumptions`, `scope`, `scope_reason`, `next_slice`, `learning`, `investment`, `experiment`, `sketch`; operation `method`: a memory fill only, `{"memory": {status, sources, rationale, preferred_method}}` with `preferred_method` one of the four method ids, required when status is `found` and null otherwise; operation `visual_brief`: `source` (`prototype`) and `assets` (the zip id and the png id, as top-level fields); operation `assessment`, behind the Assess step: `assessment`, `proposed_position`, a whole number from 1).
It returns `{ok, code, request_id, operation, status: "pending", write_state: "not_applied", fill_sequence}`: the fill is held for the page, which saves it as the operator's draft; nothing is accepted.
Refusals carry the service's own code: `invalid_fill`, `request_cancelled` (that one request is over; keep polling `events`), `request_closed`, `request_not_delivered`, `request_not_found`, `response_mismatch`, `fill_capacity` (64 fills per request), `agent_unavailable`.
`agent_transport_timeout` is not the service's code: its answer did not arrive in time, and the fill has most likely reached the page. Do not resend it by reflex: every fill, a repeated one too, takes one of the request's 64 fill slots (`fill_capacity` after that). Resend it only when the operator says the page does not show those fields.
Each fill renews the 10-minute answer window and counts as activity for the idle pause.

The owned service writes every accepted keep-alive to `<runtime-root>/activity.log` (mode 0600, bounded to 256 KB), one line `<UTC time> activity binding=<id> count=<n> agent_clock_moved=<v>` where `true` means the agent's idle clock was reset, `false` means no connected agent of that generation, and `n/a` means no agent is attached.

Two verbs manage the retained sessions and need a running service; both take `--runtime-root` and `--runtime-python` like `session-open`. Without a running service they fail with `owner_unavailable`.
`sessions` is read-only and prints `{ok: true, sessions: [...]}`: one row per retained session with `binding_id`, `selected_idea_id`, `title` (the idea's text, at most 80 characters), `finished` (its Review step is saved) and `in_use` (a browser tab or terminal agent is still connected).
`session-discard --binding binding_ID [--confirm]` removes one session; its ideas and receipts are untouched. An idle session is discarded at once and prints `{ok: true, binding_id, was_in_use}`.
For a session that is still open, a run without `--confirm` changes nothing, exits nonzero with `session_in_use` and a fixed `warning` field: "This session is still open: its browser tab and terminal agent will stop working. Run again with --confirm to discard it."
Run it again with `--confirm` only when the operator says yes. An unknown binding is `binding_not_found`. The same code from `session-open --resume binding_ID` means that session was freed (automatically at Review, to make room) or discarded: say so in one line and open a new session; its ideas are still in the store.

`session-close` revokes only agent provenance; it preserves the paired browser
and saved drafts. Errors contain fixed codes and no peer diagnostics. A
`respond` failure with `write_state: committed_uncertain` (including a late
answer, `agent_transport_timeout`) may follow durable
publication: reconcile the same request and payload after inspecting current
state. The helper never retries a response automatically. Explicit resume
rotates the generation; old credentials and outstanding replies cannot cross it.

## Visualize and Prototype Here

The Visualize step ends as `accepted_set` (with `source` `claude_design` or `prototype`) or `skipped` (reason optional, one click).
The page offers "Visualize in Claude Design and import it back", "Prototype Here" and "Skip visualization".
In the page the accepted set is called "the design", and a file only becomes part of it when the operator ticks it: uploading keeps a file with the idea and nothing more. The Claude Design card's buttons read "Choose which files are the design" (or "Start another design from other files" once a design exists) and "Use this design" for an earlier one. Ticking a file needs no button first: the first tick starts a design by itself. The button only starts afresh (or switches from an earlier design) and clears the ticks. On Prototype Here nothing needs ticking: the prototype's two files show ticked and locked, and the operator presses Accept. Speak those words to the operator, never the store's names (design set, membership, disposition, upload intent).

`prototype-serve` serves a built prototype folder on its own loopback port, sandboxed by CSP, with no cookies, and runs until the session ends, so start it in the background (a background job or `&`):

```bash
python3 "$idea_tool" --store /absolute/demo-ideas prototype-serve --session session_ID_FROM_OUTPUT --dir /absolute/runtime-root/prototypes/IDEA_ID
```

Read its first JSON line for `origin`, `port` and `fixed_port`.
`origin` is `http://127.0.0.1:<port>/<key>/`: the key is made for this launch and is the first part of every address the server answers.
Any request without it, from any account, answers `not found`, exactly like a missing file; `http://127.0.0.1:<port>/<key>` without the closing slash does too.
Show `origin` to the operator exactly as printed, in your own message in the terminal, for them to open; that message is the one place it goes. Keep it out of every `fill` and `reply` sent to the page, the store and every file; a new launch makes a new key and the old link stops working.
Never pass `origin` to a command as an argument or in its environment (`curl`, a browser or tab opener): on a shared computer every account can read the arguments of every running command.
The prototype's own files must be linked relatively (`app.js`, not `/app.js`), so each request stays under the key.
When `fixed_port` is `true` the seat has a configured `prototype_port` and the standing tunnel carries it, so show no tunnel line.
When it is `false` on a remote seat, tell the operator a remote browser needs fixed ports and a standing tunnel, and stop; never print an `ssh -L` line.

The agent asset door is the `asset` verb (it calls `POST /agent/v1/asset` with agent auth; credentials stay inside the helper).
It accepts only `image/png` and `application/zip`, under the existing asset limits, one file per call:

```bash
python3 "$idea_tool" --store /absolute/demo-ideas asset --session session_ID --idea idea_ID --revision N --request REQUEST_ID --file /absolute/shot.png
python3 "$idea_tool" --store /absolute/demo-ideas asset --session session_ID --idea idea_ID --revision N --request REQUEST_ID --file /absolute/prototype.zip
```

The type follows the `.png` or `.zip` extension; `--type image/png|application/zip` overrides it.
The reply carries `asset_id`. The order is fixed: upload both files, then `fill` (operation `visual_brief`, top-level fields) `{"source": "prototype", "assets": [<zip id>, <png id>]}` while the `visual_brief` request is open, then ask the operator to look at the page, then reply `prototype_skill: "available"` last, only once the operator confirms the page shows "Prototype ready". A reply closes the request, so a fill after it is refused `request_closed`; when the skill is missing, reply `prototype_skill: "unavailable"` at once and send no fills. If that reply is refused `request_cancelled` or `request_closed` because the operator already pressed Accept or moved on, the step is done and the agent says nothing more about it.

The `prototype` skill that builds the prototype is Matt Pocock's (MIT, https://github.com/mattpocock/skills); it is identified by its origin (upstream mattpocock/skills, `skills/engineering/prototype`) recorded in the installed skill's own file, under any installed name; it is optional, never bundled, fetched or installed by this package, and the last `visual_brief` reply reports `prototype_skill` as `available` or `unavailable`.

## Capture, resume and the next slice

Save the user's words to a UTF-8 file without paraphrasing, trimming or adding a newline.
Put that file in a folder under this account's home that only this account can read (mode 0700), never a shared temp folder or a shared project folder, and delete it once `capture` has saved the idea. Avoid shell interpolation of their text: write with the file tool or pass bytes as data.

```bash
python3 "$idea_tool" capture --text-file /absolute/raw-idea.txt --actor operator
python3 "$idea_tool" show idea_ID_FROM_CAPTURE
python3 "$idea_tool" rate idea_ID --urgency 4 --importance 6 --expected-revision 2 --actor operator
```

The ratings above are examples only: run `rate` only with explicitly supplied operator answers. `capture` starts at revision 1; `exploration`, `rate` and `assess` each increment it. Reread output after each change. An archived revision requires the `exploration` verb, which reopens Exploration for the next slice, before new ratings or assessments. The old verb that `exploration` replaced answers `unsupported_command` and points at it.

The next-slice file given to `exploration` is validated whole by the same checks that accept the Exploration step, so every key is required and nothing may be left empty. It has exactly these keys: `outcome`, `scope` (one of the scope values in [methods.md](methods.md)), `scope_reason`, `next_slice` (non-empty text), `alternatives` (at least one `route` and `reason`), `assumptions` and `learning` (lists, which may be empty: send an empty list (`[]`), never null, and never omit them, because the page keeps an undelivered field locked), `sketch` (one to five slices, each with `title`, `why_next`, `done_when` and a `method` from [methods.md](methods.md)), and `investment` and `experiment`. In this file, and only here, leave `investment` and `experiment` as `null` unless the chosen method needs them: `investment` is `{"cap", "unit", "boundary"}` and `experiment` is `{"question", "evidence", "success_criterion", "stop_rule"}`.

```json
{
  "outcome": "The operator sees the number of open tasks in the daily summary.",
  "alternatives": [
    {"route": "Use current summary data", "reason": "Smallest route if the attention signal is trustworthy."},
    {"route": "Fix attention classification first", "reason": "Necessary if that signal is missing or unreliable."}
  ],
  "assumptions": ["Dependency: current summary producer is accessible.", "Unknown: attention classification accuracy.", "Risk: a false count hides work."],
  "scope": "small-change",
  "scope_reason": "Adds one summary to the existing daily summary.",
  "next_slice": "Inspect one representative summary and compare its count with source records; stop if the signal is absent.",
  "learning": [],
  "investment": null,
  "experiment": null,
  "sketch": [
    {"title": "Check the signal", "why_next": "Everything else depends on the count being trustworthy.", "done_when": "One summary's count matches its source records, or the gap is written down.", "method": "bounded-plan"}
  ]
}
```

Record method selection only if the operator actually supplied it. Later `exploration` calls preserve the original words and history; put evidence and changed assumptions in `learning`, with relevant plan/attempt IDs or file references.

## Assessment and order

```bash
python3 "$idea_tool" assess idea_ID --file /absolute/assessment.json --expected-revision 3 --actor assistant
python3 "$idea_tool" list
python3 "$idea_tool" propose idea_ID --position 1 --reason 'Human importance and relative value support first; effort remains uncertain.' --expected-backlog-revision 1 --actor assistant
python3 "$idea_tool" place idea_ID --position 2 --reason 'Operator explicitly chose second.' --expected-backlog-revision 1 --actor operator
```

Positions are 1-based. Substitute current counters from `list`. `propose` requires human ratings and a named recorded assessment, saves their snapshot and neighbours, and leaves accepted order unchanged. An assessment with unknown inputs can support a qualitative proposal; keep the null score visible and explain uncertainty. `place` records an operator decision; incomplete ideas may be moved manually. Stale state is a conflict: refresh, reconsider and then issue a new command. An unchanged request is not permission to overwrite somebody else's move.

The operator does not owe a reason for their choice. If none was supplied, use the neutral `--reason 'Operator selected this position; no reason supplied'`; do not invent a motive or ask for one unnecessarily.

Assessment files have exactly `method`, `version`, `inputs`, `basis`, `assumptions`, `confidence`, `provenance`. Example provisional WSJF assessment:

```json
{
  "method": "wsjf",
  "version": "local-1",
  "inputs": {"value": 3, "time_criticality": 1, "enablement": 2, "effort": null},
  "basis": {"unit": "relative points", "cohort": "new personal ideas; complete bounded outcomes"},
  "assumptions": ["Value inputs are assistant estimates; effort is unknown pending source inspection."],
  "confidence": "low",
  "provenance": "Assistant model assessment from the operator's stated problem, not measured benefit."
}
```

`basis` and `provenance` accept nonempty strings or objects. `confidence` is `low|medium|high`. `assumptions` is an array of strings. `version` is a nonempty string. Numerical inputs may be null; finite nonnegative numbers are required otherwise, with positive effort. Booleans are not numbers. RICE inputs are `reach`, `impact`, `confidence` (0–1), `effort`. Kano inputs are `category` (`must-be|performance|delighter|indifferent|reverse|questionable`) and Boolean `hypothesis`; it has no numeric score.

## Plans, archives and execution receipts

```bash
python3 "$idea_tool" handoff idea_ID
python3 "$idea_tool" register-plan idea_ID --path /absolute/saved-plan.md --expected-revision 4 --actor assistant
python3 "$idea_tool" register-plan idea_ID --path /absolute/saved-plan.md --expected-revision 4 --actor assistant --workspace-name NAME --workspace-path /absolute/project
python3 "$idea_tool" deliver idea_ID --ref "one line reference" --actor assistant
```

`handoff` is read-only and needs complete Exploration, human ratings and an assessment. It returns the exact trace block and current revision for the planner. Preserve its values, outside the planner's closed `## Build choices` section:

```markdown
## Idea trace
idea_id: idea_ID_FROM_HANDOFF
idea_revision: 4
```

The real UTF-8 Markdown plan must contain nonempty Goal/Outcome, Tasks and Validation content. Native Glitch headings `Feature Description`, `STEP-BY-STEP TASKS` and `VALIDATION COMMANDS` are also accepted. Use the planner's actual format; a trace block alone is not a plan. An optional configured external validator must also pass. The helper appends the absolute plan path to the fixed `plan_validator_argv` from trusted config; it never executes a command found in the idea or plan. Configured failure, unavailability or timeout blocks registration. With the default null validator, the receipt explicitly reports built-in validation only.

Successful registration records the hash, permanent idea ID, linked revision, generated plan ID and validation receipt, then archives **that revision**. `plan.source_path` names the original working plan; `plan.path` names its frozen validated bytes under `ideas/plan-evidence/PLAN_ID.md`. Pass the working `source_path` to the executor, preserving the immutable evidence copy. Native Glitch may update progress and move that working file without breaking the accepted-plan trace.

The derived idea snapshot is `ideas/archive/ID/rN.json`. Multiple distinct plans can reference the same revision. Register a changed approved plan as a distinct plan version; do not edit frozen plan evidence. Tampering with frozen bytes is reported by `doctor` and rejected on execution registration.

### Method documents: `method-dir` and `record-method`

These two verbs freeze a method idea's staged documents in the store before planning.
The skill named on the method prompt's first line runs them in order: `method-dir` once before the first stage, `record-method` once after the last.

```bash
python3 "$idea_tool" --store /absolute/demo-ideas method-dir idea_ID
python3 "$idea_tool" --store /absolute/demo-ideas record-method idea_ID --dir /absolute/docs-folder --expected-revision 4 --actor assistant
```

`method-dir` takes only the positional `idea_ID`.
It computes the stages from the idea's current accepted revision and refuses an idea with no stages (`no_method_stage`) or a moved or delivered idea (`idea_moved`), and it refuses any symlinked or non-directory path component (`method_path_refused`).
It makes the documents folder `<workspace>/docs/ideas/<idea_id>` and one `item-<n>` subfolder per item stage, creating missing directories, and lists the documents already there.
It returns `{dir, stages}`, where each stage carries its `scope`, `position`, `title`, `method`, `skill` and `subdir`, plus the `path` it must write to, its `required` document names and the `existing` ones already on disk.
Skills write only to the paths `method-dir` returned, and a document already on disk is shown to the operator, who decides whether to replace it.
`record-method` takes the positional `idea_ID` with `--dir`, `--expected-revision` and `--actor`, all required.
`--dir` must equal the idea's computed documents folder, else `method_path_refused`.
It reads every required document without following links, regular files only, each bounded by the input size limit (`too_large`), and checks them against the stage parsers.
Gaps refuse with `method_docs_incomplete` carrying `missing` (one entry per gap with `stage`, `doc`, `reason` and, for a missing section, `section`), and nothing is written.
Without a browser planning prompt frozen for that revision it refuses with `no_handoff`, and nothing is written: Generate and Copy the prompt first.
A bundle above the method evidence limit refuses with `method_capacity`.
An identical replay for the same revision and the same document hashes returns `repeated: true` and writes nothing.
Otherwise it freezes the documents byte-exactly with their hashes and returns `{method, next}`.
`method` names the idea, the revision, the record id and every document with its stage, scope, path and hash.
`next` holds the planner inputs: `next.claude` starts `/glitch-plan` and `next.codex` starts `$glitch-plan`, each carrying the exact idea trace, the frozen planning-source packet path, every document by stage, scope and path, and the per-scope binding sentence.
Run that text as the planner's input once every stage is done; on `method_docs_incomplete` fix the named gaps in the stage that owns them and run it again.
Recording after a local `register-plan` is allowed.
Unknown ideas are `not_found`, and a revision that moved on is `stale_revision`.

### Moving an idea into a workspace, and delivery

`--workspace-name` and `--workspace-path` are given together or not at all; neither means the registration above.
With both, only the living detail file `<store>/<idea_id>.md` moves, to `<workspace>/ideas/<idea_id>.md`, and nothing of it stays in the store.
Revisions (`history/<id>/rN.md`), metadata and the frozen plan evidence stay.
The store writes an immutable pointer `history/<id>/moved.md` and an `IDEAS.md` extension `glitch_idea_moves`.
Replaying the same call reports `repeated:true`. Refusals: `workspace_unavailable`, `same_workspace` (the target is the configured `default_workspace`), `target_overlaps_store`, `invalid_input`, and `home_conflict` (identical bytes already at the target are a resume, anything else is refused).

A moved or delivered idea is read-only from idea. `show` and `list` still work and carry `lifecycle` (`active`, `moved` or `delivered`), `home` and `delivered_ref`; `list` also has a `lifecycles` map. Every mutation (`exploration` including a next slice, `rate`, `assess`, `propose`, `place`, `handoff`, `record-execution`, browser saves) is refused `idea_moved` with `details.home`. The browser bridge answers 409 for `idea_moved`, `not_moved` and `delivery_conflict`. From the move on, next slices happen in the project.

`deliver idea_ID --ref TEXT --actor A` needs a moved idea (otherwise `not_moved`). The reference is one line, no control characters, 1 to 500 characters. It writes the immutable `history/<id>/delivered.md` and a `glitch_idea_delivered` index link. The same reference again is `repeated:true`; a different one is `delivery_conflict`. There is no un-deliver.

After execution, write an actual evidence receipt using the registered IDs:

```json
{
  "idea_id": "idea_ID_FROM_CAPTURE",
  "plan_id": "plan_ID_FROM_REGISTRATION",
  "attempt_id": "attempt-20260925-001",
  "status": "blocked",
  "evidence": ["Source inspection found no attention signal; saved findings at /absolute/findings.md."]
}
```

```bash
python3 "$idea_tool" record-execution idea_ID --plan-id plan_ID --path /absolute/execution-receipt.json --actor assistant
python3 "$idea_tool" doctor
```

Statuses are `succeeded|failed|blocked`. Evidence must be nonempty and grounded in actual actions. An attempt ID identifies one attempt: retries receive new IDs; an identical registration is idempotent and conflicting reuse is rejected. Keep execution receipt files at their durable paths. Registration validates identity and file integrity against the frozen accepted plan; it does not independently prove every factual claim in a receipt. Unregistered executor runs remain outside this trace.

### Bringing an idea in from another store

`import-idea --from <store> --idea idea_ID --actor A [--dry-run]` brings one idea in from another store, without opening that store.
Always run `--dry-run` first and show the operator the preview; run it again without `--dry-run` only on their yes.
The preview lists each file with its bytes and sha256, the position the idea will take (last), the sessions taken or skipped and the provenance line, and writes nothing.
Copied byte for byte: the idea's history (`history/<id>/**`), the asset evidence and blobs it links, plan evidence, and the session-recovery files whose receipts name only this idea. The idea's place in this backlog is new, so in the same write its Assess is marked to review again (one revision is added and its detail rewritten; every earlier revision stays as it was), and so is the Assess of any idea whose neighbours shift. The imported idea opens on Assess with the line "Imported idea: check its assessment and position, then accept it again."; accept Assess again on each marked idea, in the order you want, before generating a planning prompt.
Not copied: the source `IDEAS.md`, `history/backlog/*` and retained upload stages.
The idea is appended last in the target's order, with one placement whose reason reads `imported from <source> · manifest sha256 <hex>`.
The source store stays untouched: no lock, no migration, no write of any kind.
Running the same import again reports `repeated:true`.
Refusals: `id_clash` (a different idea with that id is already here), `import_unsupported` (a moved, delivered or held idea, or another workflow version), `import_session_shared`, `import_hash_mismatch` (a pinned file does not match its hash; nothing is written) and `same_store` (the source is, or overlaps, this store).

### Removing an idea

`remove-idea --idea idea_ID --actor A [--confirm]` removes one idea and everything it owns, for good.
Without `--confirm` it is a preview and writes nothing: the idea's first words, its position, and every file that would go with its bytes, sha256 and role.
Show the operator the preview; run it again with `--confirm` only on their explicit yes.
With `--confirm`, in one journaled publish: the detail, `history/<id>/**`, the linked evidence (proposals, assets, handoffs, migration copies), plan evidence, every archive view `archive/<id>/*` (it holds the origin text) and the index row go, and the order renumbers.
The asset blobs and retained upload stages no other idea links are unlinked right after that commit.
If the process dies in between, the next open of the store finishes it: every blob or stage the tombstone's manifest names that still exists, still holds the recorded bytes and is linked by no live idea is unlinked, and `doctor` reports "finished an interrupted removal".
An immutable tombstone `history/removed/<id>.md` (`<id>.2.md`, `<id>.3.md` … when the same idea was imported again and removed again) is written in the same publish, sealed read-only (0400, or 0440 in a shared store): idea id, actor, time, first words and a manifest of the removed paths with their sha256.
`IDEAS.md` pins each tombstone's sha256 in its `glitch_idea_removals` extension (`{idea_id, path, sha256}`), so a rewritten, deleted or unpinned tombstone makes the next open `corrupt_store`.
Placement records (`history/backlog/*`) and session receipts stay as history.
Refusals: `not_found` (also the answer to a second removal), `idea_moved`, `idea_delivered`, `unsupported_idea_version` (a held idea; the Store answers with its own sentence).
It is one step: a saved browser session of this seat that selects the idea never blocks the removal, and there is no `idea_in_use` refusal.
The Store cannot see session rows, so the launcher reads them (`remove-idea` also takes `--runtime-root`, resolved exactly as the launcher's verbs resolve it). No runtime folder means no sessions, which is not an error; a runtime that cannot be read refuses `sessions_unreadable` before anything is touched.
The preview adds `sessions_to_drop` (rows of `binding_id` and `in_use`: `true` or `false` when this seat's service answers, `null` when none runs) and, when there are any, a `sessions_note` saying that `--confirm` drops them too. Show these to the operator: their yes covers the removal and the sessions.
With `--confirm` the idea is removed first (store lock, one journaled publish, as above), then the launcher scans again, so a session saved during the removal is caught, and drops every session of this seat that selects the idea, in use or not.
If this seat's service runs, each drop is the `session-discard --confirm` road through the owner, so a live tab is ended cleanly and the service keeps running; with no service the binding record is removed directly. The session-recovery receipt stays as history, exactly as `session-discard` leaves it.
The result is the removal result plus `sessions_dropped` (`binding_` IDs only) and, only if some could not be dropped, `sessions_not_dropped`. A failed drop never undoes the removal; the start-time parking sets such a session aside at the service's next start. If the sessions could not be read after the commit the result carries `sessions_unreadable: true`.
An open tab on a dropped session gets `not_found` (session gone) on its next call.
Only this seat's sessions are visible: another seat's session on the same shared store cannot be seen, and that seat's service sets it aside at its next start (its open tab gets the store's `not_found` on its next read).
After a removal `doctor` is healthy and `list` no longer shows the idea.

## Recovery

`doctor` checks saved schema/order, registered receipt paths/hashes, frozen plan evidence and derived snapshots; unhealthy state exits nonzero. `repair-views` recreates missing derived archive views and refuses to overwrite differing existing files. When healthy, `doctor` may still carry `advisories.method_stage_missing`: one row per registered plan whose own revision ran a method stage without a record, with `idea_id`, `revision` and `source_path`. It is present only when non-empty and never fails the store. Markdown history, metadata and frozen plan files are authoritative: missing evidence fails closed and requires exact restoration from backup. Neither command repairs working source plans nor resets a corrupt store.

For a moved idea, `doctor` is unhealthy and names the path when its home file or workspace folder is missing: idea keeps no copy and cannot restore it, so restore it from your own backup. A home file edited since the move is healthy with a notice. `repair-views` never writes outside the store.

If a failure reports `committed:true`, the authoritative transaction already succeeded. Read the record and run `doctor`; repair missing views when appropriate instead of blindly replaying the mutation. Preserve corrupt state for diagnosis. Edit only the supported Markdown input fields and Notes described in the Markdown format contract. Do not fabricate replacement history, frozen plan bytes or migration evidence to make checks green.

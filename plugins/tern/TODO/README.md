# TODO for Tern

## FOR HUMANS

### Why?

See what your coding agent is doing, next to your terminal, without asking the agent to do anything.

### How?

Install [TODO](#runtime-and-rollout), then click **TODO** in the status bar.

TODO watches the pane you attach it to.
It finds the agent that runs in that pane and reads that agent's own session files.
It never writes to them and never sends anything to the pane.

The view shows up to three sections, always in this order:

1. **Glitch plan**: the plan the agent was asked to run with `glitch-execute`. A plan with a checkpoint block shows its checkpoints and tasks. A plan without one shows an outline of its title, START HERE, checkpoint headings and latest progress, marked "from the plan's text".
2. **Agent todos**: the agent's own todo list.
3. **TODO.md board**: the lane counts of the `TODO.md` board in the pane's folder, with **Open board** for a local pane.

A source that is not there is left out.
A source that fails says why, in its own section.

The plan label tells you how sure TODO is.
**Last requested plan** means the agent was asked to run that plan.
**Executing** means TODO also saw the session work on that plan afterwards.
Neither says the plan is finished.

TODO reads these agents: Claude Code, Codex, Kimi, Grok, Antigravity (`agy`), Muse, omp and OpenCode (OpenCode shows "agent detected, session not identifiable").
Some cases cannot be identified for certain, and TODO then says so instead of guessing:

- TODO reads only the agent in the pane's foreground. A background run or a sub-agent is never chosen.
- **Codex** and **OpenCode** in their terminal views show "agent detected, session not identifiable". Both are clients of a background service, so nothing ties the pane to one session.
- A plan typed in the middle of a sentence ("Please run /glitch-execute plans/x.md now") is confirmed differently per agent. **Claude** is confirmed when it runs the `glitch-execute` Skill with the same argument. **Grok**, **Antigravity**, **omp** and **Muse** are confirmed only by the agent reading the `glitch-execute` skill file in the same turn, which is weaker (for Grok: a read of the skill file in the same turn that did not fail, counted per turn, so a retried read that completes still confirms it; a read that failed does not): the read shows the prompt held the token, not that the plan is the one asked for. Such a plan shows with the source `skill_read`. Two tokens in one prompt, or a token after "don't", "do not", "never" or "not", show nothing. Under another account a plan with only that weak confirmation is **not opened**: TODO shows its path as typed with "Requested in the prompt — not opened for another account (<account>)." **Codex** and **OpenCode** show no plan.
- When an agent other than Claude has no todo list yet, or an empty one, the section says "No todo list in this session yet."
- **Codex** shows **Executing** only from structured evidence: a command given as an argument list, or an `apply_patch` call, that names the plan. A shell command line is never parsed.
- **Kimi** is exact only during a turn. After the turn it shows the last session it saw, labelled "last seen during a turn".
- Agent bridges (ACP) that run inside a pane are not shown in this version. How a chat started with `tern acp` can be shown is still open.
- TODO refuses any symbolic link in a path it reads. A session file or plan reached through a link shows an error instead of its content.

**Linux only in this version.**
On macOS and Windows the agent and plan sections say "Agent tracking is Linux-only in this version", and the `TODO.md` board section still works.
Mac and Windows are not qualified.

If your agent runs as another account than Tern, turn on **Read agents that run as another account** in TODO Settings.
It is on by default. With no sudo right for the account, `sudo -n` fails at once and the view says so; it never asks for a password. Most installs never need the reader.
It also needs a one-time step by an administrator: the reader install (`bin/install_reader.py`, see [Runtime and rollout](#runtime-and-rollout)). Under another account, an agent whose session records no working folder (Antigravity, `agy`) shows a relative requested plan path as typed ("Requested in the prompt"), not the plan itself; a folder-held version is planned as a follow-up.
TODO then uses `sudo -n`, which never asks for a password; if sudo refuses, you see a plain message.

TODO 0.11.0 drops views saved by 0.10.x, with a one-time notice.
If the view says "Waiting for the first read of this pane" and stays that way, the window you view from is older than 0.11.0.
Update TODO to 0.11.0 or later on that computer.
The agent-side steps of 0.10.x are gone: nothing needs to run in the agent any more.

### Screenshot

![TODO shows the Tern plugin bugfixes plan with the README rework checkpoint selected and its tasks below.](assets/screenshots/todo.png)

---

## FOR AGENTS

The human guide ends here. This reference is written for agents.

[Install and update](#runtime-and-rollout) · [How TODO watches a pane](#how-todo-watches-a-pane) · [Plan schema](#plan-schema) · [Verification](#verification)

TODO is passive.
It never writes to an agent's files, never sends input to a pane and never edits a plan.
Nothing in an agent, a skill or a hook has to cooperate with it.

### How TODO watches a pane

Each pane is attached through the session list in TODO Settings (shown while board sync is On), or directly when the current tab has one eligible pane.
Every 2 seconds while a window shows the TODO pane, the host runs `bin/watch.py` for the attached pane.

1. **Pane to agent.** The host gets the pane's child process with `tern process <session>/<pane> --json`, then walks down to its descendants (Linux `/proc`). The agent is the one recognised process whose own process group is the foreground group of its terminal. A recognised process started by another recognised process is never chosen. No match shows "no agent recognised". Two or more matches show "ambiguous" and list them. Nothing is picked by order.
2. **Adapter.** One adapter per CLI in `bin/adapters/` (`claude`, `codex`, `kimi`, `grok`, `agy`, `muse`, `omp`, `opencode`) has three jobs: `identify` the process, `locate` its live session with that CLI's own evidence, and `read` the todo list and the plan path. An adapter that cannot prove which session belongs to the process answers `unknown`, never the newest file. The contract is in [bin/adapters/CONTRACT.md](bin/adapters/CONTRACT.md).
3. **Plan path.** Only trusted records count: a command the user typed at the start of a prompt (`user_command`), the CLI's own record carrying the operand, a Claude Skill call whose argument equals the typed one (`user_text`), or the weak form `skill_read`: a mid-sentence token that the CLI's own records back with a read of `glitch-execute/SKILL.md` in the same turn. What counts as the read is the evidence each parser uses: Grok, per turn (from a real user prompt to the next one or the turn end): a `read_file` call for the skill file with a read update of the same tool call id and no failure for that id in the turn, so one read that completes confirms the token even if another read failed; agy, a `read_file` call in a planner step whose status is explicitly `DONE`; omp, a toolResult starting `[Skill file:`; Muse, a `skill_read_observed` event in the same run. A prompt-text operand must also look like a plan path (a `.md` name without control characters), or nothing is shown. The latest confirmed one after the latest session boundary (such as `/clear`) wins; an unconfirmed mention never ends the search. Relative operands resolve against the working folder the session records. Under another account, a relative operand that cannot be resolved because the session records no folder is shown as typed and never opened (an absolute operand without a folder stays unresolved). A plan the user picked by hand always wins over an unconfirmed mention (the mention is a weak signal and shows only when nothing was chosen). Relative plan touches (the "Executing" label) resolve against the agent's working folder, with `..`, URLs and empty folders refused. A touch counts only when the call's own successful result proves it (Grok: a `completed` update for the call; Muse: a `tool_result_batch_committed` entry for the call with no failure), and a call with a failed or missing result gives no "Executing".
4. **Reader.** `bin/reader.py` reads the session files read-only, with bounded reads from the end of the transcript, and prints a closed JSON shape: a status, the todo items (text and state), and the plan path and view. It never prints transcript text, tool output or prompts. Statuses are `ok`, `ok_empty`, `no_agent`, `ambiguous`, `session_unknown`, `format_changed`, `sudo_refused`, `sudo_not_enabled`, `reader_missing`, `not_supported_os` and `error`. A changed file format shows `format_changed`, never an empty list that looks valid.
5. **Same account or another.** When the agent runs as the same account as Tern, the host runs the reader directly. When it runs as another account, the setting is On and the owner is not root, the host runs `sudo -n -u <owner> /usr/local/lib/tern-todo/reader/reader.py --pid N --birth B --adapter A`. The installed reader is its own executable: its first line is `#!/usr/bin/python3 -IS`, so no interpreter or flag appears in the sudo command. The arguments are data only, and the reader parses them itself. `sudo -n` never prompts. The reader refuses uid 0.

Todo states are normalised to `pending`, `active`, `done`, `blocked` and `cancelled`.
Claude Code keeps tasks in `~/.claude/tasks` only when its todo tools are on; without them the Claude section says "this agent keeps no todo list".

### Status bar, settings and boards

The **TODO** status segment runs **TODO: Open** (`plugin.todo.open`). Only the current tab counts toward direct opening. Closed, parked, disconnected and ineligible panes cannot be chosen automatically. The Command Palette (`Ctrl+Shift+P`) also offers **TODO: Open Settings** (`plugin.todo.settings`) and **TODO: attach to this panel** (`plugin.todo.show`). When the **Plugin segments** widget is absent, the first window start asks once per installation whether to add it.

The sources are additive. The agent's own todo list always shows. The settings pane has these fields:

1. **Do you use Glitch?** Off by default. It controls whether a detected plan is shown and synced.
2. **Sync Glitch Plan to Tern Board?** Only with Glitch On. One-way sync, Off by default. Settings show the board name and an **Open board** control after sync, or the condition preventing sync. While it is On, the list **Sync this session's plan to the board:** appears below all the settings and offers the live agent sessions (not plain terminals). Closed, parked or ineligible sessions never appear, and the choice is checked again right before TODO attaches, opens a board or syncs.
3. **Show the session's folder as a Tern Board?** On by default. It adds the `TODO.md` board section to the pane. A local pane uses the window's live board; the counts are marked "partial" when the board is larger than what was read. A remote pane gets a bounded summary read on its own host. **Open board** needs a local session.
4. **Read agents that run as another account?** On by default. See [cross-account reading](#cross-account-reading).

Every TODO view has a small **Settings** button at its top right that opens TODO Settings, so the fix for a message never hides in the status bar or the Command Palette. A message that needs a setting has its own button: when the agent runs as another account and reading it is off, **Turn on** under the message switches **Read agents that run as another account?** on in one click. A sudo refusal shows text only, because turning the setting on does not fix it.

When no plan is detected, **Browse plans** lists readable checkpoint plans on the pane's host. Such a manual choice is labelled "Chosen by you"; a detected plan wins over it.

Settings are stored in the plugin's own key/value store with closed validation and safe defaults.
Every read is checked against an attachment generation: a result that arrives after the attachment, the session or a setting changed is dropped, and the view is cleared before the next read.

#### Board sync (Glitch to Tern, one way)

With sync On, TODO keeps one managed board per stable plan (`<plugin data>/boards/<plan_id>.md`) with the lanes Pending, Active, Blocked and Done. Every checkpoint, task, file change, step and validation check is a card. A card's identity is its canonical id, kept in a `todo-id-<id>` tag, never its title or a native card id, so renames update in place and re-reading a plan changes nothing. Reordering changes nothing on the board. Changing a state moves the card to its lane. An entity removed from the plan has its managed card removed. A different plan id gets a different board; the old board is left alone. Cards without a `todo-id-` tag are never touched. Turning sync Off stops all writes and leaves the cards where they are; there is no cleanup.

**Size limits.** A plan can hold up to 500 checkpoints, tasks and items for viewing. A plan syncs to a board only up to **250** of them (`MAX_SYNC_ENTITIES` in `lib/board_sync.luau`). Above 250, sync is refused with a visible message in TODO Settings, nothing is written, and the plan view still works. The reason: Tern reads at most 500 cards from a board and cannot page, so two windows that both write a complete copy of the plan must still fit in one read. Then every duplicate is visible and the ordinary repair removes it. Your own cards on the board count toward the same 500-card read. When a read is cut short, TODO writes no new card and reports it; it only removes managed cards it can see to be duplicates or no longer in the plan. Tern's typings promise no card order inside a lane, so TODO never assumes its cards are read before yours. TODO never removes a card by counting. In a rare case where a closed window's board write lands very late, one duplicate card can remain visible until the next plan change or window reload. Tern edits never write to the Glitch plan. The synced board is a file in the plugin's data folder on the computer that runs the window, so the settings list offers the same sessions with sync On or Off. Board sync works when the session runs on another machine than this window: the host draws the plan it detected into one hidden node of its own pane, and this window reads that node through the pane surface (the same way for a local session), so no machine's plugin store is shared. A plan whose JSON is over 60000 bytes is never sent cut: the pane says it is too large. If a remote session's plan cannot be read, the pane says `Board sync for this session works only when the session runs on this window's machine.` **Open board** opens `TODO.md` in the session's folder through `cx.board`, which is desktop and local only, so it is offered for local sessions only.

### Plan schema

`schema` 2 nests `checkpoints[] -> tasks[] -> items[]`. Checkpoints carry `id`, `text`, `state`, optional `reason` and optional `tasks`. Tasks carry the same fields and optional `items`. Items carry the same fields plus `kind` (`file`, `step` or `validation`); a `file` item also carries its `path`. `schema` 1 (checkpoints only) stays valid and readable. Ids are lowercase, unique across the whole plan and stable; the nesting itself is the parent link, so a parent reference cannot dangle. Several entities may be `active` at once (parallel builders); every one shows as active. `current` is optional: it is null or names one `active` or `blocked` entity, and a plan whose `current` names a pending, done or unknown entity is refused. A blocked entity needs a reason. Bounds: 30 checkpoints, 20 tasks per checkpoint, 30 items per task, 500 entities in all, 240 characters of text, 400 of reason.

### Cross-account reading

Tern and an agent can run as different accounts. The Blastworks estate does this with `sudo -iu <seat>`. Files the agent writes are then not readable by Tern. Most installs never need this.

1. An administrator installs from a root-owned clone of the release, so that root never runs or copies files the viewer can change: `sudo git clone --branch <tag> --depth 1 https://github.com/blastworksai/tools /usr/local/src/tern-tools`, then `sudo python3 -I -S /usr/local/src/tern-tools/plugins/tern/TODO/bin/install_reader.py --source /usr/local/src/tern-tools/plugins/tern/TODO/bin`. The installer refuses a source that is not root-owned and not writable by group or others. It byte-copies a fixed list of reader files to the root-owned folder `/usr/local/lib/tern-todo/reader/` (`reader.py` 0755 with a `#!/usr/bin/python3 -IS` first line, the other files 0644), prints their sha256 and prints one sudoers line. It never edits sudoers.
2. The administrator pastes exactly that printed line with `visudo`. It allows that one root-owned file, with no arguments, for the named agent accounts, never root.
   The line works on classic sudo and on sudo-rs.
3. Turn on **Read agents that run as another account?** in TODO Settings.

Run the clone and install steps again after every TODO update. While the installed files differ from the plugin's own copies, TODO shows `reader_missing`.
Under sudo the argv carries no session hint and no Glitch root argument (data only: pid, birth, adapter): an idle Kimi session under another account shows "session not identifiable", and plans resolve from the agent's own folder.
If sudo refuses, TODO shows: "This agent runs as <owner>, and sudo refused the read. Reading another account's session needs the TODO reader installed and allowed for sudo. See TODO Settings."

### Scope

Interactive sessions only. TODO displays what the agent and the plan already say. It never interprets dated prose as task completion, writes a plan, sends an agent prompt, adopts another task or grants release or deployment authority.

A failed read clears the previous success and shows the reason. A view never leaves a blank panel or stale successful checkpoints.

### Plan files

A plan with a valid checkpoint block (see [Plan schema](#plan-schema)) shows its checkpoints. A plan without one shows an outline from its text. The outline is never mistaken for checkpoint state.

Example (the helper generates a fresh stable plan id):

```sh
todo template --title "CSV import" --step "Implement the parser" --step "Prove the import" --step "Review and land the change"
```

Use the installed package's absolute `bin/todo` path (`bin/todo.cmd` on Windows), or an optional PATH shortcut, for this CLI example; the Tern installer does not add a command to PATH.

Canonical plan files use UTF-8 with LF or CRLF line endings. The reader never rewrites their bytes. The command prints a fenced JSON block between `<!-- TERN-SESSION:START -->` and `<!-- TERN-SESSION:END -->`; the plan's writer places it through its normal write path. Stable ids survive description and reordering changes. The view never edits these fields.

`todo source --plan /absolute/PLAN.md` reads and validates one plan directly.

### Platform and account boundaries

Agent tracking is qualified on **Linux only** in 0.11.0. On macOS and Windows the agent and plan sections show "Agent tracking is Linux-only in this version", and the `TODO.md` board section still works. Mac and Windows locators are a follow-up.

Never work around an account or path boundary by copying plans, changing plan or folder permissions, or forwarding Tern or agent sockets. The only cross-account road is the installed reader with `sudo -n`.

The reader opens only regular files, without following links, under each CLI's own home folders and the resolved plan path. It caps every read and re-checks that the process id and birth still name the agent before and after reading. Its output never carries raw arguments, error text or file text.

### Runtime and rollout

TODO requires **Tern 0.9.22 or later** on the server and client. Python 3.11 or later is needed on the machine where the agent runs. [Validation record](docs/VALIDATION.md)

Install the reviewed package with Tern's ordinary installer:

```sh
tern plugin install /absolute/path/to/TODO
```

#### Update

Run **TODO: Check for updates** from the command palette. When a newer version is on GitHub, **TODO: Update** installs it in place: it checks the release's requirements and asks first, and can also update connected remote hosts. Tern then reloads all its plugins, and your settings carry over. If ORCH+ is running a controller, run **ORCH+ Reconnect** afterwards.
After an update, quit Tern fully and start it again on every computer you view TODO from. A reload alone does not restart the window's background loop, so the Settings and Turn on buttons, Open board and board sync stay idle until the window starts again.

The preview is not a pinned commit. Installation checks the actual package, requirements and load evidence; a different installed version is not the preview's success. If reload or missing process evidence leaves an uncertain result, use **TODO: Resolve update outcome**. It never repeats the install, and resolving as unverified does not certify success. A positively running installer cannot be overridden.

A copy installed before the updater existed needs one manual update:

    tern plugin install --force github.com/blastworksai/tools/plugins/tern/TODO

A linked development checkout (`tern plugin link`) is never updated by the plugin; `git pull` it yourself.

Plugin ID is `todo` and its displayed name is **TODO**. Install on the actual session host and client. The runbook covers rollout, the cross-account reader and removal of the old companion. [Rollout runbook](docs/RUNBOOK.md)

### Verification

From the TODO folder:

```sh
python3 -m py_compile bin/*.py bin/adapters/*.py
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p '*test.py'
python3 tests/todo_smoke.py --contracts-only --evidence /absolute/private/evidence.json
python3 tests/redact_gate.py
```

The smoke run uses a disposable Tern daemon and touches no live configuration or provider. Check that `/var/lib/blastworks-backup-window/open.json` is absent before a heavy run. See [docs/VALIDATION.md](docs/VALIDATION.md) for the exact commands and the Level 1 analyzer.

Adapter tests run against fixtures taken from real session files of synthetic plans. Every adapter has a drift fixture that must give `format_changed`, and a redaction gate checks that no fixture or output carries a secret.

The package contains only its active implementation and tests. Upstream legacy request, reminder and orphan-management code is not included.

TODO is adapted from [Felipe Carneiro's session-list](https://github.com/felipevdc1/tern-session-list), MIT.

### Attribution

Original plugin/native-checklist approach: Felipe Carneiro (`felipevdc1/tern-session-list`), MIT, based on f5920de0cc1018fa9814e5f0c6cca83a7ddf34dc. Original LICENSE remains. Explicit checkpoint reader, local/SSH source path and workflow contract: BlastworksAI, MIT. This fork does not claim independent origin of the native checklist design.

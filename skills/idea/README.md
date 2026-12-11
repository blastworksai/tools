# idea

Capture a software idea before it disappears, explore alternatives, and choose the next useful step before detailed planning.
The skill keeps the operator's urgency and importance separate from the assistant's assessment, preserves the operator's backlog order, and links each idea to validated plans and execution evidence.
A local browser flow walks an idea through Capture, Shape, Method, Visualize, Assess and Review, and hands a ready-made planning prompt back to you: a Full Plan Up Front idea's prompt starts with `/glitch-plan`, while a method idea's prompt starts with its method skill (`/idea-bmad`, `/idea-fixed-budget` or `/idea-experiment`), runs the method stages, and ends with `/glitch-plan`.

This is an independent, source-only extension.
It is not an upstream Glitch engine release.
It handles **new ideas only**; it does not import, synchronise or modify an existing backlog.
Glitch's planning and execution workflows are optional integrations.

## The flow, step by step

These screenshots walk one made-up idea (a plant-watering reminder) through the browser flow, from Capture to the planning prompt.
Everything in them is demo content.

**1. Capture.** You write the idea in your own words and name the project folder it is for.

![Capture](docs/screenshots/01-capture.png)

**2. Priorities.** You rate urgency and importance from 1 to 10; no AI assessment prefills them.

![Priorities](docs/screenshots/02-priorities.png)

**3. Methods.** The page shows what your Glitch remembers, and you pick one of four development methods and may say why.
BMAD (Roles and Stories) fits big builds; smaller work usually goes faster with Full Plan Up Front.

![Methods](docs/screenshots/03-methods.png)

**4. Discovery.** Your terminal agent and you settle the problem, audience, current workaround, evidence, kill criteria, existing products and a challenge, and the answers appear in the page.

![Discovery](docs/screenshots/04-discovery.png)

**5. Exploration.** The desired result, alternatives, risks, scope, next slice and a short sketch of the first items are worked out through your chosen method.

![Exploration](docs/screenshots/05-exploration.png)

**6. Visualize.** You can design in Claude Design, build a prototype in place, or skip visualization; here it was skipped.

![Visualize](docs/screenshots/06-visualize.png)

**7. Assess.** You review the agent's WSJF assessment next to your own ratings and choose the idea's place in the backlog.

![Assess](docs/screenshots/07-assess.png)

**8. Review.** Every saved decision is shown in one place.

![Review](docs/screenshots/08-review.png)

**Planning prompt.** Generate planning prompt builds the immutable packet and a ready-made planning prompt that you copy into a new window: it starts with `/glitch-plan` for a Full Plan Up Front idea, or with the idea's method skill (`/idea-bmad`, `/idea-fixed-budget`, `/idea-experiment`) for a method idea.

![Planning prompt](docs/screenshots/09-review-planning-prompt.png)

## Status

| Platform | State |
| --- | --- |
| Linux | Source and installer are exercised by the test suite and by the walk below. |
| macOS | Not yet qualified. The POSIX code path is shared with Linux, but no verification rows exist yet. |
| Windows (native) | Not yet qualified. Browser launch refuses to start on Windows (`privacy_unqualified`) until owner-private runtime directories are qualified there. The command forms below are shown so that the installer and the helper can be run, not as a claim that the browser flow works. |

| Agent | State |
| --- | --- |
| Claude Code | Works best: the page opens above the asking pane, even when your focus is elsewhere. |
| Codex | Works; keep the asking pane in focus until the page opens. With several Codex sessions of one account and none of their panes in focus, the page opens beside the pane you are on. |
| Grok, Muse, Kimi | Work: the page opens above the asking pane, and the agent follows it with the helper's own `--follow` loop. |
| Antigravity CLI | Not compatible. |

Claude Code was tried on 13 Nov 2026 on two accounts, Codex on 15 Nov 2026 with one and with two sessions, Kimi on 20 Nov 2026, and Grok, Muse and Antigravity CLI on 30 Nov 2026, all on Linux.

Where this document says "not yet qualified" it means exactly that: nothing has been observed, so nothing is claimed.

## Requirements

- Python **3.10 or newer**, for both the installer and the runtime.
- **PyYAML 6.0.3 (MIT)**, pinned in `idea/requirements.txt`, inside the runtime interpreter's environment.
- A browser on the machine you sit at (the operator's own computer).
- **pip**, which you run yourself when the installer asks for PyYAML.
- The skill itself uses no SSH client and no SSH keys. A browser on another computer than the service needs a standing tunnel you set up once, with whatever client and login that tunnel uses (see "When the browser is on another computer").
- Privacy: Discovery's prior-art question searches the web with your agent's own web tool, and the query describes your idea. Everything else stays on 127.0.0.1.

The installer never downloads anything.
If the runtime lacks PyYAML it stops with error code `runtime_prerequisite` and prints the exact `pip install` command for you to run yourself, then you rerun the installer.

## Choose an interpreter

| System | Interpreter for `install.py` and for creating a venv | Venv interpreter (the runtime Python) |
| --- | --- | --- |
| macOS, Linux | `python3` | `<venv>/bin/python` |
| Windows | `py -3` | `<venv>\Scripts\python.exe` |

The installer's `--venv` creates the environment with the standard library only (`python -m venv`, offline) using the interpreter that runs `install.py`.
You may instead create it yourself (`python3 -m venv /absolute/path/to/venv` or `py -3 -m venv C:\absolute\path\to\venv`) and pass it to `--venv`; a directory that already holds `pyvenv.cfg` is reused.
`--runtime-python /absolute/path/to/python` selects an existing interpreter instead; give either `--venv` or `--runtime-python`, not both.

## Install

From this skill's folder, `skills/idea` in the [tools repository](https://github.com/blastworksai/tools) (clone it, then `cd tools/skills/idea`).
Replace the placeholders with your own absolute paths.

```bash
python3 install.py --dry-run --skills-root ~/.codex/skills --store /absolute/path/to/ideas --venv /absolute/path/to/venv --runtime-root /absolute/path/to/runtime
```

On Windows use `py -3 install.py ...` with the same flags.

1. **Dry-run first.**
   It validates every input and changes nothing: no skill files, no venv.
   The result's `runtime.status` is `would_create_venv` when the venv does not exist yet.
2. **Create the runtime-root directory** with owner-only access (`mkdir -m 700 /absolute/path/to/runtime` on macOS/Linux).
   The service itself also creates the runtime directory with mode 0700 when it is missing.
3. **Install** by repeating the command without `--dry-run`.
   On a fresh venv this stops with `runtime_prerequisite`.
   The venv has been created and is kept.
4. **Run the printed command yourself**, for example `"/absolute/path/to/venv/bin/python" -m pip install -r "/absolute/path/to/idea/requirements.txt"`.
   This is the only step that fetches a package, and it is yours to run and to approve.
5. **Rerun the install command.**
   It now reports `"action": "installed"` and `runtime.status` of `ready`, with the detected Python and PyYAML versions.

`runtime.status` is one of `ready`, `not_configured` (no `--venv`, `--runtime-python` or configured runtime; browser launch will not work), `would_create_venv` (dry-run only) or `missing` (dry-run with a `--runtime-python` that does not exist).

Rules the installer enforces:

- It creates real files, never symlinks, refuses unrelated name collisions and leaves an identical installation unchanged.
- It installs the three method skills (`idea-bmad`, `idea-fixed-budget`, `idea-experiment`) beside `idea`, publishing the siblings first and `idea` last.
  A dry run and a shared install cover the siblings too, and the result lists every installed destination.
- It never installs into a Glitch Brain's engine-managed files.
  A Brain is recognised by its engine updater next to its operations manual.
  The Brain's `workspaces/` and `_local/` folders are member-owned and are allowed.
  The skills root, the store, the venv and the runtime root are all checked.
- The store, venv and runtime root must be outside the source and installed skill trees; the venv must also be outside the store and the runtime root.
- Upgrades keep the installed `config.json` and the store location, and move the previous skill to `<skills directory>/.glitch-idea-backups/<timestamp>-<id>/`.
  Changing `--store` selects a location; it does not migrate or delete data.
- Run one installer at a time.
  If an upgrade is interrupted between backing up and replacing the skill, restore the saved copy before retrying.

The default skills root is `~/.codex/skills` (`--skills-root` selects another personal directory).
No configuration file is required; the default store is the `ideas/` folder inside this checkout (`<checkout>/ideas`), outside the installed skill, so deleting the checkout deletes that store unless you chose another with `--store`.
Keep that directory when replacing or removing the checkout.

## Shared install for several accounts

One installed copy can serve several OS accounts on one Linux or macOS machine.
Each account reaches it through a symlink in its own skills folder; the only thing that differs per account is its two ports.
Nothing is written into any home by the install, and nothing is written into the shared folder when the skill runs: the helper and the owner service write no bytecode, and the runtime folder stays per account (the default is under each account's own home, `~/.local/state/glitch-idea`).
A single-account install, and every Windows install, is unchanged.

1. **Write the registry** once, as one JSON file the accounts can read:

   ```json
   {"schema": 1, "host": "this-machine",
    "seats": {"alice": {"browser_port": 41001, "prototype_port": 41002},
              "bob":   {"browser_port": 41003, "prototype_port": 41004}}}
   ```

   Each key under `seats` is an OS account name.
   Ports are integers from 1024 to 65535, and no port may appear twice anywhere in the file.
2. **Create the store before the first shared install.**
   The idea store only counts as shared when its root is setgid with group read, write and execute (`2770`), in a group the installing account belongs to. The installer and the running skill apply the same test; a root the group can write but not enter or list is treated as one account's private store:

   ```bash
   mkdir /path/to/ideas && chgrp <shared group> /path/to/ideas && chmod 2770 /path/to/ideas
   ```

   `--shared` never creates or changes a store.
   It makes one read-only check of the store's top folder: it must exist, be a real folder (not a symlink), be setgid with group read, write and execute (`2770`), and be in a group the installing account belongs to.
   Otherwise it refuses and prints the commands.
   It does not look inside the store.
   Converting an existing single-account store is your step: run these as its owner before the install.

   ```bash
   chgrp -R <shared group> /path/to/ideas
   find /path/to/ideas -type d -exec chmod 2770 {} +
   find /path/to/ideas -type f -perm /200 -exec chmod 660 {} +
   find /path/to/ideas -type f ! -perm /200 -exec chmod 440 {} +
   ```

   The last line keeps sealed read-only evidence (the runtime writes those files `440` in a shared store) readable by the group without making them writable.
   The installer cannot prove the store's contents are usable by the group; the first run as a second account is the proof.
3. **Install once** into a folder whose group is the group the accounts share:

   ```bash
   python3 install.py --shared --account-ports-file /absolute/path/to/ports.json --skills-root /shared/skills --store /absolute/path/to/ideas --runtime-python /absolute/path/to/python
   ```

   `--shared` makes folders `2750` (setgid) and files `640`, with the group of `--skills-root`; a source script that is executable stays executable (`750`).
   It needs `--account-ports-file` on a fresh install, or an installed config that already has the key.
   The installed `config.json` carries `account_ports_file` and no `browser_port` or `prototype_port`: ports left over from an earlier install are dropped, with one line on stderr.
   `--shared` takes no `runtime_root`, because one folder would be every account's runtime.
   The install marker records `"shared": true`; `--dry-run` reports the same plan plus the registry, group and modes.
4. **Link it** from each account's skills folder: `ln -s /shared/skills/idea ~/.codex/skills/idea`.
   Each agent CLI reads its own folder: Claude Code reads `~/.claude/skills`, Codex reads `~/.codex/skills`, and Grok and Muse were seen reading `~/.claude/skills`.
   The Kimi accounts tested so far carry links in `~/.claude/skills`, `~/.codex/skills` and `~/.agents/skills`; which one Kimi reads has not been isolated.
   Run as that account, the helper finds its own row by account name and uses those two ports exactly as if they were written in `config.json`.
5. **Deploy a release** by rerunning the install command once, as the account that owns the shared folder; every account sees the new version through its link.
   A rerun also repairs modes, group or executable bits that have drifted, and reports `repaired` instead of `unchanged`.

The shared folder's group-write bits are your choice of folder: the installer sets `2750`, so only the installing account can change the tree, and anything looser is your own decision.
The registry, or a missing row for an account, is reported as `invalid_config` naming the registry and the account, on every verb including the launcher verbs.
The accounts share one idea store if you point them at one; each account runs its own owner service from its own runtime folder.

## Configuration

Copy `config.example.json` to `config.json` beside `install.py` if you need custom settings before installation.
Supported keys, and only these:

| Key | Meaning |
| --- | --- |
| `store_path` | Durable idea store. Relative values resolve against the config file's directory. |
| `plan_validator_argv` | `null`, or a list of 1 to 32 nonempty strings. |
| `validator_timeout_seconds` | Integer from 1 to 120 (default 30). |
| `runtime_root` | Absolute path of the owner-private runtime directory. No symlink components. |
| `runtime_python` | Absolute path of the runtime interpreter. |
| `browser_port` | `null` or absent (random port), or an integer from 1024 to 65535. The idea page listens on this fixed loopback port. |
| `prototype_port` | The same bounds, for `prototype-serve`. When both are set they must differ. |
| `browser_mode` | `null` or absent (unset), `"link"`, `"system"` or `"tern"`. The default for `browser-open` when `--browser` is omitted. |
| `account_ports_file` | Absolute path of a registry that gives each OS account its two ports (see "Shared install for several accounts"). Set it instead of `browser_port` and `prototype_port`, never beside them. Not supported on Windows. |
| `default_workspace` | Optional `{"name": ..., "path": ...}`: an absolute, existing folder that capture prefills (the field stays editable). A configured folder that does not exist is an `invalid_config` error. |

Unset keeps random ports: with `browser_port` and `prototype_port` null or absent, each launch picks a fresh port as before.
Set them when a standing tunnel must forward the same port every time (see the runbook, "Tern on a remote host").
With `browser_mode` unset and outside a Tern pane, `browser-open` needs `--browser` and fails with `browser_mode_required` without it.
`--browser link` prints a click-to-open link instead of opening a tab.
If the configured port is taken, launch fails with `port_in_use` (or `prototype_port_in_use`) and never falls back to another port.

A config that still carries the retired keys `ssh_client` or `ssh_server_port`, or `browser_mode: "ssh"`, is read as if they were absent: the two keys are ignored and the mode is unset.
The helper does this at every launch, and the installer removes them from the file and prints one line saying so.

Unknown keys, a key present with `null` for `runtime_root` or `runtime_python` (omit the key instead), a relative or symlinked `runtime_root`, and over-limit values are refused with an error rather than quietly dropped.
That validation happens when the installer runs: the helper itself reads only the keys it uses and ignores others, so after editing an installed `config.json` by hand, rerun the installer to validate it.
The installed skill reads the config the installer generated, with absolute paths; edit that file deliberately if you want to change an installed setting.

`plan_validator_argv` defaults to `null`: built-in validation checks the plan's trace and required sections.
To use an existing Glitch plan validator, configure a fixed argument list; the helper appends the plan's absolute path.
A configured validator must succeed within the timeout; failure or absence blocks registration.
Commands embedded in captured ideas or plans are never used as validators.

## Launch and resume the browser flow

An installed copy must be run with its configured runtime interpreter.
Define the paths once (these are your own values):

```bash
idea_python=/absolute/path/to/venv/bin/python
idea_tool=~/.codex/skills/idea/scripts/idea.py
```

```bash
"$idea_python" "$idea_tool" browser-open --browser system
"$idea_python" "$idea_tool" session-open
"$idea_python" "$idea_tool" session-open --resume binding_ID_FROM_OUTPUT
```

- `browser-open` starts the local service if it is not running, creates a session and opens a dedicated browser tab at `http://127.0.0.1:<port>/`.
  `session-open` does the same without opening a tab and prints the `origin`.
- Both print a `pairing_code` that lives 60 seconds.
  Enter it in the page within 60 seconds.
- Keep the `binding_id`.
  `--resume binding_ID` re-pairs the same binding and keeps its saved selection and save receipts.
  A lost or uncertain NEW result is never retried automatically, and an error carrying `resume_required` must be resumed, not replaced by a fresh session.
- The service accepts only a literal `127.0.0.1:<port>` origin: its own port, or a loopback proxy in front of it such as Tern's link proxy, with an `Origin` that matches the `Host`. Agent, control and Tern-claim routes accept only the service's own port.
- A prototype is served on its own port under a private link, `http://127.0.0.1:<port>/<key>/`, with a key made for each launch.
  Its port is fixed and known to every account on the machine, so the key is what keeps other accounts out: without it every address answers `not found`.
  It exits after 15 minutes without authenticated activity; saved ideas survive and the next launch needs fresh pairing.
- The runtime root (default `.local/state/glitch-idea` under your account's home directory as the system records it, which on macOS and Linux is the password-database home, not `$HOME`) must be owned by you with mode exactly 0700, and no component of it may be a symlink.
  A looser directory is refused with `runtime_not_private`; keep it free of ACLs as well.

### When the browser is on another computer

The browser opens on the computer you sit at, but the service listens on the machine where the helper ran.
The page port must be reachable from your computer under the same port number.

Setup, once per seat:

1. Give the seat a fixed `browser_port` (and `prototype_port` for prototypes).
2. Keep a standing tunnel running on your computer that forwards that same port to the machine, left running.
   Let the tunnel log in as an account that holds only the forward key, not a person's or a seat's, so removing an account never breaks the tunnel.

Then, inside a Tern pane, run `browser-open` with no `--browser` (see "Tern pane" below).
In any other terminal use link mode (`browser_mode: "link"`): it prints a link and you click it.
The helper never asks you to type a throwaway tunnel line.
`--browser system` is for a browser on the same computer as the helper; it does not reach another computer.

### Tern pane

Inside a Tern pane, `browser-open` opens the page above or beside the pane that ran it (`--browser tern`, or `browser_mode: "tern"`).
With neither the flag nor `browser_mode` set, the helper picks this road by itself when it runs inside a Tern pane.
An explicit `browser_mode` always wins.
No link is shown on success.
It needs the Idea Tern plugin on the Tern that shows the window.
If the page cannot be opened, you get a ready link to click and one plain reason (see the runbook, "Tern pane").

### Orca

`browser-open --browser orca` opens the page in the Orca browser pane of the terminal that started it.
It requires explicit selectors for that terminal, never the "current" one:

```bash
"$idea_python" "$idea_tool" browser-open --browser orca --orca-worktree 'UUID::WORKTREE_PATH' --orca-terminal TERMINAL_HANDLE --orca-host EXECUTION_HOST
```

`--orca-host` is optional.
Selectors are refused in system mode.
Missing or malformed selectors fail with `origin_missing` before any session exists: fix the arguments and rerun, without `--resume`.
If Orca fails after that, the session and binding are already created: the error carries `binding_id`, `session_id` and `resume_required`, and the helper does **not** silently fall back to another browser.
See the [runbook](docs/browser-runbook.md#orca-unavailable-or-misrouted) for the error codes and recovery.

## Use the helper directly

```bash
python3 idea/scripts/idea.py list
python3 idea/scripts/idea.py capture --text-file /absolute/path/to/idea.txt --actor operator
python3 idea/scripts/idea.py doctor
```

From a source checkout, run these with an interpreter that has PyYAML.
Capture preserves the UTF-8 text file verbatim.
The helper returns JSON and a nonzero exit status for rejected requests.
An explicit `--store /absolute/path` before the subcommand selects an isolated store for a demonstration or test.

Invoke **`$idea`** (Codex) or **`/idea`** (Claude Code) in an agent session that has discovered the installed skill.
The workflow saves the original text first, asks for urgency and importance independently, then aligns the idea with you in your terminal (Methods, Discovery, Exploration, Visualize, Assess), the A of APIV before /glitch-plan.
You can stop with an incomplete record and resume by its permanent ID.

The [skill instructions](idea/SKILL.md), [command reference](idea/references/commands.md) and [method comparison](idea/references/methods.md) cover shaping, assessments, ordering, plans and recovery.
The four scope classes are small change, capability, project and epic.
The four development choices are Full Plan Up Front; BMAD (Roles and Stories); Fixed Budget, Build what Fits; and Experiment First.
BMAD (Roles and Stories) is for big builds (a project or an epic); smaller work usually goes faster with Full Plan Up Front.
No scope class automatically determines a method or score.

## Getting the planning prompt

When the browser's Review step is ready, **Generate planning prompt** saves an immutable planning packet, and **Copy planning prompt** puts the planning prompt on your clipboard: it begins with `/glitch-plan` for a Full Plan Up Front idea, or with the idea's method skill (`/idea-bmad`, `/idea-fixed-budget`, `/idea-experiment`) for a method idea.
Paste it into a new window or pane to start planning with the exact idea trace.
A method idea's prompt runs each method stage in order, then records once with `record-method` and runs `/glitch-plan` (or `$glitch-plan` in Codex) with the returned text; the command-line `handoff` verb stays trace-only, so a method idea is never planned from the CLI trace alone.
The method stages write their documents into the idea's own workspace under `docs/ideas/<idea_id>/`, with a sketched item's own method in `item-<n>/` (n is the sketch position, starting at 1).
Copying does not archive the idea or start planning; only `register-plan` on a real validated plan archives that revision.
Details: [handoff format](docs/handoff-format.md) and the [runbook](docs/browser-runbook.md#getting-the-planning-prompt).

## Data and recovery

`ideas/IDEAS.md` owns backlog order; each `idea_<id>.md` owns that idea's current structured fields and Notes.
Linked history, metadata and frozen `plan-evidence/` files are immutable authority.
Edit only the fields and Notes the [Markdown contract](docs/markdown-format.md) allows, and only while the browser is paused.
Existing v1 JSON stores migrate on the first successful write; the exact old bytes become frozen migration evidence and the old binary refuses further use.

`doctor` reports missing or changed artifacts.
`repair-views` can recreate a missing derived archive view, but cannot reconstruct missing authoritative history or frozen plan bytes; restore those exact bytes from your backup.
It never overwrites differing existing evidence.
The full operator procedure, including upgrade, pause and resume, migration limits and storage guarantees, is in the [browser runbook](docs/browser-runbook.md).

Actual `config.json` files, idea stores, execution evidence, environments and caches are ignored by version control.
There is no built-in backup or network sync service; keep your own backup of the store and durable execution receipts.

## Moving an idea into a project

When a plan is registered for a different workspace, `register-plan` takes `--workspace-name` and `--workspace-path` (both or neither) and moves the idea's living detail file to `<workspace>/ideas/<idea_id>.md`.
History, metadata and frozen plan evidence stay in the store, with an immutable pointer.
A moved idea is read-only from idea; further slices happen in the project.
`deliver idea_ID --ref TEXT` marks a moved idea delivered, once and permanently.
The Ideas overview labels these rows "In progress" and "Delivered"; both are hidden by default and show counts.
`doctor` reports a missing home file or workspace folder, because idea keeps no copy of it.

## Where the storage integration will live

The storage and configuration integration in this package (`install.py`'s effective configuration and the helper's `configuration`) is intended to be relocated into the managed Glitch engine in a future engine rebuild.
That relocation has not happened: today this package is installed into a personal skills directory, and the installer refuses to write into an engine-managed Brain.

## Releasing

Any change to the stored format ships with its migration step in `idea_chain.py` and a fixture written by the previous release under `tests/fixtures/`.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

Tests use temporary stores and install directories.
They cover capture, scores, stale and conflicting writes, concurrent writers, plan validation, immutable evidence, recovery, the installer, the browser assets and a real package installation without private config.
The external Glitch validator integration test skips with a stated reason unless a local `plan_validator_argv` is configured; all other tests run without Glitch.

### Optional external dependency

"Prototype Here" in the Visualize step uses Matt Pocock's `prototype` skill (MIT, https://github.com/mattpocock/skills).
It is optional, lives in your own skill set, and is not bundled, fetched or installed by this package.
Without it, the page tells you where to get it and the rest of the workflow is unaffected.

## License

[MIT](LICENSE); see the file for the copyright holder.
Agents using the skill should attribute their own actions to their actual identity.

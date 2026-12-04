# TODO rollout runbook

Blastworks.ai · MIT. Use the reviewed tools release and the existing release route.
Live rollout requires separate authority for each target.

## Roll out 0.11.0

1. Confirm the native Tern daemon and the immutable TODO package approved for that machine. Python 3.11 or later must be installed on the machine where the agents run.
2. Install the package with `tern plugin install "$TODO_PACKAGE"`. Use `tern plugin install --force "$TODO_PACKAGE"` for an approved update. Preserve plugin data.
3. Reload. A view saved by 0.10.x is dropped and the pane shows a one-time notice. Attach the pane again under **Attach to**.
4. Verify in a real pane on Linux. Start an agent, open **TODO** from the status bar and check that the agent's todo list shows. Run `/glitch-execute "plans/Fixture plan.md"` (Codex: `$glitch-execute`) and check that the plan section shows with the label **Last requested plan**.
5. Check one pane in the same folder as another: each must show its own agent or "ambiguous", never the other's.
6. On macOS or Windows the agent and plan sections must say "Agent tracking is Linux-only in this version", and the board section must still work.

Nothing in 0.11.0 writes to an agent, a plan or a hook file.

## Read agents that run as another account (opt-in)

Needed only when Tern launches agents under another operating-system account, as the Blastworks estate does with `sudo -iu <seat>`.
An administrator does this once per machine and repeats step 1 after every TODO update, because TODO shows `reader_missing` while the installed reader differs from the plugin's own copies.

1. Get the release into a root-owned folder. Root never runs or copies files the viewer can change, so do not install from the plugin folder Tern uses.

   ```sh
   sudo git clone --branch <tag> --depth 1 https://github.com/blastworksai/tools /usr/local/src/tern-tools
   ```

   Use `git archive` of the tag into a root-owned folder instead if you prefer. To update, remove `/usr/local/src/tern-tools` as root and clone the new tag.
2. Run the installer from that clone as root. It refuses a source folder, file or parent folder that is not owned by root or that group or others can write.
   It byte-copies a fixed list of reader files to `/usr/local/lib/tern-todo/reader/`, never imports them, prints the sha256 of each and prints the sudoers line. It never edits sudoers.
   `reader.py` is installed mode 0755 with its first line rewritten to `#!/usr/bin/python3 -IS` (the interpreter given with `--python`); the other files are 0644.
   The host expects exactly that first line when it compares hashes, so an install with another `--python` shows `reader_missing`.

   ```sh
   sudo python3 -I -S /usr/local/src/tern-tools/plugins/tern/TODO/bin/install_reader.py --source /usr/local/src/tern-tools/plugins/tern/TODO/bin
   ```

   There is no approved-folder option. Under another account a relative plan operand resolves only against a folder the session itself records. Antigravity (`agy`) records none, so under another account it shows a relative requested path as typed ("Requested in the prompt"), not the plan; a folder-held version is planned as a follow-up.

   The installer also removes a leftover `trusted_roots.json` in the install folder (written by a preview build) and lists it under `removed`.

   Repeat steps 1 and 2 after every TODO update.
3. Add the sudoers line the installer printed, with `visudo -f /etc/sudoers.d/tern-todo-reader`. Paste exactly that line and no other.
   It names the reader file and no arguments, so it works on classic sudo and on sudo-rs, which refuses a wildcard in command arguments.
   The reader parses its own arguments. It accepts `--pid`, `--birth` and `--adapter`, plus `--hint` and `--glitch-root`, which it ignores when run as another account. Any other flag, a repeated flag, a missing required flag or a flag without a value is refused. Replace `<viewer>` with the account that runs Tern and `<agent-accounts>` with the agent accounts, never root, if the printed line shows those placeholders.
4. Turn on **Read agents that run as another account?** in TODO Settings.
5. Verify with a pane whose agent runs as another account. The sections must show that agent's todos. A refusal must show the sudo message and never prompt.

   Under sudo the argv carries no session hint and no Glitch root argument, only pid, birth and adapter. An idle Kimi session under another account shows "session not identifiable", and plans resolve from the agent's own folder.

To undo: turn the setting Off, delete the sudoers file, and remove `/usr/local/lib/tern-todo/` and `/usr/local/src/tern-tools` as root.

## After release: remove the old companion

This step needs the owner's yes, because it deletes files and edits hook settings.
Run it only after 0.11.0 is live.
The old installer is no longer in the tree. It imports its sibling modules `entry_hook` and `install_files`, and it reads `plugin.toml` two folders above itself, so extract the manifest and the whole old folder together, keeping the layout, into private scratch (mode 0700):

```sh
SCRATCH=$(mktemp -d /var/tmp/todo-old-XXXXXX)
git -C /opt/glitch/workspaces/tools archive cb7079b plugins/tern/TODO/plugin.toml plugins/tern/TODO/integrations/glitch-plan-session-view | tar -x -C "$SCRATCH"
OLD="$SCRATCH/plugins/tern/TODO/integrations/glitch-plan-session-view"
```

1. Remove the hooks with the installer's own scoped action, as each account where it was set up:

   ```sh
   python3 -I "$OLD/install_hooks.py" --root /opt/glitch --action remove
   ```

   `remove` takes `--root` (the Glitch root) and `--action remove`; `--plugin-data` is not needed. It edits the Brain's local Claude settings (`/opt/glitch/.claude/settings.local.json`, three TODO entries) and the Codex `hooks.json` of that account (`$CODEX_HOME/hooks.json`, else `~/.codex/hooks.json`). Run it once for each account whose Codex `hooks.json` it wrote, with that account's `CODEX_HOME`. Other hooks and settings stay.
2. Read back by searching the files, not with `--action check`: after a removal `check` reports "unconfigured" before it looks at any hook file. Run these for each settings file and `hooks.json` the removal touched. Each must print nothing.

   ```sh
   grep -n 'tern-todo\|entry_hook' /opt/glitch/.claude/settings.local.json "${CODEX_HOME:-$HOME/.codex}/hooks.json"
   ```

   Open each file and confirm that only unrelated hooks are left. If the removal reported conflicting edits, stop and reconcile that file by hand.
3. Only after a clean readback, delete the companion folder `/opt/glitch/_local/tern-todo/` and the scratch folder `$SCRATCH`.
4. Start a fresh agent session and confirm that it starts without a TODO hook.

The canonical plans and the TODO package data are not touched.
Removing the package itself is a separate action (`tern plugin remove todo`).

## Roll back

Install the previous package with `tern plugin install --force "$PREVIOUS_PACKAGE"`.
Do not run the companion removal before the release is accepted, because 0.10.x needs its hooks.
See the [validation record](VALIDATION.md) for the checks to repeat after a rollback.

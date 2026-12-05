# Life OS

Life OS is a Tern plugin that shows a small panel with three pages: today, week and notes.
The panel can be driven by keys or by voice commands that arrive through a shared spool folder.

## The block

The plugin defines one block, `panel`.
It has a tab strip on top, the page body below it, and a quiet status line at the bottom.
The status line reads `Listening…` while the voice assistant listens and `Heard: "<text>"` after a command.
The page bodies are placeholders with made-up content.

## Keys

- Left and Right arrows move to the previous and the next page. They stop at the first and last page.
- Up and Down arrows scroll the page body by one step. Changing page resets the scroll.
- 1, 2 and 3 show today, week and notes.

Keys and voice commands go through the same `apply` function in `apply.luau`.
`apply` is a pure module with no `tern` calls, so the tests exercise it directly.

## Voice spool

Voice commands reach the panel through a spool folder.
`voice-commands.json` lists the actions and phrases, and `SPOOL.md` describes the file format and folder layout.
A 300 ms timer in `host.luau` reads the spool through `voice_inbox.luau`.

## Tests

Run `bash tests/isolated.sh` from this folder.
It makes its own scratch folder, starts an isolated Tern daemon inside its own systemd scope, checks the plugin list, and runs every `tests/*_test.luau` file.
It refuses to run on an inherited `LIFEOS_UNDER_SCOPE` or `LIFEOS_SCRATCH`.
`bash tests/isolated.sh --e2e` also opens the panel in a real window under Xvfb and drives it through a temporary spool.

## Public repository rule

This repository is public.
Keep real names, hosts, accounts and local paths out of this plugin, its tests and its examples.
Use fictional content only.

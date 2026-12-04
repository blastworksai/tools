# TODO validation

Blastworks.ai · MIT. This file lists the commands that check TODO 0.11.0 and the gates that stay open.
Run every command from the TODO folder (`plugins/tern/TODO`).
Heavy runs (the smoke run and the full suites) start only when `/var/lib/blastworks-backup-window/open.json` is absent and they finish before the next backup start.

## Level 1: syntax and static types

Generate the Tern definitions from the installed Tern, then analyse the Luau.
Record the `tern --version` line next to the result.

```sh
tern --version
D=$(mktemp -d /var/tmp/todo-types.XXXXXX) && tern plugin types "$D" && ~/.local/share/luau-lsp/1.70.1/luau-lsp analyze --platform=standard --definitions=@tern="$D/tern.d.luau" host.luau window.luau lib/*.luau
python3 -m py_compile bin/*.py bin/adapters/*.py
```

The analysis passes when it prints no diagnostics and exits 0.
`py_compile` writes bytecode; run it from a scratch copy or delete the `__pycache__` folders afterwards, because the installed package must not carry them.

## Level 2: unit tests

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p '*test.py'
```

This runs every Python suite:

| Suite | What it proves |
| --- | --- |
| `tests/todo_test.py` | The checkpoint block reader and validator (schema 1 and 2, bounds, byte immutability), and the CLI. |
| `tests/plan_source_test.py` | Plan reading, validation and execute-path resolution. |
| `tests/process_tree_test.py` | The downward process walk, birth checks and the foreground-group rule. |
| `tests/watch_test.py` | The adapter contract for every CLI under `tests/adapters/`: identify, locate, read, closed output, a drift fixture that must give `format_changed`, cold-start and stale-pid cases. A folder with zero cases fails the run. |
| `tests/reader_test.py` | The reader installer (`bin/install_reader.py`: byte copy, no import, printed sudoers line, reader.py mode 0755 and shebang) and the reader and the cross-account road through a stub `sudo` that records its argv: `-n`, the target account, the reader path as the command (no interpreter), data-only arguments, refusal of root. |

## Level 3: integration

```sh
python3 tests/todo_smoke.py --contracts-only --evidence /absolute/private/evidence.json
```

This starts a private Tern daemon and runs the Luau suites (`tests/native_suite.luau` and the files it loads: sections, settings, host selection, watch host, plan view, board sync, attach, sync lifecycle).
It touches no live configuration or provider and reaps its own processes.
Keep the evidence file private.

## Redaction gate

```sh
python3 tests/redact_gate.py
```

It scans every fixture under `tests/adapters` and exits 0 only when there is no hit.
It prints `file:line:rule` and never the matched value.
Run it on any new fixture, log or screenshot before it is committed or shared.

## Level 4: live acceptance (Tern on Odin)

Not run by a script.
For each CLI, open a real pane, run a harmless plan, click **TODO** in the status bar and capture the stacked view with real data: Claude, Codex, Kimi, Grok, `agy`, Muse, omp and one `tern acp` chat.
Also check:

- Two panes in the same folder: each shows its own agent or `unknown`, never the other's.
- A `/clear` in an agent: the old plan and todos are gone.
- An account without sudo rights: the "sudo refused" message shows and nothing prompts.
- One macOS or Windows pane: the "Linux-only" line shows, with its board and never a wrong agent.
- The live cross-account road through the installed reader and its sudoers line. The earlier live proof ran under an unrestricted sudo rule, so the argument-free line is still unproven end to end.
  Only the sudo-rs prototype of the same shape (a root-owned 0755 script with an `-IS` shebang and a one-path sudoers line) has run on this VM, on 4 Dec 2026.

The VM alone cannot prove the Odin view.

## Level 5: engine check

This only proves the Glitch engine was not touched.
It says nothing about TODO.

```sh
uv run --directory /opt/glitch/.claude/scripts python update.py check
```

## Open gates at 0.11.0

| Gate | Evidence still needed |
| --- | --- |
| Live view per CLI | Level 4 screenshots with real data. |
| `tern acp` chat | Open. ACP bridges in a pane are not shown in 0.11.0; how a `tern acp` chat can be shown is a design question, not a test. |
| Sudoers line (reader path alone) | A live run under that line on classic sudo and on sudo-rs. |
| Unproven plan-touch fields | The "Executing" label may stay "Last requested plan" for Grok, `agy`, Muse and omp until a live session shows their file-tool records. |
| Codex plan tool | The Codex todo shape was built from upstream source and has not been seen live. |
| macOS and Windows | Agent tracking is not qualified there. Only the board section is claimed. |

## History

Releases up to 0.10.x were validated against the agent-side publish road, which 0.11.0 removed.
Their receipts are in the git history of this file.

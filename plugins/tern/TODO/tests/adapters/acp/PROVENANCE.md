# ACP bridge fixtures — provenance

- Captured: 4 Dec 2026, 01:18–01:37 Europe/Brussels, by CP1 probe helper C (ClaudeKK) on dev-blastworks (Linux).
- Launch mode: NOT a `tern acp` chat.
  `tern acp <agent>` needs an agent configured in Tern Settings › Agents, and no Tern settings file exists on this host.
  Each bridge was driven over stdio by a minimal ACP JSON-RPC client (`/var/tmp/claudekk-todo-probes/bin-C/acp_client.py`, run as claudekk): `initialize`, `session/new` with cwd, optional `session/set_model`, `session/prompt` twice.
  Seat bridges were started as `sudo -iu <seat> sh -c 'cd <dir> && exec <bridge>'`, the same shape the estate uses for panes.
- Turn 1: a todo list of three items, then "probe alpha" done. Turn 2: the CLI's glitch-execute form with `<dir>/plan-probe.md`.

| Folder | Bridge | Seat | Underlying version |
| --- | --- | --- | --- |
| `claude-agent-acp/` | claude-agent-acp 0.99.1 | claudekk | bundled SDK claude 2.1.312 |
| `codex-acp/` | codex-acp 2.5.0 | codexbwai | bundled codex 0.165.0 (app-server) |
| `kimi-acp/` | `kimi acp` | einh | kimi 2.7.3 (einh's `~/.local/bin/kimi`) |
| `grok-agent-stdio/` | `grok agent stdio` | einh | grok 1.0.100 |
| `agy-acp/` | `agy acp` | agykk | agy 1.5.22 |
| `muse-acp/` | `muse acp` | einh | Muse Code 1.4.25 |

## Files and what was dropped

- `claude-agent-acp/transcript-excerpt.jsonl`: original lines 3, 32, 33 of `~/.claude/projects/-var-tmp-claudekk-todo-probes-acp-claude-claudekk/<sessionId>.jsonl` (the user prompt, the `<command-name>/glitch-execute</command-name>` line, the skill-body meta line). `sessions-1762666.json` is `~/.claude/sessions/<child pid>.json` copied whole (the `.key` file beside it was not read). `process-tree.txt` has the chain and the child cmdline.
- `codex-acp/rollout-excerpt.jsonl`: line 1 is the `session_meta` record re-serialised with only id, cwd, originator, cli_version, source and model_provider kept (account ids and base instructions dropped); lines 13, 28, 30 are original. A first run with the configured model failed ("not supported when using Codex with a ChatGPT account"); the kept run used `session/set_model gpt-6.1-terra[low]`.
- `kimi-acp/wire-excerpt.jsonl`: original lines 16, 24, 37 of `agents/main/wire.jsonl` (two `TodoList` calls, the `turn.prompt` skill activation).
- `grok-agent-stdio/`: `chat_history-todo-line.raw.jsonl` is line 6 of `chat_history.jsonl` (one `todo_write` call); `updates-excerpt-run1.jsonl` is lines 6, 15, 16 of `updates.jsonl` (the tool call, the user-typed `/glitch-execute` text, and grok's "Unknown command" answer).
- `agy-acp/transcript-excerpt.jsonl`: original lines 4 and 7 of `brain/<convId>/.system_generated/logs/transcript.jsonl` (`update_steps` call; the `USER_EXPLICIT` input carrying the slash command and its SKILL metadata).
- `muse-acp/session-excerpt-untrusted-workspace.jsonl`: lines 43, 68, 101, 105, 106 of the first ACP session (new folder, never trusted: `todo_snapshot_updated` twice, then the prompt records). `session-excerpt-trusted-workspace.jsonl`: lines 100, 104, 105, 124, 138 of a second ACP session in the folder the TUI probe had trusted (prompt records, the model's own `read_skill` call, `skill_read_observed`).
- Each `locator-evidence.txt`: the process chain, executable, and the pid evidence that was or was not present.

## Scrub

Only synthetic probe text.
The redaction grep hits only token-count field names (`input_tokens`, `cache_read_tokens`, `output_tokens` in `agy-acp`, `meta.max_output_tokens` in `muse-acp`); no secret values.

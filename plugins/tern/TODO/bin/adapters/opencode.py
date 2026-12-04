"""OpenCode adapter for TODO watch (SKILLS-360, CP6 F6). Blastworks.ai; MIT.

Binding contract: bin/adapters/CONTRACT.md. UNKNOWN-ONLY by design: the pane shows
"agent detected, session not identifiable" and nothing else. Evidence (CP6 probe, opencode
v2.4.4, Linux, 4 Dec 2026; fixtures and the probe route in tests/adapters/opencode/PROVENANCE.md):
- The process is `opencode` (comm and argv[0] basename). The plain TUI and the background
  service (`opencode serve --service`, same comm, no terminal) are the same binary.
- The TUI is a thin client of the service daemon: its only sockets are a loopback TCP link to
  the daemon and a TLS link out, and it holds no database descriptor and no lock. The daemon,
  outside the pane tree, holds opencode.db, -wal and -shm. Like the Codex client, the TUI
  therefore owns nothing that names its session.
- No other pid evidence exists. The log (~/.local/share/opencode/log/opencode.log) is shared by
  the daemon and every client, carries a per-process `run=` id but no pid and no session id.
  The TUI's environment and argv carry neither. `event` and `session_inbox` hold no client
  record. A session row has `directory`, but two panes in one folder, `/new`, `/sessions` and
  `-s` all break "the session in my folder"; the newest-session guess is refused by contract.
- So `locate` never returns `ok`. Nothing else in this module reads a file: the account,
  control_account, credential and kv tables are never touched.
Record shapes seen (for a later proof; not read today): session_message `type` user/assistant/idle
with `data.text` for a user message; session_part `type` tool with `data.name` (`read` with
`state.input.path`; `todowrite` with `state.input.todos[{content, status}]`, a tool that is OFF by
default and needs `experimental.todo`). Stdlib only."""
from __future__ import annotations

import os

NAME = 'opencode'

# Subcommands that are not the interactive TUI (`opencode --help`, v2.4.4). A directory argument
# is not a subcommand. `mini` is another interface that was not probed, so it is not claimed.
_NOT_TUI = frozenset({'upgrade', 'update', 'uninstall', 'acp', 'api', 'debug', 'auth', 'mcp', 'plugin', 'models',
                      'stats', 'mini', 'run', 'session', 'service', 'reload', 'machine', 'pair', 'serve'})
# Options that print and exit: a foreground `opencode --help` is not an agent.
_NOT_INTERACTIVE = frozenset({'--help', '-h', '--version', '-v'})
_VALUE_FLAGS = frozenset({'--server', '--session', '-s', '--prompt', '--log-level', '--completions'})


def _unknown(status: str = 'session_unknown') -> dict:
    return {'status': status, 'ref': None, 'proof': None, 'cwd': None, 'files': {}}


def identify(proc: dict) -> bool:
    """`opencode` by comm or argv[0] basename, and not one of its non-TUI subcommands
    (the `serve --service` daemon, `acp`, `run` and the rest) or a print-and-exit option
    (`--help`, `-h`, `--version`, `-v`)."""
    argv = proc.get('argv') or []
    first = argv[0] if argv and isinstance(argv[0], str) else ''
    if proc.get('comm') != 'opencode' and os.path.basename(first) != 'opencode':
        return False
    words = iter(argv[1:])
    first_positional = None
    for word in words:
        if not isinstance(word, str):
            return False
        if word.startswith('-'):
            if word in _NOT_INTERACTIVE:
                return False
            if word in _VALUE_FLAGS:
                next(words, None)
            continue
        if first_positional is None:
            first_positional = word
    return first_positional not in _NOT_TUI


def locate(proc: dict, view, hint: str | None) -> dict:
    """Always `session_unknown`: no pid evidence ties an OpenCode TUI to a session (see the
    module note). The hint is never used. Nothing is opened."""
    return _unknown()


def read(session: dict, view, limits) -> dict:
    """Never reached (locate never returns `ok`). Reads nothing and answers `none`."""
    return {'todo_status': 'none', 'todos': [], 'invocations': [], 'boundary_seen': False, 'plan_touch': []}

# USAGE changelog

## 2.5.10

- OpenCode joins the provider list (SKILLS-362). A SPAWN account named OpenCode reads its Go plan through `opencode api experimental.usage.limits`, OpenCode's own experimental route that answers from the CLI's sign-in: 5-hour, weekly and monthly bars, each as percent used with its reset time. The read runs with OpenCode's update check turned off, takes no model turn and reads no token. A CLI that is not signed in shows a plain "login unavailable" row with no bars. The OpenCode row uses Tern's built-in `provider-opencode` icon and sorts after Grok.

## 2.5.5

- A Claude account no longer shows "provider login expired" while its login is valid. Claude's saved access token lives hours and a running Claude can keep renewing it in memory while the saved copy stays stale; USAGE read that stale copy as an ended login. Now "login expired" means the login itself has ended (no refresh token, or `refreshTokenExpiresAt` has passed). A stale access token with a live login shows "login valid; usage updates when the provider's CLI saves a fresh token" (`access_token_stale`) and keeps the last known usage; USAGE still never refreshes or sends a stale token (SKILLS-217, found on Claude · BWAI, whose login runs to 9 December).
- A blank refresh token, or a refresh expiry that is present but not a number, counts as an ended login ("login expired"), never as valid. Both expiry stamps are read in milliseconds or seconds.
- **Update the host and every window together.** `access_token_stale` is a new reason in the same snapshot version: a 2.5.4 window attached to a 2.5.5 host rejects a snapshot that carries it, until that window is updated too.

## 2.5.4

- The companion now starts when the plugin starts after an install (Linux, Windows and macOS). The host half creates the private runtime once, without waiting for USAGE Setup. Before, a fresh install stayed on "The local USAGE companion is unavailable." until the owner ran Setup, because the host asked for the runtime without consent to install dependencies and was refused with `dependency_consent_required`. Setup remains the retry road; there is one automatic attempt per plugin load, never a retry loop. Proof status: Linux is proven on a real host. Windows is proven only when a native Windows installation shows the companion starting (not yet observed). macOS is unproven until a Mac run. Windows and macOS stay platform-held (readings withheld) whatever the companion does; this change only starts the companion.
- A failed bootstrap now names its cause instead of the generic "unavailable": no PyPI access, no prebuilt wheel for this Python (naming the package and the Python version), a pinned-hash mismatch, a missing `venv`/`ensurepip`, or Python older than 3.11. The companion classifies pip's error into a fixed state and a pattern-checked package pin; raw child output never leaves it. Requests made while the first install runs say that it is installing.
- A check that does not install (the collector poll) no longer replaces the saved cause of a failed install with "not installed"; only a new attempt (Setup) does. A missing `python3-venv` is recognised from the venv step's stdout, where Debian and Ubuntu print it.
- Windows and macOS wording is classified too: `getaddrinfo failed`, `WinError 10060/10061/11001`, `CERTIFICATE_VERIFY_FAILED` and `nodename nor servname` are network causes, `No module named venv` is a missing `venv`, and a Windows rename of the finished environment refused by a scanner is a named install failure. macOS also tries the python.org framework install.
- macOS no longer probes bare `python3` when no interpreter is configured: Apple's shim can open the developer-tools installer dialog at plugin load. It tries the Homebrew, `/usr/local` and python.org paths only, and "not found" tells the owner to install Python, then open USAGE Setup.
- A failed cleanup of the staging environment (a scanner holding a file on Windows) no longer replaces the named `dependency_install_failed` with a generic internal error.
- Tests: `test_failed_install_names_its_cause_without_echoing_child_output` (Python) and four companion fixtures (Luau).

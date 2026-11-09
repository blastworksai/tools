# TODO 0.6.0+ — validation

CodexBWAI · 9 November 2026. This receipt supersedes the older 0.5.x validation headings for the current TODO reliability lane. Earlier 0.5.0, 0.5.1 and 0.5.2 receipts are historical and are not carried forward as evidence for this source.

## Source and helper receipt

The documented source baseline is exact commit `9f761f031154bd57e20391755a5c9fb675be9963`; `plugin.toml` reads version `0.6.0`. This Task 2C receipt covers the repaired 2A/2B source in the TODO lane. No git command was used for this documentation receipt.

The following SHA256 values are the current source-byte identities needed for a later coordinated companion/plugin rollout:

| Helper | SHA256 |
| --- | --- |
| `bin/todo.py` | `3b4cc607b390b50adae74df9857378a455048a715ef947b348195bfe15e03489` |
| `bin/publication.py` | `e6baf830ab59504a942b75692fb05f4beccadc71a0915412bdbeefa5aeeceef1` |
| `bin/process_identity.py` | `9b9d224f67591dded648fc2237e2c3e522ec888d4974562c79656e3427a31911` |

These are source hashes, not installed-companion or installed-plugin readbacks. A later authorized rollout must compare all three companion and plugin helpers at the same reviewed head and refuse schema/version skew. Task 2C performed no companion copy, plugin install/link/reload, deployment, publication or other rollout.

## Current 2A/2B source review

The repaired source establishes these contracts:

- Linux publication metadata uses `0751` directories and `0640` records/locks with the existing `agents` group where available. macOS publication metadata is owner-only `0700`/`0600`, including an explicit inventory/migration of legacy metadata. Windows uses protected per-user ACLs. Canonical-plan modes are never changed by these paths.
- Linux multi-account viewing still requires native process inspection plus host access to the canonical plan and every ancestor. Readable pointer metadata alone cannot make a plan viewable. macOS/Windows discovery is restricted to the current owner's store; solo-Mac/solo-Windows and the existing Linux estate are the current targets unless later evidence expands them.
- Metadata reads and mode changes use no-follow opens plus checks on the actual open descriptor/handle. Ownership, object type, link count and object identity are revalidated where needed. A pre-created namespace symlink cannot redirect permission changes to its target or alter canonical-plan modes.
- Pruning a different record takes that candidate's own writer lock and then reads and validates the record again. A cooperating writer that updates the different record before revalidation is not deleted using the earlier observation.
- TODO's Windows metadata reader requests read/write/delete sharing so its own open read does not prevent replacement, inspects the open handle and closes it on success and failure. This currently has mocked unit coverage; real Windows qualification remains open.
- If the final replacement operation fails, including a simulated sharing violation, the previous valid publication remains in place and temporary files/handles are cleaned up. A failed replacement is not treated as a successful new publication that should be retracted.
- Initial discovery treats process-access/unknown failures as nonterminal: the error remains visible, polling continues and a later successful discovery recovers the selected plan. A real initial `ProcessEnded` instead emits `terminal=true` and exits rather than retrying. The Luau fixture covers both paths and uses captured real helper output for the terminal case, but remains unrun until ORCH+ coordination.
- Process identity is tri-state: live, definitively ended/changed, or inaccessible/unknown. Only ended/changed is terminal. Permission, enumeration and other access errors remain visible and nonterminal; real PID, parent, owner or birth mismatches are not retried as transient.
- The direct-SSH response ceiling is derived from the maximal bounded checkpoint JSON envelope, including non-ASCII UTF-8, rather than a 64 KiB assumption. The helper does not truncate a valid maximal response.
- The host and Windows shims probe `py -3`, then `python`, then `python3`. A successful Python 3 probe selects one interpreter; helper errors and mutating commands are not retried through another interpreter. Store alias output is not a valid version probe.
- In-process conversation reset remains invisible to the process binding and requires explicit clear. Multiple native windows claiming the same TODO panel produce an ambiguity error and fail closed. Harnesses without the Claude-specific entry wiring require explicit companion publication.

## Executed at the repaired source

### Python unit suite

From `plugins/tern/TODO`, with bytecode writing disabled:

```sh
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p todo_test.py
```

Current result: **34 tests passed; OK** on Linux.

The suite covers canonical parsing and byte immutability, CLI errors, synthetic SSH argv/trust/forwarding boundaries, the exact maximal non-ASCII SSH envelope and one-byte overflow refusal, tri-state process identity, Windows snapshot error handling and shared-read/handle mocks, POSIX metadata modes/macOS migration fixtures, symlink mode preservation, replace-failure preservation and handle closure, different-record writer lock/revalidation, same-record observed-revision cleanup, nonterminal access failure, terminal identity changes and workflow-entry payload boundaries. The OpenSSH-specific check uses `ssh -G` with a synthetic configuration; it makes no remote connection. Windows API behavior exercised through mocks is not real Windows evidence.

### Linux native publication probe

A fresh run as an owned native Tern program with private fixture metadata completed **13 checks, all passed** on Linux:

1. Native publication, discovery and read preserve canonical bytes.
2. Linux `agents` metadata modes are applied.
3. A readable but unsafe matching store is an error.
4. An untraversable unrelated namespace cannot disable valid discovery.
5. Plain-file and cyclic-link entries are not accepted as namespaces.
6. A pre-created namespace symlink cannot change its target directory or canonical-plan modes.
7. A forged-owner namespace cannot interfere with the exact session key.
8. Republish and clear survive a native process-name change.
9. Competing writers on the same record serialize, and a failed old writer cannot retract the later success.
10. Same-plan republish has no missing-record window during validation.
11. A reader-open replace failure preserves the previous valid publication, and a `finally` assertion on the exception path proves `reader.closed`.
12. Changed and failed publications cannot retain stale success.
13. Clear removes the binding while the selected program stays alive.

The separate 34-test unit suite, not this 13-check probe, contains the deterministic different-record competing-writer lock/revalidation case. The probe supplies native Linux process/filesystem evidence only. It is not a Luau contract run, native connected daemon/window run, real remote-client result, real macOS result or real Windows result.

## Open gates at this head

Every gate below remains **unrun in this lane**. The Linux publication probe above is no longer an open gate; no earlier 0.5.x result is relabelled as a repaired-head pass.

| Gate | Required evidence still outstanding |
| --- | --- |
| Luau static analysis | Run `luau-lsp analyze` with the generated target definitions for all changed host/window entries and modules. No static-analysis result is claimed. |
| Native Luau contracts | Run `python3 tests/todo_smoke.py --contracts-only --evidence <new-private-evidence.json>` after ORCH+ native-slot coordination. This includes `tests/native_suite.luau` and `host_interpreter.luau`: interpreter fallback, Store stubs, one-shot helper results, shim inspection, initial nonterminal discovery remaining visible and recovering, and real initial `ProcessEnded` producing `terminal=true` and exiting. The fixture's terminal case uses captured real `todo.py discover --parent-pid 999999999` output with an isolated absent publication root; captured output does not make the unrun Luau fixture a pass. |
| Native local/SSH connected suite | Run `python3 tests/todo_smoke.py --published --evidence <new-private-evidence.json>` in the coordinated private runtime. Cold start, real host callbacks, local/SSH views, source-id change refusal, restored identity, clear while alive, no-plan behavior and process replacement remain unrun. |
| Native Files/picker UI | Run `python3 tests/todo_smoke.py --published --files-button --evidence <new-private-ui-evidence.json>` with an available supervised UI. Actual Files button, picker and visual state acceptance remain unrun. |
| Multi-window behavior | Exercise two real native windows and prove ambiguous panel membership refuses attachment without choosing a source. The source fails closed, but current-head native acceptance is outstanding. |
| Linux estate multi-account viewing | On the existing estate, prove process inspection, `agents` metadata readability, canonical-plan readability and every ancestor's traversal together. Include inaccessible-process nonterminal behavior. The private 13-check Linux probe is not estate acceptance. |
| Real macOS | Run the native publication probe and qualify owner-only metadata/migration, descriptor-based no-follow protections, native process identity/access failures, solo-account local/restored viewing, clear/source-id refusal and actual client visuals. Cross-account stores remain out of scope unless new evidence and a later decision expand the target. No real Mac ran. |
| Real Windows | Run the native publication probe and qualify sharing reads, replace failures and handle closure on real Windows, plus `py`/`python`/`python3` fallback, Store aliases, CMD/PowerShell shims, protected ACLs, process identity/access failures, solo-account local and attached remote-Linux viewing, clear/source-id refusal, restored views and actual client visuals. Cross-account stores remain out of scope unless new evidence and a later decision expand the target. No real Windows ran. |
| Conversation and harness acceptance | Prove explicit clear around a real in-process conversation reset and fresh startup. Prove explicit companion publication on each non-Claude harness; no automatic adoption is claimed for unwired harnesses. |
| Coordinated companion/plugin rollout | Compare installed companion and plugin helper hashes, qualify companion adoption and repeat the required native/real-client checks after an authorized rollout. This task recorded source hashes only and did not roll out anything. |

## Preserved limitations and disqualifying workarounds

### Non-atomic same-record cleanup race

`publication._retract_observed` reads and compares the current record identity/revision and then calls `unlink`. The native writer lock excludes cooperating writers, and different-record pruning now locks and revalidates each candidate. Neither repair makes the final same-record check-to-unlink sequence an **atomic compare-delete** against outside or non-cooperating writers. Such a writer can replace the target after the check and before the unlink, causing that newer replacement to be removed. This narrowed race is intentionally preserved and disclosed; no atomicity or total outside-writer safety is claimed.

### Account, path and transport boundaries

Linux group-readable metadata does not grant process inspection or canonical-plan access. Both are independently required. Never make viewing work by copying plans, automatically changing plan/ancestor permissions or forwarding Tern/agent sockets. Raw SSH without native Tern ancestry remains unsupported, and no secondary SSH login, copied credential or socket-forwarding workaround is allowed.

macOS and Windows publication stores are owner-only and cross-account viewing is not claimed. Inaccessible process inspection is a visible nonterminal unknown, not proof of process exit; initial discovery can recover after that unknown clears. An in-process conversation reset without explicit clear can leave the old publication visible until clear or process exit. Multi-window ambiguity fails closed. These limitations require honest UI/rollout evidence and must not be converted into silent fallback behavior.

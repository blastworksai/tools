# Voice command spool

This file defines the wire contract between the voice side (the writer of requests) and the LIFEOS plugin (the applier of requests).
The two sides share one folder, the spool root.
They never talk over a network.

## Files

- `manifest.json` is written by the plugin.
  It is the canonical `voice-commands.json` of this folder, copied into the spool root.
- `inbox/<seq>-<request_id>.json` is written by the voice side.
  `<seq>` is a 12-digit zero-padded counter that the voice side persists.
  Sorted filename order is therefore oldest first.
- `outbox/<request_id>.json` is written by the plugin.
- `state.json` is written by the voice side only.
  The plugin only reads it.

The spool root, `inbox/` and `outbox/` are one shared folder tree with group-writable mode, so both sides can write and remove.

## Request

```json
{"v": 1, "request_id": "<uuid4>", "action": "show_page", "args": {"page": "week"}, "lang": "nl"}
```

- `v` is the contract version, an integer.
- `request_id` is a uuid4.
- `action` is an action name from the manifest.
- `args` values are always canonical ids from the manifest, never the spoken word.
- `lang` is the language of the matched phrase, `en` or `nl`.

A full example is in `examples/request.json`.

## Result

```json
{"v": 1, "request_id": "<uuid4>", "status": "applied", "page": "week"}
```

- `status` is one of `applied`, `failed`, `duplicate`, `unknown_action`.
- `page` is optional and names the page shown after the action.
- `error` is optional and is a short fixed code: `bad_version`, `bad_request`, `bad_args` (a slot value that is not a canonical id from the manifest), `store_failed`, `apply_failed` or `render_failed`.
- Optional members are left out when empty.
  They are never sent as JSON null, because the plugin runtime decoder drops null members.

A full example is in `examples/result.json`.

## How a file is written

The voice side writes a staging file in the destination folder.
It opens the staging file with `O_CREAT|O_EXCL|O_WRONLY` and mode 0660, sets mode 0660 on the open file, then renames it over the final name.
It never changes the process umask.
The plugin cannot rename, so it writes the outbox file in one write call.
The voice side accepts an outbox file only when it parses as a complete result.
A partial file is left in place and read again.

## Claim, timeout, duplicate, orphan

- The claim is the remove.
  The plugin handles a bounded batch of inbox files per tick, in sorted filename order.
  Each file read counts toward the batch, whatever the read returns.
  For each file it reads the file and loads the seen-set (once per tick; if the store cannot be read the plugin stops there and leaves the file unclaimed, so the voice side's timeout remove wins).
  It then removes the file (this is the claim), checks the seen-set, stores the id (every claimed valid id is stored before any result or action, whatever the outcome), checks the slot values against the manifest, applies the action, redraws if the state changed, and writes the outbox file.
  The outbox file is written only after the redraw, and a failed redraw is reported as `failed` with `render_failed`.
- A file that is not a complete request (partial, invalid, over 64 KiB, not a plain file, or without a usable `request_id`) is left where it is and never removed by the plugin, and it gets no result.
  A usable `request_id` is 1 to 64 characters of letters, digits and `-`.
  A request with a usable id is claimed and always answered, even when the rest of it is wrong.
  Per tick, at least six of the eight reads go to files not read before while any remain; the other reads go to waiting files, the longest-waiting first.
  It is read again after a pause that doubles from 2 ticks up to 32, and the voice side's own timeout remove clears what it wrote.
- When the wait for a result runs out, the voice side tries to remove the inbox file.
  If the remove succeeds, the plugin never claimed the request.
  The voice side reports a timeout, and the request is never applied, now or later.
  If the file is already gone, the plugin claimed it.
  The voice side waits a little longer for the outbox file, and otherwise reports the outcome as unknown.
  The screen is then the truth.
- This relies on the remove failing on a missing file, so two removers cannot both win.
  If the runtime does not fail on a missing file, the plugin checks that the file exists immediately before the remove, and the voice side reports unknown for every timeout.
- No message carries a deadline, because no clock is shared across the boundary.
- Duplicate: the plugin keeps the last 200 request ids in its key-value store.
  A re-sent id gets status `duplicate` and is not applied again.
  The seen-set only blocks a re-sent duplicate.
- A crash between the claim and the outbox write loses that one command.
  It is never applied twice.
- Orphans: at each new request, the voice side removes outbox files older than 60 seconds.
  Inbox orphans cannot outlive the voice side's own timeout remove.
- The voice side retries nothing.

## State object

`state.json` is:

```json
{"listening": false, "last_heard": {"text": "show week", "at": 1760000000, "matched": true}}
```

`last_heard` is `null` when nothing was heard.

- `listening` is a boolean.
- `last_heard.text` is the transcript.
- `last_heard.at` is an integer of Unix seconds, written by the voice side.
- `last_heard.matched` is a boolean.
- The plugin never compares `at` with a clock, because its own clock is monotonic.
  It treats `at` as an opaque id.
  It drops `last_heard` 15 seconds after it first sees a new `at` or `text` value, measured on its own clock.
  Two transcripts in the same second differ in `text`, so the second replaces the first and restarts the 15 seconds.
- The voice side sets `listening` to true when the satellite says so.
  It sets `last_heard` after transcription.
  It sets `listening` to false when the reply is sent, when the satellite reports false, or 15 seconds after true with no command, whichever comes first.
- `last_heard` stays visible for 15 seconds or until the next utterance, so an unknown phrase stays readable after the reply is spoken.

## Manifest shape

The manifest is `{"v": 1, "commands": [...]}`.
Each entry is `{action, phrases: {en: [...], nl: [...]}, slots?: {name: {<canonical id>: {en: [...], nl: [...]}}}, reply: {en, nl}}`.
A phrase may contain one `{slot}` placeholder, which expands to every alias of every canonical id of that slot.
The matcher returns canonical ids only.

Matching rules:

- Normalise: lower case, delete apostrophes, turn every other punctuation mark into a space, collapse spaces, and drop a leading wake phrase when the deployment configures one (its value is private configuration and is not part of this contract).
- Negation: if any token is one of `dont`, `not`, `never`, `niet`, `geen`, `nooit`, the result is `negated` and nothing is queued.
- Score: 1.0 for an exact token-sequence match, otherwise the Jaccard score of the token sets.
- The best score must be at least 0.75, otherwise there is no match.
- If the second-best candidate of a different action or slot value is within 0.05, the result is `ambiguous`.
- The reply language is the language of the matched phrase.

---
name: studio
description: Use when someone says "build this the studio way", "run this with an orchestrator and lanes", "spec first, many builders", "split this build into parallel lanes" or "make a big product with many agents". When Glitch is installed, the section "When Glitch is installed" gives a second road.
license: MIT
compatibility: The host loads skills, runs shell commands and git, and can start fresh sub-agents or fresh sessions. It needs no particular model.
---

# Studio

One main thread orchestrates.
Fresh lanes build.
Every result is reviewed, integrated and shown working before it counts.

The method comes from the Chatdom.io build write-up (TwitchCon 2026 hackathon, 1st place): https://devpost.com/software/chatdom-io.
The wording here is ours.

## Rules

- The main thread writes specs, contracts and reviews. It does not write product code, except to integrate.
- Each stage writes exactly one evidence file in the `studio/` folder at the project root. Paths and format are in [references/evidence.md](references/evidence.md).
- Never invent a result. If a check did not run, say so in the file.
- Stop and ask the user at every point marked STOP below.
- Plain words. Name the file, the part and the stage.

## Resume rule

At the start, read the `studio/` folder.
If it does not exist, begin at stage 0.
If it exists, read every file.
Read the `Road:` line of `studio/00-frame.md` first.
A file 00 with no `Road:` line was written before roads existed.
If any of files 03, 04 or 05 has a `Plan:` line, it is the Glitch road, because only the old Glitch route wrote one.
Add `Road: glitch` as the first line of file 00, then follow the Glitch resume rule.
Otherwise it is the general road.
On the Glitch road, do the resume rule in "When Glitch is installed" first.
A file without the three ending lines is unfinished.
Finish it first.
Otherwise continue at the first missing number.
Never redo a finished stage unless the user asks.
Tell the user in one line where you are: "stage 5 of 9 next".

Each evidence file ends with three lines: `Picked: ...`, `Left out: ...`, `Why: ...`.
A stage that does not apply still writes its file, with `Picked: none` and the reason in `Why:`.

## Stage 0. Frame

You are an orchestrator, not a typist.
Spend your context on contracts, review and integration.
Give typing work to lanes.
Ask the user for the product in one paragraph, who it is for and what "done" looks like.
Name the hard parts (stage 1 reads them) and the outside platforms or APIs (stage 2 reads them).
Note whether the product has a visual part and whether it calls a model at runtime.
If it has a 3D or game picture, read [references/visual-techniques.md](references/visual-techniques.md) and ask the user which techniques they want.
Read [references/model-tiers.md](references/model-tiers.md).
Check which models you can reach, and map the four tiers (deep, standard, bulk, light) to them.
Stages 1 and 5 use this mapping.
Choose the road.
The general road is the one in this file.
The Glitch road exists only if `/glitch-plan` is available.
If it is, ask the user which road to take and recommend the Glitch road.
Without `/glitch-plan`, the road is general.
Write `studio/00-frame.md` with, as its first line, `Road: general` or `Road: glitch`.
Then write: role, product, who it is for, what "done" means, the hard parts, the outside platforms, the visual and runtime-model notes, the tier-to-model mapping, and the project's git state.
STOP if the project is not in git. Ask the user to start a repository.

## Stage 1. Study reference

Read [references/study-reference.md](references/study-reference.md).
For each hard part where strong open source exists, scout, choose, take apart, write a study note.
Name every download or clone to the user, with its target and licence.
STOP and wait for a yes before each one.
Write `studio/01-study-reference.md`, and a `THIRD_PARTY_NOTICES.md` in the project for credits and licences.

## Stage 2. Domain skills

Read [references/domain-skills.md](references/domain-skills.md).
For each outside platform or API the product touches, write or find a small domain skill before product code.
Write `studio/02-domain-skills.md`.
With no outside platform, write it with `Picked: none`.

## Stage 3. Parts and specs

Read [references/specs-and-contracts.md](references/specs-and-contracts.md).
Split the product into separable parts.
Write one spec per part, each with a task list where one task is one check and one commit.
If a part calls a model at runtime, write the five runtime-model rules into its spec as tasks (see [references/runtime-models.md](references/runtime-models.md)).
If the user chose visual techniques, write each one into the spec of the part that owns it (see [references/visual-techniques.md](references/visual-techniques.md)).
Write `studio/03-parts-and-specs.md`.
STOP and show the user the list of parts. Continue on their yes.

## Stage 4. Frozen contracts

Read the same file, section on contracts.
Write every shared type and interface in one contracts place.
Commit it before any lane starts.
With one part and nothing shared, skip the contracts: record the base commit as the freeze point and write `Picked: none`.
Only you change it from now on.
Write `studio/04-contracts.md`.

## Stage 5. Lanes

Read [references/lanes.md](references/lanes.md).
Give each spec its own worktree and one folder scope.
Before you start any lane, pick a tier for each lane from the stage 0 mapping.
You may revise the mapping now. If you do, say so in `studio/05-lanes.md`.
Start one fresh lane per spec.
A lane follows the loop: take the next task, write its check, see it fail, make it pass, commit, repeat.
A lane never edits outside its scope.
A lane that needs a contract change stops and asks you.
Write `studio/05-lanes.md`: lane, branch, folder scope, task count, tier chosen.

## Stage 6. Model per job

Read [references/model-tiers.md](references/model-tiers.md).
Use four tiers: deep, standard, bulk, light.
You made the mapping in stage 0, and stage 5 may have revised it.
Write the final mapping, tier to model, in `studio/06-model-tiers.md`, and a tier for every part.
Record the tiers the lanes actually used.

## Stage 7. Review and integrate

Read [references/review-and-integrate.md](references/review-and-integrate.md).
Review every lane yourself.
Ask a read-only critic to read it too. Use another model family if one is reachable.
If none is reachable, write that the review is same-family. STOP and let the user decide.
Merge lanes one at a time. Run the tests after each merge.
Write `studio/07-review-and-integrate.md`.

## Stage 8. Prove it

Read [references/prove-it.md](references/prove-it.md).
Done means demonstrated.
Visual parts get screenshots at fixed sizes, judged against the art direction.
Every other part gets a real run, with its output kept.
This stage is never `none`.
Write `studio/08-proof.md`.

## Stage 9. Models inside the product

Read [references/runtime-models.md](references/runtime-models.md).
Do this only if the product itself calls a model.
If not, write `studio/09-runtime-models.md` with `Picked: none` and the reason.
Otherwise audit every runtime model call against all five rules: typed grammar, deterministic builder, two independent reads before a refusal, call budget, code-based scoring.
The rules were written into the specs in stage 3.
Record one check per rule, with its result.
If any check fails, send a fix task to the owning lane and refresh the stage 8 proof for that part.

## When you finish

Tell the user: what was built, which lanes merged, which proof files exist, and what is left out.
Do not call the build done until `studio/08-proof.md` shows real proof for every part.

## When Glitch is installed

Skip this section if `/glitch-plan` is not available.

### The Glitch road

On this road, studio runs the method through `/idea`, `/glitch-plan` and `/glitch-execute`.
It does not repeat them.
Studio writes its own stages 0, 1, 2, 6, 8 and 9, as above.
For stages 3, 4, 5 and 7 it shapes what goes into those skills.
These four stages replace the general stages of the same number.
Do not cut specs, make worktrees, start lanes or merge lanes yourself.
The plan and the build do that.
Stage 0 records the road as `Road: glitch`.

### Rules on this road

- Never edit `/idea`, `/glitch-plan` or `/glitch-execute`. Never ask the user to edit them.
- In stage 0, if the idea is new or unclear, suggest `/idea` and wait. Never start it. If the user already has an idea record or a clear brief, use it.
- Never run `/glitch-plan` or `/glitch-execute` yourself. Give the user the text to paste into a fresh window.
- Every task that changes product code, a repair included, goes through `/glitch-plan` first.
- You do not write or fix product code at all, not even to integrate. A defect goes back as a fix task through `/glitch-plan`.
- Plan by tier (deep, standard, bulk, light). Name real models only in the mapping. The first mapping goes in file 00. The final mapping goes in file 06.
- There is one plan, and `/glitch-execute` runs every builder at the one level that plan names. The tier per part guides the brief's task wording and the critic.
- Ask the user every decision through the structured question tool your host offers. Put your recommendation first.
- Say plainly what you did not check.

### Stage 2 on this road

Use the skill-finder skill, when it is available, to look for an existing domain skill.
If a skill covers the platform, read it and record its name.
Write a new one only for the gap.

### Stages 3, 4, 5. Parts, contracts, lanes

These three stages are one hand-off to `/glitch-plan`.

1. Split the product into separable parts.
2. Pick the shared types and interfaces that more than one part uses. These are the contracts. Write their exact text now.
3. If a part is visual, find or write the art-direction file now, before you fill the brief. Fix the screenshot sizes in it (see [references/prove-it.md](references/prove-it.md)). Record its path and the sizes in file 03. The brief names both. For a 3D or game picture, the art-direction file also lists the techniques the user chose from [references/visual-techniques.md](references/visual-techniques.md).
4. Fill the planning brief from [references/planning-brief.md](references/planning-brief.md). Use this project's parts, contracts, study notes, domain skills and tier mapping.
   The brief carries the exact contract text.
   For each part that calls a model while it runs, the brief asks for the runtime-model rules as tasks. See [references/runtime-models.md](references/runtime-models.md).
   If there is one part and nothing shared, the brief has no contracts checkpoint. The freeze point is then the base commit before the first lane.
   The user chooses the builder level at the stop of `/glitch-plan`.
   If any part is deep tier, tell the user to ask `/glitch-plan` for a higher builder level at that stop. If no part is deep tier, the default level is fine.
5. Write `studio/03-parts-and-specs.md`. It lists the parts and holds the filled brief. For a visual part it holds the art-direction path and the screenshot sizes.
6. Write `studio/04-contracts.md`. It records the exact contract text, which contracts there are, where they live, and the rule that only the studio orchestrator changes them.
   The first checkpoint's builder writes that text into the contracts place.
   The `/glitch-execute` orchestrator checks that the file equals the text and commits it as the freeze commit.
   Before the build, write `pending` for the freeze commit and "Changes after freeze".
   With no contracts, record the base commit and write `Picked: none` with the reason.
7. Write `studio/05-lanes.md`. It records the lanes the brief asks for: one per part, each with one folder scope and a tier from the latest mapping.
   Before the build, write `pending` for "Stops raised".
   If you revise the mapping now, write a revision note here.
8. Give the user the filled brief to paste after `/glitch-plan` in a fresh window. Do not paste it yourself.
9. Write `Plan: not yet made` in files 03, 04 and 05.
10. STOP. Tell the user to come back to this skill when `/glitch-plan` has written the plan. Stage 6 and stage 7 need the plan.
11. On return, add the plan's path on the `Plan:` line in files 03, 04 and 05. Then go on to stage 6.

The plan is the source of truth for the tasks.
Files 04 and 05 record what was asked and where the plan is.

### Stage 6 on this road

Stage 6 runs after `/glitch-plan` has written the plan, and before the build.
It records what you intend and the builder level the plan names.
Start from the latest mapping: file 05's revision note if there is one, else file 00.
In file 06, write the builder level the plan names.
Write `pending` for "Tiers actually used".
Stage 7 resume records what happened.

### Stage 7. Review and integrate, run by `/glitch-execute`

You shape this stage; you do not replace it.

1. Check that the plan's build choices say `orchestration: glitch`.
2. Tell the user to run `/glitch-execute` on the plan in a fresh window.
3. Write `studio/07-review-and-integrate.md` now with `Picked: pending` and what it waits for. STOP. Tell the user to come back to this skill after `/glitch-execute` finishes. Stage 8 needs a built product.

On resume after the build, do these steps in order:

1. Fill in file 04 from git history and the build's report: the freeze commit, and "Changes after freeze".
2. Fill in file 05: "Stops raised". A lane that needed a contract change stopped and asked. Record each stop in file 07 too.
3. Fill in file 06: "Tiers actually used", the builder level the plan actually names, and any revision the build drove.
4. Record the plan's archived path (under `plans/archive/`) in files 03, 04 and 05, beside the original path.
5. Read the lane commits in order from git history. On this road, lanes commit in order on the same branch, one commit per lane, scoped to its folder. There are no lane merges. Record in file 07 each lane commit, the commit order and the test result after each lane commit.
6. For each lane commit, check whether the build already ran a read-only review by a different model family. If it did not, commission one now. It is read-only and reads only that lane's diff. Read the family map in file 06. Record its findings and result in file 07. If no other family is reachable, write same-family and ask the user to decide.
7. A defect goes back as a fix task through `/glitch-plan`. Give the user the task text to paste after `/glitch-plan` in a fresh window. Then give the `/glitch-execute` line it prints. File 07 stays `Picked: pending` until every fix task found at this stage has run.
8. Every repair commit, from stage 7, 8 or 9, gets the same read-only cross-family review. Rerun the tests after it. Record both in file 07 under its lane, before the stage 8 proof or the finish.
9. File 07 records for each lane: the review result, the findings, the critic's model and family (or "same-family"), the critic's result, the lane commit and the test result after that commit. It also records the commit order and the user's decision when a review was same-family. Replace `Picked: pending` only when every fix task has run.

### Stages 8 and 9 on this road

A fix task found in stage 8 or 9 goes through `/glitch-plan`, never to a lane directly.
Give the user the task text to paste after `/glitch-plan` in a fresh window.
Then give the `/glitch-execute` line it prints.
Write the file with `Picked: pending` and the open fix task.
STOP until the fix task has run.
Review the repair commit as in stage 7 resume step 8.
Then prove the part again, or rerun every failed stage 9 check, record the new result and evidence, and replace `Picked: pending`.
After a stage 9 repair, refresh the stage 8 proof for that part.
Where the general text says "after the lane's fix is merged", read it as "after the repair commit".

In stage 9, also audit three controls and record each result with its evidence in file 09: least access, reply validation, and a fail-closed fallback.
The runtime-model rules were asked for as tasks in the planning brief.
You audit them now; you do not design them.

### Evidence files on this road

- Files 03, 04 and 05 carry a `Plan:` line. Until `/glitch-plan` has made the plan, it reads `Plan: not yet made`, and the skill stops at the hand-off. After the build, the archived plan path is added beside it.
- Before the build, files 04 and 05 may hold `pending` for the freeze commit, "Changes after freeze" and "Stops raised", and file 06 for "Tiers actually used". A `pending` value does not make a file unfinished. The three ending lines decide that. Stage 7 resume must replace every `pending` value.
- File 06 also holds the builder level the plan names, and a revision note or `none`.
- File 07 records the reviews and the lane commit order from the build run by `/glitch-execute`. It records the review and test result of every repair commit, under its lane.
- Files 07, 08 and 09 stay `Picked: pending` while a fix task is open. File 08 is never `Picked: none`.

### Resume rule on this road

Run this first, before the general resume rule continues.

1. If any of files 03, 04 and 05 says `Plan: not yet made`, ask the user whether `/glitch-plan` has written the plan. If it has, put its path on the `Plan:` line in all three files, then go on to stage 6. If it has not, give the user the brief again and STOP.
2. If file 07 says `Picked: pending`, STOP until the build and every fix task have run. Then update file 07 first. Then do the stage 7 resume steps above.
3. If file 08 or 09 says `Picked: pending`, STOP until its fix task has run. Then review the repair commit as in stage 7 resume step 8, finish the checks in that file, and replace `Picked: pending`.
4. A pending plan, build or repair always sends the user back to it. Never advance a pending Glitch build to proof.
5. If none of these applies, continue at the first missing number, as in the general resume rule.
6. Tell the user: "Resuming at stage N. Files 00 to N-1 exist."

If `Road: glitch` is recorded but `/glitch-plan` is not available now, tell the user and ask whether to stop or switch to the general road.
Record a switch in file 00.

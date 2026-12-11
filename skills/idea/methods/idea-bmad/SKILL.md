---
name: idea-bmad
description: Run by a method-led planning prompt from the idea skill. Runs the BMAD method stages: analyst, product manager, architect and scrum master documents before glitch-plan.
license: MIT
---

# Idea BMAD

You are one stage of a method-led planning prompt, or the first stage and the coordinator.

## Coordinator

You may run as one stage, or as the first stage and the coordinator. When this skill is named on the prompt's first line, you are the coordinator. Read `## Method stages` and run the stages in order. Run the `method-dir` command line exactly as the prompt gives it, once, before the first stage. Each stage writes its documents into that stage's folder (`path` in `method-dir`'s output for that stage). When a stage names another skill, load that stage's skill by name (`/<skill>` in Claude Code, `$<skill>` in Codex) and run its stage procedure. After the last stage, follow `## Record and plan` exactly: run `record-method`; on `method_docs_incomplete` fix the named gaps in the stage that owns them and run it again; on ok run the glitch-plan skill with the returned text (`next.claude` in Claude Code, `next.codex` in Codex).

## Stage: BMAD

Run four roles in order, one document each. Keep BMAD's document order only: no upstream BMAD code, no persona names, never install upstream BMAD, no `_bmad-output/` folder.

1. Analyst writes `brief.md`: problem, users, outcome and constraints, from the planning source's Discovery and Exploration.
2. Product manager writes `prd.md`: functional and non-functional requirements, with acceptance per requirement.
3. Architect writes `architecture.md`: components, data, boundaries, risks and decisions.
4. Scrum master writes `stories.md`: epics first, then one `## Story <n>: <title>` section per story; each story is one buildable slice and each section carries a line `Acceptance: <non-empty text>`.

The four documents cover this stage's own scope only. When this is the whole-idea stage, a sketch item that has its own stage in `## Method stages` stays out of them: it is not a story here, not a requirement or constraint the other work waits for, and its question is not answered in these documents. Name it once in `brief.md` as handled by its own stage. Its work belongs to its own stage, no story depends on it or waits for it, and the story order never starts with it.

## Stage rules

Before each document, ask its open questions in ONE structured question and wait for the answer; never write a document before its question is answered, and never write two documents in one step (Claude Code: `AskUserQuestion`; Codex: its native question tool, else a numbered `DECISION:` block). If the document is listed in `method-dir`'s `existing`, show it and ask whether to replace or keep it in one structured question. Write only to the paths `method-dir` returned. Never call `record-method` or glitch-plan inside a stage. Never write code. Write headings outside code fences: the checker ignores fenced headings.

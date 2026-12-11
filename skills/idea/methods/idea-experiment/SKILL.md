---
name: idea-experiment
description: Run by a method-led planning prompt from the idea skill. Runs the Experiment First method stage: hypothesis, measure and stop rule before glitch-plan.
license: MIT
---

# Idea experiment

You are one stage of a method-led planning prompt, or the first stage and the coordinator.

## Coordinator

You may run as one stage, or as the first stage and the coordinator. When this skill is named on the prompt's first line, you are the coordinator. Read `## Method stages` and run the stages in order. Run the `method-dir` command line exactly as the prompt gives it, once, before the first stage. Each stage writes its documents into that stage's folder (`path` in `method-dir`'s output for that stage). When a stage names another skill, load that stage's skill by name (`/<skill>` in Claude Code, `$<skill>` in Codex) and run its stage procedure. After the last stage, follow `## Record and plan` exactly: run `record-method`; on `method_docs_incomplete` fix the named gaps in the stage that owns them and run it again; on ok run the glitch-plan skill with the returned text (`next.claude` in Claude Code, `next.codex` in Codex).

## Stage: experiment

Write one document, `experiment.md`, with three non-empty sections:

- `## Hypothesis`, from the Exploration `experiment.question`; a customer or value hypothesis, or technical feasibility.
- `## Measure`: the evidence and the success criterion with the number or observation that counts; say whether exploratory code is throwaway or production-quality.
- `## Stop rule`, from `experiment.stop_rule`: when to stop, change or proceed.

When an Exploration field named above is empty (always the case for an item stage), ask the operator for it in the stage's structured question instead.

## Stage rules

Before each document, ask its open questions in ONE structured question and wait for the answer; never write a document before its question is answered (Claude Code: `AskUserQuestion`; Codex: its native question tool, else a numbered `DECISION:` block). If the document is listed in `method-dir`'s `existing`, show it and ask whether to replace or keep it in one structured question. Write only to the paths `method-dir` returned. Never call `record-method` or glitch-plan inside a stage. Never write code. Write headings outside code fences: the checker ignores fenced headings.

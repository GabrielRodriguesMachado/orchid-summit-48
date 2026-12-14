# Join drafts in code

## Context

An error explanation needs the actual decline code before the search can find the right page.

## Options

- Let the last agent rewrite all earlier work.
- Pass findings forward and concatenate the drafts.

## Measurement

In an earlier S08 system with joined drafts and review, 269 of 273 cases passed across three rounds. That run lacked code verification, action handling and summarization. Agent-led merging was unmeasured.

## Decision

Execute the plan in order. Knowledge receives Support findings. Code joins drafts without an agent rewriting another agent's work. Personality must resolve repetition in the combined draft.

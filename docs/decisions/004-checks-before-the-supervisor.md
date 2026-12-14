# Check evidence before review

## Context

An unsupported amount can survive fluent rewriting. A failed review must not open a ticket.

## Options

- Rely on a model alone.
- Check in code before a supervisor reviews the answer.

## Measurement

In S15, `claude-haiku-5-5` gave 144 accepted steps in 144 reviews. `gpt-6-luna` missed 2 of 144. S08 observed an unwanted ticket after a second revision. The same cases without code checks lack a paired measurement.

## Decision

Check values in code first. With `ANTHROPIC_API_KEY`, use the other provider's Haiku supervisor first and the agents' model second. Without it, use only the agents' model. Missing verdicts or persistent failures after two repairs give `unconfirmed`. The supervisor can only offer an attendant. Review adds latency and can withhold a correct answer.

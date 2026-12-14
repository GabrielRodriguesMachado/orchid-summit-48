# Pause human service on a ticket

## Context

An operator may reply much later. A stale event must never resume a different service.

## Options

- Keep service entirely outside the graph and append a note at closure.
- Pause after the opening pair and authorize every resume against the ticket.

## Measurement

S08 measured LangGraph 1.3.0 with PostgresSaver 3.2.1. Two messages renewed the pause with one opening. Each of three endings produced one note and one notice. A stale protocol caused zero invocations. An isolated update with PostgresSaver added one message without a pending node. The full external service alternative was unmeasured.

## Decision

Only the merchant requests opening. Either participant may close. Pause the graph and check the ticket, conversation, merchant and interrupt on each resume. Reconciliation costs additional state reads and recovery paths. Recreate a missing pause for an open ticket or complete the note without repeating a committed closure.

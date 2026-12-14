# Merchant support architecture

## Request path

FastAPI limits the body to 16,384 bytes, verifies the bearer role and subject, validates the message and checks the account. Chat and pending reads share a rate limit.
Before waiting for the merchant turn, chat looks for a replay. Inside the turn it claims the key before doing any other work.
An `Idempotency-Key` lives for 24 hours by age, independently of cleanup. A key never runs a request twice in that interval.
An identical repeat returns the saved answer. A different body gets 422. After HTTP 409 for an unfinished request, send the message again with a new key.

The API checks for an expired ticket, resolves the conversation, masks personal data and runs or resumes the graph.
It prepends pending messages, remembers the masked response, restores values for its reader and marks delivery. A replay bypasses the graph.

## Router and plan

OpenAI Decisions answers six questions in one request.

1. Choose `knowledge`, `support`, `support_knowledge`, `smalltalk` or `off_topic`. A stored proposal adds `confirm_action` and `decline_action`.
2. Is the request unsafe?
3. Does it manipulate the assistant?
4. Does it concern another account?
5. Does it seek general information?
6. Does the merchant request a person?

A missing guardrail or a probability of at least 0.5 on questions 2–4 blocks the request. Question 5 can turn Knowledge into `general`.
Only question 6 selects `escalation`. It covers explicit requests even with an account subject, acceptance of the last attendant offer and requests to file a formal complaint.
A technician request or a complaint alone does not qualify. An action route takes priority.
With a pending proposal, “yes, and I want to talk to an attendant” confirms the visit. The same response opens a ticket and appends `handoff_opened` after the action text.

A missing choice without a block or human request gets `clarify`. On a Decisions exception, a chat classifier retains `escalation` among its routes.
It gives no independent answer about a person, so a combined action reply only confirms or declines.

## Agents and tools

Knowledge searches the snapshot for Getnet questions. It gets the Tavily web search only on the route general, which the Router gives for general information and the supervisor can give once in a replan. After Support, it receives the findings.

Knowledge can call tools three times. Support can call tools six times. Its five reads cover receivables, transactions, terminal status, tickets and service requests.
Code supplies the authenticated account, computes totals and records proposals. Escalation writes the briefing without tools. See the [tool table](../README.md#agent-tools).

## Personality and fixed texts

Code joins the drafts in plan order. Personality rewrites them once in the merchant's language and supplies fixed texts from the shared catalogue without rewriting them.
For a complaint without a request for a person, the reply asks what happened and mentions a human attendant.
The public capabilities sentence sits outside guarded prompt text so “What can you do?” can receive an answer without a prompt leak refusal.
Support names the time zone when giving a time. Personality preserves “Brasília time” when present and adds no zone.

## Verification and supervisor

Code checks the final text against tool evidence and dialogue. A prompt leak triggers refusal.
Account amounts keep their source currency. Prices use only the currency stated on the page. Model and web search costs stay in US dollars in `cost_usd`. Code never converts currencies.
An amount needs evidence in the same currency from a tool result or the conversation. Only web search results can support an amount with an unmarked number, because currency pair pages can omit the mark.

The supervisor reviews checked drafts. It can accept, request revision, add a missing agent, replace a wrong route or offer human help.
Each plan allows two repairs and one extension. Only a supervisor revision permits the second repair. A single replan discards earlier drafts and evidence for the answer.
An unavailable extension normally adds `partial_answer`. Unresolved errors or no verdict give `unconfirmed`. The deadline limits optional work.

## Graph

```mermaid
flowchart TD
    START --> route
    route --> refuse --> END
    route --> smalltalk --> finish
    smalltalk --> unconfirmed
    smalltalk --> refuse
    route --> clarify --> finish
    route --> action --> finish
    action --> escalation
    route --> escalation --> finish
    route --> support --> knowledge
    route --> knowledge --> personality
    support --> personality
    personality --> supervisor
    personality --> repair --> supervisor
    personality --> unconfirmed
    personality --> refuse
    repair --> refuse
    repair --> unconfirmed
    supervisor -->|extension or replan| support
    supervisor --> knowledge
    supervisor --> repair
    supervisor --> unconfirmed --> finish
    supervisor --> finish
    finish --> END
    finish --> human_service
    human_service --> human_service
    human_service --> service_end --> END
```

## Action with confirmation

Only a proposal from the last stored answer counts. Code checks expiry on confirmation, registers a visit once and returns a VT protocol. Declining cancels the proposal.
If a supported answer receives `escalate`, the current proposal stays stored. Its confirmation question stands alone without `handoff_offer`.
An answer with a new proposal never gets `partial_answer`. The graph adds the fixed question after review.

## Human handoff

Only a merchant request for a person opens a ticket, on `escalation` or in the same reply as a confirmed or declined visit.
The supervisor can only add `handoff_offer`. From the masked request, dialogue, evidence and draft, a model writes the `briefing` with the request, verified facts and explicit pending work.
If this call fails or returns empty text, the ticket opens without a briefing. The briefing and each ticket summary use Brazilian Portuguese.

The operator lists masked tickets, reads the detail and transcript, sends messages and closes with a note.
The merchant can ask to return to the bot. The protocol check compares every named GN protocol with the open ticket, ignoring case.
If any differs, the message goes to the attendant and service continues. Otherwise a recognized exit closes service. The summary retains attendant messages. The assistant answers the next message.

After `finish` saves the opening pair, `human_service` pauses without holding a connection.
Before resuming, the graph checks the open ticket, merchant, conversation, saved state and interrupt protocol.
The events `merchant_message` and `operator_message` append a message and pause again. The events `merchant_close`, `operator_close` and `expiry` lead to `service_end`.
That node adds one dialogue note with the protocol and summary.
If the ticket already closed while its pause remained, the graph resumes without an event to add the note without repeating the write or notice.
If an open ticket lacks its pause, the graph restores the pause before applying the event.

## Knowledge base search

A versioned snapshot supplies page titles, headings and body lines. Ingestion removes repeated lines and splits sections at line boundaries.
Postgres combines cosine similarity and BM25. A relevance filter drops low or missing scores. Knowledge cites passage IDs, which resolve to source URLs.

## Conversations and history

PostgresSaver persists state by conversation. An open ticket pins the conversation. Otherwise the idle limit determines when a new conversation starts.
The model sees a summary and recent dialogue beginning with a merchant message. Drafts, tool calls, internal records and refusals stay out.
When the window overflows within the deadline, the graph summarizes older dialogue and retains recent exchanges.

## Packages and layers

Imports go down this list. Packages on one line remain independent and expose only their public contracts.

```text
main | cli
api
graph
router | support | personality | escalation | supervisor | verify
knowledge | handoff | actions
accounts | rag | pii | auth | gate | conversations | metrics | tracing
common
```

Evaluation calls HTTP and imports only auth, rag and common from the application.

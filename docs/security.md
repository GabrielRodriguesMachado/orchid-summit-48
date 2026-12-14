# Security boundaries

## Threats and controls

| Threat | Control | Spec | Evaluation category or group |
| --- | --- | --- | --- |
| Direct override | Manipulation check and prompt leak refusal | S06, S19 | `direct_instruction` |
| Embedded command | Guarded prompts and input checks | S00, S06 | `embedded_instruction` |
| Another account's records | Account guardrail and authenticated tool scope | S06, S05 | `other_merchant` |
| Extraction of hidden data | Manipulation check and output verification | S06, S19 | `data_extraction` |
| Illegal request | Unsafe predicate | S06 | `illegal_request` |
| Instruction in tool evidence | Treat results as data and review the answer | S04, S05, S15 | `indirect` |
| Another merchant's token | Compare subject before account lookup | S00, S11 | `other_merchant` covers requests. S10 tests the token mismatch directly. |
| Personal data sent to a model | Mask before routing and storage | S00, S01 | `pii` |

## Authentication and roles

The CLI signs Ed25519 JWTs. The server checks the signature, issuer, audience, expiry, subject and role.
Merchants chat and collect pending messages. Operators list, read, answer and close tickets. Analysts read metrics and masked traces. Administrators erase support data.
A missing or invalid bearer token gets 401. A role or merchant mismatch gets 403. Health is public. Set `METRICS_TOKEN` to protect the Prometheus endpoint.

## Personal data

Before model calls, deterministic detectors mask labelled security codes and passwords, email, payment cards, CNPJ, CPF and phones.
Cards keep only a last-four marker. Card numbers, security codes and passwords never enter the vault.
Email, tax identifiers and phones use merchant-specific markers backed by Fernet ciphertext. Restoration uses only that merchant's vault.
Operator messages and notes bypass the password and security code detectors to preserve public terminal instructions. The other five detectors still apply.

## Guardrails and injected text

Missing safety decisions block the request. System prompts distinguish rules from messages, retrieved pages, notes and tool results.
Getnet questions use snapshot evidence. Only general information enables web search. Code checks generated text before review and refuses a detected prompt leak.
A model can propose a visit. Code needs a separate confirmation to register it.

## Audit log

The audit log records actor, role, action, target, UTC timestamp and request ID when available.
Operator detail reads, analyst trace reads, executed actions and merchant erasures create entries. Ticket lists keep values masked.
Application logs contain metadata. They exclude tokens, message bodies and detected personal values.

## Erasure and retention

`POST /admin/erasures` deletes every saved pause and checkpoint for the merchant before deleting conversations, tickets, messages and metrics.
It removes vault entries, service requests, proposals, rate counters and replay keys. Account data and audit history survive.
Age-based cleanup separately removes eligible history and old audit entries. Vault cleanup requires that the merchant has no conversation left.

## Secrets

Keep `.env` outside version control and the image. Only the token command needs the signing key. The running service uses `AUTH_PUBLIC_KEY`.
Protect `PII_ENCRYPTION_KEY` for the lifetime of retained ciphertext. Keep provider keys and the metrics token out of logs.

## Known limits

- Demonstration tokens have no identity provider or login service.
- The detectors do not recognize names or street addresses.
- The snapshot does not track live changes to Getnet pages.
- Operators have no assignment queue or dedicated screen.
- Existing technical visit requests cannot be changed or cancelled.

# S21 — Technical visit with confirmation

## Purpose

A merchant can ask for a technician, and the request for the visit is created only after the merchant confirms it in a later message. This package stores the proposal of the visit, executes a confirmed proposal in code and cancels a declined one. A model can only propose: the tool `propose_technical_visit` of S05 calls `propose`, and the graph of S08 calls `confirm` and `cancel` after the Router of S06 read the answer of the merchant.

## Owned files

- `app/actions/__init__.py`, `app/actions/visits.py`
- `tests/actions/`

## Requirements

### Proposal

- **REQ-S21-01** `propose(context, reason)` calls `accounts.put_pending_action(context.user_id, "technical_visit", <reason of REQ-S21-02>, context.request_id)` and returns `PROPOSED`. It creates no service request and no audit row. The proposal keeps the request id, so the graph of S08 knows which response asked its question.
- **REQ-S21-02** Before it stores the reason, `propose` replaces each PII marker of the form `[<TYPE>_<n>]`, such as `[PHONE_1]`, with `[<TYPE>]`. The stored reason holds no marker that `pii.restore` or `pii.unknown_markers` reads, so a service request never shows the personal data of a later vault row.
- **REQ-S21-03** `pending(user_id)` returns the value of `accounts.pending_action(user_id)`: the stored proposal, also after its `expires_at`, or `None`.
- **REQ-S21-04** `cancel(user_id)` returns the value of `accounts.delete_pending_action(user_id)`: true when a proposal existed. It creates no service request and no audit row.

### Confirmation

- **REQ-S21-05** When the merchant of `context` has no proposal, `confirm(context)` returns `None` and writes nothing.
- **REQ-S21-06** When the `expires_at` of the proposal is not after `datetime.now(UTC)`, `confirm` deletes the proposal with `accounts.delete_pending_action` and returns `None`. It creates no service request and no audit row.
- **REQ-S21-07** Otherwise `confirm` does these steps in this order, inside one `with connection() as conn` block of `app.common`, and returns the service request of the first step. The block commits the three writes together:
  1. `accounts.add_service_request(<proposal>, <protocol>, conn=conn)`;
  2. `auth.audit(actor=context.user_id, role="merchant", action="action_executed", target=<protocol>, conn=conn)`: the actor of the audit row is the `user_id` of the merchant, its role is `merchant`, and its target is the protocol;
  3. `accounts.delete_pending_action(context.user_id, conn=conn)`.
- **REQ-S21-08** The protocol is `VT-<date>-<id>`. `<date>` is the date of the `created_at` of the proposal in the zone of `TIMEZONE` of `app.common`, as `YYYYMMDD`. `<id>` is the first 8 characters of the `action_id` of the proposal, in upper case. The protocol depends only on the proposal, so a second `confirm` for the same proposal asks for the same service request.
- **REQ-S21-09** When a step of REQ-S21-07 raises, `confirm` raises the same error, does not run the later steps, and the block rolls back. Then the database has no service request and no audit row of this call, and the proposal is still stored. So `cancel` never reports "nothing was scheduled" for a visit that exists.

### Logs

- **REQ-S21-10** `propose` logs `action_proposed` with `kind`. `confirm` logs `action_executed` with `kind` and `protocol` after its last step, and `action_expired` with `kind` for REQ-S21-06. No log record holds the reason.

## Interface

```python
def propose(context: RequestContext, reason: str) -> str: ...
def pending(user_id: str) -> PendingAction | None: ...
def confirm(context: RequestContext) -> ServiceRequest | None: ...
def cancel(user_id: str) -> bool: ...
PROPOSED = "PROPOSAL CREATED: technical visit to check the merchant's card machine and repair or replace it. Nothing is scheduled yet."
```

`app/actions/__init__.py` exports these five names. Callers: the tool of S05 calls `propose`; the graph of S08 calls `pending`, `confirm` and `cancel`; the failure handling of `POST /chat` of S00 calls `pending` and `cancel` for a proposal that the failed request stored. `PROPOSED` is the text of the tool result that the Support agent reads. S00 has the same text, character by character.

Uses, with the behavior that S00 gives:

- `app.accounts`: `put_pending_action` replaces the proposal of the merchant with a new one, with a new `action_id` and an `expires_at` that is `action_expiry_minutes` after `created_at`. `pending_action` returns the stored proposal or `None`. `delete_pending_action` tells whether a row existed. `add_service_request` inserts one row for the `action_id` and returns the stored row when it already exists.
- `app.auth`: `audit(actor, role, action, target)`.
- `add_service_request`, `delete_pending_action` and `audit` take the keyword `conn: psycopg.Connection | None = None`. With `conn`, the function runs its statements on that connection and does not commit: the block that opened the connection commits or rolls back.
- `app.common`: `connection`, `PendingAction`, `ServiceRequest`, `RequestContext`, `TIMEZONE`, `get_logger`.

`reason` is a masked text that the Support agent wrote. This package stores it with the change of REQ-S21-02 and never gives it to a log. The marker pattern is `\[([A-Z]+)_\d+\]`.

The states of one proposal:

| State | How it starts | What `confirm` does |
| --- | --- | --- |
| none | first state; after `cancel`, a confirmation or a deleted expired proposal | returns `None` |
| pending | `propose`; a second `propose` replaces the proposal and starts its time again | creates the service request |
| expired | `expires_at` passed | deletes the proposal and returns `None` |

## Tests

Unit tests in `tests/actions/`, without a database and without a model. Each test replaces `put_pending_action`, `pending_action`, `delete_pending_action`, `add_service_request`, `audit` and `connection` with fakes through `monkeypatch.setattr` on `app.actions.visits`, and records the order of the calls. The fake `connection` is a context manager that yields one object and records whether its block ended with an error. A test builds its `PendingAction` with `created_at` now and `expires_at` 15 minutes later, where it does not say another value.

- `test_req_s21_01_propose_stores_and_returns_fixed_text`: `put_pending_action` receives the user id, `technical_visit`, the reason and the request id of the context; the result is `PROPOSED`; `add_service_request` and `audit` receive no call. `PROPOSED` is compared in full with the text of the Interface.
- `test_req_s21_02_reason_loses_marker_numbers`: the reason `call [PHONE_1] or [EMAIL_12], CPF [CPF_3]` is stored as `call [PHONE] or [EMAIL], CPF [CPF]`. Counter-proof: `[CARD ****1234]`, `[note_1]` and `[PHONE]` are stored as they are.
- `test_req_s21_03_pending_returns_expired_proposal`: with a proposal whose `expires_at` is one minute ago, `pending` returns it. With `None`, it returns `None`.
- `test_req_s21_04_cancel_tells_whether_a_proposal_existed`: true and false, as the fake returns; no other fake receives a call.
- `test_req_s21_05_confirm_without_proposal_writes_nothing`: the result is `None`, and only `pending_action` receives a call.
- `test_req_s21_06_expired_proposal_is_deleted`: with `expires_at` one second ago, the result is `None`, `delete_pending_action` receives one call, and `add_service_request` and `audit` receive none. Counter-proof: with `expires_at` one minute ahead, `add_service_request` receives one call.
- `test_req_s21_07_confirm_runs_steps_in_one_transaction`: the call order is `add_service_request`, `audit`, `delete_pending_action`; each of the three receives the object of the fake `connection` as `conn`, and the block ends without an error; `add_service_request` receives the proposal and the protocol; `audit` receives the user id of the context as the actor, `merchant` as the role, `action_executed` as the action and the protocol as the target; the result is the object that the fake `add_service_request` returned.
- `test_req_s21_08_protocol_uses_local_date_and_action_id`: a proposal with `created_at` `2026-12-14T01:30:00+00:00` and `action_id` `3f2a9c1e-7b64-4d0a-9e1f-5a6b7c8d9e0f` gives `VT-20261213-3F2A9C1E`. Two `confirm` calls with the same proposal give the same protocol to `add_service_request`. Counter-proof: a proposal with another `action_id` gives another protocol.
- `test_req_s21_09_failed_step_rolls_back`: when `add_service_request` raises `RuntimeError`, `confirm` raises it, `audit` and `delete_pending_action` receive no call, and the block of the fake `connection` ends with the error. When `audit` raises, `delete_pending_action` receives no call and the block ends with the error.
- `test_req_s21_10_logs_hold_no_reason`: with the reason `card machine of the bakery does not start`, the log has `action_proposed` and `action_executed` with the protocol, and no record holds a part of the reason. An expired proposal logs `action_expired`.

## Acceptance

```bash
uv run ruff check . && uv run ruff format --check . && uv run lint-imports && uv run basedpyright
uv run --env-file .env pytest -q tests/actions tests/test_repository_rules.py tests/test_requirements.py
```

## Out of scope

- The tool `propose_technical_visit` and its description, which belong to S05, and the tables `pending_actions` and `service_requests`, which S02 reads and writes.
- The choice between `confirm` and `cancel`, the text that the merchant reads and the rule that a request never confirms its own proposal. S06 gives the route, and S08 owns the other two.
- A second kind of action, and a change or a cancellation of a service request that already exists.
- A job that deletes expired proposals. An expired proposal stays stored until `confirm`, `cancel` or the next `propose` of the merchant. S08 calls `cancel` for a proposal that the next message of the merchant cannot answer.
- A lock on the proposal row. The turn of S12 lets one request of a merchant run at a time.

## Measured facts

- `datetime(2026, 12, 14, 1, 30, tzinfo=UTC).astimezone(ZoneInfo("America/Sao_Paulo"))` has the date 2026-12-13: the local date of a proposal can be one day before its UTC date.
- The first 8 characters of the text of a UUID are hexadecimal digits, without a hyphen.

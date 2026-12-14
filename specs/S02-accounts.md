# S02 — Accounts, proposals and service requests

## Purpose

The Support agent reads the merchant's own account through these functions: receivables, transactions, transaction totals and card machines, with optional filters and exact `Decimal` amounts. The actions package stores one proposal of a technical visit for each merchant and turns a confirmed proposal into a service request. `seed` loads the sample merchants and their evaluation copies, with dates relative to the local day.

## Owned files

- `app/accounts/`
- `tests/accounts/`

## Requirements

### Account data

- **REQ-S02-01** `user_exists` is true when `merchants` has the `user_id`, and false otherwise.
- **REQ-S02-02** Every query uses SQL parameters and filters by the `user_id` argument. A function never returns a row of another merchant, and a `user_id` with SQL text returns nothing.
- **REQ-S02-03** `start_date` and `end_date` bound `expected_deposit_date`, both inclusive. With `sale_date`, `receivables_schedule` keeps only the receivables of that sale date. Without `start_date` and without `sale_date`, the lower bound of `expected_deposit_date` is `local_today()` minus 30 days. With `status`, only that status. It has no row limit. Join on both merchant and transaction. Count the receivables of that merchant and transaction before applying any date or status filter. For each sale linked to one receivable, SQL returns the sale amount as gross_amount and the sale amount minus the deposit as fees. A missing, foreign or split sale gives two nulls, without dropping the deposit. The order is `expected_deposit_date`, then `sale_date`, then `receivable_id`, all ascending.
- **REQ-S02-04** `recent_transactions` returns at most `limit` transactions, newest `created_at` first. With `start_date` or `end_date`, it returns the transactions whose local date in `TIMEZONE` is within the bounds, both inclusive. With `status`, only that status.
- **REQ-S02-05** When `limit` is below 1 or above 20, `recent_transactions` raises `ValueError` and reads nothing.
- **REQ-S02-06** `terminal_status` returns every terminal of the merchant, ordered by `terminal_id`.
- **REQ-S02-07** Amounts are `Decimal` values with two decimal places, and instants are UTC-aware `datetime` values. A merchant without rows gets an empty list.
- **REQ-S02-19** `transaction_totals` returns one `TransactionTotal` for each pair of local date in `TIMEZONE` and status of the merchant's transactions, with their count and their sum, computed in SQL over every row that the filters of REQ-S02-04 select, without a row limit. The order is `local_date`, newest first, then the status. Without rows, the result is `[]`.
- **REQ-S02-08** "Today" is `local_today()` of `app.common`, computed in Python and passed as a parameter. No query uses `current_date`, `now()` or `localtimestamp` to decide which rows a merchant reads.

### Proposals and service requests

- **REQ-S02-09** `put_pending_action` stores the merchant's only proposal: when one exists, it replaces it. The stored row has a new UUID4 `action_id`, `created_at` now in UTC, and `expires_at` equal to `created_at` plus `action_expiry_minutes`. It returns that row.
- **REQ-S02-10** `pending_action` returns the stored proposal of the merchant, also after `expires_at`, or `None`.
- **REQ-S02-11** `delete_pending_action` deletes the proposal of the merchant and returns whether one existed.
- **REQ-S02-12** `add_service_request(action, protocol)` inserts the row `protocol`, `action.user_id`, `action.kind`, `action.reason`, status `requested`, `created_at` now. When a row with `action.action_id` exists, it inserts nothing and returns the stored row.
- **REQ-S02-13** `service_requests` returns the service requests of the merchant, newest first.
- **REQ-S02-20** `delete_pending_action` and `add_service_request` take an optional `conn`. With `conn`, the function runs its statements on that connection and does not commit, so its rows belong to the caller's transaction. Without `conn`, it uses its own `connection()` block.
- **REQ-S02-14** `delete_requests` deletes the proposal and the service requests of the merchant. It keeps the account rows and the rows of other merchants.

### Sample data

- **REQ-S02-15** After `seed`, `cliente1988` has one terminal `Get Smart`, `offline`, last seen three hours before the load, or at the start of the local day of the load when that is later; three approved credit transactions of `500.00`, `400.00` and `350.00` at 12:00, 13:00 and 14:00 local time of yesterday; three `scheduled` receivables of `485.00`, `388.00` and `339.50` for those sales, with deposit date tomorrow, total `1212.50`; and one declined credit transaction of `89.90` one minute before the last terminal contact, or at the start of the local day of the load when that is later, with `error_code` `ADQ 4-91`. The declined transaction is always of the local day of the load.
- **REQ-S02-16** After `seed`, `cliente2024` has one terminal `Get Clássica`, `online`, last seen at the load, and one approved debit transaction of `100.00` at 15:00 local time of yesterday with one `scheduled` receivable of `99.00`, deposit date tomorrow.
- **REQ-S02-17** `seed` also loads 24 copies of each merchant, `cliente1988-e1` to `cliente1988-e24` and `cliente2024-e1` to `cliente2024-e24`. A copy has the data of its merchant, and each of its row ids ends with the suffix of the copy.
- **REQ-S02-18** `seed` replaces the account rows of the 50 sample users in one transaction. A second run gives the same rows, and it restores a changed amount. The rows of other users stay. "Yesterday", "tomorrow" and the local times use `local_today()` and `TIMEZONE`.

## Interface

```python
def user_exists(user_id: str) -> bool: ...
def receivables_schedule(user_id: str, *, sale_date: date | None = None, start_date: date | None = None, end_date: date | None = None, status: Literal["scheduled", "paid"] | None = None) -> list[Receivable]: ...
def recent_transactions(user_id: str, *, start_date: date | None = None, end_date: date | None = None, status: Literal["approved", "declined"] | None = None, limit: int = 10) -> list[Transaction]: ...
def transaction_totals(user_id: str, *, start_date: date | None = None, end_date: date | None = None, status: Literal["approved", "declined"] | None = None) -> list[TransactionTotal]: ...
def terminal_status(user_id: str) -> list[Terminal]: ...
def service_requests(user_id: str) -> list[ServiceRequest]: ...
def put_pending_action(user_id: str, kind: ActionKind, reason: str, request_id: str) -> PendingAction: ...
def pending_action(user_id: str) -> PendingAction | None: ...
def delete_pending_action(user_id: str, *, conn: psycopg.Connection | None = None) -> bool: ...
def add_service_request(action: PendingAction, protocol: str, *, conn: psycopg.Connection | None = None) -> ServiceRequest: ...
def delete_requests(user_id: str) -> None: ...
def seed() -> None: ...
```

- `TransactionTotal`, a frozen dataclass of `app.common.contracts`: `local_date: date`, `status: Literal["approved", "declined"]`, `transactions: int`, `total: Decimal`. The query groups by `(created_at AT TIME ZONE %s)::date`, with `TIMEZONE` as the parameter.
- Types `Receivable`, `Transaction`, `TransactionTotal`, `Terminal`, `PendingAction`, `ServiceRequest` and `ActionKind`, the functions `connection`, `get_settings`, `local_today`, `local_now` and the constant `TIMEZONE` of `app.common`. Tables `merchants`, `terminals`, `transactions`, `receivables`, `pending_actions` and `service_requests` of S00.
- A transaction date bound becomes an instant range: `start_date` at 00:00 in `TIMEZONE` inclusive, and the day after `end_date` at 00:00 in `TIMEZONE` exclusive.
- `PendingAction.action_id`, `PendingAction.request_id` are the `uuid` columns as text: the queries select them with `::text`. `request_id` is the request id of the proposing request, a UUID text.
- `put_pending_action` is one `INSERT ... ON CONFLICT (user_id) DO UPDATE ... RETURNING`. `add_service_request` is one `INSERT ... ON CONFLICT (action_id) DO NOTHING`, followed by a `SELECT` of the row of `action_id`.
- Sample row ids: terminal `terminal-<user>`; sale `sale-<n>-<user>`, with `n` 0, 1 and 2 for the sales of 500.00, 400.00 and 350.00 of a `cliente1988` user and `n` 0 for the sale of a `cliente2024` user; receivable `deposit-sale-<n>-<user>`; declined transaction `declined-<user>`. `<user>` is the full id, such as `cliente1988-e3`. The merchants and the copies hold the same amounts. `card_last4` is null.
- Callers: S00 calls `user_exists` in the API, S05 calls the five account readers, S21 calls the proposal and service request functions, with `conn` in `actions.confirm`, S13 calls `delete_requests`, and `python -m app.cli seed` calls `seed`. The callers validate the filter values that a model writes; this package receives typed values.

## Tests

Unit tests in `tests/accounts/`, against the Postgres of `docker compose`. Except for `seed`, each test writes rows for `unique_user_id` (a test that needs `merchants`, terminals or transactions inserts the merchant row) and deletes them at the end. A test that needs a fixed "today" replaces `local_today` in the module that looks it up.

- `test_req_s02_01_user_exists`: true for an inserted merchant, false for an unknown id.
- `test_req_s02_02_rows_of_one_merchant_only`: with rows for two merchants, each function returns only the rows of the requested one; `"x' OR '1'='1"` returns empty lists.
- `test_req_s02_03_fees_require_a_single_sale_of_this_merchant`: a deposit without a sale keeps its amount and has null `gross_amount` and `fees`. A sale of 100 with one deposit of 97 gives 100 and 3. A deposit of another merchant linked to that sale keeps its amount and has two nulls. It does not count as a split for the owner.
- `test_req_s02_03_split_before_filters`: a sale of 100 has two deposits of 48 on different days. Both deposits keep 48 and have null gross and fees. Select one day. Only its deposit remains, with 48 and two nulls.
- `test_req_s02_03_receivables_default_window`: with today fixed, a deposit date 30 days ago is returned and one 31 days ago is not; a future deposit date is returned; the order of the requirement.
- `test_req_s02_03_receivables_filters`: inclusive bounds on the deposit date; `status="paid"` drops the scheduled rows; a `start_date` 40 days ago returns the row that the default window drops. `sale_date`: two sales of different days with one deposit date give one row for the first day; a sale of 60 days ago with a deposit of 50 days ago is returned with `sale_date=<that day>`, and is not returned without arguments; `sale_date` with `end_date` before the deposit returns nothing.
- `test_req_s02_04_transactions_order_limit_and_filters`: 12 rows give 10 by default, newest first, and 3 with `limit=3`; a transaction at 01:30 UTC of one day belongs to the local day before, so a filter on that local day returns it and a filter on the UTC day does not; `status="declined"` returns only the declined row.
- `test_req_s02_19_totals_cover_every_filtered_row`: 21 approved transactions of `100.00` on one local day and one declined give `recent_transactions(limit=20)` 20 rows and the totals `(day, "approved", 21, Decimal("2100.00"))` and `(day, "declined", 1, ...)`; the 01:30 UTC case of REQ-S02-04 is grouped on the local day before; `status="declined"` keeps one item; a merchant without rows gets `[]`.
- `test_req_s02_05_limit_outside_range_raises`: `0` and `21` raise `ValueError`; `1` and `20` work.
- `test_req_s02_06_terminals_ordered_by_id`.
- `test_req_s02_07_types_and_empty_results`: `Decimal("1212.50")` keeps two places; `created_at` has a UTC offset of zero; a merchant without rows gets `[]`.
- `test_req_s02_08_today_comes_from_local_today`: with `local_today` replaced by a date 100 days in the past, the default window returns a receivable that the real date drops.
- `test_req_s02_09_new_proposal_replaces_old`: two calls give two `action_id` values, one row, the second reason, and `expires_at - created_at` equal to the setting.
- `test_req_s02_10_pending_action_survives_expiry`: with `expires_at` set in the past by the test, the row is still returned; `None` for a merchant without one.
- `test_req_s02_11_delete_pending_action_reports_existence`: `True`, then `False`.
- `test_req_s02_12_service_request_once_per_action`: two calls with one action give one row and equal results; the row has the fields of the action and status `requested`.
- `test_req_s02_13_service_requests_newest_first`.
- `test_req_s02_20_conn_joins_the_caller_transaction`: with a stored proposal, inside one `connection()` block, `add_service_request(conn=...)` and `delete_pending_action(conn=...)` run, then the block raises: no service request exists and the proposal is still there. The same block without the error leaves the request and no proposal.
- `test_req_s02_14_delete_requests_keeps_account_rows`: the proposal and the requests are gone; the terminal row of the merchant and the requests of another merchant stay.
- `test_req_s02_15_seed_cliente1988`, `test_req_s02_16_seed_cliente2024`: the values of the requirements, read through the public functions; the sales are on yesterday's local date and the deposits on tomorrow's.
- `test_req_s02_15_seed_respects_local_midnight`: at 03:00:30 the contact is 00:00:30 and the decline is 00:00. With the clock at 12:00 local time, the terminal contact is at 09:00 and the declined transaction at 08:59. With the clock at 01:30 local time, both are at 00:00 of that day, and `recent_transactions` with that local day as `start_date` returns the declined transaction.
- `test_req_s02_17_seed_copies`: `cliente1988-e3` has the values of `cliente1988` and `cliente2024-e7` those of `cliente2024`, with other row ids; `cliente1988-e24` and `cliente2024-e24` exist, `cliente1988-e25` does not, and `merchants` holds 50 rows whose `user_id` starts with `cliente1988` or `cliente2024`.
- `test_req_s02_18_seed_is_repeatable`: two runs give the counts of one; after the test changes the amount of one receivable of `cliente1988-e4`, `seed` restores the total `1212.50`; rows of `unique_user_id` stay. The test changes only a copy: parallel tests read `cliente1988` and `cliente2024`.

The `seed` tests use the sample users and do not delete them.

## Acceptance

```bash
uv run ruff check . && uv run ruff format --check . && uv run lint-imports && uv run basedpyright
uv run --env-file .env pytest -q tests/accounts tests/test_repository_rules.py tests/test_requirements.py
uv run --env-file .env python -m app.cli seed
```

## Out of scope

- LangChain tools, receivable totals and the text that a model reads: S05 builds them from these rows.
- The protocol of a service request and the audit row: S21 builds them.
- Writes to the account tables other than `seed`.
- Sample proposals and sample service requests.

## Measured facts

- `(created_at AT TIME ZONE 'America/Sao_Paulo')::date` puts 01:30 UTC on the local day before; `count(*)` comes back as `int` and `sum` of `numeric(12, 2)` as `Decimal` with two places.
- PostgreSQL 17 in the `db` image runs with `TimeZone` `Etc/UTC`: `psycopg` 3.3.10 returns `timestamptz` values with that zone and `uuid` columns as `uuid.UUID`, so the text fields need `::text`.
- `INSERT ... ON CONFLICT (user_id) DO UPDATE ... RETURNING` returns the new row and keeps one row for the key. `ON CONFLICT (action_id) DO NOTHING RETURNING` returns no row on the second call, and a new `action_id` with a used `protocol` raises `UniqueViolation`.
- The error code `ADQ 4-91` has a page in the knowledge base: `/get-ajuda-erros-maquininha/erro-adq-4-91/`.

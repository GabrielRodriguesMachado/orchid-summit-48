# S11 — Auth

## Purpose

The API layer gets one signed token that names the caller and its role, and rejects every other token. The running service only verifies tokens, with a public key: only the command `python -m app.cli token`, which holds the private key, can sign one. An operator, an analyst or an administrator who reads personal data or changes a merchant's data leaves one audit row, with the id of the request that did it.

## Owned files

- `app/auth/`
- `tests/auth/`

## Requirements

- **REQ-S11-01** `issue_token(subject, role, private_key)` returns a JSON Web Token signed with `EdDSA` and the Ed25519 private key of the text `private_key`, with the claims `iss` = `auth_issuer`, `aud` = `auth_audience`, `sub` = `subject`, `role` = `role`, `iat` = now in UTC, and `exp` = `iat` plus `auth_token_minutes` minutes.
- **REQ-S11-02** For a token of `issue_token` that has not expired and was signed with the private key of `auth_public_key`, `verify_token` returns `Principal(sub, role)`, for each of the four roles.
- **REQ-S11-03** `verify_token` decodes with the public key of `auth_public_key`, the algorithm list `["EdDSA"]`, the configured audience and issuer, and the required claims `iss`, `aud`, `sub`, `role` and `exp`. When the library raises `jwt.InvalidTokenError`, `verify_token` raises `InvalidToken`.
- **REQ-S11-04** When the claim `role` of a valid signature is not one of the four roles, or the claim `sub` is empty or only white space, `verify_token` raises `InvalidToken`.
- **REQ-S11-05** The message of `InvalidToken` is the class name of the library error, `Invalid role` or `Invalid subject`. It never holds the token, a claim value or a key.
- **REQ-S11-06** `audit(actor, role, action, target)` inserts one row in `audit_log`, with `request_id` equal to `current_request_id()`, `NULL` outside a request scope. Without `conn`, it uses its own `connection()` block. With `conn`, it runs the insert on that connection and does not commit, so the row belongs to the caller's transaction.
- **REQ-S11-08** `new_key_pair()` returns `(private_key, public_key)`: the raw bytes of a new Ed25519 private key and of its public key, each as unpadded URL-safe base64, 43 characters. Two calls give two different pairs.
- **REQ-S11-09** A key text is valid when its URL-safe base64, with the padding added back, decodes to exactly 32 bytes. For an invalid `private_key`, `issue_token` raises `ValueError("AUTH_PRIVATE_KEY is not an Ed25519 private key")`; the message never holds the text.
- **REQ-S11-10** The package never reads a private key from the settings or the environment: `issue_token` receives it as an argument, and no module of `app/auth/` reads `os.environ` or holds the text `AUTH_PRIVATE_KEY` except in that error message.
- **REQ-S11-07** `purge(before)` deletes the `audit_log` rows whose `created_at` is before `before`, keeps the others, and returns the number of deleted rows.

## Interface

```python
class InvalidToken(Exception): ...
def issue_token(subject: str, role: Role, private_key: str) -> str: ...
def new_key_pair() -> tuple[str, str]: ...
def verify_token(token: str) -> Principal: ...
def audit(actor: str, role: Role, action: AuditAction, target: str, *, conn: psycopg.Connection | None = None) -> None: ...
def purge(before: datetime) -> int: ...
```

- Uses from `app.common`: `get_settings` (`auth_public_key`, `auth_issuer`, `auth_audience`, `auth_token_minutes`), `connection`, `current_request_id`, and the types `Principal`, `Role`, `AuditAction`. Uses `jwt` from the package `pyjwt`, `Ed25519PrivateKey` and `Ed25519PublicKey` of `cryptography.hazmat.primitives.asymmetric.ed25519` with `Encoding.Raw`, `PrivateFormat.Raw`, `PublicFormat.Raw` and `NoEncryption`, and `psycopg.Connection` for `conn`. The public key object is cached by its text.
- Callers of `issue_token`: `python -m app.cli token` (S00), the scenario tests (S10) and the evaluation (S17), each with the value of `AUTH_PRIVATE_KEY` of `.env`. `python -m app.cli keys` (S00) prints `AUTH_PRIVATE_KEY=` and `AUTH_PUBLIC_KEY=` from `new_key_pair()`.
- Signing call: `jwt.encode(claims, <Ed25519PrivateKey>, algorithm="EdDSA")`. Verification call: `jwt.decode(token, <Ed25519PublicKey>, algorithms=["EdDSA"], audience=<auth_audience>, issuer=<auth_issuer>, options={"require": ["iss", "aud", "sub", "role", "exp"]})`.
- For `merchant`, the subject is the `user_id`. For `operator`, `analyst` and `admin`, it is a name that identifies the person.
- Callers of `audit`, with the actor and the target:

| Action | Caller | Actor | Target |
| --- | --- | --- | --- |
| `ticket_read` | S16, a response with restored ticket text | operator subject | `ticket_id` |
| `trace_read` | S14, `GET /metrics/requests/{request_id}/trace` | analyst subject | `request_id` |
| `merchant_erased` | S13, `admin.erase` | the `actor` argument of `admin.erase` | `user_id` |
| `action_executed` | S21, `actions.confirm`, with `conn` of its transaction | as S21 defines | as S21 defines |

## Tests

Unit tests in `tests/auth/`, without network. A fixture makes one pair with `new_key_pair()` and replaces `get_settings` with `monkeypatch.setattr` on `app.auth.tokens`, with `dataclasses.replace` of the real settings and that public key. The audit tests use the Postgres of `docker compose`, an actor equal to `unique_user_id`, and delete their rows.

- `test_req_s11_01_claims_have_issuer_audience_and_lifetime`: `jwt.decode` of the token, without verification, has the five claims and `iat`; `exp - iat` equals the setting times 60 seconds (3600 for 60 minutes), and changes with another value of the setting.
- `test_req_s11_02_token_round_trip_for_each_role`: the four roles give the same `Principal`; the header of the token has `alg` `EdDSA`.
- `test_req_s11_03_invalid_tokens_raise`: one case each: `exp` in the past, the private key of another pair, no `role`, no `aud`, another `aud`, another `iss`, `sub` that is a number, the text `abc.def`, the algorithm `none`, and `HS256` with the public key text as the secret. The counter-proof is the valid token of REQ-S11-02.
- `test_req_s11_04_unknown_role_or_blank_subject_raises`: tokens signed with the right key, one with the role `root`, one with `sub` `""` and one with `sub` `"  "`.
- `test_req_s11_05_error_message_hides_token_and_keys`: for every case of the two tests above, `str(error)` contains neither the token, nor either key text, nor `root`.
- `test_req_s11_06_audit_row_has_request_id`: inside `request_scope(<uuid4>)` the row has that id; outside it the row has `NULL`; `role`, `action` and `target` are stored. `test_req_s11_06_audit_joins_caller_transaction`: inside a `connection()` block that calls `audit(..., conn=<the block's connection>)` and then raises, no row exists; the same block without the error leaves the row.
- `test_req_s11_08_new_key_pair`: two calls give four different texts of 43 characters from `A-Z a-z 0-9 - _`; a token signed with the first private key verifies with the first public key and fails with the second.
- `test_req_s11_09_invalid_private_key_text`: `abc`, a valid text plus one character, and a text with `!` raise `ValueError` with the fixed message, which holds none of them.
- `test_req_s11_10_package_reads_no_private_key`: the source files of `app/auth/` hold no `environ` and hold `AUTH_PRIVATE_KEY` only inside the message of REQ-S11-09; counter-proof: the same check on a text with `os.environ["AUTH_PRIVATE_KEY"]` fails.
- `test_req_s11_07_purge_deletes_only_old_rows`: two rows with `created_at` in 1999 and one row now; `purge(datetime(2000, 1, 1, tzinfo=UTC))` returns at least 2, the two old rows are gone, and the new row stays.

## Acceptance

```bash
uv run ruff check . && uv run ruff format --check . && uv run lint-imports && uv run basedpyright
uv run --env-file .env pytest -q tests/auth tests/test_repository_rules.py
```

## Out of scope

- A login route, passwords and an identity provider. In production, the company's identity service signs the tokens with its private key, and the service only holds the public key.
- Several public keys at once and a `kid` header: a key change replaces `AUTH_PUBLIC_KEY`, and every older token stops working.
- Token revocation and refresh tokens. The short lifetime is the only limit.
- The HTTP answers to a bad token or a wrong role, which belong to S00.
- A read route for the audit log.

## Measured facts

- `pyjwt` 2.15.1 with `cryptography` 51.0.1: `jwt.encode(claims, <Ed25519PrivateKey>, algorithm="EdDSA")` returns a `str` of about 235 characters with the header `alg` `EdDSA`, and accepts `datetime` values for `iat` and `exp`. A key given as text or as raw bytes is not accepted: `InvalidKeyError` to sign, `UnicodeDecodeError` to verify.
- The raw private and public keys are 32 bytes each, 43 characters as unpadded URL-safe base64, so each fits in one line of `.env`. `Ed25519PrivateKey.from_private_bytes` accepts any 32 bytes and raises `ValueError` for another length.
- With the verification call of the Interface, a missing claim gives `MissingRequiredClaimError`, another `iss` `InvalidIssuerError`, another `aud` `InvalidAudienceError`, a `sub` that is a number `InvalidSubjectError`, an expired token `ExpiredSignatureError`, the key of another pair `InvalidSignatureError`, `abc.def` `DecodeError`, and `none`, `HS256` with the public key text, or `HS512` `InvalidAlgorithmError`. All are subclasses of `jwt.InvalidTokenError`.
- `jwt.decode` does not check the claim `role`: a role of `1` or `root` decodes. It accepts an empty `sub`. An `aud` list that contains the audience is accepted.

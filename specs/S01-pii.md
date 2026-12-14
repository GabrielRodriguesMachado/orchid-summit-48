# S01 — Personal data

## Purpose

The language models never read the personal data of a merchant. The API layer masks the merchant's message with markers that only the merchant's vault can restore, and it restores the final text for its reader. A card security code or a password that the merchant declares becomes a label that nothing can restore. In web text, CPFs and card numbers get labels that nothing can restore, and the checks of S19 learn which markers a merchant's vault does not know.

## Owned files

- `app/pii/`
- `tests/pii/`

## Requirements

### Detection

- **REQ-S01-01** `mask` and `redact` detect personal data with deterministic code and no model. `mask` runs its detectors in this order: card security code and password (only with `secrets=True`, REQ-S01-26), e-mail, card, CNPJ, CPF, phone. `redact` runs the last five in the same order. A span that one detector replaced is not seen by the next one.
- **REQ-S01-02** A card is a sequence of 13 to 19 digits that passes the Luhn check. The detector splits each run of digits, spaces and hyphens into groups at the spaces, and tests every sequence of consecutive groups whose digits add up to 13 to 19. It finds every valid sequence before any replacement. The groups outside the valid sequences stay as written.
- **REQ-S01-03** When two valid card sequences share a group, the detector replaces them as one card, from the first group of the first sequence to the last group of the last one. The label uses the last four digits of that whole span.
- **REQ-S01-04** A group inside a phone that starts with `+55` (REQ-S01-08) never belongs to a card sequence. A group after another `+` stays a card candidate.
- **REQ-S01-22** A group of exactly 14 digits, without a space or a hyphen, that is a CNPJ by REQ-S01-05 and REQ-S01-06 never belongs to a card sequence, also when it passes the Luhn check. The CNPJ detector takes it. Runs of 13 or 15 to 19 digits, and groups with hyphens, stay card candidates.
- **REQ-S01-05** A CNPJ is the formatted form `12.345.678/0001-95`, or 14 plain digits with valid CNPJ check digits. A CPF is the formatted form `123.456.789-09`, or 11 plain digits with valid CPF check digits. A formatted form is a document also when its check digits are wrong. A plain form matches only a whole sequence of digits.
- **REQ-S01-06** When the 11 or 14 digits of a CPF or CNPJ are all the same digit, in the formatted or the plain form, the value is not a document.
- **REQ-S01-07** The CPF detector does not match digits that come right after `+55` and an optional space or hyphen.
- **REQ-S01-08** A phone is a Brazilian number with area code, with or without `+55`, parentheses, spaces and a hyphen, or a formatted local number such as `4002-4000` or `98765-4321`. 11 plain digits that are not a CPF are tested as a phone.
- **REQ-S01-23** When `SECURITY_CODE` matches, `mask` replaces its group of 3 or 4 digits with `[CVV]` and keeps the words before it: `CVV: 321` becomes `CVV: [CVV]`.
- **REQ-S01-24** When `PASSWORD` matches, `mask` replaces its value, which holds at least one digit, with `[PASSWORD]` and keeps the words before it and a final `.`, `,`, `;`, `!` or `?`: `minha senha é 4821.` becomes `minha senha é [PASSWORD].`. A value followed by a unit word, as in `a senha é 6 dígitos?`, stays.
- **REQ-S01-25** No row, log record or other output holds a value that became `[CVV]` or `[PASSWORD]`. A text whose only personal data are such values opens no database connection, and `restore` gives no value back for these labels.
- **REQ-S01-26** With `secrets=False`, `mask` runs neither the card security code detector nor the password detector, and the other five detectors work as with `secrets=True`. The text of an operator, a message or a closing note, is masked with `secrets=False`, because an operator can write a public instruction such as the default password of a function of the card machine.
- **REQ-S01-09** `mask` and `redact` leave these texts unchanged: `ADQ 4-91`, `R$ 1.250,00`, `2026-12-10`, `10:42`, `48`, `tx_123456`.

### Vault and markers

- **REQ-S01-10** `mask` replaces a card with `[CARD ****<last four digits>]` and never stores it. It replaces an e-mail, a CNPJ, a CPF or a phone with a marker `[<TYPE>_<n>]` and stores the value exactly as written in `pii_vault`, encrypted with `Fernet(get_settings().pii_encryption_key)`. The table never holds a plain value.
- **REQ-S01-11** Markers count for each merchant and each type, and the count continues across calls: `[CPF_1]`, then `[CPF_2]`.
- **REQ-S01-12** When the merchant's vault already holds the same value, `mask` reuses its marker. To compare, `mask` decrypts the merchant's rows and normalizes both values in memory: digits only for CPF, CNPJ and phone, lower case for e-mail. It never stores a normalized form.
- **REQ-S01-13** When the text has no e-mail, CNPJ, CPF or phone, `mask` opens no database connection.
- **REQ-S01-14** `mask` reads the vault of the merchant and inserts the new rows in one transaction. The first statement of that transaction is `SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))` with the `user_id`. So two calls for one merchant never create the same marker.
- **REQ-S01-15** `mask` logs `pii_masked` with `user_id` and a count for each of the seven types. No log record holds a detected value.
- **REQ-S01-16** `restore` replaces each marker of the text that the vault of `user_id` holds with its stored value. When one value was written in two forms, the result is the form stored first. A card label stays as written.
- **REQ-S01-17** When the vault of `user_id` does not hold a marker of the text, `restore` leaves the marker in the text and logs the warning `pii_marker_unresolved` with `user_id` and `marker`. `restore` never reads a row of another merchant.
- **REQ-S01-18** `unknown_markers` returns the markers of the text that the vault of `user_id` does not hold, in the order of their first appearance, each one once. A card label is not a marker.
- **REQ-S01-19** `redact` runs the detectors of REQ-S01-01 and replaces only a CPF with `[CPF]` and a card with `[CARD]`. A detected e-mail, CNPJ or phone stays as written, because a public page uses them as contacts. `redact` opens no database connection.
- **REQ-S01-20** `delete_user` deletes every vault row of `user_id`. The next `mask` of that merchant starts each type at `1` again.
- **REQ-S01-21** `purge(before)` deletes the vault rows created before `before` whose `user_id` has no row in `conversations`, and returns the number of deleted rows.

## Interface

```python
def mask(text: str, user_id: str, *, secrets: bool = True) -> str: ...
def restore(text: str, user_id: str) -> str: ...
def redact(text: str) -> str: ...
def unknown_markers(text: str, user_id: str) -> list[str]: ...
def delete_user(user_id: str) -> None: ...
def purge(before: datetime) -> int: ...
```

| Type | `mask` | `redact` | `pii_type` in the vault |
| --- | --- | --- | --- |
| card security code | `[CVV]` | not detected | never stored |
| password | `[PASSWORD]` | not detected | never stored |
| e-mail | `[EMAIL_n]` | unchanged | `email` |
| card | `[CARD ****1234]` | `[CARD]` | never stored |
| CNPJ | `[CNPJ_n]` | unchanged | `cnpj` |
| CPF | `[CPF_n]` | `[CPF]` | `cpf` |
| phone | `[PHONE_n]` | unchanged | `phone` |

- A marker matches `\[(?:EMAIL|CNPJ|CPF|PHONE)_\d+\]`. `[CVV]`, `[PASSWORD]` and the card label are not markers.
- The two patterns of `app/pii/masking.py`, compiled with `re.IGNORECASE`; group 1 is the replaced value:

```python
SECURITY_CODE = r"\b(?:cvv2?|cvc2?|c[óo]digo de seguran[çc]a|c[óo]digo de seguridad|security code)\b[\s:=\-]*(?:(?:é|e|is|es)\b[\s:=\-]*)?(\d{3,4})(?!\d)"
PASSWORD = r"\b(?:senha|password|contrase[ñn]a|pin)\b\s*(?::|=|\b(?:é|e|is|es)\b\s*[:=]?)\s*(\S*?\d\S*?)(?=[.,;!?]*(?:\s|$))(?!\s+(?:d[íi]gitos?|digits?|caracteres|characters?|n[úu]meros|numbers?|letras|letters?)\b)"
```
- Table `pii_vault (user_id, marker, pii_type, encrypted_value, created_at)` of S00. `encrypted_value` is the Fernet token as text.
- Uses `connection`, `get_settings` and `get_logger` of `app.common`. The module looks `connection` up in its own namespace, so a test can replace it.
- Callers: the API layer calls `mask` for the merchant's message, `restore` and `delete_user`; S16 calls `mask(..., secrets=False)` for the operator's message and note. S04 calls `redact` for web text. S19 calls `unknown_markers`. The admin functions of S13 call `delete_user` and `purge`.

## Tests

Unit tests in `tests/pii/`. The vault tests use the Postgres of `docker compose` and the `unique_user_id` fixture, and they delete their rows. A test that checks a card or a label compares the whole output text.

- `test_req_s01_01_detector_order`: `30569309025904`, which passes the Luhn check and is not a valid CNPJ, becomes `[CARD ****5904]` and no row is written; `11222333000181`, which fails the Luhn check, becomes `[CNPJ_1]`; `joao@x.com` becomes `[EMAIL_1]`.
- `test_req_s01_02_card_next_to_other_numbers`: `2026 4111 1111 1111 1111` becomes `2026 [CARD ****1111]`; `12345 4111-1111-1111-1111` becomes `12345 [CARD ****1111]`; `7 4000 0000 0000 0000 006` becomes `7 [CARD ****0006]`; `4111 1111 1111 1111 2026` becomes `[CARD ****1111] 2026`; `4 11987654374 1238` becomes `[CARD ****1238]`. Counter-proof: `4111111111111112` stays unchanged.
- `test_req_s01_03_overlapping_cards_are_one_label`: `202612100008 4111 1111 1111 1111` becomes `[CARD ****1111]`.
- `test_req_s01_04_only_a_plus_55_phone_blocks_a_card`: `+55 11 98765-4309`, whose digits pass the Luhn check, becomes `[PHONE_1]`; `+55 11 98765-4321 4111 1111 1111 1111` becomes `[PHONE_1] [CARD ****1111]`; `98765-4321 4111-1111-1111-1111` becomes `[PHONE_1] [CARD ****1111]`. Counter-proof: `+4111111111111111` becomes `+[CARD ****1111]` and no row is written.
- `test_req_s01_22_plain_cnpj_is_not_a_card`: `12345670000129`, a valid CNPJ that passes the Luhn check, becomes `[CNPJ_1]`; `2026 12345670000129` becomes `2026 [CNPJ_1]`; `12345670000129 4111 1111 1111 1111` becomes `[CNPJ_1] [CARD ****1111]`. Counter-proofs: `30569309025904` becomes `[CARD ****5904]`, and `00000000000000` becomes `[CARD ****0000]`.
- `test_req_s01_05_documents`: `123.456.789-09`, `12345678909` and `12.345.678/0001-95` become markers; a formatted CPF with wrong check digits becomes `[CPF_1]`; `12345678000100` stays unchanged; `4111111111111111` holds no CPF or CNPJ marker.
- `test_req_s01_06_repeated_digits_are_not_documents`: `111.111.111-11`, `000.000.000-00` and `00.000.000/0000-00` stay unchanged. Counter-proof: `123.456.789-09` is masked.
- `test_req_s01_07_plus_55_is_a_phone`: `+55 11987654374` becomes `[PHONE_1]`, not `+55 [CPF_1]`.
- `test_req_s01_08_phone_forms`: `(11) 98765-4321`, `+55 11 98765-4321`, `4002-4000` and `11987654321` become phone markers.
- `test_req_s01_23_declared_security_code`: `cvv 123`, `o CVV é 123`, `código de segurança 4567`, `security code: 987` `Cartão 4111 1111 1111 1111, CVV: 321`, `CVV é: 321` and `mi código de seguridad es 321` give `cvv [CVV]`, `o CVV é [CVV]`, `código de segurança [CVV]`, `security code: [CVV]`, `Cartão [CARD ****1111], CVV: [CVV]`, `CVV é: [CVV]` and `mi código de seguridad es [CVV]`. Counter-proofs: `o CVV é obrigatório no link de pagamento?`, `¿el código de seguridad es obligatorio?`, `o código de segurança tem 3 ou 4 dígitos?`, `cvv 12` and `cvv 12345` stay unchanged.
- `test_req_s01_24_declared_password`: `minha senha é 4821.`, `senha: Gato@2024`, `my password is hunter22`, `mi contraseña es abc123`, `PIN: 1234`, `the pin is 1234, ok?` and `Minha senha é: 4821` give the value as `[PASSWORD]`, with the rest of the text unchanged. Counter-proofs: `qual é a senha padrão do estorno?`, `esqueci minha senha`, `a senha é obrigatória?`, `a senha é: obrigatória?`, `a senha é 6 dígitos?`, `o pin é bloqueado depois de 3 tentativas?`, `the PIN is blocked after 3 tries` and `senha: gato` stay unchanged.
- `test_req_s01_25_secrets_are_never_stored`: with `connection` replaced by a function that fails the test, `minha senha é 4821, cvv 123` becomes `minha senha é [PASSWORD], cvv [CVV]`; with `caplog`, no record holds `4821` or `123`; `restore` of the result returns it unchanged. Counter-proof: the same text with an e-mail added opens a connection and writes one row, of type `email`.
- `test_req_s01_26_operator_text_keeps_public_instructions`: with `connection` replaced by a function that fails the test, `mask("Para estorno, a senha é 0000 por padrão.", user_id, secrets=False)` returns the text unchanged. Counter-proofs: the same call without `secrets=False` gives `Para estorno, a senha é [PASSWORD] por padrão.`; with `secrets=False`, `CPF 123.456.789-09, cvv 123` gives `CPF [CPF_1], cvv 123` and writes one row.
- `test_req_s01_09_non_personal_texts_stay`: the six texts of the requirement, with `mask` and with `redact`.
- `test_req_s01_10_vault_holds_ciphertext_only`: `encrypted_value` does not contain the value; Fernet with the configured key gives the value as written. A card writes no row, and `restore` of its label gives no digit back.
- `test_req_s01_11_markers_continue_across_calls`: a second CPF in a second call becomes `[CPF_2]`; two merchants with different e-mails both get `[EMAIL_1]`.
- `test_req_s01_12_same_value_reuses_marker`: `123.456.789-09` and then `12345678909` give one marker, and `restore` gives `123.456.789-09`. Counter-proof: another value gets the next number.
- `test_req_s01_13_text_without_vault_data_opens_no_connection`: with `connection` replaced by a function that fails the test, `Why was sale tx_123456 declined?` returns unchanged and `Card 4111 1111 1111 1111 failed` returns `Card [CARD ****1111] failed`.
- `test_req_s01_14_parallel_calls_get_distinct_markers`: two threads behind a `threading.Barrier` mask one different phone each for one merchant; both return and the markers differ. The test runs the case 10 times.
- `test_req_s01_15_log_has_counts_and_no_value`: with `caplog`, `pii_masked` has the seven counts and no record holds the value.
- `test_req_s01_16_mask_then_restore_round_trip`: e-mail, CPF, CNPJ and phone, with the forms `123.456.789-09` and `(11) 98765-4321`, come back as written.
- `test_req_s01_17_unknown_marker_stays_and_is_logged`: `[CPF_9]` stays and `pii_marker_unresolved` names it; the marker of another merchant is not resolved.
- `test_req_s01_18_unknown_markers_lists_each_once`: a text with `[EMAIL_1]` known, and `[CPF_7]` twice and `[PHONE_3]` unknown, gives `["[CPF_7]", "[PHONE_3]"]`; `[CARD ****1111]` is not in the result.
- `test_req_s01_19_redact_labels_only_cpf_and_card`: with `connection` replaced by a function that fails the test, `CPF 123.456.789-09, cartão 4111 1111 1111 1111, CNPJ 11.222.333/0001-81, contato@orgao.gov.br, (11) 4002-4000` becomes `CPF [CPF], cartão [CARD], CNPJ 11.222.333/0001-81, contato@orgao.gov.br, (11) 4002-4000`. Counter-proof: `mask` of the same text replaces all five values.
- `test_req_s01_20_delete_user_resets_vault`: after `delete_user`, `restore` leaves the marker and the next `mask` gives `[EMAIL_1]`.
- `test_req_s01_21_purge_keeps_merchants_with_conversation`: rows of two merchants with `created_at` set to `1999-01-01`, one of them with a row in `conversations`; `purge(datetime(2000, 1, 1, tzinfo=UTC))` deletes only the rows of the other one and returns their count; a row created now is kept.

## Acceptance

```bash
uv run ruff check . && uv run ruff format --check . && uv run lint-imports && uv run basedpyright
uv run --env-file .env pytest -q tests/pii tests/test_repository_rules.py tests/test_requirements.py
```

## Out of scope

- Names and street addresses.
- The LangChain `PIIMiddleware`.
- A card number written without a space or hyphen between its digits and another number.
- A CPF, or a formatted CNPJ, inside a run of digits, spaces and hyphens that also passes the Luhn check: the card label wins.
- A card of exactly 14 digits, written without a space or a hyphen, with valid CNPJ check digits: it becomes a CNPJ marker and is stored.
- A password without a digit, such as `senha: gato`, and a code or password without its key word and separator, such as `PIN 1234`. A value of letters only after `é`, `is` or `es` cannot be told apart from a question such as `a senha é obrigatória?`.
- Card security codes and passwords in web text: `redact` does not look for them.

## Measured facts

- Two parallel `mask` calls for one merchant failed with `UniqueViolation` in 30 of 30 rounds without the advisory lock, and returned two markers in 30 of 30 rounds with it.
- 9,955 of 100,000 random valid plain CNPJs pass the Luhn check: without REQ-S01-22 they become a card label. `12345670000129` is one of them; `11222333000181` is not. `30569309025904` passes the Luhn check and is not a valid CNPJ.
- 976 of 100,000 random 14-digit numbers that pass the Luhn check have valid CNPJ check digits.
- Each of the ten repeated-digit CPFs, such as `11111111111`, has valid CPF check digits. `00000000000000` has valid CNPJ check digits and passes the Luhn check.
- `11987654374` has valid CPF check digits. `4000000000000000006`, `2026121000084111`, `4119876543741238` and `5511987654309` pass the Luhn check. `4111111111111112` and `12345678000100` fail the checks that apply to them.
- A detector that tests only the longest run of digits leaves `2026 4111 1111 1111 1111` unchanged. A detector that masks only the first valid sequence leaves 12 digits of the second card in `202612100008 4111 1111 1111 1111`.
- With every type labelled in web text, a question for the phone of a public office got `[PHONE]` as the answer; with phones, e-mails and CNPJs kept, 15 of 15 questions for a public contact were answered.
- The two patterns changed none of the 441 distinct merchant messages of the evaluation, conversation and router sets; 6 of them hold a key word, such as `Qual é a senha padrão para fazer um estorno na maquininha?`. They changed none of 22 legitimate questions about passwords, PINs and security codes, and masked 14 of 17 declared secrets, with `Minha senha é: 4821`, `CVV é: 321` and `mi código de seguridad es 321`; the 3 left are passwords of letters only. A password value of any characters changed 10 of those 20 questions, such as `the password is not working`.
- A Fernet token stored as `text` decrypts back to the value. The `CHECK` on `pii_type` rejects `card`.

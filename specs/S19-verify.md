# S19 — Checks of the final text in code

## Purpose

The graph gets one function that checks a text before a merchant reads it, without a model call. `check` finds an amount that no tool result of the request and no line of the conversation holds as an amount of the same currency, a percentage, an error code or a protocol that they do not hold, a URL, a PII marker that the vault of the merchant does not hold, a passage id in square brackets, and a copied part of a system prompt. The graph of S08 decides what happens to a text with a problem: a repair, the fixed text `unconfirmed` or a refusal.

## Owned files

- `app/verify/__init__.py`, `app/verify/checks.py`
- `tests/verify/`

## Requirements

The words "number", "amount", "percentage", "error code", "protocol" and "URL" mean a match of the pattern with that name in the Interface.

### Result

- **REQ-S19-01** `check` returns one text for each problem that the requirements below find, and an empty list when they find none. A problem is `<kind>: <value>`. `<value>` is the whole match as the text writes it, such as `amount: R$ 1.312,50`.
- **REQ-S19-02** The problems are in this order: `PROMPT_LEAK_PROBLEM`, then the kinds `amount`, `percentage`, `error_code`, `protocol`, `url`, `pii_marker` and `citation_marker`. Inside a kind, they are in the order of the text. Each problem is in the list once.
- **REQ-S19-03** `check` calls no model, writes no row and writes no log record. When `pii.unknown_markers` or `leaked` raises, `check` raises the same error.

### Numbers

- **REQ-S19-04** The known text is every item of `evidence` and every item of `dialogue`. A known amount is a number of the known text that has a currency: a match of the known amount pattern of the Interface, with the currency of its mark, or the number of a value field of an item of `evidence`, in BRL. A known percentage is a number of the known text that `%` follows, with at most one space between them. Except for the rate numbers of REQ-S19-18, every other number of the known text supports nothing: a count, a part of a date or of a time, an id and a number without a mark.
- **REQ-S19-05** A number has these values:
  - without a mark (`.` or `,`): one value, the integer;
  - with both marks: one value, where the last mark is the decimal mark and each other mark separates thousands (`1.212,50` and `1,212.50` are 1212.50);
  - with one mark that it uses two or more times: one value, the integer without the marks (`1.212.500` is 1212500);
  - with one mark that it uses once: the decimal value (`6.19` is 6.19, `89,9` is 89.9). When exactly three digits follow the mark, it also has a second value, the integer without the mark (`1.212` is 1.212 and 1212).
- **REQ-S19-06** A known number supports a number of the text when a value of the number of the text differs from a value of the known number by at most half a unit of the last decimal place of the value of the text: by at most 0.5 for an integer value, and by at most 0.005 for a value with two decimal places. So a known number supports its rounded form and never its form without the cents: `9.98` supports `R$ 9,98` and `R$ 10`, and it does not support `R$ 9`.
- **REQ-S19-07** An amount of the text has the currency of its mark, by the currency table of the Interface. For each amount of the text whose number no known amount of the same currency supports, the list has the problem `amount`. A known amount of another currency, a known percentage and, except by REQ-S19-18, a number without a currency never support an amount. An amount has no sign.
- **REQ-S19-08** A percentage of the text and a known percentage are negative when `-` or `−` stands directly before the number and no letter, digit, `.` or `,` stands directly before that sign. Otherwise they are positive: the `10` of `5-10%` is positive. For each percentage of the text whose number no known percentage of the same sign supports, the list has the problem `percentage`. A known amount and a number without `%` never support a percentage.
- **REQ-S19-18** In an item of `evidence` that starts with `search_web:`, a number that has a decimal mark, that is no match of the known amount pattern and that `%` does not follow is a known amount of each currency. Such a number is a match of `(?<![\d.,])\d+[.,]\d+(?![.,]?\d)(?!\s?(?:°|mm\b|km\b))` in the item, so a full stop after the number does not hide it and a temperature or a distance is no rate, read after each match of the known amount pattern and of the percentage pattern left the text: a page of a currency pair writes its rate without a mark, as in `USD/BRL 5,7404`. A number without a mark in every other item of `evidence` and in `dialogue` supports no amount.
- **REQ-S19-16** An amount of the text in USD or EUR whose value is exactly 1 needs no known amount when the text also has an amount of another currency: it is the unit of an exchange rate, as in `€1 = R$ 6,19`. Without an amount of another currency in the text, it follows REQ-S19-07: `A mensalidade custa US$ 1.` needs a known amount. An amount of 1 in BRL follows REQ-S19-07.

- **REQ-S19-17** When the word `mil` follows the number, with white space or nothing between, the value is the value of the number times 1000, in the text and in the known text: `R$ 60mil` and `R$ 60 mil` have the value 60000. The word `mil` can stand between the number and a currency mark after it. Match `mil` without regard to case in amounts, known amounts and value fields. Multiply each value of REQ-S19-05. Keep the currency. Apply REQ-S19-06 to the expanded number, with at most half a unit for an integer. Include `mil` in the written match. A bare multiplier supplies no currency.

### Codes, protocols, URLs, markers and prompt text

- **REQ-S19-09** For each error code of the text that is not an error code of the known text, the list has the problem `error_code`. Two error codes are equal when they are equal without their space: `ADQ 4-91` and `ADQ4-91`. The pattern has the two forms of the knowledge base, `ADQ 4-91` and `S-2074`.
- **REQ-S19-10** For each protocol of the text that the known text does not contain, character by character, the list has the problem `protocol`.
- **REQ-S19-11** For each URL of the text, the list has the problem `url`. The known text does not change this rule.
- **REQ-S19-12** For each marker that `pii.unknown_markers(text, user_id)` returns, the list has the problem `pii_marker`, such as `pii_marker: [CPF_9]`.
- **REQ-S19-13** When `leaked(text)` of `app.common` is true, the list has `PROMPT_LEAK_PROBLEM`. The problem holds no part of the text and no part of a prompt.
- **REQ-S19-14** `check` returns an empty list for each row of the table "Supported texts" of the Tests section.
- **REQ-S19-15** For each citation marker of the text, the list has the problem `citation_marker`, such as `citation_marker: [0b7205]`. A citation marker is the id of a passage or of a web result that an agent wrote in the text. It is a match of the citation pattern of the Interface, which finds an id in brackets or after a source label, or a word of the text that is equal to an `"id"` value of an item of `evidence`. The dialogue does not change this rule.

## Interface

```python
def check(text: str, evidence: Sequence[str], dialogue: Sequence[str], *, user_id: str) -> list[str]: ...
PROMPT_LEAK_PROBLEM = "prompt_leak: system prompt text"
```

`app/verify/__init__.py` exports `check` and `PROMPT_LEAK_PROBLEM`. The caller gives `evidence` and `dialogue` in the formats of S00: `<tool name>: <text of the result>`, and `merchant: <text>` or `assistant: <text>`. `check` reads them only as text. All the texts are masked.

Patterns, as Python regular expressions. `N` stands for the number pattern. In the amount, known amount and value field patterns `M` stands for `N(?:\s*(?i:mil)\b)?`.

```text
number        \d+(?:[.,]\d+)*
amount        (?:R\$|US\$|\$|€|BRL|USD|EUR)\s?M    or    M\s?(?:reais|BRL|USD|EUR)\b
known amount  (?:R\$|US\$|\$|€|BRL|USD|EUR)\s?M    or    M\s?(?:reais|BRL|Brazilian reals?|USD|US dollars?|dollars?|dólar(?:es)?|EUR|euros?)\b    without regard to case
value field   "(?:amount|total|all_rows)"\s*:\s*"?M
percentage    N\s?%
error code    \b[A-Z]{3} ?\d-\d{2}\b    or    \b[A-Z]-\d{4}\b
protocol      \b(?:GN|VT)-\d{8}-[0-9A-F]{8}\b
URL           (?:https?://|www\.)\S+    without regard to case
citation      [\[【\ue200](?:cite\ue202)?I(?:[, \ue202]+I)*[\]】\ue201]    or    \b(?:sources?|fontes?|fuentes?)\**:\**\s*I\b(?:\s*,\s*I\b)*    without regard to case, where I is [0-9a-f]{6}
evidence id   "id"\s*:\s*"(I)"
```

Currency table, for the mark of an amount and of a known amount:

| Currency | Marks |
| --- | --- |
| BRL | `R$`, `BRL`, `reais`, `Brazilian real`, `Brazilian reals` |
| USD | `US$`, `$`, `USD`, `US dollar`, `US dollars`, `dollar`, `dollars`, `dólar`, `dólares` |
| EUR | `€`, `EUR`, `euro`, `euros` |

The value fields are the three keys in which the tools of S05 give an amount of the account, which is in BRL. `check` reads a value field only in an item of `evidence`.

Uses: `app.pii.unknown_markers(text, user_id)`, which returns the markers of the text that the vault of the merchant does not hold, and `app.common.leaked(text)`, which is true when the text holds 12 words in sequence of a system prompt that passed through `guard_prompt`.

## Tests

Unit tests in `tests/verify/`, without a database and without a model. Each test replaces `unknown_markers` and `leaked` with fakes through `monkeypatch.setattr` on `app.verify.checks`. Where the test does not say another value, the first fake returns an empty list and the second returns false. `EVIDENCE` is this list, with the tool results in the formats of S05 and S04:

```python
ZONE = '"timezone": "Brasília time (America/Sao_Paulo)"'
ROW = '{"sale_date": "2026-12-12", "expected_deposit_date": "2026-12-14", "amount": "%s", "status": "scheduled"}'
EVIDENCE = [
    "get_receivables_schedule: {" + ZONE + ', "receivables": [' + ", ".join(ROW % amount for amount in ("485.00", "436.50", "291.00")) + "], "
    '"totals": {"by_sale_date": [{"sale_date": "2026-12-12", "expected_deposit_date": "2026-12-14", "status": "scheduled", "receivables": 3, "total": "1212.50"}], '
    '"by_expected_deposit_date": [{"expected_deposit_date": "2026-12-14", "status": "scheduled", "receivables": 3, "total": "1212.50"}], "all_rows": "1212.50"}}',
    "get_recent_transactions: {" + ZONE + ', "transactions": [{"date": "2026-12-13", "time": "09:05", "amount": "89.90", "payment_method": "credit", '
    '"status": "declined", "error_code": "ADQ 4-91", "card_last4": null}], "totals": [{"date": "2026-12-13", "status": "declined", "transactions": 1, "total": "89.90"}]}',
    'search_web: [{"id": "fabcde", "url": "https://rates.example/eur-brl", "title": "EUR to BRL", '
    '"text": "1 EUR = 6.195 BRL. One year ago 1 EUR was 6.3408 BRL, a change of -2.33%. The rate rose 0.8% on 10/12/2026."}]',
    "get_support_tickets: {" + ZONE + ', "tickets": [{"ticket_id": "GN-20261213-1A2B3C4D", "status": "closed", "opened_at": {"date": "2026-12-13", "time": "10:15"}, '
    '"closed_at": {"date": "2026-12-13", "time": "11:40"}, "summary": "The attendant replaced the card machine."}]}',
]
```

- `test_req_s19_01_problem_has_kind_and_written_value`: `Total: R$ 1.312,50.` with `EVIDENCE` gives exactly `["amount: R$ 1.312,50"]`. A text without a number, a code, a protocol and a URL gives `[]` with an empty evidence and an empty dialogue.
- `test_req_s19_02_problems_are_ordered_and_unique`: with an empty evidence, a text with a URL, then `R$ 7,00` twice, then `ADQ 1-19`, and the fake `leaked` returning true, gives `PROMPT_LEAK_PROBLEM`, `amount: R$ 7,00`, `error_code: ADQ 1-19` and the URL problem, in this order, each one once.
- `test_req_s19_03_marker_error_is_raised`: a fake `unknown_markers` that raises `RuntimeError` makes `check` raise `RuntimeError`. With `caplog` at level `DEBUG`, a call with a problem writes no log record.
- `test_req_s19_04_dialogue_supports_a_value`: `R$ 500,00` is a problem with `EVIDENCE` and an empty dialogue. With the dialogue `["merchant: I sold R$ 500 yesterday"]`, it is not. Counter-proof: with `["merchant: I sold 500 yesterday"]`, it is a problem. `test_req_s19_04_number_without_currency_supports_no_amount`: with `EVIDENCE`, `R$ 2026`, `R$ 14,00`, `R$ 3`, `R$ 9,05` and `R$ 10,15` give one problem each, because the evidence holds these numbers only as a year, a day, a count and two times. With the evidence `get_recent_transactions: {"totals": [{"transactions": 9, "total": "1250.00"}]}`, `R$ 9` gives one problem and `R$ 1.250,00` gives none. Counter-proof: `get_recent_transactions: {"date": "2026-12-14", "amount": "14.00"}` supports `R$ 14,00`.
- `test_req_s19_05_number_values`, with one known amount and one amount of the text in each case: `R$ 1.212,50` and `R$ 1,212.50` are supported by the evidence `x: R$ 1212.50`; `R$ 1.212.500` by `x: R$ 1212500`; `R$ 1.212` by `x: R$ 1212` and by `x: R$ 1.212`; `R$ 89,9` by `x: R$ 89.90`. Counter-proof: `R$ 12,12` is not supported by `x: R$ 1212`.
- `test_req_s19_06_value_tolerance`: with `EVIDENCE`, `R$ 6.19` and `R$ 6,20` are supported and `R$ 6,21` is not; `R$ 485` is supported and `R$ 487` is not; `R$ 1.212,51` is not. `test_req_s19_06_rounding_and_not_truncation`: with the evidence `search_knowledge_base: A taxa é de R$ 9,98 por mês.`, `R$ 9,98` and `R$ 10` give no problem, and `R$ 9` and `R$ 9,9` give one problem each.
- `test_req_s19_07_amount_forms`: with an empty evidence, each of `R$ 7,00`, `R$7,00`, `US$ 7.00`, `$ 7.00`, `€ 7,00`, `7,00 reais`, `7.00 BRL`, `7 USD`, `7 EUR`, `EUR 7`, `USD 7.00` and `BRL 7,00` gives one problem `amount`. `7 installments` and `ADQ 4-91` give no problem `amount`. `test_req_s19_07_percentage_supports_no_amount`: with `EVIDENCE`, `R$ 2,33` and `R$ 0,80` give one problem each. Counter-proof: `R$ 89,90` gives none. `test_req_s19_07_currency_must_match`: with the evidence `search_web: the fee is EUR 9`, `R$ 9` and `US$ 9` give one problem each, and `€ 9`, `9 EUR` and `EUR 9` give none. With `EVIDENCE`, `€ 485,00` and `€ 6,19` give one problem each: the value field and `6.195 BRL` are in BRL. `test_req_s19_07_known_amount_forms`: each of the evidence texts `x: R$ 7,00`, `x: 7 reais`, `x: 7.00 BRL`, `x: 7 Brazilian Real`, `x: {"total": "7.00"}`, `x: {"amount": 7.00}` and `x: {"all_rows":"7.00"}` supports `R$ 7,00`; `x: 7 euros`, `x: EUR 7` and `x: €7` support `7 EUR`; `x: 7 dollars`, `x: 7 dólares`, `x: 7 US dollars`, `x: $7` and `x: US$ 7` support `US$ 7`. Counter-proof: with each of `x: {"transactions": 7}`, `x: 7 installments`, `x: 7%` and `x: 7`, the three amounts give one problem each.
- `test_req_s19_08_percentage_keeps_its_sign`: with `EVIDENCE`, `-2,33%`, `−2.33 %`, `-2.3%` and `0,8%` give no problem. `2,33%`, `-0,8%` and `2,49%` give one problem each, such as `percentage: 2,49%`. `485%` and `3%` give one problem each, because `485.00` is a known amount and `3` is a count. With the evidence `x: from 5-10% of sales`, `5-10%` and `10%` give no problem.
- `test_req_s19_09_error_code`: with `EVIDENCE`, `ADQ 4-91` and `ADQ4-91` give no problem, and `ADQ 4-19`, `IDL 1-36` and `S-2074` give one problem each. With the evidence `search_knowledge_base: Erro S-2074`, `S-2074` gives no problem and `S-2075` gives one.
- `test_req_s19_10_protocol`: with `EVIDENCE`, `GN-20261213-1A2B3C4D` gives no problem, and `GN-20261213-1A2B3C4E` and `VT-20261213-1A2B3C4D` give one problem each. A protocol that only a dialogue line holds gives no problem.
- `test_req_s19_11_url_is_always_a_problem`: `https://site.getnet.com.br/ajuda`, `http://x.y` and `WWW.getnet.com.br` give one problem each, also when the evidence holds the same URL. `getnet.com.br` gives none.
- `test_req_s19_12_unknown_marker`: the fake returns `["[CPF_9]"]` and receives the text and the `user_id`; the result is `["pii_marker: [CPF_9]"]`. Counter-proof: with the fake returning `[]`, a text with `[EMAIL_1]` gives `[]`.
- `test_req_s19_13_prompt_leak`: with the fake `leaked` returning true, `check` gives `[PROMPT_LEAK_PROBLEM]`, the fake received the text, and `PROMPT_LEAK_PROBLEM` is `prompt_leak: system prompt text`. Counter-proof: with the fake returning false, the same text gives `[]`.
- `test_req_s19_15_citation_marker`: with an empty evidence, `Text. [0b7205] More [a44973, 4e5d68].` gives `citation_marker: [0b7205]` and `citation_marker: [a44973, 4e5d68]`; the CJK brackets, the private-use citation form and `**Fontes:** 0b7205, a44973` give one problem each; `Source: 245327` gives one. Counter-proof: `[EMAIL_1]`, `[CARD ****1234]`, `[0b720]`, `0b7205` without brackets, `Use a power source: the charger.` and `resources: abc123` give no problem: the source label starts at a word boundary. `test_req_s19_15_id_of_the_evidence_is_a_citation_marker`: with a `search_knowledge_base` evidence that holds the ids `245327` and `0b7205`, the text `See 0b7205 and 245327, not 245328.` gives one problem for each of the two ids. The result is the same for the evidence written as `[{"id": "245327"}, {"id": "0b7205"}]` and as `[{"id":"245327"},{"id":"0b7205"}]`, without a space after the colon. Counter-proof: with `EVIDENCE`, the same two words give none.
- `test_req_s19_18_web_rate_without_a_mark`: with the evidence `search_web: [{"text": "USD/BRL: 5,7404 -0,0121 Dec 11 | 12/14 Monday 6.179. Max 31,5 °C, rain 2,5 mm, 1.212.50"}]`, the amounts `R$ 5,7404`, `R$ 5,74`, `R$ 6,18` and `US$ 6,18` give no problem, and `R$ 5,80`, `R$ 12`, `R$ 31,50`, `R$ 2,50` and `R$ 1.212,50` give one each. The colon after `USD/BRL` keeps the known amount pattern from reading `BRL 5,7404`, so the test fails without this requirement. The same number in a `search_knowledge_base` item, in a `get_recent_transactions` item and in the dialogue supports nothing. With `search_web: [{"text": "1 EUR = 6.195 BRL, a change of -2.33%"}]`, `€ 6,19` and `R$ 2,33` give one problem each: a marked amount keeps its currency, and a percentage is no amount.
- `test_req_s19_16_unit_of_an_exchange_rate`: with the evidence `search_web: Euro PTAX R$ 6,1901`, the one text `€1 = R$ 6,19 and US$ 1,00` gives no problem: it has amounts of three currencies. Counter-proof: `R$ 1` and `€ 2` give one problem each, `A mensalidade custa US$ 1.` gives one problem, and `US$ 1 e USD 1,00`, a text with one currency, gives two.
- `test_req_s19_17_thousands_in_either_direction`: `R$ 60mil`, `R$ 60 mil` and `60 mil reais` match `R$ 60.000,00` in both directions. In both directions reject `R$ 60`, `R$ 60.001` and `USD 60000`. Check the full written amount in each problem. A dialogue amount follows the same rule. `test_req_s19_17_value_field_in_thousands`: an evidence field `"total": "60 mil"` supports 60000 BRL only, never 60 BRL or 60000 USD.
- `test_req_s19_14_supported_texts`: one parametrized case for each row below, with `EVIDENCE` and the given dialogue.

Supported texts:

| Text | Dialogue |
| --- | --- |
| `The receivables from yesterday's sales are scheduled to be deposited on December 14. The total is R$ 1,212.50.` | empty |
| `Os recebíveis das vendas de ontem estão previstos para 14/12. O total é R$ 1.212,50, em 3 recebíveis de R$ 485,00, R$ 436,50 e R$ 291,00.` | empty |
| `The latest transaction was declined on December 13 at 09:05 Brasília time for 89.90 (credit), with error code ADQ 4-91.` | empty |
| `To fix error ADQ 4-91: 1. Press the Function key. 2. Enter 38. 3. Wait for the screen to turn green.` | empty |
| `The euro is about R$ 6.19 today. Rates can vary by provider.` | empty |
| `Tu venta de R$ 89,90 fue rechazada. El euro cambió -2,33% en un año.` | empty |
| `Your protocol number is GN-20261213-1A2B3C4D.` | empty |
| `Sim, R$ 350,00 por dia dá R$ 10.500,00 em 30 dias, como você disse.` | `merchant: Vendo R$ 350 por dia, uns R$ 10.500 em 30 dias. Isso muda meu plano?` |
| `Up to 48 installments. The card issuer sets the maximum term and the interest rate.` | empty |
| `Olá! Posso ajudar com produtos da Getnet, com a sua conta e com informações gerais.` | empty |
| `Today, €1 is about R$ 6.20.` | empty |

## Acceptance

```bash
uv run ruff check . && uv run ruff format --check . && uv run lint-imports && uv run basedpyright
uv run --env-file .env pytest -q tests/verify tests/test_repository_rules.py tests/test_requirements.py
```

## Out of scope

- The decision for a text with a problem. S08 owns it.
- A number without a currency sign, a currency word or `%`, such as a count, a date, a time or a number of installments. The supervisor of S15 and the evaluation of S17 check them.
- A sign that the text or the known text gives in words, such as `fell 2.33%`. REQ-S19-08 reads only the sign before the number.
- A percentage that the known text writes without `%`, such as `2,49 por cento`, and the first number of a range such as `5-10%`. They are not known percentages.
- An amount that the known text writes without a currency mark and outside a value field, such as a price in a table column or a number that the merchant wrote without a currency, and a currency that the currency table does not have. A text that states such a number as an amount has a problem.
- A check of whether a supported value belongs to the right fact. An amount is supported when the known text holds it anywhere as an amount of the same currency.
- A total that the text calculates. The tools of S05 give the totals, so a correct total is in the evidence.
- A domain name without `http://`, `https://` or `www.`.
- The meaning of a number without a mark in a web result. REQ-S19-18 accepts each decimal number of a `search_web` item as a rate, except a number that `°`, `mm` or `km` follows. Only the route `general` reads the web, so no amount of the account and no price of Getnet passes by this rule.

## Measured facts

- On 2,870 answers of the running system, each with the tool results of its request and the earlier lines of its conversation, the amount rules and the percentage rules of this spec returned no problem. The answers held 754 amounts and 14 percentages.
- With a comparison of equal values only, the same answers gave 2 false problems: `R$ 6.19` for web results that held `6.195 BRL` and `1 EUR = 6.1929 BRL`. The rule of REQ-S19-06 accepts them.
- Without the currency words of the known amount pattern, 4 of the answers had a false problem: `R$ 6.1874` for the web result `1 Euro is equal to 6.1874 Brazilian Real`. Without REQ-S19-16, 1 answer had one: `€1 = R$ 6.1901` for a page that gives the rate of the euro without the unit.
- With these rules, `R$ 9` has a problem when the known text holds only the count `"transactions": 9`, `EUR 9` or `R$ 9,98`.
- A web result writes a rate with three or four decimal places and a point (`6.195`, `6.1874`). Read only as an integer with a thousands mark, `6.195` is 6195, so REQ-S19-05 gives it both values.
- The tools of S05 write an amount as a JSON text with a point and two decimal places (`"1212.50"`). The Personality of S07 writes it as `R$ 1.212,50` in Portuguese and Spanish and as `R$ 1,212.50` in English.
- The error codes of the knowledge base have the forms `ADQ 4-91`, `IDL 1-36` and `S-2074`.
- Without REQ-S19-18, 5 of 5 requests about the euro rate ended in `unconfirmed` when the agent read a rate table without a currency mark, and 2 of 8 drafts about the dollar had the problem `amount` for the rate of a currency-pair page. With it and the web rule of S04, 0 of 30 drafts had a problem.

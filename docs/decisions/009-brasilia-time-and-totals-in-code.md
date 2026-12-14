# Compute dates and totals in code

## Context

A UTC day boundary or a truncated transaction list can change a deposit answer.

## Options

- Use UTC dates and let the agent sum displayed rows.
- Group by business date and return complete totals.

## Measurement

S02 placed 01:30 UTC on the previous local day. In S05 sale-date totals alone led to separate amounts in 4 of 6 deposit answers. Deposit-date totals gave the sum in 6 of 6. No end-to-end UTC alternative was measured.

## Decision

Use Brasília time for business dates and UTC for storage. Tools compute each total before limiting rows. Queries need separate groupings for sale and deposit dates.

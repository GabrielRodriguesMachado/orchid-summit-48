# Separate holdout results and judge agreement

## Context

A single pass can hide sensitivity to wording and judge errors.

## Options

- Score development cases with one judge and a single threshold.
- Separate holdout cases, compare judges and distinguish hard and soft targets.

## Measurement

S17 recorded 146, 145 and 146 passes on the first 148 development cases and 48, 44 and 48 on the initial holdout. Both judges matched all 46 grounding labels. The extension was unmeasured.

## Decision

Use a holdout and an independent second provider for judge agreement in CI. Apply hard and soft targets over three rounds. This costs extra calls. Holdout quality and second-judge agreement remain diagnostic.

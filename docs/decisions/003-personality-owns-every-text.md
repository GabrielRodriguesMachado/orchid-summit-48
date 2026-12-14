# Give Personality ownership of merchant text

## Context

Specialist drafts can vary in tone. Protocol notices must retain their exact wording.

## Options

- Let each agent compose the complete reply.
- Centralize rewriting and select fixed texts in code.

## Measurement

S07 preserved the required language and details in 33 of 33 rewrites. With a bare amount only 10 of 24 rewrites added the currency mark. Independent voices were unmeasured.

## Decision

Personality writes every merchant-facing reply and retrieves fixed texts directly. Models never generate those texts. Rewriting adds a call and still requires verification.

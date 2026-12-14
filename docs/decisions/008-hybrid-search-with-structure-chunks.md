# Search structured chunks with two scores

## Context

Semantic proximity alone can lose exact terminal codes. A nearest passage can also be irrelevant.

## Options

- Use similarity alone.
- Combine lexical and dense retrieval and filter relevance.

## Measurement

S03 found the code page in 80 of 80 top-five hybrid searches versus 48 of 80 top-three similarity searches. Candidate counts differed. At 0.5 the filter dropped 8 of 8 uncovered queries. Fixed-width chunks were unmeasured.

## Decision

Split at page structure, combine BM25 and cosine scores equally, then filter with a model. This scans all chunks and adds a model call.

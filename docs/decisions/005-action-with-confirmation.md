# Confirm technical visits

## Context

A repair question can resemble authorization to register a service request.

## Options

- Let the requesting turn register a visit immediately.
- Store a proposal and wait for the next reply.

## Measurement

S05 observed proposals on 21 of 21 eligible requests and zero of 24 other requests. S06 classified 102 of 102 pending replies correctly. Immediate registration was unmeasured.

## Decision

The model proposes the only write action. Code registers it only on confirmation in the request following the proposal, subject to expiry. This requires persistent state and another exchange.

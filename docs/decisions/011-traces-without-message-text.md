# Trace execution without message text

## Context

Operators need to locate slow calls without exposing a merchant's message.

## Options

- Record message payloads in traces.
- Export only execution metadata when configured.

## Measurement

S22 observed two model calls and one tool call under Support and another model call under Personality. No attribute held merchant text. All 8 pauses raised graph interrupts. Payload tracing was unmeasured.

## Decision

With an endpoint set, export one OpenTelemetry trace per request and a span per node, model call and tool call. Omit message text and use route templates. Operators need separate access to inspect evidence.

# Changelog

## 0.2.1

Assignments, calls, and ramps now share `target`, `value`, `duration`, and
`operator`. Read call payloads through `record.click.value`; the tuple preserves
argument count and nesting. `Call.arguments` and its constructor keyword remain
supported for compatibility. Runtime events also expose `.value`.

Parsing, formatting, and execution semantics are unchanged.

## 0.2.0

`parse()` and `extract()` now return Python `Program` objects with direct named
access, e.g. `record.s.value`, `record.s.duration`, and `record.click.arguments`.
Nested paths, record payloads, trajectories, repeated targets, and control flow
have contextual Python types. Streaming frames expose `frame.program`.

The low-level AST remains available through `record.ast`, `parse_ast()`, and
`extract_ast()`. Existing `parse_record()`, `parse_frame()`, and runtime APIs
retain their behavior. See the API migration notes. Language version stays 1.2.

## 0.1.0

Initial standalone parser, streaming framing, interface declarations, value
conversion rules, deterministic runtime, command-line tools, and documentation.

# Python API

The distribution is `ril-lang`; import `ril`. Package version `0.1.0` and
language version `1.2` are intentionally separate.

## Parsing

| API | Result |
| --- | --- |
| `parse(source)` | One immutable `Record` AST, bare or framed |
| `parse_record(body)` | One bare program AST |
| `parse_frame(source)` | Exactly one frame; only whitespace outside it |
| `extract(text)` | All framed ASTs; strict across the complete text |
| `scan(text)` | Diagnostic `Frame(source, record, error)` objects |
| `StreamParser.feed(str)` | Newly completed diagnostic frames |
| `ByteStreamParser.feed(bytes)` | Same, with incremental UTF-8 decoding |
| `parser.finish()` | Validate end of input; never implicitly close a frame |
| `format_record(record)` | Canonical bare program |
| `format_frame(record_or_body)` | Complete frame with escaped payload delimiters |
| `grammar()` | Packaged EBNF string |

`Record` has `body: Node` and optional `label`. Nodes have `kind` and `args`.
`Path`, `Select`, `Expr`, and `Symbol` retain typed structure. Numeric literals
are `Decimal`. Frame errors never produce an executable AST. Parsing validates
syntax; address, value-shape, bounds, and write-conflict checks require a runtime.

`extract`/`scan` accept `max_chars` (default 65,536 per frame). `scan` retains
completed malformed frames as errors but raises on an incomplete tail. To keep
completed results in that case, use the streaming parser directly. No-frame
input returns an empty list; the CLI treats no-frame input as an error.

## Interface declaration

```python
Interface(
    state,                    # nested defaults/templates, in wire units
    aliases=None,             # short name -> concrete state/event address
    rules=(),                 # Rule objects for state leaves
    events=(),                # names, or name -> EventSpec/default templates
    event_rules=None,         # event name -> Rule objects rooted at args
    inputs=(),                # declared read-only observations
    bounds=None,              # canonical path -> (minimum, maximum), wire units
    tick_ns=1_000_000,         # integer nanoseconds per logical tick
    descriptions=None,        # name -> host explanation/units/frame conventions
)
```

`state` must be a nonempty record. Use a small explicit host-state field for an
event-only interface. Lists normalize to tuples. Shapes remain fixed in a
session. Supported values: finite numbers, booleans, strings, symbols, null,
tuples, and records with string keys.

`session()` creates independent state and validates declarations. Aliases are
resolved in declaration order; chains may refer to earlier aliases. `inputs`
and `bounds` use canonical paths. State rule selectors and event names may use
predeclared aliases. `describe()` emits a deterministic interface description
for use in model context. Supply semantic descriptions of units and coordinate
frames; the package does not infer them.

## Rules

```python
Rule(path, scale=1, offset=0, convert=None, inverse=None)
```

Each selected scalar leaf is decoded as `wire * scale + offset`. Scales must
be finite and nonzero. Pass exact factors as decimal strings. A custom
`convert` replaces the affine conversion, and may have an `inverse`. No `eval`,
source-text replacement, or execution of model-supplied Python is involved.
Host-provided callables are trusted and should be pure. Their return values
must be valid scalar RIL values, not containers or non-finite numbers.

Selectors use the same RIL path syntax as programs. `xyz[*]` selects all
immediate children; selecting `xyz` includes its recursively nested leaves.
Overlapping rules and unknown selections are errors. There is no wildcard
precedence, chained-rule ordering, implicit rounding, clipping, or automatic
quantization. Decoded views have the same address-tree shape as wire state.

State rules apply when reading decoded state or ingesting application-unit
observations. Expressions and conditions use wire values; `+=` updates wire
state before decoding, and offsets are applied once to the final value. Ramps
are evaluated in wire space before transformation. A nonlinear transformation
can therefore produce a nonlinear application-space trajectory.

Event rules use `args[0]`, `args[0,1]`, `args[*]`, or nested paths. They require
a concrete event with an `EventSpec`; optional defaults are filled before
conversion. They affect arguments, never event timing. State rules do not
implicitly affect event arguments, even if an argument came from `$state`.

## Sessions

- `submit(source, record_id=None)` admits one bare or framed program.
- `apply(text, batch_id=None)` extracts all frames and submits them in order.
- `advance(ticks)` advances deterministic time; no sleeping or background thread.
- `value(path, wire=False)` reads an alias/canonical selection. Returns a copy.
- `snapshot(wire=False)` returns the entire detached state tree.
- `observe(path, value, wire=False)` publishes a declared read-only input.
- `drain_events(wire=False)` consumes the local cursor over pending events.
- `runtime` exposes the original reference executor, handles, and trace.

Reading values defaults to decoded application units. `observe` defaults to
application units and applies inverse rules; `wire=True` uses raw wire units.
References, input shapes, and bounds are validated by the runtime. A missing
custom inverse raises instead of guessing a conversion.

Every submitted program returns a `Handle` containing status and errors.
Immediate runtime failure raises. Failure after time advances is recorded in
the handle/trace. Parsing all frames happens before `apply` commits any frame,
but runtime failures do not roll back earlier committed operations. Completed
events cannot be undone. Output transformations run at read/drain time, so a
converter failure does not roll back the wire program. No external side effect
has been performed by the library.

`batch_id` must be reused only for identical text; changed content or a changed
frame count raises. `record_id` operates on one canonicalized program. Without
IDs, duplicate source creates new work. Retrying a previously failed handle
returns that handle rather than reexecuting it. IDs are local to a session,
not a cross-process exactly-once guarantee. Do not mix raw runtime IDs with
Session batch IDs; the latter use a reserved `batch:` namespace.

Events contain `tick`, `tick_ns`, canonical `address` tuple, `arguments`, and
`record_id`. `drain_events` preserves event order and defaults to decoded
arguments. Conversion errors leave the cursor untouched. A successful drain
consumes the cursor before your external delivery succeeds; use an application
queue/acknowledgement mechanism if delivery needs durability. Event handlers
are deliberately not called implicitly.

## Extension boundary

Use declarations to choose names, scales, units, events, and shapes. Use a
controller/application adapter for device behavior. The grammar and operator
semantics are shared across interfaces. Modifying the grammar itself is a
language-version change, not a schema setting.

This is a deterministic reference runtime, not a hard real-time device loop.
It retains trace/handle/event history and advances one logical tick at a time.
Production adapters can consume or implement these semantics with their own
schedulers. They must preserve sequencing, preemption, and validation behavior.

# Python API

The distribution is `ril-lang`; import `ril`. Package version `0.2.1` and
language version `1.2` are intentionally separate.

## Parsing

| API | Result |
| --- | --- |
| `parse(source)` | One `Program` with named Python operation objects |
| `parse_ast(source)` | Low-level `Record` AST, bare or framed |
| `parse_record(body)` | One bare program AST |
| `parse_frame(source)` | Exactly one frame; only whitespace outside it |
| `extract(text)` | All framed `Program` objects; strict across the complete text |
| `extract_ast(text)` | The same extraction, returning low-level ASTs |
| `scan(text)` | Diagnostic `Frame(source, record, error)` objects |
| `StreamParser.feed(str)` | Newly completed diagnostic frames |
| `ByteStreamParser.feed(bytes)` | Same, with incremental UTF-8 decoding |
| `parser.finish()` | Validate end of input; never implicitly close a frame |
| `format_record(record)` | Canonical bare program |
| `format_frame(record_or_body)` | Complete frame with escaped payload delimiters |
| `grammar()` | Packaged EBNF string |

`Program` provides `record.s`, `record.left.p`, and dictionary-style lookup.
Its `body` retains the complete control-flow structure as contextual Python
objects, and its `ast` retains the lossless `Record`. Streaming diagnostic
frames expose the same object view as `frame.program` (None on error), while
`frame.record` remains the low-level AST for compatibility.

Low-level `Record` has `body: Node` and optional `label`. Nodes have `kind` and `args`.
`Path`, `Select`, `Expr`, and `Symbol` retain typed structure. Numeric literals
are `Decimal`. Frame errors never produce an executable AST. Parsing validates
syntax; address, value-shape, bounds, and write-conflict checks require a runtime.

`extract`/`scan` accept `max_chars` (default 65,536 per frame). `scan` retains
completed malformed frames as errors but raises on an incomplete tail. To keep
completed results in that case, use the streaming parser directly. No-frame
input returns an empty list; the CLI treats no-frame input as an error.

## Parsed Python objects

```python
from ril import parse

record = parse('s=3,-2/200')
assert record.s.value == (3, -2)
assert record.s.duration == 200
assert record.s.operator == '='

record = parse('click!128,128')
assert record.click.value == (128, 128)
assert record.click.duration is None
assert record.click.operator == '!'

record = parse('left{p~350,180,120/300 | grip=.4}')
assert record.left.p.value == (350, 180, 120)
assert record.left.p.operator == '~'
assert record.left.grip.duration is None
```

Operation types are immutable dataclasses:

| Syntax | Python type | Attributes |
| --- | --- | --- |
| `s=3/200` | `Assignment` | `target`, `value`, `duration`, `operator` |
| `s+=3`, `s:=(x=3)`, `s[0,1]#=(3,4)` | `Assignment` | Same fields; operator retains its spelling |
| `p~1,2/200` | `Ramp` | `target`, `value`, `duration`, `operator`, `curve`, `waypoints` |
| `p~[(1,2)@100;(3,4)@200]` | `Ramp` | Final `value`; each waypoint has `value` and `at` |
| `click!128,128` | `Call` | `target`, `value`, `duration` (None), `operator` (`!`) |
| `let s=xyz` | `Alias` | `name`, `target`; accessible through `record.s` |
| `s^` | `Stop` | `target` |
| `^reach` | `Cancel` | `name` |
| `wait 20` | `Wait` | `duration` |
| `a=1 > b=2` | `Sequence` | `steps` |
| `a=1 \| b=2` | `Parallel` | `branches` |
| `left{p=1,2}` | `Scope` | `target`, `body`; child targets are fully qualified |
| `@20{s=1}` | `Delay` | `delay`, `body` |
| `every 20/100{s=1}` | `Repeat` | `interval`, `duration`, `body` |
| `if($ready){s=1}else{s=2}` | `Conditional` | `condition`, `then`, `otherwise` |
| `when($ready)/100{s=1}` | `When` | `condition`, `timeout`, `body` |
| `until($ready)/100{s=1/100}` | `Until` | `condition`, `timeout`, `body` |

Assignments, calls, and ramps share `target`, `value`, `duration`, and
`operator`. Call payloads always retain the positional argument tuple:

```python
assert parse('click!128,128').click.value == (128, 128)
assert parse('text!"hello"').text.value == ('hello',)
assert parse('move!(1,2)').move.value == ((1, 2),)  # one tuple argument
assert parse('close!').close.value == ()
```

`Call.arguments` remains a read-only compatibility alias for `Call.value`.
Both `Call('click', value=(1, 2))` and the older
`Call('click', arguments=(1, 2))` are accepted; supplying both is an error.
Dataclass conversion and representation use the canonical field `value`.

`Program.label` is the optional program name. `Program.steps` returns the
top-level sequence steps, or a single-item tuple containing its body. It does
not flatten nested parallel/conditional work. `format_record` and `format_frame`
accept either a `Program` or an AST.

Payloads use Python tuples, strings, booleans, None, `Decimal`, and `Symbol`.
Record payloads use immutable `RecordValue` mappings with attribute access:
`parse('x=(focus=(distance=4))').x.value.focus.distance == 4`. Use bracket access
for keys such as `items` that collide with mapping methods.

Expressions are preserved as `ValueExpression` objects, including unresolved
references and arithmetic. Call `.evaluate(wire_state)` explicitly when an
evaluated value is wanted. This uses the same RIL expression evaluator, not
Python eval. Literal values and signed numeric literals are already native
values. A tuple may contain both literals and expression objects.

Address lookup follows these rules:

- One occurrence returns one operation; repeated occurrences return a tuple
  in source order. `parse('s=1 > s=2').s[1].value == 2`.
- Dotted/scoped addresses support `record.left.p` or `record['left.p']`.
- Exact selectors support `record.j[2]`, `record.j[2:4]`, and `record.j[2,8]`.
  A wildcard can be read as `record['j[*]']`. Without a schema, selectors are
  not expanded into individual indices that never appeared in the source.
- Quoted keys work through `record.scene['a b']` or a complete RIL path string.
- API names (`body`, `ast`, `steps`, `targets`, etc.) and underscore-prefixed
  address names always remain accessible through brackets.
- When a parent has both direct operations and child targets, its namespace
  exposes exact parent operations as `.operations` and children by name.
- Missing attributes raise `AttributeError`; missing keys raise `KeyError`.
- `record.targets` lists unique source targets; `dir(record)` includes names.

Named lookup includes operations inside conditions, delays, and loops. It is
an index of source occurrences, **not a claim that those operations ran**.
Use `body`/`steps` to inspect guards and scheduling, and a `Session` to execute.
Pure parsing does not apply aliases or host conversion rules.

### Migrating from 0.1

`parse()`/`extract()` now return `Program` objects. For code that used
`record.body.kind` or `record.body.args`, use `record.ast.body` or explicitly
call `parse_ast()`/`extract_ast()`. `parse_record`, `parse_frame`,
`frame.record`, and the runtime AST interfaces keep their original return
types. The RIL language and execution semantics are unchanged.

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

Events expose the payload as `value`, alongside `tick`, `tick_ns`, canonical
`address` tuple, and `record_id`. The existing `arguments` field remains
available; `value` is a read-only alias. `drain_events` preserves event order and defaults to decoded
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

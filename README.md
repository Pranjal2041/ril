# RIL — Real-time Interaction Language

Parse model output into structured programs, bind a vocabulary to your
application, and evaluate state changes, events, and their timing.

```text
«s=3,-2/200»
«reach:left.p~350,180,120/300 | right.p~350,-180,120/300»
«^reach»
```

RIL has one fixed grammar. Applications define address names, shapes, aliases,
units, bounds, and event signatures. Models can use different short names and
numeric encodings while the host decodes them into the same application values.

**Python 3.10+ · no runtime dependencies · package 0.2.1 · language 1.2.**
Private development repository; not published to PyPI. The distribution name
is `ril-lang`, and the Python import is `ril`. Public package-name availability
has not been reserved. No public redistribution license has been selected.

## Install from GitHub

With SSH access to this private repository:

```sh
python -m pip install 'git+ssh://git@github.com/Pranjal2041/ril.git@v0.2.1'
```

Or clone using an authenticated GitHub CLI and install locally:

```sh
gh repo clone Pranjal2041/ril
cd ril
python -m pip install .
```

## Extract and parse

```python
from ril import extract, parse, format_frame, grammar

record = parse('s=3,-2/200')
assert record == parse('«s=3,-2/200»')
assert record.s.value == (3, -2)
assert record.s.duration == 200   # ticks, milliseconds by default
assert record.s.operator == '='

records = extract('''
Action: move the stick, then click.
«s=3,-2/200»
Some explanation.
«click!128,128»
''')
assert len(records) == 2
assert records[0].s.value == (3, -2)
assert records[1].click.value == (128, 128)
print(format_frame(records[0]))
print(grammar())                 # the packaged EBNF
```

Parsing returns a Python `Program` object. Named operations are available as
attributes, nested addresses become nested objects, and each operation exposes
the fields relevant to it:

```python
record = parse('left.p~350,180,120/300 | right.grip=.4')
assert record.left.p.value == (350, 180, 120)
assert record.left.p.duration == 300
assert record.right.grip.duration is None  # persistent assignment

record = parse('camera:=(focus=(distance=4;auto=on))')
assert record.camera.value.focus.distance == 4
assert record.camera.value.focus.auto is True

record = parse('s=1/100 > s=2/200')
assert record.s[0].value == 1              # repeated names are not overwritten
assert record.s[1].duration == 200
assert record.steps[0] == record.s[0]      # sequence structure is preserved
```

`Assignment`, `Call`, and `Ramp` all expose `target`, `value`, `duration`, and
`operator`. A call's `value` is always its positional argument tuple; its
`duration` is `None` and its `operator` is `!`. `Call.arguments` remains a
compatibility alias for `value`. `Ramp` adds `waypoints` and `curve`, with
operator `~`. `record.body` preserves
sequences, parallel branches, conditions, waits, and other control flow as
Python objects. `record.ast` provides the original AST when needed. Numeric
values remain exact `Decimal` instances; the integer comparisons above work
directly. Use `record['body']` for an address that collides with an API name.

Named lookup is a view of source occurrences, not executed final state. Both
branches of a conditional remain present. Aliases and rules are applied by a
`Session`; parsing alone never executes a command. Expressions referencing
state remain `ValueExpression` objects with explicit `evaluate(state)`.
See the [object API](docs/api.md#parsed-python-objects) for selectors and types.

`extract()` checks the entire input and raises `RILError` if any frame is
malformed or incomplete. It never executes anything. Bare commands in prose
are ignored. No frames returns `[]`. Use `scan()` to get each frame's record
**or error**, or `StreamParser` for incremental input.

## Define names and conversion rules

This is the application equivalent of “`s` means `xyz`; multiply every numeric
child of `s` by ten”:

```python
from decimal import Decimal
from ril import Interface, Rule

interface = Interface(
    state={'xyz': {'x': 0, 'y': 0}},
    aliases={'s': 'xyz'},
    rules=[Rule('s[*]', scale=10)],
    bounds={'xyz[*]': (-10, 10)},  # bounds are in wire units
    descriptions={'xyz': 'Two-axis reference; application values are wire * 10'},
)
session = interface.session()
session.apply('Explanation. «s:=(x=3;y=-2)»')

assert session.value('s') == {'x': Decimal(30), 'y': Decimal(-20)}
assert session.value('s', wire=True) == {'x': Decimal(3), 'y': Decimal(-2)}
```

RIL spells wildcard selection `s[*]`, not `s.*`. Rules select concrete leaves
using the same path syntax as programs, including slices and explicit indices.
Selecting a whole record/vector transforms all its leaves. Overlapping rules
are rejected, so values are never accidentally scaled twice.

The alias may instead arrive in model output:

```python
session = Interface(
    state={'xyz': {'x': 0, 'y': 0}},
    rules=[Rule('xyz[*]', scale=10)],
).session()
session.apply('«let s=xyz» «s:=(x=3;y=-2)»')
assert session.value('s.x') == 30
```

Aliases affect addresses only. They never rewrite quoted strings. They cannot
be redefined during a session. Rule selectors are resolved when the session
is created; use canonical paths for aliases that will arrive later.

For fixed-point joystick values, use `scale='.1'` instead. Then `3` decodes to
`0.3`. Factors supplied as strings use exact decimal parsing. Numeric literals
are represented by `Decimal`; arithmetic uses a fixed 34-digit context.

```python
session = Interface(
    state={'stick': (0, 0)},
    aliases={'s': 'stick'},
    rules=[Rule('s', scale='.1')],
).session()
session.apply('«s=3,-2/200»')
assert session.value('s') == (Decimal('.3'), Decimal('-.2'))
session.advance(200)              # logical milliseconds by default
assert session.value('s') == (0, 0)
```

The rule is applied to **evaluated values**. Expressions, references, initial
state, bounds, and runtime interpolation all use wire units consistently.
Time is separate: choose `tick_ns` once for the session. Rules never scale a
duration or alter a text payload just because it contains a number.

## Custom conversions and event arguments

Affine conversion is `application = wire * scale + offset`. For another
conversion, provide a pure Python callable from trusted application code:

```python
Rule('gain', convert=lambda x: x * x)
```

Converters operate on scalar leaves. To publish observations in application
units, a custom converter also needs an `inverse`. Affine rules already have
an inverse. `session.observe('sensor', value)` converts application values back
to wire units; `wire=True` bypasses conversion. Observations must be declared
as read-only `inputs` in the interface.

Event arguments can have their own conversion rules:

```python
from ril import EventSpec

session = Interface(
    state={'enabled': True},
    events={'click': EventSpec((0, 0, 'left'), optional=1)},
    event_rules={'click': [Rule('args[0,1]', scale=10)]},
).session()
session.apply('«click!3,4»')
event, = session.drain_events()
assert event.address == ('click',)
assert event.value == (30, 40, 'left')
```

`EventSpec` declares argument shapes and trailing defaults. Event rules require
typed declarations; they operate on the `args` tuple. `drain_events(wire=True)`
returns original arguments. Rule-conversion errors leave pending events
available rather than silently discarding them. The application calls its own
handlers with these values; the package does not perform device I/O.

## Streaming model output

```python
from ril import StreamParser, RILError

parser = StreamParser()
for chunk in ['Action: move. «s=3,', '-2/200»', ' «s=0,0»']:
    for frame in parser.feed(chunk):
        if frame.error:
            raise RILError(frame.error)
        print(frame.program)      # same Python object API as parse()
parser.finish()                  # rejects an unfinished frame
```

Quoted delimiters and escaped quotes are handled by the parser. `ByteStreamParser`
adds incremental UTF-8 decoding for byte chunks, including a delimiter split
between bytes. A complete frame is required before admission. Earlier complete
frames remain valid if later input is truncated.

`«` is reserved outside quoted payloads: surrounding prose must escape a
literal opening marker as `\u00ab`. `format_frame()` handles delimiter escaping
inside string payloads. Newlines are whitespace, not statement separators:
use `>` for sequencing, `|` for parallel work, or multiple frames.

## Timing and application integration

- `x=3` persists; `x=3/200` temporarily overrides the baseline for 200 ticks.
- `x~3/200` interpolates to 3 and retains that endpoint.
- `left=on/300`, followed by `left=off`, stays off after the old deadline.
- `a | b` starts both; `a > b` starts `b` after `a` completes.
- `reach:...` names work; `^reach` cancels that work and its queued continuation.
- `when`, `until`, and bounded `every` support observation-dependent programs.

`Session` wraps the deterministic reference `Runtime`. Time moves only when
the host calls `advance(ticks)`. Read `snapshot()` / `value()` for transformed
references and `drain_events()` for ordered events. A controller adapter owns
wall-clock scheduling, device calls, tracking, and physical completion.

`apply()` prevalidates all framing/syntax, then admits frames in order. Runtime
failures can leave earlier microsteps committed; multi-frame execution is not
a transaction. Delayed failures are visible on returned handles and
`session.runtime.trace`. A final snapshot does not capture intermediate writes
in `x=1 > click! > x=2`; integration requiring those exact interleaved effects
must consume the runtime's microsteps, not dispatch all events against a final
snapshot. This release supplies a reference interpreter, not a hardware adapter
or a hard real-time scheduler. Runtime history is retained for the session.

Use `batch_id` for retry deduplication:

```python
session.apply('«click!3,4»', batch_id='request-42')
session.apply('«click!3,4»', batch_id='request-42')  # no duplicate event
```

IDs and delivery cursors live in memory. Retrying after a process restart needs
application persistence. See [API details](docs/api.md) for error and unit rules.

## Grammar, tools, and examples

- [Language specification](docs/language.md)
- [EBNF](src/ril/grammar.ebnf), also available through `ril.grammar()`
- [Interface and runtime API](docs/api.md)
- [Dual-arm virtual game controller](examples/gamepad.py)
- [Aliases, scaling, and event payloads](examples/bindings.py)
- [Parsed objects and contextual fields](examples/objects.py)
- [13 cross-domain reference examples](examples/reference.py)

```sh
ril check response.txt           # mixed text containing «...», syntax only
ril format response.txt          # canonical framed programs
ril check --body program.ril     # one bare program
ril grammar
```

Custom applications define an `Interface`, not a new parser grammar. The EBNF
documents the fixed language; loading an arbitrary EBNF is not supported.
The tokenizer-aware automatic name/scale optimizer is a separate future layer;
aliases and scales are explicit in this release. Identifiers must obey the
grammar, and token savings must be measured on complete serialized commands.

## Development

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
python -m examples.reference
python -m examples.bindings
python -m examples.gamepad
python -m examples.objects
python -m pip install build
python -m build
```

CI tests Python 3.10–3.14 and installs the built wheel in an isolated virtual
environment. The original RIL 1.2 conformance tests are retained alongside tests
for extraction, streaming, transformations, observations, and retries.

# RIL — Real-time Interaction Language

Language version **1.2**; package versioning is independent. File extension: `.ril`.

RIL describes **changes to structured state, discrete events, and their timing**.
Addresses are data supplied by the connected system. The grammar, operators,
composition, and cancellation rules are identical for every address. There are
no desktop, gamepad, robot, audio, or service-specific language modes.

The package includes a parser, formatter, streaming frame extractor, and
deterministic reference runtime. Device connections are supplied by the host.

## Explicit start and end boundaries

A generated RIL packet has the form `«program»`. The language name is not
part of the packet:

```ril
«click!128,128»
«right=on/300»
«right=off»
```

`«` opens a packet and `»` closes it. The closing boundary admits that
program for execution. It does not stop the admitted program: its durations,
completion rules, and cancellation still govern running work. No newline is
required. Surrounding `Action:` prose stays outside the frame.

For a longer program, line breaks are whitespace:

```ril
«
  button.left=on/300 |
  pointer~512,256/300
»
```

Each delimiter is one existing token in the pinned Qwen3.5-9B vocabulary:
`«` is ID 22961 and `»` is ID 12620. They are ordinary vocabulary tokens,
not newly registered model special tokens. The framing needs no language tag.
Neither glyph is an operator or bracket in the program-body grammar, so a
selector ending in `]` or a comparison using `>` cannot close a frame.

No textual delimiter is absent from every possible natural-language string.
This protocol reserves `«` outside frames: prose containing that glyph must
escape it as the literal ASCII spelling `\u00ab`, or use a separate prose
channel. A closing `»` outside a frame is ignored. Within quoted program
values both glyphs are data; the encoder escapes them without changing the
payload. These are protocol rules, not a claim that guillemets are unique to RIL.

Only complete, syntactically valid frames yield executable records. A missing
end marker, malformed program, or nested frame executes none of that frame.
Multiple short frames may be delivered incrementally; completing one does not
require waiting for the rest of a model response. Runtime validation and
partial effects of an already-admitted program follow section 6.

## The language in one screen

```ril
p=128,128
c!128,128
r=on/300
r=off
h~(.4,.2,.6)/200
j[2,8,41]#=(.2,-.1,.8)
objects[*].opacity~0/200
camera:=(exposure=.5;focus=(distance=4))
left=on/300 | p~512,256/300
p=128,128 > click!left
move: h~[(.4,.2,.6)@200;(.6,.2,.6)@400]
^move
until($force>=6)/300{grip~1/300}
every 20/200{velocity=clamp(($target-$measured)*.5,-1,1)/20}
```

These examples show program bodies; generated output wraps each body
in `«` and `»`. Here `p`, `c`, `r`, `h`, and `j` are short
addresses or previously declared aliases, not reserved opcodes. A session can
provide these names before generation. For example:

```ril
let p=desktop.pointer.position
let c=desktop.pointer.click
let h=robot.right_hand.position
```

`c!128,128` invokes the declared click endpoint with two numeric arguments.
`p=128,128 > click!left` first changes pointer state, then invokes a separate
endpoint. These are two ways an interface can expose the operation; the
language does not assume that arbitrary endpoints are equivalent.

## 1. Semantic objects

A session binds a tree of **state addresses** and **event addresses**.

- A state address has a typed current value and a persistent baseline. Its
  leaves may be writable references or read-only observations.
- An event address accepts positional values. Its declaration may specify
  argument types and trailing defaults. Invocation produces a discrete event.
- A program combines operations on these addresses over time. It may have a
  name so that a later packet can replace or cancel the whole program.

The host supplies the interface once: address names, value shapes, writable
leaves, event signatures, units, coordinate frames, and any numerical bounds.
These are ordinary interface declarations, comparable to function arguments
and variable types. They do not introduce new grammar or change any operator.
For example, a position might be three meters in a named world frame or two
integers in a normalized screen frame. RIL does not guess units or implicitly
convert coordinates. Frame/constraint metadata can also be ordinary record
fields or explicit event arguments when it must be chosen by the agent.

The reference implementation fixes the address tree and value shapes for the
session. Arbitrary records and tuples can still be transmitted as event
payloads. Creating external resources is an event; a production binding is
responsible for making any resulting addresses available. Dynamic rebinding
is not implemented by this reference machine.

Time is integer **ticks**. The session's fixed `tick_ns` gives the duration of
one tick in nanoseconds. The default is 1,000,000 ns, so `/300` means 300 ms in
all examples unless stated otherwise. A session using `tick_ns=1000` expresses
microseconds without changing syntax. Logical time is independent of how fast
the model produces tokens.

## 2. Values and expressions

| Value | Syntax |
| --- | --- |
| Number | `128`, `-.25`, `1e-3` |
| Boolean | `on`, `off` |
| Null | `nil` |
| Symbol | `left`, `world`, `position` |
| Text | `"Hello, 世界"` |
| Tuple / vector | `(1,2,3)`; singleton `(1,)`; empty `()` |
| Record | `(x=1;y=2;pose=(position=(1,2,3);frame=world))` |
| Empty record | `(;)` |
| Current-value reference | `$robot.hand.position` |
| Expression | `($target-$measured)*.5` inside an expression context |

Symbols and strings are distinct. Records can nest, and their keys can be
quoted: `("object name"=3)`. Duplicate keys are errors. Strings preserve Unicode
and support `\"`, `\\`, `\/`, `\b`, `\f`, `\n`, `\r`, `\t`, and `\uXXXX` escapes;
unpaired surrogates and unescaped control characters are rejected.

At command level, `p=1,2,3` abbreviates `p=(1,2,3)`. In an event,
`e!1,2,3` is **three arguments**; `e!(1,2,3)` is **one tuple argument**.

Arithmetic uses `+ - * / %`; unary operators are `+ - !`. Comparisons are
`== != < <= > >=`; boolean operators are `&& ||`. Boolean operations short
circuit. Conditions require booleans: numeric truthiness is not allowed.
Equality is structural and typed, so `(on,) != (1,)`. Ordering compares numbers.

Numeric operations apply componentwise to tuples and records of the same
shape, with scalar broadcasting. Booleans are not numbers. Built-in functions:

| Function | Meaning |
| --- | --- |
| `abs(x)` | Componentwise absolute value |
| `min(a,b)`, `max(a,b)` | Componentwise minimum/maximum; scalar broadcasting |
| `clamp(x,lo,hi)` | Componentwise clamp to scalar bounds |
| `sum(v)` | Sum a numerical tuple |
| `len(v)` | Length of tuple, record, or string |
| `dot(a,b)` | Dot product of two numerical tuples of equal length |
| `norm(v)` | Euclidean norm of a numerical tuple |

References are sampled when an operation starts. They are not continuous
bindings. Concurrent operations in a microstep read the same snapshot. Use
`every` to recompute a feedback expression periodically.

Top-level arithmetic must be parenthesized: `x=($x+1)`. Thus `/200` at command
level is unambiguously a duration, while `x=($x/2)` is division. Function
arguments, conditions, record fields, and tuple elements are expression contexts.

Numbers are parsed as exact finite decimals. The reference machine evaluates
arithmetic with decimal precision 34 and Python Decimal's default exponent
range. Arithmetic failure is explicit. It does not silently clip values or
replace invalid numbers with zero.

## 3. Addresses and selections

```text
robot.hand.position
joint[17]
joint[2,8,41]
joint[0:16:2]
objects["door","chair"].opacity
objects[*].opacity
```

Array indices are zero based and nonnegative. Slice stops are exclusive; a
slice step is positive. Omitted slice ends use the collection bounds. Wildcards
visit tuple indices in ascending order and record keys in sorted order.
Explicit selections keep the specified order. Unknown addresses, duplicate
selections, and empty selections are errors.

A selected target receives a broadcast value under `=`. `#=` assigns one tuple
item per selected target, in selection order. These are deliberately distinct:

```ril
j[2,8,41]=.5
j[2,8,41]#=(.2,-.1,.8)
```

A reference containing a wildcard, slice, or multi-item selection returns a
tuple of selected values, including when only one item is selected. A concrete
reference returns that address's value.

A scope shares an address prefix:

```ril
robot.hand{position~(.4,.2,.6)/200 | grip~.7/200}
```

Scopes affect target addresses, including event targets. `$` references remain
absolute or alias-based. Scopes may nest.

`let h=robot.hand` binds a concrete address alias for the rest of the session.
Aliases expand deterministically, can refer to existing aliases, and cannot
be redefined or shadow existing roots. Selection stays at the use site:
`let j=robot.joint`, then `j[2,8,41]#=(.2,-.1,.8)`. Alias declarations are whole
packets. Statement keywords should not be used as alias names.

## 4. Operations

| Operation | Example | Semantics |
| --- | --- | --- |
| Replace | `p=1,2,3` | Set a persistent reference |
| Temporary replace | `right=on/300` | Override for 300 ticks, then restore baseline |
| Sparse record patch | `camera:=(focus=(distance=4))` | Change only mentioned fields |
| Zip replace | `j[2,8]#=(.2,.8)` | One value per selected target |
| Relative update | `p+=0,.1,0` | Add to the sampled current value |
| Relative update | `gain*=.8` | Multiply the sampled current value |
| Relative update | `p-=0,.1,0` | Subtract from the sampled current value |
| Interpolate | `p~1,2,3/200` | Ramp to a target over a duration |
| Trajectory | `p~[(1,2)@100;(3,4)@200]` | Piecewise interpolation through timed points |
| Discrete event | `text!"hello"` | Invoke an endpoint exactly once per accepted operation |
| Stop writers | `p^` | Cancel active writers to selected leaves |
| Cancel program | `^move` | Cancel a named program and its remaining work |

`=`, `:=`, `#=`, `+=`, `-=`, and `*=` can all take `/duration`. The result is
computed once at operation start and temporarily held. Relative operations
are not continuously integrated velocities; expose a velocity reference or
use a bounded repeated update for that behavior.

Record replacement must preserve declared shape. `:=` recursively changes
only supplied fields. Omitted fields—including their active trajectories—are
untouched. Empty patches have no write footprint. Unknown fields are errors.
A patch may update writable fields beside read-only fields, but cannot alter
the read-only fields themselves.

A ramp's duration is mandatory. It starts at the effective current reference.
All ramp leaves must be numeric, and all waypoints must preserve shape. Point
times are relative to operation start, positive, and strictly increasing.
`/200:smooth` or `~[...]:smooth` uses `3u²−2u³` independently within each segment;
the default is linear interpolation. Both interpolate scalar components.
Rotations, collision avoidance, inverse kinematics, physical tracking, and
other manifold/controller constraints are not inferred from a numeric tuple.
They belong to the exposed controller or an explicit computation/event.

### Persistence, expiry, and preemption

Each scalar leaf has a persistent baseline and at most one active writer.

1. A persistent write replaces the baseline and any active writer.
2. A temporary hold replaces the active writer, but preserves the baseline.
   On expiry or cancellation it restores that baseline.
3. A ramp replaces the active writer. On completion its endpoint becomes the
   baseline. On cancellation it freezes the current interpolated reference as
   the new baseline.
4. Replacing an active ramp first freezes it; replacing a temporary hold first
   releases it. The new operation then starts from its already-sampled value.
5. Superseded timers cannot fire later and restore stale state. An old temporary
   hold is never resumed after a newer hold ends.
6. Unmentioned leaves retain their values and their active behaviors.

Consequently, `right=on/300`, followed 200 ticks later by `right=off`, remains
off. Updating `hand.position[0]` interrupts only the x component of an existing
position ramp; y and z continue.

Once a newer packet writes or stops a leaf, older packets cannot subsequently
reassert that leaf from queued sequences or periodic updates. Such attempts
are recorded as `superseded`; unrelated leaves can continue. This ownership
rule survives expiry. **Cancel the program name** to suppress all its remaining
work, including future events. Stopping one address does not cancel unrelated
events from the old program.

`p^` stops a writer; it does not reset a persistent value to an assumed zero.
Program cancellation also preserves completed persistent writes and emitted
events. Resetting a reference is an explicit assignment.

## 5. Composition and time

| Form | Meaning |
| --- | --- |
| `a | b` | Start concurrently; complete when both complete |
| `a > b` | Start b after a completes successfully |
| `{program}` | Group a program |
| `path{program}` | Group with a shared target prefix |
| `wait 20` | Wait 20 ticks |
| `@20{program}` | Start after 20 ticks |
| `if(condition){a}else{b}` | Select once from the current snapshot; else is optional |
| `when(condition)/500{a}` | Wait at most 500 ticks, then start a once |
| `until(condition)/500{a}` | Run a until it finishes, condition becomes true, or 500 ticks elapse |
| `every 20/200{a}` | Start a at offsets 0,20,…,180; cancel unfinished children at 200 |
| `move:program` | Name a program; reuse of the name replaces the prior live program |

`|` binds tighter than `>`. Thus `a | b > c` means `{a | b} > c`.

Persistent updates, events, and stops complete immediately. Temporary writes
complete at their expiry, and ramps at their endpoint. A superseded timed
operation still reaches its originally scheduled completion time; use named
cancellation when the remaining program must also stop.

`when`'s bound covers the waiting period, not its body's running time. A wait
that times out fails the containing packet and suppresses later sequence
stages. A condition that is true exactly at the deadline wins over timeout.

`until` checks before starting its body and throughout execution. Reaching its
condition or time bound cancels remaining children and completes normally;
a following sequence stage may run. A body that finishes early also completes
`until`. In particular, an instantaneous persistent assignment inside `until`
is not automatically turned into a temporary hold. Write the hold explicitly:
`until($contact)/500{velocity=0,.1,0/500}`.

`every` has a bounded horizon and permits overlapping iterations. They follow
the same write and conflict rules as other concurrent work. Its horizon also
cancels delayed descendants, so a delayed event cannot escape the loop's end.
Previously completed persistent changes remain in effect.

The reference machine advances one logical tick at a time:

1. Sample ramps and expire completed writers.
2. Evaluate ready work against a shared state snapshot.
3. Validate every operation in each packet's current microstep before applying
   that packet's writes. Emit its events after its state writes.
4. Repeat microsteps at that timestamp until no work is ready.

A sequence boundary therefore exposes the preceding stage's committed state.
An explicit `observe()` publishes a new input at the current time and then
runs ready work. At a shared timestamp, packets commit in admission order;
later packets take precedence on overlapping state leaves. An event already
committed by an earlier packet is not retroactively cancelled.

## 6. Conflicts, errors, and transport

Within one packet's concurrent microstep, overlapping writes or stops to the
same leaf are rejected, even if their proposed values match. Use `>` to order
them. Event multiplicity is preserved: `click! | click!` produces two events.

Parsing and address/function validation occur before admitting a packet.
Runtime expressions, value shapes, event signatures, ranges, and simultaneous
write conflicts are checked before committing each microstep. A failed
microstep applies none of that packet's proposed writes/events in that
microstep. Its remaining work is cancelled, which releases active holds and
freezes active ramps from earlier stages. Earlier completed state changes and
events are not rolled back. This is not a claim of atomic physical execution.

The interpreter never silently drops malformed packets, unknown actions,
wrong tuple lengths, bad argument types, or non-finite values. `submit()` raises
on admission or immediate execution failure. Failures after advancing time are
recorded in the returned handle and `Runtime.trace`. `superseded` writes are an
explicit preemption outcome, not a parse failure.

Packets are UTF-8 text bounded by `«` and `»`. A transport incrementally
decodes UTF-8 before feeding `StreamParser`. That parser ignores prose outside
frames and emits a record only after the complete closing boundary. EOF and
newlines do not commit an unfinished frame. Newlines inside a body are
whitespace, not implicit action separators: use `>` or `|` between operations.
Inside quoted text, use an escaped `\n` for a literal newline.

Boundary-like text inside quoted values is literal data. `format_frame()`
uses `\u00ab` and `\u00bb` for literal `«` and `»` in those values, preserving
their decoded contents. The stream parser also accepts unescaped glyphs within
properly quoted values. A raw-text stop sequence is safe only when payloads use
the escaped canonical spelling; otherwise use the quote-aware stream parser.
The input to `StreamParser` is Unicode text; a byte transport must first use an
incremental UTF-8 decoder, including across a split multibyte delimiter.

A malformed completed frame yields one explicit error frame. A nested frame
invalidates its containing frame, and its inner program is never salvaged for
execution. The next separate valid frame can still be read. `finish()` rejects
unfinished frames, strings, and partial delimiters. Already completed frames
are unaffected by an unfinished later frame.

The stream parser defaults to a 65,536-character body limit and discards an
oversized body through its closing frame boundary while retaining lexical
state. The reference executor has a 10,000-microstep-per-timestamp limit. These
are explicit implementation limits, not claims of hard real-time scheduling.
The former newline-only reader remains available explicitly as
`LineStreamParser`; `StreamParser` now means the framed protocol.

A caller may pass a stable `record_id` to `submit`. Retrying the same ID and
identical source returns the original handle without executing it again;
reusing an ID with different source is an error. This is how event retries are
deduplicated. Repeating source under a new ID creates new work: events fire
again, relative updates accumulate, holds renew, and ramps restart. Merely
being a state-oriented language does not make every operation idempotent.

Anonymous frame boundaries are part of RIL 1.2. One frame may contain multiple operations,
so boundary cost is per packet rather than per action. A single frame is held
until its end marker; use separate short frames when earlier admission matters.

## 7. Grammar

This EBNF describes the accepted text; the validation rules above further
constrain types, selections, times, and names. Whitespace, including line breaks outside strings, may separate
tokens. `IDENT` is `[A-Za-z_][A-Za-z_0-9]*`. `UINT` is `0` or a nonzero digit
followed by digits. `POSINT` excludes zero. `NUMBER` is an unsigned decimal or
scientific literal; signs are unary operators. `STRING` is the quoted form
specified above. Statement keywords are recognized before target commands.

```ebnf
frame        = "«" packet "»" ;
packet       = alias | [ IDENT ":" ] sequence ;
alias        = "let" IDENT "=" path ;
sequence     = parallel { ">" parallel } ;
parallel     = primary { "|" primary } ;
primary      = block | path block | command | "^" IDENT
             | "wait" UINT | "@" UINT block
             | "if" "(" expr ")" block [ "else" block ]
             | ("when" | "until") "(" expr ")" "/" POSINT block
             | "every" POSINT "/" POSINT block ;
block        = "{" sequence "}" ;
command      = path "^"
             | path "!" [ atom { "," atom } ]
             | path update payload [ "/" POSINT ]
             | path "~" ( payload "/" POSINT | trajectory ) [ ":" curve ] ;
update       = "=" | ":=" | "#=" | "+=" | "-=" | "*=" ;
curve        = "linear" | "smooth" ;
trajectory   = "[" point { ";" point } "]" ;
point        = payload "@" POSINT ;
payload      = atom { "," atom } ;
path         = IDENT { "." IDENT | "[" selection "]" } ;
selection    = "*" | STRING { "," STRING } | UINT { "," UINT }
             | [ UINT ] ":" [ UINT ] [ ":" POSINT ] ;
expr         = disjunction ;
disjunction  = conjunction { "||" conjunction } ;
conjunction  = equality { "&&" equality } ;
equality     = comparison { ("==" | "!=") comparison } ;
comparison   = sum { ("<" | "<=" | ">" | ">=") sum } ;
sum          = product { ("+" | "-") product } ;
product      = atom { ("*" | "/" | "%") atom } ;
atom         = NUMBER | STRING | IDENT | "$" path
             | ("+" | "-" | "!") atom
             | IDENT "(" [ expr { "," expr } ] ")"
             | "(" expr ")" | tuple | record ;
tuple        = "(" ")" | "(" expr "," ")"
             | "(" expr "," expr { "," expr } ")" ;
record       = "(" ";" ")" | "(" field { ";" field } ")" ;
field        = (IDENT | STRING) "=" expr ;
```

Binary operators associate left. Parenthesized `key=...` begins a record;
otherwise the contents are an expression or tuple. `on`, `off`, and `nil` are
special literal identifiers; other bare value identifiers are symbols.
Comments and optional statement terminators are not part of version 1.2.

## 8. Same operators across interfaces

These are extracts from executable examples, with the default millisecond tick.
Different nouns are interface addresses; none require a new parser or operator.

| Interface | RIL |
| --- | --- |
| Desktop drag | `button.left=on/300 \| pointer~512,256/300` |
| Text entry | `text!"Hello, 世界"` |
| Keyboard chord | `key{ctrl=on/50 \| s=on/50}` |
| Analog controller | `pad{left=.5,-.2/200 \| trigger=.8/200}` |
| Humanoid hand | `hand{position~(.4,.2,.6)/200 \| grip~.7/200}` |
| Sparse actuator array | `joint[2,8,41]#=(.2,-.1,.8)` |
| Drone motion | `vehicle{velocity=0,1,0/200 \| yaw~.5/200}` |
| Audio crossfade | `mix[0].gain~0/500 \| mix[1].gain~1/500` |
| Object animation | `layer[*].opacity~0/200` |
| Fabrication path | `tool.position~[(1,0,0)@100;(1,1,0)@200]` |
| Fluid dispensing | `until($mass>=5)/500{pump.a=.2/500}` |
| Periodic acquisition | `every 50/200{light=on/10 > sample!$sensor}` |
| Service request | `request!(method=POST;path="/deploy";body=(image="model:v2";count=2))` |

The composition remains usable when an interface combines several of these:
a camera trigger, motor ramp, lighting pulse, and audio event can appear in one
program with the same timing and cancellation rules.

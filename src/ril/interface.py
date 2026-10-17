"""Declare an interface and decode its wire values into application units.

Rules are pure leaf-value transformations, never source substitutions. The
runtime operates entirely in declared wire units; expressions, bounds, and
references therefore have one consistent interpretation. Transformed values
are read explicitly with value()/snapshot(). No hardware I/O is implicit.
"""
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Callable, Mapping

from .api import extract_ast as extract, parse_ast as parse
from .format import format_record
from .runtime import (ARITHMETIC_CONTEXT, Event, EventSpec, Runtime, evaluate,
                      get, leaves, normalize, number, parse_path, put, resolve)
from .syntax import Expr, RILError


@dataclass(frozen=True)
class Rule:
    """Transform selected state leaves into application values.

    With no custom converter, application = wire * scale + offset. Strings are
    accepted for exact decimal factors. Selectors use RIL paths, e.g. s[*]
    (the equivalent of "s.*" for immediate children). Selecting a record or
    vector recursively transforms its leaves. Overlapping rules are errors.

    convert/inverse are trusted, pure Python callables supplied by the host.
    They transform one scalar leaf at a time, not the source text. A custom
    converter cannot be combined with scale/offset. inverse is needed only
    when publishing application-unit observations through observe().
    """
    path: str
    scale: object = 1
    offset: object = 0
    convert: Callable | None = None
    inverse: Callable | None = None

    def __post_init__(self):
        parse_path(self.path)
        try:
            scale, offset = Decimal(str(self.scale)), Decimal(str(self.offset))
        except (ArithmeticError, ValueError) as error:
            raise RILError('Rule scale/offset must be finite numbers') from error
        if not scale.is_finite() or not offset.is_finite() or scale == 0:
            raise RILError('Rule requires finite scale/offset and nonzero scale')
        if self.convert is not None:
            if not callable(self.convert) or (scale, offset) != (1, 0):
                raise RILError('Use either a custom converter or scale/offset')
        elif self.inverse is not None:
            raise RILError('A custom inverse requires a custom converter')
        if self.inverse is not None and not callable(self.inverse):
            raise RILError('Rule inverse must be callable')
        object.__setattr__(self, 'scale', scale)
        object.__setattr__(self, 'offset', offset)

    def _apply(self, value, reverse):
        try:
            with localcontext(ARITHMETIC_CONTEXT):
                value = normalize(value)
                if self.convert is not None:
                    fn = self.inverse if reverse else self.convert
                    if fn is None:
                        raise RILError(f'No inverse declared for {self.path}')
                    result = fn(value)
                elif reverse:
                    result = (number(value) - self.offset) / self.scale
                else:
                    result = number(value) * self.scale + self.offset
                result = normalize(result)
                if isinstance(result, (tuple, dict)):
                    raise RILError('A leaf converter must return a scalar')
                return result
        except RILError:
            raise
        except Exception as error:
            raise RILError(f'Rule {self.path}: {error}') from error

    def decode(self, value):
        return self._apply(value, False)

    def encode(self, value):
        return self._apply(value, True)


def _compile_rules(state, rules, expand=lambda path: path):
    compiled = {}
    for rule in rules:
        if not isinstance(rule, Rule):
            raise RILError('Transformation rules must be Rule instances')
        for target in resolve(expand(parse_path(rule.path)), state):
            for leaf, value in leaves(get(state, target), target).items():
                if leaf in compiled:
                    raise RILError(f'Overlapping transformation rules at {leaf}')
                rule.decode(value)
                compiled[leaf] = rule
    return compiled


def _decode(state, rules):
    state = deepcopy(state)
    for path, rule in rules.items():
        state = put(state, path, rule.decode(get(state, path)))
    return state


class Interface:
    """Host-defined vocabulary, value shapes, events, aliases and units.

    State templates/defaults, bounds, and EventSpec arguments use wire units.
    rules transform state values. event_rules transform positional event
    arguments via paths such as args[0] or args[*]; they require EventSpec
    declarations. Names and tick_ns remain fixed per
    session. This declares an interface to the fixed grammar, not new syntax.
    """
    def __init__(self, state: dict, *, aliases: Mapping[str, str] | None = None,
                 rules=(), events=(), event_rules=None, inputs=(), bounds=None,
                 tick_ns: int = 1_000_000, descriptions=None):
        self.state = deepcopy(state)
        self.aliases = dict(aliases or {})
        self.rules = tuple(rules)
        if not all(isinstance(rule, Rule) for rule in self.rules):
            raise RILError('Interface rules must be Rule instances')
        self.events = deepcopy(events)
        self.event_rules = {name: tuple(rules) for name, rules in (event_rules or {}).items()}
        self.inputs = tuple(inputs)
        self.bounds = deepcopy(bounds or {})
        self.tick_ns = tick_ns
        self.descriptions = dict(descriptions or {})

    def session(self) -> 'Session':
        return Session(self)

    def describe(self) -> str:
        """Return a deterministic interface description for model context.

        Shape/default reprs are descriptive Python, not executable RIL. Keep
        this description with model training data and inference prompts.
        """
        lines = [f'RIL 1.2; one tick = {self.tick_ns} ns.',
                 f'Wire state shapes/defaults: {self.state!r}']
        lines += [f'Alias {name} = {target}' for name, target in self.aliases.items()]
        lines += [f'Read-only input: {path}' for path in self.inputs]
        lines += [f'Wire bounds {path}: {bounds!r}' for path, bounds in self.bounds.items()]
        lines += [f'Event {name}: {spec!r}' for name, spec in
                  (self.events.items() if isinstance(self.events, dict) else ((n, None) for n in self.events))]
        for rule in self.rules:
            equation = ('host-defined converter' if rule.convert is not None else
                        f'application = wire * {rule.scale} + {rule.offset}')
            lines.append(f'Rule {rule.path}: {equation}')
        for event, rules in self.event_rules.items():
            for rule in rules:
                equation = ('host-defined converter' if rule.convert is not None else
                            f'application = wire * {rule.scale} + {rule.offset}')
                lines.append(f'Event rule {event} {rule.path}: {equation}')
        lines += [f'{name}: {text}' for name, text in self.descriptions.items()]
        return '\n'.join(lines)


class Session:
    """A stateful RIL interpreter with explicit application-unit views.

    apply() checks all framing/syntax before submitting packets in order.
    Runtime failures may leave earlier packets/microsteps committed; it is not
    a transaction over the whole input string. submit() accepts one bare or
    framed program. Time moves only through advance(), never wall-clock sleep.
    """
    def __init__(self, interface: Interface):
        self.interface = interface
        self.runtime = Runtime(interface.state, events=interface.events,
                               inputs=interface.inputs, bounds=interface.bounds,
                               tick_ns=interface.tick_ns)
        for name, target in interface.aliases.items():
            # Parsing also rejects operators or injected statements in names.
            record = parse(f'let {name}={target}')
            if record.body.kind != 'alias' or record.body.args[0] != name:
                raise RILError('Invalid alias declaration')
            self.runtime.submit(format_record(record))
        self._rules = _compile_rules(self.runtime.state, interface.rules, self.runtime.expanded)
        self._event_rules = {}
        for name, rules in interface.event_rules.items():
            path = self.runtime.expanded(parse_path(name))
            if path.parts not in self.runtime.event_specs:
                raise RILError('Event rules require a concrete event with EventSpec')
            if path.parts in self._event_rules:
                raise RILError('Duplicate event rules through aliases')
            spec = self.runtime.event_specs[path.parts]
            self._event_rules[path.parts] = _compile_rules({'args': normalize(spec.arguments)}, rules)
        self._event_cursor = 0
        self._batches = {}

    def submit(self, source: str, *, record_id: str | None = None):
        """Submit one program. Stable IDs deduplicate retries in this session."""
        if record_id is not None and (not isinstance(record_id, str) or record_id.startswith('batch:')):
            raise RILError('record_id must be a string outside the reserved batch: namespace')
        return self.runtime.submit(format_record(parse(source)), record_id=record_id)

    def apply(self, text: str, *, batch_id: str | None = None):
        """Extract and submit all frames; optional batch ID makes retries stable.

        Reuse an ID only for identical complete text. IDs are in-memory only.
        Retrying without an ID repeats events and relative updates.
        """
        records = extract(text)
        if batch_id is not None:
            if not isinstance(batch_id, str):
                raise TypeError('batch_id must be a string')
            # Store exact text, including frame count, so prefix-only reuse
            # cannot silently succeed after an earlier longer batch.
            if batch_id in self._batches and self._batches[batch_id] != text:
                raise RILError('Batch ID reused with different text')
            self._batches[batch_id] = text
        handles = []
        for index, record in enumerate(records):
            rid = None if batch_id is None else f'batch:{len(batch_id)}:{batch_id}:{index}'
            handles.append(self.runtime.submit(format_record(record), record_id=rid))
        return handles

    def advance(self, ticks: int):
        """Advance logical time. Inspect handles for delayed execution failures."""
        self.runtime.advance(ticks)

    def snapshot(self, *, wire: bool = False) -> dict:
        """Return a detached state copy; decoded application units by default."""
        state = deepcopy(self.runtime.state)
        if not wire:
            state = _decode(state, self._rules)
        return state

    def value(self, path: str, *, wire: bool = False):
        """Read a canonical path or alias, with ordinary RIL selection rules."""
        ref = self.runtime.expanded(parse_path(path))
        return deepcopy(evaluate(Expr('ref', (ref,)), self.snapshot(wire=wire)))

    def observe(self, path: str, value, *, wire: bool = False):
        """Publish a declared input; invert transformations unless wire=True."""
        ref = self.runtime.expanded(parse_path(path))
        targets = resolve(ref, self.runtime.state)
        if len(targets) != 1 or targets[0] != ref.parts:
            raise RILError('observe requires one concrete input address')
        target = targets[0]
        value = normalize(value)
        if not wire:
            for leaf, item in leaves(value, target).items():
                if leaf in self._rules:
                    value = put(value, leaf[len(target):], self._rules[leaf].encode(item))
        self.runtime.observe(path, value)

    def drain_events(self, *, wire: bool = False) -> list[Event]:
        """Return new events in order, converting declared argument rules.

        This consumes a local cursor, not a durable delivery acknowledgement.
        Application code owns delivery/retry policy. A conversion error leaves
        the cursor untouched. wire=True returns original arguments instead.
        """
        events = deepcopy(self.runtime.events[self._event_cursor:])
        if not wire:
            for event in events:
                event.arguments = _decode({'args': event.arguments},
                    self._event_rules.get(event.address, {}))['args']
        self._event_cursor = len(self.runtime.events)
        return events

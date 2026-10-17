"""Python objects for parsed programs, without executing or flattening control flow."""
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal

from .format import expression_source, path_source
from .runtime import evaluate, normalize, parse_path
from .syntax import Expr, Path, Record, RILError, Select


@dataclass(frozen=True)
class ValueExpression:
    """An expression requiring explicit evaluation, e.g. ($sensor + 1)."""
    ast: Expr = field(repr=False)

    @property
    def source(self):
        return expression_source(self.ast)

    def evaluate(self, state=None):
        """Evaluate in the supplied wire-state snapshot; never mutate it."""
        from decimal import localcontext
        from .runtime import ARITHMETIC_CONTEXT
        with localcontext(ARITHMETIC_CONTEXT):
            return evaluate(self.ast, normalize({} if state is None else state))

    def __repr__(self):
        return f'ValueExpression({self.source!r})'


class RecordValue(Mapping):
    """Immutable record payload with both field and dictionary access."""
    __slots__ = ('_fields',)

    def __init__(self, pairs):
        object.__setattr__(self, '_fields', tuple(pairs))

    def __setattr__(self, name, value):
        raise AttributeError('Record values are immutable')

    def __delattr__(self, name):
        raise AttributeError('Record values are immutable')

    def __reduce__(self):
        return type(self), (self._fields,)

    def __getitem__(self, name):
        for key, value in self._fields:
            if key == name:
                return value
        raise KeyError(name)

    def __getattr__(self, name):
        if name.startswith('_'):
            raise AttributeError(name)
        try:
            return self[name]
        except KeyError:
            raise AttributeError(name) from None

    def __iter__(self):
        return (key for key, _ in self._fields)

    def __len__(self):
        return len(self._fields)

    def __repr__(self):
        return f'RecordValue({dict(self)!r})'

    def __hash__(self):
        # Mapping equality ignores field order.
        return hash(frozenset(self._fields))


def _value(expr):
    if expr.kind == 'literal':
        return expr.args[0]
    if expr.kind == 'tuple':
        return tuple(_value(item) for item in expr.args)
    if expr.kind == 'record':
        return RecordValue((key, _value(value)) for key, value in expr.args)
    if expr.kind == 'unary' and expr.args[0] in ('+', '-'):
        value = _value(expr.args[1])
        if isinstance(value, Decimal):
            return value.copy_negate() if expr.args[0] == '-' else value
    return ValueExpression(expr)


@dataclass(frozen=True)
class Assignment:
    target: str
    value: object
    duration: int | None = None
    operator: str = '='


@dataclass(frozen=True)
class Waypoint:
    value: object
    at: int


@dataclass(frozen=True)
class Ramp:
    target: str
    value: object
    duration: int
    waypoints: tuple[Waypoint, ...] = ()
    curve: str = 'linear'
    operator: str = field(default='~', init=False)


_MISSING = object()


@dataclass(frozen=True, init=False)
class Call:
    target: str
    value: tuple
    duration: None = field(default=None, init=False)
    operator: str = field(default='!', init=False)

    def __init__(self, target: str, value=_MISSING, *, arguments=_MISSING):
        # Keep the 0.2.0 keyword constructor while making value canonical in
        # attribute access, repr, pattern matching, and dataclass conversion.
        if value is _MISSING:
            if arguments is _MISSING:
                raise TypeError("Call requires 'value'")
            value = arguments
        elif arguments is not _MISSING:
            raise TypeError("Pass either 'value' or 'arguments', not both")
        object.__setattr__(self, 'target', target)
        object.__setattr__(self, 'value', value)

    @property
    def arguments(self):
        """Compatibility alias for value; new code should use value."""
        return self.value


@dataclass(frozen=True)
class Alias:
    name: str
    target: str


@dataclass(frozen=True)
class Stop:
    target: str


@dataclass(frozen=True)
class Cancel:
    name: str


@dataclass(frozen=True)
class Wait:
    duration: int


@dataclass(frozen=True)
class Sequence:
    steps: tuple


@dataclass(frozen=True)
class Parallel:
    branches: tuple


@dataclass(frozen=True)
class Scope:
    target: str
    body: object


@dataclass(frozen=True)
class Delay:
    delay: int
    body: object


@dataclass(frozen=True)
class Repeat:
    interval: int
    duration: int
    body: object


@dataclass(frozen=True)
class Conditional:
    condition: object
    then: object
    otherwise: object | None = None


@dataclass(frozen=True)
class When:
    condition: object
    timeout: int
    body: object


@dataclass(frozen=True)
class Until:
    condition: object
    timeout: int
    body: object


def _operation(node, prefix=()):
    kind, args = node.kind, node.args
    if kind in ('write', 'event', 'stop', 'scope'):
        parts = prefix + args[0].parts
        target = path_source(Path(parts))
        if kind == 'scope':
            return Scope(target, _operation(args[1], parts))
        if kind == 'event':
            return Call(target, tuple(_value(arg) for arg in args[1]))
        if kind == 'stop':
            return Stop(target)
        _, operator, value, duration, points, curve = args
        if operator == '~':
            waypoints = tuple(Waypoint(_value(v), at) for v, at in points)
            final = waypoints[-1].value if waypoints else _value(value)
            return Ramp(target, final, duration, waypoints, curve)
        return Assignment(target, _value(value), duration, operator)
    if kind in ('sequence', 'parallel'):
        children = tuple(_operation(child, prefix) for child in args)
        return Sequence(children) if kind == 'sequence' else Parallel(children)
    if kind == 'alias':
        return Alias(args[0], path_source(args[1]))
    if kind == 'cancel':
        return Cancel(args[0])
    if kind == 'wait':
        return Wait(args[0])
    if kind == 'noop':
        return None
    if kind == 'delay':
        return Delay(args[0], _operation(args[1], prefix))
    if kind == 'every':
        return Repeat(args[0], args[1], _operation(args[2], prefix))
    if kind == 'if':
        return Conditional(_value(args[0]), _operation(args[1], prefix), _operation(args[2], prefix))
    if kind in ('when', 'until'):
        return (When if kind == 'when' else Until)(_value(args[0]), args[1], _operation(args[2], prefix))
    raise RILError(f'Unsupported operation: {kind}')


def _addressed(operation):
    """Source-order index. Includes conditional/delayed bodies without executing."""
    if isinstance(operation, (Assignment, Ramp, Call, Stop)):
        yield parse_path(operation.target).parts, operation
    elif isinstance(operation, Alias):
        yield (operation.name,), operation
    elif isinstance(operation, Sequence):
        for child in operation.steps:
            yield from _addressed(child)
    elif isinstance(operation, Parallel):
        for child in operation.branches:
            yield from _addressed(child)
    elif isinstance(operation, (Scope, Delay, Repeat, When, Until)):
        yield from _addressed(operation.body)
    elif isinstance(operation, Conditional):
        yield from _addressed(operation.then)
        yield from _addressed(operation.otherwise)


def _selection(key):
    if isinstance(key, str):
        return parse_path(key).parts
    if type(key) is int and key >= 0:
        return (key,)
    if isinstance(key, slice):
        part = Select('slice', (key.start, key.stop, 1 if key.step is None else key.step))
        # Reuse grammar validation for negative indices, zero step, etc.
        return parse_path('x' + path_source(Path(('x', part)))[1:]).parts[1:]
    if isinstance(key, tuple) and key and all(type(i) is int and i >= 0 for i in key):
        return (Select('indices', key),) if len(key) > 1 else (key[0],)
    raise KeyError(key)


@dataclass(frozen=True)
class Namespace:
    """Address-tree view. Repeated addresses yield tuples in source order."""
    _entries: tuple = field(repr=False)
    _prefix: tuple = field(default=(), repr=False)

    def __getitem__(self, key):
        # A literal next-component match allows normal access to quoted keys,
        # including spaces/dots, before interpreting a string as a full path.
        literal = isinstance(key, str) and any(
            len(path) > len(self._prefix) and path[len(self._prefix)] == key
            for path, _ in self._entries)
        try:
            parts = self._prefix + ((key,) if literal else _selection(key))
        except RILError:
            raise KeyError(key) from None
        matches = tuple((path, op) for path, op in self._entries if path[:len(parts)] == parts)
        if not matches:
            raise KeyError(key)
        if any(len(path) > len(parts) for path, _ in matches):
            return Namespace(matches, parts)
        operations = tuple(op for _, op in matches)
        return operations[0] if len(operations) == 1 else operations

    def __getattr__(self, name):
        if name.startswith('_'):
            raise AttributeError(name)
        try:
            return self[name]
        except (KeyError, RILError):
            raise AttributeError(name) from None

    @property
    def operations(self):
        """Operations exactly at this prefix, when it also has child targets."""
        return tuple(op for path, op in self._entries if path == self._prefix)

    @property
    def targets(self):
        return tuple(dict.fromkeys(path_source(Path(path)) for path, _ in self._entries))

    def __dir__(self):
        children = {path[len(self._prefix)] for path, _ in self._entries
                    if len(path) > len(self._prefix) and isinstance(path[len(self._prefix)], str)}
        return sorted(set(super().__dir__()) | children)

    def __repr__(self):
        return f'Namespace({", ".join(self.targets)})'


@dataclass(frozen=True)
class Program:
    """Public parsed object: named operations, control-flow objects, and raw AST.

    Attribute/item lookup indexes source occurrences, not final state. It never
    executes a conditional, applies an alias, advances time, or resolves a
    selector against an unknown application schema. Use Session for execution.
    """
    ast: Record = field(repr=False)
    body: object = field(init=False)
    _namespace: Namespace = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        if not isinstance(self.ast, Record):
            raise TypeError('Program requires a Record AST')
        body = _operation(self.ast.body)
        object.__setattr__(self, 'body', body)
        object.__setattr__(self, '_namespace', Namespace(tuple(_addressed(body))))

    @property
    def label(self):
        return self.ast.label

    @property
    def steps(self):
        return self.body.steps if isinstance(self.body, Sequence) else (self.body,)

    @property
    def targets(self):
        return self._namespace.targets

    def __getitem__(self, key):
        return self._namespace[key]

    def __getattr__(self, name):
        if name.startswith('_'):
            raise AttributeError(name)
        try:
            return self._namespace[name]
        except KeyError:
            raise AttributeError(name) from None

    def __dir__(self):
        return sorted(set(super().__dir__()) | set(dir(self._namespace)))

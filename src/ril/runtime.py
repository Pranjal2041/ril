"""Deterministic, in-memory RIL reference machine. No hardware or wall-clock I/O."""
from copy import deepcopy
from dataclasses import dataclass, field
from decimal import Context, Decimal, ROUND_HALF_EVEN, localcontext
from itertools import count
import operator

from .syntax import Expr, Node, Path, RILError, Select, Symbol, Parser, parse_record

ARITHMETIC_CONTEXT = Context(prec=34, rounding=ROUND_HALF_EVEN, Emin=-999999, Emax=999999)


def normalize(value):
    if isinstance(value, bool) or value is None or isinstance(value, (str, Symbol)):
        return value
    if isinstance(value, (int, float, Decimal)):
        result = Decimal(str(value))
        if not result.is_finite():
            raise RILError('Numbers must be finite')
        return result
    if isinstance(value, (tuple, list)):
        return tuple(normalize(v) for v in value)
    if isinstance(value, dict) and all(isinstance(k, str) for k in value):
        return {k: normalize(v) for k, v in value.items()}
    raise RILError(f'Unsupported value {value!r}')


def number(value):
    if not isinstance(value, Decimal):
        raise RILError('Expected number')
    return value


def boolean(value):
    if not isinstance(value, bool):
        raise RILError('Conditions require on/off, not numerical truthiness')
    return value


def numeric(a, b, operation):
    if isinstance(a, tuple):
        if isinstance(b, tuple) and len(a) == len(b):
            return tuple(numeric(x, y, operation) for x, y in zip(a, b))
        if isinstance(b, Decimal):
            return tuple(numeric(x, b, operation) for x in a)
    elif isinstance(a, dict):
        if isinstance(b, dict) and a.keys() == b.keys():
            return {k: numeric(a[k], b[k], operation) for k in a}
        if isinstance(b, Decimal):
            return {k: numeric(v, b, operation) for k, v in a.items()}
    elif isinstance(a, Decimal) and isinstance(b, (tuple, dict)):
        if isinstance(b, tuple):
            return tuple(numeric(a, x, operation) for x in b)
        return {k: numeric(a, v, operation) for k, v in b.items()}
    result = operation(number(a), number(b))
    if not result.is_finite():
        raise RILError('Arithmetic produced a non-finite value')
    return result


def path_text(path):
    return ''.join((str(p) if i == 0 else '.' + p) if isinstance(p, str) else f'[{p}]'
                   for i, p in enumerate(path))


def parse_path(source):
    parser = Parser(source)
    result = parser.path()
    parser.take(kind='EOF')
    return result


def get(tree, path):
    for part in path:
        try:
            tree = tree[part]
        except (KeyError, IndexError, TypeError) as error:
            raise RILError(f'Unknown address {path_text(path)}') from error
    return tree


def put(tree, path, value):
    if not path:
        return value
    first, *rest = path
    if isinstance(tree, tuple):
        items = list(tree)
        items[first] = put(items[first], rest, value)
        return tuple(items)
    tree[first] = put(tree[first], rest, value)
    return tree


def leaves(value, prefix=()):
    if isinstance(value, dict) and value:
        return {p: v for k, item in value.items() for p, v in leaves(item, prefix + (k,)).items()}
    if isinstance(value, tuple) and value:
        return {p: v for i, item in enumerate(value) for p, v in leaves(item, prefix + (i,)).items()}
    return {prefix: value}


def resolve(path, tree):
    current = [()]
    for part in path.parts:
        following = []
        for prefix in current:
            parent = get(tree, prefix)
            if not isinstance(part, Select):
                get(tree, prefix + (part,))
                following.append(prefix + (part,))
                continue
            if not isinstance(parent, (dict, tuple)):
                raise RILError('A selector requires a collection')
            if part.kind == 'all':
                keys = sorted(parent, key=lambda k: (isinstance(k, str), k)) if isinstance(parent, dict) else range(len(parent))
            elif part.kind == 'slice':
                if not isinstance(parent, tuple):
                    raise RILError('Slices require a tuple')
                keys = range(len(parent))[slice(*part.items)]
            else:
                keys = part.items
            for key in keys:
                get(tree, prefix + (key,))
                following.append(prefix + (key,))
        current = following
    if not current:
        raise RILError('Selection is empty')
    if len(set(current)) != len(current):
        raise RILError('Selection contains duplicate addresses')
    return current


def shape(old, new):
    if type(old) is not type(new):
        raise RILError(f'Type mismatch: expected {type(old).__name__}, got {type(new).__name__}')
    if isinstance(old, tuple):
        if len(old) != len(new):
            raise RILError('Tuple arity mismatch')
        for a, b in zip(old, new):
            shape(a, b)
    elif isinstance(old, dict):
        if old.keys() != new.keys():
            raise RILError('Replacement must preserve declared record fields; use := for a sparse patch')
        for k in old:
            shape(old[k], new[k])


def exact_equal(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, tuple):
        return len(a) == len(b) and all(exact_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(exact_equal(a[k], b[k]) for k in a)
    return a == b


def patch_leaves(change, prefix):
    return {p: v for k, value in change.items()
            for p, v in (patch_leaves(value, prefix + (k,)) if isinstance(value, dict)
                         else leaves(value, prefix + (k,))).items()}


def patched(old, change):
    if not isinstance(old, dict) or not isinstance(change, dict):
        raise RILError('A patch requires a record target and record value')
    result = deepcopy(old)
    for key, value in change.items():
        if key not in old:
            raise RILError(f'Unknown patch field {key}')
        if isinstance(value, dict):
            result[key] = patched(old[key], value)
        else:
            shape(old[key], value)
            result[key] = value
    return result


FUNCTION_ARITY = {'abs': (1, 1), 'min': (2, 2), 'max': (2, 2), 'clamp': (3, 3),
                  'sum': (1, 1), 'len': (1, 1), 'dot': (2, 2), 'norm': (1, 1)}


def evaluate(expr, snapshot):
    kind, args = expr.kind, expr.args
    if kind == 'literal':
        return deepcopy(args[0])
    if kind == 'tuple':
        return tuple(evaluate(x, snapshot) for x in args)
    if kind == 'record':
        return {k: evaluate(v, snapshot) for k, v in args}
    if kind == 'ref':
        targets = resolve(args[0], snapshot)
        values = tuple(deepcopy(get(snapshot, p)) for p in targets)
        return values if any(isinstance(p, Select) for p in args[0].parts) else values[0]
    if kind == 'unary':
        op, child = args
        value = evaluate(child, snapshot)
        return not boolean(value) if op == '!' else numeric(Decimal(0), value, operator.add if op == '+' else operator.sub)
    if kind == 'binary':
        op, lhs, rhs = args
        a = evaluate(lhs, snapshot)
        if op == '&&':
            return boolean(a) and boolean(evaluate(rhs, snapshot))
        if op == '||':
            return boolean(a) or boolean(evaluate(rhs, snapshot))
        b = evaluate(rhs, snapshot)
        if op in ('==', '!='):
            equal = exact_equal(a, b)
            return equal if op == '==' else not equal
        if op in ('<', '<=', '>', '>='):
            return {'<': operator.lt, '<=': operator.le, '>': operator.gt, '>=': operator.ge}[op](number(a), number(b))
        return numeric(a, b, {'+': operator.add, '-': operator.sub, '*': operator.mul,
                              '/': operator.truediv, '%': operator.mod}[op])
    if kind == 'call':
        name, expressions = args
        if name not in FUNCTION_ARITY or not FUNCTION_ARITY[name][0] <= len(expressions) <= FUNCTION_ARITY[name][1]:
            raise RILError(f'Unknown function or wrong arity: {name}')
        values = [evaluate(x, snapshot) for x in expressions]
        if name == 'abs':
            return numeric(values[0], Decimal(0), lambda a, _: abs(a))
        if name in ('min', 'max'):
            return numeric(*values, min if name == 'min' else max)
        if name == 'clamp':
            x, lo, hi = values
            number(lo), number(hi)
            if lo > hi:
                raise RILError('clamp lower bound exceeds upper bound')
            return numeric(numeric(x, lo, max), hi, min)
        if name == 'len':
            if not isinstance(values[0], (tuple, dict, str)):
                raise RILError('len requires a collection or string')
            return Decimal(len(values[0]))
        if not isinstance(values[0], tuple):
            raise RILError(f'{name} requires a numerical tuple')
        a = tuple(number(x) for x in values[0])
        if name == 'sum':
            return sum(a, Decimal(0))
        if name == 'norm':
            return sum((x*x for x in a), Decimal(0)).sqrt()
        b = values[1]
        if not isinstance(b, tuple) or len(a) != len(b):
            raise RILError('dot requires tuples of equal length')
        return sum((x*number(y) for x, y in zip(a, b)), Decimal(0))
    raise RILError(f'Unknown expression {kind}')


@dataclass(frozen=True)
class EventSpec:
    """Positional argument templates; trailing optional arguments use template defaults."""
    arguments: tuple = ()
    optional: int = 0

    def validate(self, values):
        templates = normalize(self.arguments)
        if type(self.optional) is not int or not 0 <= self.optional <= len(templates):
            raise RILError('Invalid number of optional event arguments')
        if not len(templates)-self.optional <= len(values) <= len(templates):
            raise RILError('Event argument count mismatch')
        for old, new in zip(templates, values):
            shape(old, new)
        return values + deepcopy(templates[len(values):])


@dataclass
class Event:
    tick: int
    address: tuple
    arguments: tuple
    record_id: str
    tick_ns: int = 1_000_000

    @property
    def value(self):
        """Event payload, using the same accessor as parsed operations."""
        return self.arguments

    @property
    def time_ns(self):
        return self.tick * self.tick_ns

    @property
    def time_ms(self):
        return Decimal(self.time_ns) / Decimal(1_000_000)


@dataclass
class Writer:
    task: object
    mode: str
    start: int
    end: int
    points: tuple
    curve: str


@dataclass
class Handle:
    id: str
    serial: int
    source: str
    label: str | None
    task: object = None
    status: str = 'running'
    error: str | None = None
    superseded_writes: int = 0


_task_ids = count()


@dataclass
class Task:
    node: Node
    root: Handle
    uid: int = field(default_factory=lambda: next(_task_ids))
    started: bool = False
    done: bool = False
    start: int = 0
    deadline: int = 0
    index: int = 0
    children: list = field(default_factory=list)

    def child(self, node):
        task = Task(node, self.root)
        self.children.append(task)
        return task

    def cancel(self, machine):
        for child in self.children:
            child.cancel(machine)
        for path, writer in list(machine.writers.items()):
            if writer.task is self:
                machine.release(path)
        self.done = True

    def tick(self, machine, snapshot, intents):
        if self.done:
            return False
        kind, args, now = self.node.kind, self.node.args, machine.now
        fresh = not self.started
        if fresh:
            self.started, self.start = True, now
        if kind in ('write', 'event', 'stop', 'cancel'):
            if fresh:
                intents.extend(machine.prepare(self, snapshot))
                self.deadline = now + (args[3] or 0) if kind == 'write' else now
                if self.deadline == now:
                    self.done = True
                return True
            if now >= self.deadline:
                self.done = True
                return True
            return False
        if kind == 'noop':
            self.done = True
            return True
        if kind == 'wait':
            self.done = now >= self.start + args[0]
            return fresh or self.done
        if kind == 'parallel':
            if fresh:
                for node in args:
                    self.child(node)
            progress = fresh
            for child in self.children:
                progress = child.tick(machine, snapshot, intents) or progress
            self.done = all(child.done for child in self.children)
            return progress
        if kind == 'sequence':
            if fresh:
                self.child(args[0])
            progress = self.children[-1].tick(machine, snapshot, intents)
            if self.children[-1].done:
                self.index += 1
                if self.index == len(args):
                    self.done = True
                else:
                    self.child(args[self.index])
                return True
            return fresh or progress
        if kind == 'delay':
            if now < self.start + args[0]:
                return fresh
            if not self.children:
                self.child(args[1])
            progress = self.children[0].tick(machine, snapshot, intents)
            self.done = self.children[0].done
            return fresh or progress
        if kind == 'if':
            if fresh:
                self.child(args[1] if boolean(evaluate(args[0], snapshot)) else args[2])
            progress = self.children[0].tick(machine, snapshot, intents)
            self.done = self.children[0].done
            return fresh or progress
        if kind == 'when':
            predicate, limit, body = args
            if not self.children:
                if boolean(evaluate(predicate, snapshot)):
                    self.child(body)
                elif now >= self.start + limit:
                    raise RILError('when timed out')
                else:
                    return fresh
            progress = self.children[0].tick(machine, snapshot, intents)
            self.done = self.children[0].done
            return fresh or progress
        if kind == 'until':
            predicate, limit, body = args
            if boolean(evaluate(predicate, snapshot)) or now >= self.start + limit:
                self.cancel(machine)
                return True
            if fresh:
                self.child(body)
            progress = self.children[0].tick(machine, snapshot, intents)
            self.done = self.children[0].done
            return fresh or progress
        if kind == 'every':
            period, limit, body = args
            if now >= self.start + limit:
                self.cancel(machine)
                return True
            progress = fresh
            if now >= self.start + self.index * period:
                self.child(body)
                self.index += 1
                progress = True
            for child in self.children:
                progress = child.tick(machine, snapshot, intents) or progress
            return progress
        raise RILError(f'Unknown task {kind}')


class Runtime:
    """Virtual ticks, typed address tree, declared event endpoints and inputs.

    Calls never perform device I/O. Inspect state/events or implement a separate adapter.
    """
    def __init__(self, state, *, events=(), inputs=(), bounds=None, max_microsteps=10000, tick_ns=1_000_000):
        if type(tick_ns) is not int or tick_ns <= 0:
            raise RILError('tick_ns must be a positive integer')
        self.tick_ns = tick_ns
        self.state = normalize(state)
        if not isinstance(self.state, dict) or not self.state:
            raise RILError('State must be a nonempty record')
        self.base = deepcopy(leaves(self.state))
        self.now = 0
        self.events = []
        self.event_tree = {}
        self.event_specs = {}
        self.aliases = {}
        self.handles = {}
        self.labels = {}
        self.writers = {}
        self.owners = {}
        self.trace = []
        self.serial = 0
        self.max_microsteps = max_microsteps
        self.readonly = set()
        self.bounds = {}
        for name in events:
            path = parse_path(name).parts
            if any(isinstance(x, Select) for x in path):
                raise RILError('Event declarations require concrete paths')
            branch = self.event_tree
            for part in path[:-1]:
                if part in branch and not isinstance(branch[part], dict):
                    raise RILError('Event declarations cannot contain another event')
                branch = branch.setdefault(part, {})
            if path[-1] in branch:
                raise RILError('Duplicate or overlapping event declaration')
            branch[path[-1]] = True
            if isinstance(events, dict) and events[name] is not None:
                spec = events[name]
                if not isinstance(spec, EventSpec):
                    spec = EventSpec(tuple(spec))
                spec.validate(normalize(spec.arguments))
                self.event_specs[path] = spec
        for source in inputs:
            for path in resolve(parse_path(source), self.state):
                self.readonly.update(leaves(get(self.state, path), path))
        for source, pair in (bounds or {}).items():
            lo, hi = map(normalize, pair)
            number(lo), number(hi)
            if lo > hi:
                raise RILError('Invalid bounds')
            for path in resolve(parse_path(source), self.state):
                for leaf in leaves(get(self.state, path), path):
                    self.bounds[leaf] = (lo, hi)
                    self.check(leaf, get(self.state, leaf))

    def expanded(self, path, prefix=()):
        parts = prefix + path.parts
        if parts[0] in self.aliases:
            parts = self.aliases[parts[0]].parts + parts[1:]
        return Path(parts)

    def expression(self, expr):
        if expr.kind == 'ref':
            path = self.expanded(expr.args[0])
            resolve(path, self.state)
            return Expr('ref', (path,))
        if expr.kind in ('tuple',):
            return Expr(expr.kind, tuple(self.expression(x) for x in expr.args))
        if expr.kind == 'record':
            return Expr('record', tuple((k, self.expression(v)) for k, v in expr.args))
        if expr.kind in ('unary', 'binary'):
            return Expr(expr.kind, (expr.args[0], *(self.expression(x) for x in expr.args[1:])))
        if expr.kind == 'call':
            name, args = expr.args
            if name not in FUNCTION_ARITY or not FUNCTION_ARITY[name][0] <= len(args) <= FUNCTION_ARITY[name][1]:
                raise RILError(f'Unknown function or wrong arity: {name}')
            return Expr('call', (name, tuple(self.expression(x) for x in args)))
        return expr

    def compile(self, node, prefix=()):
        kind, args = node.kind, node.args
        if kind == 'scope':
            return self.compile(args[1], self.expanded(args[0], prefix).parts)
        if kind in ('parallel', 'sequence'):
            return Node(kind, tuple(self.compile(x, prefix) for x in args))
        if kind in ('write', 'stop', 'event'):
            path = self.expanded(args[0], prefix)
            targets = resolve(path, self.event_tree if kind == 'event' else self.state)
            if kind == 'event':
                if any(get(self.event_tree, p) is not True for p in targets):
                    raise RILError('Event path must select declared endpoints')
                return Node(kind, (path, tuple(self.expression(x) for x in args[1])))
            for target in targets:
                if (kind != 'write' or args[1] != ':=') and set(leaves(get(self.state, target), target)) & self.readonly:
                    raise RILError(f'Read-only target {path_text(target)}')
            if kind == 'stop':
                return Node(kind, (path,))
            _, op, value, duration, points, curve = args
            return Node(kind, (path, op, self.expression(value) if value is not None else None,
                               duration, tuple((self.expression(v), t) for v, t in points), curve))
        if kind == 'if':
            return Node(kind, (self.expression(args[0]), self.compile(args[1], prefix), self.compile(args[2], prefix)))
        if kind in ('when', 'until'):
            return Node(kind, (self.expression(args[0]), args[1], self.compile(args[2], prefix)))
        if kind in ('delay', 'every'):
            return Node(kind, (*args[:-1], self.compile(args[-1], prefix)))
        return node

    def check(self, path, value):
        if path in self.bounds:
            lo, hi = self.bounds[path]
            if not lo <= number(value) <= hi:
                raise RILError(f'Out of bounds: {path_text(path)}')

    def prepare(self, task, snapshot):
        kind, args = task.node.kind, task.node.args
        if kind == 'cancel':
            return [('cancel', task, args[0])]
        path = args[0]
        if kind == 'event':
            values = tuple(evaluate(x, snapshot) for x in args[1])
            return [('event', task, target, self.event_specs[target].validate(values)
                     if target in self.event_specs else values) for target in resolve(path, self.event_tree)]
        targets = resolve(path, snapshot)
        if kind == 'stop':
            return [('stop', task, leaf) for target in targets for leaf in leaves(get(snapshot, target), target)]
        _, op, expression, duration, waypoint_exprs, curve = args
        value = evaluate(expression, snapshot) if expression is not None else None
        waypoints = [(evaluate(v, snapshot), t) for v, t in waypoint_exprs]
        if op == '#=' and (not isinstance(value, tuple) or len(value) != len(targets)):
            raise RILError('Zip assignment requires one tuple item per selected target')
        intents = []
        for i, target in enumerate(targets):
            old = get(snapshot, target)
            chosen = value[i] if op == '#=' else value
            if op in ('+=', '-=', '*='):
                chosen = numeric(old, chosen, {'+=': operator.add, '-=': operator.sub, '*=': operator.mul}[op])
            if op == ':=':
                merged = patched(old, chosen)
                changed_paths = set(patch_leaves(chosen, target))
                # Empty record patches do nothing; only mentioned terminal fields are changed.
                values = {p: v for p, v in leaves(merged, target).items()
                          if any(p[:len(q)] == q for q in changed_paths) }
            elif op == '~':
                samples = waypoints or [(chosen, duration)]
                for sample, _ in samples:
                    shape(old, sample)
                old_leaves = leaves(old, target)
                sample_leaves = [(leaves(v, target), t) for v, t in samples]
                for leaf, initial in old_leaves.items():
                    number(initial)
                    points = [(Decimal(0), initial)]
                    for sample, time in sample_leaves:
                        final = number(sample[leaf])
                        self.check(leaf, final)
                        points.append((Decimal(time), final))
                    intents.append(('write', task, leaf, initial, duration, tuple(points), curve, 'ramp'))
                continue
            else:
                shape(old, chosen)
                values = leaves(chosen, target)
            for leaf, final in values.items():
                if leaf in self.readonly:
                    raise RILError(f'Read-only target {path_text(leaf)}')
                shape(get(snapshot, leaf), final)
                self.check(leaf, final)
                intents.append(('write', task, leaf, final, duration, (), curve, 'hold'))
        return intents

    def release(self, path):
        writer = self.writers.pop(path, None)
        if writer is not None:
            if writer.mode == 'ramp':
                self.base[path] = deepcopy(get(self.state, path))
            self.state = put(self.state, path, deepcopy(self.base[path]))

    def cancel(self, handle):
        if isinstance(handle, str):
            handle = self.handles[handle]
        if handle.status == 'running':
            handle.task.cancel(self)
            handle.status = 'cancelled'
            self.trace.append((self.now, handle.id, 'cancelled'))

    def fail(self, root, error):
        root.task.cancel(self)
        root.status, root.error = 'failed', str(error)
        self.trace.append((self.now, root.id, 'failed', root.error))

    def commit(self, root, intents):
        affected = [item[2] for item in intents if item[0] in ('write', 'stop')]
        if len(set(affected)) != len(affected):
            raise RILError('Concurrent writes overlap; order them with >')
        # Validation of every intent precedes this function; state changes precede events.
        for kind, task, label in (x for x in intents if x[0] == 'cancel'):
            handle = self.labels.get(label)
            if handle:
                self.cancel(handle)
        if root.status != 'running':
            return
        for item in intents:
            kind, task = item[:2]
            if kind not in ('write', 'stop'):
                continue
            path = item[2]
            if self.owners.get(path, -1) > root.serial:
                root.superseded_writes += 1
                self.trace.append((self.now, root.id, 'superseded', path))
                continue
            self.owners[path] = root.serial
            self.release(path)
            if kind == 'stop':
                continue
            _, _, _, value, duration, points, curve, mode = item
            self.state = put(self.state, path, deepcopy(value))
            if duration:
                self.writers[path] = Writer(task, mode, self.now, self.now + duration, points, curve)
            else:
                self.base[path] = deepcopy(value)
        for item in intents:
            if item[0] == 'event':
                _, task, path, arguments = item
                self.events.append(Event(self.now, path, deepcopy(arguments), root.id, self.tick_ns))

    def sample(self):
        for path, writer in list(self.writers.items()):
            if self.writers.get(path) is not writer:
                continue
            try:
                if writer.mode == 'ramp':
                    elapsed = Decimal(self.now - writer.start)
                    points = writer.points
                    for (t0, v0), (t1, v1) in zip(points, points[1:]):
                        if elapsed <= t1:
                            u = (elapsed - t0) / (t1 - t0)
                            if writer.curve == 'smooth':
                                u = u*u*(3-2*u)
                            value = v1 if elapsed == t1 else (1-u)*v0 + u*v1
                            break
                    else:
                        value = points[-1][1]
                    self.state = put(self.state, path, value)
                if self.now >= writer.end:
                    self.release(path)
            except ArithmeticError as error:
                self.fail(writer.task.root, error)

    def drain(self):
        for _ in range(self.max_microsteps):
            progress = False
            snapshot = deepcopy(self.state)
            prepared = []
            for root in self.handles.values():
                if root.status != 'running':
                    continue
                intents = []
                try:
                    changed = root.task.tick(self, snapshot, intents)
                    affected = [x[2] for x in intents if x[0] in ('write', 'stop')]
                    if len(set(affected)) != len(affected):
                        raise RILError('Concurrent writes overlap; order them with >')
                    prepared.append((root, intents))
                    progress = changed or progress
                except (RILError, ArithmeticError, TypeError) as error:
                    self.fail(root, error)
                    progress = True
            for root, intents in prepared:
                if root.status == 'running':
                    self.commit(root, intents)
                    if root.task.done:
                        root.status = 'done'
                        self.trace.append((self.now, root.id, 'done'))
            if not progress:
                return
        for root in self.handles.values():
            if root.status == 'running':
                self.fail(root, 'Microstep limit exceeded')
        raise RILError('Microstep limit exceeded')

    def submit(self, source, *, record_id=None):
        """Admit one complete packet. Stable transport IDs deduplicate even events."""
        if record_id is not None and record_id in self.handles:
            previous = self.handles[record_id]
            if previous.source != source:
                raise RILError('Record ID reused with different source')
            return previous
        record = parse_record(source)
        if record.body.kind == 'alias':
            name, target = record.body.args
            if name in self.aliases or name in self.state or name in self.event_tree:
                raise RILError('Alias names cannot be redefined or shadow roots')
            target = self.expanded(target)
            if any(isinstance(p, Select) for p in target.parts):
                raise RILError('Aliases name concrete addresses; select at the use site')
            try:
                resolve(target, self.state)
            except RILError:
                resolve(target, self.event_tree)
            self.aliases[name] = target
            body = Node('noop')
        else:
            body = self.compile(record.body)
        self.serial += 1
        rid = record_id if record_id is not None else f'auto:{self.serial}'
        while rid in self.handles:
            self.serial += 1
            rid = f'auto:{self.serial}'
        handle = Handle(rid, self.serial, source, record.label)
        handle.task = Task(body, handle)
        if record.label in self.labels:
            self.cancel(self.labels[record.label])
        self.handles[rid] = handle
        if record.label:
            self.labels[record.label] = handle
        self.trace.append((self.now, rid, 'accepted'))
        with localcontext(ARITHMETIC_CONTEXT):
            self.drain()
        if handle.status == 'failed':
            raise RILError(handle.error)
        return handle

    def submit_frame(self, source, *, record_id=None):
        """Validate an explicitly bounded frame before admitting its program."""
        from .framing import frame_body
        return self.submit(frame_body(source), record_id=record_id)

    def advance(self, ticks):
        if type(ticks) is not int or ticks < 0:
            raise RILError('advance requires nonnegative integer ticks')
        with localcontext(ARITHMETIC_CONTEXT):
            for _ in range(ticks):
                self.now += 1
                self.sample()
                self.drain()

    def observe(self, source, value):
        """Publish an input sample at the current logical time, then run ready work."""
        path = self.expanded(parse_path(source))
        targets = resolve(path, self.state)
        if len(targets) != 1 or any(isinstance(x, Select) for x in path.parts):
            raise RILError('observe requires one concrete address')
        target = targets[0]
        value = normalize(value)
        shape(get(self.state, target), value)
        changes = leaves(value, target)
        if not changes.keys() <= self.readonly:
            raise RILError('Only declared inputs may be observed')
        for leaf, item in changes.items():
            self.check(leaf, item)
        self.state = put(self.state, target, value)
        self.base.update(deepcopy(changes))
        with localcontext(ARITHMETIC_CONTEXT):
            self.drain()

    def value(self, source):
        return evaluate(Expr('ref', (self.expanded(parse_path(source)),)), self.state)

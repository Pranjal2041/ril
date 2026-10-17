"""RIL 1.2: device-independent body syntax and legacy newline framing."""
from dataclasses import dataclass
from decimal import Decimal
import json
import re

VERSION = '1.2'


class RILError(ValueError):
    pass


@dataclass(frozen=True)
class Symbol:
    name: str


@dataclass(frozen=True)
class Select:
    kind: str
    items: tuple = ()


@dataclass(frozen=True)
class Path:
    parts: tuple


@dataclass(frozen=True)
class Expr:
    kind: str
    args: tuple


@dataclass(frozen=True)
class Node:
    kind: str
    args: tuple = ()


@dataclass(frozen=True)
class Record:
    body: Node
    label: str | None = None


@dataclass(frozen=True)
class Frame:
    source: str
    record: Record | None = None
    error: str | None = None

    @property
    def program(self):
        """Python object view for a valid frame; None for a malformed frame."""
        from .objects import Program
        return Program(self.record) if self.record is not None else None


NUMBER = r'(?:(?:0|[1-9][0-9]*)(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?'
LEXER = re.compile(
    rf'(?P<SPACE>[ \t\r\n]+)|(?P<STRING>"(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{{4}}))*")'
    rf'|(?P<NUMBER>{NUMBER})|(?P<IDENT>[A-Za-z_][A-Za-z_0-9]*)'
    r'|(?P<OP>:=|#=|\+=|-=|\*=|>=|<=|==|!=|&&|\|\||[=~!^/?,;:@().\[\]{}<>|$+*%-])'
)


class Parser:
    def __init__(self, source):
        self.tokens = []
        offset = 0
        while offset < len(source):
            match = LEXER.match(source, offset)
            if not match:
                raise RILError(f'Invalid token at column {offset + 1}')
            if match.lastgroup != 'SPACE':
                self.tokens.append((match.lastgroup, match[0], offset + 1))
            offset = match.end()
        self.tokens.append(('EOF', '', len(source) + 1))
        self.i = 0

    def peek(self, n=0):
        return self.tokens[min(self.i + n, len(self.tokens) - 1)]

    def take(self, spelling=None, kind=None):
        token = self.peek()
        if (spelling is not None and token[1] != spelling) or (kind is not None and token[0] != kind):
            raise RILError(f'Expected {spelling or kind} at column {token[2]}, got {token[1]!r}')
        self.i += 1
        return token[1]

    def accept(self, spelling):
        if self.peek()[1] == spelling:
            self.take()
            return True
        return False

    def integer(self, positive=False):
        raw = self.take(kind='NUMBER')
        if not re.fullmatch(r'0|[1-9][0-9]*', raw) or (positive and raw == '0'):
            raise RILError('Expected positive integer ticks' if positive else 'Expected unsigned integer')
        return int(raw)

    def string(self):
        value = json.loads(self.take(kind='STRING'))
        if any(0xd800 <= ord(char) <= 0xdfff for char in value):
            raise RILError('Unpaired Unicode surrogate')
        return value

    def path(self):
        parts = [self.take(kind='IDENT')]
        while self.peek()[1] in ('.', '['):
            if self.accept('.'):
                parts.append(self.take(kind='IDENT'))
                continue
            self.take('[')
            if self.accept('*'):
                parts.append(Select('all'))
            elif self.peek()[0] == 'STRING':
                keys = [self.string()]
                while self.accept(','):
                    keys.append(self.string())
                parts.append(keys[0] if len(keys) == 1 else Select('keys', tuple(keys)))
            else:
                start = None if self.peek()[1] == ':' else self.integer()
                if self.accept(':'):
                    stop = None if self.peek()[1] in (':', ']') else self.integer()
                    step = self.integer(positive=True) if self.accept(':') else 1
                    parts.append(Select('slice', (start, stop, step)))
                else:
                    indices = [start]
                    while self.accept(','):
                        indices.append(self.integer())
                    parts.append(indices[0] if len(indices) == 1 else Select('indices', tuple(indices)))
            self.take(']')
        return Path(tuple(parts))

    def atom(self):
        kind, raw, _ = self.peek()
        if raw in ('+', '-', '!'):
            return Expr('unary', (self.take(), self.atom()))
        if kind == 'NUMBER':
            return Expr('literal', (Decimal(self.take()),))
        if kind == 'STRING':
            return Expr('literal', (self.string(),))
        if self.accept('$'):
            return Expr('ref', (self.path(),))
        if kind == 'IDENT':
            name = self.take()
            if self.accept('('):
                args = []
                if self.peek()[1] != ')':
                    args.append(self.expression())
                    while self.accept(','):
                        args.append(self.expression())
                self.take(')')
                return Expr('call', (name, tuple(args)))
            return Expr('literal', ({'on': True, 'off': False, 'nil': None}.get(name, Symbol(name)),))
        if self.accept('('):
            if self.accept(')'):
                return Expr('tuple', ())
            if self.accept(';'):
                self.take(')')
                return Expr('record', ())
            if self.peek()[0] in ('IDENT', 'STRING') and self.peek(1)[1] == '=':
                pairs = []
                while True:
                    key = self.string() if self.peek()[0] == 'STRING' else self.take(kind='IDENT')
                    if key in [k for k, _ in pairs]:
                        raise RILError(f'Duplicate record field {key}')
                    self.take('=')
                    pairs.append((key, self.expression()))
                    if not self.accept(';'):
                        break
                self.take(')')
                return Expr('record', tuple(pairs))
            first = self.expression()
            if not self.accept(','):
                self.take(')')
                return first
            items = [first]
            if self.peek()[1] != ')':
                items.append(self.expression())
                while self.accept(','):
                    items.append(self.expression())
            self.take(')')
            return Expr('tuple', tuple(items))
        raise RILError(f'Expected value at column {self.peek()[2]}')

    def expression(self, minimum=0):
        left = self.atom()
        precedence = {'||': 1, '&&': 2, '==': 3, '!=': 3, '<': 4, '<=': 4, '>': 4, '>=': 4,
                      '+': 5, '-': 5, '*': 6, '/': 6, '%': 6}
        while self.peek()[1] in precedence and precedence[self.peek()[1]] >= minimum:
            op = self.take()
            right = self.expression(precedence[op] + 1)
            left = Expr('binary', (op, left, right))
        return left

    def payload(self):
        items = [self.atom()]
        while self.accept(','):
            items.append(self.atom())
        return items[0] if len(items) == 1 else Expr('tuple', tuple(items))

    def condition(self):
        self.take('(')
        value = self.expression()
        self.take(')')
        return value

    def block(self):
        self.take('{')
        body = self.sequence()
        self.take('}')
        return body

    def primary(self):
        if self.peek()[1] == '{':
            return self.block()
        if self.accept('^'):
            return Node('cancel', (self.take(kind='IDENT'),))
        if self.accept('@'):
            return Node('delay', (self.integer(), self.block()))
        if self.accept('wait'):
            return Node('wait', (self.integer(),))
        if self.accept('if'):
            condition, yes = self.condition(), self.block()
            no = self.block() if self.accept('else') else Node('noop')
            return Node('if', (condition, yes, no))
        if self.peek()[1] in ('when', 'until'):
            kind = self.take()
            condition = self.condition()
            self.take('/')
            timeout = self.integer(positive=True)
            return Node(kind, (condition, timeout, self.block()))
        if self.accept('every'):
            period = self.integer(positive=True)
            self.take('/')
            return Node('every', (period, self.integer(positive=True), self.block()))
        path = self.path()
        if self.peek()[1] == '{':
            return Node('scope', (path, self.block()))
        op = self.take()
        if op == '^':
            return Node('stop', (path,))
        if op == '!':
            args = []
            if self.peek()[0] in ('STRING', 'NUMBER', 'IDENT') or self.peek()[1] in ('(', '$', '-', '+', '!'):
                args.append(self.atom())
                while self.accept(','):
                    args.append(self.atom())
            return Node('event', (path, tuple(args)))
        if op not in ('=', ':=', '#=', '+=', '-=', '*=', '~'):
            raise RILError(f'Unknown operation {op!r}')
        points = []
        if op == '~' and self.accept('['):
            while True:
                value = self.payload()
                self.take('@')
                at = self.integer(positive=True)
                if points and at <= points[-1][1]:
                    raise RILError('Waypoint times must increase strictly')
                points.append((value, at))
                if not self.accept(';'):
                    break
            self.take(']')
            value, duration = None, points[-1][1]
        else:
            value = self.payload()
            duration = self.integer(positive=True) if self.accept('/') else None
        curve = self.take(kind='IDENT') if op == '~' and self.accept(':') else 'linear'
        if curve not in ('linear', 'smooth'):
            raise RILError('Curve must be linear or smooth')
        if op == '~' and duration is None:
            raise RILError('A ramp requires a duration or timed waypoints')
        return Node('write', (path, op, value, duration, tuple(points), curve))

    def parallel(self):
        children = [self.primary()]
        while self.accept('|'):
            children.append(self.primary())
        return children[0] if len(children) == 1 else Node('parallel', tuple(children))

    def sequence(self):
        children = [self.parallel()]
        while self.accept('>'):
            children.append(self.parallel())
        return children[0] if len(children) == 1 else Node('sequence', tuple(children))

    def record(self):
        label = None
        if self.accept('let'):
            name = self.take(kind='IDENT')
            self.take('=')
            body = Node('alias', (name, self.path()))
        else:
            if self.peek()[0] == 'IDENT' and self.peek(1)[1] == ':':
                label = self.take()
                self.take(':')
            body = self.sequence()
        self.take(kind='EOF')
        return Record(body, label)


def parse_record(source):
    """Parse one program body; whitespace may wrap it across lines."""
    try:
        return Parser(source).record()
    except RILError:
        raise
    except (RecursionError, ArithmeticError, ValueError) as error:
        raise RILError(str(error)) from error


class LineStreamParser:
    """Transport calls feed with decoded text; EOF never commits an unfinished line."""
    def __init__(self, max_chars=65536):
        self.pending = ''
        self.max_chars = max_chars
        self.discarding = False

    def feed(self, chunk):
        frames = []
        for char in chunk:
            if char == '\n':
                if not self.discarding:
                    line = self.pending.removesuffix('\r')
                    if line.strip(' \t'):
                        try:
                            frames.append(Frame(line, record=parse_record(line)))
                        except RILError as error:
                            frames.append(Frame(line, error=str(error)))
                self.pending, self.discarding = '', False
            elif not self.discarding:
                self.pending += char
                if len(self.pending) > self.max_chars:
                    frames.append(Frame('', error='Packet exceeds character limit; discarded through newline'))
                    self.pending, self.discarding = '', True
        return frames

    def finish(self):
        if self.pending or self.discarding:
            raise RILError('Unterminated packet: EOF does not commit it')

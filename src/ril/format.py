"""Canonical textual encoder for the public RIL AST (never uses Python eval)."""
from decimal import Decimal
import json
from .syntax import Select, Symbol


def quote(value):
    return json.dumps(value, ensure_ascii=False)


def path_source(path):
    output = ''
    for i, part in enumerate(path.parts):
        if isinstance(part, str):
            if i == 0:
                output += part
            elif part.isascii() and part.isidentifier():
                output += '.' + part
            else:
                output += '[' + quote(part) + ']'
        elif isinstance(part, int):
            output += f'[{part}]'
        elif part.kind == 'all':
            output += '[*]'
        elif part.kind == 'slice':
            start, end, step = part.items
            output += '[' + (str(start) if start is not None else '') + ':' + (str(end) if end is not None else '')
            output += (':' + str(step) if step != 1 else '') + ']'
        else:
            output += '[' + ','.join(quote(x) if isinstance(x, str) else str(x) for x in part.items) + ']'
    return output


def expression_source(expr):
    kind, args = expr.kind, expr.args
    if kind == 'literal':
        value = args[0]
        if value is None:
            return 'nil'
        if type(value) is bool:
            return 'on' if value else 'off'
        if isinstance(value, Symbol):
            return value.name
        return str(value) if isinstance(value, Decimal) else quote(value)
    if kind == 'ref':
        return '$' + path_source(args[0])
    if kind == 'tuple':
        return '(' + ','.join(expression_source(x) for x in args) + (',' if len(args) == 1 else '') + ')'
    if kind == 'record':
        if not args:
            return '(;)'
        return '(' + ';'.join((k if k.isascii() and k.isidentifier() else quote(k)) + '=' + expression_source(v)
                              for k, v in args) + ')'
    if kind == 'unary':
        return '(' + args[0] + expression_source(args[1]) + ')'
    if kind == 'binary':
        return '(' + expression_source(args[1]) + args[0] + expression_source(args[2]) + ')'
    if kind == 'call':
        return args[0] + '(' + ','.join(expression_source(x) for x in args[1]) + ')'
    raise ValueError(kind)


def node_source(node):
    kind, args = node.kind, node.args
    if kind in ('parallel', 'sequence'):
        parts = [node_source(x) for x in args]
        if kind == 'parallel':
            parts = ['{' + source + '}' if child.kind in ('sequence', 'parallel') else source for child, source in zip(args, parts)]
        else:
            parts = ['{' + source + '}' if child.kind == 'sequence' else source for child, source in zip(args, parts)]
        return (' | ' if kind == 'parallel' else ' > ').join(parts)
    if kind == 'alias':
        return 'let ' + args[0] + '=' + path_source(args[1])
    if kind == 'write':
        path, op, value, duration, points, curve = args
        text = path_source(path) + op
        if points:
            text += '[' + ';'.join(expression_source(v) + '@' + str(t) for v, t in points) + ']'
        else:
            text += expression_source(value)
            if duration is not None:
                text += '/' + str(duration)
        if op == '~' and curve != 'linear':
            text += ':' + curve
        return text
    if kind == 'event':
        return path_source(args[0]) + '!' + ','.join(expression_source(x) for x in args[1])
    if kind == 'stop':
        return path_source(args[0]) + '^'
    if kind == 'cancel':
        return '^' + args[0]
    if kind == 'scope':
        return path_source(args[0]) + '{' + node_source(args[1]) + '}'
    if kind in ('wait', 'noop'):
        return 'wait ' + (str(args[0]) if args else '0')
    if kind == 'delay':
        return '@' + str(args[0]) + '{' + node_source(args[1]) + '}'
    if kind == 'every':
        return f'every {args[0]}/{args[1]}' + '{' + node_source(args[2]) + '}'
    if kind in ('when', 'until'):
        return kind + '(' + expression_source(args[0]) + ')/' + str(args[1]) + '{' + node_source(args[2]) + '}'
    if kind == 'if':
        text = 'if(' + expression_source(args[0]) + '){' + node_source(args[1]) + '}'
        return text + ('else{' + node_source(args[2]) + '}' if args[2].kind != 'noop' else '')
    raise ValueError(kind)


def format_record(record):
    # Program keeps its lossless low-level representation explicitly available.
    record = getattr(record, 'ast', record)
    return (record.label + ':' if record.label else '') + node_source(record.body)

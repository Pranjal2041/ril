"""Small offline parser/formatter CLI. No execution or device I/O."""
import argparse
from pathlib import Path
import sys

from .api import extract, grammar, parse
from .framing import format_frame
from .syntax import RILError


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=('check', 'format', 'grammar'))
    parser.add_argument('file', nargs='?', help='UTF-8 input file; stdin if omitted')
    parser.add_argument('--body', action='store_true', help='Read one bare program instead of mixed framed text')
    args = parser.parse_intermixed_args(argv)
    if args.command == 'grammar':
        print(grammar(), end='')
        return 0
    try:
        text = Path(args.file).read_text(encoding='utf-8') if args.file else sys.stdin.read()
        records = [parse(text)] if args.body else extract(text)
        if not records:
            raise RILError('No RIL frames found; use --body for a bare program')
        if args.command == 'check':
            print(f'{len(records)} valid program(s); syntax only, no execution')
        else:
            for record in records:
                print(format_frame(record))
        return 0
    except (RILError, OSError, UnicodeError) as error:
        print(f'ril: {error}', file=sys.stderr)
        return 1

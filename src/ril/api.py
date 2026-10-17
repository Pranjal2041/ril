"""Convenience APIs; parsing never executes a program or performs device I/O."""
import codecs
from importlib.resources import files

from .framing import StreamParser, parse_frame
from .syntax import Frame, RILError, Record, parse_record
from .objects import Program


def grammar() -> str:
    """Return the packaged RIL 1.2 EBNF. Semantic constraints are in the spec."""
    return files('ril').joinpath('grammar.ebnf').read_text(encoding='utf-8')


def parse_ast(source: str) -> Record:
    """Parse one bare program or one frame into the low-level immutable AST."""
    return parse_frame(source) if source.lstrip().startswith('«') else parse_record(source)


def parse(source: str) -> Program:
    """Parse one program into Python objects: parse('s=3/20').s.duration == 20."""
    return Program(parse_ast(source))


def scan(text: str, *, max_chars: int = 65536) -> list[Frame]:
    """Extract frames, retaining per-frame errors. An unfinished tail raises.

    Use StreamParser directly when completed frames must remain available even
    if a later finish() reports a truncated tail.
    """
    parser = StreamParser(max_chars=max_chars)
    frames = parser.feed(text)
    parser.finish()
    return frames


def extract_ast(text: str, *, max_chars: int = 65536) -> list[Record]:
    """Extract all framed programs from mixed text; reject any malformed frame.

    The entire string is checked before returning anything. No frames yields
    an empty list. Bare commands in prose are never inferred or executed.
    """
    records = []
    for index, frame in enumerate(scan(text, max_chars=max_chars)):
        if frame.error or frame.record is None:
            raise RILError(f'Frame {index}: {frame.error or "missing record"}')
        records.append(frame.record)
    return records


def extract(text: str, *, max_chars: int = 65536) -> list[Program]:
    """Extract Python Program objects from mixed prose and framed statements."""
    return [Program(record) for record in extract_ast(text, max_chars=max_chars)]


class ByteStreamParser:
    """Strict incremental UTF-8 decoder plus the ordinary frame parser.

    feed() returns diagnostic Frame objects, just like StreamParser. UTF-8
    errors and truncated tails raise RILError. Do not mix str and bytes chunks.
    """
    def __init__(self, max_chars: int = 65536):
        self.parser = StreamParser(max_chars=max_chars)
        self.decoder = codecs.getincrementaldecoder('utf-8')('strict')

    def feed(self, chunk: bytes) -> list[Frame]:
        if not isinstance(chunk, bytes):
            raise TypeError('ByteStreamParser.feed requires bytes')
        try:
            text = self.decoder.decode(chunk)
        except UnicodeDecodeError as error:
            raise RILError(f'Invalid UTF-8: {error}') from error
        return self.parser.feed(text)

    def finish(self) -> None:
        try:
            tail = self.decoder.decode(b'', final=True)
        except UnicodeDecodeError as error:
            raise RILError(f'Incomplete UTF-8: {error}') from error
        if tail:
            self.parser.feed(tail)
        self.parser.finish()

"""RIL 1.2 anonymous «program» framing for incrementally decoded model output.

Only a completed, syntactically valid frame emits an executable record. Bracket
nesting and quoted strings are tracked, so arrays and delimiter-like payloads
cannot accidentally close a frame. No device I/O occurs in this module.
"""
from .syntax import Frame, RILError, parse_record
from .format import format_record

START = '«'
END = '»'


def frame_body(source):
    """Strip one outer frame. The caller must parse/validate the returned body."""
    source = source.strip()
    if not source.startswith(START) or not source.endswith(END):
        raise RILError('Expected one complete «program» frame')
    return source[len(START):-len(END)]


def parse_frame(source):
    """Parse exactly one frame, allowing only whitespace outside its delimiters."""
    return parse_record(frame_body(source))


def format_frame(record_or_source):
    """Encode a complete frame; preserve supplied source formatting and semantics.

    Escape delimiter spellings in strings so a transport using a textual stop
    sequence cannot truncate a string at a literal closing delimiter.
    """
    if isinstance(record_or_source, str):
        parse_record(record_or_source)
        body = record_or_source
    else:
        body = format_record(record_or_source)
    # These substitutions occur only inside quoted strings in valid RIL syntax.
    # Ordinary body syntax is unchanged.
    result, quoted, escaped = [], False, False
    i = 0
    while i < len(body):
        char = body[i]
        if quoted:
            if not escaped and body.startswith(START, i):
                result.append(r'\u00ab')
                i += len(START)
                continue
            if not escaped and body.startswith(END, i):
                result.append(r'\u00bb')
                i += len(END)
                continue
            if escaped:
                escaped = False
            elif char == '\\':
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        result.append(char)
        i += 1
    return START + ''.join(result) + END


class StreamParser:
    """Extract complete RIL frames from a decoded text stream; ignore outer prose.

    The delimiters are distinct from all body operators and brackets.
    Strings and escaped quotes are respected. Input is decoded Unicode text.
    finish() rejects an open frame, including a quoted/truncated closing marker.
    """
    def __init__(self, max_chars=65536):
        if type(max_chars) is not int or max_chars <= 0:
            raise RILError('max_chars must be a positive integer')
        self.max_chars = max_chars
        self.pending = ''
        self.active = False
        self.body = []
        self.size = 0
        self.quoted = False
        self.escaped = False
        self.stack = []
        self.nested = 0
        self.error = None

    def _start(self):
        self.active = True
        self.body = []
        self.size = 0
        self.quoted = self.escaped = False
        self.stack = []
        self.nested = 0
        self.error = None

    def _append(self, char):
        self.size += len(char)
        if self.size > self.max_chars:
            self.error = self.error or 'RIL frame exceeds character limit'
            self.body = []
        elif self.error is None:
            self.body.append(char)

    def _end(self):
        source = ''.join(self.body)
        self.active = False
        self.body = []
        if self.error:
            return Frame(source, error=self.error)
        try:
            return Frame(source, record=parse_record(source))
        except RILError as error:
            return Frame(source, error=str(error))

    def feed(self, chunk):
        self.pending += chunk
        frames = []
        i = 0
        while i < len(self.pending):
            if not self.active:
                start = self.pending.find(START, i)
                if start < 0:
                    # Retain only the longest suffix that may begin a marker.
                    keep = next((n for n in range(min(len(START)-1, len(self.pending)-i), 0, -1)
                                 if self.pending.endswith(START[:n])), 0)
                    i = len(self.pending) - keep
                    break
                i = start + len(START)
                self._start()
                continue
            char = self.pending[i]
            if self.quoted:
                self._append(char)
                if self.escaped:
                    self.escaped = False
                elif char == '\\':
                    self.escaped = True
                elif char == '"':
                    self.quoted = False
                i += 1
                continue
            if char == '"':
                self.quoted = True
                self._append(char)
                i += 1
                continue
            remaining = len(self.pending)-i
            if (remaining < len(START) and START.startswith(self.pending[i:])) or \
               (remaining < len(END) and END.startswith(self.pending[i:])):
                # Defer partial markers until their next chunk.
                break
            if self.pending.startswith(START, i):
                # A nested frame is invalid. Consume its matching end before the
                # outer end, never recover an executable inner frame from it.
                self.error = self.error or 'Nested RIL frames are not permitted'
                self.nested += 1
                self._append(START)
                i += len(START)
                continue
            if self.pending.startswith(END, i):
                i += len(END)
                if self.nested:
                    self.nested -= 1
                    continue
                frames.append(self._end())
                continue
            if char in '([{':
                # Bound auxiliary memory even while discarding an invalid frame.
                if len(self.stack) < self.max_chars:
                    self.stack.append(char)
                else:
                    self.error = self.error or 'RIL nesting exceeds character limit'
            elif char in ')]}':
                expected = {')': '(', ']': '[', '}': '{'}[char]
                if self.stack and self.stack[-1] == expected:
                    self.stack.pop()
                else:
                    self.error = self.error or 'Mismatched body delimiter'
            self._append(char)
            i += 1
        self.pending = self.pending[i:]
        return frames

    def finish(self):
        if self.active:
            raise RILError('Unterminated RIL frame: EOF does not replace »' +
                           (f'; {self.error}' if self.error else ''))
        if self.pending:
            raise RILError('Incomplete RIL start delimiter at EOF')

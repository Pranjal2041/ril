"""Public API for RIL — Real-time Interaction Language, 1.2.

Pure parser plus deterministic in-memory reference executor; no device I/O.
"""
from .syntax import VERSION, Expr, Frame, Node, Parser, Path, Record, RILError, Select, LineStreamParser, Symbol, parse_record
from .runtime import Event, EventSpec, Handle, Runtime
from .format import format_record
from .framing import START, END, StreamParser, format_frame, parse_frame
from .api import ByteStreamParser, extract, grammar, parse, scan
from .interface import Interface, Rule, Session

__version__ = '0.1.0'
LANGUAGE_VERSION = VERSION

__all__ = ['VERSION', 'Expr', 'Frame', 'Node', 'Parser', 'Path', 'Record', 'RILError',
           'Select', 'StreamParser', 'Symbol', 'parse_record', 'Event', 'EventSpec', 'Handle', 'Runtime', 'format_record', 'LineStreamParser', 'START', 'END', 'format_frame', 'parse_frame',
           'ByteStreamParser', 'extract', 'grammar', 'parse', 'scan', 'Interface',
           'Rule', 'Session', '__version__', 'LANGUAGE_VERSION']

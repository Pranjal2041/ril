from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from ril import (ByteStreamParser, RILError, extract, format_frame, grammar,
                 parse, parse_record, scan)
from ril.cli import main


class ApiTests(unittest.TestCase):
    def test_bare_and_framed(self):
        self.assertEqual(parse('x=3 > y=4'), parse('«x=3 > y=4»'))
        with self.assertRaises(RILError):
            parse('«x=3» «y=4»')

    def test_extract_multiple_with_payload_markers(self):
        text = 'Action: First. «let s=xyz» Then «s=3» «text!"«quoted»"»'
        result = extract(text)
        self.assertEqual(len(result), 3)
        self.assertEqual(result[0].ast, parse_record('let s=xyz'))
        self.assertEqual(result[-1].ast, parse_record('text!"«quoted»"'))
        self.assertEqual(extract('Just prose: x=3.'), [])

    def test_errors_are_reported_not_dropped(self):
        frames = scan('«x=1» «x=» «x=2»')
        self.assertEqual(len(frames), 3)
        self.assertTrue(frames[1].error)
        with self.assertRaisesRegex(RILError, 'Frame 1'):
            extract('«x=1» «x=» «x=2»')
        with self.assertRaises(RILError):
            extract('«x=1» «x=2')
        with self.assertRaises(RILError):
            extract('«text!"long"»', max_chars=3)

    def test_utf8_every_split(self):
        text = 'Prose «text!"猫 😀 « »"» trailing «x=2»'
        data = text.encode()
        expected = scan(text)
        for cut in range(len(data)+1):
            parser = ByteStreamParser()
            actual = parser.feed(data[:cut]) + parser.feed(data[cut:])
            parser.finish()
            self.assertEqual(actual, expected)

    def test_utf8_errors(self):
        parser = ByteStreamParser()
        with self.assertRaises(RILError):
            parser.feed(b'\xff')
        parser = ByteStreamParser()
        parser.feed(b'\xc2')
        with self.assertRaises(RILError):
            parser.finish()

    def test_packaged_grammar(self):
        self.assertIn('frame', grammar())
        self.assertIn('packet', grammar())
        self.assertIn('"«"', grammar())

    def test_cli_validation_and_format(self):
        for command in ('check', 'format'):
            output = StringIO()
            with patch('sys.stdin', StringIO('Words «x=1»')), redirect_stdout(output):
                self.assertEqual(main([command]), 0)
            self.assertTrue(output.getvalue())
        with patch('sys.stdin', StringIO('«x=»')), redirect_stderr(StringIO()):
            self.assertEqual(main(['check']), 1)
        with patch('sys.stdin', StringIO('no frames')), redirect_stderr(StringIO()):
            self.assertEqual(main(['check']), 1)
        with patch('sys.stdin', StringIO('x=1 > y=2')), redirect_stdout(StringIO()):
            self.assertEqual(main(['check', '--body']), 0)

    def test_cli_option_between_command_and_filename(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'example.ril'
            path.write_text('x=1 > y=2', encoding='utf-8')
            with redirect_stdout(StringIO()):
                self.assertEqual(main(['check', '--body', str(path)]), 0)


if __name__ == '__main__':
    unittest.main()

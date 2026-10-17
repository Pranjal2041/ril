"""RIL 1.2 boundaries, strings, incremental decoding, and execution admission."""
from decimal import Decimal
import unittest
from ril import RILError, Runtime, StreamParser, format_frame, parse_frame, parse_record


class FramingTests(unittest.TestCase):
    def test_no_commit_before_end_or_on_newline(self):
        parser = StreamParser()
        self.assertEqual(parser.feed('Action: click.\n«p=128,128\n>click!left'), [])
        self.assertEqual(parser.feed(''), [])
        frames = parser.feed('»')
        self.assertEqual(len(frames), 1)
        self.assertIsNotNone(frames[0].record)
        parser.finish()

    def test_wiki_links_in_prose_are_not_frames(self):
        source='Action: Type * [[Deployment Procedures]] then [[Onboarding Checklist]].\n«text!"[[Deployment Procedures]]"»'
        parser=StreamParser()
        expected=parser.feed(source)
        parser.finish()
        self.assertEqual(len(expected),1)
        self.assertEqual(expected[0].record,parse_record('text!"[[Deployment Procedures]]"'))
        for cut in range(len(source)+1):
            parser=StreamParser()
            self.assertEqual(parser.feed(source[:cut])+parser.feed(source[cut:]),expected)
            parser.finish()

    def test_incremental_multiple_frames_and_prose(self):
        parser = StreamParser()
        self.assertEqual(parser.feed('Some prose: right=on\n'), [])
        first = parser.feed('«x=1» more prose «x=')
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0].record, parse_record('x=1'))
        second = parser.feed('2»')
        self.assertEqual(second[0].record, parse_record('x=2'))
        parser.finish()

    def test_all_chunk_boundaries_and_characterwise(self):
        source = 'Action: mixed.\r\n«p=1,2 > text!"猫 » « \\\" 😀"»«x=$a[0]»«p~[$b[1]@20;$b[2]@40]»\n'
        expected = StreamParser().feed(source)
        self.assertEqual(len(expected), 3)
        self.assertTrue(all(f.record for f in expected), expected)
        for cut in range(len(source)+1):
            parser = StreamParser()
            self.assertEqual(parser.feed(source[:cut])+parser.feed(source[cut:]), expected)
            parser.finish()
        parser=StreamParser()
        result=[frame for char in source for frame in parser.feed(char)]
        self.assertEqual(result, expected)
        parser.finish()

    def test_selectors_trajectories_and_quotes_do_not_close_frame(self):
        cases = ['x=$a[0]', 'x=$a[0][1]', 'x=$a[*]', 'p~[$a[0]@100]',
                 'text!"»"', 'text!"«"', 'text!"quote: \\\" » and slash: \\\\"',
                 'x=("«"="»";a=(1,2))']
        for source in cases:
            with self.subTest(source=source):
                parser=StreamParser()
                frames=parser.feed('«'+source+'»')
                parser.finish()
                self.assertEqual(len(frames),1)
                self.assertEqual(frames[0].record,parse_record(source))

    def test_canonical_payload_escaping(self):
        source='text!"literal » and « and \\\\"'
        framed=format_frame(source)
        self.assertIn(r'\u00bb',framed)
        self.assertIn(r'\u00ab',framed)
        self.assertEqual(framed.count('«'),1)
        self.assertEqual(framed.count('»'),1)
        self.assertEqual(parse_frame(framed),parse_record(source))
        self.assertEqual(parse_frame(format_frame(parse_record(source))),parse_record(source))

    def test_delimiter_runs_escape_without_changing_payload(self):
        import json
        for n in range(2,12):
            source='text!'+json.dumps('«'*n+'»'*n,ensure_ascii=False)
            framed=format_frame(source)
            self.assertEqual(framed.count('«'),1)
            self.assertEqual(framed.count('»'),1)
            self.assertEqual(parse_frame(framed),parse_record(source))

    def test_truncation_and_partial_end_cannot_execute(self):
        for source in ['«x=1', '«x=1]', '«x=$a[0]', '«text!"unterminated»', '«x=1\n']:
            with self.subTest(source=source):
                parser=StreamParser()
                self.assertEqual(parser.feed(source),[])
                with self.assertRaises(RILError):
                    parser.finish()
        with self.assertRaises(RILError):
            parse_frame('«x=1]')

    def test_invalid_frame_is_not_salvaged(self):
        parser=StreamParser()
        failed, valid = parser.feed('«x=1 > broken=»«x=2»')
        self.assertIsNone(failed.record)
        self.assertTrue(failed.error)
        self.assertEqual(valid.record,parse_record('x=2'))
        parser.finish()

    def test_nested_frames_rejected_without_executing_inner(self):
        parser=StreamParser()
        failed, valid=parser.feed('«x=1 «x=2» »«x=3»')
        self.assertIsNone(failed.record)
        self.assertIn('Nested',failed.error)
        self.assertEqual(valid.record,parse_record('x=3'))
        parser.finish()

    def test_size_limit_discards_entire_frame_then_recovers(self):
        parser=StreamParser(max_chars=8)
        self.assertEqual(parser.feed('«text!"long » payload"'),[])
        failed, valid=parser.feed('»«x=1»')
        self.assertIsNone(failed.record)
        self.assertIn('limit',failed.error)
        self.assertEqual(valid.record,parse_record('x=1'))
        parser.finish()
        self.assertEqual(parser.body,[])

    def test_strict_single_frame_parser(self):
        for source in ['x=1','«x=1» trailing','prefix «x=1»','«x=1»«x=2»',
                       '«»','«x=(1,2»','«x=1\ny=2»','«x=1» prose »']:
            with self.subTest(source=source),self.assertRaises(RILError):
                parse_frame(source)
        self.assertEqual(parse_frame(' \n«x=1»\n '),parse_record('x=1'))
        self.assertEqual(parse_frame('«\n x=1\n > y=2\n»'),parse_record('x=1>y=2'))

    def test_malformed_body_delimiters(self):
        parser=StreamParser()
        frames=parser.feed('«x=(1,2»«x=1}»')
        self.assertEqual(len(frames),2)
        self.assertTrue(all(f.error and not f.record for f in frames))
        parser.finish()

    def test_runtime_accepts_only_completed_framed_program(self):
        r=Runtime({'x':0},events=['click'])
        for source in ['«x=1 > click!','«x=1 > broken=»']:
            with self.assertRaises(RILError):
                r.submit_frame(source)
            self.assertEqual(r.value('x'),Decimal(0))
            self.assertFalse(r.events)
        h=r.submit_frame('«x=1 > click!»',record_id='turn:1')
        self.assertEqual(r.value('x'),Decimal(1))
        self.assertEqual(len(r.events),1)
        self.assertIs(r.submit_frame('«x=1 > click!»',record_id='turn:1'),h)
        self.assertEqual(len(r.events),1)

    def test_all_existing_examples_roundtrip_as_frames(self):
        from examples.reference import EXAMPLES
        for example in EXAMPLES:
            for method,*args in example.steps:
                if method!='submit':
                    continue
                framed=format_frame(args[0])
                self.assertEqual(parse_frame(framed),parse_record(args[0]))
                parser=StreamParser()
                frames=parser.feed(framed)
                parser.finish()
                self.assertEqual(len(frames),1)
                self.assertEqual(frames[0].record,parse_record(args[0]))

    def test_existing_examples_execute_through_frames(self):
        from dataclasses import replace
        from examples.reference import EXAMPLES, run
        for example in EXAMPLES:
            steps=[('submit_frame',format_frame(args[0])) if method=='submit' else (method,*args)
                   for method,*args in example.steps]
            with self.subTest(example=example.name):
                run(replace(example,steps=steps))

    def test_body_operators_and_brackets_are_distinct_from_boundaries(self):
        for body in ['x=$a[0]', 'x=$a[0][1]', 'p~[(1,2)@10;(3,4)@20]',
                     'if($x>0){x=1}>if($x<0){x=2}', 'x=1|y=2>z=3']:
            parser=StreamParser()
            self.assertEqual(parser.feed('«'+body),[])
            self.assertEqual(parser.feed('»')[0].record,parse_record(body))
            parser.finish()

    def test_utf8_byte_chunk_boundaries(self):
        import codecs
        source='Action: Next » button. «text!"猫 « » 😀">x=$a[0]»'.encode('utf-8')
        for cut in range(len(source)+1):
            decoder=codecs.getincrementaldecoder('utf-8')()
            parser=StreamParser()
            frames=parser.feed(decoder.decode(source[:cut]))
            frames+=parser.feed(decoder.decode(source[cut:],final=True))
            parser.finish()
            self.assertEqual(len(frames),1)
            self.assertEqual(frames[0].record,parse_record('text!"猫 « » 😀">x=$a[0]'))

    def test_reserved_opening_in_prose_must_be_escaped(self):
        # Plain prose may contain a closing glyph; the opening glyph is reserved.
        parser=StreamParser()
        frames=parser.feed(r'Action: Type \u00abquoted». «x=1»')
        parser.finish()
        self.assertEqual(len(frames),1)
        self.assertEqual(frames[0].record,parse_record('x=1'))


if __name__=='__main__':
    unittest.main()

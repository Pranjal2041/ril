"""Executable conformance checks for the RIL syntax and reference semantics."""
from decimal import Decimal as D, localcontext
import unittest
from ril import RILError, Runtime, EventSpec, LineStreamParser, Symbol, parse_record, format_record


class SyntaxTests(unittest.TestCase):
    def test_values_and_programs(self):
        sources = [
            'p=128,128 > click!left', 'text!"a;?@/=\\n\\\"猫\\\""',
            'a=(x=1;y=(2,3);z=(mode=auto;enabled=on;empty=nil))',
            'j[2,8,41]#=(.2,-.1,.8)', 'bank[1:10:2]=on',
            'scene["large object","small object"].opacity~0/200:smooth',
            'p~[(1,2)@20;(3,4)@40]', 'let hand=robot.right_hand',
            'hand{position~(1,2,3)/200 | grip=.4}',
            'motion: until($contact || $force>=6)/300{p~3/300}',
            'every 20/200{v=clamp(($target-$actual)*.1,-1,1)/20}',
            'when($ready)/200{if($valid){go!}else{stop!}}',
            '@20{x=1} | wait 30 > ^motion', 'a=(1,)', 'a=()', 'a=(;)',
            'x=(dot((1,2),(3,4))+norm((3,4)))',
        ]
        for source in sources:
            with self.subTest(source=source):
                self.assertIsNotNone(parse_record(source))

    def test_canonical_roundtrip(self):
        from examples.reference import EXAMPLES
        sources = [args[0] for example in EXAMPLES for method, *args in example.steps if method == 'submit']
        sources += ['x=(one=(1,);empty=();record=(;);"bad key"="hi")',
                    'j[1:4:2]#=(1,-2)', 'x=(1+2*3) > {y=1 > z=2} | y=3',
                    'if(on){wait 0}', '{x=1|y=2}|z=3', '{x=1>y=2}>z=3', 'if(!off){wait 1}else{wait 2}',
                    'scene["a b","c"].opacity=.4', 'x!foo,"a\\nb",-1']
        for source in sources:
            with self.subTest(source=source):
                record = parse_record(source)
                self.assertEqual(parse_record(format_record(record)), record)

    def test_invalid_packets(self):
        sources = ['', 'x=', 'x=1;', 'x~2', 'x=on/0', 'x=1/-2', 'x=1/1.5',
                   'x=1/1e3', 'x=01', 'x~[2@20;3@10]', 'x~[2@0]',
                   'x~2/20:unknown', 'x=(a=1;a=2)', 'x=(1,2', 'x[-1]=2',
                   'x[0:5:0]=2', 'x!"bad\\q"', 'x!"\\ud800"',
                   'x!"literal\nnewline"', 'x=1 >', 'every 0/20{x=1}', 'let x=',
                   'x=1+2', 'x=(1e9999999999999999999)', 'if($x){x=1']
        for source in sources:
            with self.subTest(source=source), self.assertRaises(RILError):
                parse_record(source)

    def test_stream_fragmentation(self):
        source = 'p~[(1,2)@20;(3,4)@40] | text!"猫\\n😀"\r\nx=off\n'
        expected = LineStreamParser().feed(source)
        for cut in range(len(source) + 1):
            parser = LineStreamParser()
            self.assertEqual(parser.feed(source[:cut]) + parser.feed(source[cut:]), expected)
            parser.finish()
        parser = LineStreamParser()
        actual = [frame for char in source for frame in parser.feed(char)]
        self.assertEqual(actual, expected)
        parser.finish()

    def test_frame_errors_and_limits(self):
        parser = LineStreamParser()
        self.assertEqual(parser.feed('x=1 | p~1,2'), [])
        failure, success = parser.feed('\nx=0\n')
        self.assertIsNone(failure.record)
        self.assertTrue(failure.error)
        self.assertEqual(success.record, parse_record('x=0'))
        parser.feed('x=1')
        with self.assertRaises(RILError):
            parser.finish()
        parser.feed('\n')
        parser.finish()
        parser = LineStreamParser(max_chars=5)
        frames = parser.feed('text!"very long"\nx=1\n')
        self.assertEqual(len(frames), 2)
        self.assertTrue(frames[0].error)
        self.assertIsNotNone(frames[1].record)
        self.assertEqual(len(LineStreamParser().feed('\n \t\r\nx=1\n')), 1)


class RuntimeTests(unittest.TestCase):
    def machine(self, **kwargs):
        state = dict(x=0, y=0, p=(0, 0), right=False, ready=False, force=0,
                     camera=dict(exposure=1, focus=dict(distance=3, auto=True)),
                     j=[0]*50, text='', mode=Symbol('idle'))
        return Runtime(state, events=['click', 'text', 'done'], inputs=['ready', 'force'], **kwargs)

    def test_desktop_and_snapshot_order(self):
        r = self.machine()
        r.submit('p=128,128 > click!left')
        self.assertEqual(r.value('p'), (D(128), D(128)))
        self.assertEqual(r.events[0].arguments, (Symbol('left'),))
        r.submit('x=1 | y=$x')
        self.assertEqual(r.value('y'), D(0))
        r.submit('x=2 > y=$x')
        self.assertEqual(r.value('y'), D(2))

    def test_lease_expiry_and_persistent_baseline(self):
        r = self.machine()
        r.submit('x=3')
        h = r.submit('x=8/300')
        r.advance(200)
        self.assertEqual(r.value('x'), D(8))
        r.submit('x=9/400')
        r.advance(100)
        self.assertEqual(r.value('x'), D(9))
        self.assertEqual(h.status, 'done')
        r.advance(300)
        self.assertEqual(r.value('x'), D(3))

    def test_early_release_does_not_resurrect_timer(self):
        r = self.machine()
        r.submit('right=on/300')
        r.advance(200)
        r.submit('right=off')
        r.advance(200)
        self.assertIs(r.value('right'), False)
        self.assertFalse(r.writers)

    def test_linear_smooth_and_waypoints(self):
        r = self.machine()
        r.submit('p~[(10,20)@100;(30,40)@200]')
        r.advance(50)
        self.assertEqual(r.value('p'), (D(5), D(10)))
        r.advance(100)
        self.assertEqual(r.value('p'), (D(20), D(30)))
        r.advance(50)
        self.assertEqual(r.value('p'), (D(30), D(40)))
        r.submit('x~1/100:smooth')
        r.advance(25)
        self.assertEqual(r.value('x'), D('.15625'))
        r.advance(75)
        self.assertEqual(r.value('x'), D(1))

    def test_extreme_ramp_preserves_endpoint(self):
        r = Runtime({'x': D('1e40')})
        r.submit('x~1/10')
        r.advance(10)
        self.assertEqual(r.value('x'), D(1))
        q = Runtime({'x': D('9e999999')})
        q.submit('x~(-9e999999)/100')
        q.advance(50)
        self.assertEqual(q.value('x'), D(0))
        q.advance(50)
        self.assertEqual(q.value('x'), D('-9e999999'))

    def test_randomized_hold_replacement_against_small_oracle(self):
        import random
        for seed in range(16):
            rng = random.Random(seed)
            r = Runtime({'x': 0})
            base, current, expiry = 0, 0, None
            for _ in range(80):
                r.advance(rng.randrange(1, 10))
                if expiry is not None and r.now >= expiry:
                    current, expiry = base, None
                self.assertEqual(r.value('x'), D(current))
                kind, value = rng.randrange(3), rng.randrange(-5, 6)
                if kind == 0:
                    r.submit(f'x={value}')
                    base, current, expiry = value, value, None
                elif kind == 1:
                    duration = rng.randrange(1, 20)
                    r.submit(f'x={value}/{duration}')
                    current, expiry = value, r.now + duration
                else:
                    r.submit('x^')
                    current, expiry = base, None
                self.assertEqual(r.value('x'), D(current))
            r.advance(30)
            self.assertEqual(r.value('x'), D(base))

    def test_sparse_component_preemption(self):
        r = self.machine()
        r.submit('p~10,20/100')
        r.advance(50)
        r.submit('p[0]=99')
        r.advance(50)
        self.assertEqual(r.value('p'), (D(99), D(20)))

    def test_cancel_hold_and_freeze_ramp(self):
        r = self.machine()
        r.submit('x~10/100 | right=on/100')
        r.advance(40)
        r.submit('x^ | right^')
        self.assertEqual(r.value('x'), D(4))
        self.assertIs(r.value('right'), False)
        r.advance(100)
        self.assertEqual(r.value('x'), D(4))

    def test_preemption_suppresses_old_future_writes(self):
        r = self.machine()
        old = r.submit('wait 100 > x=7 | y=8')
        r.advance(50)
        r.submit('x=3')
        r.advance(50)
        self.assertEqual((r.value('x'), r.value('y')), (D(3), D(8)))
        self.assertEqual(old.superseded_writes, 1)

    def test_named_cancellation_and_replacement(self):
        r = self.machine()
        old = r.submit('move: x~10/100 > done!')
        r.advance(40)
        r.submit('^move')
        r.advance(100)
        self.assertEqual(old.status, 'cancelled')
        self.assertEqual(r.value('x'), D(4))
        self.assertEqual(r.events, [])
        a = r.submit('move: @100{done!}')
        r.submit('move: x=2')
        r.advance(100)
        self.assertEqual(a.status, 'cancelled')
        self.assertEqual(r.events, [])

    def test_parallel_completion_sequence(self):
        r = self.machine()
        h = r.submit('x~10/100 | right=on/200 > done!$x,$right')
        r.advance(199)
        self.assertFalse(r.events)
        r.advance(1)
        self.assertEqual(h.status, 'done')
        self.assertEqual(r.events[0].time_ms, 200)
        self.assertEqual(r.events[0].arguments, (D(10), False))

    def test_aliases_scopes_and_refs(self):
        r = self.machine()
        r.submit('let c=camera')
        r.submit('c{exposure=2 | focus{distance=4}}')
        r.submit('x=$c.focus.distance')
        self.assertEqual(r.value('x'), D(4))
        with self.assertRaises(RILError):
            r.submit('let c=x')
        with self.assertRaises(RILError):
            r.submit('let x=camera')
        with self.assertRaises(RILError):
            r.submit('let q=j[*]')

    def test_sparse_patch(self):
        r = self.machine()
        r.submit('camera:=(focus=(distance=7))')
        self.assertEqual(r.value('camera'), dict(exposure=D(1), focus=dict(distance=D(7), auto=True)))
        r.submit('camera.focus.distance~17/100')
        r.advance(50)
        r.submit('camera:=(exposure=2)')
        r.advance(50)
        self.assertEqual(r.value('camera.focus.distance'), D(17))

    def test_empty_patch_does_not_preempt(self):
        r = self.machine()
        r.submit('camera.focus.distance~13/100')
        r.advance(50)
        r.submit('camera:=(focus=(;))')
        r.advance(50)
        self.assertEqual(r.value('camera.focus.distance'), D(13))

    def test_patch_with_readonly_sibling(self):
        r = Runtime({'object': {'value': 0, 'sensor': 1}}, inputs=['object.sensor'])
        r.submit('object:=(value=3)')
        self.assertEqual(r.value('object.value'), D(3))
        with self.assertRaises(RILError):
            r.submit('object:=(value=4;sensor=2)')
        self.assertEqual(r.value('object.value'), D(3))

    def test_nested_equality_is_typed(self):
        r = self.machine()
        r.submit('if((on,)==(1,)){x=1}else{x=2}')
        self.assertEqual(r.value('x'), D(2))

    def test_selection_broadcast_zip_and_order(self):
        r = self.machine()
        r.submit('j[2,8,41]#=(.2,-.1,.8)')
        self.assertEqual(r.value('j[2,8,41]'), (D('.2'), D('-.1'), D('.8')))
        r.submit('j[1:7:2]=3')
        self.assertEqual(r.value('j[1,3,5]'), (D(3),)*3)
        r.submit('j[1:7:2]+=2')
        self.assertEqual(r.value('j[1,3,5]'), (D(5),)*3)
        q = Runtime({'objects': {'z': {'v': 0}, 'a': {'v': 0}}})
        q.submit('objects[*].v#=(1,2)')
        self.assertEqual(q.value('objects["z","a"].v'), (D(2), D(1)))

    def test_expression_functions(self):
        r = self.machine()
        r.submit('p=clamp((3,-3),-1,1) | x=norm((3,4)) | y=dot((1,2),(3,4))')
        self.assertEqual(r.value('p'), (D(1), D(-1)))
        self.assertEqual(r.value('x'), D(5))
        self.assertEqual(r.value('y'), D(11))
        r.submit('x=(sum((1,2,3))+len("猫x")+abs(-2))')
        self.assertEqual(r.value('x'), D(10))
        r.submit('if(off && (1/0)>0){x=1}else{x=2}')
        self.assertEqual(r.value('x'), D(2))

    def test_repetition_and_closed_loop(self):
        r = self.machine()
        h = r.submit('every 20/100{x+=1 | y=$force}')
        r.advance(19)
        self.assertEqual(r.value('x'), D(1))
        r.observe('force', 7)
        r.advance(1)
        self.assertEqual((r.value('x'), r.value('y')), (D(2), D(7)))
        r.advance(80)
        self.assertEqual(r.value('x'), D(5))
        self.assertEqual(h.status, 'done')

    def test_until_contact_and_timeout(self):
        r = self.machine()
        h = r.submit('until($force>=6)/100{x~10/100 | right=on/100} > done!')
        r.advance(40)
        r.observe('force', 6)
        self.assertEqual(r.value('x'), D(4))
        self.assertIs(r.value('right'), False)
        self.assertEqual(h.status, 'done')
        self.assertEqual(r.events[0].time_ms, 40)
        r.observe('force', 0)
        r.submit('until($ready)/20{right=on/100}')
        r.advance(20)
        self.assertIs(r.value('right'), False)

    def test_when_and_snapshot_branch(self):
        r = self.machine()
        h = r.submit('when($ready)/100{if($force>5){x=7}else{x=2}}')
        r.advance(30)
        r.observe('force', 6)
        r.observe('ready', True)
        self.assertEqual(r.value('x'), D(7))
        self.assertEqual(h.status, 'done')
        r.observe('ready', False)
        timeout = r.submit('when($ready)/10{done!} > x=99')
        r.advance(10)
        self.assertEqual(timeout.status, 'failed')
        self.assertIn('timed out', timeout.error)
        self.assertEqual(r.value('x'), D(7))

    def test_readonly_and_observation_atomicity(self):
        r = self.machine()
        with self.assertRaises(RILError):
            r.submit('x=7 | force=2')
        self.assertEqual(r.value('x'), D(0))
        with self.assertRaises(RILError):
            r.observe('x', 4)
        with self.assertRaises(RILError):
            r.observe('force', 'bad')
        self.assertEqual(r.value('force'), D(0))

    def test_parallel_failure_is_atomic(self):
        r = self.machine()
        for source in ['x=2 | p=3', 'x=2 | y="bad"', 'x=2 | j[1,1]=3',
                       'x=2 | x=3', 'p=2,3 | p[0]=4', 'x=2 | camera:=(unknown=1)',
                       'x=2 | j[4:4]=3', 'x=2 | j[1,2]#=(3,)', 'click! | x="bad"']:
            with self.subTest(source=source), self.assertRaises(RILError):
                r.submit(source)
            self.assertEqual(r.value('x'), D(0))
            self.assertFalse(r.events)

    def test_bounds_and_numerical_errors(self):
        r = self.machine(bounds={'x': (0, 1)})
        for source in ['x=2', 'x~2/100', 'x=(1/0)', 'x=clamp(1,2,0)', 'x=norm((on,1))']:
            with self.subTest(source=source), self.assertRaises(RILError):
                r.submit(source)
            self.assertEqual(r.value('x'), D(0))
        with self.assertRaises(RILError):
            Runtime({'x': float('inf')})

    def test_event_order_dedup_and_declared_endpoints(self):
        r = self.machine()
        a = r.submit('click!left > text!"hello"', record_id='network:12')
        self.assertIs(r.submit(a.source, record_id='network:12'), a)
        self.assertEqual(len(r.events), 2)
        self.assertEqual([e.address for e in r.events], [('click',), ('text',)])
        with self.assertRaises(RILError):
            r.submit('click!right', record_id='network:12')
        with self.assertRaises(RILError):
            r.submit('unknown!')
        r.submit('click!left')
        self.assertEqual(len(r.events), 3)

    def test_event_signatures_defaults_and_atomic_rejection(self):
        r = Runtime({'x': 0}, events={'click': EventSpec((0, 0, Symbol('left')), optional=1)})
        r.submit('click!128,128')
        self.assertEqual(r.events[0].arguments, (D(128), D(128), Symbol('left')))
        for source in ['x=1 | click!on,128', 'x=1 | click!128', 'x=1 | click!1,2,left,extra']:
            with self.assertRaises(RILError):
                r.submit(source)
            self.assertEqual(r.value('x'), D(0))
            self.assertEqual(len(r.events), 1)

    def test_interpolation_overflow_fails_explicitly(self):
        r = Runtime({'x': D('1e1000001')})
        h = r.submit('x~0/100')
        r.advance(1)
        self.assertEqual(h.status, 'failed')
        self.assertFalse(r.writers)
        self.assertEqual(r.value('x'), D('1e1000001'))

    def test_event_group_and_arbitrary_structured_payload(self):
        r = Runtime({'x': 0}, events=['light.a.flash', 'light.b.flash', 'request'])
        r.submit('light[*].flash!(color=(1,0,0);count=3)')
        r.submit('request!(method=GET;path="/status";headers=(accept="text/plain"))')
        self.assertEqual(len(r.events), 3)
        self.assertEqual(r.events[-1].arguments[0]['method'], Symbol('GET'))

    def test_submillisecond_timebase(self):
        r = Runtime({'x': 0}, events=['sample'], tick_ns=1000)
        r.submit('x=1/250 > sample!')
        r.advance(250)
        self.assertEqual(r.events[0].tick, 250)
        self.assertEqual(r.events[0].time_ns, 250000)
        self.assertEqual(r.events[0].time_ms, D('.25'))
        self.assertEqual(r.value('x'), D(0))

    def test_record_values_and_decimal_fidelity(self):
        r = Runtime({'x': 0, 'record': {'a': None, 'b': Symbol('idle'), 'c': '', 'd': (), 'e': {}}})
        r.submit('record=(a=nil;b=active;c="😀";d=();e=(;)) | x=-.125')
        self.assertEqual(r.value('x'), D('-.125'))
        self.assertEqual(r.value('record.b'), Symbol('active'))
        with localcontext() as context:
            context.prec = 6
            r.submit('x=(1/3)')
        self.assertEqual(r.value('x'), D('0.3333333333333333333333333333333333'))

    def test_later_failure_preserves_prior_completed_effects(self):
        r = self.machine()
        with self.assertRaises(RILError):
            r.submit('x=1 > text!"sent" > y=(1/0) > done!')
        self.assertEqual(r.value('x'), D(1))
        self.assertEqual(len(r.events), 1)

    def test_repeat_horizon_cancels_children(self):
        r = self.machine()
        h = r.submit('every 50/100{@150{done!} | right=on/200}')
        r.advance(200)
        self.assertFalse(r.events)
        self.assertIs(r.value('right'), False)
        self.assertEqual(h.status, 'done')

    def test_until_already_true_does_not_start(self):
        r = self.machine()
        r.observe('ready', True)
        r.submit('until($ready)/100{click! | right=on/100}')
        self.assertFalse(r.events)
        self.assertIs(r.value('right'), False)


if __name__ == '__main__':
    unittest.main()

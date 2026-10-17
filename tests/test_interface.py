from decimal import Decimal as D
import unittest

from ril import EventSpec, Interface, RILError, Rule, Symbol


class InterfaceTests(unittest.TestCase):
    def stick(self):
        return Interface(
            {'robot': {'left': {'stick': (0, 0)}}, 'measured': (0, 0)},
            aliases={'s': 'robot.left.stick', 'm': 'measured'},
            rules=[Rule('s[*]', scale='.1'), Rule('measured', scale='.1')],
            inputs=['measured'], bounds={'robot.left.stick[*]': (-10, 10)},
            events={'click': EventSpec((0, 0))},
        ).session()

    def test_aliases_and_units(self):
        s = self.stick()
        s.apply('Move. «s=3,-2/200» More prose. «click!128,128»')
        self.assertEqual(s.value('s'), (D('.3'), D('-.2')))
        self.assertEqual(s.value('s', wire=True), (D(3), D(-2)))
        self.assertEqual(s.snapshot()['robot']['left']['stick'], s.value('s'))
        self.assertEqual(s.drain_events()[0].arguments, (D(128), D(128)))
        self.assertEqual(s.drain_events(), [])
        s.advance(200)
        self.assertEqual(s.value('s'), (D(0), D(0)))

    def test_generated_alias_and_wildcard_scale(self):
        s = Interface({'xyz': {'x': 0, 'y': 0}}, rules=[Rule('xyz[*]', scale=10)]).session()
        s.apply('«let s=xyz» «s:=(x=3;y=-2)»')
        self.assertEqual(s.value('s'), {'x': D(30), 'y': D(-20)})

    def test_relative_updates_offsets_and_references_use_wire_units(self):
        s = Interface({'temp': 0}, rules=[Rule('temp', scale='1.8', offset=32)]).session()
        s.submit('temp=10 > temp+=5 > temp=($temp+5)')
        self.assertEqual(s.value('temp', wire=True), D(20))
        self.assertEqual(s.value('temp'), D(68))

    def test_ramps_transformed_at_read_time_and_interrupted(self):
        s = self.stick()
        s.submit('move:s~10,0/100')
        s.advance(50)
        self.assertEqual(s.value('s'), (D('.5'), D(0)))
        s.submit('^move')
        s.advance(50)
        self.assertEqual(s.value('s'), (D('.5'), D(0)))

    def test_expiry_cannot_overwrite_early_release(self):
        s = self.stick()
        s.submit('s=3,-2/200')
        s.advance(100)
        s.submit('s=0,0')
        s.advance(100)
        self.assertEqual(s.value('s'), (D(0), D(0)))

    def test_observations_invert_scaling_and_drive_conditions(self):
        s = self.stick()
        s.submit('when($m[0]>=3)/100{s=3,0}')
        s.observe('m', (D('.3'), D('-.2')))
        self.assertEqual(s.value('m', wire=True), (D(3), D(-2)))
        self.assertEqual(s.value('s'), (D('.3'), D(0)))
        s.observe('m', (4, 5), wire=True)
        self.assertEqual(s.value('m'), (D('.4'), D('.5')))
        with self.assertRaises(RILError):
            s.observe('s', (0, 0))
        with self.assertRaises(RILError):
            s.observe('m[0:1]', (0,))

    def test_scalar_observation_offset(self):
        s = Interface({'temp': 0}, inputs=['temp'],
                      rules=[Rule('temp', scale='1.8', offset=32)]).session()
        s.observe('temp', 68)
        self.assertEqual(s.value('temp', wire=True), D(20))

    def test_custom_rule_and_inverse(self):
        s = Interface({'mode': Symbol('off')}, inputs=['mode'], rules=[
            Rule('mode', convert=lambda x: x.name, inverse=Symbol)
        ]).session()
        self.assertEqual(s.value('mode'), 'off')
        s.observe('mode', 'active')
        self.assertEqual(s.value('mode', wire=True), Symbol('active'))

    def test_custom_rule_requires_inverse_for_application_observations(self):
        s = Interface({'x': 0}, inputs=['x'], rules=[Rule('x', convert=lambda x: x*x)]).session()
        with self.assertRaisesRegex(RILError, 'No inverse'):
            s.observe('x', 4)
        s.observe('x', 2, wire=True)
        self.assertEqual(s.value('x'), D(4))

    def test_rules_do_not_modify_text_event_payloads_or_durations(self):
        s = Interface({'x': 0}, rules=[Rule('x', scale=10)], events=['text']).session()
        s.apply('«x=3/20 | text!"x=3/20"»')
        self.assertEqual(s.drain_events()[0].arguments, ('x=3/20',))
        s.advance(19)
        self.assertEqual(s.value('x'), D(30))
        s.advance(1)
        self.assertEqual(s.value('x'), D(0))

    def test_invalid_transform_definitions(self):
        for rule_args in ({'scale': 0}, {'scale': 'NaN'}, {'offset': 'Infinity'},
                          {'scale': 10, 'convert': lambda x: x}, {'inverse': lambda x: x},
                          {'convert': 42}, {'scale': 'not a number'}):
            with self.subTest(rule_args=rule_args), self.assertRaises(RILError):
                Rule('x', **rule_args)
        for rules in ([Rule('unknown')], [Rule('x'), Rule('x')],
                      [Rule('x', convert=lambda x: (x, x))],
                      [Rule('x', convert=lambda x: float('nan'))]):
            with self.subTest(rules=rules), self.assertRaises(RILError):
                Interface({'x': 0}, rules=rules).session()

    def test_overlapping_parent_and_child_rules_rejected(self):
        with self.assertRaises(RILError):
            Interface({'x': (0, 0)}, rules=[Rule('x'), Rule('x[0]')]).session()

    def test_invalid_wire_shape_bound_and_readonly_rejected(self):
        s = self.stick()
        for text in ('s=11,0', 's="text"', 'measured=0,0', 'unknown=0'):
            with self.subTest(text=text), self.assertRaises(RILError):
                s.submit(text)
        self.assertEqual(s.value('s'), (D(0), D(0)))

    def test_syntax_failure_in_later_frame_applies_nothing(self):
        s = self.stick()
        for text in ('«s=3,0» «s=»', '«s=3,0» «s='):
            with self.assertRaises(RILError):
                s.apply(text)
            self.assertEqual(s.value('s'), (D(0), D(0)))

    def test_runtime_failure_has_explicit_partial_commit_semantics(self):
        s = self.stick()
        with self.assertRaises(RILError):
            s.apply('«s=3,0» «s=11,0»')
        self.assertEqual(s.value('s'), (D('.3'), D(0)))

    def test_batch_retries_deduplicate_events_and_detect_changed_text(self):
        s = self.stick()
        text = '«s+=3,0» «click!1,2»'
        first = s.apply(text, batch_id='request-1')
        second = s.apply(text, batch_id='request-1')
        self.assertEqual(first, second)
        self.assertEqual(s.value('s'), (D('.3'), D(0)))
        self.assertEqual(len(s.drain_events()), 1)
        with self.assertRaises(RILError):
            s.apply('«s+=3,0»', batch_id='request-1')
        s.apply(text, batch_id='request-2')
        self.assertEqual(s.value('s'), (D('.6'), D(0)))

    def test_snapshot_and_event_results_are_detached(self):
        s = self.stick()
        out = s.snapshot()
        out['robot']['left']['stick'] = (99, 99)
        self.assertEqual(s.value('s'), (D(0), D(0)))

    def test_sessions_do_not_share_state(self):
        interface = Interface({'x': 0}, aliases={'s': 'x'})
        a, b = interface.session(), interface.session()
        a.submit('s=1')
        self.assertEqual(b.value('s'), D(0))

    def test_description_contains_units_bounds_and_events(self):
        description = self.stick().interface.describe()
        for part in ('Alias s', 'wire * 0.1', 'Wire bounds', 'Event click', '1000000 ns'):
            self.assertIn(part, description)

    def test_event_argument_scaling_optional_defaults_and_alias(self):
        s = Interface({'x': 0}, aliases={'c': 'click'},
            events={'click': EventSpec((0, 0, 'left'), optional=1)},
            event_rules={'c': [Rule('args[0,1]', scale=10)]}).session()
        s.apply('«c!3,4» «c!1,2,"right"»')
        events = s.drain_events()
        self.assertIs(events[0].value, events[0].arguments)
        self.assertEqual(events[0].value, (D(30), D(40), 'left'))
        self.assertEqual(events[0].arguments, (D(30), D(40), 'left'))
        self.assertEqual(events[1].arguments, (D(10), D(20), 'right'))
        self.assertEqual(events[0].address, ('click',))
        self.assertEqual(s.runtime.events[0].arguments, (D(3), D(4), 'left'))
        self.assertEqual(s.runtime.events[0].value, (D(3), D(4), 'left'))

    def test_event_rules_require_declared_shape_and_valid_selectors(self):
        for events, rules in [(['click'], {'click': [Rule('args[0]')]}),
                              ({'click': EventSpec((0,))}, {'click': [Rule('args[1]')]}),
                              ({'click': EventSpec((0,))}, {'bad': [Rule('args[0]')]})]:
            with self.assertRaises(RILError):
                Interface({'x': 0}, events=events, event_rules=rules).session()

    def test_event_conversion_failure_does_not_lose_pending_events(self):
        def reciprocal(x):
            return 1/x
        s = Interface({'x': 0}, events={'event': EventSpec((1,))},
                      event_rules={'event': [Rule('args[0]', convert=reciprocal)]}).session()
        s.submit('event!0')
        with self.assertRaises(RILError):
            s.drain_events()
        self.assertEqual(s.drain_events(wire=True)[0].arguments, (D(0),))

    def test_rule_accepts_python_numbers(self):
        self.assertEqual(Rule('x', scale='.1').decode(3), D('.3'))
        self.assertEqual(Rule('x', scale='.1').encode(D('.3')), D(3))

    def test_record_ids_cannot_collide_with_batch_namespace(self):
        s = self.stick()
        for rid in ('batch:1:x:0', 3):
            with self.assertRaises(RILError):
                s.submit('s=0,0', record_id=rid)


if __name__ == '__main__':
    unittest.main()

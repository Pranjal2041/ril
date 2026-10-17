from copy import deepcopy
from dataclasses import FrozenInstanceError, asdict, replace
from decimal import Decimal as D
import unittest
import pickle

from ril import (Alias, Assignment, Call, Cancel, Conditional, Delay, Namespace,
                 Parallel, Program, Ramp, RecordValue, Repeat, Scope, Sequence,
                 Stop, Until, ValueExpression, Wait, When, extract, extract_ast,
                 format_frame, format_record, parse, parse_ast, scan)


class ObjectTests(unittest.TestCase):
    def test_requested_python_access(self):
        record = parse('s=3,-2/200')
        self.assertIsInstance(record, Program)
        self.assertIsInstance(record.s, Assignment)
        self.assertEqual(record.s.value, (D(3), D(-2)))
        self.assertEqual(record.s.duration, 200)
        self.assertEqual(record.s.operator, '=')
        self.assertEqual(record, parse('«s=3,-2/200»'))

    def test_event_arguments_are_not_one_tuple_argument(self):
        record = parse('click!128,128 | move!(1,2) | close! | text!"hello"')
        self.assertIsInstance(record.click, Call)
        self.assertEqual(record.click.value, (D(128), D(128)))
        self.assertEqual(record.move.value, ((D(1), D(2)),))
        self.assertEqual(record.close.value, ())
        self.assertEqual(record.text.value, ('hello',))

    def test_common_operation_fields(self):
        record = parse('s=3,-2/200 | click!128,128 | p~1,2/300')
        actual = [(op.target, op.value, op.duration, op.operator)
                  for op in record.body.branches]
        self.assertEqual(actual, [('s', (D(3), D(-2)), 200, '='),
                                  ('click', (D(128), D(128)), None, '!'),
                                  ('p', (D(1), D(2)), 300, '~')])

    def test_call_value_and_compatibility(self):
        call = parse('click!128,128').click
        self.assertIs(call.arguments, call.value)
        self.assertEqual(Call('click', value=(128, 128)), call)
        self.assertEqual(Call('click', arguments=(128, 128)), call)
        self.assertEqual(Call('click', (128, 128)), call)
        with self.assertRaises(TypeError):
            Call('click')
        with self.assertRaises(TypeError):
            Call('click', value=(1, 2), arguments=(3, 4))

    def test_call_dataclass_interoperability(self):
        call = parse('click!128,128').click
        self.assertEqual(asdict(call), {'target': 'click', 'value': (D(128), D(128)),
                                        'duration': None, 'operator': '!'})
        self.assertIn('value=', repr(call))
        self.assertNotIn('arguments=', repr(call))
        self.assertEqual(replace(call, value=(1, 2)), Call('click', (1, 2)))
        self.assertEqual(deepcopy(call), call)
        self.assertEqual(pickle.loads(pickle.dumps(call)), call)
        with self.assertRaises(FrozenInstanceError):
            call.value = (1, 2)
        match call:
            case Call(target, value):
                self.assertEqual((target, value), ('click', (D(128), D(128))))
            case _:
                self.fail('Call must support positional pattern matching')

    def test_nested_paths_and_scopes(self):
        record = parse('left{p~350,180,120/300 | grip=.4} | right.p=1,2,3')
        self.assertIsInstance(record.left, Namespace)
        self.assertEqual(record.left.p.value, (D(350), D(180), D(120)))
        self.assertEqual(record.left.p.target, 'left.p')
        self.assertEqual(record.left.grip.value, D('.4'))
        self.assertEqual(record['right.p'].value, (D(1), D(2), D(3)))
        self.assertIsInstance(record.body, Parallel)
        self.assertIsInstance(record.body.branches[0], Scope)

    def test_record_payload_fields(self):
        record = parse('camera:=(focus=(distance=4;auto=on);name="front")')
        self.assertEqual(record.camera.operator, ':=')
        self.assertIsInstance(record.camera.value, RecordValue)
        self.assertEqual(record.camera.value.focus.distance, D(4))
        self.assertTrue(record.camera.value.focus.auto)
        self.assertEqual(record.camera.value['name'], 'front')
        self.assertEqual(dict(record.camera.value.focus), {'distance': D(4), 'auto': True})

    def test_repeated_writes_do_not_disappear(self):
        record = parse('s=1/10 > s=2/20 > click! > click!')
        self.assertIsInstance(record.body, Sequence)
        self.assertEqual([op.value for op in record.s], [D(1), D(2)])
        self.assertEqual([op.duration for op in record.s], [10, 20])
        self.assertEqual(len(record.click), 2)
        self.assertEqual(record.steps[0], record.s[0])
        self.assertEqual(record.steps[1], record.s[1])

    def test_composition_not_flattened(self):
        record = parse('a=1 | b=2 > c=3')
        self.assertIsInstance(record.body, Sequence)
        self.assertIsInstance(record.steps[0], Parallel)
        self.assertEqual(record.steps[0].branches, (record.a, record.b))
        self.assertEqual(record.steps[1], record.c)

    def test_parent_and_descendant_both_retained(self):
        record = parse('camera=(gain=1) > camera.gain=2')
        self.assertEqual(record.camera.operations[0].value.gain, D(1))
        self.assertEqual(record.camera.gain.value, D(2))

    def test_metadata_name_collision_has_item_escape(self):
        record = parse('body=1 | ast=2 | steps=3 | targets=4')
        self.assertEqual(record['body'].value, D(1))
        self.assertEqual(record['ast'].value, D(2))
        self.assertEqual(record['steps'].value, D(3))
        self.assertEqual(record['targets'].value, D(4))
        self.assertIsInstance(record.body, Parallel)
        payload = parse('x=(items=2)').x.value
        self.assertEqual(payload['items'], D(2))

    def test_indices_slices_and_selections(self):
        record = parse('j[2]=.8 | j[3:5]#=(.1,.2) | j[6,8]#=(.3,.4)')
        self.assertEqual(record.j[2].value, D('.8'))
        self.assertEqual(record.j[3:5].value, (D('.1'), D('.2')))
        self.assertEqual(record.j[6,8].operator, '#=')
        wildcard = parse('j[*]=.2')
        self.assertEqual(wildcard['j[*]'].value, D('.2'))
        with self.assertRaises(KeyError):
            wildcard.j[2]  # no schema: wildcard is not silently expanded

    def test_quoted_paths(self):
        record = parse('scene["a b"].opacity=.4')
        self.assertEqual(record['scene["a b"].opacity'].value, D('.4'))
        self.assertEqual(record.scene['a b'].opacity.value, D('.4'))
        dotted = parse('scene["a.b"].opacity=.5')
        self.assertEqual(dotted.scene['a.b'].opacity.value, D('.5'))

    def test_ramp_and_waypoint_metadata(self):
        record = parse('move:p~[(1,2)@100;(3,4)@200]:smooth')
        self.assertEqual(record.label, 'move')
        self.assertIsInstance(record.p, Ramp)
        self.assertEqual(record.p.value, (D(3), D(4)))
        self.assertEqual(record.p.duration, 200)
        self.assertEqual(record.p.curve, 'smooth')
        self.assertEqual(record.p.waypoints[0].at, 100)
        self.assertEqual(record.p.waypoints[1].value, (D(3), D(4)))

    def test_references_remain_expressions(self):
        record = parse('s=($sensor+1)')
        self.assertIsInstance(record.s.value, ValueExpression)
        self.assertEqual(record.s.value.evaluate({'sensor': 2}), D(3))
        expr = parse('x=(1/0)').x.value  # parsing does not compute it
        self.assertIsInstance(expr, ValueExpression)

    def test_nested_expressions(self):
        value = parse('x=(a=$sensor;b=(1,-2))').x.value
        self.assertIsInstance(value.a, ValueExpression)
        self.assertEqual(value.b, (D(1), D(-2)))

    def test_control_flow_types_and_unexecuted_branches(self):
        record = parse('if($ready){s=1}else{s=2}')
        self.assertIsInstance(record.body, Conditional)
        self.assertEqual(record.body.then.value, D(1))
        self.assertEqual(record.body.otherwise.value, D(2))
        self.assertIsInstance(record.body.condition, ValueExpression)
        self.assertEqual(len(record.s), 2)  # source occurrences, not final state
        self.assertIsNone(parse('if(on){s=1}').body.otherwise)
        for text, typ in [('when($ready)/100{s=1}', When),
                          ('until($ready)/100{s=1/100}', Until),
                          ('every 20/100{s=1/20}', Repeat),
                          ('@20{s=1}', Delay)]:
            with self.subTest(text=text):
                self.assertIsInstance(parse(text).body, typ)
        self.assertEqual(parse('every 20/100{s=1}').body.interval, 20)
        self.assertEqual(parse('when($ready)/100{s=1}').body.timeout, 100)

    def test_alias_stop_cancel_wait(self):
        record = parse('let s=xyz')
        self.assertEqual(record.s, Alias('s', 'xyz'))
        self.assertIsInstance(parse('s^').s, Stop)
        self.assertEqual(parse('^reach').body, Cancel('reach'))
        self.assertEqual(parse('wait 20').body, Wait(20))

    def test_mixed_text_extraction_returns_objects(self):
        a, b = extract('Action: go. «s=3,-2/200» next «click!128,128»')
        self.assertEqual(a.s.duration, 200)
        self.assertEqual(b.click.value, (D(128), D(128)))
        self.assertEqual(extract_ast('«s=1»')[0], parse('s=1').ast)

    def test_stream_frame_program_view_and_error(self):
        good, bad = scan('«s=1» «s=»')
        self.assertEqual(good.program.s.value, D(1))
        self.assertEqual(good.record, good.program.ast)
        self.assertIsNone(bad.program)

    def test_ast_and_formatting_remain_lossless(self):
        from examples.reference import EXAMPLES
        for example in EXAMPLES:
            for method, *args in example.steps:
                if method == 'submit':
                    record = parse(args[0])
                    self.assertEqual(record.ast, parse_ast(args[0]))
                    self.assertEqual(parse(format_frame(record)), record)
                    self.assertEqual(parse(format_record(record)), record)

    def test_no_missing_attributes_synthesized(self):
        record = parse('s=1')
        self.assertFalse(hasattr(record, 'missing'))
        with self.assertRaises(AttributeError):
            record.missing
        with self.assertRaises(KeyError):
            record['missing']
        self.assertIn('s', dir(record))

    def test_immutable_and_copyable(self):
        record = parse('s=(x=1)')
        with self.assertRaises(FrozenInstanceError):
            record.s.value = 2
        with self.assertRaises(AttributeError):
            record.s.value.x = 2
        self.assertEqual(deepcopy(record), record)
        self.assertEqual(pickle.loads(pickle.dumps(record)), record)
        nested = parse('robot.left.p=1,2,3')
        self.assertEqual(deepcopy(nested), nested)
        self.assertEqual(pickle.loads(pickle.dumps(nested)), nested)


if __name__ == '__main__':
    unittest.main()

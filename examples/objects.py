"""Public parser objects: read named operations without traversing an AST."""
from ril import Assignment, Call, Parallel, parse, extract


def main():
    record = parse('s=3,-2/200')
    assert record == parse('«s=3,-2/200»')
    assert isinstance(record.s, Assignment)
    assert record.s.value == (3, -2)
    assert record.s.duration == 200

    record = parse('left.p~350,180,120/300 | click!128,128')
    assert isinstance(record.body, Parallel)
    assert record.left.p.duration == 300
    assert isinstance(record.click, Call)
    assert record.click.value == (128, 128)
    assert record.click.duration is None
    assert record.click.operator == '!'
    assert record.left.p.operator == '~'

    record = parse('s=1/100 > s=2/200')
    assert [step.value for step in record.s] == [1, 2]
    assert record.steps[1].duration == 200

    record = parse('camera:=(focus=(distance=4;auto=on))')
    assert record.camera.value.focus.distance == 4

    first, second = extract('Explain. «s=3/200» Then «click!128,128»')
    assert first.s.value == 3
    assert second.click.value == (128, 128)
    print('Named access, contextual fields, nested values, repeated commands, and extraction passed.')


if __name__ == '__main__':
    main()

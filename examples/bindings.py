"""Executable examples for short names, scaling, events, and observation units."""
from decimal import Decimal as D
from ril import EventSpec, Interface, Rule, extract


def main():
    session = Interface(
        {'xyz': {'x': 0, 'y': 0}, 'sensor': 0},
        rules=[Rule('xyz[*]', scale=10), Rule('sensor', scale='.1')],
        inputs=['sensor'],
        events={'click': EventSpec((0, 0, 'left'), optional=1)},
        event_rules={'click': [Rule('args[0,1]', scale=10)]},
    ).session()
    text = 'Action: update. «let s=xyz» «s:=(x=3;y=-2)» «click!3,4»'
    assert len(extract(text)) == 3
    session.apply(text, batch_id='demo')
    session.apply(text, batch_id='demo')
    assert session.value('s') == {'x': D(30), 'y': D(-20)}
    event, = session.drain_events()
    assert event.arguments == (D(30), D(40), 'left')
    session.observe('sensor', D('.3'))
    assert session.value('sensor', wire=True) == D(3)
    print('Aliases, wildcard scaling, event conversion, retry deduplication, and inverse observations passed.')


if __name__ == '__main__':
    main()

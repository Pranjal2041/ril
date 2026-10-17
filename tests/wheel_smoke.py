"""Run against the installed wheel from outside the checkout."""
from decimal import Decimal
from importlib.metadata import version
from ril import Interface, Rule, __version__, extract, grammar, parse

assert version('ril-lang') == __version__ == '0.2.1'
assert parse('s=3,-2/200').s.value == (3, -2)
assert parse('s=3,-2/200').s.duration == 200
assert parse('click!128,128').click.value == (128, 128)
assert parse('click!').click.duration is None
assert parse('p~1,2/200').p.operator == '~'
assert 'frame' in grammar()
assert len(extract('prose «x=1»')) == 1
s = Interface({'xyz': {'x': 0}}, rules=[Rule('xyz[*]', scale=10)]).session()
s.apply('«let s=xyz» «s.x=3»')
assert s.value('s.x') == Decimal(30)
print('Installed wheel smoke check passed.')

"""Two virtual arm controllers; reference-state checks, no robot connection."""
from ril import Interface


def main():
    state = {arm: {key: False for key in ('w', 's', 'a', 'd', 'up', 'down')}
             for arm in ('l', 'r')}
    session = Interface(state).session()
    session.apply('«l.w=on/300»')
    session.advance(200)
    session.apply('«l.w=off»')
    session.advance(100)
    assert session.value('l.w') is False
    session.apply('«l{w=on/200 | d=on/200} | r.up=on/200»')
    assert session.value('l.w') and session.value('l.d') and session.value('r.up')
    session.advance(200)
    assert not any(value for arm in session.snapshot().values() for value in arm.values())
    print('Early release, concurrent arms, diagonal controls, and expiry passed.')


if __name__ == '__main__':
    main()

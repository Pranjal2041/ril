"""Executable RIL examples: one grammar and runtime, different bound addresses.

Run with Python 3.10+. These simulate references/events, not connected devices.
"""
from dataclasses import dataclass, field
from ril import Runtime
from ril.runtime import normalize


@dataclass
class Example:
    name: str
    state: dict
    steps: list
    expected: dict
    events: tuple = ()
    inputs: tuple = ()
    event_count: int = 0


EXAMPLES = [
    Example('Desktop pointer, drag, scroll, text and shortcut',
            {'pointer': (0, 0), 'button': {'left': False}, 'key': {'ctrl': False, 's': False}},
            [('submit', 'pointer=128,128 > click!left > text!"Hello, 世界" > scroll!0,-3'),
             ('submit', 'drag: button.left=on/300 | pointer~512,256/300'),
             ('advance', 300),
             ('submit', 'key{ctrl=on/50 | s=on/50}'), ('advance', 50)],
            {'pointer': (512, 256), 'button.left': False, 'key.ctrl': False},
            events=('click', 'text', 'scroll'), event_count=3),
    Example('Racing: release right at 200 ms of a 300 ms hold',
            {'right': False, 'throttle': 0},
            [('submit', 'right=on/300 | throttle=.8/1000'), ('advance', 200),
             ('submit', 'right=off'), ('advance', 100)],
            {'right': False, 'throttle': .8}),
    Example('Gamepad: sticks, trigger, and simultaneous buttons',
            {'pad': {'left': (0, 0), 'right': (0, 0), 'trigger': 0, 'a': False, 'b': False}},
            [('submit', 'pad{left=.5,-.2/200 | right~.1,.3/100 | trigger=.8/200 | a=on/50 | b=on/50}'),
             ('advance', 200)],
            {'pad.left': (0, 0), 'pad.right': (.1, .3), 'pad.trigger': 0, 'pad.a': False}),
    Example('Humanoid: one hand and a sparse subset of 120 actuators',
            {'robot': {'hand': {'position': (0, 0, 0), 'grip': 0}, 'joint': [0]*120}},
            [('submit', 'let h=robot.hand'),
             ('submit', 'h{position~(.4,.2,.6)/200 | grip~.7/200} | robot.joint[2,8,41]#=(.2,-.1,.8)'),
             ('advance', 200)],
            {'robot.hand.position': (.4, .2, .6), 'robot.hand.grip': .7,
             'robot.joint[2,8,41]': (.2, -.1, .8), 'robot.joint[119]': 0}),
    Example('Contact-limited manipulation',
            {'grip': 0, 'force': 0},
            [('submit', 'until($force>=6)/300{grip~1/300} > settled!'), ('advance', 120),
             ('observe', 'force', 6), ('advance', 180)],
            {'grip': .4}, events=('settled',), inputs=('force',), event_count=1),
    Example('Drone: velocity lease, yaw, and a delayed camera event',
            {'vehicle': {'velocity': (0, 0, 0), 'yaw': 0}},
            [('submit', 'vehicle{velocity=0,1,0/200 | yaw~.5/200} | @100{camera!(exposure=.01;tag="survey")}'),
             ('advance', 200)],
            {'vehicle.velocity': (0, 0, 0), 'vehicle.yaw': .5}, events=('camera',), event_count=1),
    Example('Audio: crossfade two channels and mute a sparse group',
            {'mix': [{'gain': 1, 'mute': False}, {'gain': 0, 'mute': False},
                     {'gain': .5, 'mute': False}, {'gain': .5, 'mute': False}]},
            [('submit', 'mix[0].gain~0/500:smooth | mix[1].gain~1/500:smooth | mix[2:4].mute=on'),
             ('advance', 500)],
            {'mix[*].gain': (0, 1, .5, .5), 'mix[2:4].mute': (True, True)}),
    Example('Graphics: collection animation and nested object patch',
            {'layer': [{'opacity': 1}, {'opacity': 1}, {'opacity': 1}],
             'camera': {'exposure': 1, 'focus': {'distance': 3, 'auto': True}}},
            [('submit', 'layer[*].opacity~0/200 | camera:=(exposure=.5;focus=(distance=4))'),
             ('advance', 200)],
            {'layer[*].opacity': (0, 0, 0), 'camera.focus.auto': True, 'camera.focus.distance': 4}),
    Example('Fabrication: wait for heat, then follow a tool path',
            {'tool': {'temperature': 20, 'target': 20, 'position': (0, 0, 0)}},
            [('submit', 'tool.target=180 > when($tool.temperature>=175)/1000{tool.position~[(1,0,0)@100;(1,1,0)@200] > complete!}'),
             ('advance', 100), ('observe', 'tool.temperature', 180), ('advance', 200)],
            {'tool.position': (1, 1, 0), 'tool.target': 180}, events=('complete',),
            inputs=('tool.temperature',), event_count=1),
    Example('Fluidics: stop dispensing on a measured quantity',
            {'pump': {'a': 0, 'b': 0}, 'mass': 0},
            [('submit', 'dose: until($mass>=5)/500{pump{a=.2/500 | b=.1/500}} > sample!'),
             ('advance', 150), ('observe', 'mass', 5)],
            {'pump.a': 0, 'pump.b': 0}, events=('sample',), inputs=('mass',), event_count=1),
    Example('Feedback: periodically recompute a bounded velocity reference',
            {'target': (1, 1), 'measured': (0, 0), 'velocity': (0, 0)},
            [('submit', 'track: every 20/200{velocity=clamp(($target-$measured)*.5,-1,1)/20}'),
             ('advance', 40), ('observe', 'measured', (.5, .5)), ('advance', 20),
             ('submit', '^track')],
            {'velocity': (0, 0)}, inputs=('target', 'measured')),
    Example('Service control: structured request, readiness, and branching',
            {'service': {'ready': False, 'healthy': True, 'replicas': 1}},
            [('submit', 'request!(method=POST;path="/deploy";body=(image="model:v2";count=2)) > when($service.ready)/1000{if($service.healthy){service.replicas=2}else{rollback!}}'),
             ('advance', 100), ('observe', 'service.ready', True)],
            {'service.replicas': 2}, events=('request', 'rollback'),
            inputs=('service.ready', 'service.healthy'), event_count=1),
    Example('Lab acquisition: periodic pulses synchronized with samples',
            {'light': False, 'sensor': 0},
            [('submit', 'every 50/200{light=on/10 > sample!$sensor}'),
             ('advance', 20), ('observe', 'sensor', 7), ('advance', 180)],
            {'light': False}, events=('sample',), inputs=('sensor',), event_count=4),
]


def run(example):
    runtime = Runtime(example.state, events=example.events, inputs=example.inputs)
    for method, *args in example.steps:
        getattr(runtime, method)(*args)
    for path, expected in example.expected.items():
        actual = runtime.value(path)
        assert actual == normalize(expected), (example.name, path, actual, expected)
    assert len(runtime.events) == example.event_count, example.name
    assert all(h.status != 'failed' for h in runtime.handles.values()), example.name
    return runtime


if __name__ == '__main__':
    for example in EXAMPLES:
        runtime = run(example)
        print(f'PASS {example.name} ({runtime.now} ms, {len(runtime.events)} events)')
    print(f'{len(EXAMPLES)} examples passed through the same Runtime.')

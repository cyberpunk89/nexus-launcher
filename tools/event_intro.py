"""Render an event's moving intro with Blender (5.x), as numbered PNG frames:

    blender -b --python-exit-code 1 -P tools/event_intro.py -- MESHES OUT [--draft]
            [--frames A-B] [--step N] [--cpu]

One shot on the stage of tools/event_art.py: close on the ticket, its stub tears
off and flies past the lens, then the camera swings out while the lights come on.
The frames are transparent; the title and the fade to the page are the app's.
MESHES is the folder event_art.py reads. --frames renders a part, so a long
render can be done in pieces.
"""

import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import event_art as art  # noqa: E402

FPS, SECONDS = 30, 5.6
SIZE = (1600, 1000)
LENS, SENSOR = 45, 36
# When things happen, in seconds
TEAR, FREE = 1.0, 1.45                          # the stub starts to tear; it is off
SWING, SETTLED = 1.55, 4.3                      # the camera leaves the ticket; it has arrived
FOOT, HOUSE = 2.35, 3.05                        # the footlights, one by one; the big lights
SPOT = 0.95                                     # watts on the ticket
STUB = ('ticket.stub', 'ticket.stub_art')
SPIN = {'player': ('platter', 'mat', 'disc', 'label', 'label_sun', 'label_ink'),
        'gramophone': ('platter', 'mat', 'disc', 'label', 'label_sun', 'label_ink')}


def ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return t * t * t * (t * (6 * t - 15) + 10)


def ramp(t: float, start: float, length: float) -> float:
    return ease((t - start) / length)


def blend(a, b, k: float):
    return a + (b - a) * k


def camera_at(t: float, ticket: Vector, stage: Vector, wide: float) -> tuple:
    """Eye, target and focus distance: a slow push on the ticket, then one long arc."""
    k = ramp(t, SWING, SETTLED - SWING)
    late = max(0.0, t - SWING) / (SECONDS - SWING)
    near = 0.78 - 0.08 * ramp(t, 0, 1.6)
    dist = math.exp(blend(math.log(near), math.log(wide), k)) * (1.03 - 0.03 * late)
    yaw = blend(26 - 6 * ramp(t, 0, 1.6), -17, k) + 12 * late
    rise = blend(3, 10, k) + 9 * math.sin(math.pi * k)
    target = ticket.lerp(stage, ramp(t, SWING, (SETTLED - SWING) * 0.8))
    a, e = math.radians(yaw), math.radians(rise)
    eye = target + dist * Vector((math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e),
                                  math.sin(e)))
    return eye, target, dist


def stub_at(t: float, frame: Matrix) -> Matrix:
    """The stub's move, about the bottom of its perforation: peeled, then thrown."""
    k = ramp(t, TEAR, FREE - TEAR)
    s = max(0.0, t - FREE)
    peel = Matrix.Rotation(math.radians(-13 * k - 150 * s), 4, 'Z') \
        @ Matrix.Rotation(math.radians(-30 * k - 190 * s), 4, 'Y')
    go = Matrix.Translation((0.40 * s, 0.30 * s - 0.55 * s * s, 1.25 * s + 0.6 * s * s))
    return frame @ go @ peel @ frame.inverted()


def recoil_at(t: float, frame: Matrix) -> Matrix:
    """The ticket gives with the pull, then shivers back on its stand."""
    k, s = ramp(t, TEAR, FREE - TEAR), t - FREE
    if s > 0:
        k = math.exp(-7 * s) * math.cos(26 * s)
    lean = Matrix.Rotation(math.radians(-1.6 * k), 4, 'Z') @ Matrix.Rotation(math.radians(-3 * k), 4, 'Y')
    return frame @ lean @ frame.inverted()


def add_scraps(frame: Matrix, height: float) -> list:
    """Bits of card from the perforation: (object, start, speed, spin)."""
    rng = np.random.default_rng(15)
    out = []
    for i in range(22):
        mesh = bpy.data.meshes.new(f'scrap {i}')
        size = rng.uniform(0.002, 0.0055)
        angles = np.sort(rng.uniform(0, 2 * math.pi, 4))
        mesh.from_pydata([(size * math.cos(a), size * math.sin(a), 0) for a in angles], [],
                         [(0, 1, 2, 3)])
        color = '#e8692c' if i % 3 else '#f5ead6'
        mesh.materials.append(art.material({'name': 'scrap', 'material': 'Paper', 'color': color}, None))
        obj = bpy.data.objects.new(mesh.name, mesh)
        bpy.context.collection.objects.link(obj)
        start = Vector((0, rng.uniform(0, height), 0.004))
        speed = Vector((rng.uniform(-0.25, 0.5), rng.uniform(0.05, 0.55), rng.uniform(0.1, 0.7)))
        out.append((obj, start, speed, Vector(rng.uniform(-14, 14, 3))))
    return out


def riding(names) -> list:
    """The objects of these parts with the letters that stand on them, and where they rest."""
    return [(o, o.matrix_world.copy()) for o in bpy.data.objects
            if o.name in names or o.get('on') in names]


def key(target, path: str, value, frame: int, index: int = -1) -> None:
    if index < 0:
        setattr(target, path, value)
    target.keyframe_insert(path, frame=frame)


def key_turn(obj, turn, frame: int) -> None:
    """A rotation key on the same side as the last one: q and -q are the same turn,
    but the motion blur between them would go all the way round."""
    obj.rotation_mode = 'QUATERNION'
    turn = turn.copy()
    turn.make_compatible(obj.rotation_quaternion)
    key(obj, 'rotation_quaternion', turn, frame)


def sweep_bulbs(lo: float, hi: float):
    """The bulbs light from left to right: returns the socket to animate, 0..1."""
    mat = bpy.data.objects['bulbs'].data.materials[0]
    tree = mat.node_tree
    shader = next(n for n in tree.nodes if n.type == 'BSDF_PRINCIPLED')
    where, split = tree.nodes.new('ShaderNodeTexCoord'), tree.nodes.new('ShaderNodeSeparateXYZ')
    tree.links.new(where.outputs['Object'], split.inputs[0])
    level = tree.nodes.new('ShaderNodeValue')
    less = tree.nodes.new('ShaderNodeMath')
    less.operation = 'LESS_THAN'
    reach = tree.nodes.new('ShaderNodeMapRange')
    reach.inputs['To Min'].default_value, reach.inputs['To Max'].default_value = lo - 0.01, hi + 0.01
    tree.links.new(level.outputs[0], reach.inputs['Value'])
    tree.links.new(split.outputs['X'], less.inputs[0])
    tree.links.new(reach.outputs[0], less.inputs[1])
    glow = tree.nodes.new('ShaderNodeMath')
    glow.operation = 'MULTIPLY'
    glow.inputs[1].default_value = 9.0
    tree.links.new(less.outputs[0], glow.inputs[0])
    tree.links.new(glow.outputs[0], shader.inputs['Emission Strength'])
    return level.outputs[0]


def build(parts: list, cpu: bool):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.preferences.addon_enable(module='cycles')
    scene = bpy.context.scene
    art.reword(parts)
    for part in parts:
        art.add_part(part, 'on')
    art.add_lettering(parts)
    named = {p['name']: p for p in parts}
    points = np.concatenate([p['v'] for p in parts])
    lo, hi = points.min(0), points.max(0)
    mid, r = Vector((lo + hi) / 2), float(np.linalg.norm(hi - lo)) / 2
    objects = bpy.data.objects

    def lights(kind):
        before = set(objects)
        art.add_lights(parts, mid, r, kind)
        return [(o.data, o.data.energy, o.location.x) for o in objects if o not in before]
    night = lights('off')
    day = lights('on')
    house, foot = day[:3], sorted(day[3:], key=lambda x: x[2])
    card = np.concatenate([named[n]['v'] for n in ('ticket.card', *STUB)])
    ticket = Vector((card.min(0) + card.max(0)) / 2)
    art.add_light('AREA', ticket + Vector((-0.35, -0.75, 0.75)), ticket, SPOT, 0.12, (1, 0.9, 0.76))
    spot = bpy.context.collection.objects[-1].data
    spot.spread = math.radians(34)               # the ticket alone, the stage stays dark
    bulbs = sweep_bulbs(float(named['bulbs']['v'][:, 0].min()), float(named['bulbs']['v'][:, 0].max()))

    normal, right, up, _lo, _hi, at = art.face(named['ticket.stub'])
    frame = Matrix.Translation(at(0, 0)) @ Matrix(np.column_stack((right, up, normal)).tolist()).to_4x4()

    height = float(_hi[1] - _lo[1])
    scraps = add_scraps(frame, height)
    n2, right2, up2, _l, _h, at2 = art.face(named['ticket.card'])
    foot_frame = Matrix.Translation(at2(0.5, 0)) @ Matrix(np.column_stack((right2, up2, n2)).tolist()).to_4x4()
    bpy.context.view_layer.update()
    stub, card_parts = riding(STUB), riding(('ticket.card', 'ticket.letters', 'ticket.border'))
    turning = []
    for thing, pieces in SPIN.items():
        v = named[f'{thing}.disc']['v']
        turning.append((Vector((v.min(0) + v.max(0)) / 2), riding([f'{thing}.{p}' for p in pieces])))

    cam = bpy.data.cameras.new('camera')
    cam.lens, cam.sensor_width, cam.clip_end = LENS, SENSOR, 1000
    cam.dof.use_dof, cam.dof.aperture_fstop = True, 2.8
    eye = objects.new('camera', cam)
    bpy.context.collection.objects.link(eye)
    scene.camera = eye
    # Arrive with the stage at 84 % of the width and room for the title above it
    wide = float(hi[0] - lo[0]) / 0.84 * LENS / SENSOR + 0.35
    stage = Vector((mid.x, mid.y, mid.z + 0.12 * float(hi[2] - lo[2])))

    world = scene.world = bpy.data.worlds.new('world')
    world.use_nodes = True
    back = next(n for n in world.node_tree.nodes if n.type == 'BACKGROUND')
    back.inputs['Color'].default_value = (0.8, 0.85, 1, 1)

    for f in range(round(FPS * SECONDS) + 1):
        t = f / FPS
        pos, target, dist = camera_at(t, ticket, stage, wide)
        key(eye, 'location', pos, f)
        key_turn(eye, (target - pos).to_track_quat('-Z', 'Y'), f)
        key(cam.dof, 'focus_distance', dist, f)
        for move, things in ((stub_at(t, frame), stub), (recoil_at(t, foot_frame), card_parts)):
            for obj, rest in things:
                place, turn, _ = (move @ rest).decompose()
                key(obj, 'location', place, f)
                key_turn(obj, turn, f)
        for obj, _rest in stub:
            key(obj, 'hide_render', t > FREE + 0.95, f)
        s = t - TEAR - 0.25
        for obj, start, speed, spin in scraps:
            u = max(0.0, s)
            slow = (1 - math.exp(-2.2 * u)) / 2.2                   # paper soon loses its speed
            at_ = start + speed * slow - Vector((0, 0.55 * u * u, 0))
            key(obj, 'location', frame @ at_, f)
            key(obj, 'rotation_euler', spin * u, f)
            key(obj, 'hide_render', s <= 0 or u > 1.6, f)
        up_ = ramp(t, HOUSE, 0.55)
        for light, power, _x in house:
            key(light, 'energy', power * up_, f)
        for light, power, _x in night:
            key(light, 'energy', power * blend(0.16 + 0.5 * ramp(t, SWING, 0.9), 0.25, up_), f)
        for i, (light, power, _x) in enumerate(foot):
            key(light, 'energy', power * ramp(t, FOOT + i * 0.09, 0.16), f)
        key(spot, 'energy', SPOT * (1 - 0.85 * ramp(t, SWING + 0.3, 1.2)), f)
        key(bulbs, 'default_value', max(0.0, min(1.0, (t - FOOT) / 0.75)), f)
        key(back.inputs['Strength'], 'default_value', blend(0.008 + 0.03 * ramp(t, SWING, 0.9), 0.22, up_), f)
        turn = Matrix.Rotation(-3.49 * max(0.0, t - FOOT), 4, 'Z')              # 33 1/3 a minute
        for c, things in turning:
            for obj, rest in things:
                place, way, _ = (Matrix.Translation(c) @ turn @ Matrix.Translation(-c) @ rest).decompose()
                key(obj, 'location', place, f)
                key_turn(obj, way, f)

    return scene, ready(scene, cpu)


def ready(scene, cpu: bool) -> str:
    """A film's render settings; returns the graphics card's name, '' for the processor."""
    # The worn look is what costs time; over many samples and frames less will do
    for mat in bpy.data.materials:
        for node in mat.node_tree.nodes if mat.node_tree else ():
            if node.type in ('AMBIENT_OCCLUSION', 'BEVEL'):
                node.samples = 2
    scene.render.engine = 'CYCLES'
    scene.cycles.max_bounces = 5
    scene.cycles.device = 'CPU'
    device = '' if cpu else art.use_graphics_card(scene)
    scene.cycles.use_denoising = True
    scene.render.use_motion_blur, scene.render.motion_blur_shutter = True, 0.4
    scene.render.film_transparent = True
    scene.view_settings.view_transform = 'Standard'
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'
    scene.render.fps = FPS
    scene.render.use_persistent_data = True
    return device


def shoot(argv: list, build, seconds: float, usage: str) -> None:
    """The command line of a film: `build(parts, cpu)` gives the scene and the device."""
    def option(name, default):
        return argv[argv.index(name) + 1] if name in argv else default
    first, last = map(int, option('--frames', f'0-{round(FPS * seconds)}').split('-'))
    step, draft = int(option('--step', '1')), '--draft' in argv
    if len(argv) < 2 or argv[0].startswith('--'):
        sys.exit(usage)
    out = Path(argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    scene, device = build(art.load(Path(argv[0]).resolve()), '--cpu' in argv)
    scene.render.resolution_x, scene.render.resolution_y = (n // 2 if draft else n for n in SIZE)
    scene.cycles.samples = 24 if draft else 64
    for f in range(first, last + 1, step):
        scene.frame_set(f)
        scene.render.filepath = str(out / f'{f:04d}.png')
        bpy.ops.render.render(write_still=True)
    print(f'INTRO {first}-{last}: {out} on {device or "the processor"}')


if __name__ == '__main__':
    shoot(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [], build, SECONDS, __doc__)

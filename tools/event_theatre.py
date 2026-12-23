"""Render an event's Theatre intro with Blender (5.x), as numbered PNG frames:

    blender -b --python-exit-code 1 -P tools/event_theatre.py -- MESHES OUT [--draft]
            [--frames A-B] [--step N] [--cpu]

A light finds the record sleeve in the dark, the record glides out and turns, and
the camera follows it until it faces the lens, in the middle and RECORD of the
picture's height across. Nexus then moves it to where Theatre draws its own
record (gui/intro.py has the same number). Frames, options and MESHES are those
of event_intro.py.
"""

import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
import event_art as art  # noqa: E402
import event_intro as film  # noqa: E402
from event_intro import blend, key, key_turn, ramp  # noqa: E402

SECONDS = 5.2
RECORD = 0.78                                   # the record's height in the last picture
SLEEVE = ('sleeve.card', 'sleeve.sun', 'sleeve.arcs', 'sleeve.ink')
DISC = ('player.disc', 'player.label', 'player.label_sun', 'player.label_ink')
# When things happen, in seconds
EDGE, KEY = 0.1, 0.75                           # the rim of light; the sleeve is lit
OUT, CLEAR = 1.25, 2.75                         # the record leaves the sleeve; it is out
TURN, FACING = 1.8, 4.3                         # the camera goes to the record; it has arrived
SLIDE = 0.335                                   # metres to the right
TILT = -12                                      # degrees: the sleeve leans back a little


def upright(name: str, part: dict) -> Matrix:
    """Moves a flat part to the origin, facing the camera (-Y), its top up."""
    lo, hi = part['v'].min(0), part['v'].max(0)
    if name == 'player.disc':                   # it lies on the player, label up
        normal, right, up = (0, 0, 1), (1, 0, 0), (0, 1, 0)
        centre = Vector(((lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, hi[2]))
    else:
        normal, right, up, _lo, _hi, at = art.face(part)
        centre = at(0.5, 0.5)
    frame = Matrix.Translation(centre) @ Matrix(np.column_stack((right, up, normal)).tolist()).to_4x4()
    return Matrix(((1, 0, 0, 0), (0, 0, -1, 0), (0, 1, 0, 0), (0, 0, 0, 1))) @ frame.inverted()


def disc_at(t: float) -> Matrix:
    """The record: inside the sleeve, out to the right and a little forward, turning."""
    k = ramp(t, OUT, CLEAR - OUT)
    ahead = ramp(t, OUT + 0.7, FACING - OUT - 0.7)
    # it starts slowly, then keeps 33 1/3 a minute
    s = max(0.0, t - OUT)
    angle = 3.49 * (s - 0.8 * (1 - math.exp(-s / 0.8)))
    return Matrix.Translation((SLIDE * k, 0.012 - 0.16 * ahead, 0)) \
        @ Matrix.Rotation(angle - 0.55, 4, 'Y')


def sleeve_at(t: float) -> Matrix:
    """The sleeve gives a little with the pull, then stays behind."""
    k, away = ramp(t, OUT - 0.25, 0.9), ramp(t, TURN, FACING - TURN)
    return Matrix.Translation((-0.02 * k - 0.30 * away, 0.30 * away, -0.02 * away)) \
        @ Matrix.Rotation(math.radians(-4 * k - 14 * away), 4, 'Z')


def camera_at(t: float) -> tuple:
    """Eye, target: along the sleeve's edge first, then round to face the record."""
    k = ramp(t, 0.2, FACING - 0.2)
    turn = ramp(t, TURN - 0.5, FACING - TURN + 0.5)
    record = disc_at(t).to_translation()
    start = Vector((0.03 * ramp(t, 0, 2), 0, 0.035 - 0.03 * ramp(t, 0.4, 1.6)))
    target = start.lerp(record, turn)
    last = 0.300 / RECORD / (film.SENSOR * film.SIZE[1] / film.SIZE[0]) * film.LENS
    dist = blend(0.40, last, k) + 0.16 * math.sin(math.pi * k)
    yaw, rise = math.radians(blend(-46, 0, k)), math.radians(blend(-9, 0, k))
    return target + dist * Vector((math.sin(yaw) * math.cos(rise), -math.cos(yaw) * math.cos(rise),
                                   math.sin(rise))), target


def vinyl():
    """Blacker and glossier than the props' own: here the light on the grooves is the picture."""
    mat = bpy.data.materials.new('film vinyl')
    mat.use_nodes = True
    shader = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    shader.inputs['Base Color'].default_value = (0.006, 0.0055, 0.007, 1)
    shader.inputs['Roughness'].default_value = 0.22
    shader.inputs['Specular IOR Level'].default_value = 0.75
    return mat


def build(parts: list, cpu: bool):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.preferences.addon_enable(module='cycles')
    scene, objects = bpy.context.scene, bpy.data.objects
    art.reword(parts)
    parts = [p for p in parts if p['name'] in SLEEVE + DISC]
    named = {p['name']: p for p in parts}
    for part in parts:
        art.add_part(part, None)
    art.add_lettering(parts)
    bpy.context.view_layer.update()
    disc = objects['player.disc']
    disc.data.materials.clear()
    disc.data.materials.append(vinyl())
    only_disc = bpy.data.collections.new('the grooves')
    only_disc.objects.link(disc)
    lean = Matrix.Rotation(math.radians(TILT), 4, 'X')
    sets = []
    for names, main, move in ((SLEEVE, 'sleeve.card', sleeve_at), (DISC, 'player.disc', disc_at)):
        place = upright(main, named[main])
        sets.append((move, [(o, place @ rest) for o, rest in film.riding(names)]))

    def area(at, target, watts, size, color):
        art.add_light('AREA', at, target, watts, size, color)
        return bpy.context.collection.objects[-1]
    rake = area((-0.7, -0.05, 0.1), (0, 0, 0), 1, 0.06, (1.0, 0.70, 0.42))
    big = bpy.data.collections.new('the big print')     # the small letters' long shadows
    for obj, _rest in sets[0][1]:                       # would read as double print
        if obj.type != 'FONT' or obj.name.startswith('SHOWTIME'):
            big.objects.link(obj)
    rake.light_linking.blocker_collection = big
    lamp = area((-0.55, -0.75, 0.75), (0, 0, 0), 1, 0.22, (1.0, 0.92, 0.80))
    sweep = area((0.9, -0.7, 0.5), (0.3, 0, 0), 1, 0.10, (1.0, 0.80, 0.56))
    top = area((-0.10, -0.62, 0.62), (0.335, -0.15, 0), 1, 0.12, (1.0, 0.93, 0.84))
    low = area((0.80, -0.50, -0.42), (0.335, -0.15, 0), 1, 0.12, (1.0, 0.52, 0.24))
    face = area((0.25, -1.1, 0.5), (0.335, -0.15, 0), 1, 0.4, (1.0, 0.95, 0.88))
    only_label = bpy.data.collections.new('the label')
    for obj, _rest in sets[1][1]:
        if obj is not disc:
            only_label.objects.link(obj)
    face.light_linking.receiver_collection = only_label
    for light in (sweep, top, low):             # strong enough to burn out paper
        light.light_linking.receiver_collection = only_disc

    cam = bpy.data.cameras.new('camera')
    cam.lens, cam.sensor_width, cam.clip_start = film.LENS, film.SENSOR, 0.01
    cam.dof.use_dof, cam.dof.aperture_fstop = True, 4.0
    eye = objects.new('camera', cam)
    bpy.context.collection.objects.link(eye)
    scene.camera = eye
    world = scene.world = bpy.data.worlds.new('world')
    world.use_nodes = True
    back = next(n for n in world.node_tree.nodes if n.type == 'BACKGROUND')
    back.inputs['Color'].default_value = (0.8, 0.85, 1, 1)
    back.inputs['Strength'].default_value = 0.004

    for f in range(round(film.FPS * SECONDS) + 1):
        t = f / film.FPS
        stood = lean.lerp(Matrix.Identity(4), ramp(t, TURN, FACING - TURN))
        for move, things in sets:
            for obj, rest in things:
                place, way, _ = (stood @ move(t) @ rest).decompose()
                key(obj, 'location', place, f)
                key_turn(obj, way, f)
        pos, target = camera_at(t)
        target = stood @ target
        pos = pos + (target - camera_at(t)[1])
        key(eye, 'location', pos, f)
        key_turn(eye, (target - pos).to_track_quat('-Z', 'Y'), f)
        key(cam.dof, 'focus_distance', (target - pos).length, f)
        far = ramp(t, TURN, FACING - TURN - 0.3)
        # low along the card first, so only its raised print catches the light
        at = Vector((-0.55, -0.035 - 0.10 * ramp(t, 0.2, 1.4), 0.22 - 0.20 * ramp(t, 0, 1.6)))
        key(rake, 'location', at, f)
        key_turn(rake, (-at).to_track_quat('-Z', 'Y'), f)
        key(rake.data, 'energy', 5 * ramp(t, EDGE, 0.8) * (1 - 0.35 * ramp(t, KEY, 1.3) - 0.6 * far), f)
        key(lamp.data, 'energy', 4.2 * ramp(t, KEY, 1.3) * (1 - 0.15 * far), f)
        # a small warm light passes over the grooves
        a = blend(-0.5, 1.35, ramp(t, OUT, FACING - OUT + 0.6))
        at = Vector((0.33 + 0.9 * math.sin(a), -0.85 * math.cos(a) - 0.1, 0.45))
        key(sweep, 'location', at, f)
        key_turn(sweep, (Vector((0.3, 0, 0)) - at).to_track_quat('-Z', 'Y'), f)
        key(sweep.data, 'energy', 9 * ramp(t, OUT, 1.0), f)
        key(top.data, 'energy', 15 * ramp(t, TURN, 1.6), f)
        key(low.data, 'energy', 10 * ramp(t, TURN + 0.5, 1.6), f)
        key(face.data, 'energy', 9 * ramp(t, OUT + 0.4, 1.6), f)
        for obj, _rest in sets[0][1]:            # the sleeve is out of the last pictures
            key(obj, 'hide_render', t > FACING + 0.1, f)
    return scene, film.ready(scene, cpu)


if __name__ == '__main__':
    film.shoot(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [], build, SECONDS, __doc__)

"""Render an event's 3D props to transparent WebP images, with Blender (5.x):

    blender -b --python-exit-code 1 -P tools/event_art.py -- MESHES OUT [NAME ...] [--draft]

MESHES is a folder with props.npz and props.json: the model's named parts as
triangles in mm, each with a colour and a material (the model and these files
are the maintainer's, not in the repo). OUT gets NAME.webp for each scene in
SCENES, or only for the names given. --draft is small and quick.

Every image is original art. Nexus only shows the images: Blender is needed to
make them again, never to run the app.
"""

import json
import math
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

MM = 0.001
# name: (parts by prefix, None for all; camera yaw and height in degrees;
#        longest side in px; stage lights: on, off or None for a lone prop)
SCENES = {
    'stage-lit': (None, 0, 9, 1600, 'on'),
    'stage-dark': (None, 0, 9, 1600, 'off'),
    'sleeve': (('sleeve', 'crate'), -24, 12, 720, None),
    'player': (('player', 'radio'), -24, 22, 720, None),
    'mic': (('mic',), -18, 8, 720, None),
    'ticket': (('ticket', 'lacquer'), -20, 12, 720, None),
    'gramophone': (('gramophone', 'tansu'), -28, 16, 720, None),
}
METAL = {'360 brass': 0.28, '304 stainless': 0.22, '1018 steel': 0.45, 'Bronze': 0.4,
         'Aluminum': 0.35}
PAINTED = {'Tin': 0.25, 'Zinc': 0.3}            # enamel over metal
ROUGH = {'Felt': 0.95, 'Linen': 0.95, 'Fabric': 0.95, 'Rope': 0.95, 'Silk': 0.45,
         'Leather': 0.55, 'Vinyl': 0.3, 'Glass': 0.1, 'Cypress': 0.22, 'Walnut': 0.35}
COLOR = {'Vinyl': '#1b191d'}                    # the model's is lifted so its edges show
WARM = (1.0, 0.72, 0.42)


def linear(hex_color: str) -> tuple:
    out = []
    for i in (1, 3, 5):
        c = int(hex_color[i:i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return (*out, 1.0)


def material(part: dict, lights):
    kind, color = part['material'], COLOR.get(part['material'], part['color'])
    glows = part['name'] == 'bulbs' and lights == 'on'
    mat = bpy.data.materials.get(f'{kind} {color} {glows}')
    if mat:
        return mat
    mat = bpy.data.materials.new(f'{kind} {color} {glows}')
    mat.use_nodes = True
    node = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    put = node.inputs
    put['Base Color'].default_value = linear(color)
    put['Metallic'].default_value = 1.0 if kind in METAL else 0.0
    put['Roughness'].default_value = METAL.get(kind, PAINTED.get(kind, ROUGH.get(kind, 0.6)))
    if kind in PAINTED:
        put['Coat Weight'].default_value = 0.6
    if glows:
        put['Emission Color'].default_value = (*WARM, 1.0)
        put['Emission Strength'].default_value = 9.0
    return mat


def load(folder: Path) -> list:
    parts = json.loads((folder / 'props.json').read_text(encoding='utf-8'))
    data = np.load(folder / 'props.npz')
    for i, part in enumerate(parts):
        part['v'], part['f'] = data[f'v{i}'] * MM, data[f'f{i}']
    return parts


def add_part(part: dict, lights) -> None:
    mesh = bpy.data.meshes.new(part['name'])
    f = part['f']
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    mesh.vertices.add(len(part['v']))
    mesh.vertices.foreach_set('co', part['v'].ravel())
    mesh.loops.add(3 * len(f))
    mesh.loops.foreach_set('vertex_index', f.ravel())
    mesh.polygons.add(len(f))
    mesh.polygons.foreach_set('loop_start', np.arange(0, 3 * len(f), 3, dtype=np.int32))
    mesh.polygons.foreach_set('use_smooth', np.ones(len(f), dtype=bool))
    mesh.update(calc_edges=True)
    mesh.set_sharp_from_angle(angle=math.radians(32))
    mesh.materials.append(material(part, lights))
    bpy.context.collection.objects.link(bpy.data.objects.new(part['name'], mesh))


def add_light(kind: str, at, target, power: float, size: float, color=(1, 1, 1)) -> None:
    light = bpy.data.lights.new(kind, kind)
    light.energy, light.color = power, color
    if kind == 'AREA':
        light.size = size
    else:
        light.shadow_soft_size = size
    obj = bpy.data.objects.new(kind, light)
    obj.location = at
    obj.rotation_euler = (Vector(target) - Vector(at)).to_track_quat('-Z', 'Y').to_euler()
    bpy.context.collection.objects.link(obj)


def add_lights(parts: list, mid: Vector, r: float, lights) -> None:
    """A studio set scaled to the subject's radius `r`, or the stage's own lights."""
    def area(x, y, z, watts, size, color=(1, 1, 1)):
        add_light('AREA', mid + Vector((x, y, z)) * r, mid, watts * r * r, size * r, color)
    if lights == 'off':
        area(-2.0, -2.5, 2.4, 22, 2.0, (0.45, 0.58, 1.0))
        area(2.2, -0.5, 1.8, 14, 1.0, (0.55, 0.62, 1.0))
        return
    area(-1.8, -2.4, 2.2, 78, 1.2, (1.0, 0.93, 0.84))          # key
    area(2.6, -2.0, 0.8, 16, 2.4, (0.80, 0.87, 1.0))            # fill
    area(1.4, 1.6, 2.4, 85, 1.0, (1.0, 0.86, 0.68))            # rim
    if lights == 'on':
        for part in parts:
            if part['name'].startswith('lights['):
                lo, hi = part['v'].min(0), part['v'].max(0)
                add_light('POINT', ((lo[0] + hi[0]) / 2, hi[1] + 0.03, hi[2] + 0.04), mid, 1.5,
                          0.03, WARM)


def add_camera(points, mid: Vector, r: float, yaw: float, height: float, px: int) -> None:
    """A long lens on the subject, and a frame with the subject's own shape."""
    cam = bpy.data.cameras.new('camera')
    cam.lens, cam.clip_end = 85, 1000
    obj = bpy.data.objects.new('camera', cam)
    a, e = math.radians(yaw), math.radians(height)
    away = Vector((math.sin(a) * math.cos(e), -math.cos(a) * math.cos(e), math.sin(e)))
    obj.rotation_euler = (-away).to_track_quat('-Z', 'Y').to_euler()
    bpy.context.collection.objects.link(obj)
    turn = np.array(obj.rotation_euler.to_matrix().transposed())
    p = (points - np.array(mid)) @ turn.T                       # camera axes, z towards us
    dist = 6 * r
    s = p[:, :2] / (dist - p[:, 2:3])
    lo, hi = s.min(0), s.max(0)
    w, h = (hi - lo) * 1.03
    long = max(w, h)
    render = bpy.context.scene.render
    render.resolution_x, render.resolution_y = (round(px * w / long), round(px * h / long))
    cam.sensor_fit = 'HORIZONTAL' if w >= h else 'VERTICAL'
    cam.sensor_width = cam.sensor_height = long * cam.lens
    # Shift, not turn: the subject's middle in the frame without a new perspective
    cam.shift_x, cam.shift_y = (lo + hi) / 2 / long
    obj.matrix_world = Matrix.Translation(mid + away * dist) @ obj.rotation_euler.to_matrix().to_4x4()
    bpy.context.scene.camera = obj


def render(name: str, parts: list, out: Path, draft: bool) -> None:
    prefixes, yaw, height, px, lights = SCENES[name]
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.preferences.addon_enable(module='cycles')
    scene = bpy.context.scene
    used = [p for p in parts if prefixes is None
            or p['name'].split('.')[0].split('_')[0] in prefixes]
    for part in used:
        add_part(part, lights)
    points = np.concatenate([p['v'] for p in used])
    lo, hi = points.min(0), points.max(0)
    mid, r = Vector((lo + hi) / 2), float(np.linalg.norm(hi - lo)) / 2
    add_lights(used, mid, r, lights)
    add_camera(points, mid, r, yaw, height, px // 2 if draft else px)

    world = scene.world = bpy.data.worlds.new('world')
    world.use_nodes = True
    back = next(n for n in world.node_tree.nodes if n.type == 'BACKGROUND')
    back.inputs['Color'].default_value = (0.35, 0.45, 0.9, 1) if lights == 'off' else (1, 0.96, 0.9, 1)
    back.inputs['Strength'].default_value = 0.05 if lights == 'off' else 0.22
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'                 # AMD's HIP crashed on a Radeon (Blender 5.3)
    scene.cycles.samples = 48 if draft else 384
    scene.cycles.use_denoising = True
    scene.render.film_transparent = True
    scene.view_settings.view_transform = 'Standard'             # keeps the palette's colours
    image = scene.render.image_settings
    image.file_format, image.color_mode, image.quality = 'WEBP', 'RGBA', 86
    scene.render.filepath = str(out / f'{name}.webp')
    bpy.ops.render.render(write_still=True)
    size = (out / f'{name}.webp').stat().st_size
    print(f'ART {name}: {scene.render.resolution_x}x{scene.render.resolution_y}, '
          f'{size / 1000:.0f} kB')


def main(argv: list) -> None:
    draft = '--draft' in argv
    args = [a for a in argv if a != '--draft']
    if len(args) < 2 or set(args[2:]) - set(SCENES):
        sys.exit(__doc__)
    parts, out = load(Path(args[0]).resolve()), Path(args[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    for name in args[2:] or SCENES:
        render(name, parts, out, draft)


if __name__ == '__main__':
    main(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])

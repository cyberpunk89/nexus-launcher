"""Render an event's 3D props to transparent WebP images, with Blender (5.x):

    blender -b --python-exit-code 1 -P tools/event_art.py -- MESHES OUT [NAME ...] [--draft] [--cpu]

MESHES is a folder with props.npz and props.json: the model's named parts as
triangles in mm, each with a colour and a material (the model and these files
are the maintainer's, not in the repo). OUT gets NAME.webp for each scene in
SCENES, or only for the names given. --draft is small and quick;
--cpu keeps off the graphics card.

Every image is original art. Nexus only shows the images: Blender is needed to
make them again, never to run the app.
"""

import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Matrix, Vector

MM = 0.001
LABEL = ('player.label', 'player.label_sun', 'player.label_ink')
# name: (parts by prefix, None for all; camera yaw and height in degrees;
#        longest side in px; stage lights: on, off or None for a lone prop;
#        and maybe: without = parts left out, cut = parts that only punch a hole,
#        spins = the disc whose place in the picture goes to NAME.json,
#        flat = seen from straight above in its own colours)
SCENES = {
    'stage-lit': (None, 0, 9, 1600, 'on'),
    'stage-dark': (None, 0, 9, 1600, 'off'),
    'sleeve': (('sleeve', 'crate'), -24, 12, 720, None),
    'player': (('player', 'radio'), -24, 22, 720, None),
    # The player in layers, so the app can turn the record: everything but its label;
    # what stands in front of the record (arm, spindle); the label to turn; an empty sleeve
    'record-player': (('player',), -34, 30, 720, None,
                      {'without': LABEL, 'spins': 'player.disc'}),
    'record-player-front': (('player',), -34, 30, 720, None,
                            {'cut': ('player.disc', 'player.mat', 'player.platter', *LABEL)}),
    'record-label': (('player',), 0, 89.9, 256, None, {'only': LABEL, 'flat': True}),
    'record-sleeve': (('sleeve',), -26, 14, 560, None,
                      {'without': ('sleeve.stand', 'sleeve.disc', 'sleeve.label')}),
    'mic': (('mic',), -18, 8, 720, None),
    'ticket': (('ticket', 'lacquer'), -20, 12, 720, None),
    'gramophone': (('gramophone', 'tansu'), -28, 16, 720, None),
}
METAL = {'360 brass': 0.40, '304 stainless': 0.32, '1018 steel': 0.55, 'Bronze': 0.5,
         'Aluminum': 0.45}
PAINTED = {'Tin': 0.42, 'Zinc': 0.42}           # enamel over metal
ROUGH = {'Felt': 0.95, 'Linen': 0.95, 'Fabric': 0.95, 'Rope': 0.95, 'Silk': 0.45,
         'Leather': 0.6, 'Vinyl': 0.38, 'Glass': 0.1, 'Cypress': 0.4, 'Walnut': 0.5}
COLOR = {'Vinyl': '#1b191d'}                    # the model's is lifted so its edges show
WARM = (1.0, 0.72, 0.42)
# What rubbed edges show: bare wood, bare metal, paper going pale. (colour, how much)
WORN = {'Plywood': ('#d9b98c', 0.55), 'Oak': ('#c79a68', 0.45), 'Walnut': ('#c08a58', 0.45),
        'Pine': ('#e6c896', 0.5), 'Cypress': ('#6e2417', 0.5), 'Tin': ('#c9b27a', 0.5),
        'Zinc': ('#b9b4a8', 0.5), 'Leather': ('#b79c80', 0.4), 'Cardboard': ('#cdb894', 0.6),
        'ABS': ('#d8cdb8', 0.2), '360 brass': ('#ffe2a0', 0.5), '1018 steel': ('#a39a92', 0.4)}
FONT = Path(__file__).resolve().parent.parent / 'assets/fonts/oswald.ttf'
# Small lettering added here: (part it sits on, text, cap height in mm, place on the part's
# front face from bottom left as 0..1, colour). Dates and buttons a Sega fan may know;
# no names or logos.
LETTERING = [
    ('crate', '60-06-03', 22, (0.5, 0.068), '#2e3f6e'),              # the company's first day
    ('sleeve.card', 'SG-830715', 11, (0.83, 0.95), '#2e3f6e'),       # its first console
    ('ticket.card', 'No. 981127', 11, (0.5, 0.155), '#2e3f6e'),     # its last one
    ('radio_dial', 'A', 10, (0.235, 0.315), '#f5ead6'),               # three buttons
    ('radio_dial', 'B', 10, (0.5, 0.315), '#f5ead6'),
    ('radio_dial', 'C', 10, (0.765, 0.315), '#f5ead6'),
]

# The model's own words are in a typeface we have no licence note for: these parts
# lose their letters and get Oswald instead (assets/fonts, credited).
#   part: (reading direction, words cut out of its band, words beside it), words as
#   (text, height in mm, colour)
WORDS = {
    'sleeve.ink': (None, ('SHOWTIME', 38, '#f5ead6'),
                   ('AN EVENING ON STAGE   VOL. 1', 10, '#2e3f6e')),
    'player.label_ink': (20, ('SIDE A', 13, '#f5ead6'), ('STAGE 45', 7, '#2e3f6e')),
}
LETTER = 25                     # mm: a loose piece narrower than this is a letter


def linear(hex_color: str) -> tuple:
    out = []
    for i in (1, 3, 5):
        c = int(hex_color[i:i + 2], 16) / 255
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return (*out, 1.0)


def material(part: dict, lights):
    kind, color = part['material'], COLOR.get(part['material'], part['color'])
    glows = part['name'] == 'bulbs' and lights == 'on'
    own = part['name'] if part['name'] == 'sleeve.card' else ''
    mat = bpy.data.materials.get(f'{kind} {color} {glows}{own}')
    if mat:
        return mat
    mat = bpy.data.materials.new(f'{kind} {color} {glows}{own}')
    mat.use_nodes = True
    node = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    put = node.inputs
    put['Base Color'].default_value = linear(color)
    put['Metallic'].default_value = 1.0 if kind in METAL else 0.0
    put['Roughness'].default_value = METAL.get(kind, PAINTED.get(kind, ROUGH.get(kind, 0.6)))
    if kind in PAINTED:
        put['Coat Weight'].default_value = 0.2
    age(mat.node_tree, node, kind, part)
    if glows:
        put['Emission Color'].default_value = (*WARM, 1.0)
        put['Emission Strength'].default_value = 9.0
    return mat


def age(tree, node, kind: str, part: dict) -> None:
    """Used, not broken: uneven sheen, rubbed edges, a little dirt in the corners."""
    def new(kind_, **values):
        n = tree.nodes.new(kind_)
        for key, value in values.items():
            setattr(n, key, value)
        return n

    def math_(op, a, b, clamp=True):
        n = new('ShaderNodeMath', operation=op, use_clamp=clamp)
        for i, x in enumerate((a, b)):
            if isinstance(x, (int, float)):
                n.inputs[i].default_value = x
            else:
                tree.links.new(x, n.inputs[i])
        return n.outputs[0]

    def noise(scale, detail=4.0):
        n = new('ShaderNodeTexNoise')
        n.inputs['Scale'].default_value, n.inputs['Detail'].default_value = scale, detail
        tree.links.new(where.outputs['Object'], n.inputs['Vector'])
        return next(o for o in n.outputs if o.name in ('Fac', 'Factor'))

    def mix(fac, a, b):
        n = new('ShaderNodeMix', data_type='RGBA')
        put = {i.identifier: i for i in n.inputs}
        tree.links.new(fac, put['Factor_Float'])
        for key, x in (('A_Color', a), ('B_Color', b)):
            if isinstance(x, tuple):
                put[key].default_value = x
            else:
                tree.links.new(x, put[key])
        return next(o for o in n.outputs if o.identifier == 'Result_Color')

    where = new('ShaderNodeTexCoord')
    base = tuple(node.inputs['Base Color'].default_value)
    rough = node.inputs['Roughness'].default_value
    cloudy = noise(16)
    # handled patches: between 0.10 smoother and 0.14 duller
    tree.links.new(math_('ADD', math_('MULTIPLY', math_('SUBTRACT', cloudy, 0.45, False), 0.9, False),
                         rough), node.inputs['Roughness'])
    # faded and darker patches, about one part in ten
    dull = tuple(c * 0.72 for c in base[:3]) + (1.0,)
    color = mix(math_('MULTIPLY', math_('SUBTRACT', noise(9), 0.42), 1.5), base, dull)
    # dirt where two faces meet
    corner = new('ShaderNodeAmbientOcclusion', samples=8)
    corner.inputs['Distance'].default_value = 0.018
    dirt = math_('MULTIPLY', math_('SUBTRACT', 1.0, corner.outputs['AO']), 0.55)
    color = mix(dirt, color, linear('#2a1f18'))
    if kind in WORN:
        # an edge is where a rounded normal leaves the true one; noise breaks the line up
        pale, much = WORN[kind]
        soft, true = new('ShaderNodeBevel', samples=6), new('ShaderNodeNewGeometry')
        soft.inputs['Radius'].default_value = 0.007
        dot = new('ShaderNodeVectorMath', operation='DOT_PRODUCT')
        tree.links.new(soft.outputs[0], dot.inputs[0])
        tree.links.new(true.outputs['Normal'], dot.inputs[1])
        edge = math_('MULTIPLY', math_('SUBTRACT', 1.0, dot.outputs['Value']), 7.0)
        broken = math_('MULTIPLY', math_('SUBTRACT', noise(40, 6.0), 0.44), 7.0)
        color = mix(math_('MULTIPLY', math_('MULTIPLY', edge, broken), much), color, linear(pale))
    if part['name'] == 'sleeve.card':
        # the ring a record presses into its sleeve
        n, u, v, lo, hi, at = face(part)
        away = new('ShaderNodeVectorMath', operation='DISTANCE')
        tree.links.new(where.outputs['Object'], away.inputs[0])
        away.inputs[1].default_value = at(0.5, 0.5)
        off = math_('ABSOLUTE', math_('SUBTRACT', away.outputs['Value'], 0.138, False), 0, False)
        ring = math_('SUBTRACT', 1.0, math_('MULTIPLY', off, 260.0))
        color = mix(math_('MULTIPLY', math_('MULTIPLY', ring, cloudy), 0.55), color, linear('#a88f6c'))
    tree.links.new(color, node.inputs['Base Color'])


def face(part: dict) -> tuple:
    """A part's flat front: normal, right, up, its corners, and at(x, y) in 0..1."""
    a, b, c = (part['v'][part['f'][:, i]] for i in range(3))
    cross = np.cross(b - a, c - a)
    area = np.linalg.norm(cross, axis=1)
    keep = area > 1e-12
    n = cross[keep] / area[keep][:, None]
    front = n[:, 1] < -0.7
    key = np.round(n[front], 2)
    kinds, which = np.unique(key, axis=0, return_inverse=True)
    normal = kinds[np.bincount(which.ravel(), area[keep][front]).argmax()].astype(float)
    normal /= np.linalg.norm(normal)
    right = np.cross((0, 0, 1), normal)
    right /= np.linalg.norm(right)
    up = np.cross(normal, right)
    flat = part['f'][keep][front][(np.abs(key - normal) < 0.02).all(1)]
    p = part['v'][np.unique(flat)]
    out = (p @ normal).max()
    x, y = p @ right, p @ up
    lo, hi = np.array((x.min(), y.min())), np.array((x.max(), y.max()))

    def at(fx, fy):
        return Vector(normal * (out + 0.0003) + right * (lo[0] + (hi[0] - lo[0]) * fx)
                      + up * (lo[1] + (hi[1] - lo[1]) * fy))
    return normal, right, up, lo, hi, at


def add_text(text: str, height: float, color: str, at, right, up, normal, bold=0.0) -> None:
    curve = bpy.data.curves.new(text, 'FONT')
    curve.body, curve.font = text, bpy.data.fonts.load(str(FONT), check_existing=True)
    curve.align_x, curve.align_y = 'CENTER', 'CENTER'
    curve.size, curve.extrude = height * MM * 1.25, 0.0002
    curve.offset, curve.space_character = bold * height * MM, 1 + 4 * bold
    curve.materials.append(material({'name': text, 'material': 'Paint', 'color': color}, None))
    obj = bpy.data.objects.new(text, curve)
    obj.matrix_world = (Matrix.Translation(at)
                        @ Matrix(np.column_stack((right, up, normal)).tolist()).to_4x4())
    bpy.context.collection.objects.link(obj)


def reword(parts: list) -> None:
    """WORDS: the bands stay, filled in where letters were cut out of them; the
    letters go; the same words are set again in Oswald, centred where they were."""
    for part in parts:
        if part['name'] not in WORDS:
            continue
        turn, band_words, loose_words = WORDS[part['name']]
        if turn is None:
            normal, right, up, *_ = face(part)
        else:                                       # lies flat, read at `turn` degrees
            a = math.radians(turn)
            normal, right = np.array((0.0, 0, 1)), np.array((math.cos(a), math.sin(a), 0))
            up = np.cross(normal, right)
        mesh = bmesh.new()
        verts = [mesh.verts.new(p) for p in part['v']]
        for tri in part['f']:
            if len(set(tri.tolist())) == 3 and mesh.faces.get([verts[i] for i in tri]) is None:
                mesh.faces.new([verts[i] for i in tri])
        bmesh.ops.remove_doubles(mesh, verts=mesh.verts, dist=1e-6)
        pieces, seen = [], set()
        for v in mesh.verts:
            if v in seen:
                continue
            piece, todo = [], [v]
            seen.add(v)
            while todo:
                one = todo.pop()
                piece.append(one.co[:])
                for e in one.link_edges:
                    other = e.other_vert(one)
                    if other not in seen:
                        seen.add(other)
                        todo.append(other)
            pieces.append(np.array(piece))
        mesh.free()
        frame = np.column_stack((right, up, normal))
        bars = [p for p in pieces if np.ptp(p @ right) >= LETTER * MM]
        band = max(bars, key=lambda p: np.ptp(p @ up))
        lo, hi = (band @ frame).min(0), (band @ frame).max(0)
        letters = np.concatenate([
            p for p in pieces if np.ptp(p @ right) < LETTER * MM
            and not lo[1] < (p @ up).mean() < hi[1]]) @ frame
        lift = 0.04 * (hi[1] - lo[1])          # the old letters stand up through the band
        solid = bmesh.new()
        for p in bars:
            over = normal * lift if p is band else 0
            hull = [solid.verts.new(c) for c in p + over]
            bmesh.ops.convex_hull(solid, input=hull)
        bmesh.ops.delete(solid, geom=[v for v in solid.verts if not v.link_faces], context='VERTS')
        bmesh.ops.triangulate(solid, faces=solid.faces)
        solid.verts.index_update()
        part['v'] = np.array([v.co[:] for v in solid.verts])
        part['f'] = np.array([[v.index for v in f.verts] for f in solid.faces])
        solid.free()
        for (text, height, color), box, out in (
                (band_words, (lo, hi), lift + 0.0003),
                (loose_words, (letters.min(0), letters.max(0)), 0.0)):
            mid = (box[0] + box[1]) / 2
            mid[2] = box[1][2] + out
            add_text(text, height, color, Vector(frame @ mid), right, up, normal, bold=0.03)


def add_lettering(parts: list) -> None:
    for name, text, height, place, color in LETTERING:
        part = next((p for p in parts if p['name'] == name), None)
        if part is None:
            continue
        normal, right, up, lo, hi, at = face(part)
        add_text(text, height, color, at(*place), right, up, normal)


def use_graphics_card(scene) -> str:
    """Cycles on one dedicated graphics card; its name, or '' to stay on the processor.

    One card, never "all devices": with a Radeon and the processor's own graphics
    sharing the work, HIP ray tracing fails in the second scene of a run (memory
    fault, ROCm 10.2, Blender 5.3). It is off here: these scenes are faster without.
    """
    prefs = bpy.context.preferences.addons['cycles'].preferences
    for kind in ('OPTIX', 'CUDA', 'HIP', 'METAL', 'ONEAPI'):
        try:
            prefs.compute_device_type = kind
        except TypeError:                       # not in this build
            continue
        prefs.get_devices()
        processor = {d.name for d in prefs.devices if d.type == 'CPU'}
        card = next((d for d in prefs.devices if d.type == kind and d.name not in processor), None)
        if card is None:
            continue
        for d in prefs.devices:
            d.use = d == card
        if hasattr(prefs, 'use_hiprt'):
            prefs.use_hiprt = False
        scene.cycles.device = 'GPU'
        return card.name
    return ''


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


def spin_place(scene, disc, label) -> dict:
    """Where the record lies in the picture: the corners of the square around it
    (far left, far right, near right, near left) as shares of the width and
    height, and how much of the record the label covers."""
    from bpy_extras.object_utils import world_to_camera_view
    lo, hi = disc.min(0), disc.max(0)
    x, y, r = (lo[0] + hi[0]) / 2, (lo[1] + hi[1]) / 2, (hi[0] - lo[0]) / 2
    bpy.context.view_layer.update()
    corners = []
    for dx, dy in ((-r, r), (r, r), (r, -r), (-r, -r)):
        p = world_to_camera_view(scene, scene.camera, Vector((x + dx, y + dy, label[:, 2].max())))
        corners.append([round(p.x, 5), round(1 - p.y, 5)])
    return {'square': corners, 'label': round(float(np.ptp(label[:, 0]) / 2 / r), 4)}


def render(name: str, parts: list, out: Path, draft: bool, cpu: bool) -> None:
    prefixes, yaw, height, px, lights, *more = SCENES[name]
    more = more[0] if more else {}
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.preferences.addon_enable(module='cycles')
    scene = bpy.context.scene
    used = [p for p in parts if prefixes is None
            or p['name'].split('.')[0].split('_')[0] in prefixes]
    used = [p for p in used if p['name'] not in more.get('without', ())
            and p['name'] in more.get('only', (p['name'],))]
    used = [dict(p) for p in used]                  # reword changes them
    reword(used)
    for part in used:
        add_part(part, lights)
        bpy.data.objects[part['name']].is_holdout = part['name'] in more.get('cut', ())
    add_lettering(used)
    points = np.concatenate([p['v'] for p in used])
    lo, hi = points.min(0), points.max(0)
    mid, r = Vector((lo + hi) / 2), float(np.linalg.norm(hi - lo)) / 2
    if not more.get('flat'):
        add_lights(used, mid, r, lights)
    add_camera(points, mid, r, yaw, height, px // 2 if draft else px)

    world = scene.world = bpy.data.worlds.new('world')
    world.use_nodes = True
    back = next(n for n in world.node_tree.nodes if n.type == 'BACKGROUND')
    back.inputs['Color'].default_value = (0.35, 0.45, 0.9, 1) if lights == 'off' else (1, 0.96, 0.9, 1)
    back.inputs['Strength'].default_value = 0.05 if lights == 'off' else 0.22
    if more.get('flat'):
        back.inputs['Color'].default_value = (1, 1, 1, 1)
        back.inputs['Strength'].default_value = 1.0
    scene.render.engine = 'CYCLES'
    scene.cycles.device = 'CPU'
    device = '' if cpu else use_graphics_card(scene)
    scene.cycles.samples = 48 if draft else 384
    scene.cycles.use_denoising = True
    scene.render.film_transparent = True
    scene.view_settings.view_transform = 'Standard'             # keeps the palette's colours
    image = scene.render.image_settings
    image.file_format, image.color_mode, image.quality = 'WEBP', 'RGBA', 86
    scene.render.filepath = str(out / f'{name}.webp')
    bpy.ops.render.render(write_still=True)
    if 'spins' in more:
        disc = next(p for p in used if p['name'] == more['spins'])['v']
        label = np.concatenate([p['v'] for p in parts if p['name'] in LABEL])
        (out / f'{name}.json').write_text(json.dumps(spin_place(scene, disc, label)) + '\n',
                                          encoding='utf-8')
    size = (out / f'{name}.webp').stat().st_size
    print(f'ART {name}: {scene.render.resolution_x}x{scene.render.resolution_y}, '
          f'{size / 1000:.0f} kB on {device or "the processor"}')


def main(argv: list) -> None:
    draft = '--draft' in argv
    cpu = '--cpu' in argv
    args = [a for a in argv if a not in ('--draft', '--cpu')]
    if len(args) < 2 or set(args[2:]) - set(SCENES):
        sys.exit(__doc__)
    parts, out = load(Path(args[0]).resolve()), Path(args[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    for name in args[2:] or SCENES:
        render(name, parts, out, draft, cpu)


if __name__ == '__main__':
    main(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])

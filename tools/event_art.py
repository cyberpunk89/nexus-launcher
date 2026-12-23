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
#        flat = seen from straight above in its own colours,
#        sun = how much of the sleeve's sun is up over the band, 0..1)
SLEEVE = {'without': ('sleeve.stand', 'sleeve.disc', 'sleeve.label')}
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
    'record-sleeve': (('sleeve',), -26, 14, 560, None, SLEEVE),
    # The same sleeve with so many days to go: its sun rises to the whole one
    **{f'record-sleeve-{days}': (('sleeve',), -26, 14, 560, None,
                                 {**SLEEVE, 'sun': round(1 - days * 0.12, 2)})
       for days in range(1, 8)},
    'stage': (None, 0, 9, 1100, 'on'),              # Settings' banner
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

# The model's own words are in typefaces we have no licence note for: these parts
# lose their letters and get Oswald instead (assets/fonts, credited).
# Words cut out of a band, and words beside it:
#   part: (reading direction or None, band words, loose words), words as
#   (text, height in mm, colour)
WORDS = {
    'sleeve.ink': (None, ('SHOWTIME', 38, '#f5ead6'),
                   ('AN EVENING ON STAGE   VOL. 1', 10, '#2e3f6e')),
    'player.label_ink': (20, ('SIDE A', 13, '#f5ead6'), ('STAGE 45', 7, '#2e3f6e')),
    'gramophone.label_ink': (8, ('SIDE A', 11, '#f5ead6'), ('STAGE 78', 6, '#2e3f6e')),
}
# Words that stand on their part's front:
#   part: (text, the old letters' box in mm from the part's bottom left as
#   (left, right, bottom, top), letter spacing), in the part's own colour
STANDING = {
    'crate_ink': [('KURE', (0, 184, 55.8, 108.3), 1.08), ('No. 1929', (15, 168, 0, 29), 1.08)],
    'ticket.letters': [('ADMIT', (0, 228, 61, 115), 1.22), ('ONE', (42, 187, -1, 53), 1.22)],
    'ticket.border': [('GRAND STAGE  -  EVENING SHOW', (48, 220, 149.5, 157.8), 1.5)],
    'ticket.stub_art': [('ROW A', (11, 65, 60.8, 72.3), 1.12), ('15', (15, 60, 14, 52.5), 1.1)],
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


def add_text(text: str, height: float, color: str, at, right, up, normal, on: str,
             bold=0.0, spacing=1.0, thick=0.4) -> None:
    """Letters `height` mm high and `thick` mm deep around `at`; `on` is the part
    they belong to, kept on the object so they can move with it."""
    curve = bpy.data.curves.new(text, 'FONT')
    curve.body, curve.font = text, bpy.data.fonts.load(str(FONT), check_existing=True)
    curve.align_x, curve.align_y = 'CENTER', 'CENTER'
    curve.size, curve.extrude = height * MM * 1.25, thick * MM / 2
    curve.offset, curve.space_character = bold * height * MM, spacing + 4 * bold
    curve.materials.append(material({'name': text, 'material': 'Paint', 'color': color}, None))
    obj = bpy.data.objects.new(text, curve)
    obj['on'] = on
    obj.matrix_world = (Matrix.Translation(at)
                        @ Matrix(np.column_stack((right, up, normal)).tolist()).to_4x4())
    bpy.context.collection.objects.link(obj)


def loose_pieces(part: dict) -> np.ndarray:
    """For each triangle, which loose piece of the part it is in."""
    points, where = np.unique(np.round(part['v'], 7), axis=0, return_inverse=True)
    tris, root = where.ravel()[part['f']], list(range(len(points)))

    def find(i):
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i
    for a, b, c in tris.tolist():
        root[find(b)] = root[find(c)] = find(a)
    return np.array([find(a) for a in tris[:, 0].tolist()])


def reword(parts: list) -> None:
    """Take the model's own letters out and set the same words in Oswald, where they were."""
    for part in parts:
        if part['name'] in WORDS:
            reword_band(part)
        elif part['name'] in STANDING:
            restand(part)


def restand(part: dict) -> None:
    """STANDING: the letters inside each box go, new ones of the same height and depth come."""
    normal, right, up, *_ = face(part)
    frame = np.column_stack((right, up, normal))
    flat = part['v'] @ frame
    used = np.unique(part['f'])
    corner, piece = flat[used].min(0), loose_pieces(part)
    keep = np.ones(len(piece), dtype=bool)
    for text, box, spacing in STANDING[part['name']]:
        left, right_, low, high = (n * MM for n in box)
        letters = []
        for one in np.unique(piece):
            p = flat[np.unique(part['f'][piece == one])]
            lo, hi = p.min(0) - corner, p.max(0) - corner
            slack = 0.4 * MM
            if left - slack <= lo[0] and hi[0] <= right_ + slack \
                    and low - slack <= lo[1] and hi[1] <= high + slack:
                keep &= piece != one
                letters.append(p)
        letters = np.concatenate(letters)
        lo, hi = letters.min(0), letters.max(0)
        add_text(text, (hi[1] - lo[1]) / MM, part['color'], Vector(frame @ ((lo + hi) / 2)), right, up,
                 normal, part['name'], bold=0.02, spacing=spacing, thick=(hi[2] - lo[2]) / MM)
    part['f'] = part['f'][keep]


def reword_band(part: dict) -> None:
    """WORDS: the bands stay, filled in where letters were cut out of them; the
    letters go; the same words are set again, centred where they were."""
    turn, band_words, loose_words = WORDS[part['name']]
    if turn is None:
        normal, right, up, *_ = face(part)
    else:                                       # lies flat, read at `turn` degrees
        a = math.radians(turn)
        normal, right = np.array((0.0, 0, 1)), np.array((math.cos(a), math.sin(a), 0))
        up = np.cross(normal, right)
    piece = loose_pieces(part)
    pieces = [part['v'][np.unique(part['f'][piece == one])] for one in np.unique(piece)]
    frame = np.column_stack((right, up, normal))
    bars = [p for p in pieces if np.ptp(p @ right) >= LETTER * MM]
    band = max(bars, key=lambda p: np.ptp(p @ up))
    lo, hi = (band @ frame).min(0), (band @ frame).max(0)
    letters = np.concatenate([
        p for p in pieces if np.ptp(p @ right) < LETTER * MM
        and not lo[1] < (p @ up).mean() < hi[1]]) @ frame
    lift = 0.04 * (hi[1] - lo[1])              # the old letters stand up through the band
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
        add_text(text, height, color, Vector(frame @ mid), right, up, normal, part['name'], bold=0.03)


def lower_sun(parts: list, share: float) -> None:
    """Slide the sleeve's sun down its card until `share` of it is over the band,
    and take off what then lies under the middle of the band."""
    ink = next(p for p in parts if p['name'] == 'sleeve.ink')
    sun = next(p for p in parts if p['name'] == 'sleeve.sun')
    _n, right, up, *_ = face(next(p for p in parts if p['name'] == 'sleeve.card'))
    piece = loose_pieces(ink)
    pieces = [ink['v'][np.unique(ink['f'][piece == one])] for one in np.unique(piece)]
    band = max((p for p in pieces if np.ptp(p @ right) >= LETTER * MM), key=lambda p: np.ptp(p @ up))
    low, top = (band @ up).min(), (band @ up).max()
    piece = loose_pieces(sun)                   # the stripe under the band stays where it is
    under = [one for one in np.unique(piece) if (sun['v'][sun['f'][piece == one]] @ up).max() < low]
    stripe = sun['f'][np.isin(piece, under)]
    moved = sun['v'] - up * (((sun['v'] @ up).max() - top) * (1 - share))
    solid = bmesh.new()
    verts = [solid.verts.new(v) for v in moved]
    for tri in sun['f'][~np.isin(piece, under)].tolist():
        if len(set(tri)) == 3 and not solid.faces.get([verts[i] for i in tri]):
            solid.faces.new([verts[i] for i in tri])
    bmesh.ops.bisect_plane(solid, geom=[*solid.verts, *solid.edges, *solid.faces],
                           plane_co=Vector(up * (low + top) / 2), plane_no=Vector(up),
                           clear_inner=True)
    bmesh.ops.triangulate(solid, faces=solid.faces)
    solid.verts.index_update()
    kept = np.array([v.co[:] for v in solid.verts])
    faces = np.array([[v.index for v in f.verts] for f in solid.faces])
    solid.free()
    sun['v'] = np.concatenate([kept, sun['v']])
    sun['f'] = np.concatenate([faces, stripe + len(kept)])


def add_lettering(parts: list) -> None:
    for name, text, height, place, color in LETTERING:
        part = next((p for p in parts if p['name'] == name), None)
        if part is None:
            continue
        normal, right, up, lo, hi, at = face(part)
        add_text(text, height, color, at(*place), right, up, normal, name)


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
    if 'sun' in more:                               # before the band loses its letters
        lower_sun(used, more['sun'])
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

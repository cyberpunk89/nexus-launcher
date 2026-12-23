"""Turn the frames of tools/event_intro.py into the film Nexus plays:

    python3 tools/event_film.py FRAMES EVENT [--theatre] [--crf N]

Writes assets/events/EVENT/intro.webm (VP9, no sound) and intro.webp (its last
picture). The frames are laid on the event's own dark colour with a warm glow
behind the stage once the lights are up; the top and bottom fade into that
colour, so the film has no edge in a window of another shape. With --theatre the
frames are those of tools/event_theatre.py: they give theatre.webm, no picture,
and the glow is gone again before the record leaves the middle. Needs ffmpeg.
"""

import subprocess
import sys
from pathlib import Path

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QBrush, QColor, QImage, QLinearGradient, QPainter, QRadialGradient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from nexus import events  # noqa: E402

FPS = 30
LIGHTS, WARMING = 3.05, 0.9                   # when the big lights come on, and for how long
GLOW, EDGE = '#5a3a2c', 0.07
RECORD, RECORD_GONE = 0.9, 3.0                # Theatre's: the glow comes, and starts to go


def smooth(k: float) -> float:
    k = max(0.0, min(1.0, k))
    return k * k * (3 - 2 * k)


def compose(path: Path, t: float, dark: QColor, theatre: bool = False) -> QImage:
    frame = QImage(str(path))
    w, h = frame.width(), frame.height()
    out = QImage(w, h, QImage.Format.Format_RGB888)
    out.fill(dark)
    pt = QPainter(out)
    if theatre:
        k = 0.8 * smooth((t - RECORD) / 1.2) * (1 - smooth((t - RECORD_GONE) / 0.8))
    else:
        k = smooth((t - LIGHTS) / WARMING)
    if k:
        glow = QRadialGradient(QPointF(0, 0), 1)
        for i in range(9):
            r = i / 8
            c = QColor(GLOW)
            c.setAlphaF(0.24 * k * (1 - r * r) ** 1.5)
            glow.setColorAt(r, c)
        pt.save()
        pt.translate(w / 2, h * (0.5 if theatre else 0.64))
        pt.scale(w * 0.5, h * 0.55)
        pt.fillRect(-2, -2, 4, 4, QBrush(glow))
        pt.restore()
    pt.drawImage(0, 0, frame)
    clear = QColor(dark)
    clear.setAlpha(0)
    for a, b in ((0, h * EDGE), (h, h * (1 - EDGE))):
        fade = QLinearGradient(0, a, 0, b)
        fade.setColorAt(0, dark)
        fade.setColorAt(1, clear)
        pt.fillRect(0, int(min(a, b)), w, int(h * EDGE) + 1, QBrush(fade))
    pt.end()
    return out


def main(argv: list) -> None:
    if len(argv) < 2:
        sys.exit(__doc__)
    theatre = '--theatre' in argv
    name = 'theatre' if theatre else 'intro'
    crf = argv[argv.index('--crf') + 1] if '--crf' in argv else '30'
    frames = sorted(Path(argv[0]).glob('*.png'))
    ev = next(e for e in events.bundled() if e.key == argv[1])
    dark = QColor(next(t['base'] for t in ev.themes if t['key'] == ev.looks[0]['theme']))
    out = ROOT / 'assets/events' / ev.key
    first = compose(frames[0], 0, dark, theatre)
    w, h = first.width(), first.height()
    ffmpeg = subprocess.Popen(
        ['ffmpeg', '-y', '-loglevel', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{w}x{h}',
         '-r', str(FPS), '-i', '-', '-an', '-vf', 'scale=out_color_matrix=bt709:out_range=tv',
         '-colorspace', 'bt709', '-color_primaries', 'bt709', '-color_trc', 'bt709', '-color_range', 'tv',
         '-c:v', 'libvpx-vp9', '-crf', crf, '-b:v', '0', '-row-mt', '1', '-cpu-used', '1',
         '-pix_fmt', 'yuv420p', '-fflags', '+bitexact', '-map_metadata', '-1', str(out / f'{name}.webm')],
        stdin=subprocess.PIPE)
    for i, path in enumerate(frames):
        img = compose(path, i / FPS, dark, theatre)
        bits = img.constBits().asstring(img.sizeInBytes())
        line = img.bytesPerLine()
        ffmpeg.stdin.write(b''.join(bits[y * line:y * line + w * 3] for y in range(h)))
    ffmpeg.stdin.close()
    if ffmpeg.wait():
        sys.exit("ffmpeg failed")
    if not theatre:
        img.scaledToWidth(min(w, 1600), Qt.TransformationMode.SmoothTransformation).save(
            str(out / 'intro.webp'), 'WEBP', 86)
    for file in sorted(out.glob(f'{name}.web?')):
        print(f"{file.name}: {file.stat().st_size / 1000:.0f} kB")


if __name__ == '__main__':
    main(sys.argv[1:])

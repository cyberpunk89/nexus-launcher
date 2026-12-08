"""Build the theme events' bundled fonts (w-225). Needs fontTools (dev only;
Nexus itself never imports it).

- The Japanese subset: Noto Sans CJK JP (OFL 1.1) cut down to the glyphs the
  event files use (any CJK, kana or full-width character in a string value
  of nexus/data/events/*.toml) plus ネクサス, renamed "Noto Sans JP Subset"
  so it is never mistaken for an installed Noto face. Written to
  assets/fonts/noto-sans-jp-subset.ttf with OFL-noto-sans-jp.txt beside it
  (the OFL 1.1 text and the font's own copyright line).
- A Latin display face (OFL 1.1), given with --latin TTF STEM: subset to
  Latin (Basic Latin, Latin-1, general punctuation), all its weights kept,
  written to assets/fonts/<STEM>.ttf with OFL-<STEM>.txt. An event file
  names it with `font = "<STEM>"` (w-238: Vespers' grenze-gotisch).
  `--oswald TTF` is `--latin TTF oswald`, the default display face (w-225);
  theme.load_event_fonts falls back to the UI face while it is missing.
  --no-jp leaves the Japanese subset as it is.

    python tools/subset_event_fonts.py
    python tools/subset_event_fonts.py --source /path/NotoSansCJK-Regular.ttc
    python tools/subset_event_fonts.py --no-jp --oswald /path/Oswald[wght].ttf
    python tools/subset_event_fonts.py --no-jp --weight 700 \
        --latin /path/GrenzeGotisch[wght].ttf grenze-gotisch

Run it again after an event file gains Japanese text (tests check the name's
glyphs; the event's own strings are the author's to check).
"""

from __future__ import annotations

import argparse
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FONT_DIR = ROOT / 'assets' / 'fonts'
EVENTS = ROOT / 'nexus' / 'data' / 'events'
SOURCE = Path('/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc')
JP_FACE = 'Noto Sans CJK JP'
JP_NAME = 'Noto Sans JP Subset'
JP_OUT = FONT_DIR / 'noto-sans-jp-subset.ttf'
OSWALD_OUT = FONT_DIR / 'oswald.ttf'
ALWAYS = 'ネクサス・ー'          # the wordmark's kana, the middle dot and the long mark
LATIN = list(range(0x20, 0x7F)) + list(range(0xA0, 0x100)) + list(range(0x2010, 0x2028)) \
    + [0x20AC, 0x2122]

# The CJK ranges whose characters go into the subset.
CJK = ((0x3000, 0x303F),        # CJK punctuation
       (0x3040, 0x30FF),        # hiragana, katakana
       (0x31F0, 0x31FF),        # katakana extensions
       (0x3400, 0x4DBF),        # CJK extension A
       (0x4E00, 0x9FFF),        # CJK unified ideographs
       (0xFF00, 0xFFEF))        # full-width forms

OFL = """\
-----------------------------------------------------------
SIL OPEN FONT LICENSE Version 1.1 - 26 February 2007
-----------------------------------------------------------

PREAMBLE
The goals of the Open Font License (OFL) are to stimulate worldwide
development of collaborative font projects, to support the font creation
efforts of academic and linguistic communities, and to provide a free and
open framework in which fonts may be shared and improved in partnership
with others.

The OFL allows the licensed fonts to be used, studied, modified and
redistributed freely as long as they are not sold by themselves. The
fonts, including any derivative works, can be bundled, embedded,
redistributed and/or sold with any software provided that any reserved
names are not used by derivative works. The fonts and derivatives,
however, cannot be released under any other type of license. The
requirement for fonts to remain under this license does not apply
to any document created using the fonts or their derivatives.

DEFINITIONS
"Font Software" refers to the set of files released by the Copyright
Holder(s) under this license and clearly marked as such. This may
include source files, build scripts and documentation.

"Reserved Font Name" refers to any names specified as such after the
copyright statement(s).

"Original Version" refers to the collection of Font Software components as
distributed by the Copyright Holder(s).

"Modified Version" refers to any derivative made by adding to, deleting,
or substituting -- in part or in whole -- any of the components of the
Original Version, by changing formats or by porting the Font Software to a
new environment.

"Author" refers to any designer, engineer, programmer, technical
writer or other person who contributed to the Font Software.

PERMISSION & CONDITIONS
Permission is hereby granted, free of charge, to any person obtaining
a copy of the Font Software, to use, study, copy, merge, embed, modify,
redistribute, and sell modified and unmodified copies of the Font
Software, subject to the following conditions:

1) Neither the Font Software nor any of its individual components,
in Original or Modified Versions, may be sold by itself.

2) Original or Modified Versions of the Font Software may be bundled,
redistributed and/or sold with any software, provided that each copy
contains the above copyright notice and this license. These can be
included either as stand-alone text files, human-readable headers or
in the appropriate machine-readable metadata fields within text or
binary files as long as those fields can be easily viewed by the user.

3) No Modified Version of the Font Software may use the Reserved Font
Name(s) unless explicit written permission is granted by the corresponding
Copyright Holder. This restriction only applies to the primary font name as
presented to the users.

4) The name(s) of the Copyright Holder(s) and the Author(s) of the Font
Software shall not be used to promote, endorse or advertise any
Modified Version, except to acknowledge the contribution(s) of the
Copyright Holder(s) and the Author(s) or with their explicit written
permission.

5) The Font Software, modified or unmodified, in part or in whole,
must be distributed entirely under this license, and must not be
distributed under any other license. The requirement for fonts to
remain under this license does not apply to any document created
using the Font Software.

TERMINATION
This license becomes null and void if any of the above conditions are
not met.

DISCLAIMER
THE FONT SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO ANY WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT
OF COPYRIGHT, PATENT, TRADEMARK, OR OTHER RIGHT. IN NO EVENT SHALL THE
COPYRIGHT HOLDER BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY,
INCLUDING ANY GENERAL, SPECIAL, INDIRECT, INCIDENTAL, OR CONSEQUENTIAL
DAMAGES, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
FROM, OUT OF THE USE OR INABILITY TO USE THE FONT SOFTWARE OR FROM
OTHER DEALINGS IN THE FONT SOFTWARE.
"""


def _cjk(ch: str) -> bool:
    o = ord(ch)
    return any(a <= o <= b for a, b in CJK)


def _strings(v):
    if isinstance(v, str):
        yield v
    elif isinstance(v, dict):
        for x in v.values():
            yield from _strings(x)
    elif isinstance(v, list):
        for x in v:
            yield from _strings(x)


def glyphs(paths) -> set[str]:
    """The CJK characters in the string values of these event files, plus
    the wordmark's ネクサス. A file that doesn't parse is skipped."""
    out = set(ALWAYS)
    for p in paths:
        try:
            data = tomllib.loads(Path(p).read_text(encoding='utf-8'))
        except (OSError, tomllib.TOMLDecodeError) as e:
            print(f"skipped {p}: {e}", file=sys.stderr)
            continue
        for s in _strings(data):
            out.update(ch for ch in s if _cjk(ch))
    return out


def _font_index(source: Path, face: str) -> int:
    from fontTools.ttLib import TTCollection
    if source.suffix.lower() != '.ttc':
        return 0
    for i, f in enumerate(TTCollection(str(source)).fonts):
        if f['name'].getDebugName(1) == face:
            return i
    raise SystemExit(f"{source}: no face named {face!r}")


def _copyright(font) -> str:
    """The font's own notice, exactly as its name table has it: the
    copyright (ID 0, with any Reserved Font Name it states) and the
    trademark (ID 7), one per line."""
    lines = [(font['name'].getDebugName(i) or '').strip() for i in (0, 7)]
    return '\n'.join(x for x in lines if x)


def _rename(font, family: str):
    """A new family name everywhere it shows (IDs 1, 4, 6, 16, 18, 21)."""
    ps = family.replace(' ', '')
    for rec in list(font['name'].names):
        if rec.nameID in (1, 16, 18, 21):
            rec.string = family
        elif rec.nameID == 4:
            rec.string = family
        elif rec.nameID == 6:
            rec.string = ps
        elif rec.nameID == 3:
            rec.string = f"{ps};subset"


def _subset(source: Path, index: int, unicodes, out: Path, rename: str | None = None,
            weight: int | None = None) -> str:
    from fontTools import subset
    from fontTools.ttLib import TTFont
    font = TTFont(str(source), fontNumber=index, lazy=False)
    notice = _copyright(font)
    if weight and 'fvar' in font:               # one static weight: half the size
        from fontTools.varLib import instancer
        font = instancer.instantiateVariableFont(font, {'wght': weight}, updateFontNames=True)
    opts = subset.Options()
    opts.layout_features = ['*']
    opts.name_IDs = ['*']
    opts.name_languages = ['*']
    opts.notdef_outline = True
    opts.hinting = False                      # small; Qt's rasteriser does well without
    opts.drop_tables += ['DSIG']
    sub = subset.Subsetter(opts)
    sub.populate(unicodes=sorted(unicodes))
    sub.subset(font)
    if rename:
        _rename(font, rename)
    # Noto CJK is CFF-flavoured OpenType; it stays so (Qt reads it on every
    # platform), only the file name follows the asset names theme.py expects.
    out.parent.mkdir(parents=True, exist_ok=True)
    font.save(str(out))
    return notice


def _licence(path: Path, notice: str, extra: str = ''):
    head = notice + ('\n' + extra if extra else '') + '\n\n'
    path.write_text(head + OFL, encoding='utf-8')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    ap.add_argument('--source', type=Path, default=SOURCE,
                    help=f"Noto Sans CJK (.ttc or .otf; default {SOURCE})")
    ap.add_argument('--events', type=Path, default=EVENTS, help="the event files' folder")
    ap.add_argument('--oswald', type=Path, help="Oswald's .ttf: --latin TTF oswald")
    ap.add_argument('--latin', nargs=2, action='append', default=[], metavar=('TTF', 'STEM'),
                    help="a Latin display face (variable or one weight) as assets/fonts/STEM.ttf")
    ap.add_argument('--no-jp', action='store_true', help="leave the Japanese subset alone")
    ap.add_argument('--weight', type=int, help="--latin: keep this one weight of a variable face")
    a = ap.parse_args(argv)
    if not a.no_jp:
        chars = glyphs(sorted(a.events.glob('*.toml')))
        idx = _font_index(a.source, JP_FACE)
        notice = _subset(a.source, idx, {ord(c) for c in chars}, JP_OUT, rename=JP_NAME)
        _licence(FONT_DIR / 'OFL-noto-sans-jp.txt', notice,
                 f"Subset of {JP_FACE} (Noto Sans CJK), renamed \"{JP_NAME}\" by "
                 f"tools/subset_event_fonts.py. Glyphs: {''.join(sorted(chars))}")
        print(f"{JP_OUT.relative_to(ROOT)}: {len(chars)} characters, "
              f"{JP_OUT.stat().st_size / 1024:.1f} KB")
    latin = [(Path(t), stem) for t, stem in a.latin]
    if a.oswald:
        latin.insert(0, (a.oswald, 'oswald'))
    for ttf, stem in latin:
        latin_face(ttf, stem, weight=a.weight if stem != 'oswald' else None)


def latin_face(ttf: Path, stem: str, font_dir: Path = FONT_DIR, weight: int | None = None) -> Path:
    """`ttf` cut to LATIN as font_dir/<stem>.ttf, with OFL-<stem>.txt;
    `weight` keeps that one weight of a variable face."""
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,31}', stem):
        raise SystemExit(f"{stem!r}: the stem is [a-z0-9-] (an event's `font`)")
    out = font_dir / f"{stem}.ttf"
    notice = _subset(ttf, 0, set(LATIN), out, weight=weight)
    one = f", weight {weight} only" if weight else ""
    _licence(font_dir / f"OFL-{stem}.txt", notice,
             f"Latin subset of {Path(ttf).name}{one}, by tools/subset_event_fonts.py.")
    print(f"{out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}: "
          f"{out.stat().st_size / 1024:.1f} KB")
    return out


if __name__ == '__main__':
    main()

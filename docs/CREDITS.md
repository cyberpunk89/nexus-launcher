# Credits

Third-party assets bundled with Nexus, and their licences. The licence texts
sit beside the files in `assets/fonts/`.

## Fonts

| File | Font | Licence | Notes |
|---|---|---|---|
| `lexend.ttf` | Lexend, The Lexend Project Authors | SIL Open Font License 1.1 (`OFL-lexend.txt`) | The UI face. Also the stand-in display face while Oswald is not bundled. |
| `lucide.ttf` | Lucide icons, Lucide Icons and Contributors | ISC (`LICENSE-lucide`) | The icon face. |
| `nerd-symbols.ttf` | Symbols Nerd Font (two-glyph subset), Nerd Fonts | Nerd Fonts licensing: MIT and SIL OFL 1.1 (`LICENSE-nerd-symbols`) | Brand logos and filled shapes Lucide lacks. |
| `noto-sans-jp-subset.ttf` | Noto Sans CJK JP (subset). © 2014-2021 Adobe (http://www.adobe.com/). Noto is a trademark of Google Inc. | SIL Open Font License 1.1 (`OFL-noto-sans-jp.txt`) | Theme events only: ネクサス and the Japanese text in the event files. Renamed "Noto Sans JP Subset"; built by `tools/subset_event_fonts.py` from Noto Sans CJK. Loaded only while an event that draws Japanese is worn. |

Oswald (SIL OFL 1.1), the theme events' display face: not bundled yet; Lexend is used. `tools/subset_event_fonts.py --oswald` adds it with its licence.

## Sounds

`assets/sounds/*.wav` are made by `tools/make_sounds.py` (part of Nexus, MIT).

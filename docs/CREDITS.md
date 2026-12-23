# Credits

Third-party assets bundled with Nexus, and their licences. The font licence
texts sit beside the files in `assets/fonts/`.

## Fonts

| File | Font | Licence | Notes |
|---|---|---|---|
| `lexend.ttf` | Lexend, The Lexend Project Authors | SIL Open Font License 1.1 (`OFL-lexend.txt`) | The UI face. |
| `lucide.ttf` | Lucide icons, Lucide Icons and Contributors | ISC (`LICENSE-lucide`) | The icon face. |
| `nerd-symbols.ttf` | Symbols Nerd Font (two-glyph subset), Nerd Fonts | Nerd Fonts licensing: MIT and SIL OFL 1.1 (`LICENSE-nerd-symbols`) | Brand logos and filled shapes Lucide lacks. |
| `oswald.ttf` | Oswald, The Oswald Project Authors | SIL Open Font License 1.1 (`OFL-oswald.txt`) | Theme events only: the display face (headings, the wordmark). Latin subset (Basic Latin, Latin-1, general punctuation), all weights, built by `tools/subset_event_fonts.py`. Loaded only while an event is worn. |
| `noto-sans-jp-subset.ttf` | Noto Sans CJK JP (subset). © 2014-2021 Adobe (http://www.adobe.com/). Noto is a trademark of Google Inc. | SIL Open Font License 1.1 (`OFL-noto-sans-jp.txt`) | Theme events only: ネクサス and the Japanese text in the event files. Renamed "Noto Sans JP Subset"; built by `tools/subset_event_fonts.py` from Noto Sans CJK. Loaded only while an event that draws Japanese is worn. |
| `grenze-gotisch.ttf` | Grenze Gotisch, The Grenze Gotisch Project Authors (https://github.com/Omnibus-Type/Grenze-Gotisch). Grenze Gotisch is a trademark of Omnibus-Type. | SIL Open Font License 1.1 (`OFL-grenze-gotisch.txt`) | Theme events only: the Vespers event's display face (the wordmark, the countdown numeral). Latin subset, the Bold weight only, built by `tools/subset_event_fonts.py` from the google/fonts copy. Loaded only while Vespers is worn. |

## Theme event pictures

`assets/events/<event>/` holds pictures of original 3D models, rendered with
Blender by `tools/event_art.py` (part of Nexus, MIT). No game art. The words on
them are set in Oswald, listed above. An event's intro (`intro.webm`, a silent VP9
film, and `intro.webp`, its last picture) shows the same models:
`tools/event_intro.py` renders the frames, `tools/event_film.py` makes the film.
Theatre's own (`theatre.webm`) is made the same way with `tools/event_theatre.py`.

Their music (`intro.opus`, `theatre.opus`: "Last train") is original, composed in
`tools/event_music.py` (part of Nexus, MIT) and played by FluidSynth with the
FluidR3 GM sound font, © 2000-2002, 2008 Frank Wen, MIT licence. The sound font
itself is not part of Nexus.

## Theme event masks

`assets/masks/` holds small grey masks a theme event fills with its own
colours (`effects.mask_tile`). They are rasterised from the sources below by
`tools/event_masks.py` (resized, cropped, reduced to grey). No game art.

| File | Source | Author | Licence |
|---|---|---|---|
| `goo.png`, `drop.png` | "Dripping goo" icon, game-icons.net (https://game-icons.net/1x1/lorc/dripping-goo.html); cropped to its drips | Lorc | CC BY 3.0 (https://creativecommons.org/licenses/by/3.0/) |
| `raven.png` | "Raven" icon, game-icons.net (https://game-icons.net/1x1/lorc/raven.html) | Lorc | CC BY 3.0 |
| `candelabra.png` | "Lit candelabra" icon, game-icons.net (https://game-icons.net/1x1/lorc/lit-candelabra.html) | Lorc | CC BY 3.0 |
| `crown.png` | "Crown of thorns" icon, game-icons.net (https://game-icons.net/1x1/lorc/crown-of-thorns.html) | Lorc | CC BY 3.0 |
| `crack-light.png`, `crack-dense.png` | "Broken Glass beautiful Pattern", Wikimedia Commons; two cuts of the photo as masks | Thilina Alagiyawanna | CC0 1.0 |
| `stone.jpg` | "Castle Wall Slates", Poly Haven (https://polyhaven.com/a/castle_wall_slates), the 1k diffuse map in grey | Poly Haven | CC0 1.0 |
| `rose-window.png` | "Rose Window - Notre Dame", Openclipart | bnsonger47 | Public domain (CC0) |

Icons "Dripping goo", "Raven", "Lit candelabra" and "Crown of thorns" by Lorc, from
game-icons.net, licensed under CC BY 3.0. Changes: rasterised, cropped and
reduced to a grey mask. CC0 assets need no credit; they are listed anyway.
Still to come by hand, and credited here when they land: the FreeSVG "Red
Blood Drip Border" (CC0, would replace the drips cut from "Dripping goo") and
Kenney's Particle Pack smoke (CC0, for Theatre's fog; a painted fog stands in).

## Store logos

| File | Logo | Licence | Notes |
|---|---|---|---|
| `assets/stores/gog.svg` | GOG.com, from Simple Icons (`gogdotcom`) | CC0 1.0 | Settings › Accounts and keys, in plain white on dark themes and black on light ones. |
| `assets/stores/epic.svg` | Epic Games, from Simple Icons (`epicgames`) | CC0 1.0 | Same. |
| `assets/stores/gamedb.svg` | Game-db (The Backlog) heart mark | Nexus's own | Same. |

The logos are trademarks of their owners and are used only to name the store an account belongs to. Steam's logo comes from the Nerd Fonts glyph above, SteamGridDB's tile uses Lucide's grid icon.

## Sounds

`assets/sounds/*.wav` are made by `tools/make_sounds.py` (part of Nexus, MIT).

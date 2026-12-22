"""DLC picks for store games (w-249): the install question and Manage → DLC.

The rows come from the CLI (`--store-install … --dry-run --json` has a `dlc`
list; `--store-dlc … --list --json` the same plus what's installed). The
functions here are pure and tested without Qt; DlcForm is the one widget
both places show, and ask_dlc / ask_manage put it in the window's modal
(Theatre's too: it is the same Modal, at its scale)."""

import json
from pathlib import Path

from PyQt6.QtWidgets import QVBoxLayout, QWidget

from .fmt import fmt_bytes
from .gameinfo import dlc_summary as summary, dlc_wanted as wanted  # noqa: F401
from .theme import G, SP
from .widgets import label, TickList

# Why a row can't be ticked, in words.
NOTES = {'none': "nothing to install", 'platform': "no version for this system",
         'build': "couldn't read its files"}


def hint(game: dict) -> bool:
    """Whether a store game may have DLC worth asking about, from what the
    last store sync kept on disk (no network): GOG keeps every owned id, so
    more ids than games means DLC; Epic keeps its DLC with the game they
    belong to. Wrong now and then is fine: the question is only asked when
    the plan really has a DLC to tick."""
    try:
        src = game.get('source')
        if src == 'gog':
            from nexus.sources import gog
            cache = gog.owned_cache()
            return len(cache.get('owned_ids') or ()) > len(cache.get('games') or ())
        if src == 'epic':
            from nexus.sources import account
            cache = json.loads(Path(account.owned_path('epic')).read_text(encoding='utf-8'))
            item = str((game.get('epic') or {}).get('item') or '')
            return any(isinstance(d, dict) and (not item or str(d.get('main')) == item)
                       for d in cache.get('dlc') or ())
    except Exception:                                       # noqa: BLE001 - a hint only
        pass
    return False


def tickable(rows) -> list[dict]:
    return [r for r in rows or () if isinstance(r, dict) and r.get('state') == 'ok']


def size_of(row: dict) -> int:
    return int(row.get('download') or row.get('size') or 0)


def row_text(row: dict) -> str:
    size = size_of(row)
    return f"{row.get('name') or row.get('id')}  ·  {fmt_bytes(size)}" if size \
        else str(row.get('name') or row.get('id'))


def install_rows(plan: dict) -> list[tuple]:
    """TickList rows for an install plan: all ticked, the ones the plan
    leaves out unticked (`dlc_install` is what --dlc all would do)."""
    chosen = set(plan.get('dlc_install') or [str(r['id']) for r in tickable(plan.get('dlc'))])
    return [(str(r['id']), row_text(r), str(r['id']) in chosen and r.get('state') == 'ok',
             NOTES.get(r.get('state') or 'ok', '') if r.get('state') != 'ok' else '')
            for r in plan.get('dlc') or () if isinstance(r, dict) and r.get('id')]


def manage_rows(listing: list) -> list[tuple]:
    """TickList rows for Manage → DLC: ticked = installed. An installed one
    can always be unticked; one that is out can only be ticked when the
    store has something for it."""
    out = []
    for r in listing or ():
        if not isinstance(r, dict) or not r.get('id'):
            continue
        on = bool(r.get('installed'))
        note = '' if on or r.get('state') == 'ok' else NOTES.get(r.get('state'), '')
        text = row_text(r) + ("  ·  didn't install" if r.get('failed') and not on else '')
        out.append((str(r['id']), text, on, note))
    return out


def total(rows, ids) -> tuple[int, int]:
    """(download, disk) the ticked rows add."""
    pick = [r for r in rows or () if str(r.get('id')) in set(ids)]
    return sum(size_of(r) for r in pick), sum(int(r.get('need') or size_of(r)) for r in pick)


def install_footer(plan: dict, ids) -> str:
    rows = tickable(plan.get('dlc'))
    if not ids:
        return "No DLC — add them later from the game's Manage tab."
    down, _disk = total(rows, ids)
    n = len(ids)
    return f"{n} DLC" + (f" add {fmt_bytes(down)} to the download" if down else '')


def dlc_args(plan: dict, ids) -> list[str]:
    """The install flags for what was ticked: none for the default (all)."""
    every = [str(r['id']) for r in tickable(plan.get('dlc'))]
    ids = [i for i in every if i in set(ids)]
    if ids == every:
        return []
    return ['--dlc', ','.join(ids) if ids else 'none']


def change(listing: list, ticked) -> tuple[list[str], list[str]]:
    """(ids to add, ids to remove) from the Manage ticks against what is installed."""
    ticked = set(ticked)
    add = [str(r['id']) for r in listing if r.get('id') and str(r['id']) in ticked
           and not r.get('installed')]
    drop = [str(r['id']) for r in listing if r.get('id') and str(r['id']) not in ticked
            and r.get('installed')]
    return add, drop


def change_args(spec: str, add, drop) -> list[str]:
    """The `--store-dlc` command for a Manage → DLC Apply."""
    args = ['--store-dlc', spec]
    if add:
        args += ['--add', ','.join(add)]
    if drop:
        args += ['--remove', ','.join(drop)]
    return args


def change_footer(listing: list, ticked) -> str:
    add, drop = change(listing, ticked)
    bits = []
    if add:
        down, _ = total(listing, add)
        bits.append(f"Add {len(add)}" + (f" ({fmt_bytes(down)} to download)" if down else ''))
    if drop:
        bits.append(f"Remove {len(drop)}")
    return " · ".join(bits)


class DlcForm(QWidget):
    """The tick list and a line saying what the ticks add. `footer` makes
    that line from the ticked keys."""

    def __init__(self, rows: list[tuple], footer, intro: str = ''):
        super().__init__()
        self._footer = footer
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(SP['3'])
        if intro:
            v.addWidget(label(intro, "Muted", wrap=True))
        self.ticks = TickList("All DLC")
        self.ticks.set_rows(rows)
        self.ticks.changed.connect(self._sync)
        v.addWidget(self.ticks)
        self.line = label("", "Muted", wrap=True)
        v.addWidget(self.line)
        self._sync()

    def picked(self) -> list[str]:
        return self.ticks.ticked()

    def _sync(self):
        self.line.setText(self._footer(self.picked()))


def _wire(modal, form):
    """A tick refreshes the modal's primary, keeps a stray click on the
    scrim from dropping the picks, and fits the card to a folded list."""
    form.ticks.changed.connect(modal.refresh)
    form.ticks.changed.connect(modal.touched)
    form.ticks.changed.connect(modal.relayout)
    return modal


def ask_dlc(win, name: str, plan: dict, on_choice):
    """The install question: which DLC come along. `on_choice(ids)` runs on
    Install; Cancel (Esc) installs nothing."""
    form = DlcForm(install_rows(plan), lambda ids: install_footer(plan, ids),
                   f"You own these DLC for {name}. They install with the game.")
    return _wire(win.open_modal(f"Install {name}", form, "Install",
                                lambda: on_choice(form.picked()), width=520, glyph=G['puzzle'],
                                sub="Pick the DLC to install"), form)


def ask_manage(win, name: str, listing: list, spec: str, on_apply):
    """Manage → DLC as a modal (Theatre's "DLC…"): `on_apply(args)` gets the
    `--store-dlc` command's arguments."""
    form = DlcForm(manage_rows(listing), lambda ids: change_footer(listing, ids))

    def apply():
        add, drop = change(listing, form.picked())
        if add or drop:
            on_apply(change_args(spec, add, drop))
    return _wire(win.open_modal(f"{name}'s DLC", form, "Apply", apply, width=520,
                                glyph=G['puzzle'],
                                can_submit=lambda: any(change(listing, form.picked()))), form)

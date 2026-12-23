"""The window's collections: make, rename, recolour, move, pin, delete."""

from PyQt6.QtWidgets import QLineEdit, QVBoxLayout, QWidget

from nexus import categories, facets

from .common import COLLECTION_LOOK, COLLECTION_NAMES, MAX_COLLECTION_NAME
from .theme import G, SP


class CollectionsMixin:
    """Part of MainWindow (nexus/gui/window.py), which mixes it in; `self` is
    the window."""

    # ---- collections ----
    def _mirror_collections(self):
        """The names (in order) and looks, for what can't see prefs: menus,
        Home, Theatre."""
        COLLECTION_NAMES[:] = list(self.prefs.collections)
        COLLECTION_LOOK.clear()
        COLLECTION_LOOK.update({n: dict(v) for n, v in self.prefs.collection_look.items()})

    def _collections_changed(self):
        """After a collection was made, renamed, deleted, moved, recoloured,
        pinned or a game moved in or out: game dicts, chips, top-bar pins,
        Home, Theatre and the details panel."""
        self._mirror_collections()
        self._collections_stamp = getattr(self, '_collections_stamp', 0) + 1   # Ctrl+K's memo
        for g in self._games:
            g['collections'] = self.prefs.collections_of(g['slug'])
        self._home_sig = None                   # a new look or order redraws Home's rows
        gone = [v for v in self._facets.get('yours', ()) if v.startswith(categories.COL)
                and v[len(categories.COL):] not in self.prefs.collections]
        for v in gone:
            self._facets = facets.drop(self._facets, 'yours', v)
        if gone:
            self._save_library_state()
        self.apply_filter()
        self.facet_panel.refresh_looks()
        if self._theatre:
            self.theatre.set_facts(self._smart_facts())
            self.theatre.set_games([g for g in self._games if not g.get('hidden')])
        self._sync_selection()
        self._sync_cat_tabs()

    def ask_collection_name(self, title: str, initial: str, on_done, look: dict | None = None):
        """A collection's name and look in one modal (w-67): the text field
        (with a pad, A brings the on-screen keyboard over it), then its
        colour and icon (`look`, the current one when renaming). Nothing
        applies until Save: `on_done(name, {'color', 'icon'})`."""
        m = self._modal()
        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(int(SP['2'] * m.scale))
        ed = QLineEdit(initial)
        ed.setMaxLength(MAX_COLLECTION_NAME)
        ed.setMinimumHeight(int(40 * m.scale))
        ed.setAccessibleName("Collection name")
        lay.addWidget(ed)
        picker = CollectionLookPicker(look or {}, m.scale)
        lay.addWidget(picker)
        self.open_modal(title, body, "Save",
                        lambda: on_done(ed.text().strip(),
                                        {'color': picker.color, 'icon': picker.icon}),
                        glyph=G['collection'], can_submit=lambda: bool(ed.text().strip()))
        picker.picked.connect(m.touched)

    def _create_collection(self, cname, slug=None, look: dict | None = None):
        """Make `cname` (or find it), with `slug` in it; `look` is the new
        collection's colour and icon (one that already existed keeps its own)."""
        new = self.prefs.find_collection(cname) is None
        made = self.prefs.add_collection(cname)
        if made is None:
            return
        if slug and slug not in self.prefs.collections[made]:
            self.prefs.toggle_member(made, slug)
        if look and new and any(look.values()):
            self.prefs.set_collection_look(made, **look)
        self._collections_changed()
        g = self.game(slug) if slug else None
        self.toast(f"Added {g['display_name']} to “{made}”." if g else
                   f"Made the collection “{made}”.", 'success', None, 2500)

    def _manage_collection(self, cname, focus: str = ''):
        """A collection's sheet: rename, pin, move up / down, its colour and
        icon (picked inline, applied at once), delete. `focus` is the row to
        start on (Move up again after a move, for a run of presses)."""
        if cname not in self.prefs.collections:
            return
        sheet = self.theatre_sheet if self._theatre else self.sheet
        names = list(self.prefs.collections)
        i = names.index(cname)
        key = categories.COL + cname
        pinned = key in self.prefs.category_pins
        rows = [("Rename…", G['pencil'], lambda: self.ask_collection_name(
                    "Rename collection", cname,
                    lambda new, look: self._rename_collection(cname, new, look),
                    self.prefs.look_of(cname))),
                ("Unpin its Library tab" if pinned else "Pin as a Library tab",
                 G['pin_off' if pinned else 'pin'], lambda: self._pin_collection(cname, not pinned))]
        if i > 0:
            rows.append(("Move up", G['arrow_up'],
                         lambda: self._move_collection(cname, -1, sheet=True)))
        if i < len(names) - 1:
            rows.append(("Move down", G['arrow_down'],
                         lambda: self._move_collection(cname, 1, sheet=True)))
        picker = CollectionLookPicker(self.prefs.look_of(cname), sheet.scale)
        picker.picked.connect(lambda what, key: self._set_collection_look(cname, what, key))
        rows += [picker,
                 ("Delete collection", G['trash'], lambda: self.confirm(
                     f"Delete “{cname}”?", "Its games stay in your library — only the "
                     "collection goes.", "Delete collection",
                     lambda: self._delete_collection(cname)), 'danger')]
        texts = [r[0] for r in rows if isinstance(r, tuple)]
        n = len(self.prefs.collections.get(cname, []))
        sheet.choose(cname, rows, sub=f"{n} game{'s' if n != 1 else ''}",
                     focus=texts.index(focus) if focus in texts else 0)
        self._update_hints()

    def _move_collection(self, cname, delta, sheet=False):
        """Up (-1) or down (+1) one place: chips, menus, Home and Theatre
        follow. From the sheet it opens again on the same row, so A moves it
        on; at an end it lands on the other direction."""
        if self.prefs.move_collection(cname, delta):
            self._collections_changed()
        if sheet:
            names = list(self.prefs.collections)
            i = names.index(cname)
            up = delta < 0 and i > 0 or delta > 0 and i == len(names) - 1
            self._manage_collection(cname, "Move up" if up else "Move down")

    def _set_collection_look(self, cname, what, key):
        if self.prefs.set_collection_look(cname, **{what: key}):
            self._collections_changed()

    def _pin_collection(self, cname, on):
        """The sheet's Pin: the collection as a Library tab (w-118; the
        top-bar pins of w-52 are gone)."""
        key = categories.COL + cname
        if (key in self.prefs.category_pins) == on:
            return
        if on and self._pin_state(key) == 'full':
            self.toast(f"{categories.PIN_MAX} tabs are pinned — unpin one first.",
                       'warn', None, 4000)
            return
        self._toggle_pin(key)
        self.toast(f"“{cname}” is a Library tab now." if on else
                   f"Unpinned “{cname}”.", 'success' if on else 'info', None, 2500)

    def _rename_collection(self, old, new, look: dict | None = None):
        made = self.prefs.rename_collection(old, new)
        if made is None:
            self.toast(f"There's already a collection called “{new}”.", 'warn', None, 3500)
            return
        if look is not None:
            self.prefs.set_collection_look(made, **look)
        if categories.COL + old in self._facets.get('yours', ()):
            self._facets = facets.toggle(facets.drop(self._facets, 'yours', categories.COL + old),
                                         'yours', categories.COL + made)
            self._save_library_state()
        self._collections_changed()

    def _delete_collection(self, cname):
        self.prefs.delete_collection(cname)
        self._collections_changed()
        self.toast(f"Deleted the collection “{cname}”.", 'info', None, 2500)


# Siblings, imported last: they import this module too, and every use
# below is inside a method, so the cycle resolves at call time.
from .topbar import CollectionLookPicker  # noqa: E402

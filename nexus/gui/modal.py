"""The in-window modal (w-66): a centred card over a dimmed page for
anything that ends in one yes/no or one commit — every confirm(), a
collection's name and look, a game's name in the library, a shelf's rules
and Export settings (w-67). A child overlay like ActionSheet, never a
dialog (niri floats those). The header, the scrolling body and the footer
are built once; each open refills the body.

Mouse, keyboard and pad alike: Enter runs the focused button (from a text
field, the primary when allowed), Esc / B / ✕ cancel, Tab stays inside,
a click on the scrim cancels unless something was typed. A danger
question starts on Cancel, so a habitual A or Enter never confirms it."""

from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import (QAbstractButton, QApplication, QFrame, QHBoxLayout, QLineEdit,
    QPushButton, QScrollArea, QVBoxLayout, QWidget)

from .common import alive, MAX_COLLECTION_NAME
from .overlay import Overlay
from .theme import G, SP


class Modal(Overlay):
    """One per shell, like the sheets: the desk's and Theatre's (at
    THEATRE_SCALE). A new question while one is up replaces it; the first
    counts as cancelled."""
    closed = pyqtSignal()

    def __init__(self, parent: QWidget, scale: float = 1.0):
        super().__init__(parent)
        self.setObjectName("ModalScrim")
        self.scale = scale
        sc = self._sc
        self._width = 440
        self._on_primary = None
        self._can_submit = None
        self._typed = False                      # something was typed or picked: the scrim keeps it
        self._extra = None                       # the footer-left action's function
        self._start = None                       # where focus started (default_focus)
        self._kb = None                          # the on-screen keyboard typing for the field
        self.field: QLineEdit | None = None
        self.card = QFrame(self)
        self.card.setObjectName("Modal")
        lay = QVBoxLayout(self.card)
        m = sc(SP['5'])
        lay.setContentsMargins(m, m, m, m)
        lay.setSpacing(sc(SP['4']))
        head = QHBoxLayout()
        head.setSpacing(sc(SP['3']))
        self.badge = GlyphBadge(G['info'], 'dusk', sc(36))
        head.addWidget(self.badge, 0, Qt.AlignmentFlag.AlignTop)
        col = QVBoxLayout()
        col.setSpacing(sc(SP['0_5']))
        self.title = plain_label("", "SheetTitle", wrap=True)
        col.addWidget(self.title)
        self.sub = plain_label("", "ModalSub", wrap=True)
        col.addWidget(self.sub)
        head.addLayout(col, 1)
        self.btn_close = icon_button(G['close'], "Cancel (Esc)", sc(32), "Ghost")
        self.btn_close.clicked.connect(self._close_clicked)
        head.addWidget(self.btn_close, 0, Qt.AlignmentFlag.AlignTop)
        lay.addLayout(head)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        host = QWidget()
        self.body = QVBoxLayout(host)
        self.body.setContentsMargins(0, 0, 0, 0)
        self.body.setSpacing(sc(SP['3']))
        self.scroll.setWidget(host)
        lay.addWidget(self.scroll, 1)
        foot = QHBoxLayout()
        foot.setSpacing(sc(SP['2']))
        # Footer left: one more way out, such as Remove shelf (open's `extra`).
        self.btn_extra = QPushButton()
        self.btn_extra.setObjectName("Danger")
        self.btn_extra.setMinimumHeight(sc(36))
        self.btn_extra.clicked.connect(self._extra_clicked)
        self.btn_extra.hide()
        foot.addWidget(self.btn_extra)
        # Footer left, else: a quiet line (open's `note`: Make room's "Saves
        # are backed up…").
        self.note = plain_label("", "ModalSub", wrap=True)
        self.note.hide()
        foot.addWidget(self.note, 1)
        foot.addStretch()
        self.btn_cancel = QPushButton("Cancel")
        self.btn_cancel.setObjectName("Ghost")
        self.btn_cancel.clicked.connect(self._close_clicked)
        self.primary = QPushButton()
        self.primary.setObjectName("Primary")
        self.primary.clicked.connect(self._submit)
        for b in (self.btn_cancel, self.primary):
            b.setMinimumSize(sc(96), sc(36))
            foot.addWidget(b)
        lay.addLayout(foot)

    def _sc(self, v) -> int:
        return int(v * self.scale)

    # ---- open ----
    def open(self, title: str, body: QWidget | None, primary: str, on_primary, *,
             glyph: str = '', sub: str = '', danger: bool = False, can_submit=None,
             width: int = 440, text: str = '', extra: tuple | None = None,
             extra_danger: bool = True, focus: QWidget | None = None,
             cancel: str = "Cancel", note: str = '', badge: str | None = None,
             cancel_first: bool | None = None, primary_glyph: str = ''):
        """Show the modal. `body` (any widget, or None) becomes the modal's
        and is deleted when it closes; `text`, plain, explains above it.
        `on_primary()` runs once the modal has closed, so it may open
        another overlay. `can_submit()` says whether the primary is allowed
        (refresh() asks again; any QLineEdit in the body does on each edit).
        `extra` = (text, glyph, fn) puts a danger button at the footer's
        left (a plain Ghost one with `extra_danger=False`, such as Play
        together's Save as shelf): it cancels the modal, then runs `fn()`.
        Focus starts on Cancel when `cancel_first` (default: `danger`),
        else on `focus` (a widget in the body, when it is shown and
        enabled), else on the first text field, else on the primary.
        `cancel` and `primary` name the footer's buttons ('' hides one);
        `note` is a quiet line at the footer's left; `badge` the header
        badge's gradient (default: ember when `danger`, else dusk);
        `primary_glyph` an icon on the primary (Make room's trash)."""
        if self.isVisible():
            self._drop_keyboard()                # replaced: the first one is cancelled
        else:
            self._remember_focus()
        self._on_primary, self._can_submit = on_primary, can_submit
        self._typed, self._width = False, width
        self._extra = extra[2] if extra else None
        if extra:
            self.btn_extra.setText(amp(extra[0]))
            self.btn_extra.setObjectName("Danger" if extra_danger else "Ghost")
            self.btn_extra.style().unpolish(self.btn_extra)
            self.btn_extra.style().polish(self.btn_extra)
            if extra_danger:
                set_glyph_icon(self.btn_extra, extra[1], 15, 'danger', hover_role='on_accent')
            else:
                set_glyph_icon(self.btn_extra, extra[1], 15, 'subtext', hover_role='text')
        self.btn_extra.setVisible(bool(extra))
        self.btn_extra.setEnabled(True)          # a body may turn it off while open
        clear_layout(self.body)
        self.restate(title, sub, note=note, cancel=cancel, primary=primary,
                     glyph=glyph or G['warn' if danger else 'info'],
                     badge=badge or ('ember' if danger else 'dusk'), fit=False)
        parts = ([plain_label(text, "ModalText", wrap=True)] if text else []) \
            + ([body] if body is not None else [])
        for w in parts:
            self.body.addWidget(w)
            w.show()                             # now, not a pass later: focus may go there
        self.body.addStretch()
        self.scroll.setVisible(bool(parts))
        edits = [w for p in parts for w in ([p] if isinstance(p, QLineEdit) else [])
                 + p.findChildren(QLineEdit)]
        for ed in edits:
            ed.textChanged.connect(self.refresh)
            ed.textEdited.connect(self._edited)
        self.field = edits[0] if edits else None
        self.primary.setObjectName("DangerSolid" if danger else "Primary")
        self.primary.style().unpolish(self.primary)
        self.primary.style().polish(self.primary)
        if primary_glyph:
            set_glyph_icon(self.primary, primary_glyph, self._sc(16), 'on_accent',
                           hover_role='on_accent')
        else:
            self.primary.__dict__.pop('_glyph_spec', None)   # a theme change redraws none
            self.primary.setIcon(QIcon())
        self.refresh()
        chosen = focus if alive(focus) and focus.isEnabled() and not focus.isHidden() \
            else None
        first = danger if cancel_first is None else cancel_first
        self._start = (self.btn_cancel if first and cancel else
                       chosen or self.field or (self.primary if primary else self.btn_cancel))
        self.setGeometry(self.parentWidget().rect())
        self.ensurePolished()                    # the theme's sizes, before measuring
        self._place()
        self._cover()
        if self._start is self.field:
            self.field.selectAll()
        self._start.setFocus(Qt.FocusReason.TabFocusReason)

    def ask(self, title: str, text: str, yes: str, on_yes, danger: bool = True):
        """A yes/no question (MainWindow.confirm): `text` under the title,
        Cancel and `yes`."""
        self.open(title, None, yes, on_yes, text=text, danger=danger)

    def prompt(self, title: str, initial: str, ok: str, on_ok, text: str = '',
               max_len: int = MAX_COLLECTION_NAME):
        """A name: one text field, `ok` saves it (Enter too), Cancel drops
        it. `on_ok(name)` gets it stripped; an empty name can't be saved."""
        ed = QLineEdit(initial)
        ed.setMaxLength(max_len)
        ed.setMinimumHeight(self._sc(40))
        self.open(title, ed, ok, lambda: on_ok(ed.text().strip()), text=text,
                  glyph=G['pencil'], can_submit=lambda: bool(ed.text().strip()))

    def restate(self, title: str | None = None, sub: str | None = None, *,
                note: str | None = None, cancel: str | None = None,
                primary: str | None = None, glyph: str | None = None,
                badge: str | None = None, fit: bool = True):
        """New header or footer words while open, the body kept (Make room's
        picker becoming its progress). None leaves a part as it is; '' hides
        a sub, a note or a button."""
        if title is not None:
            self.title.setText(title)
        if sub is not None:
            self.sub.setText(sub)
            self.sub.setVisible(bool(sub))
        if note is not None:
            self.note.setText(note)
            self.note.setVisible(bool(note))
        for btn, text in ((self.btn_cancel, cancel), (self.primary, primary)):
            if text is not None:
                btn.setText(amp(text))
                btn.setVisible(bool(text))
        if glyph is not None or badge is not None:
            self.badge.glyph = glyph or self.badge.glyph
            self.badge.grad = badge or self.badge.grad
            self.badge.update()
        if fit:
            self.refresh()
            self.relayout()

    def refresh(self, *_):
        self.primary.setEnabled(self._allowed())

    def set_primary(self, text: str):
        """A new label for the primary while open (Play together's "Show 3
        games"), and whether it is allowed now."""
        self.primary.setText(amp(text))
        self.refresh()

    def _allowed(self) -> bool:
        return self._can_submit is None or bool(self._can_submit())

    def _edited(self, *_):
        self._typed = True

    def touched(self, *_):
        """Something other than a text field changed in the body (a combo,
        a pick): a stray click on the scrim no longer throws it away."""
        self._typed = True

    def relayout(self, *_):
        """The body grew or shrank while open (a rule added): fit the card
        to it again."""
        if self.isVisible():
            # Its layouts haven't heard yet (the change only posts a layout
            # request), and each layout item caches its widget's size hint:
            # drop both before measuring.
            host = self.scroll.widget()
            for w in (host, *host.findChildren(QWidget)):
                if w.layout() is not None:
                    w.layout().invalidate()
                    w.updateGeometry()
            self._place()

    def _place(self):
        """The card: centred, `width` (scaled) or narrower on a small window,
        as tall as its content up to 85 % of the window, the body scrolling
        beyond that."""
        pw, ph = self.width(), self.height()
        w = max(min(self._sc(self._width), pw - 2 * self._sc(SP['6'])), self._sc(240))
        self.card.setFixedWidth(w)
        lay = self.card.layout()
        m = lay.contentsMargins()
        inner = w - m.left() - m.right()
        bl = self.body
        body_h = bl.heightForWidth(inner) if bl.hasHeightForWidth() else bl.sizeHint().height()
        self.scroll.setFixedHeight(max(body_h, 0))
        h = lay.heightForWidth(w) if lay.hasHeightForWidth() else lay.sizeHint().height()
        top = int(ph * 0.85)
        if h > top:
            self.scroll.setFixedHeight(max(body_h - (h - top), self._sc(48)))
            h = top
        self.card.setGeometry((pw - w) // 2, max((ph - h) // 2, 0), w, h)

    def resizeEvent(self, ev):
        if self.isVisible():
            self._place()
        super().resizeEvent(ev)

    # ---- close ----
    def _submit(self):
        if self.isHidden() or not self._allowed():
            return
        fn = self._on_primary
        self._close(restore=True)
        if fn is not None:
            fn()

    def _close_clicked(self):
        self.cancel()

    def _extra_clicked(self):
        fn = self._extra
        self.cancel()
        if fn is not None:
            fn()

    def cancel(self, restore: bool = True):
        """Close without the primary: ✕, Cancel, Esc / B, the scrim, Theatre
        switched on or off."""
        if self.isHidden():
            return
        self._drop_keyboard()
        self._close(restore)

    def _close(self, restore: bool):
        self._on_primary = self._can_submit = self._extra = None
        # Focus goes back before the hide: hiding the focused button would
        # throw it to whatever is next (Theatre's drawer, w-60).
        self._restore_focus(restore)
        self._uncover()
        clear_layout(self.body)                  # deleteLater: on_primary can still read it
        self.field = self._start = None
        self.closed.emit()

    def back(self) -> bool:
        """Esc / B: the on-screen keyboard first, when it's typing for the
        field, then the modal. False when nothing was open."""
        if self.isHidden():
            return False
        if self._kb is not None and self._kb.isVisible():
            self._kb.close_search()
            return True
        self.cancel()
        return True

    # ---- focus and the pad ----
    def scope(self) -> QWidget:
        """Where the D-pad may go: the keyboard while it types, else here."""
        return self._kb if self._kb is not None and self._kb.isVisible() else self

    def default_focus(self) -> QWidget | None:
        """The widget it opened on (w-63: a deferred refocus lands there)."""
        if self._kb is not None and self._kb.isVisible():
            return self._kb.default_focus()
        if alive(self._start) and not self._start.isHidden() and self._start.isEnabled():
            return self._start
        chain = self._focusables()
        return chain[0] if chain else None

    def type_with(self, kb):
        """A on the field with a pad: `kb` (a TheatreSearch, over this
        modal) types the name; Done puts it in the field and focuses the
        primary, B drops it."""
        if self.field is None or self.isHidden():
            return
        self._kb = kb
        kb.open_entry(self.title.text(), self.field.text(), self._typed_in,
                      max_len=self.field.maxLength())

    def _typed_in(self, text: str):
        if self.field is None or self.isHidden():
            return
        self.field.setText(text)
        self._typed = True
        focus_and_reveal(self.primary if self.primary.isEnabled() else self.field)

    def keyboard_closed(self):
        """The keyboard went away (Done or B): focus back in the modal."""
        if self._kb is None:
            return
        self._kb = None
        if self.isVisible() and self.field is not None:
            focus_and_reveal(self.field)

    def _drop_keyboard(self):
        kb, self._kb = self._kb, None
        if kb is not None and kb.isVisible():
            kb.close_search()

    def _focusables(self) -> list[QWidget]:
        # isVisibleTo, not isHidden: a combo's list lives in its own hidden
        # popup and must not count (w-67). Bodies are shown when added.
        host = self.scroll.widget()
        body = [w for w in host.findChildren(QWidget)
                if w.isVisibleTo(host) and w.isEnabled()
                and w.focusPolicy() & Qt.FocusPolicy.TabFocus]
        return body + [b for b in (self.btn_extra, self.btn_cancel, self.primary,
                                   self.btn_close) if not b.isHidden() and b.isEnabled()]

    def focusNextPrevChild(self, next_: bool) -> bool:
        """Tab and Shift+Tab go round inside the card, never behind it."""
        chain = self._focusables()
        if chain:
            f = QApplication.focusWidget()
            i = chain.index(f) if f in chain else -1
            focus_and_reveal(chain[(i + (1 if next_ else -1)) % len(chain)])
        return True

    def keyPressEvent(self, ev):
        k = ev.key()
        f = QApplication.focusWidget()
        if k in (Qt.Key.Key_Escape, Qt.Key.Key_Back):
            self.back()
        elif k in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if isinstance(f, QLineEdit):
                self._submit()
            elif isinstance(f, QAbstractButton) and self.isAncestorOf(f) and f.isEnabled():
                f.click()
        # Every other key stops here: nothing reaches the page behind.
        ev.accept()

    def mousePressEvent(self, ev):
        if not self.card.geometry().contains(ev.position().toPoint()) and not self._typed:
            self.cancel()
        ev.accept()


# Siblings, imported last: they import this module too, and every use
# below is inside a method, so the cycle resolves at call time.
from .dashboard import GlyphBadge  # noqa: E402
from .input import focus_and_reveal  # noqa: E402
from .widgets import amp, clear_layout, icon_button, plain_label, set_glyph_icon  # noqa: E402

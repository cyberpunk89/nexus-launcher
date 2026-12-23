"""The index on the grid's right: a column of short names that jump to a part
of it. Sorted by name it is the A-Z strip (w-116), # for names that don't
start with a letter: letters with a game are lit and take focus (Tab, the
arrows, the pad), the others are dimmed and skipped. In any other order it
is the sections' short names (Week, Month, 2010s; w-268), all lit, the one
at the top of the view in the accent. A click or A emits `jump(name)`; the
window moves focus to that part's first tile, so a far row is built first."""

from PyQt6.QtCore import pyqtSignal, QRectF, Qt
from PyQt6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PyQt6.QtWidgets import QAbstractButton, QSizePolicy, QVBoxLayout, QWidget

from nexus.facets import letter_of

from .theme import FONTS, P, scaled

LETTERS = ('#',) + tuple(chr(c) for c in range(ord('A'), ord('Z') + 1))


def first_by_letter(names) -> dict[str, int]:
    """{letter: index of the first name under it} over names in shown order."""
    out: dict[str, int] = {}
    for i, n in enumerate(names):
        out.setdefault(letter_of(n), i)
    return out


class _Letter(QAbstractButton):
    """One letter or short name, painted (theme changes need no restyle)."""

    def __init__(self, letter: str, parent=None):
        super().__init__(parent)
        self.setText(letter)
        self.setAccessibleName(f"Jump to {letter}")
        self.setToolTip(f"Jump to {letter}")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Ignored)
        self.setMinimumHeight(1)
        self.current = False

    def paintEvent(self, _ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        on = self.isEnabled()
        if on and (self.underMouse() or self.hasFocus()):
            bg = QColor(P['accent'])
            bg.setAlpha(60)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(bg)
            d = min(self.width(), self.height())
            w = d if len(self.text()) == 1 else self.width()
            p.drawRoundedRect(QRectF((self.width() - w) / 2, (self.height() - d) / 2, w, d),
                              d / 2, d / 2)
        c = QColor(P['accent'] if self.current else P['text'] if on else P['muted'])
        if not on:
            c.setAlpha(110)
        p.setPen(c)
        f = QFont(FONTS.ui)
        f.setPixelSize(max(8, min(scaled(11), self.height() - 2)))
        f.setBold(on if len(self.text()) == 1 else self.current)
        p.setFont(f)
        p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())
        p.end()

    def enterEvent(self, ev):
        super().enterEvent(ev)
        self.update()

    def leaveEvent(self, ev):
        super().leaveEvent(ev)
        self.update()


class SectionIndex(QWidget):
    """The strip. `set_labels()` names its entries, the letters by default;
    `set_lit(names)` lights the ones that have a game (an unlit one is
    disabled, so focus and the pad pass it by)."""
    jump = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("LetterJump")
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(0, scaled(4), 0, scaled(4))
        self._lay.setSpacing(0)
        self.buttons: dict[str, _Letter] = {}
        self._look = None
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        self.set_labels()

    def set_labels(self, labels=LETTERS):
        """Letters share the whole height; a few names sit at the top."""
        labels = tuple(labels)
        look = (labels, scaled(11), FONTS.ui)              # Size and font set the widths
        if look == self._look:
            return
        self._look = look
        for b in self.buttons.values():
            b.hide()
            b.deleteLater()
        while self._lay.count():
            self._lay.takeAt(0)
        self.buttons = {}
        spread = labels == LETTERS
        f = QFont(FONTS.ui)
        f.setPixelSize(scaled(11))
        f.setBold(True)
        wide = max((QFontMetrics(f).horizontalAdvance(t) for t in labels), default=0)
        w = scaled(22) if spread else max(scaled(22), wide + scaled(10))
        for text in labels:
            b = _Letter(text, self)
            b.setFixedWidth(w)
            if not spread:
                b.setMaximumHeight(scaled(24))
                b.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Ignored)
            b.clicked.connect(lambda _=False, c=text: self.jump.emit(c))
            self._lay.addWidget(b, 1 if spread else 24)
            self.buttons[text] = b
            b.show()
        if not spread:
            self._lay.addStretch(1)
        self.setFixedWidth(w + scaled(4))

    def set_current(self, name: str | None):
        """The part at the top of the view."""
        for text, b in self.buttons.items():
            if b.current != (text == name):
                b.current = text == name
                b.update()

    def set_lit(self, letters):
        letters = set(letters)
        for ch, b in self.buttons.items():
            on = ch in letters
            if b.isEnabled() != on:
                b.setEnabled(on)
                b.update()

    def lit(self) -> list[str]:
        return [ch for ch, b in self.buttons.items() if b.isEnabled()]

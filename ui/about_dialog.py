"""
ui/about_dialog.py
────────────────────
Modal "About" dialog: app icon, name, a large info card (version,
author, license) and a Close button.
"""
from PyQt5.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QPushButton, QFrame,
)
from PyQt5.QtCore import Qt

from LessonCodePython.theme import C, F
from LessonCodePython.version import __version__
from ui.icons import python_logo_pixmap

# Rows of the info card: (label, value)
ABOUT_ROWS = (
    ("Version", __version__),
    ("Author", "Mr. Siev E"),
    ("License", "Nexus AI License"),
)


class AboutDialog(QDialog):
    """Read-only dialog showing app version, author, and license."""

    def __init__(self, parent=None):
        """Set up this widget's state and build its child widgets."""
        super().__init__(parent)
        self.setWindowTitle("About Nexus AI")
        # Drop the title-bar "?" context-help button (Windows adds it by
        # default to QDialog; it does nothing useful here).
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowContextHelpButtonHint)
        self.setFixedWidth(560)
        self.setStyleSheet(f"background:{C['bg_main']}; color:{C['text_primary']};")
        self._build()
        # Let the dialog's height follow its content's natural size
        # instead of a hand-guessed pixel value: font metrics differ
        # enough across OSes that a fixed height clips/overlaps content.
        self.adjustSize()
        self.setFixedHeight(self.sizeHint().height())

    def _build(self) -> None:
        """Lay out the icon, title, the info card, and the Close button."""
        root = QVBoxLayout(self)
        root.setContentsMargins(36, 28, 36, 30)
        root.setSpacing(4)
        root.setAlignment(Qt.AlignTop)

        icon_lbl = QLabel()
        icon_lbl.setPixmap(python_logo_pixmap(64))
        icon_lbl.setAlignment(Qt.AlignCenter)
        root.addWidget(icon_lbl)

        root.addSpacing(10)

        title = QLabel("Nexus AI")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(
            f"color:{C['brand_title']}; font-size:{F['title']+10}pt; font-weight:700; "
            f"background:transparent;"
        )
        root.addWidget(title)

        subtitle = QLabel("Python AI Assistant")
        subtitle.setAlignment(Qt.AlignCenter)
        subtitle.setStyleSheet(
            f"color:{C['text_secondary']}; font-size:{F['body']+1}pt; background:transparent;"
        )
        root.addWidget(subtitle)

        root.addSpacing(20)
        root.addWidget(self._info_card())
        root.addSpacing(24)

        close_btn = QPushButton("Close")
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setStyleSheet(
            f"QPushButton {{ background:{C['accent']}; color:white; "
            f"border:none; border-radius:10px; padding:12px 0; "
            f"font-size:{F['body']+1}pt; font-weight:600; }}"
            f"QPushButton:hover {{ background:{C['accent2']}; }}"
        )
        close_btn.clicked.connect(self.accept)
        root.addWidget(close_btn)

    def _info_card(self) -> QFrame:
        """The large rounded card: one row per (label, value), with a thin
        divider line between rows."""
        card = QFrame()
        card.setObjectName("infoCard")
        card.setStyleSheet(
            f"QFrame#infoCard {{ background:{C['bg_card']}; "
            f"border:1px solid {C['border']}; border-radius:14px; }}"
        )
        lay = QVBoxLayout(card)
        lay.setContentsMargins(26, 10, 26, 10)
        lay.setSpacing(0)

        for i, (label, value) in enumerate(ABOUT_ROWS):
            if i:
                lay.addWidget(self._divider())

            row = QHBoxLayout()
            row.setContentsMargins(0, 12, 0, 12)
            row.setSpacing(12)

            k = QLabel(label)
            k.setStyleSheet(
                f"color:{C['text_secondary']}; font-size:{F['body']+1}pt; "
                f"background:transparent; border:none;"
            )
            v = QLabel(value)
            v.setStyleSheet(
                f"color:{C['text_primary']}; font-size:{F['body']+1}pt; "
                f"font-weight:600; background:transparent; border:none;"
            )
            row.addWidget(k)
            row.addStretch(1)
            row.addWidget(v)
            lay.addLayout(row)

        return card

    @staticmethod
    def _divider() -> QFrame:
        """A 1px horizontal line in the theme's border color."""
        line = QFrame()
        line.setFixedHeight(1)
        line.setStyleSheet(f"background:{C['border']}; border:none;")

        return line

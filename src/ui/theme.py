"""Thème global de l'application : palette + feuille de style Qt.

Un seul point d'entrée, ``apply_theme(config)``, applique la feuille de style à
``QApplication`` — donc à toutes les fenêtres et tous les widgets, y compris
ceux créés plus tard. Les onglets qui ont besoin des couleurs de la palette
courante lisent ``current_palette()``.

La direction visuelle vient du mockup « Nova Labs » : fond très sombre, cartes
en relief léger, bordures blanches à faible opacité, rayons généreux, indigo
comme couleur d'action et cyan/violet en accents.
"""

from pathlib import Path

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

ASSETS = Path(__file__).parent.parent.parent / "assets"
_CHEVRON = (ASSETS / "chevron-down.svg").as_posix()
_CHEVRON_UP = (ASSETS / "chevron-up.svg").as_posix()

DARK = {
    "bg": "#0b0b0e",
    "bg_soft": "#121216",
    "card": "#17171c",
    "card_top": "#17171c",
    "disabled_text": "#bfc1cc",
    "border": "rgba(255,255,255,0.13)",
    "border_strong": "rgba(255,255,255,0.20)",
    "hover": "#202027",
    "text": "#ececf1",
    "muted": "#9698a3",
    "accent": "#6366f1",
    "accent2": "#22d3ee",
    "accent3": "#a855f7",
    "on_accent": "#ffffff",
    "selection": "rgba(99,102,241,0.30)",
    "row_alt": "rgba(255,255,255,0.025)",
    "danger": "#f87171",
    "success": "#34d399",
    "warning": "#fbbf24",
}

LIGHT = {
    "bg": "#f5f6fa",
    "bg_soft": "#ffffff",
    "card": "#ffffff",
    "card_top": "#ffffff",
    "disabled_text": "#7c8698",
    "border": "rgba(15,23,42,0.10)",
    "border_strong": "rgba(15,23,42,0.18)",
    "hover": "#eef1f8",
    "text": "#0f172a",
    "muted": "#64748b",
    "accent": "#6366f1",
    "accent2": "#0891b2",
    "accent3": "#a855f7",
    "on_accent": "#ffffff",
    "selection": "rgba(99,102,241,0.18)",
    "row_alt": "rgba(15,23,42,0.02)",
    "danger": "#dc2626",
    "success": "#059669",
    "warning": "#b45309",
}

_current = dict(DARK)


def _blend(color: str, other: str, amount: float) -> str:
    """Mélange deux couleurs hexadécimales (amount = part de `other`)."""
    try:
        a = [int(color[i:i + 2], 16) for i in (1, 3, 5)]
        b = [int(other[i:i + 2], 16) for i in (1, 3, 5)]
    except (TypeError, ValueError, IndexError):
        return color
    return "#{:02x}{:02x}{:02x}".format(
        *(round(x + (y - x) * amount) for x, y in zip(a, b)))


def build_palette(theme: str = "dark", accent: str = "", bg: str = "") -> dict:
    pal = dict(DARK if theme != "light" else LIGHT)
    if accent and accent.startswith("#") and len(accent) == 7:
        pal["accent"] = accent
        pal["accent3"] = _blend(accent, "#a855f7", 0.55)
        tint = _blend(accent, "#ffffff" if theme != "light" else "#000000", 0.22)
        pal["selection"] = tint
    if bg and bg.startswith("#") and len(bg) == 7:
        pal["bg"] = bg
    return pal


def _gradient(pal: dict, first: str = "accent", second: str = "accent3") -> str:
    return (f"qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            f"stop:0 {pal[first]}, stop:1 {pal[second]})")


def _solid(color: str) -> str:
    """`rgba(...)` tel quel, hexadécimal converti en rgba opaque.

    QPalette n'accepte pas les couleurs `rgba()` de Qt Style Sheets.
    """
    if color.startswith("rgba"):
        inner = color[color.index("(") + 1:color.rindex(")")]
        parts = [p.strip() for p in inner.split(",")]
        if len(parts) == 4:
            r, g, b = (int(p) for p in parts[:3])
            alpha = round(float(parts[3]) * 255)
            return QColor(r, g, b, alpha)
    return QColor(color)


def build_stylesheet(pal: dict, density: str = "comfortable") -> str:
    comfortable = density != "compact"
    pad_group = "14px 14px 12px 14px" if comfortable else "10px 9px 8px 9px"
    margin_group = "24px" if comfortable else "20px"
    pad_btn = "7px 16px" if comfortable else "5px 11px"
    pad_input = "5px 10px" if comfortable else "3px 7px"

    return f"""
QWidget {{
    color: {pal['text']};
}}
QMainWindow, QDialog, QTabWidget {{
    background: {pal['bg']};
}}
QLabel {{
    background: transparent;
    border: none;
}}
QLabel[hint="true"] {{
    color: {pal['muted']};
}}
QGroupBox {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 {pal['card_top']}, stop:1 {pal['card']});
    border: 1px solid {pal['border']};
    border-radius: 16px;
    margin-top: {margin_group};
    padding: {pad_group};
    font-weight: 700;
}}
QGroupBox[plain="true"] {{
    margin-top: 0;
}}
QGroupBox:hover {{
    border-color: {pal['accent']};
}}
QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 16px;
    padding: 0 8px;
    color: {pal['accent2']};
    background: transparent;
}}
QPushButton {{
    background: {pal['card']};
    color: {pal['text']};
    border: 1px solid {pal['border_strong']};
    border-radius: 10px;
    padding: {pad_btn};
}}
QPushButton:hover {{
    background: {pal['hover']};
    border-color: {pal['accent2']};
}}
QPushButton:pressed {{
    background: {_gradient(pal)};
    border-color: {pal['accent3']};
    color: {pal['on_accent']};
}}
QPushButton:default {{
    border-color: {pal['accent']};
}}
QPushButton:checked {{
    background: {pal['hover']};
    border-color: {pal['accent']};
    color: {pal['accent2']};
}}
QPushButton:disabled {{
    color: {pal['muted']};
    background: {pal['bg_soft']};
    border-color: {pal['border']};
}}
QPushButton[accent="true"] {{
    background: {_gradient(pal)};
    border: 1px solid {pal['accent3']};
    color: {pal['on_accent']};
    font-weight: 700;
}}
QPushButton[accent="true"]:hover {{
    background: {_gradient(pal, 'accent3', 'accent')};
}}
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {{
    background: {pal['bg_soft']};
    color: {pal['text']};
    border: 1px solid {pal['border']};
    border-radius: 10px;
    padding: {pad_input};
    selection-background-color: {pal['accent']};
    selection-color: {pal['on_accent']};
}}
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover,
QPlainTextEdit:hover, QTextEdit:hover {{
    border-color: {pal['border_strong']};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus,
QPlainTextEdit:focus, QTextEdit:focus {{
    border-color: {pal['accent']};
}}
QLineEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{
    color: {pal['disabled_text']};
    background: {pal['card']};
    border-color: {pal['border']};
}}
QComboBox::drop-down {{
    border: none;
    width: 26px;
    subcontrol-origin: padding;
    subcontrol-position: center right;
}}
QComboBox::down-arrow {{
    image: url({_CHEVRON});
    width: 11px;
    height: 7px;
}}
QComboBox QAbstractItemView {{
    background: {pal['card']};
    border: 1px solid {pal['border_strong']};
    border-radius: 12px;
    padding: 4px;
    selection-background-color: {pal['accent']};
    selection-color: {pal['on_accent']};
    outline: none;
}}
QSpinBox::up-button, QDoubleSpinBox::up-button {{
    subcontrol-origin: border;
    subcontrol-position: top right;
    width: 20px;
    border: none;
    border-left: 1px solid {pal['border']};
    border-top-right-radius: 10px;
    background: transparent;
}}
QSpinBox::down-button, QDoubleSpinBox::down-button {{
    subcontrol-origin: border;
    subcontrol-position: bottom right;
    width: 20px;
    border: none;
    border-left: 1px solid {pal['border']};
    border-bottom-right-radius: 10px;
    background: transparent;
}}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {{
    background: {pal['hover']};
}}
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {{
    image: url({_CHEVRON_UP});
    width: 9px;
    height: 6px;
}}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {{
    image: url({_CHEVRON});
    width: 9px;
    height: 6px;
}}
QTabWidget::pane {{
    border: none;
    background: transparent;
    top: -1px;
}}
QTabBar::tab {{
    background: transparent;
    color: {pal['muted']};
    padding: 12px 22px;
    margin-right: 6px;
    border: none;
    border-bottom: 3px solid transparent;
    font-weight: 700;
}}
QTabBar::tab:hover {{
    color: {pal['text']};
}}
QTabBar::tab:selected {{
    color: {pal['text']};
    border-bottom: 3px solid {pal['accent2']};
}}
QTableWidget, QTableView, QTreeWidget, QListWidget {{
    background: {pal['bg_soft']};
    alternate-background-color: {pal['row_alt']};
    border: 1px solid {pal['border']};
    border-radius: 12px;
    gridline-color: {pal['border']};
    selection-background-color: {pal['selection']};
    selection-color: {pal['text']};
}}
QTableWidget::item, QTreeWidget::item, QListWidget::item {{
    padding: 4px 6px;
}}
QTableWidget::item:hover, QTreeWidget::item:hover, QListWidget::item:hover {{
    background: {pal['hover']};
}}
QHeaderView::section {{
    background: transparent;
    color: {pal['muted']};
    border: none;
    border-bottom: 1px solid {pal['border']};
    padding: 7px 8px;
    font-weight: 700;
}}
QCheckBox, QRadioButton {{
    background: transparent;
    color: {pal['text']};
    spacing: 8px;
    /* Sans min-height, Qt calcule un sizeHint égal à la seule hauteur du
       texte et les libellés se retrouvent rognés en haut et en bas. */
    min-height: 22px;
    padding: 1px 0;
}}
QCheckBox::indicator, QRadioButton::indicator {{
    width: 16px;
    height: 16px;
    border: 1px solid {pal['border_strong']};
    background: {pal['bg_soft']};
}}
QCheckBox::indicator {{ border-radius: 5px; }}
QRadioButton::indicator {{ border-radius: 8px; }}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {{
    border-color: {pal['accent2']};
}}
QCheckBox::indicator:checked, QRadioButton::indicator:checked {{
    background: {_gradient(pal)};
    border-color: {pal['accent3']};
}}
QProgressBar {{
    background: {pal['bg_soft']};
    border: 1px solid {pal['border']};
    border-radius: 8px;
    text-align: center;
    min-height: 14px;
}}
QProgressBar::chunk {{
    background: {_gradient(pal, 'accent', 'accent2')};
    border-radius: 7px;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {pal['border_strong']};
    border-radius: 5px;
    min-height: 32px;
}}
QScrollBar::handle:vertical:hover {{
    background: {pal['accent']};
}}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: {pal['border_strong']};
    border-radius: 5px;
    min-width: 32px;
}}
QScrollBar::handle:horizontal:hover {{
    background: {pal['accent']};
}}
QScrollBar::add-line, QScrollBar::sub-line {{
    width: 0;
    height: 0;
}}
QScrollBar::add-page, QScrollBar::sub-page {{
    background: transparent;
}}
QToolTip {{
    background: {pal['card']};
    color: {pal['text']};
    border: 1px solid {pal['accent2']};
    padding: 6px 9px;
    border-radius: 8px;
}}
QMenu {{
    background: {pal['card']};
    border: 1px solid {pal['border_strong']};
    border-radius: 12px;
    padding: 6px;
}}
QMenu::item {{
    padding: 6px 22px;
    border-radius: 8px;
}}
QMenu::item:selected {{
    background: {pal['selection']};
    color: {pal['text']};
}}
QStatusBar {{
    background: {pal['bg_soft']};
    color: {pal['muted']};
    border-top: 1px solid {pal['border']};
}}
QSplitter::handle {{
    background: {pal['border']};
}}
"""


def _build_qpalette(pal: dict) -> QPalette:
    """Palette Qt : ce que la feuille de style ne colore pas (flèches natives,
    texte désactivé, placeholders, sélections) suit ces rôles."""
    qp = QPalette()
    roles = {
        QPalette.Window: pal["bg"],
        QPalette.WindowText: pal["text"],
        QPalette.Base: pal["bg_soft"],
        QPalette.AlternateBase: pal["card"],
        QPalette.Text: pal["text"],
        QPalette.Button: pal["card"],
        QPalette.ButtonText: pal["text"],
        QPalette.BrightText: pal["danger"],
        QPalette.Highlight: _solid(pal["accent"]),
        QPalette.HighlightedText: pal["on_accent"],
        QPalette.ToolTipBase: pal["card"],
        QPalette.ToolTipText: pal["text"],
        QPalette.PlaceholderText: pal["muted"],
        QPalette.Light: _solid(pal["border_strong"]),
        QPalette.Midlight: _solid(pal["border"]),
        QPalette.Mid: _solid(pal["border"]),
        QPalette.Dark: pal["bg"],
        QPalette.Shadow: pal["bg"],
    }
    for role, value in roles.items():
        qp.setColor(role, value if isinstance(value, QColor) else QColor(value))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        # Texte désactivé lisible : le gris « muted » passait pour du texte
        # effacé sur le sélecteur de profil ROCmFPX.
        qp.setColor(QPalette.Disabled, role, QColor(pal["disabled_text"]))
    return qp


def icon_tile(emoji: str, size: int = 26):
    """Tuile dégradée façon `.card .icon` du mockup."""
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QLabel
    pal = _current
    tile = QLabel(emoji)
    tile.setFixedSize(size, size)
    tile.setAlignment(Qt.AlignCenter)
    tile.setStyleSheet(
        "background: qlineargradient(x1:0, y1:0, x2:1, y2:1, "
        f"stop:0 {pal['accent']}, stop:1 {pal['accent2']});"
        f"border-radius: {max(6, size // 3)}px;"
        f"font-size: {max(11, int(size * 0.55))}px;")
    return tile


def card_header(title: str, emoji: str, stretch: bool = True):
    """En-tête de carte : tuile d'icône + titre, à défaut de `QGroupBox::title`
    qui ne peut pas contenir de widget."""
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget
    pal = _current
    row = QWidget()
    row.setStyleSheet("background: transparent;")
    lay = QHBoxLayout(row)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(10)
    lay.addWidget(icon_tile(emoji))
    label = QLabel(title)
    label.setStyleSheet(f"color: {pal['accent2']}; font-weight: 700; background: transparent;")
    lay.addWidget(label)
    if stretch:
        lay.addStretch(1)
    return row


def current_palette() -> dict:
    """Palette appliquée par le dernier ``apply_theme``."""
    return _current


def apply_theme(config) -> dict:
    """Construit et applique la feuille de style d'après la config."""
    global _current
    pal = build_palette(
        config.get("theme", "dark"),
        config.get("accent_color", ""),
        config.get("bg_color", ""),
    )
    _current = pal
    app = QApplication.instance()
    if app is not None:
        app.setPalette(_build_qpalette(pal))
        # La taille de police passe par le QFont de l'application et non par
        # la feuille de style : les sizeHint sont alors calculés avec la bonne
        # métrique, sinon les libellés se retrouvent rognés en hauteur.
        font = app.font()
        font.setPointSize(12 if config.get("ui_density", "comfortable") != "compact" else 11)
        app.setFont(font)
        app.setStyleSheet(build_stylesheet(pal, config.get("ui_density", "comfortable")))
    return pal

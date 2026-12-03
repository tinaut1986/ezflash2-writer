"""Colour themes: a dark and a light mode (or the system's, following it live) and an accent colour.

Every colour the app draws comes from here: the Qt palette, the style sheet, the usage bar and the table. The
categorical series are the reference dataviz palette, each mode's column validated against that mode's surface
(dark: all checks pass on #1e2024; light: three slots are under 3:1 on white, so a game is never told by colour
alone: its row in the table carries the same colour dot and its name, and the bar has a tooltip)."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QGuiApplication, QPalette

MODES = ('system', 'dark', 'light')
ACCENTS = ('blue', 'green', 'violet', 'orange')

COLORS = {
    'dark': {
        'window': '#16181b', 'card': '#1e2024', 'text': '#e6e8eb', 'muted': '#8c9198',
        'border': '#33373d', 'grid': '#17191c', 'grid_alt': '#1b1d21', 'header': '#24272c',
        'button': '#30343b', 'button_border': '#454a53', 'button_hover': '#3a3f47',
        'button_hover_border': '#5a606a', 'button_pressed': '#262a30',
        'disabled_bg': '#25282d', 'disabled_border': '#33373d', 'disabled_text': '#6b7078',
        'danger': '#ff8a80', 'danger_border': '#6b3434', 'danger_hover': '#3d2a2a', 'danger_hover_border': '#8a4343',
        'error': '#f07470', 'track': '#30343b', 'track_text': '#8b919a', 'placeholder': '#7d838c',
        'loader': '#6b7078', 'other': '#8b9099',
        'series': ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181', '#0ca30c', '#9085e9', '#e66767'],
    },
    'light': {
        'window': '#e9ecf0', 'card': '#ffffff', 'text': '#1d2025', 'muted': '#5c636d',
        'border': '#d0d5dc', 'grid': '#f7f8fa', 'grid_alt': '#eef1f4', 'header': '#e6e9ee',
        'button': '#f3f4f6', 'button_border': '#c5cbd3', 'button_hover': '#e7eaee',
        'button_hover_border': '#a9b0ba', 'button_pressed': '#dce0e5',
        'disabled_bg': '#f1f2f4', 'disabled_border': '#dde0e4', 'disabled_text': '#a1a7af',
        'danger': '#c62828', 'danger_border': '#e2a3a3', 'danger_hover': '#fbeaea', 'danger_hover_border': '#d27a7a',
        'error': '#c62828', 'track': '#e0e3e8', 'track_text': '#7a818b', 'placeholder': '#8a919b',
        'loader': '#8b919a', 'other': '#7a818b',
        'series': ['#2a78d6', '#eb6834', '#1baf7a', '#eda100', '#e87ba4', '#008300', '#6250d6', '#e34948'],
    },
}

# accent: (normal, hover, pressed) per mode; white text stays readable on each
ACCENT_COLORS = {
    'blue': {'dark': ('#2f81f7', '#4a93f8', '#2569cc'), 'light': ('#1f6fe0', '#3a82ea', '#1859b8')},
    'green': {'dark': ('#238a4f', '#2a9d5b', '#1c7342'), 'light': ('#1d7f47', '#239255', '#176a3b')},
    'violet': {'dark': ('#7a5ae0', '#8c6fe8', '#6547c6'), 'light': ('#6a48d8', '#7c5ee2', '#573abc')},
    'orange': {'dark': ('#c75a1c', '#d86a2a', '#a84a15'), 'light': ('#bd5418', '#cf6427', '#9e4513')},
}

_current = {'mode': 'dark', 'accent': 'blue'}


def system_mode():
    hints = QGuiApplication.styleHints()
    return 'light' if hints is not None and hints.colorScheme() == Qt.ColorScheme.Light else 'dark'


def resolve(mode):
    return system_mode() if mode == 'system' else mode if mode in COLORS else 'dark'


def c(name):
    """A colour of the current theme ('accent' too)."""
    if name == 'accent':
        return ACCENT_COLORS[_current['accent']][_current['mode']][0]
    return COLORS[_current['mode']][name]


def series():
    return COLORS[_current['mode']]['series']


def is_dark():
    return _current['mode'] == 'dark'


def _palette(t, accent):
    p = QPalette()
    for role, value in ((QPalette.Window, t['window']), (QPalette.WindowText, t['text']), (QPalette.Base, t['card']),
                        (QPalette.AlternateBase, t['grid_alt']), (QPalette.Text, t['text']),
                        (QPalette.Button, t['button']), (QPalette.ButtonText, t['text']),
                        (QPalette.Highlight, accent), (QPalette.HighlightedText, '#ffffff'),
                        (QPalette.Mid, t['border']), (QPalette.PlaceholderText, t['placeholder']),
                        (QPalette.ToolTipBase, t['card']), (QPalette.ToolTipText, t['text']),
                        (QPalette.Link, accent)):
        p.setColor(role, QColor(value))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        p.setColor(QPalette.Disabled, role, QColor(t['disabled_text']))
    return p


def _style(t, a):
    acc, hover, pressed = a
    return f"""
QWidget {{ font-size: 10pt; }}
QFrame#card {{ background: {t['card']}; border: 1px solid {t['border']}; border-radius: 10px; }}
QLabel#title {{ font-size: 13pt; font-weight: 600; }}
QLabel#muted {{ color: {t['muted']}; }}
QLabel#section {{ color: {t['muted']}; font-weight: 600; }}
QLabel#caption {{ color: {t['muted']}; font-size: 8pt; }}
QPushButton {{ padding: 6px 14px; border-radius: 6px; background: {t['button']}; border: 1px solid {t['button_border']};
              color: {t['text']}; }}
QPushButton:hover {{ background: {t['button_hover']}; border-color: {t['button_hover_border']}; }}
QPushButton:pressed {{ background: {t['button_pressed']}; }}
QPushButton:disabled {{ background: {t['disabled_bg']}; border-color: {t['disabled_border']}; color: {t['disabled_text']}; }}
QPushButton#primary {{ background: {acc}; color: white; border: 1px solid {acc}; font-weight: 600; }}
QPushButton#primary:hover {{ background: {hover}; border-color: {hover}; }}
QPushButton#primary:pressed {{ background: {pressed}; }}
QPushButton#primary:disabled {{ background: {t['disabled_bg']}; border-color: {t['disabled_border']}; color: {t['disabled_text']}; }}
QPushButton#danger {{ color: {t['danger']}; border-color: {t['danger_border']}; }}
QPushButton#danger:hover {{ background: {t['danger_hover']}; border-color: {t['danger_hover_border']}; }}
QPushButton#danger:disabled {{ color: {t['disabled_text']}; border-color: {t['disabled_border']}; }}
QProgressBar {{ border: none; border-radius: 4px; background: {t['track']}; min-height: 22px; text-align: center;
               color: {t['text']}; font-weight: 600; }}
QProgressBar::chunk {{ background: {acc}; border-radius: 4px; }}
QTableWidget {{ background: {t['grid']}; alternate-background-color: {t['grid_alt']}; border: 1px solid {t['border']};
               border-radius: 8px; gridline-color: transparent; selection-background-color: {acc};
               selection-color: white; }}
QHeaderView::section {{ border: none; border-bottom: 1px solid {t['border']}; padding: 6px; font-weight: 600;
                       background: {t['header']}; color: {t['text']}; }}
QHeaderView::section:first {{ border-top-left-radius: 8px; }}
QHeaderView::section:last {{ border-top-right-radius: 8px; }}
QTableCornerButton::section {{ background: {t['header']}; border: none; }}
QPlainTextEdit, QTextBrowser, QLineEdit {{ background: {t['grid']}; border: 1px solid {t['border']};
               border-radius: 6px; color: {t['text']}; }}
QPlainTextEdit, QTextBrowser {{ padding: 4px; }}
QLineEdit {{ padding: 3px 6px; }}
QComboBox QAbstractItemView {{ background: {t['card']}; color: {t['text']}; selection-background-color: {acc};
               selection-color: white; border: 1px solid {t['border']}; }}
QTabWidget::pane {{ border: 1px solid {t['border']}; border-radius: 6px; background: {t['card']}; }}
QTabBar::tab {{ background: {t['button']}; border: 1px solid {t['border']}; padding: 5px 12px; margin-right: 2px;
               border-top-left-radius: 6px; border-top-right-radius: 6px; color: {t['text']}; }}
QTabBar::tab:selected {{ background: {t['card']}; border-bottom-color: {t['card']}; }}
QMenu {{ background: {t['card']}; color: {t['text']}; border: 1px solid {t['border']}; padding: 4px; }}
QMenu::item {{ padding: 5px 22px; border-radius: 4px; }}
QMenu::item:selected {{ background: {acc}; color: white; }}
QMenu::item:disabled {{ color: {t['disabled_text']}; }}
QMenu::separator {{ height: 1px; background: {t['border']}; margin: 4px 6px; }}
QToolTip {{ background: {t['card']}; color: {t['text']}; border: 1px solid {t['border']}; padding: 4px; }}
QSplitter::handle {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t['button_border']}; border-radius: 3px; min-height: 24px; }}
QScrollBar::handle:horizontal {{ background: {t['button_border']}; border-radius: 3px; min-width: 24px; }}
QScrollBar::handle:hover {{ background: {t['button_hover_border']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QFrame#infopanel {{ background: {t['grid']}; border: 1px solid {t['border']}; border-radius: 8px; }}
"""


def apply(app, mode='dark', accent='blue'):
    """Set the palette and the style sheet; `mode` may be 'system'."""
    _current['mode'] = resolve(mode)
    _current['accent'] = accent if accent in ACCENT_COLORS else 'blue'
    t = COLORS[_current['mode']]
    a = ACCENT_COLORS[_current['accent']][_current['mode']]
    app.setStyle('Fusion')
    app.setPalette(_palette(t, a[0]))
    app.setStyleSheet(_style(t, a))

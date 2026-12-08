"""Blender-style dark grey theme with orange accents, comfortable density.

All colours live here so a future theme system (Preferences > Themes) only
has to swap this palette.  TODO(impl): load themes from JSON + UI scale.
"""

from PySide6.QtGui import QColor, QFont, QPalette

# -- palette ----------------------------------------------------------------
WINDOW = "#262626"
PANEL = "#303030"
PANEL_ALT = "#2b2b2b"
HEADER = "#3a3a3a"
WIDGET = "#545454"
WIDGET_HOVER = "#646464"
FIELD = "#1f1f1f"
BORDER = "#1a1a1a"
TEXT = "#e6e6e6"
TEXT_DIM = "#9a9a9a"
ACCENT = "#e0782a"          # UI highlight (selected rows, pressed buttons)
ACCENT_HOVER = "#f08a3c"

# viewport
VP_BG_TOP = "#3d3d3d"
VP_BG_BOTTOM = "#2a2a2a"
VP_GRID = "#4a4a4a"
VP_GRID_MAJOR = "#585858"
AXIS_X = "#d4434f"
AXIS_Y = "#83b830"
AXIS_Z = "#3c7ed6"
SEL_OBJECT = "#ff9a2e"      # selected objects
SEL_ACTIVE = "#ffcf6b"      # active object
WIRE = "#111111"
VERT = "#111111"
VERT_SELECTED = "#ff9a2e"

ROW_HEIGHT = 28             # comfortable density (answer #12)


def qcolor(hex_str, alpha=255):
    c = QColor(hex_str)
    c.setAlpha(alpha)
    return c


STYLESHEET = f"""
* {{
    color: {TEXT};
    font-family: "Segoe UI", "Inter", "Helvetica Neue", sans-serif;
    font-size: 10pt;
    outline: none;
}}
QMainWindow, QDialog {{ background: {WINDOW}; }}
QWidget {{ background: {PANEL}; }}
QLabel {{ background: transparent; }}
QLabel[dim="true"] {{ color: {TEXT_DIM}; }}

QMenuBar {{ background: {WINDOW}; padding: 3px 6px; border-bottom: 1px solid {BORDER}; }}
QMenuBar::item {{ padding: 6px 12px; background: transparent; border-radius: 5px; }}
QMenuBar::item:selected {{ background: #444444; }}
QMenu {{ background: #1e1e1e; border: 1px solid #0f0f0f; padding: 6px; border-radius: 6px; }}
QMenu::item {{ padding: 7px 34px 7px 22px; border-radius: 4px; background: transparent; }}
QMenu::item:selected {{ background: {ACCENT}; color: white; }}
QMenu::item:disabled {{ color: #6a6a6a; }}
QMenu::separator {{ height: 1px; background: #383838; margin: 5px 10px; }}
QMenu::section {{ color: {TEXT_DIM}; padding: 6px 12px 2px 12px; }}

QPushButton, QToolButton {{
    background: {WIDGET}; border: 1px solid {BORDER}; border-radius: 5px;
    padding: 5px 12px; min-height: 18px;
}}
QPushButton:hover, QToolButton:hover {{ background: {WIDGET_HOVER}; }}
QPushButton:pressed, QPushButton:checked,
QToolButton:pressed, QToolButton:checked {{ background: {ACCENT}; color: white; }}
QPushButton:disabled {{ color: #777; background: #3c3c3c; }}
QToolButton[flat="true"] {{ background: transparent; border: none; }}
QToolButton[flat="true"]:hover {{ background: #4a4a4a; }}
QToolButton[flat="true"]:checked {{ background: {ACCENT}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}

QToolButton#panelHeader {{
    background: {HEADER}; border: none; border-radius: 5px; text-align: left;
    padding: 6px 8px; font-weight: 600;
}}
QToolButton#panelHeader:hover {{ background: #444444; }}
QToolButton#panelHeader:checked {{ background: {HEADER}; color: {TEXT}; }}

QToolButton#toolButton {{
    background: #3a3a3a; border: none; border-radius: 6px; font-size: 15pt;
    min-width: 36px; min-height: 36px; padding: 0;
}}
QToolButton#toolButton:hover {{ background: #4c4c4c; }}
QToolButton#toolButton:checked {{ background: {ACCENT}; }}

QComboBox {{
    background: {WIDGET}; border: 1px solid {BORDER}; border-radius: 5px;
    padding: 4px 10px; min-height: 20px;
}}
QComboBox:hover {{ background: {WIDGET_HOVER}; }}
QComboBox::drop-down {{ border: none; width: 18px; }}
QComboBox QAbstractItemView {{
    background: #1e1e1e; border: 1px solid #0f0f0f;
    selection-background-color: {ACCENT}; padding: 4px;
}}

QLineEdit, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {{
    background: {FIELD}; border: 1px solid {BORDER}; border-radius: 5px;
    padding: 4px 8px; min-height: 20px; selection-background-color: {ACCENT};
}}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border: 1px solid {ACCENT}; }}
QSpinBox::up-button, QSpinBox::down-button,
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{ width: 0; border: none; }}

QCheckBox {{ background: transparent; spacing: 8px; }}
QCheckBox::indicator {{
    width: 16px; height: 16px; border-radius: 4px; background: {WIDGET}; border: 1px solid {BORDER};
}}
QCheckBox::indicator:checked {{ background: {ACCENT}; }}

QSlider::groove:horizontal {{ height: 6px; background: {FIELD}; border-radius: 3px; }}
QSlider::handle:horizontal {{ width: 14px; margin: -5px 0; border-radius: 7px; background: {TEXT}; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 3px; }}

QTabWidget::pane {{ border: none; background: {PANEL}; }}
QTabBar {{ background: {WINDOW}; }}
QTabBar::tab {{
    background: {WINDOW}; color: {TEXT_DIM}; padding: 7px 16px; border: none;
    border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px;
}}
QTabBar::tab:selected {{ background: {PANEL}; color: {TEXT}; }}
QTabBar::tab:hover:!selected {{ background: #353535; }}
QTabBar::tab:left {{
    padding: 9px 8px; border-radius: 0; border-top-left-radius: 6px; border-bottom-left-radius: 6px;
    margin-bottom: 2px; min-width: 22px; font-size: 12pt; background: {WINDOW}; color: {TEXT_DIM};
}}
QTabBar::tab:left:selected {{ background: {ACCENT}; color: white; }}
QTabBar::tab:left:hover:!selected {{ background: #3a3a3a; }}

QTreeWidget, QListWidget, QTableWidget, QTreeView, QListView {{
    background: {PANEL_ALT}; alternate-background-color: #2e2e2e; border: none;
    selection-background-color: {ACCENT}; selection-color: white;
}}
QTreeWidget::item, QListWidget::item {{ height: {ROW_HEIGHT - 2}px; }}
QHeaderView::section {{ background: {HEADER}; border: none; padding: 6px; color: {TEXT_DIM}; }}
QTableWidget {{ gridline-color: #3a3a3a; }}

QSplitter::handle {{ background: {BORDER}; }}
QSplitter::handle:horizontal {{ width: 4px; }}
QSplitter::handle:vertical {{ height: 4px; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: #555555; border-radius: 4px; min-height: 24px; min-width: 24px; }}
QScrollBar::handle:hover {{ background: #6a6a6a; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QStatusBar {{ background: {WINDOW}; border-top: 1px solid {BORDER}; min-height: 26px; }}
QStatusBar QLabel {{ padding: 0 10px; }}
QToolTip {{ background: #1a1a1a; color: {TEXT}; border: 1px solid #0a0a0a; padding: 6px; border-radius: 4px; }}

QWidget#editorHeader {{ background: {HEADER}; border-bottom: 1px solid {BORDER}; }}
QWidget#editorHeader QLabel {{ color: {TEXT_DIM}; }}
QGroupBox {{ border: 1px solid #3c3c3c; border-radius: 6px; margin-top: 14px; padding-top: 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {TEXT_DIM}; }}
"""


def apply_theme(app):
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(PANEL))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    pal.setColor(QPalette.ColorRole.Base, QColor(FIELD))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(PANEL_ALT))
    pal.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    pal.setColor(QPalette.ColorRole.Button, QColor(WIDGET))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("white"))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor("#1a1a1a"))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    app.setPalette(pal)
    font = QFont("Segoe UI", 10)
    app.setFont(font)
    app.setStyleSheet(STYLESHEET)

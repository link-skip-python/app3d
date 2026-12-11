"""Reusable widgets: collapsible panels, number/vector/colour fields, schema forms."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QSizePolicy, QSpinBox, QToolButton, QVBoxLayout, QWidget,
)

from . import theme


def nice_label(key: str) -> str:
    return key.replace("_", " ").title().replace("Mm", "(mm)").replace(" G", " (g)").replace(" Kg", " (kg)")


class EditorHeader(QWidget):
    """Thin header strip used at the top of every editor."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("editorHeader")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.layout_ = QHBoxLayout(self)
        self.layout_.setContentsMargins(6, 4, 6, 4)
        self.layout_.setSpacing(6)
        self.setFixedHeight(theme.ROW_HEIGHT + 12)

    def add(self, widget, stretch=0):
        self.layout_.addWidget(widget, stretch)
        return widget

    def add_stretch(self):
        self.layout_.addStretch(1)


class CollapsiblePanel(QWidget):
    """Blender-style panel with a clickable header that folds its body."""

    def __init__(self, title, expanded=True, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 6)
        lay.setSpacing(4)
        self.header = QToolButton()
        self.header.setObjectName("panelHeader")
        self.header.setCheckable(True)
        self.header.setChecked(expanded)
        self.header.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.header.setText(title.replace("&", "&&"))   # a single & would be read as a shortcut marker
        self.header.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.header.toggled.connect(self._toggle)
        lay.addWidget(self.header)
        self.body = QWidget()
        self.form = QFormLayout(self.body)
        self.form.setContentsMargins(10, 4, 6, 4)
        self.form.setHorizontalSpacing(12)
        self.form.setVerticalSpacing(6)
        self.form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.body.setVisible(expanded)
        lay.addWidget(self.body)

    def _toggle(self, on):
        self.header.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.body.setVisible(on)

    def add_row(self, label, widget):
        if label:
            lab = QLabel(label)
            lab.setProperty("dim", True)
            self.form.addRow(lab, widget)
        else:
            self.form.addRow(widget)
        return widget


class FloatField(QDoubleSpinBox):
    def __init__(self, value=0.0, step=0.1, decimals=3, lo=-1e6, hi=1e6, suffix=""):
        super().__init__()
        self.setRange(lo, hi)
        self.setDecimals(decimals)
        self.setSingleStep(step)
        self.setSuffix(suffix)
        self.setValue(value)
        self.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.setKeyboardTracking(False)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)

    def set_quiet(self, value):
        self.blockSignals(True)
        self.setValue(value)
        self.blockSignals(False)


class IntField(QSpinBox):
    def __init__(self, value=0, lo=-10**9, hi=10**9):
        super().__init__()
        self.setRange(lo, hi)
        self.setValue(value)
        self.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.setKeyboardTracking(False)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)


class Vec3Field(QWidget):
    """Three coloured X / Y / Z float fields."""

    valueChanged = Signal(tuple)

    def __init__(self, value=(0, 0, 0), step=0.1, suffix=""):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        self.fields = []
        for i, color in enumerate((theme.AXIS_X, theme.AXIS_Y, theme.AXIS_Z)):
            f = FloatField(value[i], step=step, suffix=suffix)
            f.setStyleSheet(f"QDoubleSpinBox {{ border-left: 3px solid {color}; }}")
            f.valueChanged.connect(self._changed)
            lay.addWidget(f)
            self.fields.append(f)

    def _changed(self, _):
        self.valueChanged.emit(self.value())

    def value(self):
        return tuple(f.value() for f in self.fields)

    def set_quiet(self, value):
        for f, v in zip(self.fields, value):
            f.set_quiet(v)


class ColorButton(QPushButton):
    colorChanged = Signal(tuple)

    def __init__(self, color=(0.8, 0.8, 0.8)):
        super().__init__()
        self.setFixedHeight(26)
        self.set_color(color)
        self.clicked.connect(self._pick)

    def set_color(self, color):
        self._color = tuple(color)
        q = QColor.fromRgbF(*self._color)
        self.setStyleSheet(f"QPushButton {{ background: {q.name()}; border-radius: 5px; }}")

    def color(self):
        return self._color

    def _pick(self):
        q = QColorDialog.getColor(QColor.fromRgbF(*self._color), self, "Pick Colour")
        if q.isValid():
            self.set_color((q.redF(), q.greenF(), q.blueF()))
            self.colorChanged.emit(self._color)


def make_field(key, default, value, on_change):
    """Build a widget for one schema entry; calls on_change(key, new_value)."""
    if isinstance(default, tuple) and len(default) == 2 and isinstance(default[1], list):
        w = QComboBox()
        w.addItems(default[1])
        w.setCurrentText(str(value))
        w.currentTextChanged.connect(lambda v: on_change(key, v))
    elif isinstance(default, bool):
        w = QCheckBox()
        w.setChecked(bool(value))
        w.toggled.connect(lambda v: on_change(key, v))
    elif isinstance(default, int):
        w = IntField(int(value))
        w.valueChanged.connect(lambda v: on_change(key, v))
    elif isinstance(default, float):
        w = FloatField(float(value))
        w.valueChanged.connect(lambda v: on_change(key, v))
    elif isinstance(default, tuple) and len(default) == 3:
        w = ColorButton(value)
        w.colorChanged.connect(lambda v: on_change(key, v))
    else:
        w = QLineEdit(str(value))
        w.editingFinished.connect(lambda: on_change(key, w.text()))
    return w


def build_schema_form(panel: CollapsiblePanel, schema, values: dict, on_change=None):
    def changed(key, v):
        values[key] = v
        if on_change:
            on_change(key, v)

    for key, default in schema:
        panel.add_row(nice_label(key), make_field(key, default, values.get(key), changed))

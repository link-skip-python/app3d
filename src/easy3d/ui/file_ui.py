"""UI side of files, undo, autosave and crash reports: dialogs and Qt glue for core.files,
core.undo, core.autosave and core.crash."""

import datetime as dt
import os

from PySide6.QtCore import QEvent, QObject, QStandardPaths, QTimer
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
    QVBoxLayout, QWidget,
)

from ..core import autosave, busy, crash, events, log, operators
from ..core.undo import stack


def ask_path(parent, ctx):
    """core.files.ask_path implementation: native open / save dialogs."""
    def ask(mode, title, filter_):
        start = os.path.dirname(ctx.filepath) if ctx.filepath else QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation)
        if mode == "open":
            path, _ = QFileDialog.getOpenFileName(parent, title, start, f"{filter_};;All files (*)")
        else:
            if ctx.filepath:
                start = os.path.splitext(ctx.filepath)[0]
            path, _ = QFileDialog.getSaveFileName(parent, title, start, filter_)
        return path or None
    return ask


def maybe_save(parent, ctx):
    """Before losing the scene: ask to save unsaved changes. True = go ahead."""
    stack.checkpoint("Edit")
    if not stack.dirty:
        return True
    name = os.path.basename(ctx.filepath) if ctx.filepath else "the untitled scene"
    box = QMessageBox(QMessageBox.Icon.Warning, "Unsaved changes", f"Save changes to {name}?",
                      QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                      | QMessageBox.StandardButton.Cancel, parent)
    box.setDefaultButton(QMessageBox.StandardButton.Save)
    answer = box.exec()
    if answer == QMessageBox.StandardButton.Save:
        operators.call("wm.save")
        return not stack.dirty           # False when the save dialog was cancelled or failed
    return answer == QMessageBox.StandardButton.Discard


class UndoCheckpoints(QObject):
    """Records an undo step after edits made in panels (Properties, Outliner, ...), which change data
    directly rather than through operators. Runs after every mouse / key release; a step is only
    added if the scene changed, and keeps merging while the same field is being edited."""

    LABELS = (("PropertiesEditor", "Properties"), ("Outliner", "Outliner"), ("NodeEditor", "Node Editor"),
              ("TimelineEditor", "Timeline"), ("GraphEditor", "Graph Editor"), ("CurveView", "Graph Editor"), ("SoundEditor", "Sound"), ("SimulationEditor", "Simulations"),
              ("Viewport", "Viewport"))

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pending = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._flush)

    def eventFilter(self, obj, ev):
        if ev.type() in (QEvent.Type.MouseButtonRelease, QEvent.Type.KeyRelease) and isinstance(obj, QWidget):
            if self._pending is None:
                # the label now, while the widget exists: a click can rebuild the panel it was in
                # (Bake, Add, ...), deleting the widget before the deferred flush runs
                self._pending = (self._label(obj), id(obj))
                self._timer.start(0)
        return False

    def _label(self, w):
        while w is not None:
            name = type(w).__name__
            hit = next((lab for cls, lab in self.LABELS if cls == name), None)
            if hit:
                return hit
            w = w.parentWidget()
        return "Edit"

    def _flush(self):
        if busy.active():   # e.g. the Bake click itself: checkpoint once the bake is over
            self._timer.start(100)
            return
        pending, self._pending = self._pending, None
        if pending is None:
            return
        label, key = pending
        try:
            stack.checkpoint(f"{label} edit" if label != "Viewport" else "Viewport edit", merge=(label, key))
        except Exception as exc:   # noqa: BLE001 - never break input handling
            log.warn(f"Undo checkpoint failed: {exc}")


class UndoHistoryDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Undo History")
        self.resize(360, 420)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("Double-click a step to go back (or forward) to it."))
        self.list = QListWidget()
        lay.addWidget(self.list)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.list.itemDoubleClicked.connect(self._jump)
        events.subscribe("undo", self._fill)
        self.finished.connect(lambda _: events.unsubscribe("undo", self._fill))
        stack.checkpoint("Edit")
        self._fill()

    def _fill(self, *_):
        self.list.clear()
        for i, label, current in stack.history():
            item = QListWidgetItem(("▶  " if current else "     ") + f"{i}. {label}")
            item.setData(256, i)
            if current:
                f = item.font()
                f.setBold(True)
                item.setFont(f)
            self.list.addItem(item)
        self.list.scrollToBottom()

    def _jump(self, item):
        operators.call("ed.undo_history", step=item.data(256))


def startup_checks(parent, ctx):
    """After the window is up: offer crashed-session recovery and pending crash reports."""
    sessions = autosave.recoverable()
    if sessions:
        s = sessions[0]
        when = dt.datetime.fromtimestamp(s.get("autosaved") or 0).strftime("%d %b %H:%M")
        what = os.path.basename(s["filepath"]) if s.get("filepath") else "an untitled scene"
        box = QMessageBox(QMessageBox.Icon.Question, "Recover unsaved work",
                          f"Easy3D did not close normally last time.\n\nRecover the unsaved work on {what} "
                          f"(autosaved {when})?",
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, parent)
        box.button(QMessageBox.StandardButton.Yes).setText("Recover")
        box.button(QMessageBox.StandardButton.No).setText("Discard")
        if box.exec() == QMessageBox.StandardButton.Yes:
            try:
                autosave.recover(ctx, s)
            except Exception as exc:   # noqa: BLE001
                QMessageBox.warning(parent, "Recovery failed", f"Could not open the autosave:\n{exc}\n\n"
                                    f"It is kept at {s['usd']}")
        else:
            autosave.discard(s)
        for older in sessions[1:]:
            autosave.discard(older)
    autosave.start(ctx)

    crash.collect_native_crashes()
    reports = crash.pending_reports()
    repo = crash.upload_target()
    if not reports:
        return
    if not repo:
        log.info(f"{len(reports)} crash report(s) saved in {crash.folder()}")
        return
    dlg = CrashReportDialog(reports, repo, parent)
    dlg.exec()


class CrashReportDialog(QDialog):
    """Decision #93: dev builds upload crash reports with the user's own gh login, after asking."""

    def __init__(self, reports, repo, parent=None):
        super().__init__(parent)
        self.reports, self.repo = reports, repo
        self.setWindowTitle("Crash reports")
        self.resize(720, 520)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Easy3D saved {len(reports)} crash/error report(s) since the last upload.\n"
                             f"Send them as GitHub issues to {repo} using your gh login? "
                             "Your home folder and account name have been removed. Here is exactly what "
                             "will be sent:"))
        text = QPlainTextEdit()
        text.setReadOnly(True)
        text.setPlainText("\n\n".join(open(p, encoding="utf-8").read() for p in reports[:5])
                          + (f"\n\n... and {len(reports) - 5} more" if len(reports) > 5 else ""))
        lay.addWidget(text)
        buttons = QDialogButtonBox()
        send = buttons.addButton("Send", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Not now", QDialogButtonBox.ButtonRole.RejectRole)
        discard = buttons.addButton("Delete reports", QDialogButtonBox.ButtonRole.DestructiveRole)
        send.clicked.connect(self._send)
        discard.clicked.connect(self._discard)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _send(self):
        sent, errors = 0, []
        for p in self.reports:
            try:
                url = crash.upload(p, self.repo)
                sent += 1
                log.info(f"Crash report sent: {url}")
            except Exception as exc:   # noqa: BLE001
                errors.append(str(exc))
                break
        if errors:
            QMessageBox.warning(self, "Upload failed", f"Sent {sent}. gh said:\n{errors[0]}\n\n"
                                "Check `gh auth status`. The remaining reports are kept.")
        self.accept()

    def _discard(self):
        for p in self.reports:
            crash.discard(p)
        self.accept()


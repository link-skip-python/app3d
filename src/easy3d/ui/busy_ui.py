"""The UI side of core/busy.py: no more frozen window during bakes and renders.

While a long job runs on the main thread, the window keeps repainting (about every 50 ms). After
SHOW_AFTER seconds a progress window appears with what is happening, how far along it is and a
Cancel button. It is application-modal, so nothing can change the scene under the job.
"""

import time

from PySide6.QtCore import QEventLoop, Qt
from PySide6.QtWidgets import QApplication, QProgressDialog

from ..core import busy

SHOW_AFTER = 0.6    # seconds before the progress window appears


class BusyUI:
    def __init__(self, window):
        self.window = window
        self.dialog = None
        self.cancelled = False
        busy.set_hook(self.hook)

    def _cancel(self):
        self.cancelled = True
        if self.dialog is not None:
            self.dialog.setLabelText(self.dialog.labelText().split("\n")[0] + "\nStopping…")

    def hook(self, label, message, fraction, started):
        if label is None:                  # the job ended
            if self.dialog is not None:
                self.dialog.hide()
                self.dialog.deleteLater()
                self.dialog = None
            self.cancelled = False
            return
        if self.dialog is None and time.monotonic() - started >= SHOW_AFTER:
            d = QProgressDialog(label, "Cancel", 0, 1000, self.window)
            d.setWindowTitle("Easy3D is working")
            d.setWindowModality(Qt.WindowModality.ApplicationModal)
            d.setMinimumDuration(0)
            d.setAutoClose(False)
            d.setAutoReset(False)
            d.setMinimumWidth(380)
            d.canceled.connect(self._cancel)
            d.show()
            self.dialog = d
        if self.dialog is not None:
            if not self.cancelled:
                self.dialog.setLabelText(label + (f"\n{message}" if message else ""))
            if fraction is None:
                self.dialog.setMaximum(0)          # moving bar: length unknown
            else:
                self.dialog.setMaximum(1000)
                self.dialog.setValue(int(max(0.0, min(1.0, fraction)) * 1000))
            QApplication.processEvents()           # the modal window keeps input off the scene
        else:
            QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
        if self.cancelled:
            raise busy.Cancelled(f"{label} was cancelled")

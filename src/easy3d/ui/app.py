"""Application bootstrap."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from .. import APP_NAME, __version__, addons
from .. import presets  # noqa: F401  (registers preset.apply)
from ..agent.server import AgentServer
from ..agent.tools import AgentTools
from ..core import log, ops_builtin  # noqa: F401  (registers built-in operators)
from ..core.context import ctx
from ..core.native import describe as native_describe
from ..core.startup import load_startup_scene
from .main_window import MainWindow
from .theme import apply_theme


def run(argv) -> int:
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    apply_theme(app)

    load_startup_scene(ctx)
    win = MainWindow(ctx)
    addons.load_all(win.addon_api)

    agent = AgentServer(AgentTools(win), win)
    agent.start()
    app.aboutToQuit.connect(agent.stop)

    win.show()
    log.info(f"{APP_NAME} {__version__} ready - {native_describe()}")
    return app.exec()

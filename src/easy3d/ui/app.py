"""Application bootstrap."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication

from .. import APP_NAME, __version__, addons
from .. import presets  # noqa: F401  (registers preset.apply)
from ..agent.server import AgentServer
from ..agent.tools import AgentTools
from ..core import crash, log, ops_builtin  # noqa: F401  (registers built-in operators)
from ..core.context import ctx
from ..core.native import describe as native_describe
from ..core.startup import load_startup_scene
from .main_window import MainWindow
from .theme import apply_theme


def chat_request(argv):
    """``--chat`` opens the Chat panel; ``--chat "make a street"`` also sends that message.
    Returns None without the flag, else the prompt ("" for none)."""
    args = list(argv[1:])
    if "--chat" not in args:
        return None
    rest = args[args.index("--chat") + 1:]
    words = []
    for a in rest:
        if a.startswith("--"):
            break
        words.append(a)
    return " ".join(words).strip()


def run(argv) -> int:
    crash.install()   # first: errors during startup are reported too
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(__version__)
    apply_theme(app)

    load_startup_scene(ctx)
    win = MainWindow(ctx)
    addons.load_all(win.addon_api)
    from . import edition
    edition.load(win)

    agent = AgentServer(AgentTools(win), win)
    agent.start()
    app.aboutToQuit.connect(agent.stop)
    from .file_ui import UndoCheckpoints
    app._undo_checkpoints = UndoCheckpoints(app)
    app.installEventFilter(app._undo_checkpoints)

    win.show()
    chat = chat_request(argv)
    if chat is not None:
        QTimer.singleShot(200, lambda: win.show_chat(chat or None))
    QTimer.singleShot(300, win.startup_checks)   # crash recovery + crash reports, once the window is up
    log.info(f"{APP_NAME} {__version__} ready - {native_describe()}")
    return app.exec()

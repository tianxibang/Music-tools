"""Entry point: python -m musictools"""

import os
import sys


def serve():
    """Headless sync server, e.g. for an always-on PC: music-tools --serve [--pair]"""
    import signal
    import threading

    from .core.netsync.security import format_code
    from .core.netsync.server import SyncServer
    from .core.util import SETTINGS

    server = SyncServer(SETTINGS)
    server.start()
    if "--pair" in sys.argv:
        session = server.start_pairing()
        print(f"Pairing code (valid 5 minutes): {format_code(session.code)}", flush=True)
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    stop.wait()
    server.stop()


def _clean_child_env():
    """Keep the bundled libraries out of the tools we run (ffmpeg, opusenc, adb…).

    A PyInstaller build on Linux points LD_LIBRARY_PATH at its own folder, and child processes inherit
    that: the system ffmpeg then loads the app's copies of libavutil/libstdc++ and crashes with
    "symbol lookup error". The app itself is unaffected, since the loader reads the variable at startup only.
    """
    if not getattr(sys, "frozen", False) or sys.platform != "linux":
        return
    orig = os.environ.pop("LD_LIBRARY_PATH_ORIG", None)
    if orig:
        os.environ["LD_LIBRARY_PATH"] = orig
    else:
        os.environ.pop("LD_LIBRARY_PATH", None)


def main():
    _clean_child_env()
    if "--serve" in sys.argv:
        return serve()
    if os.name == "nt":
        try:  # own taskbar icon instead of python.exe's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("musictools.app")
        except Exception:
            pass

    from PySide6.QtWidgets import QApplication

    from .core.util import APP_NAME
    from .ui import icons, theme
    from .ui.main_window import MainWindow

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setDesktopFileName("music-tools")
    app.setStyle("Fusion")
    theme.load_fonts()
    app.setFont(theme.app_font())
    app.setWindowIcon(icons.app_icon())
    theme.apply(app)                # dark/light (or the system's) and the accent, from the settings
    theme.follow_system(app)
    from .ui.frame import KeyboardFocusOnly
    focus = KeyboardFocusOnly(app)
    app.installEventFilter(focus)

    from .core.util import SETTINGS
    answers = {}
    if not SETTINGS["setup_done"]:
        from .ui import setup
        answers = setup.run_first()
        if answers is None:             # closed: nothing saved, it asks again next time
            return
    win = MainWindow()
    win.show()
    if answers:
        from .ui import setup
        setup.after_setup(win, answers)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

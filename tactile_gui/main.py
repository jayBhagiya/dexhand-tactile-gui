"""
Entry point for the Tactile GUI application.

Run from the workspace root:
    uv run python -m tactile_gui.main
"""

import sys

# Enable OpenGL acceleration in pyqtgraph before Qt starts
import pyqtgraph as pg
pg.setConfigOptions(useOpenGL=True, enableExperimental=True)

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
#from .ui.main_window import MainWindow
from tactile_gui.ui.main_window import MainWindow


def main():
    # High-DPI support
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    app = QApplication(sys.argv)
    app.setApplicationName("DexHand Tactile GUI")
    app.setOrganizationName("ContactRichManipulation")

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()

"""One Qt 6 entry on the test's Xvfb. Report the widget's text, not the AT-SPI reply."""

import json
import os
import sys
from pathlib import Path

from PyQt6.QtCore import qVersion
from PyQt6.QtWidgets import QApplication, QLineEdit


def main():
    status = Path(sys.argv[1])
    app = QApplication(["freefall-qt"])
    entry = QLineEdit()
    entry.setAccessibleName("Name")
    entry.move(850, 100)  # Beside the two GTK fixtures.

    def save():
        tmp = status.with_suffix(".tmp")
        tmp.write_text(json.dumps({"pid": os.getpid(), "name": entry.text()}), encoding="utf-8")
        tmp.replace(status)

    entry.textChanged.connect(save)
    entry.show()
    save()
    print(f"Qt {qVersion()} QLineEdit ready", flush=True)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())

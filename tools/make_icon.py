"""Vygeneruje ikonu aplikace (.ico) pro PyInstaller."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from airviewer.app import icon_pixmap  # noqa: E402

app = QApplication([])
out = sys.argv[1]
os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
if not icon_pixmap(256).save(out, "ICO"):
    sys.exit("Nepodařilo se uložit ikonu")
print("ikona:", out)

"""Sestaví THIRD-PARTY-LICENSES.txt pro vydání AirViewer.exe.

Spojí licenci AirViewer, licenci Pythonu a licence knihoven přibalených do EXE tak, jak je
nainstalované balíčky v aktuálním prostředí (.venv) samy dodávají. PySide6 a shiboken6
plné texty LGPL/GPL v kolech nemají; ty se berou ze složky licenses/ v kořeni projektu.

    python tools/collect_licenses.py dist/THIRD-PARTY-LICENSES.txt
"""
from __future__ import annotations

import sys
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RULE = "=" * 78

# (distribuce, popis, odkaz na zdrojový kód)
PACKAGES = [
    ("pyqtgraph", "pyqtgraph – MIT", "https://github.com/pyqtgraph/pyqtgraph"),
    ("numpy", "NumPy – BSD-3-Clause and others (see below)", "https://github.com/numpy/numpy"),
]
QT_PACKAGES = ["PySide6_Essentials", "shiboken6"]
QT_TEXTS = ["LGPL-3.0.txt", "GPL-3.0.txt"]   # LGPLv3 doplňuje GPLv3, přikládají se obě


def section(title: str, body: str) -> str:
    return f"{RULE}\n{title}\n{RULE}\n\n{body.strip()}\n\n"


def license_files(dist_name: str) -> list[tuple[str, str]]:
    """Soubory licencí, které distribuce nainstalovala (adresář *.dist-info/licenses)."""
    dist = metadata.distribution(dist_name)
    out = []
    for f in dist.files or []:
        parts = f.parts
        if len(parts) > 2 and parts[0].endswith(".dist-info") and parts[1] == "licenses":
            text = Path(f.locate()).read_text(encoding="utf-8", errors="replace")
            out.append(("/".join(parts[2:]), text))
    return sorted(out, key=lambda item: (item[0].count("/"), item[0]))


def main(target: str) -> int:
    chunks = [
        "AirViewer – licenses of the software included in AirViewer.exe\n\n"
        "AirViewer.exe is built with PyInstaller and contains the Python interpreter and the\n"
        "libraries listed below. Each component is distributed under its own license.\n\n"
    ]
    chunks.append(section("AirViewer – MIT License",
                          (ROOT / "LICENSE").read_text(encoding="utf-8")))

    py_license = Path(sys.base_prefix) / "LICENSE.txt"
    chunks.append(section(
        f"Python {sys.version.split()[0]} – Python Software Foundation License\n"
        "https://www.python.org/",
        py_license.read_text(encoding="utf-8", errors="replace")))

    for name, title, url in PACKAGES:
        version = metadata.version(name)
        body = "\n\n".join(
            text if i == 0 else f"--- {path} ---\n\n{text.strip()}"
            for i, (path, text) in enumerate(license_files(name)))
        chunks.append(section(f"{title} (version {version})\n{url}", body))

    versions = ", ".join(f"{n} {metadata.version(n)}" for n in QT_PACKAGES)
    missing = [t for t in QT_TEXTS if not (ROOT / "licenses" / t).is_file()]
    if missing:
        print("Chybí licenses/" + ", licenses/".join(missing), file=sys.stderr)
        return 1
    chunks.append(section(
        f"Qt for Python (PySide6, Shiboken6) and Qt 6 – GNU LGPL version 3 ({versions})",
        "AirViewer uses the Qt for Python (PySide6) and Qt 6 libraries under the terms of the\n"
        "GNU Lesser General Public License version 3. The libraries are included unmodified\n"
        "as separate dynamic libraries (DLL/PYD files that AirViewer.exe extracts at start-up)\n"
        "and can be replaced with other compatible versions by building AirViewer from its\n"
        "source code: https://github.com/HelFixCZ/AirViewer\n\n"
        "Source code of Qt for Python: https://code.qt.io/cgit/pyside/pyside-setup.git/\n"
        "Source code of Qt:            https://code.qt.io/cgit/qt/qt5.git/\n\n"
        "The texts of the GNU LGPL version 3 and of the GNU GPL version 3, which it\n"
        "supplements, follow."))
    for name in QT_TEXTS:
        chunks.append(section(f"--- {name} ---", (ROOT / "licenses" / name).read_text(encoding="utf-8")))

    Path(target).write_text("".join(chunks), encoding="utf-8")
    print(f"{target}: {sum(len(c) for c in chunks) // 1024} KiB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "THIRD-PARTY-LICENSES.txt"))

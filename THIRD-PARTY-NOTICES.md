# Third-party software

AirViewer itself is licensed under the [MIT License](LICENSE). `AirViewer.exe` is built with
PyInstaller and bundles the following components, each under its own license:

| Component | License | Source |
|---|---|---|
| Python | PSF License | <https://www.python.org/> |
| Qt for Python (PySide6, Shiboken6) and Qt 6 | LGPL-3.0 | <https://code.qt.io/cgit/pyside/pyside-setup.git/> |
| pyqtgraph | MIT | <https://github.com/pyqtgraph/pyqtgraph> |
| NumPy | BSD-3-Clause (and others) | <https://github.com/numpy/numpy> |

PySide6 and Qt are used under the LGPL-3.0 as unmodified dynamic libraries; they can be
replaced by building AirViewer from this source code. The PyInstaller bootloader is
distributed under the GPL with an exception that allows bundling it with any program.

The full license texts are collected by [`tools/collect_licenses.py`](tools/collect_licenses.py)
into `THIRD-PARTY-LICENSES.txt`, which `build.ps1` places next to `AirViewer.exe` and which is
published together with every release. The GNU LGPL and GPL texts are in [`licenses/`](licenses).

The protocol basics come from the
[AnyWi/py-ubnt-airviewer](https://github.com/AnyWi/py-ubnt-airviewer) project (BSD license).

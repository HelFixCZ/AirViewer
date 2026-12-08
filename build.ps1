# Sestaví dist\AirViewer.exe (jeden soubor, bez konzole)
#   .\build.ps1 -Name AirViewer-test   -> dist\AirViewer-test.exe (když je AirViewer.exe spuštěný)
param([string]$Name = "AirViewer")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path .venv\Scripts\python.exe)) {
    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install --upgrade pip
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
}

.\.venv\Scripts\python.exe tools\make_icon.py build\airviewer.ico
if ($LASTEXITCODE -ne 0) { throw "Ikona se nevytvořila" }

$excludes = @(
    "tkinter", "matplotlib", "scipy", "pandas", "IPython", "PyQt5", "PyQt6",
    "pyqtgraph.opengl", "pyqtgraph.examples", "pyqtgraph.jupyter", "OpenGL",
    "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtPdf",
    "PySide6.QtSql", "PySide6.QtTest",
    "PySide6.QtDBus", "PySide6.QtHelp", "PySide6.QtMultimedia", "PySide6.QtDesigner",
    "PySide6.QtUiTools", "PySide6.QtXml", "PySide6.QtConcurrent", "PySide6.QtPrintSupport"
)
$exArgs = $excludes | ForEach-Object { "--exclude-module"; $_ }
# pyqtgraph 0.14 je importuje přes importlib (PyInstaller je sám nenajde)
$exArgs += @("--hidden-import", "PySide6.QtOpenGL", "--hidden-import", "PySide6.QtOpenGLWidgets")

.\.venv\Scripts\pyinstaller.exe --noconfirm --clean --onefile --windowed `
    --name $Name --icon build\airviewer.ico `
    @exArgs run.py
if ($LASTEXITCODE -ne 0) { throw "PyInstaller selhal" }

# Licence přibalených knihoven patří k EXE (Qt/PySide6 jsou pod LGPL-3.0)
.\.venv\Scripts\python.exe tools\collect_licenses.py dist\THIRD-PARTY-LICENSES.txt
if ($LASTEXITCODE -ne 0) { throw "Licence se nesestavily" }

Get-Item "dist\$Name.exe" | Select-Object FullName, @{n="MB"; e={[math]::Round($_.Length / 1MB, 1)}}

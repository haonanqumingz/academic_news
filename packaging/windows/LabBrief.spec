"""Windows x64 one-file build. Bundle only the desktop entry point and public assets."""

from pathlib import Path

from PyInstaller.utils.hooks import copy_metadata

root = Path(SPECPATH).resolve().parents[1]
icon = root / "packaging" / "windows" / "LabBrief.ico"
datas = [(str(root / "static"), "static"), (str(icon), "packaging/windows")]
for package in ("pywebview", "pythonnet", "pywin32", "uvicorn", "fastapi", "pillow"):
    datas += copy_metadata(package)

a = Analysis(
    [str(root / "desktop.py")],
    pathex=[str(root)],
    datas=datas,
    hiddenimports=[
        "uvicorn.logging", "uvicorn.loops.asyncio", "uvicorn.protocols.http.h11_impl",
        "uvicorn.lifespan.on", "webview.platforms.edgechromium",
    ],
    excludes=["tkinter", "pytest", "IPython", "matplotlib", "numpy"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [], name="LabBrief", console=False,
    icon=str(icon), upx=False,
)

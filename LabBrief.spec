"""Windows x64 one-file build. Bundle only the desktop entry point and public assets."""

from PyInstaller.utils.hooks import copy_metadata

datas = [("static", "static"), ("LabBrief.ico", ".")]
for package in ("pywebview", "pythonnet", "pywin32", "uvicorn", "fastapi", "pillow"):
    datas += copy_metadata(package)

a = Analysis(
    ["desktop.py"],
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
    icon="LabBrief.ico", upx=False,
)

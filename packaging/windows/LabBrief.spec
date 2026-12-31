"""Windows x64 one-file build. Bundle only the desktop entry point and public assets."""

from pathlib import Path
from runpy import run_path

from PyInstaller.utils.hooks import copy_metadata
from PyInstaller.utils.win32 import versioninfo

root = Path(SPECPATH).resolve().parents[1]
version = run_path(str(root / "labbrief" / "__init__.py"))["__version__"]
parts = tuple(map(int, version.split("."))) + (0,)
resource = versioninfo.VSVersionInfo(
    ffi=versioninfo.FixedFileInfo(filevers=parts, prodvers=parts),
    kids=[
        versioninfo.StringFileInfo([versioninfo.StringTable("080404B0", [
            versioninfo.StringStruct("FileDescription", "研讯 · Lab Brief"),
            versioninfo.StringStruct("FileVersion", version),
            versioninfo.StringStruct("OriginalFilename", "LabBrief.exe"),
            versioninfo.StringStruct("ProductName", "研讯 · Lab Brief"),
            versioninfo.StringStruct("ProductVersion", version),
        ])]),
        versioninfo.VarFileInfo([versioninfo.VarStruct("Translation", [0x0804, 1200])]),
    ],
)
icon = root / "packaging" / "windows" / "LabBrief.ico"
datas = [(str(root / "static"), "static"), (str(icon), "packaging/windows")]
for asset in ("packaging/windows/remove.ps1", "docs/Quickstart.pdf", "docs/Windows-Readme.txt"):
    datas.append((str(root / asset), "packaging/windows"))
datas.append((str(root / "labbrief/feeds/wechat_accounts.json"), "labbrief/feeds"))
datas.append((str(root / "labbrief/feeds/wx_directory.json"), "labbrief/feeds"))
datas.append((str(root / "labbrief/notifications/deepseek_account.mjs"), "labbrief/notifications"))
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
    icon=str(icon), version=resource, upx=False,
)

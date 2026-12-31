"""Windows portable releases. Only the official repository supplies the version and digest."""
import hashlib
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import zipfile
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

import requests

from labbrief import __version__

REPO = "haonanqumingz/academic_news"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
MIRROR = "https://gh-proxy.com/"
FILES = ("LabBrief.exe", "Quickstart.pdf", "Windows-Readme.txt")
MAX_SIZE = 160 * 1024 * 1024


def release(data):
    tag = data.get("tag_name", "")
    if data.get("draft") is not False or data.get("prerelease") is not False or not re.fullmatch(
            r"v[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}", tag):
        raise ValueError("正式版信息无效。")
    version = tag[1:]
    name = f"LabBrief-{version}-windows-x64.zip"
    url = f"https://github.com/{REPO}/releases/download/{tag}/{name}"
    item = next((x for x in data["assets"] if x["name"] == name and x["state"] == "uploaded"), None)
    if not item or item["browser_download_url"] != url or not 0 < item["size"] <= MAX_SIZE:
        raise ValueError("发布页没有匹配的 Windows 安装包。")
    digest = item.get("digest") or ""
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise ValueError("发布记录缺少 SHA-256，无法安全更新。")
    newer = tuple(map(int, version.split("."))) > tuple(map(int, __version__.split(".")))
    return dict(current=__version__, version=version, available=newer, size=item["size"],
                sha256=digest[7:], github=url, mirror=MIRROR + url)


def check():
    try:
        with requests.get(LATEST, timeout=(6, 15), allow_redirects=False) as response:
            if response.status_code != 200:
                raise ValueError("GitHub 版本检查暂不可用，请稍后重试。")
            return release(response.json())
    except (requests.RequestException, TypeError, AttributeError, KeyError):
        raise ValueError("无法从 GitHub 核对版本，请检查网络后重试。") from None


def download(info, route, target):
    if route not in ("github", "mirror"):
        raise ValueError("请选择下载线路。")
    url = info[route]
    with requests.Session() as client:
        for _ in range(4):
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or parsed.netloc not in
                    ("github.com", "gh-proxy.com", "release-assets.githubusercontent.com",
                     "objects.githubusercontent.com")):
                raise ValueError("更新地址不受信任，请切换线路。")
            with client.get(url, stream=True, timeout=(10, 40), allow_redirects=False) as response:
                if response.is_redirect:
                    url = response.headers["Location"]
                    continue
                if response.status_code != 200:
                    break
                h = hashlib.sha256()
                with target.open("xb") as f:
                    for block in response.iter_content(256 * 1024):
                        if f.tell() + len(block) > info["size"]:
                            raise ValueError("安装包过大，已停止。")
                        h.update(block)
                        f.write(block)
                if target.stat().st_size != info["size"] or h.hexdigest() != info["sha256"]:
                    raise ValueError("文件与 GitHub 校验值不符，已拒绝安装。")
                return
    raise ValueError("下载失败，请切换线路。")


def extract(archive, directory, digest):
    with archive.open("rb") as src:
        if hashlib.file_digest(src, "sha256").hexdigest() != digest:
            raise ValueError("更新文件已变化，已取消安装。")
        src.seek(0)
        with zipfile.ZipFile(src) as bundle:
            if (sorted(bundle.namelist()) != sorted(FILES)
                    or sum(f.file_size for f in bundle.infolist()) > MAX_SIZE):
                raise ValueError("安装包结构异常。")
            for name in FILES:
                with bundle.open(name) as item, (directory / name).open("xb") as out:
                    shutil.copyfileobj(item, out)


def prepare(info, route, exe):
    if not info["available"] or exe.name != FILES[0]:
        raise ValueError("当前版本或程序位置不支持此更新。")
    directory = Path(tempfile.mkdtemp(prefix=".labbrief-", dir=exe.parent))
    try:
        download(info, route, directory / "update.zip")
        shutil.copyfile(exe, directory / "Upgrade.exe")
        return directory
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        raise


def start(exe, *args):
    return subprocess.Popen([str(exe), *args], cwd=exe.parent, close_fds=True,
                            env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))


def replace_files(directory, home, digest):
    install = directory.parent
    target = install / FILES[0]
    if not directory.name.startswith(".labbrief-") or not target.is_file():
        raise ValueError("更新位置无效。")
    extract(directory / "update.zip", directory, digest)
    backups = home / "backups"
    backups.mkdir(parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(prefix=f"before-{__version__}-", dir=backups))
    with closing(sqlite3.connect((home / "personal.sqlite3").as_uri()+"?mode=ro", uri=True)) as src, \
            closing(sqlite3.connect(backup / "personal.sqlite3")) as dest:
        src.backup(dest)
        if dest.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("备份校验未通过。")
    for name in FILES:
        if (install / name).is_file():
            shutil.copy2(install / name, backup / name)
    replaced = []
    try:
        for name in reversed(FILES):
            for attempt in range(31):
                try:
                    os.replace(directory / name, install / name)
                    break
                except PermissionError:
                    if attempt == 30:
                        raise
                    time.sleep(0.5)
            replaced.append(name)
        start(target)
    except Exception:
        for name in reversed(replaced):
            if (backup / name).is_file():
                shutil.copy2(backup / name, install / name)
            else:
                (install / name).unlink()
        raise
    (directory / "update.zip").unlink(missing_ok=True)

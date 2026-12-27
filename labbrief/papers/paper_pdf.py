"""A single public download or a user-selected local PDF. Never open the file."""

import os
import re
import stat
import tempfile
from pathlib import Path, PureWindowsPath
from time import monotonic

import requests

MAX_BYTES = 64 * 1024 * 1024
_DIRECT = re.compile(
    r"https://(?:"
    r"arxiv\.org/pdf/(?:[0-9]{2}(?:0[1-9]|1[0-2])\.[0-9]{4,5}|[a-z][a-z.-]*/[0-9]{7})"
    r"(?:v[1-9][0-9]*)?(?:\.pdf)?"
    r"|www\.nature\.com/articles/[a-zA-Z0-9][a-zA-Z0-9_-]*\.pdf"
    r"|europepmc\.org/articles/PMC[0-9]+\?pdf=render"
    r"|pmc\.ncbi\.nlm\.nih\.gov/articles/PMC[0-9]+/pdf/[a-zA-Z0-9][a-zA-Z0-9._-]*\.pdf"
    r")"
)
_BROWSER = "请在浏览器中打开原文，必要时通过机构登录后下载。"
_LOCAL = "请选择本机磁盘中的实际文件或目录，不能使用共享路径、链接或特殊设备。"
_CONFLICT = "同名文件已存在，未覆盖。请选择其他目录或直接使用已有文件。"
_SIZE = "文件超过 64 MiB，无法处理。"


def supported(url: str) -> bool:
    return isinstance(url, str) and len(url) <= 2048 and bool(_DIRECT.fullmatch(url))


def _local(path):
    if not path.is_absolute() or path.anchor.startswith(("\\\\", "//")) or ".." in path.parts:
        raise ValueError(_LOCAL)
    if os.name == "nt":
        from ctypes import windll

        if windll.kernel32.GetDriveTypeW(path.anchor) not in (2, 3, 6):  # removable, fixed, RAM
            raise ValueError(_LOCAL)
    # Walk from the root so a junction cannot send a later stat to a network share.
    current = Path(path.anchor)
    for part in path.parts[1:]:
        if ":" in part or "\0" in part or part.endswith((" ", ".")) or PureWindowsPath(part).is_reserved():
            raise ValueError(_LOCAL)
        current /= part
        info = current.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(_LOCAL)


def _check_pdf(stream):
    size = stream.seek(0, os.SEEK_END)
    if size > MAX_BYTES:
        raise ValueError(_SIZE)
    stream.seek(0)
    if not stream.read(32).lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"%PDF-"):
        raise ValueError("文件缺少 PDF 文件头，可能是登录页或错误页面。")
    stream.seek(max(0, size - 4096))
    if not stream.read(4096).rstrip().endswith(b"%%EOF"):
        raise ValueError("缺少 PDF 结束标记，文件可能未下载完整。")
    return size


def validate(path: Path) -> int:
    """Check basic framing only. The user still needs to verify article and version."""
    try:
        _local(path)
        info = path.lstat()
        if path.suffix.lower() != ".pdf" or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError("请选择本机已下载完成的 PDF 文件。")
        with path.open("rb") as stream:
            if not os.path.samestat(info, os.fstat(stream.fileno())):
                raise ValueError("文件已变化，请重新选择。")
            return _check_pdf(stream)
    except OSError:
        raise ValueError("无法读取该 PDF，请检查文件和权限。") from None


def _fetch(url, stream):
    deadline = monotonic() + 60
    try:
        with requests.get(
            url, timeout=(6, 12), stream=True, allow_redirects=False,
            auth=lambda req: req,  # No .netrc credentials or browser session.
            headers={"Accept": "application/pdf", "Accept-Encoding": "identity",
                     "User-Agent": "LabBrief/0.11 (research journal reader)"},
        ) as response:
            if response.status_code != 200:
                raise ValueError(f"下载未完成（HTTP {response.status_code}）。" + _BROWSER)
            mime = response.headers.get("Content-Type", "").split(";")[0].strip().lower()
            if mime not in ("", "application/pdf", "application/octet-stream"):
                raise ValueError("此入口没有直接返回 PDF。" + _BROWSER)
            if response.headers.get("Content-Encoding", "identity").lower() != "identity":
                raise ValueError("此入口返回了压缩内容。" + _BROWSER)
            length = response.headers.get("Content-Length")
            if length is not None:
                if not re.fullmatch(r"[0-9]{1,16}", length):
                    raise ValueError("下载文件长度无效。" + _BROWSER)
                if int(length) > MAX_BYTES:
                    raise ValueError(_SIZE)
            total = 0
            for block in response.iter_content(65536):
                if monotonic() > deadline:
                    raise ValueError("下载超时。" + _BROWSER)
                total += len(block)
                if total > MAX_BYTES:
                    raise ValueError(_SIZE)
                stream.write(block)
            if length is not None and total != int(length):
                raise ValueError("下载长度与响应不符。" + _BROWSER)
    except requests.RequestException:
        raise ValueError("下载连接失败或超时。" + _BROWSER) from None
    try:
        _check_pdf(stream)
    except ValueError as exc:
        raise ValueError(str(exc) + _BROWSER) from None


def download(url: str, directory: Path, filename: str, *, before_publish=None) -> Path:
    """Publish only a completed PDF, with an exclusive create even on a race."""
    if not supported(url):
        raise ValueError("此链接不支持直接下载。" + _BROWSER)
    if (not filename.lower().endswith(".pdf") or PureWindowsPath(filename).is_reserved()
            or re.search(r'[\x00-\x1f<>:"/\\|?*\u202a-\u202e\u2066-\u2069]', filename)):
        raise ValueError("PDF 文件名无效。")
    target = directory / filename
    tmp = None
    try:
        _local(directory)
        if not directory.is_dir():
            raise ValueError("请选择已有的本机目录。")
        if os.path.lexists(target):
            raise ValueError(_CONFLICT)
        with tempfile.NamedTemporaryFile(dir=directory, suffix=".part", delete=False) as f:
            tmp = Path(f.name)
            _fetch(url, f)
        if before_publish:
            before_publish()
        if os.name == "nt":
            tmp.rename(target)  # On Windows rename fails if the target exists.
            tmp = None
        else:
            os.link(tmp, target)
        return target
    except FileExistsError:
        raise ValueError(_CONFLICT) from None
    except OSError:
        raise ValueError("无法保存 PDF，请检查目录、剩余空间和写入权限。") from None
    finally:
        if tmp:
            tmp.unlink(missing_ok=True)

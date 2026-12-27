"""Local Markdown note matching, creation and Obsidian launch for personal mode."""

import html
import json
import os
import re
import threading
import unicodedata
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

import labris
from labbrief import store as s
from labbrief.zotero.zotero_record import public_url, record_title

SUBFOLDER = "研讯文献"
_lock = threading.Lock()
_INACCESSIBLE = "无法读取文献笔记目录，请检查目录和权限。"


def _local_path(value):
    path = Path(value)
    if (not path.is_absolute() or not path.name or path.drive.startswith("\\\\")
            or ".." in path.parts or "\x00" in value):
        raise ValueError("请选择本机的绝对目录，不能使用网络共享、上级路径或磁盘根目录。")
    if any(p.startswith(".") for p in path.parts):
        raise ValueError("请选择可见的笔记目录，不要选择内部配置目录。")
    return path


def _vaults():
    """Offer registered vaults as choices without indexing their contents."""
    if not os.getenv("APPDATA"):
        return []
    try:
        config = Path(os.environ["APPDATA"]) / "obsidian" / "obsidian.json"
        records = json.loads(config.read_text(encoding="utf-8-sig"))["vaults"]
        paths = []
        for entry in records.values():
            try:
                path = _local_path(entry["path"])
                if (path / ".obsidian").is_dir():
                    paths.append(str(path))
            except (OSError, KeyError, TypeError, ValueError):
                continue
        return sorted(set(paths))
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return []


def folder():
    with s.db() as c:
        row = c.execute("SELECT path FROM reading_folder").fetchone()
    return Path(row[0]) if row else None


def settings():
    current = folder()
    vaults = _vaults()
    return dict(folder=str(current or ""), configured=bool(current), vaults=vaults,
                suggestedFolder=vaults[0] if len(vaults) == 1 else "")


def _check(path):
    _local_path(str(path))
    if path.is_symlink() or getattr(path, "is_junction", lambda: False)() or path.resolve() != path:
        raise ValueError("请直接选择实际目录，不要使用链接或目录联接。")
    if not path.is_dir() and not (
        not path.exists() and path.name == SUBFOLDER and (path.parent / ".obsidian").is_dir()
    ):
        raise ValueError("目录不存在，请选择已有笔记目录或 Obsidian 仓库。")


def configure(value):
    with _lock:
        if value:
            path = Path(value)
            try:
                _check(path)
                if (path / ".obsidian").is_dir():
                    path = path / SUBFOLDER
                    _check(path)
            except (OSError, RuntimeError):
                raise ValueError(_INACCESSIBLE) from None
        with s.db() as c:
            c.execute("DELETE FROM reading_folder")
            if value:
                c.execute("INSERT INTO reading_folder VALUES(?)", (str(path),))
    return settings()


def _normalized(value):
    return " ".join(unicodedata.normalize("NFKC", _plain(value)).casefold().split())


@lru_cache(maxsize=4096)
def _metadata(path, mtime, size):
    # Match explicit metadata, never a DOI mentioned in the body or bibliography.
    with path.open(encoding="utf-8-sig", errors="replace") as f:
        lines = f.read(16384).splitlines()
    fields = {}
    front = bool(lines and lines[0] == "---")
    heading = False
    for line in lines[1:] if front else lines:
        if front:
            if line == "---":
                front = False
                continue
            name, sep, value = line.partition(":")
            if sep and name.lower() in ("title", "doi"):
                value = value.strip()
                try:
                    if value.startswith('"'):
                        value, _ = json.JSONDecoder().raw_decode(value)
                    else:
                        value = re.split(r"\s+#", value, 1)[0].strip("'")
                except ValueError:
                    continue
                if isinstance(value, str):
                    fields[name.lower()] = value
        elif not line.strip():
            continue
        elif not heading and line.startswith("# "):
            heading = True
            fields.setdefault("title", html.unescape(line[2:]))
        elif heading and line.startswith("- **"):
            if line.startswith("- **DOI**"):
                fields.setdefault("doi", html.unescape(line[9:]))
        else:
            break
    dois = labris.dois(fields.get("doi"))
    return (dois[0] if len(dois) == 1 else "", _normalized(fields.get("title") or path.stem))


def _index(path):
    _check(path)
    if not path.exists():
        return []
    rows = []
    for entry in path.iterdir():
        if entry.name.startswith(".") or entry.suffix.lower() != ".md" or entry.is_symlink():
            continue
        if not entry.is_file() or entry.resolve().parent != path:
            continue
        info = entry.stat()
        rows.append((*_metadata(entry, info.st_mtime_ns, info.st_size), entry))
    return rows


def _match(obj, rows):
    doi = (obj.get("doi") or "").lower()
    title = _normalized(obj["title"])
    hits = [p for d, _, p in rows if doi and d == doi]
    if not hits:
        hits = [p for d, t, p in rows if t == title and not (doi and d)]
    if len(hits) > 1:
        return dict(state="unknown", name="", reason="找到多篇匹配的笔记，请先在目录中核对。")
    if hits:
        return dict(state="found", name=hits[0].name, reason="")
    return dict(state="missing", name="", reason="")


def status_many(objects):
    path = folder()
    if not path:
        result = dict(state="unconfigured", name="", reason="未设置笔记目录")
    else:
        try:
            rows = _index(path)
            return {str(o["id"]): _match(o, rows) for o in objects}
        except (OSError, RuntimeError, ValueError):
            result = dict(state="unknown", name="", reason=_INACCESSIBLE)
    return {str(o["id"]): result for o in objects}


def _plain(value):
    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", " ", str(value)).split())


def _md(value):
    return re.sub(r"[&<>\\\x60*_\[\]{}#!|~$%^:=@]|^[-+]", lambda m: f"&#{ord(m[0])};", _plain(value))


def render(obj, zotero_key=""):
    link = public_url(obj.get("url"))
    title = _plain(record_title(obj, link))
    stem = re.sub(r'[<>:"/\\|?*#^\[\]]', " ", title)[:72].strip(" .") or "题录"
    filename = f"研讯-{obj['id']}-{stem}.md"
    fields = {"title": title, "doi": obj.get("doi", ""), "labbrief": obj["code"]}
    if re.fullmatch("[A-Z0-9]{8}", zotero_key):
        fields["zotero_key"] = zotero_key
    lines = ["---", "tags: [研讯, 文献]", "status: 待核对"]
    lines += [f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in fields.items() if v]
    lines += ["---", "", "# " + _md(title), ""]
    for label, field in (("研讯编号", "code"), ("作者", "authors"), ("来源", "source"),
                         ("期刊", "journal"), ("记录日期", "date"), ("DOI", "doi"),
                         ("证据类型", "evidence")):
        if obj.get(field):
            lines.append(f"- **{label}**　{_md(obj[field])}")
    url = link or ("https://doi.org/" + obj["doi"] if obj.get("doi") else "")
    if url:
        lines.append("- [打开原文](" + quote(url, safe=":/?&=%;,+-._~") + ")")
    if "zotero_key" in fields:
        lines.append(f"- [在 Zotero 中查看](zotero://select/library/items/{zotero_key})")
    lines += ["", "> [!note] 资料范围", "> 内容来自研讯本地记录。请对照原文核实结论、数据和适用条件。"]
    if obj.get("excerpt"):
        heading = "论文摘要" if obj.get("evidence") == "论文摘要" else "原始摘录"
        lines += ["", "## " + heading, "", _md(obj["excerpt"])]
    if obj.get("summary"):
        heading = "AI 自动解读" if obj.get("generated") else "已有解读"
        lines += ["", "## " + heading, "", _md(obj["summary"])]
    lines += ["", "## 阅读笔记", "", "### 与课题的关联", "", "### 关键结果与原文位置", "",
              "### 待核实的问题", ""]
    return {"filename": filename, "text": "\n".join(lines)}


def save_or_open(obj, zotero_key=""):
    with _lock:
        folder_path = folder()
        if not folder_path:
            raise ValueError("请先设置文献笔记目录。")
        try:
            match = _match(obj, _index(folder_path))
            if match["state"] == "unknown":
                raise ValueError(match["reason"])
            if match["state"] == "found":
                path = folder_path / match["name"]
                state = "opened"
            else:
                note = render(obj, zotero_key)
                folder_path.mkdir(exist_ok=True)
                _check(folder_path)
                path = folder_path / note["filename"]
                with path.open("x", encoding="utf-8", newline="\n") as f:
                    f.write(note["text"])
                state = "created"
        except FileExistsError:
            raise ValueError("同名文件已存在，未覆盖。请先在笔记目录中核对。") from None
        except (OSError, RuntimeError):
            raise ValueError("无法读写文献笔记，请检查目录、路径长度和权限。") from None
    opened = False
    try:
        if any((p / ".obsidian").is_dir() for p in path.parents):
            os.startfile("obsidian://open?path=" + quote(str(path), safe=""))
            opened = True
        elif state == "opened":
            os.startfile(str(path))
            opened = True
    except (OSError, AttributeError):
        pass
    return dict(state=state, name=path.name, opened=opened)

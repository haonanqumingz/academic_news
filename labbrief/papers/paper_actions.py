"""Single-paper choices for the desktop edition. No scheduling or background retrieval."""

import os
import re
import secrets
import threading
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit

from labbrief import store as s
from labbrief.papers import open_access, paper_pdf
from labbrief.zotero import zotero_local


class WantRequired(ValueError):
    pass


def require_wanted(obj):
    if not s.reading_paper(obj):
        raise ValueError("仅论文支持获取全文。")
    marks = obj["activity"]
    if not marks.get("want") or marks.get("read") or marks.get("dismiss"):
        raise WantRequired("请先将这篇论文标为「想读」，再获取全文。")


def institution(obj, browser):
    url = open_access.article_url(obj)
    try:
        # Use the actual browser profile and its extensions. Never handle browser credentials.
        os.startfile("microsoft-edge:" + url if browser == "edge" else url)
    except (AttributeError, OSError):
        raise ValueError("无法唤起浏览器，请检查浏览器安装和系统网址关联。") from None
    return {"opened": True}


def _filename(obj, url):
    # A publication identifier and host distinguish multiple versions of the same article.
    ident = re.sub(r"[^a-zA-Z0-9._-]", "-", obj.get("doi") or urlsplit(url).path.rsplit("/", 1)[-1])
    return f"研讯-{obj['code']}-{ident[:80].removesuffix('.pdf')}-{urlsplit(url).hostname}.pdf"


def _binding(obj, action):
    wanted_at = obj.get("activity", {}).get("want") if action == "save" else None
    return (s.DB, action, obj["id"], obj["type"], obj["title"], obj.get("doi"), obj.get("url"), wanted_at)


class PaperChoices:
    """A request may only refer to a recent lookup result or a native dialog selection."""

    def __init__(self):
        self._choices = {}
        self._lock = threading.Lock()

    def _offer(self, obj, action, value):
        token = secrets.token_hex(24)
        with self._lock:
            now = monotonic()
            binding = _binding(obj, action)
            for key, (expires, target, _) in list(self._choices.items()):
                if expires <= now or (action == "link" and target == binding):
                    del self._choices[key]
            if len(self._choices) >= 64:
                del self._choices[next(iter(self._choices))]
            self._choices[token] = (now + 900, binding, value)
        return token

    def _read(self, obj, action, token, *, consume=True):
        with self._lock:
            row = self._choices.get(token)
            if not row or row[0] <= monotonic() or row[1] != _binding(obj, action):
                raise ValueError("此次选择已失效或题录已变化，请重新查询或选择 PDF。")
            if consume:
                del self._choices[token]
            return row[2]

    def lookup(self, obj):
        result = open_access.lookup(obj)
        for link in result.get("links", []):
            if link["kind"] == "pdf" and paper_pdf.supported(link["url"]):
                link["ticket"] = self._offer(obj, "save", link["url"])
        return result

    def download(self, obj, token, pick_folder):
        def recheck():
            with s.db() as c:
                current = s.require_doc(c, 1, obj["id"])
                require_wanted(current)
                if _binding(current, "save") != _binding(obj, "save"):
                    raise ValueError("阅读状态或题录已变化，请重新查询全文。")

        self._read(obj, "save", token, consume=False)
        folder = pick_folder()
        if not folder:
            return {"cancelled": True}
        recheck()
        url = self._read(obj, "save", token)
        path = paper_pdf.download(url, Path(folder), _filename(obj, url), before_publish=recheck)
        try:
            size = path.stat().st_size
        except OSError:
            raise ValueError("已执行保存，但无法复核文件大小，请先查看所选文件夹。") from None
        return dict(name=path.name, folder=str(path.parent), size=size)

    def preview(self, obj, pick_pdf):
        if obj["type"] != "paper" or obj.get("wx"):
            raise ValueError("请先关联原始论文。")
        status = zotero_local.status_many([obj])[str(obj["id"])]
        if status["state"] != "existing" or status["pdf"] is not False:
            if status["state"] == "existing" and status["pdf"] is True:
                raise ValueError("Zotero 已有 PDF 附件记录，请先核对现有文件。")
            raise ValueError("尚未确认可链接的 Zotero 条目，请检查收录和附件状态。")
        selected = pick_pdf()
        if not selected:
            return {"cancelled": True}
        path = Path(selected)
        size = paper_pdf.validate(path)
        try:
            info = path.stat()
        except OSError:
            raise ValueError("所选文件不可用，请重新选择。") from None
        key = status["key"]
        ticket = self._offer(obj, "link", (path, info, key))
        return dict(ticket=ticket, key=key, title=obj["title"], name=path.name, size=size, mode="linked_file")

    def attach(self, obj, token):
        path, info, key = self._read(obj, "link", token)
        zotero_local.attach_pdf(obj, path, key, expected_stat=info)
        return {"ok": True}

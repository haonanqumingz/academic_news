"""Local Zotero metadata checks and user-initiated additions to the personal library."""

import hashlib
import hmac
import os
import re
import secrets
import sys
import threading
import unicodedata
from pathlib import Path
from time import monotonic
from urllib.parse import urlsplit
from urllib.request import url2pathname

import requests

import labris
from labbrief import config_storage, store as s
from labbrief.zotero.zotero_record import make_item

BASE = "http://127.0.0.1:23119/api/"
PERSONAL = "users/0/"
KEY = re.compile(r"[A-Z0-9]{8}")
CHANGED = "文库、分类或题录已变化，请重新检查后再添加。"
UNAVAILABLE = "未连接到本机 Zotero。请打开 Zotero 10 或更新版本，检查设置 → 高级中的本机通信选项。"
UNCERTAIN = "无法确认是否已写入，请先检查 Zotero 或重新查重。研讯没有自动重发。"
INVALID = "Zotero 返回的数据不完整，请检查版本或重新连接。"
CONFLICT = "Zotero 已有同名条目，但 DOI 不同。请先在 Zotero 核对版本。"
LIMITED = "Zotero 暂时限制了请求，请稍后重试。"
CHECK_TIMEOUT = "Zotero 检查超时，请稍后重新检查。"
_lock = threading.Lock()
_secret = secrets.token_bytes(32)
_last_target = ("", "")


def _title(value):
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def _doi(item):
    values = labris.dois(item.get("DOI") or "")
    return values[0] if len(values) == 1 else ""


def _data(row):
    data = row.get("data")
    if (not isinstance(data, dict) or row.get("library", {}).get("type") != "user"
            or not KEY.fullmatch(row.get("key", "")) or row["key"] != data.get("key")):
        raise ValueError(INVALID)
    return data


def _paths(rows):
    folders = {r["key"]: r for r in rows}
    paths = {"": "我的文库"}
    for key in folders:
        parts, seen, parent = [], set(), key
        while parent:
            if parent not in folders or parent in seen:
                raise ValueError(CHANGED)
            seen.add(parent)
            parts.append(folders[parent]["name"])
            parent = folders[parent].get("parentCollection")
        paths[key] = "我的文库 / " + " / ".join(reversed(parts))
    return paths


class LocalLibrary:
    def __init__(self, session, *, deadline=None, read_only=False):
        self.read_only = read_only
        self.http = session
        self.deadline = deadline
        self.http.trust_env = False
        self.http.headers["Zotero-API-Version"] = "3"
        self.version = None
        response = self.request("")
        self.server_id = response.headers.get("Zotero-Server-ID")
        if self.read_only and response.headers.get("Zotero-API-Version") != "3":
            raise ValueError("请检查 Zotero 本机 API 是否支持版本 3。")
        if not self.read_only and (not self.server_id or response.headers.get("Zotero-API-Version") != "3"):
            raise ValueError("直接添加需要 Zotero 10 或更新版本，也可以下载 RIS 手动导入。")
        if self.server_id:
            self.http.headers["Zotero-Server-ID"] = self.server_id
        folders = list(self.list_data("collections"))
        self.paths = _paths(folders)
        self.parents = {r["key"]: r.get("parentCollection") for r in folders}

    def request(self, path, *, body=None, params=None, headers=None):
        if self.read_only and (body is not None or path == "local/authorize"):
            raise ValueError("学习连接只允许读取题录。")
        auth = path == "local/authorize"
        writing = body is not None and not auth
        timeout = (2, 120 if auth else 12)
        if self.deadline is not None:
            remaining = self.deadline - monotonic()
            if remaining <= 0:
                raise ValueError(CHECK_TIMEOUT)
            connect = min(0.5, remaining / 2)
            timeout = (connect, min(1.5, remaining - connect))
        try:
            response = self.http.request(
                "GET" if body is None else "POST", BASE + path, params=params, headers=headers,
                json=body, timeout=timeout, allow_redirects=False,
            )
        except requests.RequestException as exc:
            if self.deadline is not None and isinstance(exc, requests.Timeout):
                raise ValueError(CHECK_TIMEOUT) from None
            if auth:
                raise ValueError("未收到授权结果，请检查 Zotero 窗口后重试。") from None
            raise ValueError(UNCERTAIN if writing else UNAVAILABLE) from None
        code = response.status_code
        if code == 403:
            raise ValueError("Zotero 未授权本次添加。" if auth else UNAVAILABLE)
        if code == 429:
            raise ValueError(LIMITED)
        if code in (412, 428):
            raise ValueError(CHANGED)
        if writing and code == 401:
            if sys.platform == "win32":
                config_storage.clear(self.credential_path())
            raise ValueError("Zotero 授权已失效，请重新检查并授权。")
        if code != 200:
            raise ValueError(UNCERTAIN if writing else UNAVAILABLE)
        if path and response.headers.get("Zotero-Server-ID") != self.server_id:
            raise ValueError(UNCERTAIN if writing else CHANGED)
        return response

    def list_data(self, path, **params):
        start = 0
        while True:
            response = self.request(
                PERSONAL + path, params=dict(params, start=start, limit=100, include="data")
            )
            version = response.headers.get("Last-Modified-Version", "")
            total = response.headers.get("Total-Results", "")
            if not version.isdigit() or not total.isdigit():
                raise ValueError(INVALID)
            if self.version is not None and version != self.version:
                raise ValueError(CHANGED)
            self.version = version
            rows = response.json()
            if not isinstance(rows, list) or (not rows and start < int(total)):
                raise ValueError(INVALID)
            for row in rows:
                yield _data(row)
            start += len(rows)
            if start >= int(total):
                return

    def result(self, state, data, match=""):
        paths = [self.paths.get(k, "其他分类") for k in data.get("collections", [])]
        return dict(state=state, title=data["title"], key=data["key"],
                    collection="、".join(paths) or self.paths[""], matchedBy=match)

    def _candidates(self, query, mode):
        for row in self.list_data("items/top", q=query, qmode=mode, includeTrashed=0):
            if not row.get("deleted") and row.get("itemType") not in {"note", "annotation", "attachment"}:
                yield row

    def duplicate(self, item):
        doi, link = _doi(item), labris.url(item.get("url"))
        if doi or link:
            for row in self._candidates(doi or link, "fields"):
                if doi and doi == _doi(row):
                    return self.result("existing", row, "DOI")
                if not doi and link == labris.url(row.get("url")):
                    return self.result("existing", row, "链接")
        # Use distinctive title terms for candidate retrieval. Never equate a substring match.
        title = _title(item["title"])
        words = sorted(re.findall(r"[^\W_]+", title), key=len, reverse=True)
        query = " ".join(words[:3]) or title
        for row in self._candidates(query, "titleCreatorYear"):
            if title != _title(row.get("title")):
                continue
            if doi and _doi(row) and doi != _doi(row):
                raise ValueError(CONFLICT)
            return self.result("existing", row, "标题")
        return None

    def has_pdf(self, key):
        """Check attachment records only, without testing whether a file is locally available."""
        incomplete = False
        for row in self.list_data(f"items/{key}/children", itemType="attachment", includeTrashed=0):
            mode = row.get("linkMode")
            if row.get("deleted") or row.get("itemType") != "attachment" or mode == "linked_url":
                continue
            if row.get("parentItem") != key or mode not in ("imported_file", "imported_url", "linked_file"):
                incomplete = True
                continue
            mime = (row.get("contentType") or "").partition(";")[0].strip().lower()
            if mime == "application/pdf" or (
                mime in ("", "application/octet-stream") and (row.get("filename") or "").lower().endswith(".pdf")
            ):
                return True
            if mime in ("", "application/octet-stream") and not row.get("filename"):
                incomplete = True
        return None if incomplete else False

    def credential_path(self):
        return config_storage.user_path("zotero", 1)

    def authorize(self):
        if self.read_only:
            raise ValueError("学习连接只允许读取题录。")
        # Remember only grants explicitly marked persistent, protected by Windows DPAPI.
        path = self.credential_path()
        if sys.platform == "win32":
            try:
                grant = config_storage.read(path) or {}
            except Exception:
                raise ValueError("无法读取本机 Zotero 授权，请检查当前 Windows 账户。") from None
            if grant.get("server") == self.server_id and grant.get("key"):
                return grant["key"]
        grant = self.request("local/authorize", body={"appName": "研讯 · Lab Brief"}).json()
        key = grant.get("key")
        if not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9]{32}", key):
            raise ValueError(INVALID)
        if grant.get("remember") is True and sys.platform == "win32":
            config_storage.write(path, {"server": self.server_id, "key": key})
        return key

    def preview(self, item):
        payload = s.pack([self.server_id, item, sorted(self.paths.items())])
        return hmac.new(_secret, payload.encode(), hashlib.sha256).hexdigest()

    def _create_and_read(self, item, grant):
        response = self.request(PERSONAL + "items", body=[item], headers={
            "Zotero-API-Key": grant,
            "Zotero-Write-Token": secrets.token_hex(16),
            "If-Unmodified-Since-Version": self.version,
        })
        try:
            result = response.json()
        except requests.JSONDecodeError:
            raise ValueError(UNCERTAIN) from None
        if isinstance(result, dict) and result.get("failed"):
            if item["itemType"] == "attachment":
                raise ValueError("Zotero 拒绝链接文件，请检查个人文库和文件路径。")
            raise ValueError("Zotero 未能保存这条题录，请核对文献字段或下载 RIS。")
        try:
            key = result["successful"]["0"]["key"]
            if not KEY.fullmatch(key) or result["success"]["0"] != key:
                raise ValueError(UNCERTAIN)
            saved = _data(self.request(PERSONAL + "items/" + key).json())
            if saved["key"] != key or saved["itemType"] != item["itemType"] or saved.get("deleted"):
                raise ValueError(UNCERTAIN)
            return saved
        except (AttributeError, TypeError, KeyError, ValueError):
            raise ValueError(UNCERTAIN) from None

    def create(self, item, collection):
        target = [collection] if collection else []
        saved = self._create_and_read(dict(item, collections=target), self.authorize())
        if (_title(saved.get("title")) != _title(item["title"]) or _doi(saved) != _doi(item)
                or saved.get("collections", []) != target):
            raise ValueError(UNCERTAIN)
        return self.result("saved", saved)

    def verify_pdf_parent(self, item, key):
        parent = _data(self.request(PERSONAL + "items/" + key).json())
        if (parent["key"] != key or parent.get("deleted") or parent.get("parentItem")
                or parent.get("itemType") not in ("journalArticle", "conferencePaper", "preprint", "manuscript")):
            raise ValueError(CHANGED)
        doi = _doi(item)
        if doi and parent.get("DOI"):
            if doi != _doi(parent):
                raise ValueError(CONFLICT)
        elif item["title"] == item.get("url") or _title(item["title"]) != _title(parent.get("title")):
            raise ValueError("未能按 DOI 或完整题名核对目标文献，请在 Zotero 核对。")
        pdf = self.has_pdf(key)
        if pdf is None:
            raise ValueError("Zotero 附件信息不完整，请先确认是否已有 PDF。")
        if pdf:
            raise ValueError("该题录已有 PDF 附件记录，未重复添加。")

    def link_pdf(self, parent, path, grant):
        # Zotero's fromJSON processes fields in order. Set linkMode before path.
        attachment = dict(itemType="attachment", parentItem=parent, linkMode="linked_file",
                          path=str(path), contentType="application/pdf", title="PDF")
        saved = self._create_and_read(attachment, grant)
        if (saved.get("parentItem") != parent or saved.get("linkMode") != "linked_file"
                or saved.get("contentType") != "application/pdf"):
            raise ValueError(UNCERTAIN)
        location = saved.get("path")
        if not isinstance(location, str):
            raise ValueError(UNCERTAIN)
        if location.startswith("attachments:"):
            # A configured linked attachment base directory can make path relative.
            # Ask only about the new attachment and never follow the returned URL.
            try:
                endpoint = PERSONAL + "items/" + saved["key"] + "/file/view/url"
                url = urlsplit(self.request(endpoint).content.decode("utf-8"))
                if url.scheme != "file" or url.netloc or url.query or url.fragment:
                    raise ValueError(UNCERTAIN)
                location = url2pathname(url.path)
            except (OSError, ValueError):
                raise ValueError(UNCERTAIN) from None
        if Path(location) != path:
            raise ValueError(UNCERTAIN)
        return dict(state="linked", key=parent, attachmentKey=saved["key"])


def _checked_pdf(path, expected):
    from labbrief.papers import paper_pdf

    paper_pdf.validate(path)
    info = path.stat()
    if expected is not None and (
        not os.path.samestat(info, expected)
        or info.st_size != expected.st_size or info.st_mtime_ns != expected.st_mtime_ns
    ):
        raise ValueError("所选文件已变化，请重新选择并确认。")
    return info


def attach_pdf(obj, path: Path, expected_key: str, *, expected_stat=None):
    """Link one selected file after explicit user approval. Never upload its bytes."""
    if not s.PERSONAL or not isinstance(expected_key, str) or not KEY.fullmatch(expected_key):
        raise ValueError("请选择本机 Zotero 个人文库中的题录。")
    item = make_item(obj)
    if item["itemType"] == "webpage":
        raise ValueError("请先关联原始论文。")
    if not _lock.acquire(blocking=False):
        raise ValueError("上一条 Zotero 请求尚未完成，请检查授权窗口或稍后重试。")
    try:
        initial = _checked_pdf(path, expected_stat)
        with requests.Session() as session:
            library = LocalLibrary(session)
            library.verify_pdf_parent(item, expected_key)
            grant = library.authorize()
            # The authorization prompt can remain open for two minutes.
            _checked_pdf(path, initial)
            return library.link_pdf(expected_key, path, grant)
    except (AttributeError, KeyError, TypeError, requests.JSONDecodeError):
        raise ValueError(INVALID) from None
    except OSError:
        raise ValueError("无法读取所选 PDF 或访问本机授权文件，请检查文件和权限。") from None
    finally:
        _lock.release()


def _status(state, match=None, reason=""):
    match = match or {}
    return dict(state=state, key=match.get("key", ""), collection=match.get("collection", ""),
                matchedBy=match.get("matchedBy", ""), pdf=None, reason=reason)


def status_many(objects):
    """Check one small batch in a single personal library snapshot, without authorizing a write."""
    if len(objects) > 10:
        raise ValueError("一次最多检查 10 篇题录。")
    if not objects:
        return {}
    results = {}
    try:
        with requests.Session() as session:
            library = LocalLibrary(session, deadline=monotonic() + 6)
            for obj in objects:
                doc = str(obj["id"])
                try:
                    item = make_item(obj)
                except ValueError:
                    results[doc] = _status("unknown", reason="题录信息不足，请先核对原始题名。")
                    continue
                try:
                    match = library.duplicate(item)
                except ValueError as exc:
                    if str(exc) != CONFLICT:
                        raise
                    results[doc] = _status("unknown", reason=CONFLICT)
                    continue
                if not match:
                    results[doc] = _status("missing")
                    continue
                results[doc] = _status("existing", match)
                results[doc]["pdf"] = library.has_pdf(match["key"])
                if results[doc]["pdf"] is None:
                    results[doc]["reason"] = "Zotero 附件信息不完整，无法确认是否有 PDF。"
    except (ValueError, AttributeError, KeyError, TypeError, OSError) as exc:
        # Keep confirmed rows on disconnection, but never mix different library versions.
        if str(exc) == CHANGED:
            reason = "Zotero 文库已变化，请重新检查。"
            return {str(obj["id"]): _status("unknown", reason=reason) for obj in objects}
        reason = str(exc) if str(exc) in (UNAVAILABLE, LIMITED, CHECK_TIMEOUT) else INVALID
        for obj in objects:
            doc = str(obj["id"])
            if doc not in results:
                results[doc] = _status("unknown", reason=reason)
            elif (results[doc]["state"] == "existing" and results[doc]["pdf"] is None
                  and not results[doc]["reason"]):
                results[doc]["reason"] = "未能核对 PDF 附件。" + reason
    return results


def transfer(obj, selection=None):
    """Recheck the record and target immediately before an explicit save."""
    global _last_target
    item = make_item(obj)
    if not _lock.acquire(blocking=False):
        raise ValueError("上一条 Zotero 请求尚未完成，请检查授权窗口或稍后重试。")
    try:
        with requests.Session() as session:
            library = LocalLibrary(session)
            existing = library.duplicate(item)
            if existing:
                return existing
            preview = library.preview(item)
            if selection is None:
                server, last = _last_target
                labels = {"preprint": "预印本", "webpage": "网页", "journalArticle": "期刊论文"}
                return dict(
                    state="ready", title=item["title"], doi=item.get("DOI", ""),
                    type=labels.get(item["itemType"], "文献"), preview=preview,
                    defaultKey=last if server == library.server_id and last in library.paths else "",
                    collections=[dict(key=k, name=v) for k, v in sorted(
                        library.paths.items(), key=lambda pair: pair[1]
                    )],
                )
            if selection.preview != preview or selection.collection not in library.paths:
                raise ValueError(CHANGED)
            result = library.create(item, selection.collection)
            _last_target = (library.server_id, selection.collection)
            return result
    except (AttributeError, KeyError, TypeError, requests.JSONDecodeError):
        raise ValueError(INVALID) from None
    except OSError:
        raise ValueError("无法保存 Zotero 授权，请检查个人数据目录的权限。") from None
    finally:
        _lock.release()


def open_item(key):
    if not KEY.fullmatch(key):
        raise ValueError("Zotero 条目编号无效")
    try:
        os.startfile("zotero://select/library/items/" + key)
    except (AttributeError, OSError):
        raise ValueError("无法唤起 Zotero，请检查桌面程序及链接关联。") from None


def ris(obj):
    item = make_item(obj)
    types = {"journalArticle": "JOUR", "preprint": "UNPB", "webpage": "ELEC"}
    lines = ["TY  - " + types.get(item["itemType"], "GEN")]

    def add(tag, value):
        if value:
            lines.append(tag + "  - " + " ".join(value.split()))

    add("TI", item["title"])
    for author in item.get("creators", []):
        add("AU", author.get("name") or ", ".join(filter(None, (
            author.get("lastName"), author.get("firstName")
        ))))
    for tag, field in (("DO", "DOI"), ("UR", "url"), ("PY", "date"), ("JO", "publicationTitle"),
                       ("AB", "abstractNote"), ("VL", "volume"), ("IS", "issue")):
        add(tag, item.get(field))
    return {"text": "\r\n".join(lines + ["ER  - ", ""]), "filename": f"LabBrief-{obj['id']}.ris"}

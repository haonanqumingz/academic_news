"""Public Crossref journal metadata. No account or local library access."""

import re
import unicodedata
from urllib.parse import urlencode

import requests

from labbrief.feeds import sources
from labris import DOI


_BASE = "https://api.crossref.org/journals"
_ISSN = re.compile(r"(?:ISSN\s*:?\s*)?([0-9]{4})[\s‐‑–-]?([0-9]{3}[0-9X])", re.I)


def normalize_issn(text):
    if not isinstance(text, str):
        return ""
    match = _ISSN.fullmatch(unicodedata.normalize("NFKC", text).strip())
    if not match:
        return ""
    code = "".join(match.groups()).upper()
    total = sum((8 - i) * int(ch) for i, ch in enumerate(code[:7]))
    if code == "00000000" or "0123456789X"[-total % 11] != code[-1]:
        return ""
    return code[:4] + "-" + code[4:]


def _request(path, *, missing_ok=False):
    try:
        message = sources.request_crossref(_BASE + path, allow_redirects=False)
    except requests.HTTPError as exc:
        status = getattr(exc.response, "status_code", None)
        if status == 404 and missing_ok:
            return None
        raise ValueError(f"Crossref 期刊查询失败（HTTP {status}），请稍后重试。") from None
    except (OSError, ValueError, KeyError, TypeError):
        raise ValueError("暂时无法读取 Crossref 期刊数据，请稍后重试。") from None
    if not isinstance(message, dict):
        raise ValueError("Crossref 返回的期刊数据格式不正确。")
    return message


def _items(path):
    rows = _request(path).get("items")
    if not isinstance(rows, list):
        raise ValueError("Crossref 未返回期刊列表。")
    return (row for row in rows if isinstance(row, dict))


def _codes(row):
    values = row.get("ISSN")
    return {code for v in values if (code := normalize_issn(v))} if isinstance(values, list) else set()


def _journal(row):
    codes = _codes(row)
    title = row.get("title")
    name = sources.plain(title) if isinstance(title, str) else ""
    if not codes or not name:
        return None
    # A print and electronic ISSN can lead to the same Crossref journal record.
    # Stable ordering avoids duplicate subscriptions when the API reorders its arrays.
    typed = row.get("issn-type")
    if isinstance(typed, list):
        for kind in ("print", "electronic"):
            preferred = {normalize_issn(t.get("value")) for t in typed
                         if isinstance(t, dict) and t.get("type") == kind}
            if codes.intersection(preferred):
                codes &= preferred
                break
    return {"name": name, "issn": min(codes), "publisher": sources.plain(row.get("publisher"))}


def _exact(code):
    row = _request("/" + code, missing_ok=True)
    if row is None:
        return None
    journal = _journal(row)
    if not journal or code not in _codes(row):
        raise ValueError("Crossref 返回的期刊与指定 ISSN 不符。")
    return journal


def verify(issn):
    code = normalize_issn(issn)
    if not code:
        raise ValueError("请检查 ISSN 的格式和校验位。")
    journal = _exact(code)
    if not journal:
        raise ValueError("Crossref 未收录该 ISSN，请核对期刊。")
    return journal


def lookup(query):
    """Resolve a complete ISSN directly, otherwise search the public journal catalog."""
    text = unicodedata.normalize("NFKC", query).strip() if isinstance(query, str) else ""
    if not text:
        return []
    code = normalize_issn(text)
    if code:
        journal = _exact(code)
        return [journal] if journal else []
    if _ISSN.fullmatch(text):
        raise ValueError("ISSN 校验位不正确。")
    if (len(text) > 160 or not any(c.isalnum() for c in text)
            or re.search(r"[:][/\\]|[@\\=<>\x00-\x1f\x7f]", text)
            or sources._PRIVATE_TERM.search(text)):
        raise ValueError("请仅输入公开期刊名或 ISSN。")
    text = " ".join(text.split())
    results, seen = [], set()
    for row in _items("?" + urlencode({"query": text, "rows": 12})):
        journal = _journal(row)
        if journal and seen.isdisjoint(_codes(row)):
            results.append(journal)
            seen.update(_codes(row))
    return results


def read_journal(issn, name):
    """Only accept works independently listing the requested print or online ISSN."""
    code = normalize_issn(issn)
    if not code or not isinstance(name, str) or not name.strip():
        raise ValueError("请先核对期刊名称与 ISSN。")
    # Exclude reference lists and other large fields the reader will not use.
    rows = _items(f"/{code}/works?sort=published&order=desc&rows=30"
                  "&select=DOI,title,author,type,ISSN,published,published-online,update-to,abstract")
    papers = {}
    for row in rows:
        doi, titles = row.get("DOI"), row.get("title")
        if (row.get("type") != "journal-article" or row.get("update-to") or code not in _codes(row)
                or not isinstance(doi, str) or not DOI.fullmatch(doi)
                or not isinstance(titles, list) or not titles or not isinstance(titles[0], str)):
            continue
        try:
            item = sources.crossref(row)
        except (IndexError, ValueError, AttributeError, TypeError):
            continue
        if item["title"]:
            item.update(source=name, journal=name)
            papers.setdefault(item["doi"], item)
    return sorted(papers.values(), key=lambda item: item["date"], reverse=True)[:30]

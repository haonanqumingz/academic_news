"""Convert a visible Lab Brief record to Zotero Web API v3 metadata, without I/O."""

import datetime as dt
import ipaddress
import re
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

import labris
from labbrief.recommendations import editor

_LOCAL_PATH = re.compile(r"file:/{1,3}|(?:^|\s)(?:[a-z]:[\\/]|\\\\|/(?:home|users|mnt|tmp|var)/)", re.I)
_SENSITIVE_PATH = re.compile(
    r"(?:^|[/;])(?:token|access[_-]?token|auth|api[_-]?key|secret|session(?:id)?|jsessionid)[=/]", re.I
)
_ORGANIZATION = re.compile(
    r"\b(?:collaboration|consortium|group|team|university|institute|laboratory|committee|society)\b", re.I
)
_ARXIV_ID = re.compile(r"(\d{4}\.\d{4,5}|[a-z.-]+/\d{7})(?:v\d+)?(?:\.pdf)?", re.I)


def public_url(value):
    link = labris.url(value)
    if not link:
        return ""
    parts = urlsplit(link)
    host = parts.hostname.rstrip(".").lower()
    if "@" in parts.netloc or host.endswith((".local", ".localhost", ".internal", ".lan")):
        return ""
    try:
        if not ipaddress.ip_address(host).is_global:
            return ""
    except ValueError:
        if "." not in host or re.fullmatch(r"[\d.]+", host):
            return ""
    path = unquote(parts.path)
    if "\\" in path or _SENSITIVE_PATH.search(path) or _LOCAL_PATH.search(path):
        return ""
    # Keep public article identifiers, never arbitrary query values or signed download links.
    query = parse_qsl(parts.query, keep_blank_values=True)
    if host == "mp.weixin.qq.com":
        query = [(k, v) for k, v in query if k in {"__biz", "mid", "idx", "sn"}]
        if path.rstrip("/") == "/s" and not query:
            return ""
        return parts._replace(query=urlencode(query)).geturl()
    safe_ids = {"id", "articleid", "article_id", "p", "tid"}
    if any(k.lower() not in safe_ids or not v.isdigit() for k, v in query):
        return ""
    return link


def _text(value):
    text = str(value or "").strip()
    if _LOCAL_PATH.search(text) or any(public_url(u) != u for u in re.findall(r"https?://\S+", text, re.I)):
        return ""
    return text


def _creators(authors):
    for name in re.split(r"[;；]", _text(authors)):
        name = re.sub(r"(?:\bet al\.?|等)$", "", name.strip(), flags=re.I).strip(" ,，")
        if not name:
            continue
        if _ORGANIZATION.search(name):
            yield {"creatorType": "author", "name": name}
        elif "," in name or "，" in name:  # RIS AU fields use family, given.
            last, first = re.split(r"[,，]", name, maxsplit=1)
            yield {"creatorType": "author", "firstName": first.strip(), "lastName": last.strip()}
        elif len(name.split()) == 1 or re.search(r"[\u3400-\u9fff]", name):
            yield {"creatorType": "author", "name": name}
        else:
            parts = name.split()
            start = len(parts) - 1
            while start > 1 and parts[start - 1].lower() in {"van", "von", "de", "den", "der", "da", "la"}:
                start -= 1
            yield {
                "creatorType": "author",
                "firstName": " ".join(parts[:start]),
                "lastName": " ".join(parts[start:]),
            }


def _date(value):
    text = str(value or "").replace("/", "-")
    if not re.fullmatch(r"\d{4}(?:-\d{1,2}(?:-\d{1,2})?)?", text):
        return ""
    try:
        parts = [int(n) for n in text.split("-")]
        date = dt.date(*(parts + [1] * (3 - len(parts))))
    except ValueError:
        return ""
    return date.isoformat()[: 4 + 3 * (len(parts) - 1)]


def record_title(obj, link):
    title = _text(obj.get("title"))
    if obj.get("title") == obj.get("url"):
        title = link
    if not title:
        raise ValueError("请先补充有效的原始题名，题名不能包含本机路径或私密链接。")
    return title


def make_item(obj):
    """Map only bibliographic fields. The caller supplies the destination collection."""
    link = public_url(obj.get("url"))
    title = record_title(obj, link)

    source = _text(obj.get("source"))
    journal = _text(obj.get("journal"))
    parts = urlsplit(link)
    host = parts.hostname or ""
    # OpenAlex supplementation replaces the excerpt but retains the search engine's other fields.
    search = source.startswith("联网检索") or (
        source == "OpenAlex" and any(x["name"].startswith("联网检索") for x in obj.get("origins", []))
    )
    paper = obj.get("type") == "paper" and not obj.get("wx") and host != "mp.weixin.qq.com"
    item = {"title": title, "creators": list(_creators(obj.get("authors"))), "tags": [], "relations": {}}
    if paper:
        doi = obj.get("doi") or ""
        if labris.DOI.fullmatch(doi):
            item["DOI"] = doi
            link = link or "https://doi.org/" + doi
        arxiv_doi = doi.lower().startswith("10.48550/arxiv.")
        arxiv = (
            arxiv_doi or host in {"arxiv.org", "www.arxiv.org", "export.arxiv.org"}
            or journal.startswith("arXiv") or source.startswith("arXiv")
        )
        if arxiv or obj.get("preprint"):
            item["itemType"] = "preprint"
            if arxiv:
                item["repository"] = "arXiv"
                if arxiv_doi:
                    identifier = doi[len("10.48550/arxiv."):]
                elif journal.startswith("arXiv:"):
                    identifier = journal.removeprefix("arXiv:")
                else:
                    identifier = parts.path.split("/", 2)[-1]
                match = _ARXIV_ID.fullmatch(identifier)
                if match:
                    item["archiveID"] = "arXiv:" + match[1]
        else:
            item["itemType"] = "journalArticle"
            if journal and not search and not journal.startswith(("OpenAlex", "Crossref")):
                item["publicationTitle"] = journal
        if editor._can_summarize(obj) and (abstract := _text(obj["excerpt"])):
            item["abstractNote"] = abstract
    else:
        item["itemType"] = "webpage"
        if source and not search and source not in {"个人收录", "组内分享", "RIS"}:
            item["websiteTitle"] = source
    if link:
        item["url"] = link
    # Search can substitute crawl dates. Repost dates aren't original publication dates.
    if not search and obj.get("evidence") not in {"转载索引 · 转载日期", "科学漫游", "WechRss 题录"}:
        if date := _date(obj.get("date")):
            item["date"] = date
    return item

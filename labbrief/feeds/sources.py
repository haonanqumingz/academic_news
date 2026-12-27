"""Only operator-configured public sources are fetched. Submissions are never crawled."""

import datetime as dt
import html
import json
import os
import re
import threading
import time
from email.utils import parsedate_to_datetime
from urllib.parse import quote, unquote, urljoin, urlsplit

import requests
from defusedxml import ElementTree as XML

from labris import dois, url

CN = dt.timezone(dt.timedelta(hours=8))
WX = "https://raw.githubusercontent.com/osnsyc/Wechat-Scholar/main/channels/"
WX_LIMIT = 10
ARXIV_QUERY = (
    '(cat:cond-mat.mtrl-sci+OR+cat:physics.chem-ph)+AND+'
    '(all:"machine+learning"+OR+all:"interatomic+potential"+OR+all:"force+field"'
    '+OR+all:MLIP+OR+all:MLFF+OR+all:"molecular+dynamics"+OR+all:"density+functional"+OR+all:equivariant)'
)
ARXIV_ENDPOINT = (
    f"https://export.arxiv.org/api/query?search_query={ARXIV_QUERY}"
    "&sortBy=submittedDate&sortOrder=descending&max_results=40"
)
OPENALEX_ISSNS = (
    "0028-0836|2041-1723|2522-5839|1476-1122|2662-8457|2375-2548|"
    "2057-3960|0031-9007|0002-7863|1549-9618|0021-9606"
)
OPENALEX_ENDPOINT = (
    "https://api.openalex.org/works?"
    "search=machine+learning+interatomic+potential+force+field+MLIP+molecular+dynamics+density+functional"
    f"&filter=primary_location.source.issn:{OPENALEX_ISSNS},has_abstract:true,type:article|review"
    "&sort=publication_date:desc&per-page=30"
)
# display name, topic, endpoint, protocol
SOURCES = {
    "arxiv": ("arXiv · 材料与力场前沿", "paper", ARXIV_ENDPOINT, "arxiv"),
    "openalex": ("OpenAlex · 顶刊材料与力场", "paper", OPENALEX_ENDPOINT, "openalex"),
    "npj": ("npj Computational Materials", "paper", "https://www.nature.com/npjcompumats.rss", "rss"),
    "nmat": ("Nature Materials", "paper", "https://www.nature.com/nmat.rss", "rss"),
    "prl": ("Physical Review Letters", "paper", "https://feeds.aps.org/rss/recent/prl.xml", "rss"),
    "openai": ("OpenAI", "ai", "https://openai.com/news/rss.xml", "rss"),
    "hf": ("Hugging Face", "ai", "https://huggingface.co/blog/feed.xml", "rss"),
    "wxmat": ("材料人", "paper", WX + "gh_41c13c76eca8.xml", "wechat"),
    "wxmse": ("材料科学与工程", "paper", WX + "gh_3ac945bf7902.xml", "wechat"),
    "wxai": ("机器之心", "ai", WX + "gh_dbc0a5474692.xml", "wechat"),
}
JOURNALS = {
    "crossref": ("npj Computational Materials", "2057-3960"),
    "jctc": ("Journal of Chemical Theory and Computation", "1549-9618"),
    "prb": ("Physical Review B", "2469-9950"),
    "jcp": ("The Journal of Chemical Physics", "0021-9606"),
}
if os.getenv("LAB_MODE") == "personal":
    JOURNALS.update(
        ted=("IEEE Transactions on Electron Devices", "0018-9383"),
        apl=("Applied Physics Letters", "0003-6951"),
    )
for code, (journal, issn) in JOURNALS.items():
    SOURCES[code] = (
        "Crossref · " + journal,
        "paper",
        f"https://api.crossref.org/journals/{issn}/works?sort=published&order=desc&rows=30",
        "crossref",
    )

_crossref_lock = threading.Lock()
_next_request = 0.0


def request_crossref(endpoint):
    """Share a serial queue across journal collection and interactive DOI lookups."""
    global _next_request
    with _crossref_lock:
        time.sleep(max(0, _next_request - time.monotonic()))
        try:
            return json.loads(fetch(endpoint))["message"]
        finally:
            _next_request = time.monotonic() + 1


TAGS = {
    "机器学习势": r"machine[- ]learn\w* (?:interatomic |force |atomic )?(?:potential|force field)|interatomic potentials?|\b(?:MLI?Ps?|MLFFs?)\b|机器学习势|机器学习力场|\bNEP\b",
    "分子动力学": r"molecular dynamics|\bAIMD\b|分子动力学",
    "第一性原理": r"first.principles|density functional|\bDFT\b|第一性原理",
    "传热": r"thermal (transport|conduct|boundary)|传热|热导",
    "固态电池": r"solid.state batter|固态电池|solid electrolyte",
    "声子": r"phonon|声子",
    "智能体": r"\bagent(s|ic)?\b|智能体",
    "开源": r"open.source|open.weight|开源",
    "能源": r"energy|能源",
    "气候": r"climate|气候",
}


def plain(s):
    return " ".join(html.unescape(re.sub("<[^>]*>", " ", html.unescape(str(s or "")))).split())


def tags(item):
    text = item["title"] + " " + item.get("excerpt", "")
    return list(
        dict.fromkeys(item.get("tags", []) + [k for k, v in TAGS.items() if re.search(v, text, re.I)])
    )


def dateval(value):
    try:
        return parsedate_to_datetime(value).astimezone(CN).date().isoformat()
    except (ValueError, TypeError, OverflowError):
        return value[:10] if re.match(r"^\d{4}-\d\d-\d\d", value) else ""


def publication_time(value):
    try:
        try:
            published = parsedate_to_datetime(value)
        except (ValueError, TypeError):
            published = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if not published.tzinfo:
            published = published.replace(tzinfo=CN)
        return published.astimezone(CN).isoformat(timespec="seconds")
    except (ValueError, TypeError, OverflowError):
        return dateval(value)


def latest_wechat(items):
    """Cap unique articles, including feeds that are oldest-first or repeat links."""
    newest = sorted(items, key=lambda r: r.get("published") or r["date"], reverse=True)
    unique = {}
    for row in newest:
        unique.setdefault(row["url"], row)
        if len(unique) == WX_LIMIT:
            break
    return list(unique.values())


def rss(body, name, topic, protocol="rss"):
    root = XML.fromstring(body)
    for node in root.iter():
        if node.tag.split("}")[-1] not in ("item", "entry"):
            continue
        fields = {}
        for child in node:
            tag = child.tag.split("}")[-1]
            val = "".join(child.itertext()).strip() or child.get("href", "")
            if val:
                fields.setdefault(tag, []).append(val)

        def first(*keys):
            return next((fields[k][0] for k in keys if k in fields), "")

        link = url(first("link", "url", "guid"))
        title = plain(first("title"))
        if not title or not link:
            continue
        excerpt = plain(first("description", "summary", "encoded", "content"))
        if (
            topic == "paper"
            and excerpt.endswith(title)
            and ("Published online:" in excerpt or excerpt == title)
        ):
            excerpt = ""
        clue = protocol == "wechat"
        doi = (
            "" if clue or topic != "paper" else next(iter(dois(first("doi", "identifier") or link)), "")
        )
        if (
            topic == "paper"
            and not clue
            and re.match(
                r"^(Correction|Erratum|Retraction|Publisher Correction|Author Correction)\b", title, re.I
            )
        ):
            continue
        when = first("pubDate", "date", "published", "updated")
        yield dict(
            type="clue" if clue else topic,
            topic=topic,
            title=title[:700],
            url=link,
            doi=doi,
            candidates=dois(title + " " + excerpt) if clue else [],
            source=name,
            journal=name if topic == "paper" and not clue else "",
            authors="; ".join(fields.get("creator", fields.get("author", [])))[:800],
            date=dateval(when),
            **({"published": publication_time(when)} if clue else {}),
            excerpt=excerpt[:3000],
            evidence="订阅描述" if excerpt else "仅题录",
        )


def crossref(row):
    stamp = (row.get("published-online") or row.get("published") or {}).get("date-parts", [[]])[0]
    authors = [
        " ".join([a.get("given", ""), a.get("family", a.get("name", ""))]).strip()
        for a in row.get("author", [])
    ]
    abstract = re.sub(r"^Abstract\s*", "", plain(row.get("abstract", "")), flags=re.I)
    doi = row["DOI"].lower()
    return dict(
        type="paper",
        topic="paper",
        title=plain(row["title"][0]),
        doi=doi,
        url="https://doi.org/" + doi,
        journal=plain((row.get("container-title") or [""])[0]),
        date="-".join(f"{n:02}" for n in stamp),
        authors="; ".join(authors)[:800],
        excerpt=abstract[:8000],
        source="Crossref",
        preprint=row.get("type") == "posted-content",
        evidence="论文摘要" if abstract else "仅题录",
    )


def fetch(endpoint):
    with requests.get(
        endpoint,
        timeout=(6, 22),
        stream=True,
        headers={"User-Agent": "LabBrief/1.0 (research journal reader)"},
    ) as r:
        r.raise_for_status()
        body = bytearray()
        for chunk in r.iter_content(65536):
            body.extend(chunk)
            if len(body) > 8 * 1024 * 1024:
                raise ValueError("订阅源超过 8 MiB")
        return bytes(body)


def is_pdf_link(link):
    """Skip recognizable PDF resources when a page or cover is expected."""
    return bool(re.search(
        r"\.pdf(?:[/?#&;]|$)|/(?:e?pdf|pdfdirect)(?:[/?#]|$)|[?&]pdf(?:=|&|$)|[?&](?:format|type)=pdf(?:[&#]|$)",
        unquote(link), re.I,
    ))


def _check_cover_redirect(response, **kwargs):
    if response.is_redirect and is_pdf_link(response.headers["Location"]):
        response.close()
        raise requests.RequestException("Cover lookup redirected to a PDF")


def fetch_article_image(article_url):
    """Best-effort extraction of og:image / twitter:image from a public article page."""
    link = url(article_url)
    if not link or is_pdf_link(link):
        return ""
    host = (urlsplit(link).hostname or "").lower()
    if not host or host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        return ""
    try:
        with requests.get(
            link,
            timeout=(5, 10),
            stream=True,
            allow_redirects=True,
            hooks={"response": _check_cover_redirect},
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/125.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml;q=0.9",
            },
        ) as r:
            if not r.ok or "html" not in (r.headers.get("content-type") or "").lower():
                return ""
            chunks = bytearray()
            for chunk in r.iter_content(32768):
                chunks.extend(chunk)
                if len(chunks) >= 262144:
                    break
            text = chunks.decode("utf-8", errors="ignore")
            final_url = r.url
        for pattern in (
            r'<meta[^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\'][^>]+content=["\']([^"\']+)["\']',
            r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|twitter:image)["\']',
        ):
            m = re.search(pattern, text, flags=re.I)
            if not m:
                continue
            cand = html.unescape(m.group(1)).strip()
            if not cand:
                continue
            cand = urljoin(final_url, cand)
            if cand.startswith("http://"):
                cand = "https://" + cand[7:]
            cand = url(cand)[:1000]
            if not cand.startswith("https://") or is_pdf_link(cand):
                continue
            low = cand.lower()
            if any(
                bad in low
                for bad in (
                    "favicon",
                    "apple-touch-icon",
                    "default-share",
                    "spacer.gif",
                    "arxiv-logo",
                    "logo-fb",
                    "site-logo",
                    "nature-logo",
                    "springernature",
                )
            ):
                continue
            return cand
    except Exception:
        return ""
    return ""


def _decode_openalex_abstract(inv):
    if not isinstance(inv, dict) or not inv:
        return ""
    positions = {}
    for word, idxs in inv.items():
        if not isinstance(idxs, list):
            continue
        for pos in idxs:
            if isinstance(pos, int) and pos >= 0:
                positions[pos] = str(word)
    if not positions:
        return ""
    return plain(" ".join(positions[i] for i in sorted(positions)))


def arxiv_feed(body, name, topic):
    root = XML.fromstring(body)
    for node in root:
        if node.tag.split("}")[-1] != "entry":
            continue
        title = ""
        summary = ""
        link = ""
        published = ""
        authors = []
        for child in node:
            tag = child.tag.split("}")[-1]
            if tag == "title":
                title = plain("".join(child.itertext()))
            elif tag == "summary":
                summary = plain("".join(child.itertext()))
            elif tag == "id":
                link = "".join(child.itertext()).strip()
            elif tag == "published":
                published = "".join(child.itertext()).strip()
            elif tag == "author":
                for sub in child:
                    if sub.tag.split("}")[-1] == "name":
                        val = plain("".join(sub.itertext()))
                        if val:
                            authors.append(val)
        if not title or not link:
            continue
        m = re.search(r"arxiv\.org/abs/([0-9]{4}\.[0-9]{4,5})", link, re.I)
        arxiv_id = m.group(1) if m else ""
        clean_url = f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else url(link)
        if not clean_url:
            continue
        yield dict(
            type="paper",
            topic=topic,
            title=title[:700],
            url=clean_url,
            doi="",
            source=name,
            journal=f"arXiv:{arxiv_id}" if arxiv_id else "arXiv",
            authors="; ".join(authors)[:800],
            date=dateval(published),
            excerpt=summary[:8000],
            preprint=True,
            evidence="论文摘要" if summary else "仅题录",
        )


def openalex_feed(body, name, topic):
    data = json.loads(body)
    for row in data.get("results") or []:
        title = plain(row.get("title") or row.get("display_name") or "")
        if not title:
            continue
        if re.match(
            r"^(Correction|Erratum|Retraction|Publisher Correction|Author Correction)\b", title, re.I
        ):
            continue
        abstract = _decode_openalex_abstract(row.get("abstract_inverted_index"))
        raw_doi = str(row.get("doi") or "").strip()
        doi = next(iter(dois(raw_doi)), "")
        link = ("https://doi.org/" + doi) if doi else url(
            ((row.get("primary_location") or {}).get("landing_page_url") or "")
        )
        if not link:
            continue
        journal = plain(((row.get("primary_location") or {}).get("source") or {}).get("display_name") or "")
        authors = [
            plain((a.get("author") or {}).get("display_name") or "")
            for a in (row.get("authorships") or [])
        ]
        authors = [a for a in authors if a]
        pub_date = dateval(str(row.get("publication_date") or ""))
        yield dict(
            type="paper",
            topic=topic,
            title=title[:700],
            doi=doi,
            url=link,
            journal=journal or name,
            date=pub_date,
            authors="; ".join(authors)[:800],
            excerpt=abstract[:8000],
            source=name,
            preprint=False,
            evidence="论文摘要" if abstract else "仅题录",
        )


def fetch_openalex_abstract(doi):
    """Fetch a paper's abstract via the free public OpenAlex API when Crossref omits it."""
    doi = str(doi or "").strip()
    if not doi:
        return ""
    try:
        raw = fetch("https://api.openalex.org/works/https://doi.org/" + quote(doi, safe="/"))
        data = json.loads(raw)
        return _decode_openalex_abstract(data.get("abstract_inverted_index"))
    except Exception:
        return ""


def resolve(doi):
    item = crossref(request_crossref("https://api.crossref.org/works/" + quote(doi, safe="/")))
    if item["doi"] != doi.lower():
        raise ValueError("DOI 不匹配")
    return item


def read_source(code):
    name, topic, endpoint, kind = SOURCES[code]
    if kind == "crossref":
        payload = request_crossref(endpoint)
        issn = JOURNALS[code][1]
        items = [
            dict(crossref(row), source=name)
            for row in payload["items"]
            if row.get("title")
            and row.get("DOI")
            and issn in row.get("ISSN", [])
            and row.get("type") == "journal-article"
            and not row.get("update-to")
        ]
    elif kind == "arxiv":
        items = list(arxiv_feed(fetch(endpoint), name, topic))
    elif kind == "openalex":
        since = (dt.datetime.now(CN).date() - dt.timedelta(days=14)).isoformat()
        target = endpoint.replace("filter=", f"filter=from_publication_date:{since},", 1)
        items = list(openalex_feed(fetch(target), name, topic))
    else:
        items = list(rss(fetch(endpoint), name, topic, kind))
    if not items:
        raise ValueError("未取得有效条目")
    if kind == "wechat":
        return latest_wechat(items)
    return sorted(items, key=lambda x: x["date"], reverse=True)[:50]


def main():
    import sys

    from labris import encode

    for record in read_source(sys.argv[1]):
        sys.stdout.buffer.write((encode(record) + "\n").encode())


if __name__ == "__main__":
    main()

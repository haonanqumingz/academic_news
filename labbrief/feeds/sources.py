"""Fetch fixed public sources and optional keyword searches. Never crawl submissions."""

import base64
import datetime as dt
import html
import json
import os
import re
import threading
import time
import unicodedata
from email.utils import parsedate_to_datetime
from itertools import islice
from urllib.parse import quote, unquote, unquote_plus, urlencode, urljoin, urlsplit

import requests
from defusedxml import ElementTree as XML

from labris import dois, key, url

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

# Legacy public searches. Never substitute profile, reading or project text.
# Keep the old page budgets (40 and 30) across separate topic queries so high
# volume methods papers cannot fill the entire feed before local ranking.
_ARXIV_CATEGORIES = (
    "(cat:cond-mat.mtrl-sci OR cat:cond-mat.mes-hall OR cat:physics.app-ph OR cat:physics.chem-ph)"
)
_PERSONAL_ARXIV = (
    ("界面与声子", 16, _ARXIV_CATEGORIES + ' AND (all:"thermal boundary conductance"'
     ' OR all:"thermal boundary resistance" OR all:"interfacial thermal conductance"'
     ' OR all:"interfacial thermal resistance" OR all:"interface thermal conductance"'
     ' OR all:"interface thermal resistance" OR all:"Kapitza resistance"'
     ' OR all:"phonon transmission" OR all:"phonon transport" OR all:"phonon scattering")'),
    ("硅与器件", 12, _ARXIV_CATEGORIES + ' AND (all:"Si/SiC" OR all:"silicon on silicon carbide"'
     ' OR ((all:SiC OR all:"silicon carbide") AND (all:interface OR all:thermal OR all:phonon))'
     ' OR ((all:"self-heating" OR all:electrothermal) AND (all:MOSFET OR all:transistor'
     ' OR all:semiconductor OR all:HEMT OR all:TCAD)))'),
    ("材料计算", 12, unquote_plus(ARXIV_QUERY)),
)
# Include PRB, TED, APL, JAP, IJHMT, ACS AMI and IEEE Electron Device Letters.
_PERSONAL_ISSNS = OPENALEX_ISSNS + (
    "|2469-9950|0018-9383|0003-6951|0021-8979|0017-9310|1944-8244|0741-3106"
)
# At most five Boolean operators per query under OpenAlex's keyless rate limits.
_PERSONAL_OPENALEX = (
    ("界面热输运", 6, '"thermal boundary conductance" OR "thermal boundary resistance"'
     ' OR "interfacial thermal conductance" OR "interfacial thermal resistance"'
     ' OR "Kapitza resistance" OR "Kapitza conductance"'),
    ("硅与碳化硅", 6, '"Si/SiC" OR "silicon on silicon carbide" OR '
     '((SiC OR "silicon carbide") AND (interface OR phonon))'),
    ("声子", 6, '"phonon transport" OR "phonon transmission" OR "phonon scattering"'
     ' OR "lattice thermal conductivity" OR "phonon thermal conductivity"'),
    ("器件自热", 6, '("self-heating" OR electrothermal)'
     ' AND (transistor OR semiconductor OR MOSFET OR HEMT)'),
    ("材料计算", 6, '"interatomic potential" OR "machine learning potential" OR "force field"'
     ' OR MLIP OR "molecular dynamics" OR "density functional"'),
)

TOPIC_NAMES = {"arxiv": "arXiv", "openalex": "OpenAlex"}
TOPIC_GROUP_SIZE = 6
TOPIC_TERM_LIMIT = 3 * TOPIC_GROUP_SIZE
TOPIC_TERM_LENGTH = 80
_PRIVATE_TERM = re.compile(
    r"(?:^|\s)(?:\.{0,2}/|www\.|localhost\b|bearer\s)|\b(?:\d{1,3}\.){3}\d{1,3}\b"
    r"|\b[a-z0-9-]+\.[a-z]{2,}\b|SCT[\w-]{8,}|\b(?:sk-|tvly-|ghp_|github_pat_)[\w-]{6,}",
    re.I,
)


def topic_terms(terms, *, limit=TOPIC_TERM_LIMIT):
    """Accept only an explicit list of short, literal phrases, never a profile or mapping."""
    if not isinstance(terms, (list, tuple)):
        return []
    accepted = {}
    for raw in terms:
        if not isinstance(raw, str) or len(raw) > 160:
            continue
        word = unicodedata.normalize("NFKC", raw).strip()
        if not re.fullmatch(r"[\w .+\-/#&'()]+", word) or not any(c.isalnum() for c in word):
            continue
        word = " ".join(word.split())
        if len(word) > TOPIC_TERM_LENGTH or _PRIVATE_TERM.search(word):
            continue
        accepted.setdefault(word.casefold(), word)
        if len(accepted) == limit:
            break
    return list(accepted.values())


def _topic_queries(kind, words):
    # At most five ORs per request. Spread the existing result budget over all batches.
    prefix = "all:" if kind == "arxiv" else ""
    count = (len(words) + TOPIC_GROUP_SIZE - 1) // TOPIC_GROUP_SIZE
    limit, extra = divmod(40 if kind == "arxiv" else 30, count)
    for i in range(count):
        group = words[i * TOPIC_GROUP_SIZE : (i + 1) * TOPIC_GROUP_SIZE]
        query = " OR ".join(f'{prefix}"{w}"' for w in group)
        yield f"第 {i + 1} 组", limit + (i < extra), query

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
if os.getenv("LAB_MODE") == "personal":
    SOURCES.update({
        "wxnewmat": ("今日新材料", "paper", WX + "gh_d06fa4463e84.xml", "wechat"),
        "wxnano": ("NanoResearch", "paper", WX + "gh_3ceb998c0ff7.xml", "wechat"),
        "wxdiel": ("电介质Dielectrics", "paper", WX + "gh_b4c54ded9057.xml", "wechat"),
        "wxmicro": ("研精究微", "paper", WX + "gh_aa9ac0a3a412.xml", "wechat"),
    })
JOURNALS = {
    "crossref": ("npj Computational Materials", "2057-3960"),
    "jctc": ("Journal of Chemical Theory and Computation", "1549-9618"),
    "prb": ("Physical Review B", "2469-9950"),
    "jcp": ("The Journal of Chemical Physics", "0021-9606"),
}
RSS_ISSNS = {"npj": "2057-3960", "nmat": "1476-1122", "prl": "0031-9007"}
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
_arxiv_lock = threading.Lock()
_next_arxiv_request = 0.0


def request_crossref(endpoint, **options):
    """Share a serial queue across journal collection and interactive DOI lookups."""
    global _next_request
    with _crossref_lock:
        time.sleep(max(0, _next_request - time.monotonic()))
        try:
            return json.loads(fetch(endpoint, **options))["message"]
        finally:
            _next_request = time.monotonic() + 1


def _request_arxiv(endpoint, **options):
    """arXiv legacy API requires a single connection and a three-second interval."""
    global _next_arxiv_request
    with _arxiv_lock:
        time.sleep(max(0, _next_arxiv_request - time.monotonic()))
        try:
            return fetch(endpoint, **options)
        finally:
            _next_arxiv_request = time.monotonic() + 3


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


def latest_wechat(items, limit=WX_LIMIT):
    """Cap unique articles, including feeds that are oldest-first or repeat links."""
    newest = sorted(items, key=lambda r: r.get("published") or r["date"], reverse=True)
    unique = {}
    for row in newest:
        unique.setdefault(row["url"], row)
        if len(unique) == limit:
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


def fetch(endpoint, *, timeout=(6, 22), allow_redirects=True):
    with requests.get(
        endpoint,
        timeout=timeout,
        allow_redirects=allow_redirects,
        stream=True,
        headers={"User-Agent": "LabBrief/1.0 (research journal reader)"},
    ) as r:
        r.raise_for_status()
        if not allow_redirects and 300 <= r.status_code < 400:
            raise ValueError("关键词检索不跟随重定向")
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
    if root.tag.split("}")[-1] != "feed":
        raise ValueError("arXiv 未返回 Atom 订阅源")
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
        if re.match(r"https?://(?:export\.)?arxiv\.org/api/errors(?:#|$)", link, re.I):
            raise ValueError("arXiv 查询错误")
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
    yield from _openalex_rows(json.loads(body).get("results") or [], name, topic)


def _openalex_rows(rows, name, topic):
    for row in rows:
        if row.get("is_retracted"):
            continue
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


def _openalex_batch(filters, fields, limit, **options):
    params = {"filter": filters, "select": fields, "per_page": limit, **options}
    body = fetch("https://api.openalex.org/works?" + urlencode(params), timeout=(3, 7))
    data = json.loads(body)
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise ValueError("OpenAlex 未返回检索结果")
    return [row for row in data["results"][:limit] if isinstance(row, dict)]


def _journal_fallback(code, name):
    """Use a journal query, not a second copy of the npj Crossref subscription."""
    today = dt.datetime.now(CN).date()
    since = today - dt.timedelta(days=30)
    if code in JOURNALS:
        name, issn = JOURNALS[code]
    else:
        issn = RSS_ISSNS[code]
    rows = _openalex_batch(
        f"primary_location.source.issn:{issn},from_publication_date:{since},"
        f"to_publication_date:{today},has_abstract:true,type:article|review,is_retracted:false",
        "title,doi,abstract_inverted_index,publication_date,primary_location,authorships,is_retracted",
        30, sort="publication_date:desc",
    )
    journal = (r for r in rows if issn in (
        ((r.get("primary_location") or {}).get("source") or {}).get("issn") or []
    ))
    return [
        dict(item, journal=name, abstract_source="OpenAlex")
        for item in _openalex_rows(journal, "OpenAlex · " + name, "paper")
        if item["doi"] and item["excerpt"] and since.isoformat() <= item["date"] <= today.isoformat()
    ]


def _title_text(title):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", plain(title)).casefold())


def _complete_abstracts(items):
    """One optional batch per fixed public feed. Never consult the personal library."""
    pending = {}
    for item in items:
        doi = item.get("doi") or ""
        if (item.get("type") == "paper" and item.get("evidence") in ("仅题录", "订阅描述")
                and not item.get("private") and not item.get("has_private")
                and doi and len(doi) <= 100 and dois(doi) == [doi]):
            pending[doi] = item
    if not pending:
        return
    try:
        rows = _openalex_batch(
            "doi:" + "|".join(pending), "doi,title,abstract_inverted_index,is_retracted", len(pending)
        )
    except (OSError, ValueError):
        return  # Optional metadata failure must not discard a successful journal refresh.
    for row in rows:
        doi = str(row.get("doi") or "").lower().removeprefix("https://doi.org/")
        item = pending.get(doi)
        if not item or row.get("is_retracted") or not row.get("title"):
            continue
        if _title_text(row["title"]) != _title_text(item["title"]):
            continue
        abstract = _decode_openalex_abstract(row.get("abstract_inverted_index"))
        if abstract:
            item.update(excerpt=abstract[:8000], evidence="论文摘要", abstract_source="OpenAlex")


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


class _PartialFeed(list):
    """Keep list compatibility and report missing groups alongside usable rows."""

    def __init__(self, items, warnings):
        super().__init__(items)
        self.warning = "部分检索未完成 · " + "、".join(warnings)


def _personal_feed(name, topic, kind, terms=None):
    if terms is None:
        groups = _PERSONAL_ARXIV if kind == "arxiv" else _PERSONAL_OPENALEX
        journals = f"primary_location.source.issn:{_PERSONAL_ISSNS},"
        options = {}
    else:
        words = topic_terms(terms)
        if not words:
            return []
        groups = _topic_queries(kind, words)
        journals = ""
        options = {"allow_redirects": False}
    today = dt.datetime.now(CN).date()
    since = today - dt.timedelta(days=14)
    unique, warnings = {}, []
    failure = None
    returned_for = {}
    for label, limit, query in groups:
        # OpenAlex and arXiv do not tell us which OR clause matched.
        # Retain only terms from requests that actually returned this record.
        requested = re.findall(r'"([^"]+)"', query) if terms is not None else []
        try:
            if kind == "arxiv":
                endpoint = "https://export.arxiv.org/api/query?" + urlencode({
                    "search_query": query, "sortBy": "submittedDate",
                    "sortOrder": "descending", "max_results": limit,
                })
                rows = arxiv_feed(_request_arxiv(endpoint, **options), name, topic)
            else:
                endpoint = "https://api.openalex.org/works?" + urlencode({
                    "search.title_and_abstract": query,
                    "filter": (
                        f"from_publication_date:{since},to_publication_date:{today},"
                        f"{journals}has_abstract:true,type:article|review,is_retracted:false"
                    ),
                    "sort": "publication_date:desc",
                    "per_page": limit,
                })
                data = json.loads(fetch(endpoint, **options))
                if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                    raise ValueError("OpenAlex 未返回检索结果")
                if (data.get("meta") or {}).get("timed_out"):
                    warnings.append(label + " 超时")
                    failure = TimeoutError()
                rows = _openalex_rows(data["results"], name, topic)
            for row in islice(rows, limit):
                ident = key(row)
                if requested:
                    returned_for.setdefault(ident, []).extend(requested)
                if ident not in unique or len(row["excerpt"]) > len(unique[ident]["excerpt"]):
                    unique[ident] = row
        except (OSError, ValueError, XML.ParseError, TypeError, AttributeError) as exc:
            # Keep status codes, never remote error text, response bodies or URLs.
            status = getattr(getattr(exc, "response", None), "status_code", None)
            warnings.append(label + " " + (f"HTTP {status}" if status else type(exc).__name__))
            if terms is None:
                failure = exc
            elif status:
                # HTTPError normally includes the complete query URL and response.
                response = requests.Response()
                response.status_code = status
                failure = requests.HTTPError(f"HTTP {status}", response=response)
            else:
                failure = TimeoutError() if isinstance(exc, (requests.Timeout, TimeoutError)) else ValueError(warnings[-1])
            if status in (401, 403, 429, 503):
                break
    if not unique:
        if failure:
            raise failure
        if terms is not None:
            return []
        raise ValueError("未取得有效条目")
    if returned_for:
        from labbrief.recommendations.semantic import search_hits

        for ident, requested in returned_for.items():
            item = unique[ident]
            hits = search_hits(item, requested)
            if hits:
                item["searchHits"] = hits
    items = sorted(unique.values(), key=lambda item: item["date"], reverse=True)
    return _PartialFeed(items, warnings) if warnings else items


def wechat_data(path):
    """Fetch the same public repository file via GitHub Contents on a transient raw host failure."""
    if not re.fullmatch(r"channels\.json|channels/(?:gh_[0-9a-f]{12}|wxid_[0-9]{13})\.xml", path):
        raise ValueError("无效的微信订阅文件")
    try:
        return fetch(WX.removesuffix("channels/") + path)
    except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as exc:
        if isinstance(exc, requests.HTTPError) and getattr(exc.response, "status_code", 0) < 500:
            raise
        data = json.loads(fetch("https://api.github.com/repos/osnsyc/Wechat-Scholar/contents/" + path))
        if data.get("encoding") != "base64" or not isinstance(data.get("content"), str):
            raise ValueError("微信订阅备用来源未返回文件")
        return base64.b64decode("".join(data["content"].split()), validate=True)


def read_source(code, *, terms=None):
    name, topic, endpoint, kind = SOURCES[code]
    if terms is not None and code in TOPIC_NAMES:
        return _personal_feed(TOPIC_NAMES[code], topic, kind, terms)
    personal = os.getenv("LAB_MODE") == "personal"
    if kind in ("arxiv", "openalex") and personal:
        return _personal_feed(name, topic, kind)
    if kind == "crossref":
        try:
            payload = request_crossref(endpoint)
        except (OSError, ValueError):
            if not personal:
                raise
            fallback = _journal_fallback(code, name)
            if not fallback:
                raise
            return fallback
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
    elif kind == "wechat":
        data = wechat_data("channels/" + endpoint.removeprefix(WX))
        items = list(rss(data, name, topic, kind))
        if personal and topic == "paper":
            from labbrief.feeds.wxfeeds import article_link

            for item in items:
                item["url"] = article_link(item["url"])
            items = [item for item in items if item["url"]]
    else:
        try:
            items = list(rss(fetch(endpoint), name, topic, kind))
            if not items:
                raise ValueError("未取得有效条目")
        except (OSError, ValueError, XML.ParseError):
            if not personal or code not in ("npj", "nmat"):
                raise
            items = _journal_fallback(code, name)
    if not items:
        raise ValueError("未取得有效条目")
    if kind == "wechat":
        # High-volume accounts can publish ten posts in less than a day.
        return latest_wechat(items, 50 if personal and topic == "paper" else WX_LIMIT)
    items = sorted(items, key=lambda x: x["date"], reverse=True)[:50]
    if personal and topic == "paper" and kind in ("rss", "crossref"):
        _complete_abstracts(items)
    return items


def main():
    import sys

    from labris import encode

    for record in read_source(sys.argv[1]):
        sys.stdout.buffer.write((encode(record) + "\n").encode())


if __name__ == "__main__":
    main()

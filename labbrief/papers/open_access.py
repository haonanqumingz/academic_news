"""On-demand OA links. Only identifier lookups go to fixed metadata endpoints."""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, unquote, urlsplit

import requests

import labris
from labbrief.feeds.sources import is_pdf_link
from labbrief.zotero.zotero_record import public_url

_OPENALEX = "https://api.openalex.org/works/https://doi.org/"
_EUROPE_PMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
_ARXIV_ID = re.compile(
    r"(?:[0-9]{2}(?:0[1-9]|1[0-2])\.[0-9]{4,5}|[a-z][a-z.-]*/[0-9]{7})(?:v[1-9][0-9]*)?", re.I | re.ASCII
)
_VERSIONS = {"publishedVersion": "出版版", "acceptedVersion": "作者接受稿", "submittedVersion": "投稿版或预印本"}
_NOTICE = "这些是开放全文候选入口，尚未核实文件内容。请核对题名和版本。"


def _doi(value):
    value = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", value or "", flags=re.I).lower()
    if (len(value) <= 300 and labris.DOI.fullmatch(value) and labris.dois(value) == [value]
            and not any(part in ("", ".", "..") for part in value.split("/"))):
        return value
    return ""


def _identifiers(obj):
    if obj.get("type") != "paper" or obj.get("wx"):
        return "", ""
    url = obj.get("url") or ""
    doi = _doi(obj.get("doi") or url)
    if doi.startswith("10.48550/arxiv."):
        identifier = doi.removeprefix("10.48550/arxiv.")
    elif doi or obj.get("doi"):
        return doi, ""
    else:
        match = re.fullmatch(r"https?://(?:(?:www|export)\.)?arxiv\.org/(?:abs|pdf)/([^?#]+)", url, re.I)
        identifier = match[1].removesuffix(".pdf") if match else ""
    return ("", identifier) if _ARXIV_ID.fullmatch(identifier) else ("", "")


def _safe_link(link, doi):
    """Keep HTTPS public references only. No requests to candidate URLs."""
    if not isinstance(link, str) or not link.startswith("https://") or len(link) > 2048:
        return ""
    if re.search(r"[\x00-\x20\x7f\\]", link):
        return ""
    if re.fullmatch(r"https://europepmc\.org/articles/PMC[0-9]+\?pdf=render", link):
        return link
    link = public_url(link)
    parts = urlsplit(link)
    if not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}", parts.netloc):
        return ""
    blocked = (".home", ".localdomain", ".intranet", ".arpa", ".onion", ".nip.io", ".sslip.io")
    if parts.netloc.endswith(blocked):
        return ""
    if parts.netloc in ("doi.org", "dx.doi.org") and _doi(link) != doi:
        return ""
    path = unquote(parts.path)
    if re.search(r"[\x00-\x1f\\%]|(?:^|/)(?:\.\.?|redirect|login|auth|token)(?:/|$)|://", path, re.I):
        return ""
    return link


def article_url(obj):
    """Open the publication record in the user's browser, never log in from Python."""
    doi, arxiv = _identifiers(obj)
    if doi:
        return "https://doi.org/" + quote(doi, safe="/")
    if arxiv:
        return "https://arxiv.org/abs/" + arxiv
    if obj.get("type") == "paper" and not obj.get("wx") and not obj.get("doi"):
        url = _safe_link(obj.get("url"), "")
        if url and '"' not in url and not is_pdf_link(url):
            return url
    raise ValueError("无法确定原文页面，请先核对论文的 DOI 或出版社链接。")


def _link(url, source, kind, version, license_id):
    if not isinstance(license_id, str) or not re.fullmatch(r"[a-zA-Z0-9 ._-]{1,40}", license_id):
        license_id = ""
    return dict(url=url, source=source, kind=kind, version=version, license=license_id)


def _fetch(endpoint, params):
    with requests.get(
        endpoint, params=params, timeout=(4, 6), allow_redirects=False, stream=True,
        headers={"Accept": "application/json", "User-Agent": "LabBrief/0.11 (research journal reader)"},
        auth=lambda request: request,  # Do not attach credentials from a user's netrc.
    ) as response:
        if response.status_code == 404 and endpoint.startswith(_OPENALEX):
            return None
        if response.status_code != 200:
            raise requests.HTTPError(response=response)
        data = bytearray()
        for chunk in response.iter_content(65536):
            data.extend(chunk)
            if len(data) > 2_000_000:
                raise ValueError
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError
        return result


def _openalex(doi):
    work = _fetch(_OPENALEX + quote(doi, safe="/"), {"select": "doi,locations"})
    if work is None:
        return []
    if _doi(work["doi"]) != doi or not isinstance(work["locations"], list):
        raise ValueError
    links = []
    for location in work["locations"]:
        if location.get("is_oa") is not True:
            continue
        raw_type = location.get("raw_type") or location.get("type") or ""
        if raw_type.lower() in ("dataset", "supplementary-material"):
            continue
        # Merged records may include other DOIs. Keep distinct preprint/manuscript
        # versions, but exclude unrelated deposits with unverified versions.
        version = location.get("version")
        if (location.get("doi") and _doi(location["doi"]) != doi
                and version not in ("acceptedVersion", "submittedVersion")):
            continue
        for field, kind in (("pdf_url", "pdf"), ("landing_page_url", "page")):
            url = _safe_link(location.get(field), doi)
            if url and "/articles/dataset/" not in url:
                label = _VERSIONS.get(version, "版本未标明")
                links.append(_link(url, "OpenAlex", kind, label, location.get("license")))
                break
    return links


def _europe_pmc(doi):
    response = _fetch(_EUROPE_PMC, {
        "query": f'DOI:"{doi}"', "resultType": "core", "pageSize": 3, "format": "json",
    })
    rows = response["resultList"]["result"]
    if not isinstance(rows, list) or (not rows and response["hitCount"] != 0):
        raise ValueError
    matches = [item for item in rows if _doi(item.get("doi")) == doi]
    if rows and not matches:
        raise ValueError
    links = []
    for item in matches:
        for record in (item.get("fullTextUrlList") or {}).get("fullTextUrl", []):
            kind = {"pdf": "pdf", "html": "page"}.get(record.get("documentStyle"))
            if not kind or record.get("availabilityCode") != "OA":
                continue
            url = _safe_link(record.get("url"), doi)
            if url:
                links.append(_link(url, "Europe PMC", kind, "版本未标明", item.get("license")))
    return links


def lookup(obj):
    """Search a single visible paper. Never query by title or follow any returned link."""
    doi, arxiv = _identifiers(obj)
    if arxiv:
        links = [_link(f"https://arxiv.org/pdf/{arxiv}", "arXiv", "pdf", "预印本", "")]
        return dict(state="found", links=links, issues=[], message="根据 arXiv 编号生成入口，尚未核实文件内容。")
    if not doi:
        return dict(state="unsupported", links=[], issues=[], message="请先关联带有效 DOI 或 arXiv 链接的原始论文。")

    issues, links = [], []
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks = {"OpenAlex": pool.submit(_openalex, doi), "Europe PMC": pool.submit(_europe_pmc, doi)}
        for source, task in tasks.items():
            try:
                links.extend(task.result())
            except requests.HTTPError as exc:
                issues.append(f"{source} 暂不可用（HTTP {exc.response.status_code}）")
            except requests.RequestException:
                issues.append(f"{source} 连接失败或超时")
            except (ValueError, KeyError, TypeError, AttributeError):
                issues.append(f"{source} 返回的题录无法核实")

    if links:
        ranks = {name: i for i, name in enumerate(_VERSIONS.values())}
        links.sort(key=lambda x: (x["kind"] != "pdf", ranks.get(x["version"], 3)))
        unique = {}
        for link in links:
            unique.setdefault(link["url"], link)
        return dict(state="found", links=list(unique.values())[:6], issues=issues, message=_NOTICE)
    if issues:
        return dict(state="unavailable", links=[], issues=issues, message="检索未完成，请稍后重试。")
    return dict(state="missing", links=[], issues=[], message="本次未找到开放全文入口，仍可查看原文或通过科研通求助。")

"""Resolve public DOIs on OpenAlex, keeping the evidence for each directed link."""

import datetime as dt
import json
import re
from urllib.parse import urlencode

import requests

from labbrief.feeds import sources
from labris import DOI

MAX_SEEDS = 3
PER_SEED = 5
_FIELDS = ("id,doi,title,publication_date,primary_location,authorships,"
           "abstract_inverted_index,is_retracted,type")
_LABELS = {"citation": "引文追踪", "similar": "相似论文"}


def _work_id(value):
    match = re.fullmatch(r"(?:https://openalex\.org/)?(W[0-9]{1,20})", str(value))
    return match[1] if match else ""


def _seeds(values):
    # Never scan notes, a URL or a whole record for something resembling a DOI.
    result = []
    if isinstance(values, (list, tuple)):
        for value in values:
            if isinstance(value, str) and len(value) <= 255 and DOI.fullmatch(value):
                doi = value.lower()
                if doi not in result:
                    result.append(doi)
                if len(result) == MAX_SEEDS:
                    break
    return result


def read_related(dois, *, citations=True, similar=True):
    """One seed lookup, one citing page per seed and one shared neighbours lookup."""
    seeds = _seeds(dois)
    if not seeds or not (citations or similar):
        return []
    warnings, papers = [], {}
    limited = False

    def query(label, filters, fields, limit, **options):
        nonlocal limited
        if limited:
            return []
        params = {"filter": filters, "select": fields, "per_page": limit, **options}
        try:
            body = sources.fetch("https://api.openalex.org/works?" + urlencode(params),
                                 timeout=(3, 7), allow_redirects=False)
            data = json.loads(body)
            if not isinstance(data, dict) or not isinstance(data.get("results"), list):
                raise ValueError
            if isinstance(data.get("meta"), dict) and data["meta"].get("timed_out"):
                warnings.append(label + " 超时")
            return [v for v in data["results"][:limit] if isinstance(v, dict)]
        except requests.HTTPError as exc:
            status = getattr(exc.response, "status_code", None)
            limited = status == 429
            warnings.append(label + (f" HTTP {status}" if isinstance(status, int) else " 请求失败"))
        except (requests.Timeout, TimeoutError):
            warnings.append(label + " 超时")
        except (OSError, TypeError, ValueError):
            warnings.append(label + " 暂不可用")
        return []

    def add(row, kind, doi):
        if row.get("type") not in ("article", "review"):
            return
        try:
            item = next(sources._openalex_rows([row], "OpenAlex · " + _LABELS[kind], "paper"), None)
        except (AttributeError, TypeError, ValueError):
            return
        if not item or not item["doi"] or item["doi"] in seeds:
            return
        evidence = papers.setdefault(item["doi"], item).setdefault("related", [])
        relation = {"kind": kind, "doi": doi}
        if relation not in evidence:
            evidence.append(relation)

    fields = "id,doi,is_retracted" + (",related_works" if similar else "")
    selected = query("论文定位", "doi:" + "|".join(seeds), fields, len(seeds))
    today = dt.datetime.now(sources.CN).date()
    filters = f",to_publication_date:{today},type:article|review,has_doi:true,is_retracted:false"
    neighbours = {}
    for seed in selected:
        work = _work_id(seed.get("id"))
        doi = str(seed.get("doi")).lower().removeprefix("https://doi.org/")
        if not work or doi not in seeds or seed.get("is_retracted"):
            continue
        if citations:
            rows = query("引文追踪", "cites:" + work + filters, _FIELDS + ",referenced_works",
                         PER_SEED, sort="publication_date:desc")
            for row in rows:
                refs = row.get("referenced_works")
                if isinstance(refs, list) and any(_work_id(v) == work for v in refs):
                    add(row, "citation", doi)
        if similar and isinstance(seed.get("related_works"), list):
            # Preserve the provider's nearest-neighbour order, not the metadata page order.
            ids = [_work_id(v) for v in seed["related_works"]]
            neighbours[doi] = list(dict.fromkeys(v for v in ids if v and v != work))
    ids = list(dict.fromkeys(v for group in neighbours.values() for v in group[:10]))
    if ids:
        rows = query("相似论文", "openalex:" + "|".join(ids) + filters, _FIELDS, len(ids))
        by_id = {_work_id(v.get("id")): v for v in rows}
        for doi, group in neighbours.items():
            matches = [by_id[v] for v in group if v in by_id]
            for row in matches[:PER_SEED]:
                add(row, "similar", doi)
    items = list(papers.values())
    return sources._PartialFeed(items, dict.fromkeys(warnings)) if warnings else items

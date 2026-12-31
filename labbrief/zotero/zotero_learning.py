"""Derive repeat interests from local Zotero metadata and score papers offline."""

import heapq
import re
import unicodedata
from collections import Counter
from contextlib import contextmanager
from time import monotonic

import requests

import labris
from labbrief.feeds.sources import plain
from labbrief.zotero import zotero_local as z

LIMIT = 500
TYPES = ("journalArticle", "conferencePaper", "preprint")
_HAN = re.compile(r"[\u3400-\u9fff]")
_WORD = re.compile(r"[a-zA-Z0-9]+|[\u3400-\u9fff]+")
_STOP = set("""
a an the this that as in on by of at it its and or not to from for under over into
with without using via through across between towards toward based new enhanced high low
effects effect influence impact investigation study studies review research analysis
application applications results performance properties approach development role
behavior behaviour improvement improved characterization design fabrication recent
advances progress comparison different novel efficient highly experimental theoretical
""".split())
_BROAD = set("""
materials material devices device system systems methods method process processes
model models structure structures physical using properties simulation simulations
energy engineering technology silicon thermal conductivity transport boundary
interface interfaces molecular machine learning field theory dynamics
self point principles first
""".split())
_ZH_BREAK = re.compile(
    r"基于|研究|综述|进展|性能|分析|应用|影响|方法|设计|制备|特性|特征|及其|一种|[的和与及在对中从]"
)
# Unify common spellings for topic counts and matching only, never the original records.
_ALIASES = {
    "SiC": r"silicon[\s-]+carbide|sic|碳化硅",
    "SiO2": r"silicon[\s-]+dioxide|sio2|二氧化硅",
    "SOI": r"silicon[\s-]+on[\s-]+insulator|soi|绝缘体上硅",
    "molecular dynamics": r"分子动力学",
    "self heating": r"自热(?:效应)?",
    "thermal conductivity": r"热导率|导热系数",
    "defect": r"defects",
    "interstitial": r"interstitials",
    "phonon": r"phonons",
    "MOSFET": r"mosfets",
}
_PATTERNS = [(re.compile(r"(?<![a-z0-9])(?:" + pattern + r")(?![a-z0-9])", re.I), value)
             for value, pattern in _ALIASES.items()]


def _topic_text(title):
    text = unicodedata.normalize("NFKC", title)
    # Keep adjacent aliases separate in titles such as SiC热导率 and 碳化硅热导率.
    text = re.sub(r"[\u3400-\u9fff]+", r" \g<0> ", text)
    for pattern, value in _PATTERNS:
        text = pattern.sub(f" {value} ", text)
    return text


@contextmanager
def _library():
    try:
        with requests.Session() as session:
            yield z.LocalLibrary(session, deadline=monotonic() + 20, read_only=True)
    except requests.JSONDecodeError:
        raise ValueError(z.INVALID) from None
    except ValueError as exc:
        if str(exc) == z.UNAVAILABLE:
            raise ValueError("请打开本机 Zotero，并在设置 → 高级中允许本机应用通信。") from None
        raise
    except (AttributeError, KeyError, TypeError):
        raise ValueError(z.INVALID) from None


def collections():
    with _library() as library:
        return [dict(key=k, name=v) for k, v in sorted(library.paths.items(), key=lambda pair: pair[1]) if k]


def _recent(library, collection):
    # Use parent keys, not path prefixes: folder names may be repeated or contain "/".
    scopes = [collection]
    if collection:
        for key in scopes:
            scopes.extend(k for k, parent in library.parents.items() if parent == key)

    def rows(key):
        path = f"collections/{key}/items/top" if key else "items/top"
        for row in library.list_data(
            path, itemType=" || ".join(TYPES), includeTrashed=0, sort="dateAdded", direction="desc"
        ):
            if row.get("itemType") not in TYPES or row.get("deleted") or row.get("parentItem"):
                continue
            if key and key not in row.get("collections", []):
                raise ValueError(z.CHANGED)
            yield row

    # Zotero lists a collection's direct members only. Merge pages newest first
    # so a large subcollection cannot crowd out more recent additions elsewhere.
    return heapq.merge(*(rows(k) for k in scopes), key=lambda row: row["dateAdded"], reverse=True)


def _clean(value):
    text = unicodedata.normalize("NFKC", plain(value))
    if re.search(r"://|@|\\|\bwww\.", text, re.I):
        return ""
    return text


def _terms(title):
    """English technical terms/bigrams and contiguous Chinese phrases."""
    prev = ""
    for hit in _WORD.finditer(_topic_text(title)):
        token = hit[0]
        if _HAN.match(token):
            prev = ""
            for part in _ZH_BREAK.split(token):
                for size in range(2, min(6, len(part)) + 1):
                    for i in range(len(part) - size + 1):
                        yield part[i:i + size]
            continue
        lower = token.casefold()
        if lower in _STOP or token.isdigit() or len(token) < 2 or len(token) > 30:
            prev = ""
            continue
        if prev and lower not in {"thermal", "molecular", "physical"} and 5 <= len(prev + token) <= 48:
            yield prev + " " + token
        if lower not in _BROAD and (len(token) >= 4 or any(c.isupper() for c in token[1:])):
            yield token
        prev = token


def _authors(row):
    for creator in row.get("creators", ()):
        if creator.get("creatorType") != "author":
            continue
        first, last = _clean(creator.get("firstName")), _clean(creator.get("lastName"))
        if first and last:
            name = last + first if _HAN.match(last) else first + " " + last
        else:
            name = _clean(creator.get("name"))
        if 2 <= len(name) <= 80 and (" " in name or _HAN.match(name)):
            yield name


def _top(counts, labels, limit, *, terms=False):
    out = []
    ordered = sorted((k for k in counts if counts[k] >= 2), key=lambda k: (-counts[k], -len(k), k))
    for key in ordered:
        if terms and _HAN.match(key) and any(key in r["name"] for r in out):
            continue
        out.append(dict(name=labels[key], count=counts[key]))
        if len(out) == limit:
            break
    return out


def learn(collection="", *, since=""):
    """Count each signal once per distinct paper. Never retain individual records."""
    if collection and not z.KEY.fullmatch(collection):
        raise ValueError("请选择有效的 Zotero 分类。")
    counts = {k: Counter() for k in ("terms", "authors", "journals")}
    labels = {k: {} for k in counts}
    titles, dois = set(), set()
    newest, added = "", 0
    recent = Counter()

    def count(field, values):
        keys = set()
        for value in values:
            key = value.casefold()
            labels[field].setdefault(key, value)
            keys.add(key)
        counts[field].update(keys)
        return keys

    with _library() as library:
        if collection not in library.paths:
            raise ValueError("该 Zotero 分类已不存在，请重新选择。")
        limited = False
        for row in _recent(library, collection):
            title = _clean(row.get("title"))[:700]
            ids = labris.dois(row.get("DOI"))
            if not title or title.casefold() in titles or dois.intersection(ids):
                continue
            if len(titles) == LIMIT:
                limited = True
                break
            titles.add(title.casefold())
            dois.update(ids)
            # Combine title phrases with structured subject tags, once per paper.
            # Do not use custom notes, attachments or collection names as search terms.
            tags = [_clean(tag["tag"]) for tag in row.get("tags", [])
                    if isinstance(tag, dict) and isinstance(tag.get("tag"), str) and tag.get("type") == 1]
            terms = count("terms", [*_terms(title), *(v for v in tags if 2 <= len(v) <= 60)])
            date = row.get("dateAdded") or ""
            newest = max(newest, date)
            if since and date > since:
                added += 1
                recent.update(terms)
            count("authors", _authors(row))
            journal = _clean(row.get("publicationTitle"))
            if row["itemType"] == "journalArticle" and 2 <= len(journal) <= 180:
                count("journals", [journal])
        scope = library.paths[collection]
    if not titles:
        raise ValueError("该范围没有可用的期刊论文、会议论文或预印本，请尝试其他分类。")
    profile = {
        k: _top(counts[k], labels[k], 16 if k == "terms" else 8, terms=k == "terms") for k in counts
    }
    if not any(profile.values()):
        raise ValueError("没有在至少两篇论文中发现共同主题、作者或期刊，请尝试扩大范围。")
    return dict(count=len(titles), limited=limited, scope=scope, collection=collection,
                newest=newest, newCount=added, recent=_top(recent, labels["terms"], 8, terms=True), **profile)


def match(obj, profile):
    """Rank an already eligible paper by title, full authors and exact journal."""
    if not profile or obj.get("type") != "paper" or obj.get("topic", "paper") != "paper":
        return 0, []
    reasons = []
    title = " " + " ".join(_WORD.findall(_topic_text(obj["title"]).casefold())) + " "
    for term in profile.get("terms", ()):
        key = term["name"].casefold()
        if (key if _HAN.match(key) else f" {key} ") in title:
            reasons.append("主题 · " + term["name"])
            break
    bonus = 2 if reasons else 0
    names = set()
    for raw in re.split(r"[;；]", obj.get("authors") or ""):
        name = " ".join(unicodedata.normalize("NFKC", raw).casefold().split())
        if "," in name:
            last, first = name.split(",", 1)
            name = first.strip() + " " + last.strip()
        names.add(name)
    for author in profile.get("authors", ()):
        if author["name"].casefold() in names:
            reasons.append("作者 · " + author["name"])
            bonus += 1
            break
    journal = " ".join(unicodedata.normalize("NFKC", obj.get("journal") or "").casefold().split())
    for entry in profile.get("journals", ()):
        if entry["name"].casefold() == journal:
            reasons.append("期刊 · " + entry["name"])
            bonus += 1
            break
    return min(3, bonus), reasons

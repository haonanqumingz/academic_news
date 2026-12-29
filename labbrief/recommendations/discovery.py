"""Public work relationships. Personal preferences and Zotero data stay local."""

import threading

from labris import DOI
from labbrief import store as s
from labbrief.feeds import related

_lock = threading.Lock()
CODE = "openalex-related"


def origin(code, item, owner):
    if owner:
        return {"ris": "RIS 导入", "resolved": "DOI 导入"}.get(code, "私人收录")
    if code == CODE:
        return "OpenAlex 关联检索"
    if code == "openalex":
        return "OpenAlex" if item["source"] == "OpenAlex" else "OpenAlex 主题检索"
    if code == "arxiv":
        return "arXiv 预印本"
    if item["source"].startswith("OpenAlex · "):
        return "期刊订阅 · OpenAlex"
    if code.startswith("journal-") or (code in s.SOURCES and s.SOURCES[code][3] == "crossref"):
        return "期刊订阅 · Crossref"
    if code in s.SOURCES and s.SOURCES[code][3] == "rss":
        return "期刊官网 RSS"
    return item["source"] or "本地题录"


def annotate(obj, rows):
    """Expose provenance even when several sources use the same DOI URL."""
    obj["channels"] = list(dict.fromkeys(origin(r["source"], item, r["owner"]) for r, item in rows))
    obj["searchHits"] = list(dict.fromkeys(word for _, item in rows for word in item.get("searchHits", ())))
    obj["related"] = [link for r, item in rows if not r["owner"] and r["source"] == CODE
                      for link in item.get("related", ())]
    obj["canDiscover"] = bool(
        obj["doi"] and DOI.fullmatch(obj["doi"]) and not obj["has_private"]
        and any(r["source"] == CODE or r["source"].startswith("journal-")
                or (r["source"] in s.SOURCES and s.SOURCES[r["source"]][3] in ("arxiv", "openalex", "crossref", "rss"))
                for r, _ in rows)
    )


def _enabled(pref, active):
    return active.get("paper") and active.get("openalex") and pref["topics"]["paper"]["enabled"]


def _seeds(docs, pref, active, ranking):
    marked, learned = [], []
    for doc, paper in docs.items():
        act = paper.get("activity", {})
        if (not paper.get("canDiscover") or act.get("dismiss") or paper.get("rating") in (1, 2)
                or (paper.get("preprint") and not pref["topics"]["paper"]["preprints"])):
            continue
        if act.get("read") or act.get("save"):
            marked.append((max(act.get("read", ""), act.get("save", "")), doc))
        # Cold start: only use an independently collected public paper matching
        # both the subscription and a Zotero topic plus author or journal.
        elif (pref.get("find_similar") and not paper.get("related")
              and ranking.zotero.get(doc, (0,))[0] >= 3 and ranking.match(paper, pref, active)[0]):
            learned.append((paper["date"], doc))
    return [docs[i] for _, i in sorted(marked or learned, reverse=True)], bool(learned and not marked)


def status(c, docs, pref, active, ranking):
    seeds, learned = _seeds(docs, pref, active, ranking)
    last = c.execute("SELECT attempted,count,error FROM health WHERE code=?", (CODE,)).fetchone()
    return dict(count=len(seeds), learned=learned, last=dict(last) if last else None)


def _store(c, rows):
    ids = []
    for row in rows:
        if row.get("related") and row.get("doi"):
            ids.append(s.put(c, row, 0, CODE))
    return ids


def lookup(doc):
    """An explicit, single-paper search, independent of the automatic switches."""
    with s.db() as c:
        if not _enabled(s.rules(c, 1), s.modules(c)):
            raise ValueError("请先开启论文订阅和 OpenAlex。")
        paper = s.require_doc(c, 1, doc)
        if not paper.get("canDiscover"):
            raise ValueError("仅支持有 DOI 且无私人记录的公开论文。")
    if not _lock.acquire(blocking=False):
        raise ValueError("正在查询其他论文，请稍后重试。")
    try:
        rows = related.read_related([paper["doi"]])
        with s.db() as c:
            ids = _store(c, rows)
        return dict(ids=ids, warning=getattr(rows, "warning", ""))
    finally:
        _lock.release()


def refresh(*, retry=False):
    """Daily batch with the scheduler's single pre-issue retry for failed feeds."""
    if not s.PERSONAL or not _lock.acquire(blocking=False):
        return
    try:
        today = s.now().date()
        with s.db() as c:
            pref, active = s.rules(c, 1), s.modules(c)
            citations, similar = bool(pref.get("track_citations")), bool(pref.get("find_similar"))
            if not (citations or similar) or not _enabled(pref, active):
                return
            last = c.execute("SELECT attempted,error FROM health WHERE code=?", (CODE,)).fetchone()
            if last and last[0][:10] == today.isoformat() and not (retry and last[1]):
                return
            from labbrief.recommendations.editor import Ranking

            docs = s.visible(c, 1)
            seeds, learned = _seeds(docs, pref, active, Ranking(c, 1, docs))
            if not seeds:
                return
            n = related.MAX_SEEDS
            start = today.toordinal() % ((len(seeds) + n - 1) // n) * n
            dois = [paper["doi"] for paper in seeds[start:start+n]]
        rows = related.read_related(dois, citations=citations and not learned, similar=similar)
        with s.db() as c:
            if _enabled(s.rules(c, 1), s.modules(c)):
                ids = _store(c, rows)
                _health(c, len(ids), getattr(rows, "warning", None))
    except Exception as exc:
        # An unavailable optional provider must not cancel ordinary subscriptions.
        with s.db() as c:
            _health(c, 0, "关联检索未完成 · " + type(exc).__name__)
    finally:
        _lock.release()


def _health(c, count, error):
    at = s.stamp()
    c.execute("INSERT OR REPLACE INTO health VALUES(?,?,?,?,?)", (CODE, at, None if error else at, count, error))

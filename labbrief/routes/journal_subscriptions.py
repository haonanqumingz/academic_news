"""Manage personal journal feeds without changing topic filters or library records."""

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from labbrief import store as s
from labbrief.feeds import journals, sources

router = APIRouter(prefix="/api/journals")


class JournalQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=160)


class JournalSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    issn: str = Field(min_length=8, max_length=9)


def _registered(c):
    """Map ISSNs to visible sources, preferring an active channel on older profiles."""
    catalog = s.source_catalog(c)
    active = s.modules(c)
    registered = {}
    for code, (_, _, endpoint, kind) in catalog.items():
        if kind == "journal":
            issn = endpoint
        elif code in sources.JOURNALS:
            issn = sources.JOURNALS[code][1]
        elif code in sources.RSS_ISSNS:
            issn = sources.RSS_ISSNS[code]
        else:
            continue
        if issn not in registered or active.get(code):
            registered[issn] = code
    return registered


@router.post("/search")
def find_journals(form: JournalQuery):
    items = journals.lookup(form.query)
    with s.db() as c:
        known = _registered(c)
    for entry in items:
        if entry["issn"] in known:
            entry["code"] = known[entry["issn"]]
    return {"items": items}


@router.post("/follow")
def follow_journal(form: JournalSelection):
    # Verify the journal with Crossref before storing any display label.
    entry = journals.verify(form.issn)
    issn, name = entry["issn"], entry["name"]
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        code = _registered(c).get(issn)
        if not code:
            code = "journal-" + issn
            c.execute("INSERT INTO journal_subscriptions VALUES(?,?)", (issn, name))
        c.execute("INSERT OR REPLACE INTO switches VALUES(?,1)", (code,))
    return {"code": code, "name": name}


@router.post("/unfollow")
def unfollow_journal(form: JournalSelection):
    issn = journals.normalize_issn(form.issn)
    if not issn:
        raise ValueError("请检查期刊 ISSN。")
    code = "journal-" + issn
    with s.db() as c:
        if not c.execute("DELETE FROM journal_subscriptions WHERE issn=?", (issn,)).rowcount:
            raise ValueError("此期刊不在自定义订阅中。")
        c.execute("DELETE FROM switches WHERE code=?", (code,))
        c.execute("DELETE FROM health WHERE code=?", (code,))
    return {"ok": True}

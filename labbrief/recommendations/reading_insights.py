"""Local-only analysis of existing personal issues and retained feedback."""

import datetime as dt
import json

from labbrief import store as s
from labbrief.recommendations import reading_feedback as feedback


def _group(**labels):
    return dict(**labels, all=[], saved=[], wanted=[], read=[], rated=[], high=[], low=[],
                dismissed=[], untouched=[])


def _outcomes(obj, first, now):
    """A current mark may predate the brief. Never infer actions from page visits."""
    marks = obj["activity"]
    outcomes = []
    for key, name in (("save", "saved"), ("want", "wanted"), ("read", "read"),
                      ("dismiss", "dismissed"), ("rated", "rated")):
        when = feedback.local_time(marks.get(key))
        if when is not None and first <= when <= now:
            outcomes.append(name)
    if "rated" in outcomes:
        if obj["rating"] >= 4:
            outcomes.append("high")
        elif obj["rating"] <= 2:
            outcomes.append("low")
    return outcomes or ["untouched"]


def _issues(c, start, now):
    # Query by actual creation time, not the nominal issue date. Allow a day
    # either side for older timestamps with other UTC offsets, then convert.
    rows = c.execute(
        """SELECT period,created,entries FROM editions WHERE uid=1 AND kind='daily'
           AND created>=? AND created<?""",
        ((start - dt.timedelta(days=1)).isoformat(), (now.date() + dt.timedelta(days=2)).isoformat()),
    )
    issues = []
    for row in rows:
        created = feedback.local_time(row["created"])
        if created is None or created.date() < start or created > now:
            continue
        try:
            entries = json.loads(row["entries"])
        except (TypeError, ValueError):
            continue
        if isinstance(entries, list):
            issues.append((created, row["period"], entries))
    return sorted(issues, key=lambda row: (row[0], row[1]))


def _impact(c, docs, start, now):
    today = now.date()
    overall = _group()
    weeks = []
    for offset in range(0, (today - start).days + 1, 7):
        end = today - dt.timedelta(days=offset)
        weeks.append(_group(start=(end - dt.timedelta(days=6)).isoformat(), end=end.isoformat()))

    sources = {}
    papers = {}
    issues = repeats = 0
    for created, period, entries in _issues(c, start, now):
        eligible = False
        for entry in entries:
            if not isinstance(entry, dict) or not s.reading_paper(entry):
                continue
            doc = entry.get("id")
            if type(doc) is not int or doc not in docs or not s.reading_paper(docs[doc]):
                continue
            eligible = True
            if doc in papers:
                repeats += 1
                continue
            name = (feedback.display_name(entry.get("journal"))
                    or feedback.display_name(entry.get("source")) or "未注明来源")
            key = name.casefold()
            if key not in sources:
                sources[key] = _group(name=name)
            day = created.date()
            papers[doc] = dict(id=doc, period=period, generated=day.isoformat(), source=sources[key]["name"])
            week = weeks[(today - day).days // 7]
            outcomes = _outcomes(docs[doc], created, now)
            for group in (overall, week, sources[key]):
                group["all"].append(doc)
                for metric in outcomes:
                    group[metric].append(doc)
        if eligible:
            issues += 1
    return dict(issues=issues, repeats=repeats, overall=overall, weeks=weeks,
                sources=sorted(sources.values(), key=lambda g: (-len(g["all"]), g["name"].casefold())),
                papers=list(papers.values()))


def report(c, days, project=None):
    if days not in (7, 28, 84):
        raise ValueError("请选择近 7、28 或 84 天。")
    now = s.now()
    today = now.date()
    start = today - dt.timedelta(days=days - 1)
    docs = s.visible(c, 1)
    if project is not None:
        from labbrief.recommendations.research_projects import Groups

        docs = Groups(c, docs).subset(project)
    learning = s.learning_state(c)
    terms = (learning["active"] or {}).get("terms", []) if learning["enabled"] else []
    return dict(
        days=days, start=start.isoformat(), end=today.isoformat(),
        previousStart=(start - dt.timedelta(days=days)).isoformat(),
        previousEnd=(start - dt.timedelta(days=1)).isoformat(),
        profile=feedback.profile(docs, today, days),
        zotero=[dict(name=t["name"], count=t["count"]) for t in terms[:6]],
        impact=_impact(c, docs, start, now),
    )

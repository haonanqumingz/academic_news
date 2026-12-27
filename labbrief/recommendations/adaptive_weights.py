"""Local topic and morning-brief source adjustments from retained feedback."""

import datetime as dt
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from labbrief import store as s
from labbrief.recommendations import reading_feedback as feedback, reading_insights as insights

DAYS = 84
MIN_PAPERS = 3
_IGNORED = {
    "未注明来源", "未知来源", "个人收录", "组内分享", "手动", "手动添加", "手动收录", "手动导入",
    "导入", "手工导入", "手工添加", "ris", "ris导入", "ris文件导入", "manual", "manualentry",
    "manualimport", "import", "risimport",
}


def _source(name):
    name = feedback.display_name(name)
    return "" if "".join(name.casefold().split()) in _IGNORED else name


def _topics(obj):
    # The profile's negative filter restricts *both* signs here to specific topics.
    return {key: name for _, key, name in feedback._profile_features(obj, negative=True)}


def _bonus(total, count, source):
    divisor = (4 if source else 2) * (count + 3)
    return float((Decimal(total) / divisor).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)) or 0.0


def _row(name, ids, weights, recommended=None):
    positive = sum(weights[doc] > 0 for doc in ids)
    bonus = _bonus(sum(weights[doc] for doc in ids), len(ids), recommended is not None)
    row = dict(name=name, ids=ids, bonus=bonus, positive=positive, negative=len(ids) - positive)
    if recommended is not None:
        row["recommended"] = recommended
    return row


def _model(c, items, now, sources_in_period=None):
    start = now.date() - dt.timedelta(days=DAYS - 1)
    samples = []
    for doc, vote, effective, _ in feedback._marked(items):
        stamp = feedback.local_time(effective)
        if vote.weight and stamp and start <= stamp.date() and stamp <= now:
            samples.append((stamp, doc, vote))

    weights, actions, names = {}, {}, {}
    by_topic = defaultdict(list)
    for stamp, doc, vote in sorted(samples, reverse=True):
        weights[doc] = vote.weight * (1 if (now.date() - stamp.date()).days < 28 else 0.5)
        actions[doc] = "rated" if vote.category in ("positive", "negative") else vote.category
        for key, name in _topics(items[doc]).items():
            names.setdefault(key, name)
            by_topic[key].append(doc)

    topics = []
    for key, ids in by_topic.items():
        if len(ids) >= MIN_PAPERS:
            row = _row(names[key], ids, weights)
            row["weight"] = abs(row["bonus"])
            topics.append(row)
    # Use the same retained phrases for ranking and display, including balanced groups.
    topics = feedback._top_rows(topics, len(topics), topics=True)
    for row in topics:
        del row["weight"]

    sources = []
    credited = set()
    if weights:
        order = {doc: i for i, doc in enumerate(weights)}
        if sources_in_period is None:
            sources_in_period = insights._impact(c, items, start, now)["sources"]
        for group in sources_in_period:
            name = _source(group["name"])
            if not name:
                continue
            # Only the winning action may qualify, and it must follow the first issue.
            eligible = {doc for action in ("saved", "wanted", "read", "dismissed", "rated")
                        for doc in group[action] if actions.get(doc) == action}
            credited.update(eligible)
            if len(eligible) >= MIN_PAPERS:
                ids = sorted(eligible, key=order.__getitem__)
                sources.append(_row(name, ids, weights, sum(doc in items for doc in group["all"])))
    sources.sort(key=lambda row: (-abs(row["bonus"]), -len(row["ids"]), row["name"].casefold()))
    return dict(days=DAYS, topics=topics, sources=sources,
                topicSamples=len(weights), sourceSamples=len(credited)), weights


def _models(c, items, groups):
    now = s.now()
    if not groups or not groups.projects:
        yield 0, items, _model(c, items, now)
        return
    # Decode the issue archives once. Each model only credits its own paper IDs.
    start = now.date() - dt.timedelta(days=DAYS - 1)
    sources = insights._impact(c, items, start, now)["sources"]
    for project, papers in groups.groups.items():
        if papers:
            yield project, papers, _model(c, papers, now, sources)


def report(c, items, groups=None):
    if not groups or not groups.projects:
        return _model(c, items, s.now())[0]
    result = dict(days=DAYS, topics=[], sources=[], topicSamples=0, sourceSamples=0)
    for project, _, (view, _) in _models(c, items, groups):
        for key in ("topicSamples", "sourceSamples"):
            result[key] += view[key]
        for key in ("topics", "sources"):
            result[key].extend(dict(row, projectId=project) for row in view[key])
    return result


def _index(rows, weights):
    return {row["name"].casefold(): (row, set(row["ids"]), sum(weights[d] for d in row["ids"]))
            for row in rows}


def _match(group, doc, weights):
    row, ids, total = group
    count = len(ids) - int(doc in ids)
    if count < MIN_PAPERS:
        return None
    bonus = row["bonus"]
    if doc in ids:
        bonus = _bonus(total - weights[doc], count, "recommended" in row)
    label = "期刊来源" if "recommended" in row else "方向"
    amount = f"{bonus:+.1f}".replace("-", "−") if bonus else "0.0"
    return bonus, count, f"{label} {row['name']} {amount}（{count} 篇）"


def signals(c, items, groups=None):
    """Recompute leave-one-out scores from the current snapshot without saving a model."""
    result = {}
    for _, papers, (view, weights) in _models(c, items, groups):
        result.update(_score(papers, view, weights))
    return result


def _score(items, view, weights):
    topics = _index(view["topics"], weights)
    sources = _index(view["sources"], weights)
    if not topics and not sources:
        return {}
    out = {}
    for doc, obj in items.items():
        if not s.reading_paper(obj):
            continue
        matches = []
        if topics:
            hits = [_match(topics[key], doc, weights) for key in _topics(obj) if key in topics]
            for sign in (1, -1):
                best = max((h for h in hits if h and sign * h[0] > 0),
                           key=lambda h: (abs(h[0]), h[1], h[2]), default=None)
                if best:
                    matches.append(best)
            if not matches:
                balanced = max((h for h in hits if h), default=None)
                if balanced:
                    matches.append(balanced)
        if sources:
            name = _source(feedback.display_name(obj.get("journal")) or obj.get("source"))
            if name.casefold() in sources:
                hit = _match(sources[name.casefold()], doc, weights)
                if hit:
                    matches.append(hit)
        if matches:
            total = round(sum(hit[0] for hit in matches), 1)
            out[doc] = max(-2.0, min(2.0, total)), [hit[2] for hit in matches]
    return out

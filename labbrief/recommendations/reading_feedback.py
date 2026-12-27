"""Explainable local ranking from the current reader's visible paper marks."""

import datetime as dt
import heapq
import re
from collections import Counter, defaultdict
from typing import NamedTuple

from labbrief.store import CN, reading_paper
from labbrief.zotero import zotero_learning as learning

LIMIT = 100
_BROAD = set("""
材料 器件 系统 过程 模型 结构 物理 模拟 能源 工程 技术 界面 效应
materials methods data results paper papers article articles
bonded thin thick films film layers layer substrates substrate 薄膜 键合 衬底
""".split())
_DOMAIN = {"sic", "3c", "4h", "6h", "soi", "sio2", "mosfet", "semiconductor", "semiconductors", "半导体"}


class _Vote(NamedTuple):
    category: str
    weight: int
    label: str


_MARKS = {
    "dismiss": _Vote("dismissed", -3, "不感兴趣"),
    "read": _Vote("read", 3, "已读"),
    "want": _Vote("wanted", 2, "想读"),
    "save": _Vote("saved", 1, "收藏"),
}
_RATINGS = {
    1: _Vote("negative", -4, "1 星"),
    2: _Vote("negative", -2, "2 星"),
    3: _Vote("neutral", 0, "3 星"),
    4: _Vote("positive", 3, "4 星"),
    5: _Vote("positive", 4, "5 星"),
}


def local_time(value):
    """Read a stored ISO timestamp. Legacy timestamps without offsets are Beijing time."""
    if not isinstance(value, str):
        return None
    try:
        stamp = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        return stamp.astimezone(CN) if stamp.tzinfo else stamp.replace(tzinfo=CN)
    except (ValueError, OverflowError):
        return None


def _marked(items):
    """Return one current vote, its effective timestamp, and the latest mark for ranking."""
    for doc, obj in items.items():
        if not reading_paper(obj):
            continue
        activity = obj.get("activity") or {}
        marks = [k for k in _MARKS if activity.get(k)]
        if not marks:
            continue
        action = marks[0]
        vote = _MARKS[action]
        rating = obj.get("rating")
        if "read" in marks and activity.get("rated") and type(rating) is int and rating in _RATINGS:
            marks.append("rated")
            if action != "dismiss":
                action, vote = "rated", _RATINGS[rating]
        yield doc, vote, activity[action], max(activity[k] for k in marks)


def _recent(items):
    marked = ((latest, doc, vote) for doc, vote, _, latest in _marked(items))
    return {doc: vote for _, doc, vote in heapq.nlargest(LIMIT, marked)}


def counts(items):
    totals = Counter(vote.category for vote in _recent(items).values())
    return {k: totals[k] for k in ("saved", "wanted", "read", "dismissed", "positive", "neutral", "negative")}


def _features(obj):
    """One vote per distinct feature per paper. Labels come from the candidate."""
    features = {}
    title = learning._clean(obj.get("title"))[:700]
    if not title.startswith(("/", "~/", "./", "../")):
        for term in learning._terms(title):
            key = term.casefold()
            if len(term) <= 28 and not all(w in _BROAD for w in key.split()):
                features["topic", key] = term
        # Keep a complete term in the ranking, profile and adaptive weights.
        # Two overlapping pairs must be present so stop words still break phrases.
        words = learning._WORD.findall(learning._topic_text(title))
        for a, b, c in zip(words, words[1:], words[2:]):
            if (("topic", f"{a} {b}".casefold()) in features and
                    ("topic", f"{b} {c}".casefold()) in features and
                    not any(w.casefold() in _BROAD or w.casefold() in _DOMAIN for w in (a, b, c))):
                phrase = f"{a} {b} {c}"
                features["topic", phrase.casefold()] = phrase
    for raw in learning._clean(obj.get("authors")).split(";"):
        name = raw.strip()
        if "," in name:
            last, first = name.split(",", 1)
            name = (first.strip() + " " + last.strip()).strip()
        key = name.casefold()
        if (2 <= len(key) <= 80 and key.rstrip(".") not in _PLACEHOLDERS
                and (" " in key or learning._HAN.match(key))):
            features["author", key] = name
    journal = learning._clean(obj.get("journal"))
    key = journal.casefold()
    if 2 <= len(key) <= 180 and key.rstrip(".") not in _PLACEHOLDERS:
        features["journal", key] = journal
    return features


def _specific(kind, key):
    """A domain word, short Chinese fragment, author or journal cannot downrank."""
    if kind != "topic" or (learning._HAN.match(key) and len(key) == 2):
        return False
    words = key.split()
    return not (any(w in _DOMAIN or w in _BROAD for w in words)
                and all(w in _DOMAIN or w in _BROAD or w in learning._BROAD for w in words))


_PLACEHOLDERS = {
    "anonymous", "anonymous author", "unknown", "unknown author", "unknown journal", "et al", "none",
    "null", "暂无", "未知", "未知作者", "未知期刊", "匿名", "匿名作者", "佚名", "不详", "未提供",
}
_PHRASES = {"thermal transport", "thermal boundary", "machine learning", "first principles",
            "thermal boundary conductance", "thermal boundary resistance",
            "machine learning potential", "machine learning potentials"}
_PHRASES.update(name.casefold() for name in learning._ALIASES)


def display_name(value):
    """Ignore placeholders, local paths and contact details in chart labels."""
    if not isinstance(value, str):
        return ""
    name = learning._clean(value)
    if (name.casefold().rstrip(".") in _PLACEHOLDERS or not any(c.isalpha() for c in name)
            or re.search(r"[/\\@<>{}|\x00-\x1f]|\.(?:pdf|ris|bib)\b", name, re.I)):
        return ""
    return name


def _profile_features(obj, negative):
    """Use only displayable local metadata and never turn file paths into topics."""
    title = learning._clean(obj.get("title"))
    if re.search(r"(?:^|\s)(?:~|\.{1,2}|[a-z]:)?/(?=\S)|\.pdf\b|\b10\.\d{4,}/", title, re.I):
        title = ""
    # Group two common Chinese spellings in the report without changing ranking.
    title = re.sub("热传输|热输运", " thermal transport ", title)
    features = _features(dict(obj, title=title))
    if learning._HAN.search(title):
        # The ranker uses up to six characters. Prefer complete short phrases for display.
        for token in learning._WORD.findall(learning._topic_text(title)):
            if learning._HAN.match(token):
                for part in learning._ZH_BREAK.split(token):
                    if 6 < len(part) <= 12:
                        features["topic", part] = part
    for (kind, key), name in features.items():
        if key.rstrip(".") in _PLACEHOLDERS:
            continue
        if negative and not _specific(kind, key):
            continue
        if kind == "topic":
            words = key.split()
            if key not in _PHRASES and all(w in learning._BROAD or w in _BROAD or w in _DOMAIN for w in words):
                continue
            section = "avoided" if negative else "topics"
        else:
            if len(name) > 64 or not display_name(name):
                continue
            section = "authors" if kind == "author" else "journals"
        yield section, key, name


def _top_rows(rows, limit, *, topics=False, rising=False):
    def priority(row):
        size = len(row["ids"])
        increase = size - len(row["previousIds"]) if rising else 0
        name = row["name"].casefold()
        return -increase, -row["weight"], -size, name not in _PHRASES, -len(name), name

    result = []
    seen = defaultdict(list)
    for row in sorted(rows, key=priority):
        if rising and (len(row["ids"]) < 2 or len(row["ids"]) <= len(row["previousIds"])):
            continue
        if topics:
            # Keep distinct concepts, not a run of overlapping n-grams from the same papers.
            siblings = seen[tuple(row["ids"])]
            name = row["name"].casefold()
            tokens = {name[i:i + 2] for i in range(len(name) - 1)} if learning._HAN.match(name) else set(name.split())
            if len(siblings) >= 2 or any(tokens & other for other in siblings):
                continue
            siblings.append(tokens)
        result.append(row)
        if len(result) == limit:
            break
    return result


def profile(items, today, days):
    """Compare two Beijing calendar windows using all still-active marks, not an event log."""
    if type(days) is not int or days not in (7, 28, 84):
        raise ValueError("请选择 7、28 或 84 天。")
    result = {"positive": [], "negative": [], "neutral": [], "previousPositive": 0}
    rows = {k: {} for k in ("topics", "avoided", "authors", "journals")}
    entries = []
    for doc, vote, effective, _ in _marked(items):
        stamp = local_time(effective)
        if stamp is not None and 0 <= (today - stamp.date()).days < 2 * days:
            entries.append((stamp, doc, vote))

    # Current papers come first. Previous papers can only fill a current row.
    for stamp, doc, vote in sorted(entries, reverse=True):
        current = (today - stamp.date()).days < days
        if current:
            direction = "positive" if vote.weight > 0 else "negative" if vote.weight < 0 else "neutral"
            result[direction].append(doc)
        elif vote.weight > 0:
            result["previousPositive"] += 1
        if not vote.weight:
            continue
        for section, key, name in _profile_features(items[doc], vote.weight < 0):
            group = rows[section]
            if current:
                row = group.setdefault(key, dict(name=name, ids=[], previousIds=[], weight=0))
                row["ids"].append(doc)
                row["weight"] += abs(vote.weight)
            elif key in group:
                group[key]["previousIds"].append(doc)

    for section, group in rows.items():
        topics = section in ("topics", "avoided")
        result[section] = _top_rows(group.values(), 6 if topics else 4, topics=topics)
    result["rising"] = _top_rows(rows["topics"].values(), 4, topics=True, rising=True)
    return result


def _level(kind, key, label):
    """Specific phrases outrank single words, then broad context and metadata."""
    if not _specific(kind, key):
        return 0
    words = [word for word in key.split() if word not in _BROAD]
    if len(words) > 1:
        return len(words)
    if learning._HAN.match(key) or (len(label) <= 5 and label.isupper()):
        return 2
    return 1


def _evidence(kind, label, strongest, support, level):
    if kind == "topic":
        # One word alone can break a tie but should not carry a full rating.
        label = "主题 " + label
        strength = abs(strongest.weight)
        bonus = strength + int(strength < 3 and support > 1) if level >= 2 else 1
    elif kind == "author":
        label = "同作者"
        bonus = min(2, support)
    elif support >= 2:
        label = "同期刊"
        bonus = 1
    else:
        return ()
    reason = strongest.label + " · " + label + ("（多篇支持）" if support > 1 else "")
    return bonus, kind == "topic", kind == "author", support, len(label), reason


def signals(items):
    """Match locally. A paper votes once even if several phrases overlap."""
    recent = _recent(items)
    votes = defaultdict(lambda: defaultdict(set))
    for doc, vote in recent.items():
        if vote.weight:
            for key in _features(items[doc]):
                votes[key][vote].add(doc)
    if not votes:
        return {}

    out = {}
    for doc, obj in items.items():
        if not reading_paper(obj):
            continue
        positive = negative = ()
        best_level = -1
        matched = set()
        for key, label in _features(obj).items():
            if key not in votes:
                continue
            level = _level(*key, label)
            if level < best_level:
                continue
            groups = [[], []]
            for vote, sources in votes[key].items():
                n = len(sources) - int(doc in sources)
                if not n or (vote.weight < 0 and level == 0):
                    continue
                if level > best_level:
                    best_level = level
                    positive = negative = ()
                    matched.clear()
                matched.update(sources)
                groups[vote.weight < 0].append((vote, n))
            for group in groups:
                if not group:
                    continue
                strongest = max((v for v, _ in group), key=lambda v: (abs(v.weight), v.category == "positive"))
                hit = _evidence(key[0], label, strongest, sum(n for _, n in group), level)
                if strongest.weight < 0:
                    negative = max(negative, hit)
                else:
                    positive = max(positive, hit)
        if positive and negative:
            # Resolve conflicts with distinct papers at the strongest available level.
            matched.discard(doc)
            net = sum(recent[source].weight for source in matched)
            # An opposing vote must never increase either side's original score.
            out[doc] = max(-negative[0], min(positive[0], net)), [positive[-1], negative[-1]]
        elif negative:
            out[doc] = -negative[0], [negative[-1]]
        elif positive:
            out[doc] = positive[0], [positive[-1]]
    return out

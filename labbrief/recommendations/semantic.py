"""Offline, explainable associations within one project. No model or persistent index."""

import re
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache

from labbrief.feeds.sources import TAGS
from labbrief.recommendations import reading_feedback as feedback
from labbrief.store import reading_paper
from labbrief.zotero import zotero_learning as learning


# Only equivalent spellings may expand project keywords. Keep related physical
# quantities separate, in particular thermal conductivity, conductance and resistance.
_ALIASES = {
    "界面热导": "热边界热导|thermal boundary conductance|"
               "interfacial thermal conductance|interface thermal conductance|kapitza conductance|tbc",
    "界面热阻": "边界热阻|热边界热阻|卡皮查热阻|thermal boundary resistance|"
               "interfacial thermal resistance|interface thermal resistance|kapitza resistance|tbr",
    "界面热输运": "界面热传输|界面传热|interfacial thermal transport|interfacial heat transport|"
               "interface thermal transport|heat transfer across interfaces",
    "声子透射": "声子传输系数|声子透过率|phonon transmission|phonon transmittance",
    "声子散射": "phonon scattering",
    "热导率": "导热系数|thermal conductivity",
    "机器学习势": "机器学习原子间势|机器学习力场|mlip|mlips|mlff|mlffs|machine learning potential|"
                 "machine learning potentials|machine learning interatomic potential|"
                 "machine learning interatomic potentials|machine learned interatomic potential|"
                 "machine learned interatomic potentials|machine learning force field|machine learning force fields",
    "神经演化势": "神经进化势|nep|neuroevolution potential|neuroevolution potentials|"
                "neuro evolution potential|neuro evolution potentials",
    "器件自热": "自热效应|自热|self heating|selfheating",
    "电热耦合": "电热模拟|电热仿真|electrothermal|electro thermal",
    "TCAD": "technology computer aided design",
    "分子动力学": "molecular dynamics",
    "密度泛函理论": "密度泛函|dft|density functional theory",
    "碳化硅": "sic|silicon carbide",
    "二氧化硅": "sio2|silicon dioxide",
    "绝缘体上硅": "soi|silicon on insulator",
    "声子": "phonon|phonons",
    "热输运": "热传输|thermal transport|heat transport",
}
_FORMS = {group: (group.casefold(), *aliases.split("|")) for group, aliases in _ALIASES.items()}
_CONCEPT = {word: group for group, forms in _FORMS.items() for word in forms}
_BROAD = {"碳化硅", "二氧化硅", "绝缘体上硅", "声子", "热输运"}
_RELATED = (
    {"界面热导", "界面热阻", "界面热输运", "声子透射"},
    {"声子散射", "声子透射"},
    {"声子散射", "热导率"},
    {"机器学习势", "神经演化势"},
    {"器件自热", "电热耦合"},
    {"TCAD", "电热耦合"},
)
_DASH = re.compile(r"[-‐‑‒–—−\s]+")


def _normalize(text):
    return _DASH.sub(" ", unicodedata.normalize("NFKC", text or "").casefold()).strip()


def term_key(raw):
    """Count multiple spellings of a project keyword as one concept."""
    word = _normalize(raw)
    return _CONCEPT.get(word, word)


def _abstract(obj):
    if obj.get("evidence") in ("论文摘要", "论文摘要解读", "导入摘录"):
        return _normalize(obj.get("excerpt"))
    return ""


@lru_cache(maxsize=512)
def _pattern(word):
    # Match abbreviations next to Chinese, but never "NEP" inside "Neptune".
    left = r"(?<![a-z0-9])" if word[0].isascii() and word[0].isalnum() else ""
    right = r"(?![a-z0-9])" if word[-1].isascii() and word[-1].isalnum() else ""
    if word in ("界面热导", "热边界热导"):
        right = "(?!率)"
    return re.compile(left + re.escape(word) + right)


def _found(word, text):
    if word not in text:
        return False
    if word == "nep" and "noise equivalent power" in text:
        return False
    if word == "tbc" and "thermal barrier coating" in text:
        return False
    return _pattern(word).search(text) is not None


def _matched(text, terms):
    hits = []
    for raw in terms:
        key = term_key(raw)
        if key and any(_found(form, text) for form in _FORMS.get(key, (key,))):
            hits.append(raw)
    return hits


def match_terms(obj, terms):
    """Use source metadata, without broad feed tags inferred from unverified snippets."""
    if not terms or not reading_paper(obj):
        return []
    title = obj.get("title") or ""
    raw = title + " " + (obj.get("excerpt") or "")
    tags = [_normalize(t) for t in obj.get("tags") or [] if t not in TAGS or not re.search(TAGS[t], raw, re.I)]
    return _matched("\n".join((_normalize(title), *tags, _abstract(obj))), terms)


def title_topics(title, terms):
    """Compare exploration alternatives by concepts, not the spelling or language of a title."""
    text = _normalize(title)
    return {term_key(t) for t in _matched(text, terms)}, set(_concepts(text, {}))


def _concepts(title, obj):
    # Automatic tags already expand some keywords indiscriminately; keep them out of scoring.
    text = title + "\n" + _abstract(obj)
    found = defaultdict(set)
    for form, group in _CONCEPT.items():
        if group not in _BROAD and _found(form, text):
            found[group].add(form)
    return found


_STOP = (learning._STOP | learning._BROAD | feedback._BROAD | feedback._DOMAIN | {"across", "induced"}
         | {token for form in _CONCEPT for token in form.split()})


def _words(title):
    return set(re.findall(r"\b[a-z]{5,28}\b|[\u3400-\u9fff]{3,10}", title)) - _STOP


def _neighbors(titles, words, votes):
    """Weak, positive-only links outside the glossary. Require 3 distinct supporting
    titles and Jaccard >= 1/2. Restrict pair counts to words with a positive vote.
    """
    seeds = {a for doc, vote in votes.items() if vote.weight > 0 for a in words[doc]}
    counts, pairs = Counter(), Counter()
    if not seeds:
        return {}
    for tokens in {title: words[doc] for doc, title in titles.items()}.values():
        counts.update(tokens)
        for a in tokens & seeds:
            pairs.update((a, b) for b in tokens if b != a)
    links = defaultdict(dict)
    for (a, b), n in pairs.items():
        if n >= 3 and 3 * n >= counts[a] + counts[b]:
            for doc, vote in votes.items():
                if vote.weight > 0 and a in words[doc]:
                    links[b][doc] = max(links[b].get(doc, ()), (n, a, b))
    return links


def _relation(source, target):
    # A shared literal is already covered by the regular feedback ranker.
    for key in sorted(source.keys() & target.keys()):
        if source[key].isdisjoint(target[key]):
            return 3, f"{min(source[key])} ≈ {min(target[key])}"
    source_only = source.keys() - target.keys()
    target_only = target.keys() - source.keys()
    for family in _RELATED:
        left = family & source_only
        right = family & target_only
        if left and right:
            return 2, f"{min(left)} → {min(right)}"
    return None


def signals(items):
    """Return one contribution per neighboring paper, with the final bonus in [-1.5, 1.5]."""
    votes = {doc: vote for doc, vote in feedback._recent(items).items() if vote.weight}
    if not votes:
        return {}
    titles = {d: _normalize(learning._clean(o.get("title"))) for d, o in items.items() if reading_paper(o)}
    words = {d: _words(title) for d, title in titles.items()}
    links = _neighbors(titles, words, votes)
    # Group sources by recognized phrases so hundreds of similar votes need
    # only one concept comparison per candidate.
    sources = defaultdict(list)
    for doc in votes:
        concepts = _concepts(titles[doc], items[doc])
        if concepts:
            key = tuple((name, frozenset(forms)) for name, forms in concepts.items())
            sources[key].append(doc)
    if not sources and not links:
        return {}
    groups = [(dict(key), docs) for key, docs in sources.items()]
    out = {}
    for doc, title in titles.items():
        hits = {}
        if groups and (target := _concepts(title, items[doc])):
            for source, docs in groups:
                if hit := _relation(source, target):
                    for d in docs:
                        if d != doc and titles[d] != title:
                            hits[d] = hit
        for word in sorted(words[doc] & links.keys()):
            for d, (n, a, b) in links[word].items():
                if d not in hits and words[d].isdisjoint(words[doc]):
                    hits[d] = 1, f"{a} 与 {b} 在 {n} 篇题名中共现"
        if hits:
            scores = [(votes[d].weight * strength, votes[d].label + " · " + label)
                      for d, (strength, label) in hits.items()]
            total = sum(value for value, _ in scores)
            positive, negative = max(scores), min(scores)
            labels = [positive[1]] if positive[0] > 0 else []
            if negative[0] < 0:
                labels.append(negative[1])
            out[doc] = max(-15, min(15, total)) / 10, labels
    return out

"""Offline, explainable associations within one project. No model or persistent index."""

import re
import unicodedata
from collections import Counter, defaultdict
from functools import lru_cache

from labbrief.feeds.sources import TAGS
from labbrief.recommendations import reading_feedback as feedback
from labbrief.store import reading_paper
from labbrief.zotero import zotero_learning as learning


# Only equivalent spellings may expand keywords. Keep related physical
# quantities separate, in particular thermal conductivity, conductance and resistance.
_ALIASES = {
    "大语言模型": "large language models|large language model",
    "机器学习": "machine learning",
    "深度学习": "deep learning",
    "强化学习": "reinforcement learning",
    "自然语言处理": "natural language processing",
    "计算机视觉": "computer vision",
    "图神经网络": "graph neural networks|graph neural network",
    "联邦学习": "federated learning",
    "自动驾驶": "autonomous driving",
    "量子计算": "quantum computing|quantum computation",
    "因果推断": "causal inference",
    "城市热岛": "urban heat island|urban heat islands",
    "城市规划": "urban planning",
    "城市设计": "urban design",
    "城市生态学": "urban ecology",
    "公共交通": "public transportation|public transport",
    "气候变化": "climate change",
    "空气污染": "air pollution",
    "生物多样性": "biodiversity",
    "遥感": "remote sensing",
    "睡眠质量": "sleep quality",
    "心理健康": "mental health",
    "医学影像": "medical imaging",
    "阿尔茨海默病": "alzheimer's disease|alzheimer disease",
    "糖尿病": "diabetes|diabetes mellitus",
    "公共卫生": "public health",
    "教育公平": "educational equity",
    "在线学习": "online learning",
    "学习分析": "learning analytics",
    "第二语言习得": "second language acquisition",
    "数字人文": "digital humanities",
    "宏观经济学": "macroeconomics",
    "行为经济学": "behavioral economics|behavioural economics",
    "货币政策": "monetary policy",
    "人口老龄化": "population aging|population ageing",
    "供应链管理": "supply chain management",
    "可再生能源": "renewable energy",
    "锂离子电池": "lithium ion batteries|lithium ion battery",
    "太阳能电池": "solar cells|solar cell",
    "星系演化": "galaxy evolution",
    "引力波": "gravitational waves|gravitational wave",
    "暗物质": "dark matter",
    "系外行星": "exoplanets|exoplanet",
    "界面热导": "热边界热导|thermal boundary conductance|"
               "interfacial thermal conductance|interface thermal conductance|kapitza conductance|tbc",
    "界面热阻": "边界热阻|热边界热阻|卡皮查热阻|thermal boundary resistance|"
               "interfacial thermal resistance|interface thermal resistance|kapitza resistance|tbr",
    "界面热输运": "界面热传输|界面传热|interfacial thermal transport|interfacial heat transport|"
               "interface thermal transport|heat transfer across interfaces",
    "声子透射": "声子传输系数|声子透过率|phonon transmission|phonon transmittance",
    "声子输运": "phonon transport",
    "声子散射": "phonon scattering",
    "热导率": "导热系数|thermal conductivity",
    "机器学习势": "机器学习原子间势|机器学习力场|mlip|mlips|mlff|mlffs|machine learning potential|"
                 "machine learning potentials|machine learned potential|machine learned potentials|"
                 "machine learning interatomic potential|"
                 "machine learning interatomic potentials|machine learned interatomic potential|"
                 "machine learned interatomic potentials|machine learning force field|machine learning force fields",
    "神经演化势": "神经进化势|nep|neuroevolution potential|neuroevolution potentials|"
                "neuro evolution potential|neuro evolution potentials",
    "器件自热": "自热效应|自热|self heating|selfheating",
    "电热耦合": "电热模拟|电热仿真|electrothermal|electro thermal",
    "TCAD": "technology computer aided design",
    "MOSFET": "mosfets",
    "SOI MOSFET": "soi mosfets|silicon on insulator mosfet|silicon on insulator mosfets",
    "LDMOS": "ldmosfet|ldmosfets",
    "HEMT": "hemts|high electron mobility transistor|high electron mobility transistors|高电子迁移率晶体管",
    "分子动力学": "molecular dynamics",
    "第一性原理": "first principles",
    "密度泛函理论": "密度泛函|dft|density functional theory",
    "碳化硅": "sic|silicon carbide",
    "Si on SiC": "silicon on silicon carbide|silicon on sic|si on silicon carbide",
    "SiC 界面": "sic界面|碳化硅界面|碳化硅 界面|sic interface|sic interfaces|"
                "silicon carbide interface|silicon carbide interfaces",
    "interface": "interfaces",
    "二氧化硅": "sio2|silicon dioxide",
    "绝缘体上硅": "soi|silicon on insulator",
    "声子": "phonon|phonons",
    "热输运": "热传输|thermal transport|heat transport",
}
_FORMS = {group: (group.casefold(), *aliases.split("|")) for group, aliases in _ALIASES.items()}
_CONCEPT = {word: group for group, forms in _FORMS.items() for word in forms}
_BROAD = {"碳化硅", "二氧化硅", "绝缘体上硅", "声子", "热输运", "MOSFET", "LDMOS", "第一性原理", "interface"}
_SUPPORT = _BROAD | learning._BROAD | feedback._BROAD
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


def equivalent_forms(term):
    """Known spellings shared by subscription matching and bilingual queries."""
    return _FORMS.get(term_key(term), ())


def support_terms(words):
    """A known generic term needs context only when a more specific topic is present."""
    broad = [word for word in words if term_key(word) in _SUPPORT]
    return broad if len(broad) < len(words) else []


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


def _found(word, text, context=None):
    if word not in text:
        return False
    if word == "nep" and "noise equivalent power" in (context or text):
        return False
    if word == "tbc" and "thermal barrier coating" in (context or text):
        return False
    return _pattern(word).search(text) is not None


def search_hits(item, requested):
    """Report only literal phrases found in the returned public title or abstract."""
    text = _normalize(item.get("title")) + "\n" + _abstract(item)
    return [word for word in dict.fromkeys(requested) if _found(_normalize(word), text)]


def _matches(key, text, context=None):
    forms = _FORMS.get(key, (key,))
    if key == "thermal conduct":
        # A stem in the default subscription. Keep its two targets distinct.
        forms = (key, "thermal conductance", "thermal conductivity")
    return bool(key) and any(_found(form, text, context) for form in forms)


def _matched(text, terms):
    return [raw for raw in terms if _matches(term_key(raw), text)]


def _source_tags(obj):
    raw = (obj.get("title") or "") + " " + (obj.get("excerpt") or "")
    return [_normalize(t) for t in obj.get("tags") or [] if t not in TAGS or not re.search(TAGS[t], raw, re.I)]


def match_terms(obj, terms):
    """Use source metadata, without broad feed tags inferred from unverified snippets."""
    if not terms or not reading_paper(obj):
        return []
    return _matched("\n".join((_normalize(obj.get("title")), *_source_tags(obj), _abstract(obj))), terms)


def project_evidence(obj, terms):
    """Separate exact classification hits from evidence for secondary topics."""
    hits = set(match_terms(obj, terms))
    strong = hits - _BROAD
    if not hits:
        return hits, strong
    text = _normalize(obj.get("title")) + "\n" + _abstract(obj)
    # A broad phonon keyword needs a specific process to support a second direction.
    if "声子" in hits and any(_matches(k, text) for k in ("声子输运", "声子透射", "声子散射")):
        strong.add("声子")
    # Localized heating can be external. It is relevant to device self-heating,
    # but never treat the two as synonyms for subscriptions or primary assignment.
    if "器件自热" in terms and "器件自热" not in hits:
        heating = ("localized heating", "localised heating", "局部加热", "局域加热", "局部发热", "局域发热")
        devices = ("HEMT", "MOSFET", "LDMOS", "transistor", "transistors", "晶体管")
        for sentence in re.split(r"[.!?。\n]", text):
            if any(_matches(k, sentence) for k in heating) and any(_matches(k, sentence) for k in devices):
                strong.add("器件自热")
                break
    return hits, strong


_POST_TERMS = {
    "thermal management of power devices": ("功率器件热管理", "功率器件散热", "功率器件封装热沉",
                                            "功率器件热阻", "高功率电子热管理", "芯片散热"),
    "power mosfet": ("功率mosfet", "功率 mosfet", "功率场效应晶体管"),
    "junction temperature": ("结温",),
    "device self heating": ("器件自热", "芯片自热"),
    "time domain thermoreflectance": ("时域热反射", "时域热反射法"),
    "phonon dispersion": ("声子色散",),
    "phonon lifetime": ("声子寿命",),
    "lattice thermal conductivity": ("晶格热导率", "晶格热导系数"),
    "phonon thermal conductivity": ("声子热导率",),
    "lattice dynamics": ("晶格动力学",),
    "anharmonic force constants": ("非谐力常数",),
    "nonequilibrium molecular dynamics": ("非平衡分子动力学",),
    "thermal conductivity prediction": ("热导率预测", "预测热导率"),
    "phonon bridge": ("声子桥",),
    "si/sic": ("硅/碳化硅",),
}


def post_term(word):
    key = term_key(word)
    if key in _POST_TERMS:
        return _POST_TERMS[key][0]
    return key if re.search("[一-鿿]", key) else word


def post_feedback(posts, words):
    """Break ties by distinct voted posts on the same topic, never by account."""
    votes = {p["id"]: p["wxVote"] for p in posts
             if p.get("wxVote") in (-1, 1) and not p.get("archivedFeed") and not p.get("blocked")}
    if not votes:
        return {}

    def features(post):
        # Keep broad subscriptions like "SiC" from penalizing every article in the feed.
        topics = {term_key(term) for term in subscription_scores(post, words)}
        topics.update(_concepts(_post_title(post), {}))
        return topics - _SUPPORT

    sources = defaultdict(set)
    for post in posts:
        if post["id"] in votes:
            for key in features(post):
                sources[key].add(post["id"])
    result = {}
    for post in posts:
        doc = post["id"]
        if doc in votes:
            continue
        related = {source for key in features(post) for source in sources.get(key, ())}
        total = sum(votes[source] for source in related)
        if total:
            # Less than one description hit. Multiple aliases do not amplify a vote.
            result[doc] = 0.5 if total > 0 else -0.5
    return result


def _post_title(obj):
    """A publisher's recurring masthead alone is not evidence of the article topic."""
    title = _normalize(obj.get("title"))
    source = _normalize(obj.get("source"))
    head, sep, subject = title.partition(":")
    if sep and subject.strip() and source:
        head = re.sub(r"(?:应用进展|研究进展|最新进展|前沿动态|每日精选|周报)$", "", head.strip())
        if re.sub(r"[\s&和与]+", "", head) == re.sub(r"[\s&和与]+", "", source):
            return subject.strip()
    return title


def _post_match(key, text, context):
    if _matches(key, text, context) or any(_found(w, text, context) for w in _POST_TERMS.get(key, ())):
        return True
    # A material plus "界面" can also describe a heterojunction. Do not
    # equate in-plane conductivity with thermal boundary conductance.
    material, _, qualifier = key.rpartition(" ")
    return (qualifier == "界面" and bool(material) and _matches(term_key(material), text, context)
            and any(w in text for w in ("界面", "异质结", "heterojunction")))


def subscription_scores(obj, terms):
    """Match published titles and text, keeping weak paper metadata literal."""
    if not terms:
        return {}
    title = _normalize(obj.get("title"))
    if obj.get("wx") and obj.get("type") == "clue":
        title = _post_title(obj)
        excerpt = _normalize(obj.get("excerpt"))
        context = title + "\n" + excerpt
        scores = {}
        for raw in terms:
            key = term_key(raw)
            for text, score in ((title, 2), (excerpt, 1)):
                if _post_match(key, text, context):
                    scores[raw] = score
                    break
        return scores
    abstract = _abstract(obj)
    content = "\n".join((*_source_tags(obj), abstract))
    context = title + "\n" + content
    snippet = "" if abstract else _normalize(obj.get("excerpt"))
    # Keep literal feed categories (e.g. DFT tagged 第一性原理), without letting
    # a generated tag undo disambiguation or supply an alias for a snippet.
    tags = set(obj.get("tags") or ()) & TAGS.keys()
    if snippet:
        tags = {t for t in tags if re.search(TAGS[t], obj.get("title") or "", re.I)}
    if "noise equivalent power" in context:
        tags.discard("机器学习势")
    snippet_context = context + "\n" + snippet if snippet else context
    metadata = "\n".join(_normalize(obj.get(k)) for k in ("summary", "journal", "authors"))
    scores = {}
    for raw in terms:
        word = _normalize(raw)
        if not word:
            continue
        key = _CONCEPT.get(word, word)
        if _matches(key, title, context):
            scores[raw] = 2
        elif _matches(key, content, context) or _found(word, snippet, snippet_context) or word in tags:
            scores[raw] = 1
        elif _found(word, metadata):
            scores[raw] = 0
    return scores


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

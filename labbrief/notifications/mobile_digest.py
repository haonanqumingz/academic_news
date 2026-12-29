"""Phone-sized Markdown for verified public content. No I/O or private profile."""
import re
from collections import defaultdict

from labbrief.recommendations import semantic


MAX_BYTES = 32 * 1024
_FINDING = re.compile(
    r"\b(?:find|found|show\w*|confirm\w*|achiev\w*|outperform\w*|demonstrat\w*|increas\w*|"
    r"reduc\w*|decreas\w*|improv\w*)\b|结果|表明|提高|降低", re.I,
)
_GUIDES = {
    "界面热导": "对照晶型、夹层厚度和温度，再区分模拟值与实测值。",
    "界面热阻": "先看热阻是单个界面还是整层结构的有效值，再核对单位。",
    "界面热输运": "核对界面结构、两侧材料和热流方向。",
    "声子透射": "区分频谱透射率与总热导，核对界面两侧材料和温度。",
    "器件自热": "先核对耗散功率和散热边界，再比较温升。",
    "电热耦合": "核对电学偏置、发热区域和热边界条件。",
    "神经演化势": "核对训练集是否覆盖待研究的材料、界面和温度范围。",
    "声子散射": "对照散射机制与频段，留意温度条件。",
    "声子输运": "核对声子频段、输运方向和样品尺寸。",
    "热导率": "对照材料相态、温度、输运方向与样品尺寸。",
    "机器学习势": "对照训练集覆盖的结构，以及独立验证集上力和能量的误差。",
    "分子动力学": "对照势函数、体系尺寸、边界条件和采样时间。",
    "声子": "区分参与输运的频段与散射机制，留意温度条件。",
}


def _escape(value):
    return re.sub(r"([\\\[\]<>*_\x60~|])", r"\\\1", value.replace("&", "&amp;"))


def _metadata(paper):
    names = [x.strip() for x in paper["authors"].split(";") if x.strip()]
    author = names[0] + (" 等" if len(names) > 1 else "") if names else ""
    fields = [author, paper["year"], paper["journal"]]
    return " · ".join(_escape(t) for t in fields if t and len(t) <= 100)


def _excerpt(abstract, lead):
    # Prefer one complete, result-bearing sentence. Preserve numbers in the original language.
    cap = 300 if lead else 240
    sentences = re.split(r"(?<=[.!?])\s+|(?<=[。！？])", abstract)
    candidates = [s for s in sentences if 12 <= len(s) <= cap and s[-1] in ".!?。！？"
                  and not s.endswith(("e.g.", "i.e.", "et al."))]
    if candidates:
        return max(reversed(candidates), key=lambda s: (
            bool(_FINDING.search(s)), bool(re.search(r"(?<![A-Za-z])\d+(?:\.\d+)?(?:%|\s+[A-Za-z])", s)),
        ))
    if len(abstract) <= cap:
        return abstract
    cut = abstract.rfind(" ", cap // 2, cap)
    return abstract[:cut if cut > 0 else cap].rstrip() + "…"


def _topics(paper):
    # Only sanitized public evidence reaches this function. A measurement often
    # appears in the abstract while the title names just the material or method.
    title = semantic.title_topics(paper["title"], ())[1]
    abstract = semantic.title_topics(paper["abstract"], ())[1]
    specific = [topic for topic in _GUIDES if topic in title or topic in abstract]
    return list(dict.fromkeys([*specific, *sorted(title), *paper["tags"]]))


def _comparison(topics):
    groups = defaultdict(list)
    for index, names in enumerate(topics, 1):
        for name in names:
            groups[name].append(f"{index:02}")
    for conductance in groups["界面热导"]:
        for resistance in groups["界面热阻"]:
            if conductance != resistance:
                return (f"**对照阅读**　{conductance} 涉及界面热导，{resistance} 涉及界面热阻。"
                        "先核对面积归一化、界面数量和温度，再比较数值。")
    for name, tip in _GUIDES.items():
        if len(groups[name]) >= 2:
            refs = "、".join(groups[name][:3])
            return f"**对照阅读**　{refs} 都涉及{name}。{tip}"
    return ""


def _translation(text, compact, excerpt=False):
    # Split only at Chinese sentence boundaries, never inside a decimal or unit.
    paragraphs = [""]
    for sentence in re.split(r"(?<=[。！？])", text):
        if len(paragraphs[-1]) >= 100 and sentence:
            paragraphs.append("")
        paragraphs[-1] += sentence
    if compact and len(paragraphs) > 1:
        return "**摘要译文节选 · AI**　" + _escape(paragraphs[0])
    label = "摘要译文节选 · AI · 原摘要已截取" if excerpt else "摘要译文 · AI"
    return f"**{label}**　" + "\n\n".join(map(_escape, paragraphs))


def _article(index, paper, topics, note, *, review, compact, ranked):
    lead = index <= 2
    fields = []
    if index == 3 and not ranked:
        fields.append("## 快速看")
    prefix = "重点读 · " if lead and not ranked else ""
    heading = "" if note else " · ".join(topics[:2])
    title = _escape(note.get("heading") or paper["title"])
    reference = f"[{title}]({paper['link']})"
    fields.append(f"### {index:02}　{prefix}" + (_escape(heading) if heading else reference))
    labels = [_metadata(paper)]
    if review and paper["link"].lower().startswith(("https://arxiv.org/abs/", "https://doi.org/10.48550/arxiv.")):
        labels.append("预印本")
    if not paper["abstract"]:
        labels.append("仅题录")
        note = {}
    elif review and not note:
        labels.append("本地导读")
    elif any(note.get(k) for k in ("result", "method", "innovation", "relevance")):
        labels.append("AI 解读 · 依据摘要")
    elif note.get("heading"):
        labels.append("AI 译题")
    fields.append(" ｜ ".join(filter(None, labels)))
    if note.get("method"):
        fields.append("**主要研究**　" + _escape(note["method"]))
    if note.get("innovation"):
        fields.append("**创新点 · AI 分析**　" + _escape(note["innovation"]))
    if note.get("relevance"):
        fields.append("**参考价值 · AI 建议**　" + _escape(note["relevance"]))
    if note.get("abstract_zh"):
        fields.append(_translation(note["abstract_zh"], compact, note.get("abstract_excerpt")))
    elif note.get("result"):
        fields.append("**关键结果**　" + _escape(note["result"]))
        if lead and note.get("takeaway"):
            fields.append("**阅读建议**　" + _escape(note["takeaway"]))
    elif paper["abstract"]:
        excerpt = _excerpt(paper["abstract"], lead)
        label = "摘要开头" if excerpt.endswith("…") else "摘要节选"
        if review and note:
            label = "暂无译文 · 原文" + label
        fields.append(f"**{label}**　" + _escape(excerpt))
    if heading:
        fields.append(reference)
    return "\n\n".join(x for x in fields if x)


def _digest(day, papers, guide, mode, *, compact=False):
    notes = guide.get("papers", {})
    topics = [_topics(p) for p in papers]
    count = len(papers)
    advice = [notes.get(p["id"], {}).get("relevance", "") if p["abstract"] else "" for p in papers]
    ranked = any(a.startswith(("建议精读", "按需查阅", "快速浏览")) for a in advice)
    if ranked:
        highlights = [f"{i:02}" for i, a in enumerate(advice, 1) if a.startswith("建议精读")]
        priorities = f"科研导读 {count} 篇"
        if highlights:
            priorities += " · AI 建议精读 " + "、".join(highlights)
    else:
        priorities = f"重点读 {min(count, 2)} 篇"
        if count > 2:
            priorities += f" · 快速看 {count - 2} 篇"
    parts = [f"**{day}**　{priorities}"]
    if mode == "review" and not notes and any(p["abstract"] for p in papers):
        parts.append("本期未获得可用的模型解读，以下为本地导读。")
    if guide.get("overview"):
        parts.append("**今日观察 · AI**　" + _escape(guide["overview"]))
    elif any(topics):
        themes = list(dict.fromkeys(t[0] for t in topics if t))
        parts.append("**今日主题**　" + " · ".join(themes[:5]))
    for i, paper in enumerate(papers, 1):
        note = notes.get(paper["id"], {})
        parts.append(_article(i, paper, topics[i - 1], note, review=mode == "review",
                              compact=compact, ranked=ranked))
    if comparison := _comparison(topics):
        parts.append(comparison)
    if guide.get("question"):
        parts.append("**值得追问 · AI**　" + _escape(guide["question"]))
    if notes:
        parts.append("仅依据公开题录和摘要，未核对全文。创新性和适用性请读原文核实。点题名打开论文。")
    else:
        parts.append("依据公开题录和可用摘要整理，未核对全文。点原文题名可打开论文。")
    return "\n\n".join(parts)


def _post_guide(note, *, compact=False):
    if not isinstance(note, dict):
        return ""
    summary, relevance = note.get("summary"), note.get("relevance")
    if not all(isinstance(v, str) and len(v) <= 150 and v.strip() for v in (summary, relevance)):
        return ""
    lead = " ｜ AI 导读 · 基于推文节选\n\n**主要内容**　" + _escape(summary.strip())
    advice = _escape(relevance.strip())
    results = note.get("results")
    if (not compact and isinstance(results, str) and len(results) <= 240
            and results.isprintable() and results.strip()):
        return lead + f"\n\n**关键结果**　{_escape(results.strip())}\n\n**科研建议**　{advice}"
    return lead + "\n\n**参考价值**　" + advice


def append_posts(body, posts):
    """Keep links first, then both basic guides, then whole quantitative results."""
    heading = "\n\n---\n\n**公众号精选**"
    remaining = MAX_BYTES - len((body + heading).encode())
    entries = []
    for post in posts[:2]:
        title = _escape(post["title"])
        entry = f"\n\n[{title}]({post['link']})  \n{_escape(post['source'])} · {post['date']}"
        size = len(entry.encode())
        if size <= remaining:
            entries.append((entry, post.get("guide")))
            remaining -= size
    if entries:
        body += heading
    guides = [""] * len(entries)
    for compact in (True, False):
        for i, (_, note) in enumerate(entries):
            guide = _post_guide(note, compact=compact)
            extra = len(guide.encode()) - len(guides[i].encode())
            if extra <= remaining:
                guides[i] = guide
                remaining -= extra
    for (entry, _), guide in zip(entries, guides):
        body += entry + guide
    return body, len(entries)


def render(day, papers, mode, guide=None):
    """Keep complete references in one message, including when the UTF-8 budget is tight."""
    if mode == "links":
        body = ""
        for paper in papers:
            entry = f"- {_escape(paper['title'])}  \n  <{paper['link']}>"
            draft = body + "\n\n" + entry if body else entry
            if len(draft.encode()) > MAX_BYTES:
                break
            body = draft
        return f"研讯 · 论文晨报 {day}", body

    guide = (guide or {}) if mode == "review" else {}
    visible = list(papers)
    while visible:
        title = f"研讯 · {day} 论文导读 {len(visible)} 篇"
        body = _digest(day, visible, guide, mode)
        if len(body.encode()) <= MAX_BYTES:
            return title, body
        if mode == "review":
            body = _digest(day, visible, guide, mode, compact=True)
            if len(body.encode()) <= MAX_BYTES:
                return title, body
            # Retain the day's complete references even if the notes cannot fit.
            for include_titles in (True, False):
                references = ["导读超出消息长度限制，仅列原文链接。"]
                for i, paper in enumerate(visible, 1):
                    note = guide.get("papers", {}).get(paper["id"], {})
                    label = _escape(note.get("heading") or paper["title"]) if include_titles else "原文"
                    references.append(f"[{i:02} {label}]({paper['link']})")
                body = "\n\n".join(references)
                if len(body.encode()) <= MAX_BYTES:
                    return title, body
        visible.pop()
        if guide:
            # Overview or question may refer to a paper removed for length.
            guide = {"papers": guide.get("papers", {})}
    return "", ""

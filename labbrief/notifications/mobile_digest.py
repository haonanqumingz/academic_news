"""Phone-sized Markdown from verified public papers only. No I/O or private profile."""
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
    "热导率": "对照材料相态、温度、输运方向与样品尺寸。",
    "器件自热": "先核对耗散功率和散热边界，再比较温升。",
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
    concepts = semantic.title_topics(paper["title"], ())[1]
    return list(dict.fromkeys([*sorted(concepts), *paper["tags"]]))


def _comparison(topics):
    groups = defaultdict(list)
    for index, names in enumerate(topics, 1):
        for name in names:
            groups[name].append(f"{index:02}")
    for name, tip in _GUIDES.items():
        if len(groups[name]) >= 2:
            refs = "、".join(groups[name][:3])
            return f"**对照阅读**　{refs} 都涉及{name}。{tip}"
    return ""


def _article(index, paper, topics, note):
    lead = index <= 2
    fields = []
    if index == 3:
        fields.append("## 快速看")
    prefix = "重点读 · " if lead else ""
    heading = note.get("heading") or " · ".join(topics[:2])
    title = _escape(paper["title"])
    reference = f"[{title}]({paper['link']})"
    # When no Chinese topic or translation is available, use the title as the link once.
    fields.append(f"### {index:02}　{prefix}" + (_escape(heading) if heading else reference))
    label = "AI 解读 · 依据摘要" if note.get("result") or note.get("method") else "AI 译题" if note else ""
    if not paper["abstract"]:
        label = "仅题录"
    fields.append(" ｜ ".join(x for x in (_metadata(paper), label) if x))
    if lead and note.get("method"):
        fields.append("**研究方法**　" + _escape(note["method"]))
    if note.get("result"):
        fields.append("**关键结果**　" + _escape(note["result"]))
        if lead and note.get("takeaway"):
            fields.append("**阅读建议**　" + _escape(note["takeaway"]))
    elif paper["abstract"]:
        excerpt = _excerpt(paper["abstract"], lead)
        label = "摘要开头" if excerpt.endswith("…") else "摘要节选"
        fields.append(f"**{label}**　" + _escape(excerpt))
    if heading:
        fields.append(reference)
    return "\n\n".join(x for x in fields if x)


def _digest(day, papers, guide, mode):
    notes = guide.get("papers", {})
    topics = [_topics(p) for p in papers]
    count = len(papers)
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
        note = notes.get(paper["id"], {}) if paper["abstract"] else {}
        parts.append(_article(i, paper, topics[i - 1], note))
    if comparison := _comparison(topics):
        parts.append(comparison)
    if guide.get("question"):
        parts.append("**值得追问 · AI**　" + _escape(guide["question"]))
    parts.append("依据公开题录和可用摘要整理，未核对全文。点原文题名可打开论文。")
    return "\n\n".join(parts)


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

    visible = list(papers)
    while visible:
        body = _digest(day, visible, guide or {}, mode)
        if len(body.encode()) <= MAX_BYTES:
            return f"研讯 · {day} 论文导读 {len(visible)} 篇", body
        visible.pop()
        if guide:
            # Overview or question may refer to a paper removed for length.
            guide = {"papers": guide.get("papers", {})}
    return "", ""

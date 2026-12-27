"""Local checks on model text. These cannot prove translation accuracy or novelty."""

import re
import unicodedata


# The public source may contain mathematical TeX. Never allow links, file paths,
# or secrets through to the model. Displayed model text must be plain text.
_UNSAFE = re.compile(
    r"://|https?:|www\.|localhost|\b(?:[a-z0-9-]+\.)+[a-z]{2,}\b|"
    r"\b(?:\d{1,3}\.){3}\d{1,3}\b|(?:^|[\s:(])(?:~|\.\.?)?/\S|"
    r"/(?:home|users|mnt|tmp|var|root|private)/|[a-z]:[\\/]|"
    r"\\(?![%,!;:]|(?:texttt|textit|mathbf|mathrm|mathcal|emph|em|text|circ|times|"
    r"alpha|beta|gamma|delta|theta|lambda|mu|kappa|omega|sigma|epsilon|tau|phi|rho|"
    r"langle|rangle|bar|sqrt|leq?|geq?|cdot|pm|sim|frac|mathbb|oplus|rm|blue)(?![A-Za-z]))|"
    r"@|\b(?:ftp|file|data|javascript|mailto):|"
    r"SCT[a-z0-9_-]{4,}|(?:sk-|ghp_|tvly-)[a-z0-9_-]{4,}|sendkey|api[ _-]?key|bearer\s|"
    r"password|token\s*[:=]|密钥|密码|口令",
    re.I | re.ASCII,
)
_NUM = r"[+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d+)?"
_NUMBER = re.compile(
    rf"({_NUM})(?:\s*(%|倍|×|m2K/GW|[GMkmμn]?W/m2?K|[A-Za-zμÅ°]+))?"
)
_MULTIPLES = dict(zip("one two three four five six seven eight nine ten".split(), range(1, 11)))
_MULTIPLES.update(zip("一二三四五六七八九十", range(1, 11)))
_FOLD = re.compile(r"(" + "|".join(_MULTIPLES) + r"|\d+)\s*(?:-?fold\b|倍)")
_TARGET = "Si/4H-SiC Si/a-SiO₂/SiC 3C-SiC"
_NAME = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2,}\d+[A-Za-z]{2,}(?![A-Za-z0-9])")
_UNIT = r"%|×|m2K/GW|[GMkmμn]?W/m2?K|[GMkmμn]?W|[GMkT]?Hz|[GMk]?Pa|m?eV|[cmμnp]?m|[mμnp]?s|min|Å|°[CF]|K"
_MEASURE = re.compile(rf"(?<![A-Za-z0-9.])({_NUM})\s*({_UNIT})(?![A-Za-z])")
_PAIR = re.compile(
    rf"(?<![\d.])({_NUM})\s*(?:(?:{_UNIT})\s*)?"
    rf"(to|(?:增加|增大|增|提高|上升|升高|升|降低|减少|减小|下降|降|减)?[至到])\s*({_NUM})(?!\d|\.\d)", re.I,
)
_UP = re.compile(r"increas|improv|enhanc|rais|rose\b|rises?\b|提高|增[加大至]|上升|升至", re.I)
_DOWN = re.compile(r"decreas|reduc|declin|drop|lowered|降低|下降|减[少小至]|降至", re.I)
_METHODS = (
    (r"GPUMD", r"GPUMD"),
    (r"NEMD|非平衡分子动力学", r"NEMD|non[- ]?equilibrium molecular dynamics|非平衡分子动力学"),
    (r"频谱热导|谱热导|SHC\b", r"SHC\b|spectral (?:interfacial )?(?:thermal |heat )?(?:conduct|current)|谱热导"),
)
_QUANTITIES = (
    (r"热阻", r"resistance|TBR\b|热阻"),
    (r"热导率|导热系数", r"conductivit|kappa|κ|热导率|导热系数"),
    (r"界面热导(?!率)", r"conductance|\b(?:TBC|ITC)\b|界面热导(?!率)"),
)


def _notation(text):
    """Normalize mathematical notation only for comparison. Keep quoted evidence verbatim."""
    text = unicodedata.normalize("NFKC", text).replace("−", "-")
    text = re.sub(r"\\(?:mathrm|text)(?![a-zA-Z])", "", text)
    text = re.sub(r"\\[,!;:]", " ", text).replace(r"\%", "%").replace(r"\cdot", "·")
    text = text.replace(r"\circ", "°").replace(r"\times", "×")
    text = text.replace("摄氏度", "°C").replace("华氏度", "°F").replace("开尔文", "K")
    text = re.sub(r"[$~^{}_]", "", text)
    text = re.sub(r"°\s+([CF])", r"°\1", text)
    text = re.sub(rf"(?<=\d)[-‐‑](?=(?:{_UNIT})(?![A-Za-z]))", " ", text)
    text = re.sub(r"(?<=\d)\s*[-–—至到]\s*(?=\d)", " to ", text)
    text = re.sub(r"(m2)[ ·]*K[ ·]*(?:/[ ]*GW|GW-1)", r"\1K/GW", text)
    text = re.sub(r"W[ ·]*m-([12])[ ·]*K-1", r"W/m\1K", text)
    text = re.sub(r"W\s*/\s*\(?m(2?)[ ·]*K\)?", r"W/m\1K", text).replace("W/m1K", "W/mK")
    return _FOLD.sub(lambda m: str(_MULTIPLES.get(m[1], m[1])) + "×", text)


def _numbers(text):
    """Check signs, percentages and stated units across Unicode and TeX notation."""
    text = _notation(text)
    # In "from 2 to 8 nm" the unit applies to both endpoints.
    tokens = set()
    previous = None
    for found in _NUMBER.finditer(text):
        number, unit = found.groups()
        if unit in ("to", "and"):
            unit = None
        if unit not in ("%", "×", "倍"):
            tokens.add(number)
        if unit:
            tokens.add(number + unit)
            if previous:
                gap = text[previous.end(1):found.start()].strip()
                if gap in ("to", "and") or re.fullmatch(r"[升增提降减上下高加少大小]{0,2}[至到]", gap):
                    tokens.add(previous[1] + unit)
        previous = found
    return tokens


def _consistent(value, source, *, translation=False):
    # Reordering temperatures or conditions is normal. Reversing a reported
    # pair, or saying a quantity rose from a larger value to a smaller one, isn't.
    original, text = _notation(source), _notation(value)
    pairs = {(a, b) for a, _, b in _PAIR.findall(original)}
    for a, verb, b in _PAIR.findall(text):
        if (b, a) in pairs and (a, b) not in pairs:
            return False
        if verb.startswith(("增", "提", "上", "升")) and float(a) > float(b):
            return False
        if verb.startswith(("降", "减", "下")) and float(a) < float(b):
            return False
    def direction(sentence):
        return bool(_UP.search(sentence)) - bool(_DOWN.search(sentence))

    if direction(original) * direction(text) < 0:
        return False
    if translation:
        # Also catch a plausible-sounding summary which omitted measurements.
        translated = _numbers(value)
        if any(n + unit not in translated for n, unit in _MEASURE.findall(original)):
            return False
        for a, b in pairs:
            if not all(any(v in translated for v in (n, n + "%", n + "×")) for n in (a, b)):
                return False
        if re.search(r"(?<![a-zA-Z])\b\d", original) and not translated:
            return False
    return True


def _quantity_swap(value, source):
    # Do not infer thermal resistance by inverting a reported conductance, or
    # translate a paper about interfacial conductance as bulk conductivity.
    stated = {term for term, pattern in _QUANTITIES if re.search(pattern, source, re.I)}
    translated = {term for term, _ in _QUANTITIES if re.search(term, value)}
    return bool(stated and translated and stated.isdisjoint(translated))


def _unsupported(value, source, *, advice=False):
    """Guard a few high-impact extrapolations. This is not a semantic proof."""
    if re.search(r"首次|首创|首度|前所未有|第一[次个]", value):
        return True
    for clause in re.split(r"[，。；！？]", value):
        if advice and (not re.search(r"提速|加速|直接用于|直接应用", clause)
                       or re.search(r"不能|不宜|无法|不可|不应|并非|未证实", clause)):
            continue
        for claim, evidence in _METHODS:
            if re.search(claim, clause, re.I) and not re.search(evidence, source, re.I):
                return True
    return False


def _field(value, limit, source="", *, title=""):
    if not isinstance(value, str):
        return ""
    text = value.strip()
    check = unicodedata.normalize("NFKC", text)
    # A quoted finding may omit the software name in the title (e.g. phono3py).
    # Exempt only the exact name, without granting its digits as measurements.
    if title:
        names = set(_NAME.findall(title))
        check_numbers = _NAME.sub(lambda m: " " if m[0] in names else m[0], check)
    else:
        check_numbers = check
    if (
        len(text) > limit or not text.isprintable() or not re.search(r"[一-鿿]", text)
        or _UNSAFE.search(check) or re.search(r"[\[\]<>*_\x60|#&~\\$]|百分之", check)
        or not _numbers(check_numbers) <= _numbers(source)
    ):
        return ""
    return text


def validate(row, paper):
    """Keep grounded fields independently, never expose quotes or extra model keys."""
    if not isinstance(row, dict) or not isinstance(paper, dict):
        return {}
    title, abstract = paper.get("title"), paper.get("abstract")
    if not isinstance(title, str) or not title.strip() or _UNSAFE.search(title):
        return {}

    def read(key, size, source):
        value = row.get(key)
        if isinstance(value, str):
            if re.search(r"thermal boundary resistance|\bTBR\b", source, re.I):
                value = value.replace("热边界电阻", "界面热阻").replace("热边界热阻", "界面热阻")
            if "wave-vector-triplet batching" in source:
                value = value.replace("三重组批处理", "三元组分批处理")
            # Preserve standard interface and tensor notation as printable text.
            if "||" in source:
                value = value.replace("||", "∥")
            value = re.sub(r"\|([A-Za-z]{1,12})\|", r"∣\1∣", value)
            value = re.sub(r"([A-Za-z])_([xyz]{1,3})\b", r"\1(\2)", value, flags=re.ASCII)
            return _field(re.sub(r"[ \r\n\t]+", " ", value), size, source,
                          title=title if key == "innovation" else "")
        return ""

    heading = read("heading", 180, title)
    if not heading or _quantity_swap(heading, title):
        return {}
    item = {"heading": heading}
    if not isinstance(abstract, str) or not abstract.strip() or _UNSAFE.search(abstract):
        return item
    source = title + "\n" + abstract
    for key, size in (("abstract_zh", 1800), ("method", 240), ("relevance", 240)):
        value = read(key, size, source + "\n" + _TARGET if key == "relevance" else source)
        if not value:
            continue
        if key != "relevance" and _quantity_swap(value, source):
            continue
        if key == "abstract_zh":
            if not _consistent(value, abstract, translation=True):
                continue
        elif _unsupported(value, source, advice=key == "relevance"):
            continue
        item[key] = value
    evidence = row.get("evidence")
    if isinstance(evidence, str):
        quote = " ".join(evidence.split())
        if 12 <= len(quote) <= 700 and quote in " ".join(abstract.split()):
            innovation = read("innovation", 240, quote)
            # A quote such as "We found an increase of ... " can refer back
            # to the quantity in the title. A preparation sentence cannot.
            context = title + "\n" + quote if _UP.search(quote) or _DOWN.search(quote) else quote
            if (innovation and _consistent(innovation, quote) and not _unsupported(innovation, quote)
                    and all(not re.search(term, innovation) or re.search(pattern, context, re.I)
                            for term, pattern in _QUANTITIES)):
                item["innovation"] = innovation
    return item

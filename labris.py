"""Offline RIS conversion. Only the Python standard library is required."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

DOI = re.compile(r"10\.\d{4,9}/[-._;()/:A-Z0-9+]+", re.I | re.ASCII)


def dois(value):
    out = []
    for match in DOI.finditer(unquote(value or "")):
        raw = match.group().rstrip(".;:").lower()
        while raw.endswith(")") and raw.count(")") > raw.count("("):
            raw = raw[:-1]
        if raw not in out:
            out.append(raw)
    return out


def url(value):
    if not value or re.search(r"[\s<>\\]", value):
        return ""
    try:
        parts = urlsplit(value)
        if parts.scheme not in ("https", "http") or not parts.hostname or parts.username:
            return ""
        query = [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k.lower() not in ("fbclid", "gclid")
        ]
        return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path, urlencode(query), ""))
    except ValueError:
        return ""


def key(item):
    if item.get("doi") and item["type"] == "paper":
        return "doi:" + item["doi"].lower()
    raw = item.get("url") or "|".join([item["title"], item.get("authors", ""), item.get("date", "")])
    return item["type"] + ":" + hashlib.sha256(raw.encode()).hexdigest()


def convert(fields):
    def first(*keys):
        return next((fields[k][0] for k in keys if fields.get(k)), "")

    link = url(first("UR", "L1"))
    matches = dois(first("DO") or (link if "doi.org/" in link else ""))
    doi = matches[0] if len(matches) == 1 else ""
    title = first("TI", "T1", "CT")
    if not title and not doi:
        raise ValueError("缺少题名和 DOI")
    return dict(
        type="paper",
        title=title or doi,
        doi=doi,
        url="https://doi.org/" + doi if doi else link,
        authors="; ".join(fields.get("AU") or fields.get("A1", [])),
        journal=first("JO", "JF", "T2", "JA", "J2"),
        date=first("PY", "Y1", "DA")[:10].replace("/", "-").rstrip("-"),
        excerpt=first("AB", "N2"),
        tags=fields.get("KW", []),
        source="RIS",
        scope="private",
    )


def parse(text):
    fields = None
    tag = None
    for num, line in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        m = re.match(r"^([A-Z0-9]{2})\s+(-)\s?(.*)$", line)
        if m:
            tag, _, data = m.groups()
            if tag == "TY":
                if fields is not None:
                    raise ValueError(f"第 {num} 行前缺少 ER")
                fields = {}
            if fields is None:
                raise ValueError(f"第 {num} 行缺少 TY")
            if tag == "ER":
                try:
                    yield convert(fields)
                except ValueError as e:
                    raise ValueError(f"第 {num} 行结束的记录{e}") from e
                fields = None
            else:
                fields.setdefault(tag, []).append(data.strip())
        elif line.strip():
            if fields is None:
                raise ValueError(f"第 {num} 行不是 RIS 记录")
            fields[tag][-1] += " " + line.strip()
    if fields is not None:
        raise ValueError("末尾缺少 ER")


def encode(data, kind="source"):
    return json.dumps(dict(schema="lab." + kind, version=1, data=data), ensure_ascii=False)


def decode(lines, kind="source"):
    for num, line in enumerate(lines, 1):
        try:
            row = json.loads(line)
            if (
                row["schema"] != "lab." + kind
                or row["version"] != 1
                or not isinstance(row["data"], dict)
            ):
                raise ValueError()
            if kind == "source" and not row["data"].get("title"):
                raise ValueError()
            yield row["data"]
        except (ValueError, TypeError, KeyError) as e:
            raise ValueError(f"第 {num} 行应为 lab.{kind} v1") from e


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("-o", "--output", type=Path)
    args = parser.parse_args()
    try:
        rows = [encode(record) for record in parse(args.file.read_text(encoding="utf-8-sig"))]
        if not rows:
            raise ValueError("文件中没有题录")
        if args.output:
            with args.output.open("x", encoding="utf-8") as f:
                f.write("\n".join(rows) + "\n")
        else:
            sys.stdout.buffer.write(("\n".join(rows) + "\n").encode())
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()

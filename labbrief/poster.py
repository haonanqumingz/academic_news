"""Editorial print-style PNG poster generator for daily Lab Brief digests.

Zero emojis, clean newspaper hierarchy inspired by AI-Daily print aesthetics:
warm paper (#faf9f6), ink (#171815), body (#2c2d29), subtle rule (#e0ddd3),
and restrained vermilion accents (#cc3d2d).
"""

from __future__ import annotations

import io
import os
import re
from pathlib import Path
from typing import Iterable

from PIL import Image, ImageDraw, ImageFont

PAPER = "#faf9f6"
SURFACE = "#f2f0e9"
INK = "#171815"
BODY = "#2c2d29"
MUTED = "#6f7169"
RULE = "#e0ddd3"
ACCENT = "#cc3d2d"

TOPIC_LABELS = {"paper": "专业论文", "ai": "AI 新闻"}


def _pick_font(candidates: Iterable[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    search_dirs = [win_fonts, Path("/usr/share/fonts"), Path("/System/Library/Fonts")]
    for name in candidates:
        p = Path(name)
        if p.is_file():
            try:
                return ImageFont.truetype(str(p), size)
            except OSError:
                continue
        for folder in search_dirs:
            candidate = folder / name
            if candidate.is_file():
                try:
                    return ImageFont.truetype(str(candidate), size)
                except OSError:
                    continue
    return ImageFont.load_default()


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int, max_lines: int = 20) -> list[str]:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    if not text:
        return []
    tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9._/+%-]*|[^\x00-\x7f]|.", text)
    # Keep closing punctuation attached to preceding token.
    merged: list[str] = []
    for tok in tokens:
        if merged and re.fullmatch(r"[，。！？；：、）》】」』”’…,.!?;:%)\]]+", tok):
            merged[-1] += tok
        else:
            merged.append(tok)

    lines: list[str] = []
    cur = ""
    for tok in merged:
        parts = [tok] if draw.textlength(tok, font=font) <= max_width else list(tok)
        for part in parts:
            trial = cur + part if cur else part.lstrip()
            if cur and draw.textlength(trial, font=font) > max_width:
                lines.append(cur.rstrip())
                cur = part.lstrip()
            else:
                cur = trial
    if cur:
        lines.append(cur.rstrip())
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and draw.textlength(last + "…", font=font) > max_width:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines


def _summary_lines(item: dict) -> list[str]:
    raw = str(item.get("summary") or item.get("excerpt") or "暂无摘要，请查看原文。").strip()
    parts = [re.sub(r"^[▪️▪•·\-*]+\s*", "", p).strip() for p in raw.splitlines() if p.strip()]
    return parts[:4] if parts else ["暂无摘要，请查看原文。"]


def render_brief_png(
    items: list[dict],
    date_str: str,
    *,
    title: str = "研讯 · 每日科研晨报",
    subtitle: str = "LAB BRIEF",
) -> bytes:
    width = 900
    pad_x = 56
    content_w = width - pad_x * 2

    f_kicker = _pick_font(["georgia.ttf", "msyh.ttc"], 16)
    f_display = _pick_font(["msyhbd.ttc", "STSONG.TTF", "simhei.ttf"], 36)
    f_date = _pick_font(["msyh.ttc", "simsun.ttc"], 18)
    f_sec = _pick_font(["msyhbd.ttc", "simhei.ttf"], 18)
    f_tldr = _pick_font(["msyh.ttc", "simsun.ttc"], 19)
    f_num = _pick_font(["georgiab.ttf", "georgia.ttf", "msyhbd.ttc"], 20)
    f_meta = _pick_font(["msyh.ttc", "simsun.ttc"], 16)
    f_h2 = _pick_font(["msyhbd.ttc", "simhei.ttf"], 25)
    f_orig = _pick_font(["msyh.ttc", "georgia.ttf"], 15)
    f_body = _pick_font(["msyh.ttc", "simsun.ttc"], 19)
    f_foot = _pick_font(["msyh.ttc", "simsun.ttc"], 15)

    # First pass on a dummy canvas to compute exact height.
    dummy = Image.new("RGB", (width, 200), PAPER)
    md = ImageDraw.Draw(dummy)

    items = items[:10]
    tldr_rows = []
    for i, item in enumerate(items, 1):
        heading = str(item.get("headline") or item.get("title") or "").strip()
        wrapped = _wrap(md, f"{i:02d}  {heading}", f_tldr, content_w - 44, max_lines=2)
        tldr_rows.append(wrapped)

    article_layouts = []
    for i, item in enumerate(items, 1):
        heading = str(item.get("headline") or item.get("title") or "").strip()
        orig = str(item.get("title") or "").strip()
        show_orig = bool(item.get("headline") and orig and orig != heading)
        h2_lines = _wrap(md, heading, f_h2, content_w, max_lines=3)
        orig_lines = _wrap(md, orig, f_orig, content_w, max_lines=2) if show_orig else []
        body_blocks = [_wrap(md, p, f_body, content_w - 18, max_lines=6) for p in _summary_lines(item)]
        article_layouts.append((i, item, h2_lines, orig_lines, body_blocks))

    # Measure total height.
    y = 48 + 92  # top bar + masthead
    if tldr_rows:
        tldr_h = 54 + sum(len(r) * 28 + 8 for r in tldr_rows) + 16
        y += tldr_h + 28
    for _, _, h2_lines, orig_lines, body_blocks in article_layouts:
        y += 28  # top padding + meta row
        y += len(h2_lines) * 35 + 8
        if orig_lines:
            y += len(orig_lines) * 22 + 8
        for blk in body_blocks:
            y += len(blk) * 30 + 6
        y += 26  # bottom padding + rule
    y += 96  # footer

    img = Image.new("RGB", (width, max(y, 480)), PAPER)
    d = ImageDraw.Draw(img)

    # Top vermilion bar
    d.rectangle([0, 0, width, 6], fill=ACCENT)

    # Masthead
    cur_y = 38
    d.text((pad_x, cur_y), subtitle, font=f_kicker, fill=MUTED)
    date_label = f"{date_str}  ·  共 {len(items)} 篇"
    dw = d.textlength(date_label, font=f_date)
    d.text((width - pad_x - dw, cur_y + 2), date_label, font=f_date, fill=MUTED)
    cur_y += 28
    d.text((pad_x, cur_y), title, font=f_display, fill=INK)
    cur_y += 54
    d.line([(pad_x, cur_y), (width - pad_x, cur_y)], fill=INK, width=2)
    cur_y += 22

    # Digest (今日要点)
    if tldr_rows:
        box_h = 46 + sum(len(r) * 28 + 8 for r in tldr_rows) + 14
        d.rectangle([pad_x, cur_y, width - pad_x, cur_y + box_h], fill=SURFACE, outline=RULE, width=1)
        d.rectangle([pad_x, cur_y, pad_x + 4, cur_y + box_h], fill=ACCENT)
        d.ellipse([pad_x + 20, cur_y + 21, pad_x + 28, cur_y + 29], fill=ACCENT)
        d.text((pad_x + 36, cur_y + 14), "今日要点", font=f_sec, fill=ACCENT)
        ty = cur_y + 48
        for row_lines in tldr_rows:
            for line in row_lines:
                d.text((pad_x + 22, ty), line, font=f_tldr, fill=INK)
                ty += 28
            ty += 8
        cur_y += box_h + 26

    # Articles
    for idx, item, h2_lines, orig_lines, body_blocks in article_layouts:
        topic_name = TOPIC_LABELS.get(item.get("topic", ""), "资讯")
        source_name = str(item.get("journal") or item.get("source") or "").strip()
        code = str(item.get("code") or "").strip()
        date_val = str(item.get("date") or "").strip()
        num_str = f"{idx:02d}"
        d.text((pad_x, cur_y), num_str, font=f_num, fill=ACCENT)
        meta_text = "  ·  ".join(x for x in (topic_name, source_name, date_val, code) if x)
        d.text((pad_x + 38, cur_y + 3), meta_text, font=f_meta, fill=MUTED)
        cur_y += 30

        for line in h2_lines:
            d.text((pad_x, cur_y), line, font=f_h2, fill=INK)
            cur_y += 35
        cur_y += 6

        for line in orig_lines:
            d.text((pad_x, cur_y), line, font=f_orig, fill=MUTED)
            cur_y += 22
        if orig_lines:
            cur_y += 8

        for blk in body_blocks:
            if len(body_blocks) > 1:
                d.rectangle([pad_x + 2, cur_y + 11, pad_x + 7, cur_y + 16], fill=ACCENT)
                x_text = pad_x + 16
            else:
                x_text = pad_x
            for line in blk:
                d.text((x_text, cur_y), line, font=f_body, fill=BODY)
                cur_y += 30
            cur_y += 6

        cur_y += 14
        d.line([(pad_x, cur_y), (width - pad_x, cur_y)], fill=RULE, width=1)
        cur_y += 20

    # Footer
    d.text((pad_x, cur_y + 4), "研讯 · 课题组阅读室", font=f_sec, fill=INK)
    d.text(
        (pad_x, cur_y + 32),
        "群内回复 @研讯助手 收藏 1  或  @研讯助手 详情 1  可收藏并获取原文链接",
        font=f_foot,
        fill=MUTED,
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()

"""Partial index of AI4Mat前沿 articles explicitly attributed by the Kaiwu community."""

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from labbrief import store as s
from labbrief.feeds import sources

KEY = "ai4mat-index"
NAME = "AI4Mat前沿"
LIST = "https://kaiwu.qboson.com/forum.php?mod=forumdisplay&fid=4"
THREAD = "https://kaiwu.qboson.com/forum.php?mod=viewthread&tid="
# Confirmed attribution pages, used to bootstrap a new installation.
SEEDS = ["3408", "3407", "3386"]
_lock = threading.Lock()


def parse(post, body):
    text = body.decode("utf-8")
    title = re.search(r"<title>(.+?) - 文章\s+开物量子开发者社区\s*</title>", text)
    date = re.search(r'class="y_ya22h">(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)<', text)
    if not title or not date:
        raise ValueError("转载页面格式已变更")
    # Never associate an article on subject or title alone, or match comments.
    main = text.split('id="comment_', 1)[0]
    attribution = re.search(
        r"(?:转载自|转载于|来源)\s*(?:微信公众号|公众号)?\s*[:：]?\s*AI4Mat前沿\s*"
        r"原文链接\s*[:：]\s*(https://mp\.weixin\.qq\.com/s/[\w-]{22})(?=[?\s#]|$)",
        sources.plain(main),
        re.I,
    )
    if not attribution:
        return None
    return dict(
        type="clue",
        topic="paper",
        title=sources.plain(title[1]),
        url=attribution[1],
        date=date[1][:10],
        published=sources.publication_time(date[1]),
        evidence="转载索引 · 转载日期",
        index_url=THREAD + post,
    )


def discover(body):
    return list(
        dict.fromkeys(
            re.findall(
                r'class="y_tit"\s+href="forum\.php\?mod=viewthread&amp;tid=(\d{1,10})(?:&amp;|")',
                body.decode("utf-8"),
            )
        )
    )


def read():
    with _lock:
        path = s.DATA / "ai4mat-public.json"
        try:
            cache = json.loads(path.read_bytes())
        except (OSError, ValueError):
            cache = {}
        rows = cache.get("rows", [])
        if rows and 0 <= time.time() - cache.get("checked", 0) < 3600:
            return rows
        seen = set(cache.get("seen", []))
        try:
            recent = discover(sources.fetch(LIST))
        except Exception:
            if rows:
                raise
            recent = []
        if not recent and rows:
            raise ValueError("转载目录暂不可用")
        queue = [i for i in dict.fromkeys(SEEDS + recent) if i not in seen][: sources.WX_LIMIT]

        def inspect(post):
            return parse(post, sources.fetch(THREAD + post))

        # Cache only attributed metadata and inspected IDs. Never save article bodies.
        completed = 0
        with ThreadPoolExecutor(max_workers=3) as pool:
            for post, task in [(p, pool.submit(inspect, p)) for p in queue]:
                try:
                    row = task.result()
                except Exception:
                    continue
                completed += 1
                seen.add(post)
                if row:
                    rows.append(row)
        if not rows or (queue and not completed):
            raise ValueError("未能核对转载来源")
        rows = sources.latest_wechat(rows)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(s.pack(dict(checked=time.time(), seen=sorted(seen), rows=rows)), encoding="utf-8")
        tmp.replace(path)
        return rows

"""Personal subscriptions to a single public WeChat RSS or Atom channel."""

import http.client
import ipaddress
import re
import socket
import ssl
import time
from contextlib import closing
from urllib.parse import parse_qs, urlsplit

from defusedxml import ElementTree as XML
from defusedxml.common import DefusedXmlException

from labbrief import store as s
from labbrief.feeds import sources, wxfeeds

_LIMIT = 2 * 1024 * 1024
_ADDRESS = re.compile(
    r"https://((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63})(?::443)?(/[\w./~-]*)?",
    re.ASCII | re.I,
)
_SECRET = re.compile(
    r"(?:^|[./_-])(?:token|secret|session|pass(?:word)?|api[-_]?key|bearer|auth)(?:[./_-]|$)"
    r"|(?:SCT|sk-|ghp_)[\w-]{8,}", re.I,
)


def _url(raw):
    if not s.PERSONAL:
        raise ValueError("仅限个人版使用")
    match = _ADDRESS.fullmatch(raw.strip()) if isinstance(raw, str) and len(raw) <= 2048 else None
    if not match or _SECRET.search(raw) or ".." in match[0].split("/"):
        raise ValueError("请使用不含登录信息、密钥或查询参数的公开 HTTPS 订阅地址")
    host = match[1].lower()
    if len(host) > 253 or host.endswith((".local", ".localhost", ".internal", ".lan", ".home.arpa")):
        raise ValueError("仅支持公网订阅地址")
    return "https://" + host + (match[2] or "/")


def _download(url):
    target = urlsplit(url)
    host = target.hostname
    try:
        # Pin the TCP connection to the checked address. Retain the domain for TLS and Host.
        choices = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        for *_, address in choices:
            ip = ipaddress.ip_address(address[0])
            if (not ip.is_global or ip.is_multicast or ip.is_reserved
                    or (ip.version == 6 and (ip.is_site_local or ip.sixtofour or ip.teredo))):
                raise ValueError("订阅地址必须指向公网服务器")
        if not choices:
            raise ValueError("未找到订阅服务器")
        family, kind, proto, _, address = choices[0]
        context = ssl.create_default_context()
        connection = http.client.HTTPSConnection(host, context=context)
        with socket.socket(family, kind, proto) as sock, closing(connection) as conn:
            sock.settimeout(7)
            sock.connect(address)
            conn.sock = context.wrap_socket(sock, server_hostname=host)
            headers = {"User-Agent": "LabBrief/1.0", "Connection": "close"}
            # Only built-in indexes can set a query. User feeds still pass through _url().
            path = target.path + ("?" + target.query if target.query else "")
            conn.request("GET", path, headers=headers)
            with conn.getresponse() as response:
                if response.status != 200:
                    raise ValueError("订阅源无法直接读取，请提供最终的公开 RSS 或 Atom 地址")
                body = bytearray()
                deadline = time.monotonic() + 12
                while chunk := response.read1(65536):
                    if len(body) + len(chunk) > _LIMIT or time.monotonic() > deadline:
                        raise ValueError("订阅内容超过 2 MiB 或读取超时")
                    body.extend(chunk)
                return bytes(body)
    except (OSError, http.client.HTTPException, UnicodeError):
        raise ValueError("无法安全读取订阅源，请检查地址、证书及网络") from None


def _read(url):
    body = _download(_url(url))
    try:
        root = XML.fromstring(body, forbid_dtd=True)
        if root.tag in ("feed", "{http://www.w3.org/2005/Atom}feed"):
            channel = root
        elif root.tag == "rss" and len(root.findall("channel")) == 1:
            channel = root.find("channel")
        else:
            raise ValueError
        name = sources.plain(channel.findtext("{*}title"))
        name = re.sub(r"^微信公众号\s*[-—:：]\s*", "", name).strip()[:100]
        rows = []
        accounts = set()
        for item in sources.rss(body, name, "paper", "wechat"):
            link = wxfeeds.article_link(item["url"])
            if not link:
                continue
            if biz := parse_qs(urlsplit(link).query).get("__biz"):
                accounts.add(biz[0])
            rows.append(dict(item, url=link))
    except (XML.ParseError, DefusedXmlException, LookupError, ValueError, OverflowError):
        raise ValueError("请检查订阅内容是否为有效的 RSS 或 Atom") from None
    if not name or not rows:
        raise ValueError("订阅源缺少频道名或可用的微信文章")
    if len(accounts) > 1:
        raise ValueError("发现多个公众号，请使用单个公众号的订阅地址")
    return name, next(iter(accounts), ""), sources.latest_wechat(rows)


def _name_key(name):
    return "".join(name.casefold().split())


def check_subscription(c, feed, name="", biz=""):
    if not s.enabled(c, "paper"):
        raise ValueError("请先开启专业论文板块")
    for saved, title, account in c.execute(
        """SELECT feed,w.name,r.biz FROM wx_subs w LEFT JOIN personal_wx_rss r USING(feed)
           WHERE w.uid=1 AND w.active"""
    ):
        if saved == feed or (biz and biz == account) or (name and _name_key(name) == _name_key(title)):
            raise ValueError("已订阅此公众号")


def subscribe(url, expected=""):
    url = _url(url)
    feed = "rss-" + s.sha(url)[:32]
    with s.db() as c:
        check_subscription(c, feed)
        builtins = wxfeeds.builtins(s.modules(c))
    name, biz, rows = _read(url)
    if expected and _name_key(expected) != _name_key(name):
        raise ValueError("订阅源的公众号名称与目录不一致，已取消添加")
    if any(_name_key(name) == _name_key(entry["name"]) for entry in builtins.values()):
        raise ValueError("该公众号已内置，请在信息源中管理")
    if biz:
        for key, account in wxfeeds.account_ids().items():
            if account == biz:
                existing = wxfeeds.catalog().get(key, name)
                raise ValueError(f"目录中已有此公众号，请直接搜索「{existing}」")
    with s.db() as c:
        c.execute("BEGIN IMMEDIATE")
        check_subscription(c, feed, name, biz)
        c.execute("""INSERT INTO personal_wx_rss(feed,url,biz) VALUES(?,?,?)
                     ON CONFLICT(feed) DO UPDATE SET biz=excluded.biz""", (feed, url, biz))
        c.execute("""INSERT INTO wx_subs(uid,feed,name,topic) VALUES(1,?,?,'paper')
                     ON CONFLICT(uid,feed) DO UPDATE SET name=excluded.name,active=1""", (feed, name))
        return dict(feed=feed, name=name, **wxfeeds.save_rows(c, feed, 1, rows))


def fetch(feed):
    if not s.PERSONAL or not re.fullmatch(r"rss-[0-9a-f]{32}", feed):
        raise ValueError("无效的订阅标识")
    with s.db() as c:
        saved = c.execute("""SELECT url,biz,name FROM personal_wx_rss JOIN wx_subs USING(feed)
                             WHERE uid=1 AND active AND feed=?""", (feed,)).fetchone()
    if not saved:
        raise ValueError("未订阅此公众号")
    url, previous, title = saved
    name, biz, rows = _read(url)
    # Short links carry no account ID. Use the channel title until an ID appears.
    same = biz == previous if biz and previous else _name_key(name) == _name_key(title)
    if not same:
        raise ValueError("订阅来源发生变化，已保留历史记录")
    if biz and not previous:
        with s.db() as c:
            c.execute("UPDATE personal_wx_rss SET biz=? WHERE feed=? AND biz=''", (biz, feed))
    return rows

"""Local operations. This CLI cannot push a message."""

import argparse
import sqlite3
import sys
from pathlib import Path

import labris
from labbrief import store as s
from labbrief.feeds.sources import SOURCES
from labbrief.recommendations import editor


def copy_database(source, target):
    """Only create a fresh file. Never overwrite a running DB or an existing backup."""
    if not source.is_file():
        raise ValueError("找不到备份或数据库")
    src = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        if src.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise ValueError("源数据库校验失败")
        tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"settings_lab", "users", "tokens", "evidence", "deliveries"} <= tables:
            raise ValueError("不是可恢复的研讯备份")
        if src.execute("SELECT mode FROM settings_lab").fetchone()[0] != s.mode():
            raise ValueError("不可跨演示、个人或课题组模式恢复")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.touch(exist_ok=False)
        dest = sqlite3.connect(target)
        try:
            src.backup(dest)
            with dest:
                dest.execute("DELETE FROM tokens")
                dest.execute("UPDATE switches SET enabled=0 WHERE code IN ('delivery','bot','summary')")
            if dest.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise ValueError("目标数据库校验失败")
        finally:
            dest.close()
    finally:
        src.close()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="op", required=True)
    sub.add_parser("init")
    sub.add_parser("serve").add_argument("--port", type=int, default=18763)
    sub.add_parser("invite").add_argument("name")
    for op in ("backup", "restore"):
        sub.add_parser(op).add_argument("file", type=Path)
    sub.add_parser("refresh").add_argument("codes", nargs="*")
    view = sub.add_parser("preview")
    who = view.add_mutually_exclusive_group(required=True)
    who.add_argument("--group", action="store_true")
    who.add_argument("--user")
    view.add_argument("--weekly", action="store_true")
    view.add_argument("--jsonl", action="store_true")
    args = cli.parse_args()
    if args.op == "backup":
        copy_database(s.DB, args.file)
        return
    if args.op == "restore":
        copy_database(args.file, s.DB)
        return
    s.init()
    if args.op == "init":
        print(s.DB)
    elif args.op == "serve":
        import uvicorn

        uvicorn.run(
            "server:app", host="127.0.0.1", port=args.port, proxy_headers=False, access_log=False
        )
    elif args.op == "invite":
        if s.mode() != "team":
            raise ValueError("请先设置 LAB_MODE=team")
        import server

        with s.db() as c:
            existing = c.execute(
                "SELECT id,admin,password FROM users WHERE active AND name=?", (args.name.strip(),)
            ).fetchone()
            if existing:
                if not existing["admin"] or existing["password"]:
                    raise ValueError("此账号已存在")
                print(s.temp_token(c, existing["id"], "invite", 86400))
            else:
                print(server.invite(c, args.name, True))
    elif args.op == "refresh":
        if not set(args.codes) <= set(SOURCES):
            raise ValueError("可用来源 " + ", ".join(SOURCES))
        editor.refresh(args.codes)
        with s.db() as c:
            for row in c.execute("SELECT code,attempted,count,error FROM health"):
                print(*row)
    elif args.op == "preview":
        with s.db() as c:
            uid = 0
            if args.user:
                member = c.execute(
                    "SELECT id FROM users WHERE active AND name=?", (args.user,)
                ).fetchone()
                if not member:
                    raise ValueError("成员不存在")
                uid = member[0]
            if args.weekly and not s.enabled(c, "weekly"):
                raise ValueError("周报已关闭")
            rows = editor.week(c, uid)["entries"] if args.weekly else editor.selection(c, uid)[0]
            body = "\n\n".join(editor.render(x, args.weekly) for x in rows)
            if args.jsonl:
                print(
                    labris.encode(
                        {
                            "date": str(s.now().date()),
                            "weekly": args.weekly,
                            "scope": "group" if not uid else "private",
                            "body": body,
                        },
                        "report",
                    )
                )
            else:
                print(body or "本期无内容")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except (OSError, ValueError, sqlite3.Error) as exc:
        sys.exit(str(exc))

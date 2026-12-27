"""Local team site. Scheduled sends require the admin switch and an allowed audience."""

import argparse
import os
import socket
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--preview", action="store_true", help="Use 18765 without a bot or scheduled tasks"
    )
    parser.add_argument(
        "--include-group", action="store_true", help="Also allow scheduled delivery to the paired group"
    )
    args = parser.parse_args()
    live = "0" if args.preview else "1"
    port = 18765 if args.preview else 18764
    root = Path(__file__).resolve().parent
    os.environ.update(
        LAB_HOME=str(root / "runtime"),
        LAB_MODE="team",
        LAB_JOBS=live,
        LAB_WEB_CATCHUP=live,
        LAB_TEAM_PREVIEW="1" if args.preview else "0",
        LAB_SEND=live,
        LAB_SEND_GROUP="1" if args.include_group else "0",
        LAB_BOT=live,
        LAB_HTTPS="0",
        LAB_LOCAL_SETUP=live,
        LAB_HOSTNAME="localhost",
    )
    import uvicorn

    import server
    from labbrief import store as s

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        # Bind before issuing a token so a second launch cannot invalidate it.
        sock.bind(("127.0.0.1", port))
        s.init()
        with s.db() as c:
            c.execute("BEGIN IMMEDIATE")
            first = c.execute(
                "SELECT id, name, password FROM users WHERE admin AND active ORDER BY id LIMIT 1"
            ).fetchone()
            if not args.preview and (not first or not first["password"]):
                name = first["name"] if first else "海洋"
                token = (
                    s.temp_token(c, first["id"], "invite", 86400)
                    if first
                    else server.invite(c, name, True)
                )
                file = s.DATA / "首次登录.txt"
                file.write_text(
                    f"研讯 · 本机课题组版\nhttp://127.0.0.1:18764/\n成员名为 {name}\n点击「持有邀请码？激活账号」，粘贴下一行并设置至少 10 位口令。\n{token}\n仅限管理员本人使用，24 小时有效，重新启动未激活的服务会换码。请勿转发。\n",
                    encoding="utf-8-sig",
                )
            admin_id = c.execute(
                "SELECT id FROM users WHERE admin AND active ORDER BY id LIMIT 1"
            ).fetchone()
            os.environ["LAB_DELIVERY_UIDS"] = (str(admin_id[0]) if admin_id else "") + (
                ",0" if args.include_group else ""
            )
        print(f"Lab Brief  http://127.0.0.1:{port}/", flush=True)
        config = uvicorn.Config(
            server.app, host="127.0.0.1", port=port, proxy_headers=False, access_log=False
        )
        uvicorn.Server(config).run(sockets=[sock])


if __name__ == "__main__":
    main()

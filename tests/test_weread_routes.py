"""Exercise the desktop WeRead API without opening a browser or using a live profile."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

import server
from labbrief import store as s
from labbrief.feeds import weread, weread_feed, weread_web


class WereadRouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        for ctx in (
            patch.dict(os.environ, LAB_MODE="personal", LAB_HOME=str(home), LAB_DESKTOP_TOKEN="offline",
                       LAB_WEB_CATCHUP="0", LAB_JOBS="0", LAB_BOT="0", LAB_SEND="0"),
            patch.multiple(s, DATA=home, DB=home / "personal.sqlite3", DEMO=False, PERSONAL=True),
            patch("requests.sessions.Session.send", side_effect=AssertionError("offline")),
        ):
            ctx.start()
            self.addCleanup(ctx.stop)
        s.init()
        self.api = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=server.app), base_url="http://127.0.0.1:18780",
            headers={"X-Lab": "1"},
        )
        self.addAsyncCleanup(self.api.aclose)
        self.assertEqual((await self.api.get("/desktop/start?token=offline")).status_code, 303)

    async def test_desktop_owner_and_same_origin_only(self):
        with patch.object(weread, "login") as login:
            path = "/api/weread/login"
            for headers in ({"X-Lab": ""}, {"origin": "https://example.org"}, {"host": "example.org"}):
                self.assertEqual((await self.api.post(path, headers=headers)).status_code, 403)
            with patch.dict(server.app.dependency_overrides, {server.user: lambda: {"id": 2}}):
                self.assertEqual((await self.api.post(path)).status_code, 403)
            with patch.object(s, "PERSONAL", False):
                self.assertEqual((await self.api.post(path)).status_code, 403)
            self.api.cookies.clear()
            self.assertEqual((await self.api.post(path)).status_code, 401)
            self.assertEqual((await self.api.get("/api/weread/status")).status_code, 401)
            login.assert_not_called()

    async def test_session_status_uses_public_fields_and_logout_requires_post(self):
        for action, state in (("status", "disconnected"), ("login", "connecting"), ("cancel", "disconnected"),
                              ("logout", "disconnected")):
            result = dict(state=state, message="", connected=False, available=True)
            path = "/api/weread/" + action
            with patch.object(weread, action, return_value=dict(result, private="internal")) as op:
                if action == "status":
                    response = await self.api.get(path)
                else:
                    self.assertEqual((await self.api.get(path)).status_code, 405)
                    response = await self.api.post(path, json={})
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.headers["cache-control"], "no-store")
                self.assertEqual(response.json(), result)
                op.assert_called_once_with()

    async def test_shelf_and_subscribe(self):
        account = {"id": "MP_WXS_1234567", "name": "城市研究"}
        with patch.object(weread, "accounts", return_value=[dict(account, private="internal")]) as accounts:
            self.assertEqual((await self.api.get("/api/weread/shelf")).status_code, 405)
            reply = await self.api.post("/api/weread/shelf", json={})
            self.assertEqual(reply.json(), {"accounts": [account]})
            accounts.assert_called_once_with()
        with patch.object(weread, "accounts", side_effect=weread_web.Expired()):
            reply = await self.api.post("/api/weread/shelf", json={})
            self.assertEqual(reply.status_code, 400)
            self.assertEqual(reply.json()["detail"], str(weread_web.Expired()))
        path = "/api/weread/subscribe"
        result = dict(feed="wr-1234567", name=account["name"], count=3, matched=1, error=None)
        with patch.object(weread_feed, "subscribe", return_value=result) as subscribe:
            for bad in (account, {"id": "123"}, {"id": "MP_WXS_1/2"}, {"id": 123}, {}):
                self.assertEqual((await self.api.post(path, json=bad)).status_code, 422)
            reply = await self.api.post(path, json={"id": account["id"]})
            self.assertEqual(reply.json(), result)
            subscribe.assert_called_once_with(account["id"])
            for error in (ValueError("已订阅此公众号"), weread.Unavailable("微信读书暂时无法读取")):
                subscribe.side_effect = error
                reply = await self.api.post(path, json={"id": account["id"]})
                self.assertEqual(reply.status_code, 400)
                self.assertEqual(reply.json()["detail"], str(error))

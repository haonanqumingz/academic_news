"""Personal desktop data actions. The client never supplies a path or a command."""
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, StrictBool

from labbrief import personal_backup, store as s
from labbrief.feeds import weread
from labbrief.routes import backups

router = APIRouter(prefix="/api/data")
WORDS = {"reset": "恢复默认设置", "clear": "清空个人数据", "uninstall": "彻底卸载",
         "purge": "卸载并删除数据"}


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["reset", "clear", "uninstall", "purge"]
    confirm: StrictBool
    phrase: str


@router.post("/trial")
def trial(request: Request):
    launch = getattr(request.app.state, "start_trial", None)
    if not launch or s.trial():
        raise HTTPException(403, "请在个人版主窗口打开体验模式。")
    backups._run(launch)
    return {"ok": True}


@router.post("/manage")
async def manage(request: Request, form: Action):
    if s.trial() or not form.confirm or form.phrase != WORDS[form.action]:
        raise HTTPException(400, "请核对操作并输入完整确认文字。")
    action = form.action
    finish = getattr(request.app.state, "finish_data", None)
    if action != "reset" and finish is None:
        raise HTTPException(403, "请在 Windows 个人版主窗口操作。")
    backups.ensure_idle()
    if weread.status()["state"] == "connecting":
        raise HTTPException(409, "请先完成或取消微信读书登录。")
    personal_backup.restoring = True
    closing = False
    try:
        if action == "reset":
            name = await run_in_threadpool(backups._run, personal_backup.reset_subscriptions)
            request.app.state.learning_preview = None
            return {"backup": name}
        # Native confirmation and shutdown are desktop-owned. Deletion happens only
        # after the server, all SQLite connections and the desktop log are closed.
        await run_in_threadpool(backups._run, finish, action)
        closing = True
        return {"closing": True}
    finally:
        if not closing:
            personal_backup.restoring = False

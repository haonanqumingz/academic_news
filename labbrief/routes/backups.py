"""Local-only backup endpoints. The caller installs the personal owner dependency."""

import sqlite3

from fastapi import APIRouter, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from labbrief import personal_backup as backups, store as s
from labbrief.papers import paper_actions
from labbrief.recommendations import editor

router = APIRouter(prefix="/api/backups")
_active = 0


class PersonalRequests:
    """Count a request through its Starlette background tasks, not just response headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        global _active
        if not s.PERSONAL or scope["type"] != "http" or scope["path"].startswith("/assets/"):
            return await self.app(scope, receive, send)
        if backups.restoring:
            return await JSONResponse({"detail": "正在恢复数据，请稍候。"}, 409)(scope, receive, send)
        _active += 1
        try:
            await self.app(scope, receive, send)
        finally:
            _active -= 1


class Restore(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=100)
    confirm: StrictBool


def _run(operation, *args):
    try:
        return operation(*args)
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(409, "操作未完成，请检查文件、可用空间和目录权限。当前资料未被覆盖。") from exc


@router.get("")
def inventory():
    return _run(backups.inventory)


@router.post("")
def create():
    return {"name": _run(backups.create)}


@router.post("/folder")
def folder(request: Request):
    show = getattr(request.app.state, "open_backups", None)
    if not show:
        raise HTTPException(400, "请在 Windows 个人版中打开备份文件夹。")
    _run(show)
    return {"ok": True}


def ensure_idle():
    if _active != 1 or backups.restoring or backups.working() or editor.is_enriching(1) or editor.lock.locked():
        raise HTTPException(409, "后台仍在处理数据，请稍后再试。")


@router.post("/restore")
async def restore(form: Restore, request: Request):
    if not form.confirm:
        raise HTTPException(400, "请先确认恢复。")
    ensure_idle()
    backups.restoring = True
    try:
        rollback = await run_in_threadpool(_run, backups.restore, form.name)
        # Old download choices and Zotero proposals refer to pre-restore IDs.
        request.app.state.papers = paper_actions.PaperChoices()
        request.app.state.learning_preview = None
        return {"rollback": rollback}
    finally:
        backups.restoring = False

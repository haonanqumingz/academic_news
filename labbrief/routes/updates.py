"""Install only on explicit request from the authenticated local desktop."""
from threading import Lock
from typing import Literal

import requests
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StrictBool

from labbrief import updates, personal_backup
from labbrief.recommendations import editor

router = APIRouter(prefix="/api/updates")
lock = Lock()


class Install(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: str
    route: Literal["mirror", "github"]
    confirm: StrictBool


@router.post("/check")
def check(request: Request):
    return dict(updates.check(), desktop=hasattr(request.app.state, "upgrade"))


@router.post("/install")
def install(form: Install, request: Request):
    if not form.confirm or not hasattr(request.app.state, "upgrade"):
        raise HTTPException(400, "请在 Windows 个人版中确认安装。")
    if not lock.acquire(blocking=False):
        raise HTTPException(409, "正在下载更新。")
    try:
        info = updates.check()
        if not info["available"] or info["version"] != form.version:
            raise ValueError("版本已变化，请重新检查更新。")
        if personal_backup.restoring or personal_backup.working() or editor.lock.locked() or editor.is_enriching(1):
            raise ValueError("正在处理文献或备份，请稍后再试。")
        request.app.state.upgrade(info, form.route)
        return {"ok": True}
    except (requests.RequestException, OSError):
        raise HTTPException(400, "下载或保存失败，请切换线路并确认程序目录可写。") from None
    finally:
        lock.release()

"""Per-user LLM API configuration and multi-provider adapter.

Each member brings their own API key (DeepSeek, Qwen, GLM, ModelScope, Kimi,
OpenRouter, OpenAI, Gemini, Claude, MiMo, local Ollama, or any third-party
OpenAI/Claude/Gemini-compatible relay). Credentials are stored per user outside
team.sqlite3 so backups never export keys and members never share quotas.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import requests

import store as s

PROVIDERS: dict[str, dict[str, Any]] = {
    "deepseek": {
        "name": "DeepSeek",
        "baseUrl": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "protocol": "openai",
        "regUrl": "https://platform.deepseek.com/api_keys",
        "requireKey": True,
    },
    "hunyuan": {
        "name": "腾讯混元 (Hunyuan)",
        "baseUrl": "https://api.hunyuan.cloud.tencent.com/v1",
        "model": "hunyuan-turbos-latest",
        "models": ["hunyuan-turbos-latest", "hunyuan-t1-latest", "hunyuan-lite"],
        "protocol": "openai",
        "regUrl": "https://console.cloud.tencent.com/hunyuan/api-key",
        "requireKey": True,
    },
    "qwen": {
        "name": "通义千问 (DashScope)",
        "baseUrl": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "models": ["qwen-plus", "qwen-turbo", "qwen-max", "qwen3-32b"],
        "protocol": "openai",
        "regUrl": "https://bailian.console.aliyun.com/",
        "requireKey": True,
    },
    "zhipu": {
        "name": "智谱 AI (GLM)",
        "baseUrl": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4-flash",
        "models": ["glm-4-flash", "glm-4-plus", "glm-5-turbo"],
        "protocol": "openai",
        "regUrl": "https://open.bigmodel.cn/usercenter/apikeys",
        "requireKey": True,
    },
    "modelscope": {
        "name": "ModelScope (魔搭)",
        "baseUrl": "https://api-inference.modelscope.cn/v1",
        "model": "Qwen/Qwen3-32B",
        "models": [
            "Qwen/Qwen3-32B",
            "Qwen/Qwen3-235B-A22B",
            "deepseek-ai/DeepSeek-V3.1",
            "deepseek-ai/DeepSeek-R1-0528",
        ],
        "protocol": "openai",
        "regUrl": "https://modelscope.cn/my/myaccesstoken",
        "requireKey": True,
    },
    "kimi": {
        "name": "Moonshot (Kimi)",
        "baseUrl": "https://api.moonshot.cn/v1",
        "model": "kimi-k2-0711-preview",
        "models": ["kimi-k2-0711-preview", "moonshot-v1-8k", "moonshot-v1-32k"],
        "protocol": "openai",
        "regUrl": "https://platform.moonshot.cn/console/api-keys",
        "requireKey": True,
    },
    "openrouter": {
        "name": "OpenRouter",
        "baseUrl": "https://openrouter.ai/api/v1",
        "model": "openrouter/auto",
        "models": ["openrouter/auto", "deepseek/deepseek-chat", "google/gemini-2.5-flash"],
        "protocol": "openai",
        "regUrl": "https://openrouter.ai/settings/keys",
        "requireKey": True,
    },
    "openai": {
        "name": "OpenAI / 兼容",
        "baseUrl": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "models": ["gpt-4o-mini", "gpt-4.1-mini", "gpt-5-mini"],
        "protocol": "openai",
        "regUrl": "https://platform.openai.com/api-keys",
        "requireKey": True,
    },
    "gemini": {
        "name": "Google Gemini",
        "baseUrl": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-flash",
        "models": ["gemini-2.5-flash", "gemini-2.5-pro"],
        "protocol": "openai",
        "regUrl": "https://aistudio.google.com/apikey",
        "requireKey": True,
    },
    "claude": {
        "name": "Claude (Anthropic)",
        "baseUrl": "https://api.anthropic.com",
        "model": "claude-haiku-4-5",
        "models": ["claude-haiku-4-5", "claude-sonnet-4-6"],
        "protocol": "claude",
        "regUrl": "https://console.anthropic.com/settings/keys",
        "requireKey": True,
    },
    "mimo": {
        "name": "小米 MiMo",
        "baseUrl": "https://api.xiaomimimo.com/v1",
        "model": "mimo-v2-flash",
        "models": ["mimo-v2-flash"],
        "protocol": "mimo",
        "regUrl": "https://mimo.mi.com/platform",
        "requireKey": True,
    },
    "ollama": {
        "name": "本地 Ollama",
        "baseUrl": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
        "models": ["qwen2.5:7b", "qwen3:8b", "deepseek-r1:8b"],
        "protocol": "openai",
        "regUrl": "https://ollama.com/",
        "requireKey": False,
    },
    "custom": {
        "name": "自定义 / 第三方中转",
        "baseUrl": "",
        "model": "",
        "models": [],
        "protocol": "openai",
        "regUrl": "",
        "requireKey": True,
    },
}

PROTOCOLS = {"openai", "claude", "gemini", "mimo"}


def _path(uid: int) -> Path:
    return s.DATA / "llm" / f"user-{int(uid)}.json"


def _mask_key(key: str) -> str:
    key = (key or "").strip()
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return key[:4] + "…" + key[-4:]


def _validate_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    u = urlsplit(url)
    if (
        not url
        or u.username is not None
        or u.password is not None
        or not u.hostname
        or not (
            u.scheme == "https"
            or (u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1"))
        )
    ):
        raise ValueError("API 地址要求 HTTPS，或本机回环 HTTP（如 Ollama http://127.0.0.1:11434/v1）")
    return url


def load_config(uid: int) -> dict[str, Any] | None:
    if not uid:
        return None
    p = _path(uid)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data.get("baseUrl") or not data.get("model"):
            return None
        return data
    except Exception:
        return None


def configured(uid: int) -> bool:
    cfg = load_config(uid)
    if not cfg:
        return False
    preset = PROVIDERS.get(cfg.get("provider", "custom"), PROVIDERS["custom"])
    require_key = preset.get("requireKey", True) and not cfg["baseUrl"].startswith("http://127.0.0.1") and not cfg["baseUrl"].startswith("http://localhost")
    return bool(cfg.get("apiKey")) or not require_key


def public_config(uid: int) -> dict[str, Any]:
    cfg = load_config(uid) or {}
    return {
        "configured": configured(uid),
        "provider": cfg.get("provider", "deepseek"),
        "baseUrl": cfg.get("baseUrl", PROVIDERS["deepseek"]["baseUrl"]),
        "model": cfg.get("model", PROVIDERS["deepseek"]["model"]),
        "protocol": cfg.get("protocol", "openai"),
        "autoDaily": bool(cfg.get("autoDaily", True)),
        "keyHint": _mask_key(cfg.get("apiKey", "")),
        "updatedAt": int(cfg.get("updatedAt") or 0),
        "providers": PROVIDERS,
    }


def save_config(
    uid: int,
    *,
    provider: str,
    base_url: str,
    model: str,
    api_key: str = "",
    protocol: str = "",
    auto_daily: bool = True,
) -> dict[str, Any]:
    if not uid:
        raise ValueError("仅支持为个人账号配置模型 API")
    provider = (provider or "custom").strip().lower()
    if provider not in PROVIDERS:
        raise ValueError("不支持的模型提供商")
    preset = PROVIDERS[provider]
    base_url = _validate_url(base_url or preset["baseUrl"])
    model = (model or preset["model"]).strip()[:160]
    if not model:
        raise ValueError("请填写模型名称")
    proto = (protocol or preset["protocol"]).strip().lower()
    if provider != "custom":
        proto = preset["protocol"]
    if proto not in PROTOCOLS:
        raise ValueError("不支持的接口协议")

    existing = load_config(uid) or {}
    key = (api_key or "").strip()
    if not key:
        # Keep existing key only when updating the same provider/baseUrl; otherwise require new key if needed.
        if existing.get("provider") == provider and existing.get("baseUrl") == base_url:
            key = str(existing.get("apiKey") or "")
    is_local = urlsplit(base_url).hostname in ("127.0.0.1", "localhost", "::1")
    if preset.get("requireKey", True) and not is_local and not key:
        raise ValueError("请填写 API Key")

    record = {
        "provider": provider,
        "baseUrl": base_url,
        "model": model,
        "protocol": proto,
        "apiKey": key,
        "autoDaily": bool(auto_daily),
        "updatedAt": int(time.time()),
    }
    p = _path(uid)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)
    return public_config(uid)


def clear_config(uid: int) -> dict[str, Any]:
    try:
        _path(uid).unlink(missing_ok=True)
    except OSError:
        pass
    return public_config(uid)


def _endpoint_for(base_url: str, protocol: str, model: str) -> str:
    base = base_url.rstrip("/")
    if protocol in ("openai", "mimo"):
        if base.endswith("/chat/completions"):
            return base
        return base + "/chat/completions"
    if protocol == "claude":
        if base.endswith("/messages"):
            return base
        if base.endswith("/v1"):
            return base + "/messages"
        return base + "/v1/messages"
    if protocol == "gemini":
        if ":generateContent" in base:
            return base
        return f"{base}/models/{model}:generateContent"
    raise ValueError("不支持的接口协议")


def _thinking_disable_extra(model: str, protocol: str) -> dict[str, Any]:
    if protocol != "openai":
        return {}
    m = model.lower()
    if re.search(r"deepseek-(?:v4|flash)", m):
        return {"thinking": {"type": "disabled"}}
    if re.search(r"qwen3", m):
        return {"enable_thinking": False}
    return {}


def chat(
    cfg: dict[str, Any],
    system_prompt: str,
    user_content: str,
    *,
    timeout: float = 60.0,
    fast: bool = False,
) -> str:
    base_url = _validate_url(cfg.get("baseUrl", ""))
    model = str(cfg.get("model") or "").strip()
    protocol = str(cfg.get("protocol") or "openai").strip().lower()
    api_key = str(cfg.get("apiKey") or "").strip()
    if not model:
        raise ValueError("未配置模型名称")

    endpoint = _endpoint_for(base_url, protocol, model)
    headers = {"Content-Type": "application/json"}
    params = None
    extra = _thinking_disable_extra(model, protocol) if fast else {}

    if protocol == "openai":
        if api_key:
            headers["Authorization"] = "Bearer " + api_key
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            **extra,
        }
    elif protocol == "mimo":
        if api_key:
            headers["api-key"] = api_key
        body = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
    elif protocol == "claude":
        if api_key:
            headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
        body = {
            "model": model,
            "max_tokens": 1024,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_content}],
        }
    elif protocol == "gemini":
        if api_key:
            params = {"key": api_key}
        body = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_content}]}],
        }
    else:
        raise ValueError("不支持的接口协议")

    try:
        r = requests.post(
            endpoint,
            headers=headers,
            params=params,
            json=body,
            timeout=(6, timeout),
            allow_redirects=False,
        )
        if r.status_code == 400 and extra:
            for k in extra:
                body.pop(k, None)
            r = requests.post(
                endpoint,
                headers=headers,
                params=params,
                json=body,
                timeout=(6, timeout),
                allow_redirects=False,
            )
    except requests.RequestException as exc:
        raise ValueError(f"连接模型接口失败：{exc}") from exc

    if r.status_code in (401, 403):
        raise ValueError("模型 API Key 无效或无权限，请检查配置")
    if r.status_code == 429:
        raise ValueError("模型接口触发限流或额度不足，请稍后再试")
    if not r.ok:
        detail = ""
        try:
            payload = r.json()
            err = payload.get("error")
            if isinstance(err, dict):
                detail = str(err.get("message") or "")
            elif isinstance(err, str):
                detail = err
        except ValueError:
            detail = r.text[:160]
        raise ValueError(f"模型接口返回 HTTP {r.status_code}" + (f"：{detail[:120]}" if detail else ""))

    try:
        data = r.json()
    except ValueError as exc:
        raise ValueError("模型接口返回非 JSON 数据") from exc

    text = ""
    if protocol in ("openai", "mimo"):
        choices = data.get("choices") or []
        if choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            text = str(msg.get("content") or "")
    elif protocol == "claude":
        parts = data.get("content") or []
        text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict) and p.get("type") == "text")
    elif protocol == "gemini":
        cands = data.get("candidates") or []
        if cands and isinstance(cands[0], dict):
            parts = (cands[0].get("content") or {}).get("parts") or []
            text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))

    # Strip <think>...</think> blocks if a reasoning model emits inline tags.
    text = re.sub(r"<think>[\s\S]*?</think>", "", text, flags=re.I).strip()
    if not text:
        raise ValueError("模型返回空结果")
    return text[:4000]


def test_connection(uid: int) -> dict[str, Any]:
    cfg = load_config(uid)
    if not cfg or not configured(uid):
        raise ValueError("请先保存你的模型 API 配置")
    t0 = time.monotonic()
    reply = chat(cfg, "你是连通性测试助手。", "请仅回复：OK", timeout=20.0)
    ms = int((time.monotonic() - t0) * 1000)
    return {"ok": True, "ms": ms, "model": cfg["model"], "reply": reply[:40]}

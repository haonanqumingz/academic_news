import { esc, icon, tag } from "./ui.js";
import { wxNameKey } from "./wechat-finder.js";

const labels = {
  disconnected: "未登录", connecting: "等待扫码", connected: "已登录",
  expired: "登录已失效", unsupported: "暂不可用", error: "连接异常",
};

function controls({ state, message, available, connected }) {
  const waiting = state === "connecting";
  const ready = connected && state === "connected";
  const detail = state === "unsupported" ? "本设备暂不支持微信读书同步，可继续使用公开目录和 RSS。" :
    waiting ? "请在新打开的浏览器窗口用微信扫码，确认登录微信读书。" :
    ready ? "只同步已订阅的公众号。登录失效后，请在这里重新扫码。" :
    "可从书架选择公众号。扫码后登录信息仅保存在本机，失效时需重新扫码。";
  const [action, label] = waiting ? ["cancel", "取消登录"] : ready ? ["shelf", "从书架导入"] :
    state === "disconnected" ? ["login", "扫码登录"] : ["login", "重新扫码"];
  return `<div class="wr-info">
      <div class="row wrap"><h2>微信读书</h2>${tag(labels[state] || "状态未知", ready ? "ok" : state === "expired" || state === "error" ? "warn" : "")}</div>
      <p class="fine" role="status">${esc(message && !ready && state !== "disconnected" ? message : detail)}</p>
    </div>
    <div class="row wrap">
      ${available ? `<button type="button" class="btn ghost" data-wr="${action}">${icon(ready ? "library" : waiting ? "cross" : "wechat")}${label}</button>` : ""}
      ${!waiting && (connected || state === "expired") ? '<button type="button" class="text-link" data-wr="logout">退出登录</button>' : ""}
    </div>`;
}

export function mountWeread(panel, tools) {
  const { api, modal } = tools;
  let timer, lastControls, revision = 0;

  async function update(action = "status", openAfterLogin = false) {
    if (!panel.isConnected) return;
    clearTimeout(timer);
    const current = ++revision;
    if (action !== "status") panel.querySelectorAll("button").forEach((b) => b.disabled = true);
    try {
      const result = await api("weread/" + action, action === "status" ? undefined : {});
      if (!panel.isConnected || revision !== current) return;
      const next = controls(result);
      if (lastControls !== next || action !== "status") panel.innerHTML = next;
      lastControls = next;
      if (result.state === "connecting") {
        timer = setTimeout(() => update("status", openAfterLogin), 1500);
      } else if (openAfterLogin && result.state === "connected" && !modal.open) {
        openShelf(tools, update);
      }
    } catch (err) {
      if (!panel.isConnected || revision !== current) return;
      lastControls = null;
      panel.innerHTML = `<div class="wr-info"><h2>微信读书</h2><p class="fine" role="alert">${esc(err.message)}</p></div>
        <button type="button" class="btn ghost" data-wr="status">刷新状态</button>`;
    }
  }

  panel.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-wr]");
    if (!button || button.disabled) return;
    const action = button.dataset.wr;
    if (action === "shelf") return openShelf(tools, update);
    if (action === "logout" && !confirm("删除本机保存的微信读书登录信息？书架来源将暂停同步，已有订阅和文章会保留。")) return;
    update(action, action === "login");
  });
  update();
}

function openShelf({ api, reload, show, modal, toast, wechat }, update) {
  show("从微信读书导入", `<div class="wx-finder wr-shelf">
    <p class="wx-hint">先在微信读书中把公众号加入书架，再在这里选择要同步的公众号。</p>
    <div class="wx-input"><span class="wx-glyph">${icon("search")}</span>
      <input class="wx-query" type="search" aria-label="筛选书架公众号" placeholder="输入书架里的公众号名称" autocomplete="off" maxlength="120">
    </div>
    <div class="wx-notice" role="status"></div>
    <div class="wx-matches" aria-live="polite"></div>
    <div class="wx-directory"><span class="wx-count"></span>
      <button type="button" class="text-link" data-wr="refresh">刷新书架</button></div>
    <p class="wx-hint">晨报按科研兴趣筛选。请在「论文订阅」开启「公众号精选」，在「微信推送」勾选「随微信晨报附上公众号精选」和「包含我订阅的公众号」。</p>
  </div>`);
  const panel = modal.querySelector(".wr-shelf");
  const field = panel.querySelector("input");
  const notice = panel.querySelector(".wx-notice");
  const results = panel.querySelector(".wx-matches");
  const count = panel.querySelector(".wx-count");
  let accounts = [], pending = false;

  function render() {
    const needle = wxNameKey(field.value);
    const found = accounts.filter(({ name }) => wxNameKey(name).includes(needle));
    const { subscriptions, builtins } = wechat();
    count.textContent = `匹配 ${found.length} / ${accounts.length} 个公众号`;
    results.innerHTML = found.map(({ id, name }) => {
      const feed = id.replace(/^MP_WXS_/, "wr-");
      const followed = subscriptions.some((row) => row.feed === feed || wxNameKey(row.name) === wxNameKey(name));
      const builtin = Object.values(builtins || {}).find((row) => row.name === name);
      return `<div class="wx-result between">
        <div class="wx-candidate"><strong>${esc(name)}</strong></div>
        ${followed ? tag("已订阅", "ok") : builtin ? tag(builtin.active ? "已内置" : "内置未启用") :
          `<button type="button" class="btn" data-wr-follow="${esc(id)}" aria-label="订阅${esc(name)}">订阅</button>`}
      </div>`;
    }).join("") || `<p class="sub">${accounts.length ? "没有匹配的公众号，试试其他名称。" : "书架中还没有可导入的公众号。"}</p>`;
  }

  async function run(id) {
    if (pending) return;
    pending = true;
    field.readOnly = true;
    panel.querySelectorAll("button").forEach((b) => b.disabled = true);
    notice.textContent = id ? "正在订阅并同步…" : "正在读取书架中的公众号…";
    try {
      if (id) {
        const r = await api("weread/subscribe", { id });
        let message = r.error ? "已订阅，同步失败 · " + r.error : "已订阅";
        if (!r.error && r.count != null) message += `，已同步 ${r.count} 篇`;
        if (!r.error && r.matched != null) message += `，符合兴趣 ${r.matched} 篇`;
        try { await reload(); } catch { message += "。列表刷新失败，请稍后刷新。"; }
        if (!panel.isConnected) return toast(message);
        notice.textContent = message;
      } else {
        const data = await api("weread/shelf", {});
        if (!panel.isConnected) return;
        accounts = data.accounts;
        notice.textContent = "";
      }
      render();
      field.focus({ preventScroll: true });
    } catch (err) {
      if (panel.isConnected) notice.textContent = err.message;
      else if (id) toast(err.message);
      update();
    } finally {
      field.readOnly = false;
      panel.querySelectorAll("button").forEach((b) => b.disabled = false);
      pending = false;
    }
  }
  field.addEventListener("input", render);
  field.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && !event.isComposing) {
      event.preventDefault();
      modal.close();
    }
  });
  panel.addEventListener("click", (event) => {
    const button = event.target.closest("button");
    if (button) run(button.dataset.wrFollow);
  });
  run();
}

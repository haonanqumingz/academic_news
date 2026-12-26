"use strict";
const $ = (s) => document.querySelector(s),
  $$ = (s) => Array.from(document.querySelectorAll(s)),
  root = $("#root"),
  modal = $("#modal");

const titles = { paper: "专业论文", ai: "AI 新闻" },
  routes = {
    home: "我的晨报",
    library: "全部资讯",
    wechat: "公众号",
    group: "群内推荐",
    saved: "我的收藏",
    shared: "我的分享",
    week: "每周回顾",
    prefs: "订阅设置",
    log: "往期与投递",
    admin: "管理后台",
  };

let db,
  view = location.hash === "#wechat" ? "wechat" : "home",
  topic = "all",
  term = "",
  limit = 15,
  team = false,
  timer,
  draft,
  risText = "",
  weekData,
  feedMode = "all",
  busy = false,
  activeEdition = null,
  dateMenuOpen = false;

const FONT_MODES = [
  ["standard", "标准"],
  ["large", "大号"],
  ["extra", "特大"],
];
let fontSizeMode = localStorage.getItem("lab_brief_font_size") || "standard";
if (!FONT_MODES.some(([k]) => k === fontSizeMode)) fontSizeMode = "standard";
document.documentElement.dataset.fontSize = fontSizeMode;

function fontSizeLabel() {
  return (FONT_MODES.find(([k]) => k === fontSizeMode) || FONT_MODES[0])[1];
}

function cnDateParts(iso) {
  if (!iso || iso.length < 10) return { md: "今日", wd: "" };
  const [y, m, d] = iso.slice(0, 10).split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  const wds = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
  return { md: `${m}月${d}日`, wd: wds[dt.getDay()] || "" };
}

function recentFourteenDays(baseIso) {
  const base = baseIso && baseIso.length >= 10 ? baseIso.slice(0, 10) : new Date().toISOString().slice(0, 10);
  const [y, m, d] = base.split("-").map(Number);
  const out = [];
  for (let i = 0; i < 14; i++) {
    const dt = new Date(y, m - 1, d - i);
    const iso = `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
    out.push({ iso, ...cnDateParts(iso) });
  }
  return out;
}

function columnFor(o) {
  if (o.topic === "ai") return "ai";
  const src = String(o.source || "");
  if (src.startsWith("联网检索") || o.wx || o.type === "clue") return "news";
  if (o.preprint || /arxiv/i.test(src) || /^arXiv:/i.test(String(o.journal || ""))) return "arxiv";
  return "journal";
}

function groupIntoColumns(items) {
  const defs = [
    ["journal", "顶刊正式发表"],
    ["news", "高校新闻与公众号"],
    ["arxiv", "arXiv 一手前沿"],
    ["ai", "AI 前沿动态"],
  ];
  const map = new Map(defs.map(([k, label]) => [k, { key: k, label, items: [] }]));
  for (const o of items) {
    const k = columnFor(o);
    (map.get(k) || map.get("journal")).items.push(o);
  }
  return [...map.values()].filter((g) => g.items.length > 0);
}

const esc = (x) =>
  String(x ?? "").replace(
    /[&<>"']/g,
    (s) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[s],
  );

const paths = {
  wechat: "M3 4h18v13H9l-5 4v-4H3zM7 9h10M7 13h6",
  home: "M3 18h18M6 21h12M12 3v3M3 7l2 2M21 7l-2 2M2 14h2m16 0h2M7 15a5 5 0 0 1 10 0",
  library: "M4 4h6v16H4zM14 5l4-1 3 15-4 1zM5 8h4",
  saved: "M6 3h12v18l-6-4-6 4z",
  shared:
    "M4 12a3 3 0 1 0 6 0 3 3 0 1 0-6 0M14 5a3 3 0 1 0 6 0 3 3 0 1 0-6 0M14 19a3 3 0 1 0 6 0 3 3 0 1 0-6 0M10 10l4-3m-4 7 4 3",
  week: "M4 6h16v15H4zM8 3v5m8-5v5M4 11h16m-12 5h3m3 0h2",
  prefs: "M3 6h4m4 0h10M3 12h11m4 0h3M3 18h4m4 0h10M7 4h4v4H7zm7 6h4v4h-4zm-7 6h4v4H7z",
  log: "M21 12a9 9 0 1 1-9-9 9 9 0 0 1 9 9M12 7v5l3 2",
  group: "M6 21v-2a5 5 0 0 1 10 0v2M7 7a4 4 0 1 0 8 0 4 4 0 1 0-8 0m11-2a3 3 0 0 1 0 6m1 4q3 1 3 5",
  admin: "M3 3h7v7H3zm11 0h7v7h-7zM3 14h7v7H3zm11 0h7v7h-7z",
  search: "M3 10a7 7 0 1 0 14 0 7 7 0 1 0-14 0m12 5 6 6",
  plus: "M12 4v16M4 12h16",
  arrow: "M4 12h16m-6-6 6 6-6 6",
  up: "M5 19 19 5M7 5h12v12",
  menu: "M3 6h18M3 12h18M3 18h18",
  cross: "M5 5l14 14M5 19 19 5",
  star: "M9 4q0 8 8 8-8 0-8 8 0-8-8-8 8 0 8-8M19 2v6m-3-3h6",
  paper: "M5 3h10l4 4v14H5zM14 3v5h5M8 12h8m-8 4h6",
  ai: "M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3m14-6h3m-3 6h3",
  world: "M3 12a9 9 0 1 0 18 0 9 9 0 1 0-18 0M3 12h18M12 3q-8 9 0 18 8-9 0-18",
  upload: "M12 16V3m-6 6 6-6 6 6M4 15v6h16v-6",
  down: "M12 3v13m-6-6 6 6 6-6M4 16v5h16v-5",
  sync: "M21 10A9 9 0 0 0 5 6L3 9m0-6v6h6M3 14a9 9 0 0 0 16 4l2-3m0 6v-6h-6",
  more: "M5 12h.2m6.7 0h.2m6.7 0h.2",
};

const icon = (k) =>
  `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${k === "more" ? 3.5 : 1.7}" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[k]}"/></svg>`;

const btn = (action, label, ic = "", cls = "btn") =>
  `<button type="button" class="${cls}" data-act="${action}" title="${esc(label)}" aria-label="${esc(label)}">${ic ? icon(ic) : ""}<span>${esc(label)}</span></button>`;

const brand = `<div class="brand"><img class="brand-seal" alt="" src="/assets/mark.svg"><div class="brand-text"><strong class="brand-name">研讯</strong><small class="brand-sub">LAB BRIEF</small></div></div>`;

const tag = (t, cls = "") => `<span class="tag ${cls}">${esc(t)}</span>`;

const rubric = (t) => `<span class="rubric topic-${t}">${titles[t]}</span>`;

const ext = (url, label = "阅读原文") =>
  /^https?:\/\//i.test(url)
    ? `<a class="ext-link" rel="noreferrer noopener" target="_blank" href="${esc(url)}">${esc(label)}${icon("up")}</a>`
    : "";

const date = (s) => esc((s || "").slice(0, 16).replace("T", " "));
const shortDate = (s) => esc((s || "").slice(0, 10));
const checked = (v) => (v ? "checked" : "");
const toggle = (key, label, on, aria = "") =>
  `<label class="toggle"><input type="checkbox" data-toggle="${key}" ${checked(on)}${aria ? ` aria-label="${esc(aria)}"` : ""}>${label ? `<span>${esc(label)}</span>` : ""}</label>`;

const empty = (title, more = "") =>
  `<div class="empty"><div class="empty-mark">§</div><p>${esc(title)}</p>${more}</div>`;

function show(title, html, kicker = "") {
  if ($("#toast")) document.body.append($("#toast"));
  modal.innerHTML = `<div class="modal-head"><div>${kicker ? `<div class="modal-kicker">${esc(kicker)}</div>` : ""}<h2>${esc(title)}</h2></div>${btn("close", "关闭", "cross", "icon-btn only")}</div><div class="modal-body stack">${html}</div>`;
  if (!modal.open) modal.showModal();
  modal.scrollTop = 0;
}

function toast(t) {
  const e = $("#toast");
  (modal.open ? modal : document.body).append(e);
  e.textContent = t;
  clearTimeout(timer);
  timer = setTimeout(() => {
    e.textContent = "";
    document.body.append(e);
  }, 3800);
}

modal.addEventListener("close", () => {
  const e = $("#toast");
  if (e) document.body.append(e);
  if (!modal.open) modal.replaceChildren();
});

modal.addEventListener("click", (e) => {
  if (e.target === modal) modal.close();
});

async function api(path, data) {
  const r = await fetch("/api/" + path, {
    method: data === undefined ? "GET" : "POST",
    headers: { "X-Lab": "1", "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  let val;
  try {
    val = await r.json();
  } catch {
    throw Error("服务未响应，请检查本地服务");
  }
  if (!r.ok) {
    if (r.status === 401 && path !== "login") {
      modal.close();
      login();
    }
    throw Error(typeof val.detail === "string" ? val.detail : "输入不符合要求，请检查后重试");
  }
  return val;
}

const get = (id) => db.items.find((i) => i.id === Number(id));
const pref = () => (team ? db.groupRules : db.rules);
const topicList = () => Object.keys(titles).filter((k) => db.modules[k]);
const mine = () => db.personal.map((r) => ({ ...get(r.id), reason: r.reason }));

function formatToday() {
  if (!db?.time) return "";
  return new Date(db.time).toLocaleDateString("zh-CN", {
    year: "numeric",
    month: "long",
    day: "numeric",
    weekday: "long",
    timeZone: "Asia/Shanghai",
  });
}

function login(join = false) {
  root.innerHTML = `<div class="login-wrap"><form class="login sheet stack" id="login">${brand}
  <div class="login-head"><h1>${join ? "激活个人账号" : "登录课题组阅读室"}</h1><p class="sub">${join ? "输入管理员分发的一次性邀请码并设定口令。" : "面向课题组成员的文献晨报与研究情报摘编。"}</p></div>
  <label>${join ? "一次性邀请码" : "成员名"}<input name="${join ? "invite" : "name"}" autocomplete="${join ? "off" : "username"}" required></label>
  <label>${join ? "设置口令 · 至少 10 位" : "口令"}<input name="password" type="password" autocomplete="${join ? "new-password" : "current-password"}" required></label>
  <button class="btn primary full">${join ? "激活并登录" : "进入阅读室"}</button>
  <div class="login-alt">${btn(join ? "login" : "join", join ? "已有账号？直接登录" : "持有邀请码？激活账号", "", "text-link")}</div></form></div>`;
}

async function boot() {
  const { demo } = await api("mode");
  if (demo) {
    try {
      db = await api("dashboard");
    } catch {
      await api("login", { demo: 1 });
      db = await api("dashboard");
    }
  } else {
    try {
      db = await api("dashboard");
    } catch {
      return login();
    }
  }
  draw();
}

let enrichTimer = 0;

async function reload() {
  clearTimeout(enrichTimer);
  db = await api("dashboard");
  if (view === "week") weekData = await api("week?group=" + team);
  draw();
  if (db.enriching) {
    enrichTimer = setTimeout(() => {
      if (view === "home" && !modal.open && !busy) reload().catch(() => {});
    }, 4500);
  }
}

async function go(pageName) {
  view = pageName;
  team = false;
  topic = "all";
  term = "";
  feedMode = "all";
  limit = 15;
  draft = null;
  if (pageName === "home") activeEdition = null;
  dateMenuOpen = false;
  modal.close();
  window.scrollTo({ top: 0, behavior: "instant" });
  if (view === "week") weekData = await api("week");
  draw();
}

function syncNav() {
  $$("[data-nav]").forEach((el) => {
    const active = el.dataset.nav === view;
    el.classList.toggle("active", active);
    if (active) el.setAttribute("aria-current", "page");
    else el.removeAttribute("aria-current");
  });
}

function draw() {
  if (view === "wechat" && !db.wechat) view = "home";
  if (view === "admin" && !db.user.admin) view = "home";
  const savedCount = db.items.filter((i) => i.activity.save).length;
  const navTab = (k) =>
    `<button type="button" class="nav-tab ${view === k ? "active" : ""}" data-nav="${k}" data-act="go:${k}" ${view === k ? 'aria-current="page"' : ""}><span>${routes[k]}</span>${k === "saved" && savedCount ? `<em>${savedCount}</em>` : ""}</button>`;
  const drawerTab = (k) =>
    `<button type="button" class="drawer-nav ${view === k ? "active" : ""}" data-nav="${k}" data-act="go:${k}">${icon(k)}<span>${routes[k]}</span>${k === "saved" ? `<em>${savedCount}</em>` : ""}</button>`;

  const primaryTabs = ["home", "library", "group"];
  if (db.wechat) primaryTabs.splice(2, 0, "wechat");
  if (db.modules.favorites) primaryTabs.push("saved");
  primaryTabs.push("shared");
  if (db.modules.weekly) primaryTabs.push("week");

  const secondaryTabs = ["prefs", "log"];
  if (db.user.admin) secondaryTabs.push("admin");

  root.innerHTML = `<div class="shell">
  <header class="masthead">
    <div class="masthead-inner">
      <div class="masthead-top">
        <div class="masthead-left">
          <button type="button" class="icon-btn mobile-only" data-act="menu" aria-label="打开导航" aria-expanded="false" aria-controls="mobile-nav">${icon("menu")}</button>
          <button type="button" class="brand-btn" data-act="go:home" aria-label="研讯早报首页">
            <img class="brand-seal" alt="" src="/assets/mark.svg" width="36" height="36">
            <span class="brand-text"><strong class="brand-name">研讯 · 科研早报</strong><small class="brand-sub">THE DAILY IN RESEARCH</small></span>
          </button>
        </div>
        <div class="masthead-right">
          <div class="search-box">
            ${icon("search")}
            <input type="search" id="search" value="${esc(term)}" placeholder="搜索论文、方法、关键词或 DOI" aria-label="搜索内容">
            <kbd class="desk-only" title="按 Ctrl K 或 / 快速检索">Ctrl K</kbd>
          </div>
          <div class="utility-actions">
            <button type="button" class="tool-pill" data-act="cycleFontSize" title="切换阅读字号">
              <span class="aa" aria-hidden="true">Aa</span>
              <span class="desk-only">${esc(fontSizeLabel())}</span>
            </button>
            <button type="button" class="tool-pill" data-act="shareBrief" title="分享本期早报">
              ${icon("upload")}
              <span class="desk-only">分享</span>
            </button>
            ${db.modules.manual ? btn("submit", "收录", "plus", "btn primary compact-btn") : ""}
            <button type="button" class="member-btn" data-act="account" title="${esc(db.user.name)} · 账号设置">
              <span class="member-initial">${esc(db.user.name.slice(0, 1))}</span>
              <span class="member-label desk-only">${esc(db.user.name)}${db.demo ? " · 切换" : ""}</span>
            </button>
          </div>
        </div>
      </div>
      <nav class="masthead-nav desk-only" aria-label="主导航">
        <div class="nav-group">${primaryTabs.map(navTab).join("")}</div>
        <div class="nav-group nav-secondary">${secondaryTabs.map(navTab).join("")}</div>
      </nav>
    </div>
  </header>

  <aside id="mobile-nav" class="side drawer" aria-label="导航目录">
    <div class="drawer-head">${brand}${btn("closemenu", "关闭导航", "cross", "icon-btn only")}</div>
    <div class="drawer-section">
      <div class="drawer-label">阅读室</div>
      ${primaryTabs
        .filter((k) => ["home", "library", "wechat", "group"].includes(k))
        .map(drawerTab)
        .join("")}
    </div>
    <div class="drawer-section">
      <div class="drawer-label">个人空间</div>
      ${db.modules.favorites ? drawerTab("saved") : ""}${drawerTab("shared")}${db.modules.weekly ? drawerTab("week") : ""}
    </div>
    <div class="drawer-section">
      <div class="drawer-label">偏好与管理</div>
      ${drawerTab("prefs")}${drawerTab("log")}${db.user.admin ? drawerTab("admin") : ""}
    </div>
    <div class="drawer-foot">
      <button type="button" data-act="account" class="drawer-account">
        <span class="member-initial">${esc(db.user.name.slice(0, 1))}</span>
        <span class="drawer-account-info">
          <strong>${esc(db.user.name)}</strong>
          <small>${db.demo ? "本机演示 · 点击切换成员" : db.user.admin ? "组管理员" : "课题组成员"}</small>
        </span>
        ${icon("more")}
      </button>
    </div>
  </aside>

  <main id="page" class="page"></main>
</div>`;
  page();
}

function heading(title, desc, tools = "", kicker = "") {
  return `<header class="page-head"><div class="page-head-main">${kicker ? `<div class="page-kicker">${esc(kicker)}</div>` : ""}<h1>${esc(title)}</h1>${desc ? `<p class="page-desc">${esc(desc)}</p>` : ""}</div>${tools ? `<div class="page-head-tools">${tools}</div>` : ""}</header>`;
}

function page() {
  syncNav();
  const el = $("#page");
  if (view === "wechat" && db.wechat) {
    el.innerHTML = wechatPage();
    return;
  }
  if (view === "prefs") {
    el.innerHTML = settings();
    return;
  }
  if (view === "admin") {
    el.innerHTML = adminPage();
    return;
  }
  if (view === "week") {
    el.innerHTML = weekly();
    return;
  }
  if (view === "log") {
    const status = {
      preview: "仅预览",
      accepted: "平台已接收",
      sending: "提交中",
      covered: "群内已推送",
      uncertain: "结果未知，未自动重发",
      rejected: "平台拒绝",
      unavailable: "渠道不可用",
      cancelled: "已取消",
      queued: "等待处理",
      unbound: "绑定或机器人未就绪",
    };
    const rows = team ? db.groupLogs || [] : db.logs;
    const reports = (team ? db.groupEditions : db.editions) || [];
    el.innerHTML =
      heading(
        "往期与投递",
        team ? "课题组各期的公开推荐与分享。" : "按生成时间保存，修改订阅后仍可查看原来的选文。",
        scopeSwitch(),
        "ARCHIVE",
      ) +
      `<section class="reader archive-list">
        <h2>最近各期</h2>
        ${
          reports
            .map(
              (
                r,
              ) => `<button type="button" class="archive-row" data-act="issue:${team ? "group" : "mine"}:${r.kind}:${r.period}">
          <span class="mono-date">${esc(r.period)}</span>
          <strong>${r.kind === "daily" ? "晨报" : "周报"}</strong>
          <span class="sub">${esc(r.created.slice(11, 16))} ${r.mode === "catchup" ? "补生成" : "生成"}${r.warnings ? " · 部分来源异常" : ""}</span>
          <span>${r.total} 条 ${icon("arrow")}</span></button>`,
            )
            .join("") || empty(db.jobs ? "还没有到达首期生成时间" : "调度尚未启动")
        }
      </section>` +
      (team && !db.user.admin
        ? ""
        : `<div class="reader ledger-list"><h2>投递记录</h2><p class="sub">网页存档不会发给企微。平台接收不代表终端已读。</p>${
            rows
              .map(
                (r) =>
                  `<details class="ledger-item"><summary><span class="mono-date">${date(r.updated)}</span><span class="ledger-kind">${r.kind === "daily" ? "晨报" : "周报"}</span><span class="ledger-channel">${esc(r.channel)}</span><span class="ledger-state">${esc(status[r.state] || r.state)}</span></summary><p class="detail ledger-body">${esc(r.body)}</p></details>`,
              )
              .join("") || empty("暂无记录，先查看你的晨报预览", btn("go:home", "前往我的晨报"))
          }</div>`);
    return;
  }

  const board = view === "group" && feedMode === "board";
  const currentIssue = activeEdition || db.today;
  const viewingHistory = Boolean(activeEdition && db.today && activeEdition.period !== db.today.period);
  let a =
    view === "home"
      ? currentIssue
        ? currentIssue.entries.map((row) => {
            const live = get(row.id) || {};
            return {
              ...live,
              ...row,
              headline: live.headline || row.headline || "",
              summary: live.summary || row.summary || "",
              image: live.image || row.image || "",
              generated: live.generated || row.generated || false,
            };
          })
        : mine()
      : view === "group"
        ? board
          ? db.board
          : db.group
        : view === "saved"
          ? db.items.filter((x) => x.activity.save)
          : view === "shared"
            ? db.items.filter((x) => x.activity.share)
            : db.items;

  if (term) {
    const q = term.toLowerCase();
    a = db.items.filter((x) =>
      [x.code, x.title, x.authors, x.journal, x.source, x.doi, x.summary, x.excerpt, ...x.tags]
        .join(" ")
        .toLowerCase()
        .includes(q),
    );
  }
  if (term || !["saved", "shared"].includes(view)) a = a.filter((x) => !x.blocked && !x.archivedFeed);
  if (term || ["library", "shared", "saved"].includes(view)) {
    const prop = view === "saved" ? "save" : view === "shared" ? "share" : "";
    a = [...a].sort((x, y) => (y.activity[prop] || y.date).localeCompare(x.activity[prop] || x.date));
  }

  const isHome = view === "home" && !term,
    group = view === "group" && !term;

  const tools = term
    ? btn("clearsearch", "清除检索", "cross", "btn ghost")
    : isHome
      ? btn("preview", "订阅预览", "paper", "btn ghost")
      : group && db.user.admin
        ? btn("groupPrefs", "群推荐设置", "prefs", "btn ghost")
        : "";

  let head = heading(
    term ? `检索：“${term}”` : routes[view],
    term
      ? `共找到 ${a.length} 条可见内容`
      : isHome
        ? `本期共 ${a.length} 条`
        : group
          ? "由课题组独立设置，仅显示公共来源。"
          : view === "library"
            ? `共 ${a.length} 条记录，包含个人收录与课题组公开内容。`
            : view === "saved"
              ? "仅本人可见的个人阅读清单。"
              : "你向课题组公开分享过的文献与资讯。",
    tools,
    term ? "SEARCH INDEX" : "",
  );
  if (isHome) {
    const issue = currentIssue;
    const todayIso = (db.time || "").slice(0, 10);
    const shownPeriod = issue?.period || todayIso;
    const dp = cnDateParts(shownPeriod);
    const dailyList = (db.editions || []).filter((e) => e.kind === "daily");
    const dailyMap = new Map(dailyList.map((e) => [e.period, e]));
    const issueNum = issue?.issueNumber || dailyMap.get(shownPeriod)?.issueNumber || Math.max(1, dailyList.length);
    const columns = groupIntoColumns(
      a.filter((x) => topic === "all" || x.topic === topic),
    );
    const enrichNote = db.enriching && !viewingHistory ? " · 正在后台智能精筛与解读…" : "";
    const curateBtn =
      !viewingHistory && db.llm?.configured ? btn("runCuration", "智能重筛", "star", "btn ghost compact-btn") : "";
    const posterBtn =
      !viewingHistory && a.length ? btn("savePoster:mine", "保存长图", "down", "btn ghost compact-btn") : "";
    const fourteen = recentFourteenDays(todayIso);
    const datePopover = dateMenuOpen
      ? `<div class="date-menu" id="dateMenu" role="dialog" aria-label="选择最近两周早报">
          <div class="date-menu-head">
            <strong>最近两周</strong>
            <button type="button" class="date-menu-close" data-act="closeDateMenu" aria-label="关闭">${icon("cross")}</button>
          </div>
          <div class="date-menu-list">${fourteen
            .map((d) => {
              const has = dailyMap.has(d.iso) || d.iso === db.today?.period;
              const isSel = d.iso === shownPeriod;
              return `<div class="date-menu-row ${isSel ? "active" : ""}">
                <div class="date-menu-day">
                  <span class="date-menu-md ${isSel ? "active" : ""}">${esc(d.md)}</span>
                  <span class="date-menu-wd">${esc(d.wd)}</span>
                </div>
                ${
                  has
                    ? `<button type="button" class="date-menu-btn ${isSel ? "active" : ""}" data-act="pickDailyDate:${esc(d.iso)}">早报</button>`
                    : `<span class="date-menu-btn disabled">早报</span>`
                }
              </div>`;
            })
            .join("")}</div>
        </div>`
      : "";

    head = `<section class="edition-head" aria-labelledby="editionTitle">
      <div class="edition-id">
        <p class="edition-kicker">第 ${issueNum} 期 · 晨间版${enrichNote}</p>
        <h1 id="editionTitle">研讯早报</h1>
      </div>
      <div class="edition-side">
        <div class="edition-controls">
          <div class="date-control">
            <button type="button" class="date-trigger" data-act="toggleDateMenu" aria-haspopup="dialog" aria-expanded="${dateMenuOpen}">
              <span class="date-main"><strong>${esc(dp.md)}</strong><span class="date-wd">${esc(dp.wd)}</span></span>
              <svg viewBox="0 0 16 16" aria-hidden="true"><path d="${dateMenuOpen ? "m4 10 4-4 4 4" : "m4 6 4 4 4-4"}"/></svg>
            </button>
            ${datePopover}
          </div>
          ${curateBtn}
          ${posterBtn}
        </div>
        <p class="edition-meta">${columns.length} 个栏目 · ${a.length} 条${issue?.created ? " · " + esc(issue.created.slice(11, 16)) + " 更新" : ""}</p>
      </div>
    </section>`;
    if (issue?.problems?.length)
      head += `<p class="issue-warning">本期有 ${issue.problems.length} 个相关来源未同步成功，已保留可用内容。</p>`;
  }

  if (group) {
    head += `<div class="subnav-bar">${btn("board:all", "群内推荐", "", "subtab " + (!board ? "active" : ""))}${btn("board:board", "成员分享", "", "subtab " + (board ? "active" : ""))}</div>`;
  }

  const list = a.filter(
    (x) =>
      (topic === "all" || x.topic === topic) &&
      (board || feedMode === "all" || (feedMode === "clue") === (x.type === "clue")),
  );

  const aiBanner =
    topic === "ai"
      ? `<div class="ext-banner"><span class="ext-banner-label">专栏延伸</span>${ext("https://www.bilibili.com/toy/AI-Daily/index.html", "阿梨 AI 早晚报 · 图文和视频")}</div>`
      : "";

  const tabs = `<div class="filter-bar">
    <div class="topic-tabs" role="group" aria-label="按主题筛选">${["all", ...topicList()]
      .map(
        (t) =>
          `<button type="button" class="topic-tab ${t === topic ? "active" : ""}" data-act="topic:${t}" aria-pressed="${t === topic}">${titles[t] || "全部"}</button>`,
      )
      .join("")}</div>
    <div class="filter-meta">${
      view === "library"
        ? `<select id="filter" class="inline-select" aria-label="内容类型">${[
            "所有类型",
            "排除线索",
            "只看线索",
          ]
            .map(
              (v, i) =>
                `<option value="${["all", "regular", "clue"][i]}" ${["all", "regular", "clue"][i] === feedMode ? "selected" : ""}>${v}</option>`,
            )
            .join("")}</select>`
        : `<span class="sort-note">${term ? "按日期排序" : isHome || (group && !board) ? "按匹配度排序" : "按时间排序"}</span>`
    }</div>
  </div>`;

  if (isHome) {
    const issue = currentIssue;
    const dedupeNote = issue?.dedupeNote || (!viewingHistory ? db.curation?.dedupeNote : "") || "";
    const rejectedNotes =
      (issue?.rejectedNotes?.length
        ? issue.rejectedNotes
        : !viewingHistory
          ? db.curation?.rejectedNotes
          : []) || [];
    const columns = groupIntoColumns(list);
    let globalIdx = 0;
    const orderedList = columns.flatMap((col) => col.items);
    const dailyList = (db.editions || []).filter((e) => e.kind === "daily");
    const shownPeriod = issue?.period || (db.time || "").slice(0, 10);
    const curPos = dailyList.findIndex((e) => e.period === shownPeriod);
    const prevIssue = curPos >= 0 ? dailyList[curPos + 1] : dailyList[1];
    const nextIssue = curPos > 0 ? dailyList[curPos - 1] : null;
    const issueNav =
      prevIssue || nextIssue
        ? `<nav class="issue-nav" aria-label="往期切换">
            ${
              prevIssue
                ? `<button type="button" class="issue-nav-btn" data-act="pickDailyDate:${esc(prevIssue.period)}"><span class="nav-label">← 上一期</span><span class="nav-title">第 ${prevIssue.issueNumber || "—"} 期 · ${esc(cnDateParts(prevIssue.period).md)} 早报</span></button>`
                : `<span></span>`
            }
            ${
              nextIssue
                ? `<button type="button" class="issue-nav-btn right" data-act="pickDailyDate:${esc(nextIssue.period)}"><span class="nav-label">下一期 →</span><span class="nav-title">第 ${nextIssue.issueNumber || "—"} 期 · ${esc(cnDateParts(nextIssue.period).md)} 早报</span></button>`
                : `<span></span>`
            }
          </nav>`
        : "";
    const roamingNotes =
      (issue?.roamingNotes?.length
        ? issue.roamingNotes
        : !viewingHistory
          ? db.curation?.roamingNotes
          : []) || [];
    const renderPoolItem = (r, textKey) => {
      const live = r.id ? get(r.id) : null;
      const href = r.url || live?.url || "";
      const titleHtml = href
        ? `<a class="pool-link" href="${esc(href)}" target="_blank" rel="noopener noreferrer">${esc(r.title)}</a>`
        : r.id
          ? `<button type="button" class="titlebtn pool-link" data-act="detail:${r.id}">${esc(r.title)}</button>`
          : `<strong>${esc(r.title)}</strong>`;
      const desc = r[textKey] || r.reason || r.gist || "";
      return `<li>${titleHtml}${r.source ? ` <span class="fine">(${esc(r.source)})</span>` : ""}${desc ? `：${esc(desc)}` : ""}${href ? ` <a class="pool-ext" href="${esc(href)}" target="_blank" rel="noopener noreferrer">原文 ↗</a>` : ""}</li>`;
    };
    const roamingBlock = roamingNotes.length
      ? `<section class="curation-rejected roaming-pool" aria-label="科学漫游">
          <div class="curation-rejected-head"><span class="mark-dot" aria-hidden="true"></span><span>科学漫游</span><span class="fine">个人讲义、深度笔记与跨界启发</span></div>
          <ul class="curation-rejected-list">${roamingNotes.map((r) => renderPoolItem(r, "gist")).join("")}</ul>
        </section>`
      : "";
    const rejectedBlock = rejectedNotes.length
      ? `<section class="curation-rejected" aria-label="今日候选池">
          <div class="curation-rejected-head"><span class="mark-dot" aria-hidden="true"></span><span>今日候选池</span><span class="fine">今日抓到但未入主栏的条目 · 一句话速览</span></div>
          <ul class="curation-rejected-list">${rejectedNotes.map((r) => renderPoolItem(r, "reason")).join("")}</ul>
        </section>`
      : "";
    el.innerHTML =
      `<div class="read-progress" id="readProgress" aria-hidden="true"></div>` +
      head +
      (orderedList.length ? tldrCard(orderedList, true, dedupeNote) : "") +
      (orderedList.length
        ? `<div class="magazine-grid">
            <aside class="magazine-toc" aria-label="本期目录">
              <div class="magazine-toc-inner">
                <p class="magazine-toc-label">本期目录</p>
                ${columns
                  .map((col, ci) => {
                    const tocRows = col.items
                      .map((o) => {
                        const n = orderedList.indexOf(o) + 1;
                        return `<li><button type="button" class="magazine-toc-btn ${n === 1 ? "active" : ""}" data-toc-id="${o.id}" data-act="scrollItem:${o.id}"><span>${String(n).padStart(2, "0")}</span>${esc((o.headline || o.title).slice(0, 24))}</button></li>`;
                      })
                      .join("");
                    return `<div class="toc-group"><p class="toc-group-label">${String(ci + 1).padStart(2, "0")} ${esc(col.label)}</p><ol class="magazine-toc-list">${tocRows}</ol></div>`;
                  })
                  .join("")}
                <button type="button" class="text-link magazine-top-btn" data-act="scrollTop">回到顶部</button>
              </div>
            </aside>
            <div class="magazine-col">
              ${columns
                .map((col, ci) => {
                  const arts = col.items
                    .map((o) => {
                      globalIdx += 1;
                      return magazineArticle(o, globalIdx);
                    })
                    .join("");
                  return `<section class="brief-section">
                    <header class="section-head">
                      <span class="section-num">${String(ci + 1).padStart(2, "0")}</span>
                      <h2 class="section-name">${esc(col.label)}</h2>
                      <span class="section-count">${col.items.length} 条</span>
                    </header>
                    ${arts}
                  </section>`;
                })
                .join("")}
              ${roamingBlock}
              ${rejectedBlock}
              ${issueNav}
            </div>
            ${rail(a, group)}
          </div>`
        : empty(
            issue ? "本期该范围内没有新增条目" : "暂无符合条件的内容",
            btn("go:prefs", "调整订阅规则", "", "btn ghost"),
          ));
    setupMagazineSpy();
    return;
  }

  const feature = null;

  const feed = `<div class="feed-col">
    ${isHome ? "" : tabs}
    ${aiBanner}
    ${
      list.length
        ? `<div class="entry-stream">${list
            .slice(0, limit)
            .map((x) => entry(x, group))
            .join("")}</div>${
            list.length > limit
              ? `<div class="load-more">${btn("more", "继续展开 · 还有 " + (list.length - limit) + " 条", "", "btn ghost")}</div>`
              : ""
          }`
        : empty(
            feature
              ? "以上是今日全部精选"
              : isHome && db.today
                ? "本期该范围内没有新增条目"
                : "暂无符合条件的内容",
            term
              ? btn("clearsearch", "清除检索词", "", "btn ghost")
              : btn(
                  isHome ? "go:prefs" : "go:library",
                  isHome ? "调整订阅规则" : "浏览全部资讯",
                  "",
                  "btn ghost",
                ),
          )
    }
  </div>`;

  const allHomeItems = isHome ? [...(feature ? [feature] : []), ...list] : [];
  el.innerHTML =
    head +
    (isHome ? tabs : "") +
    (isHome && allHomeItems.length ? tldrCard(allHomeItems) : "") +
    (feature ? lead(feature) : "") +
    `<div class="editorial-grid">${feed}${rail(a, group)}</div>`;
}

function renderSummary(text, cls = "entry-summary") {
  if (!text) return "";
  const lines = String(text)
    .split(/\r?\n/)
    .map((x) => x.replace(/^[▪️•·\-*]+\s*/, "").trim())
    .filter(Boolean);
  if (lines.length <= 1) return `<p class="${cls}">${esc(lines[0] || text)}</p>`;
  return `<ul class="bullet-list ${cls}">${lines
    .map((line) => {
      const m = line.match(/^([\u4e00-\u9fa5A-Za-z0-9]{2,6})([：:])\s*(.+)$/);
      return `<li class="bullet-item">${m ? `<strong>${esc(m[1])}${m[2]}</strong>${esc(m[3])}` : esc(line)}</li>`;
    })
    .join("")}</ul>`;
}

function editionHeroSvg(items) {
  const day = (db?.today?.period || db?.time || "").slice(0, 10) || "DAILY";
  const mmdd = day.length === 10 ? day.slice(5).replace("-", ".") : day;
  const tags = [...new Set(items.flatMap((x) => x.tags || []))].slice(0, 3);
  const sub = tags.length ? tags.join(" · ") : "计算材料 · 文献速览";
  return `<div class="tldr-hero-art" aria-hidden="true">
    <svg viewBox="0 0 280 210" width="100%" height="100%" xmlns="http://www.w3.org/2000/svg">
      <rect width="280" height="210" fill="#f2f0e9"/>
      <g stroke="#d8d3c6" stroke-width="1" fill="none">
        <polygon points="188,26 224,47 224,89 188,110 152,89 152,47"/>
        <polygon points="224,89 260,110 260,152 224,173 188,152 188,110"/>
        <polygon points="152,89 188,110 188,152 152,173 116,152 116,110"/>
        <line x1="188" y1="26" x2="188" y2="110" stroke-dasharray="2 3"/>
        <line x1="152" y1="89" x2="224" y2="89" stroke-dasharray="2 3"/>
      </g>
      <g fill="#cc3d2d">
        <circle cx="188" cy="110" r="4"/>
        <circle cx="224" cy="89" r="2.6" opacity="0.7"/>
        <circle cx="152" cy="89" r="2.6" opacity="0.7"/>
      </g>
      <rect x="20" y="22" width="24" height="2" fill="#cc3d2d"/>
      <text x="20" y="46" font-family="Georgia, serif" font-size="11" letter-spacing="2" fill="#6f7169">LAB BRIEF</text>
      <text x="20" y="102" font-family="Georgia, serif" font-size="38" font-weight="700" fill="#171815">${esc(mmdd)}</text>
      <text x="20" y="128" font-family="'Noto Serif SC', serif" font-size="14" font-weight="600" fill="#2c2d29">每日科研晨报</text>
      <line x1="20" y1="166" x2="260" y2="166" stroke="#dedad0" stroke-width="1"/>
      <text x="20" y="186" font-family="'Noto Sans SC', sans-serif" font-size="11" fill="#6f7169">${esc(sub.slice(0, 24))}</text>
    </svg>
  </div>`;
}

const ZOOM_BADGE = `<span class="zoom-badge" aria-hidden="true"><svg viewBox="0 0 24 24"><circle cx="10.5" cy="10.5" r="6.5"/><path d="m16 16 5 5"/></svg></span>`;

function tldrCard(allItems, scrollMode = false, dedupeNote = "") {
  if (!allItems.length) return "";
  const hero = allItems.find((x) => x.image);
  const actPrefix = scrollMode ? "scrollItem:" : "detail:";
  return `<section class="tldr-card" aria-label="今日要点">
    <div class="tldr-head">
      <span class="tldr-badge"><span class="mark-dot" aria-hidden="true"></span>今日要点</span>
      <span class="fine">共 ${allItems.length} 篇</span>
    </div>
    ${dedupeNote ? `<p class="dedupe-note">${esc(dedupeNote)}</p>` : ""}
    <div class="tldr-layout has-hero">
      ${
        hero
          ? `<figure class="tldr-hero" role="button" tabindex="0" aria-label="放大查看本期封面" data-act="zoomCover:${hero.id}"><img src="${esc(hero.image)}" alt="" referrerpolicy="no-referrer" loading="lazy" onerror="this.parentElement.hidden=true">${ZOOM_BADGE}</figure>`
          : `<figure class="tldr-hero" role="button" tabindex="0" aria-label="放大查看本期封面" data-act="zoomCover:cover">${editionHeroSvg(allItems)}${ZOOM_BADGE}</figure>`
      }
      <ol class="tldr-list">${allItems
        .slice(0, 10)
        .map(
          (o, i) =>
            `<li class="tldr-row"><span class="tldr-num">${String(i + 1).padStart(2, "0")}</span><button type="button" class="titlebtn tldr-link" data-act="${actPrefix + o.id}">${esc(o.headline || o.title)}</button><span class="tldr-src">${esc(o.journal || o.source)}</span></li>`,
        )
        .join("")}</ol>
    </div>
  </section>`;
}

let magSpyCleanup = null;

function setupMagazineSpy() {
  if (magSpyCleanup) {
    magSpyCleanup();
    magSpyCleanup = null;
  }
  const articles = $$(".mag-article");
  const tocBtns = $$(".magazine-toc-btn");
  const bar = $("#readProgress");
  if (!articles.length) return;
  const setActive = (id) => {
    tocBtns.forEach((b) => b.classList.toggle("active", b.dataset.tocId === String(id)));
  };
  const onScroll = () => {
    const doc = document.documentElement;
    const max = Math.max(1, doc.scrollHeight - window.innerHeight);
    if (bar) bar.style.width = Math.min(100, Math.max(0, (window.scrollY / max) * 100)) + "%";
    let current = articles[0].id.replace("brief-item-", "");
    for (const art of articles) {
      if (art.getBoundingClientRect().top <= 160) current = art.id.replace("brief-item-", "");
    }
    setActive(current);
  };
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();
  magSpyCleanup = () => window.removeEventListener("scroll", onScroll);
}

function magazineArticle(o, idx) {
  const showOrig = o.headline && o.title && o.headline.trim() !== o.title.trim();
  const canAi =
    (o.excerpt && (o.type !== "paper" || o.evidence === "论文摘要")) || (o.type === "paper" && o.doi);
  return `<article class="mag-article" id="brief-item-${o.id}">
    <div class="mag-meta">
      <span class="mag-num">${String(idx).padStart(2, "0")}</span>
      ${rubric(o.topic)}
      <span class="sep">·</span>
      <span>${esc(o.journal || o.source)}</span>
      ${o.date ? `<span class="sep">·</span><span class="mono-date">${shortDate(o.date)}</span>` : ""}
      <span class="mono-code">${esc(o.code)}</span>
    </div>
    <h2 class="mag-title">${esc(o.headline || o.title)}</h2>
    ${showOrig ? `<p class="mag-orig">${esc(o.title)}</p>` : ""}
    ${
      o.image
        ? `<figure class="mag-figure" role="button" tabindex="0" aria-label="放大查看配图" data-act="zoomCover:${o.id}"><img src="${esc(o.image)}" alt="" referrerpolicy="no-referrer" loading="lazy" onerror="this.parentElement.hidden=true">${ZOOM_BADGE}</figure>`
        : ""
    }
    <div class="mag-body">
      ${renderSummary(o.summary || o.excerpt || "暂无摘要。请通过原文核实研究结论。", "mag-prose")}
    </div>
    ${
      o.summary && o.excerpt
        ? `<details class="mag-fold"><summary>查看原始摘录</summary><p class="fine">${esc(o.excerpt)}</p></details>`
        : ""
    }
    <div class="mag-foot between wrap">
      <div class="row wrap">
        ${ext(o.url, "阅读原文")}
        ${canAi ? btn("aiSummary:" + o.id + ":0", o.generated ? "重新解读" : "AI 解读", "star", "text-link") : ""}
        ${btn("detail:" + o.id, "完整档案", "", "text-link")}
      </div>
      <div class="row">${saveButton(o)}${btn("share:" + o.id, "分享到课题组", "shared", "icon-btn only")}</div>
    </div>
  </article>`;
}

function lead(o) {
  const showOrigTitle = o.headline && o.title && o.headline.trim() !== o.title.trim();
  const hasAside = !!(o.reason || o.authors || o.doi);
  return `<section class="lead ${hasAside ? "" : "lead-single"}" aria-label="本期精选">
    <div class="lead-main">
      <div class="lead-meta">
        ${rubric(o.topic)}
        ${o.type === "clue" ? `<span class="marker warn">线索</span>` : ""}
        ${o.private ? `<span class="marker">私有</span>` : ""}
        <span class="sep">·</span>
        <span class="source-name">${esc(o.journal || o.source)}</span>
        ${o.date ? `<span class="sep">·</span><span class="mono-date">${shortDate(o.date)}</span>` : ""}
        <span class="mono-code">${esc(o.code)}</span>
      </div>
      <h2 class="lead-title"><button type="button" class="titlebtn lead-title-btn" data-act="detail:${o.id}">${esc(o.headline || o.title)}</button></h2>
      ${showOrigTitle ? `<div class="lead-orig">${esc(o.title)}</div>` : ""}
      ${o.summary || o.excerpt ? renderSummary(o.summary || o.excerpt, "lead-summary") : ""}
      <div class="lead-actions">
        ${btn("detail:" + o.id, o.summary ? "查看解读" : "查看详情", "arrow", "btn primary")}
        ${ext(o.url, "阅读原文")}
        <div class="lead-icon-tools">${saveButton(o)}${btn("share:" + o.id, "分享到课题组", "shared", "icon-btn only")}</div>
      </div>
    </div>
    ${
      hasAside
        ? `<aside class="lead-aside">
      ${o.reason ? `<div class="aside-block"><div class="aside-label">入选理由</div><p class="aside-text">${esc(o.reason)}</p></div>` : ""}
      ${o.authors ? `<div class="aside-block"><div class="aside-label">作者</div><p class="aside-text authors-clamp">${esc(o.authors)}</p></div>` : ""}
      ${o.doi ? `<div class="aside-block"><div class="aside-label">DOI</div><p class="mono-date">${ext("https://doi.org/" + o.doi, o.doi)}</p></div>` : ""}
    </aside>`
        : ""
    }
  </section>`;
}

function saveButton(o) {
  const yes = !!get(o.id)?.activity.save;
  return db.modules.favorites
    ? btn("save:" + o.id, yes ? "取消收藏" : "收藏", "saved", "icon-btn only " + (yes ? "saved" : ""))
    : "";
}

function entry(o, g = false) {
  const kws = (o.actions || o.tags.slice(0, 3)).join(" · ");
  return `<article class="entry topic-${o.topic}">
    <div class="entry-gutter" aria-hidden="true">
      <span class="entry-code">${esc(o.code)}</span>
      <span class="entry-date">${shortDate(o.date)}</span>
    </div>
    <div class="entry-body">
      <div class="entry-kicker">
        ${rubric(o.topic)}
        ${o.type === "clue" ? `<span class="marker warn">线索</span>` : ""}
        ${o.private ? `<span class="marker">私有</span>` : ""}
        <span class="entry-source">${esc(o.journal || o.source)}</span>
        <span class="entry-date-inline">${shortDate(o.date)}</span>
      </div>
      <div class="entry-main-row">
        <div class="entry-text-col">
          <h2 class="entry-title"><button type="button" class="titlebtn entry-title-btn" data-act="${(g ? "gdetail:" : "detail:") + o.id}">${esc(o.headline || o.title)}</button></h2>
          ${o.summary || o.excerpt ? renderSummary(o.summary || o.excerpt, "entry-summary") : ""}
        </div>
        ${
          o.image
            ? `<img class="entry-thumb" src="${esc(o.image)}" alt="" referrerpolicy="no-referrer" loading="lazy" onerror="this.hidden=true">`
            : ""
        }
      </div>
      <div class="entry-foot">
        <div class="entry-notes">
          <span class="entry-code-inline">${esc(o.code)}</span>
          ${kws ? `<span class="entry-keywords">${esc(kws)}</span>` : ""}
          ${kws && o.evidence ? `<span class="sep">·</span>` : ""}
          ${o.evidence ? `<span class="entry-evidence">${esc(o.evidence)}</span>` : ""}
        </div>
        <div class="entry-tools">${ext(o.url, "原文")}${saveButton(o)}${btn("share:" + o.id, "分享", "shared", "icon-btn only")}</div>
      </div>
    </div>
  </article>`;
}

function rail(a, g) {
  const n = (t) => a.filter((x) => x.topic === t).length,
    p = db.rules,
    health = db.health.filter((r) => r.success && db.modules[r.code]),
    last = health
      .map((r) => r.success)
      .sort()
      .at(-1),
    trackedTerms = [
      ...new Set(
        Object.values(p.topics)
          .filter((t) => t.enabled)
          .flatMap((t) => [...t.any, ...t.must]),
      ),
    ].slice(0, 14);

  return `<aside class="marginalia" aria-label="本期编目与附记">
    <section class="margin-section">
      <div class="margin-head">
        <h3>${term ? "检索结果" : g ? (feedMode === "board" ? "成员分享" : "群内推荐") : "板块分布"}</h3>
        <span class="margin-total">${a.length} 条</span>
      </div>
      <div class="hair-bar" aria-hidden="true">${topicList()
        .map((t) => `<span class="topic-bg-${t}" style="flex:${n(t)}"></span>`)
        .join("")}</div>
      <div class="index-rows">
        ${topicList()
          .map(
            (t) =>
              `<button type="button" class="index-row ${topic === t ? "active" : ""}" data-act="topic:${t}"><span class="row-left"><span class="swatch topic-bg-${t}"></span>${titles[t]}</span><span class="mono-num">${String(n(t)).padStart(2, "0")}</span></button>`,
          )
          .join("")}
      </div>
      ${
        g
          ? ""
          : `<div class="margin-subblock">
              <div class="between"><span class="sub">个人晨报</span><span class="mono-num">${p.daily ? p.time : "已暂停"}</span></div>
              <p class="fine">${deliveryLabel(false)}</p>
              <div class="margin-action">${btn("go:prefs", "调整订阅规则", "arrow", "text-link")}</div>
            </div>`
      }
    </section>

    <section class="margin-section">
      <div class="margin-head">
        <h3>关注词条</h3>
        ${btn("go:prefs", "编辑", "", "text-link")}
      </div>
      <div class="term-list">${
        trackedTerms.length
          ? trackedTerms
              .map(
                (t) =>
                  `<button type="button" class="term-item" data-act="q" data-q="${esc(t)}" title="检索 ${esc(t)}">${esc(t)}</button>`,
              )
              .join('<span class="term-sep">/</span>')
          : '<span class="fine">当前不限制关键词</span>'
      }</div>
    </section>

    <section class="margin-section">
      <div class="margin-head">
        <h3>信息源</h3>
        ${db.user.admin ? btn("go:admin", "管理", "", "text-link") : ""}
      </div>
      <div class="source-status"><span class="status-dot"></span><span>${health.length} 个来源已同步</span></div>
      <p class="fine">${last ? "最近同步 " + date(last) : "正在使用本地资料"}</p>
    </section>

    <section class="margin-section desk-only colophon-keys">
      <p class="fine"><kbd>/</kbd> 检索　<kbd>j</kbd><kbd>k</kbd> 逐篇翻阅</p>
    </section>
  </aside>`;
}

function wxChoices(q = "") {
  const normalize = (v) =>
    v
      .normalize("NFKC")
      .toLowerCase()
      .replace(/[\s\u200b-\u200f\-_.·]+/gu, "");
  const entries = Object.entries(db.wechat.catalog).filter(
    ([key, name]) => normalize(name).includes(normalize(q)) || normalize(key).includes(normalize(q)),
  );
  return entries.length
    ? entries
        .map(
          ([key, name]) =>
            `<option value="${esc(key)}">${esc(name)}${key === "ai4mat-index" ? " · 转载索引" : ""}${db.wechat.subscriptions.some((x) => x.feed === key) ? " · 已订阅" : ""}</option>`,
        )
        .join("")
    : '<option value="">没有匹配的公众号</option>';
}

function wechrssForm() {
  const wr = db.wechat?.wechrss;
  if (!wr?.enabled) return "";
  const pending = db.wechat.pending || [];
  const logged = !!wr.loggedIn;
  return `<div class="sheet stack">
    <div class="between wrap"><h2>通过微信文章订阅</h2><span class="fine">WechRss · 个人扫码直连</span></div>
    <div class="source between wrap">
      <div>
        <strong>${logged ? "已登录微信读书 · " + esc(wr.account || "当前账号") : "尚未登录微信读书"}</strong>
        <p class="fine" id="wechrssState">${
          logged
            ? "凭据仅归你本人使用，管理员及其他成员无法查看或共用。"
            : "每位成员需自行微信扫码登录微信读书。直连腾讯接口，不经过第三方中转。"
        }</p>
      </div>
      <div class="row wrap">
        ${btn("wechrssLogin", logged ? "重新扫码" : "微信扫码登录", "", logged ? "btn ghost" : "btn primary")}
        ${logged ? btn("wechrssLogout", "退出登录", "", "text-link") : ""}
      </div>
    </div>
    <form id="wechrssAdd" class="stack">
      <label>微信文章分享链接或公众号 ID<input name="link" type="text" required maxlength="4096" autocomplete="off" placeholder="https://mp.weixin.qq.com/s/… 或 MP_WXS_…"></label>
      <div class="between wrap"><label>纳入板块<select name="topic">${topicList()
        .map((t) => `<option value="${t}">${titles[t]}</option>`)
        .join("")}</select></label>
      <button type="submit" class="btn primary">识别并订阅</button></div>
    </form>
    <p class="fine">粘贴任意一篇公开文章的分享链接（短链接或带 __biz 的完整链接）或 MP_WXS_ 编号。成功后订阅整个公众号，每次最多更新最新 10 篇，仅加入你的个人订阅。</p>
    ${
      pending.length
        ? `<div class="hint"><strong>待识别 · ${pending.length}</strong><p>尚未订阅。扫码登录后点「重试」，或移除暂存的链接。</p>
    ${pending.map((p, i) => `<div class="source between wrap"><span>${rubric(p.topic)}　${p.link.startsWith("http") ? ext(p.link, "原文 …" + p.link.slice(-7)) : esc(p.link)}</span><div class="row wrap">${btn("wechrssRetry:" + i, "重试", "sync", "btn ghost")}${btn("wechrssForget:" + i, "移除", "", "text-link")}</div></div>`).join("")}</div>`
        : ""
    }
  </div>`;
}

function wechatPage() {
  const { catalog, subscriptions } = db.wechat,
    count = Object.keys(catalog).length;
  const rows = db.items
    .filter((x) => x.wx && !x.archivedFeed)
    .sort((a, b) => (b.published || b.date).localeCompare(a.published || a.date));
  const hidden = rows.filter((x) => x.blocked);
  const showHidden = feedMode === "hidden";
  const showHistory = feedMode === "history";
  const counts = new Map();
  const recent = rows.filter((x) => {
    const count = (counts.get(x.source) || 0) + 1;
    counts.set(x.source, count);
    return count <= 10;
  });
  const posts = showHidden
    ? hidden
    : showHistory
      ? rows.filter((x) => !x.blocked)
      : recent.filter((x) => !x.blocked && (feedMode === "all" || x.wxFeed === feedMode));
  return `<section class="stack settings">
  ${heading("公众号", db.wechat.wechrss?.enabled ? "扫码登录微信读书后粘贴文章链接，或从下方公开目录选择。" : "从公开目录选择公众号并设置板块。", btn("wxCatalog", "更新目录", "sync", "btn ghost"), "WECHAT")}
  ${wechrssForm()}
  <div class="sheet stack">
    <div class="between wrap"><h2>从公开目录添加</h2><span class="fine">可搜索 ${count} 个来源</span></div>
    ${
      count
        ? `<form id="wxAdd" class="stack">
      <label>搜索目录<input id="wxQuery" type="search" placeholder="输入名称，如 AI4Mat前沿、材料、物理" autocomplete="off"></label>
      <div id="wxHint" class="hint" hidden></div>
      <div class="wx-picker"><label>匹配的公众号<select name="feed" id="wxFeed" required><option value="">请选择公众号</option>${wxChoices()}</select></label>
      <label>纳入板块<select name="topic">${topicList()
        .map((t) => `<option value="${t}">${titles[t]}</option>`)
        .join("")}</select></label>
      <button class="btn primary" type="submit">订阅并同步</button></div></form>`
        : '<p class="hint">请先点右上角「更新目录」加载可订阅的公众号。</p>'
    }
    <p class="fine">每个公众号每次最多同步最新 10 篇，历史文章和收藏保留。个人晨报仍按板块、关键词、来源和条数筛选。</p>
  </div>
  <div class="sheet">
    <div class="sheet-head between wrap"><h2>我的订阅 · ${subscriptions.length}</h2>${btn("go:prefs", "设置晨报筛选", "arrow", "text-link")}</div>
    ${
      subscriptions
        .map(
          (
            x,
          ) => `<div class="source between wrap"><div>${btn("wxView:" + x.feed, x.name, "", "text-link")}　${rubric(x.topic)}
       <p class="fine">${x.feed.startsWith("wechrss-") ? "WechRss · " : x.feed === "ai4mat-index" ? "转载索引 · 收录不完整，按转载日期排序 · " : ""}${x.success ? date(x.success) + " 同步 · " + x.count + " 篇" : "尚未同步"} ${esc(x.error || "")}</p></div>
       <div class="row wrap">${btn("wxSync:" + x.feed, "同步", "sync", "btn ghost")}${btn("wxRemove:" + x.feed, "取消订阅", "", "text-link")}</div></div>`,
        )
        .join("") || '<p class="sub">还没有个人订阅。下方也会显示课题组内置的公众号文章。</p>'
    }
  </div>
  <div id="wxPosts" class="sheet stack">
    <div class="between wrap"><h2>${showHidden ? "已过滤" : showHistory ? "历史文章" : esc(subscriptions.find((x) => x.feed === feedMode)?.name || "最近更新")} · ${posts.length}</h2>
    <div class="row wrap">${btn("wxView:all", "最近更新", "", "text-link")}${btn("wxView:history", "历史文章", "", "text-link")}${btn("wxView:hidden", "已过滤 " + hidden.length, "", "text-link")}</div></div>
    <p class="fine">根据标题过滤推广、课程、招聘和会议广告。可手动标记漏掉的广告或恢复误判，操作仅影响自己。</p>
    ${
      posts
        .slice(0, limit)
        .map(
          (
            x,
          ) => `<div class="source wx-post"><div class="row" style="gap:12px;align-items:flex-start">${x.image ? `<img class="entry-thumb" style="width:76px;height:54px;flex:0 0 76px;margin-top:2px" src="${esc(x.image)}" alt="" referrerpolicy="no-referrer" loading="lazy" onerror="this.hidden=true">` : ""}<div><p class="fine">${esc(x.source)} · ${x.index_url ? "转载于 " : ""}${shortDate(x.date)} ${esc(x.blocked)} ${x.index_url ? ext(x.index_url, "核对出处") : ""}</p>
    ${btn("detail:" + x.id, x.headline || x.title, "", "text-link")}</div></div><div class="row wrap">${ext(x.url, "原文")}${btn((showHidden ? "wxRestore:" : "wxHide:") + x.id, showHidden ? "恢复" : "标为广告", "", "text-link")}</div></div>`,
        )
        .join("") || empty("此处暂无文章")
    }
    ${posts.length > limit ? btn("wxMore", "显示更多", "", "btn ghost") : ""}
  </div></section>`;
}

function deliveryLabel(group) {
  if (db.previewMode) return "新版预览 · 本端口不运行定时投递";
  if (!db.jobs) return "调度未开启，无法定时推送";
  if (db.demo) return "仅生成网页存档 · 北京时间";
  if (!(group ? db.groupOutbound : db.outbound)) return "仅生成网页存档 · 企微外发未开放";
  if (group && db.pairedDelivery) {
    if (!db.wecom?.paired) return "未关联群，无法群发";
    return db.wecom.state === "online" ? "企微群推已就绪 · 北京时间" : "机器人未在线，无法群发";
  }
  if (!group && !db.user.bound) return "企微未绑定，无法私发";
  if (!group && db.wecom?.state !== "online") return "机器人未在线，无法私发";
  return group ? "已开放群投递，请核对群渠道" : "企微私聊已就绪 · 北京时间";
}

function llmPanel() {
  if (team || !db.llm) return "";
  const cfg = db.llm;
  const providers = cfg.providers || {};
  const cur = providers[cfg.provider] || providers.custom || { models: [], regUrl: "" };
  const models = cur.models || [];
  return `<div class="sheet stack">
    <div class="sheet-head between wrap">
      <h2>个人大模型 API</h2>
      <span class="fine">${cfg.configured ? "已配置 · " + esc(cfg.model) : "未配置（每成员自行接入）"}</span>
    </div>
    <p class="fine">用于英文论文生成「中文标题 + 约 200 字中文解读」与个人周报归纳。API Key 仅保存在本机并归你本人使用，管理员和其他成员无法查看或共用。</p>
    <form id="llmForm" class="stack">
      <div class="fields">
        <label>模型提供商<select id="llmProvider" name="provider">${Object.entries(providers)
          .map(
            ([k, v]) =>
              `<option value="${esc(k)}" ${k === cfg.provider ? "selected" : ""}>${esc(v.name)}</option>`,
          )
          .join("")}</select></label>
        <label>模型名称<input id="llmModel" name="model" list="llmModels" required maxlength="160" value="${esc(cfg.model || "")}" placeholder="如 deepseek-chat / qwen-plus / glm-4-flash"></label>
        <datalist id="llmModels">${models.map((m) => `<option value="${esc(m)}">`).join("")}</datalist>
        <label class="wide">API 地址（Base URL）<input id="llmBaseUrl" name="baseUrl" type="url" required maxlength="512" value="${esc(cfg.baseUrl || "")}" placeholder="https://api.deepseek.com/v1"></label>
        <label id="llmProtoWrap" ${cfg.provider === "custom" ? "" : "hidden"}>接口协议<select id="llmProtocol" name="protocol">
          <option value="openai" ${cfg.protocol === "openai" ? "selected" : ""}>OpenAI 兼容（DeepSeek / Qwen / GLM / 中转站）</option>
          <option value="claude" ${cfg.protocol === "claude" ? "selected" : ""}>Claude (Anthropic)</option>
          <option value="gemini" ${cfg.protocol === "gemini" ? "selected" : ""}>Google Gemini 原生</option>
          <option value="mimo" ${cfg.protocol === "mimo" ? "selected" : ""}>小米 MiMo (api-key)</option>
        </select></label>
        <label class="wide">API Key ${cur.regUrl ? `· <a id="llmRegLink" href="${esc(cur.regUrl)}" target="_blank" rel="noopener noreferrer">获取 Key</a>` : `<a id="llmRegLink" hidden target="_blank" rel="noopener noreferrer">获取 Key</a>`}<input id="llmKey" name="apiKey" type="password" autocomplete="off" maxlength="512" placeholder="${cfg.keyHint ? "已保存 " + esc(cfg.keyHint) + "（留空保持不变）" : cfg.provider === "ollama" ? "本地 Ollama 可留空" : "粘贴你的 API Key"}"></label>
      </div>
      <label class="check-row"><input name="autoDaily" type="checkbox" ${cfg.autoDaily ? "checked" : ""}><span>每日晨报自动生成英文论文中文标题与约 200 字解读</span></label>
      <div class="row wrap">
        <button type="submit" class="btn primary">保存配置</button>
        ${cfg.configured ? btn("llmTest", "测试连接", "sync", "btn ghost") : ""}
        ${cfg.configured ? btn("llmClear", "清除配置", "", "text-link") : ""}
      </div>
    </form>
  </div>`;
}

function websearchPanel() {
  if (team || !db.websearch) return "";
  const cfg = db.websearch;
  const providers = cfg.providers || {};
  const engines = cfg.engines || {};
  const activeNames = (cfg.active || []).map((k) => providers[k]?.name || k.toUpperCase());
  return `<div class="sheet stack">
    <div class="sheet-head between wrap">
      <h2>联网搜索增强（支持 Tavily + 博查同时开启）</h2>
      <span class="fine">${activeNames.length ? "已启用 · " + esc(activeNames.join(" + ")) : "未配置（默认仅用免费 arXiv + OpenAlex + 公众号）"}</span>
    </div>
    <p class="fine">两个搜索引擎可同时配置、互不冲突：同时开启时，<strong>英文检索词自动走 Tavily，中文检索词自动走博查</strong>，合并去重后送入大模型精筛，兼顾中英文覆盖且省额度。</p>
    <form id="searchForm" class="stack">
      <div class="stack">
        ${Object.entries(providers)
          .map(([code, meta]) => {
            const st = engines[code] || { enabled: false, configured: false, keyHint: "" };
            return `<div class="source stack" style="padding:12px 14px;border:1px solid var(--rule);border-radius:var(--r);background:var(--paper)">
              <div class="between wrap">
                <label class="check-row"><input name="eng_${esc(code)}_on" type="checkbox" ${st.enabled ? "checked" : ""}><strong>${esc(meta.label || meta.name)}</strong></label>
                <div class="row wrap">
                  ${meta.regUrl ? `<a class="text-link" href="${esc(meta.regUrl)}" target="_blank" rel="noopener noreferrer">获取 Key</a>` : ""}
                  ${st.configured ? btn("searchTest:" + code, "测试", "sync", "text-link") : ""}
                  ${st.configured ? btn("searchClear:" + code, "清除", "", "text-link") : ""}
                </div>
              </div>
              <input name="eng_${esc(code)}_key" type="password" autocomplete="off" maxlength="512" placeholder="${st.keyHint ? "已保存 " + esc(st.keyHint) + "（留空保持不变）" : "粘贴 " + esc(meta.name) + " API Key（可留空不启用）"}">
              <p class="fine">${esc(meta.hint || "")}</p>
            </div>`;
          })
          .join("")}
      </div>
      <div class="fields">
        <label>检索近几天<input name="days" type="number" min="1" max="14" value="${cfg.days || 3}"></label>
        <label class="wide">中英双语检索词（每行一条，最多 6 条）<textarea class="profile-textarea" name="queries" rows="4" placeholder="${esc((cfg.defaultQueries || []).join("\n"))}">${esc((cfg.queries || []).join("\n"))}</textarea></label>
      </div>
      <label class="check-row"><input name="enabled" type="checkbox" ${cfg.enabled ? "checked" : ""}><span>在每日智能精筛前自动执行联网搜索</span></label>
      <div class="row wrap">
        <button type="submit" class="btn primary">保存搜索配置</button>
      </div>
    </form>
  </div>`;
}

function settings() {
  if (!draft) draft = structuredClone(pref());
  const p = draft;
  return `<section class="stack settings">
    ${heading("订阅设置", "用逗号或换行分隔多个关键词。英文短词按完整词匹配。", db.user.admin ? scopeSwitch() : "", "PREFERENCES")}
    <div class="hint">${team ? "正在编辑全组的公共推荐，不能使用成员私有资料。" : "仅影响你的个人晨报。新设置可先预览匹配效果，再保存。"}</div>
    ${llmPanel()}
    ${websearchPanel()}
    ${
      team
        ? ""
        : `<div class="sheet stack">
      <div class="between sheet-head wrap">
        <h2>研究画像与智能精筛</h2>
        ${btn("fillProfile", "填入材料计算 / MLFF 模板", "", "text-link")}
      </div>
      <p class="hint">开启后，系统会先从高校新闻/媒体检索、公众号推文、顶刊与 arXiv 四路均衡召回，再由你的个人大模型按质量自主决定当日篇数（宁缺毋滥，不受下方固定条数限制），并生成「梗概 + 亮点 + 取舍说明」。</p>
      ${toggle("smart_curate", "启用大模型智能精筛与跨天去重", p.smart_curate !== false)}
      <label>研究方向与筛选准则<textarea class="profile-textarea" rows="4" data-rule="profile" placeholder="${esc(db.defaultProfile || "")}">${esc(p.profile || "")}</textarea></label>
    </div>`
    }

    <div class="sheet stack">
      <div class="sheet-head"><h2>推送时间</h2></div>
      <div class="fields">
        ${toggle("daily", "每日晨报", p.daily)}
        <label>北京时间<input type="time" data-rule="time" value="${p.time}"></label>
        ${
          db.modules.weekly
            ? `${toggle("weekly", "每周推送", p.weekly)}<div class="row"><select aria-label="每周几" data-rule="week_day">${Array.from(
                "一二三四五六日",
              )
                .map(
                  (d, i) => `<option value="${i}" ${i === p.week_day ? "selected" : ""}>周${d}</option>`,
                )
                .join(
                  "",
                )}</select><input aria-label="周报时间" data-rule="week_time" type="time" value="${p.week_time}"></div>`
            : ""
        }
        ${db.modules.weekly && db.modules.summary ? toggle("week_ai", "每周将条目标题、摘要和操作交给模型归纳", p.week_ai) : ""}
        ${team ? "" : toggle("skip_group", "跳过已成功群推的条目", p.skip_group)}
        ${!team && !db.demo && db.modules.favorites ? toggle("cards", "个人晨报每个板块首条用收藏卡片发送", p.cards) : ""}
      </div>
      <p class="hint">${p.daily ? deliveryLabel(team) : "每日晨报已暂停"}。本机需在预定时间保持运行。错过后只补网页存档。</p>
    </div>

    ${topicList()
      .map((t) => {
        const q = p.topics[t];
        return `<div class="sheet">
          <div class="between ${q.enabled ? "sheet-head" : ""}">
            <h2 class="row"><span class="swatch topic-bg-${t}"></span>${titles[t]}</h2>
            ${toggle(t + ".enabled", "订阅此板块", q.enabled)}
          </div>
          <div class="fields" ${q.enabled ? "" : "hidden"}>
            ${[
              [
                "any",
                "关注词 · 任一命中",
                t === "paper" ? "MLFF，DFT，分子动力学" : "编程，智能体",
              ],
              ["must", "必须全部包含", "可留空"],
              ["exclude", "排除词 · 优先过滤", "如 广告，招聘"],
              ["sources", "限定期刊或来源", "留空包含全部来源"],
            ]
              .map(
                ([f, l, ph]) =>
                  `<label>${l}<input data-rule="${t}.${f}" placeholder="${ph}" value="${esc(q[f].join("，"))}"></label>`,
              )
              .join("")}
            <div class="source-picks wide">${db.sources
              .filter((v) => v.topic === t)
              .map((v) =>
                btn(
                  "source:" + v.code,
                  (q.sources.includes(v.name) ? "✓ " : "+ ") + v.name,
                  "",
                  "pick-btn " + (q.sources.includes(v.name) ? "active" : ""),
                ),
              )
              .join("")}</div>
            <label>每期最多条数<input type="number" min="1" max="30" data-rule="${t}.limit" value="${q.limit}"></label>
            <div class="stack compact-toggles">${toggle(t + ".clues", "收录公众号线索", q.clues)}${t === "paper" ? toggle(t + ".preprints", "包含预印本", q.preprints) : ""}</div>
          </div>
        </div>`;
      })
      .join("")}

    <div class="sheet between foot">
      <span class="fine desk-only">${team ? "当前编辑：群推荐规则" : "当前编辑：个人订阅规则"}</span>
      <div class="row">${btn("simulate", "预览匹配", "", "btn ghost")}${btn("saveRules", "保存设置", "", "btn primary")}</div>
    </div>
  </section>`;
}

function scopeSwitch() {
  return `<div class="scope-switch" role="group" aria-label="范围切换">${btn("scope:mine", "个人", "", "scope-btn " + (!team ? "active" : ""))}${btn("scope:team", "课题组", "", "scope-btn " + (team ? "active" : ""))}</div>`;
}

function weekly() {
  const w = weekData;
  if (!w) return "";
  return `<section class="stack reader">
    ${heading(
      team ? "课题组周报" : "我的周报",
      `${w.start} 至 ${w.end} · ${team ? "仅统计公开分享" : "按收藏和分享时间归档"}`,
      scopeSwitch(),
      "WEEKLY DIGEST",
    )}
    <div class="week-summary">
      ${Object.keys(titles)
        .map(
          (t) =>
            `<div class="week-stat"><span class="rubric topic-${t}">${titles[t]}</span><strong class="week-num">${String(w.counts[t] || 0).padStart(2, "0")}</strong></div>`,
        )
        .join("")}
    </div>
    <div class="between wrap week-bar">
      <h2>近七天收录 · ${w.entries.length} 篇</h2>
      <div class="row">${db.modules.summary || (!team && db.llm?.configured) ? btn("analysis", "AI 归纳", "star", "btn ghost") : ""}${btn("export", "导出 Markdown", "down", "btn ghost")}</div>
    </div>
    ${
      w.entries.length
        ? topicList()
            .filter((t) => w.counts[t])
            .map(
              (t) =>
                `<section class="week-section"><h3 class="week-section-title"><span class="swatch topic-bg-${t}"></span>${titles[t]}<span class="mono-num">${w.counts[t]}</span></h3><div class="entry-stream">${w.entries
                  .filter((x) => x.topic === t)
                  .map((x) => entry(x, team))
                  .join("")}</div></section>`,
            )
            .join("")
        : empty(
            "本周还没有" + (team ? "公开分享" : "分享或收藏"),
            btn("go:library", "浏览全部资讯", "", "btn ghost"),
          )
    }
  </section>`;
}

function botLabel() {
  return (
    {
      disabled: "本机未启用",
      missing: "待配置长连接",
      off: "企微交互已关闭",
      connecting: "正在连接",
      online: "机器人在线",
      reconnecting: "连接中断，正在重连",
      failed: "连接失败，请核对凭据和网络",
      mismatch: "请使用原机器人",
      sdk: "缺少企微 SDK",
    }[db.wecom?.state] || "等待服务更新"
  );
}

function wecomPanel() {
  if (db.demo || !db.wecom) return "";
  if (db.previewMode)
    return '<p class="hint">公众号新版预览。机器人连接由主站管理，此端口不调度或发送消息。</p>';
  const w = db.wecom,
    online = w.state === "online";
  return `<div class="sheet stack">
    <div class="between sheet-head wrap"><h2>企业微信</h2>${btn("wecomRefresh", "刷新状态", "sync", "text-link")}</div>
    <p><strong>${botLabel()}</strong> · ${db.user.bound ? "已绑定本人" : "个人未绑定"} · ${w.fixed ? "主机指定群" : w.paired ? "已关联课题组群" : "未关联群"}</p>
    ${!online ? `<p class="sub">${w.state === "off" ? "在下方功能开关开启「企微交互」。" : "创建智能机器人时选择 API 模式和长连接，首次使用建议先限制可见范围。"}${w.setup ? " 凭据独立保存在本机 runtime/wecom/bot.json，重启后会自动重连，不随数据库备份导出。" : ""}</p>` : ""}
    <div class="row wrap">
      ${!online && w.setup ? btn("wecomSetup", "配置长连接", "", "btn primary") : ""}
      ${online && !db.user.bound ? btn("bind", "绑定我的企微", "", "btn primary") : ""}
      ${online && db.user.bound && !w.paired ? btn("pairGroup", "关联课题组群", "group", "btn primary") : ""}
      ${online && w.paired ? btn("testGroupBrief", "立即试发群晨报", "star", "btn primary") : ""}
      ${w.paired && !w.fixed ? btn("detachGroup", "解除群关联", "", "btn ghost") : ""}
      ${btn("wecomHelp", "查看指令", "", "btn ghost")}
    </div>
    <div class="hint">我的晨报 · ${db.rules.daily ? db.rules.time + "　" + deliveryLabel(false) : "已暂停"}<br>
    课题组晨报 · ${db.groupRules.daily ? db.groupRules.time + "　" + deliveryLabel(true) : "已暂停"}</div>
    <p class="fine">定时外发由主机和「真实投递」开关控制。${db.pairedDelivery ? "群推只使用已关联的企微群。" : ""}每位成员需分别绑定自己的企微。</p>
  </div>`;
}

function adminPage() {
  const features = {
    paper: "专业论文",
    ai: "AI 新闻",
    manual: "手动收录",
    ris: "RIS 导入",
    favorites: "个人收藏",
    weekly: "周报",
    summary: "AI 归纳",
    bot: "企微交互",
    delivery: "真实投递",
  };
  return `<section class="stack settings">
    ${heading(
      "管理后台",
      db.demo ? "本机演示 · 两位虚拟成员的资料仅供体验" : "仅管理公共来源、成员访问和群推荐",
      btn("groupPrefs", "群推荐设置", "prefs", "btn ghost"),
      "ADMINISTRATION",
    )}
    ${wecomPanel()}
    <div class="sheet">
      <div class="between sheet-head wrap"><h2>信息源同步</h2>${btn("refresh", db.refreshing ? "同步中…" : "同步已开启来源", "sync", "btn primary")}</div>
      <div class="source-list">
        ${db.sources
          .map((v) => {
            const h = db.health.find((x) => x.code === v.code);
            return `<div class="source between">
              <div class="source-info">
                <strong>${esc(v.name)}</strong>
                <small>${titles[v.topic]} · ${v.kind === "wechat" ? "公众号线索" : v.kind.toUpperCase()} · ${h?.success ? "上次成功 " + date(h.success) : "未同步"}</small>
              </div>
              <div class="tools">
                ${h?.error ? tag(h.error, "warn") : h ? tag(h.count + " 条", "ok") : ""}
                ${btn("refresh:" + v.code, "更新", "sync", "icon-btn only")}
                ${toggle("switch:" + v.code, "", db.modules[v.code], "开关 " + v.name)}
              </div>
            </div>`;
          })
          .join("")}
      </div>
    </div>

    <div class="sheet stack">
      <div class="sheet-head"><h2>功能开关</h2></div>
      <div class="fields">${Object.entries(features)
        .map(([k, v]) => toggle("switch:" + k, v, db.modules[k]))
        .join("")}</div>
      <p class="fine">模型${db.model ? "已配置" : "未配置"} · 调度${db.jobs ? "已运行" : "未启动"} · 外发${db.outbound ? "已开放" : "已关闭"}。停用来源将停止同步，历史资料保留。</p>
      <p class="fine">大模型 API · ${db.model && db.modules.summary ? "AI 归纳已开启，生成公共摘要和 AI 周报会调用模型。" : "当前未启用模型调用。"} 订阅、广告规则、关键词筛选、收藏和企微发送本身不消耗模型 token。</p>
      ${db.modules.summary ? `<div>${btn("enrich", "生成公共条目摘要", "star", "btn ghost")}</div>` : ""}
    </div>

    <div class="sheet">
      <div class="between sheet-head"><h2>成员管理</h2>${db.demo ? "" : btn("invite", "邀请成员", "plus", "btn ghost")}</div>
      <div class="source-list">
        ${db.members
          .map(
            (m) =>
              `<div class="between source"><span>${esc(m.name)}</span><span class="tools">${tag(m.admin ? "管理员" : !m.active ? "已停用" : m.registered || db.demo ? "成员" : "待激活")}${!m.admin && m.active && !db.demo ? btn("remove:" + m.id, "移除", "", "text-link") : ""}</span></div>`,
          )
          .join("")}
      </div>
    </div>
  </section>`;
}

function detail(id, g) {
  const o = g
    ? [...db.group, ...db.board, ...(team && weekData ? weekData.entries : [])].find((i) => i.id === +id)
    : get(id);
  if (!o) return;
  const moreSources = o.origins.filter((x) => x.url && x.url !== o.url);
  show(
    `${o.code} · ${titles[o.topic]}`,
    `<div class="detail-meta-block">
      <h3 class="detail-title">${esc(o.headline || o.title)}</h3>
      ${o.headline && o.title && o.headline.trim() !== o.title.trim() ? `<div class="fine">${esc(o.title)}</div>` : ""}
      ${o.authors ? `<div class="detail-authors">${esc(o.authors)}</div>` : ""}
      <div class="detail-meta-line">
        ${rubric(o.topic)}
        <span class="sep">·</span>
        <span>${esc(o.journal || o.source)}</span>
        <span class="sep">·</span>
        <span class="mono-date">${date(o.date)}</span>
        ${o.private ? `<span class="marker">私人资料</span>` : ""}
      </div>
      ${o.doi ? `<div class="detail-doi">DOI　<span>${esc(o.doi)}</span></div>` : ""}
      ${o.tags.length ? `<div class="detail-tags sub">${o.tags.map(esc).join(" · ")}</div>` : ""}
    </div>
    ${
      o.image
        ? `<figure class="detail-cover"><img src="${esc(o.image)}" alt="" referrerpolicy="no-referrer" loading="lazy" onerror="this.parentElement.hidden=true"></figure>`
        : ""
    }
    <div class="detail-prose-block">
      <div class="between wrap">
        <div class="detail-rubric">${o.generated ? "AI 解读 · " : ""}${esc(o.evidence)}</div>
        ${(o.excerpt && (o.type !== "paper" || o.evidence === "论文摘要")) || (o.type === "paper" && o.doi) ? btn("aiSummary:" + o.id + ":" + (g ? 1 : 0), o.generated ? "重新解读" : "AI 解读", "star", "text-link") : ""}
      </div>
      ${renderSummary(o.summary || o.excerpt || "暂无摘要。请通过原文核实研究结论。", "detail")}
    </div>
    ${o.summary && o.excerpt ? `<details class="excerpt-fold"><summary>查看原始摘录</summary><p class="detail">${esc(o.excerpt)}</p></details>` : ""}
    <div class="hint">${g ? "群推荐规则" : "个人规则"} · ${esc(g ? o.reason || "公开分享" : db.personal.find((a) => a.id === o.id)?.reason || db.rejected[o.id] || "未入选")}</div>
    ${o.type === "clue" ? `<div class="clue-box"><p class="sub">公众号报道仅作线索。确认题名和作者后，可关联一篇或多篇论文。</p>${btn("lookup:" + o.id, "核对并关联 DOI", "search", "btn ghost")}</div>` : ""}
    ${
      o.links.length
        ? `<div class="stack links-stack">${o.links
            .map((n) =>
              get(n) ? btn("detail:" + n, "关联论文 · " + get(n).title, "arrow", "text-link") : "",
            )
            .join("")}</div>`
        : ""
    }
    ${
      moreSources.length
        ? `<div class="origins-list">${moreSources
            .map((x) => ext(x.url, x.name + (x.private ? " · 私人来源" : "")))
            .join("")}</div>`
        : ""
    }
    ${o.wx && !g ? btn((o.blocked ? "wxRestore:" : "wxHide:") + o.id, o.blocked ? "恢复这篇文章" : "标为广告", "", "text-link") : ""}
    <div class="modal-foot between wrap">
      <div class="row">${saveButton(o)}${btn("share:" + o.id, "分享到课题组", "shared", "btn ghost")}</div>
      ${ext(o.url, "阅读原文")}
    </div>`,
  );
}

function importDialog() {
  show(
    "导入 RIS 题录",
    `<p class="hint">从文献鸟或文献管理器导出 UTF-8 格式的 RIS 文件。仅本人可见，核对确认后才会写入。</p>
    <input type="file" id="file" accept=".ris,.txt">
    <textarea id="ristext" placeholder="也可以直接粘贴 TY  - JOUR 开头的题录"></textarea>
    <div class="modal-foot">${btn("readris", "检查题录", "upload", "btn primary")}</div>`,
    "IMPORT",
  );
}

function submitDialog() {
  show(
    "收录内容",
    `<form id="submit" class="stack">
      <label>所属板块<select name="topic">${topicList()
        .map((t) => `<option value="${t}">${titles[t]}</option>`)
        .join("")}</select></label>
      <label>标题<input name="title" maxlength="700" placeholder="论文或报道标题"></label>
      <label>原文链接<input name="url" type="url" placeholder="https://…"></label>
      <label>论文 DOI<input name="doi" placeholder="选填，填写后优先使用 DOI 链接"></label>
      <label>摘录或说明<textarea name="excerpt" maxlength="8000" placeholder="请只填写可以保存的内容"></textarea></label>
      <div class="stack compact-toggles">
        <label class="check-row"><input name="clue" type="checkbox"><span>公众号或待核实线索</span></label>
        <label class="check-row"><input name="preprint" type="checkbox"><span>预印本</span></label>
        <label class="check-row"><input name="public" type="checkbox"><span>向课题组公开本次填写的全部内容</span></label>
      </div>
      <div class="modal-foot between wrap">${btn("lookup:0", "从 Crossref 核对 DOI", "search", "text-link")}<button class="btn primary">保存内容</button></div>
    </form>`,
    "MANUAL ENTRY",
  );
}

function preview() {
  show(
    "当前订阅预览",
    `<div class="hint">计划时间 ${db.rules.time} · ${db.rules.daily ? "已订阅" : "已暂停"}。这里展示当前规则的候选内容，正式投递还会排除已发送条目。</div>
    <div class="compact-list">${
      mine()
        .map(
          (o) =>
            `<div class="compact"><div class="compact-meta">${rubric(o.topic)}<span class="mono-code">${esc(o.code)}</span></div><strong class="compact-title">${esc(o.headline || o.title)}</strong><p class="sub">${esc(o.summary || (o.excerpt || "").slice(0, 260) || "仅题录")}</p><div class="between wrap"><small>${esc(o.reason)}</small>${ext(o.url, "原文")}</div></div>`,
        )
        .join("") || empty("无匹配内容")
    }</div>`,
    "BRIEF PREVIEW",
  );
}

function account() {
  show(
    "账号与身份",
    `<div class="row account-badge"><strong>${esc(db.user.name)}</strong>${tag(db.demo ? "仅本地演示" : db.user.bound ? "企微已绑定" : "未绑定企微")}</div>` +
      (db.demo
        ? `<p class="hint">这是独立的演示数据库，请勿导入敏感材料。正式部署时，成员使用各自的账号登录。</p><div class="stack">${btn("as:1", "海洋 · 材料模拟 / 管理员", "group", "btn ghost full")}${btn("as:2", "林溪 · 电池材料 / 成员", "group", "btn ghost full")}</div>`
        : `<div class="stack"><p class="sub">${botLabel()}</p>${db.user.bound ? btn("unbind", "解除企微绑定", "", "btn ghost full") : db.wecom?.state === "online" ? btn("bind", "生成企微私聊绑定码", "", "btn primary full") : ""}${btn("wecomHelp", "企微指令", "", "btn ghost full")}${btn("wecomRefresh", "刷新状态", "sync", "btn ghost full")}${btn("logout", "退出登录", "", "btn ghost full")}</div>`),
    "ACCOUNT",
  );
}

function download() {
  const w = weekData;
  const md = [
    "# " + (team ? "课题组" : "个人") + "周报",
    w.start + " — " + w.end,
    ...Object.keys(titles)
      .filter((t) => w.counts[t])
      .flatMap((t) => [
        "## " + titles[t],
        ...w.entries
          .filter((x) => x.topic === t)
          .map((x) =>
            [x.title, (x.actions || []).join(" / "), x.summary || x.excerpt, x.url].join("\n\n"),
          ),
      ]),
  ].join("\n\n");
  saveMarkdown(md, "weekly-" + w.end + ".md");
}

function saveMarkdown(md, filename) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([md], { type: "text/markdown" }));
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 500);
}

function drawer(open) {
  const side = $("#mobile-nav");
  if (!side) return;
  side.classList.toggle("open", open);
  const toggle = $('[data-act="menu"]');
  toggle.setAttribute("aria-expanded", String(open));
  if (open) $('[data-act="closemenu"]').focus();
  else toggle.focus({ preventScroll: true });
}

matchMedia("(max-width: 860px)").addEventListener("change", () => {
  if ($(".drawer.open")) drawer(false);
});

async function openIssue(action) {
  const [operation, scope, kind, day] = action.split(":");
  const group = scope === "group";
  const report = await api("edition/" + kind + "/" + day + "?group=" + group);
  const title = (group ? "课题组" : "个人") + (kind === "daily" ? "晨报" : "周报");
  const origin = report.mode === "catchup" ? "补生成" : "生成";
  const stamp =
    report.period + " · 计划 " + report.scheduled + " · " + report.created.slice(11, 16) + " " + origin;
  const warning = report.problems
    .map((x) => x.source + "（" + (x.last ? "上次成功 " + x.last.slice(0, 10) : "未成功采集") + "）")
    .join("、");
  const note = (x) => x.summary || x.excerpt || "仅题录，暂无可核实摘要。";
  const reason = (x) => x.reason || (x.actions || []).join(" / ");
  const source = (x) =>
    [x.journal || x.source, x.date, x.generated ? "AI 解读" : x.evidence].filter(Boolean).join(" · ");
  if (operation === "exportIssue") {
    const safe = (s) =>
      String(s || "")
        .replace(/\s+/g, " ")
        .replace(/[\\\x60*_#<>\[\]!|]/g, "\\$&");
    const sections = ["# " + title, stamp];
    if (warning) sections.push("部分来源未同步成功 · " + safe(warning));
    for (const [topic, name] of Object.entries(titles)) {
      const rows = report.entries.filter((x) => x.topic === topic);
      if (!rows.length) continue;
      sections.push("## " + name);
      for (const x of rows) {
        sections.push(
          "### " + x.code + " " + safe(x.headline || x.title),
          safe(source(x)),
          safe(reason(x)),
          safe(note(x)),
        );
        if (x.url) sections.push("<" + x.url + ">");
      }
    }
    if (!report.entries.length) sections.push("本期没有可见条目。");
    saveMarkdown(sections.join("\n\n"), scope + "-" + kind + "-" + day + ".md");
    return;
  }
  show(
    title + " · " + day,
    `<div class="between wrap"><small>${esc(stamp)}</small>${btn("exportIssue:" + scope + ":" + kind + ":" + day, "导出 Markdown", "down", "btn ghost")}</div>
    ${warning ? `<p class="issue-warning">部分来源未同步成功 · ${esc(warning)}</p>` : ""}
    ${report.hidden ? `<p class="fine">按当前可见范围隐藏了 ${report.hidden} 条。</p>` : ""}
    <div class="compact-list">${
      report.entries
        .map(
          (x) => `<article class="compact">
      <div class="compact-meta">${rubric(x.topic)} <span class="mono-code">${esc(x.code)}</span> ${esc(source(x))}</div>
      <h3 class="compact-title">${esc(x.headline || x.title)}</h3>
      <p class="detail">${esc(note(x))}</p>
      <div class="between wrap"><small>${esc(reason(x))}</small><div class="row">${ext(x.url)}${get(x.id) ? saveButton(x) : ""}</div></div>
    </article>`,
        )
        .join("") || empty("本期没有可见条目")
    }</div>`,
  );
}

let wechrssPoll = 0;

function stopWechrssPoll(cancelRemote = false) {
  if (wechrssPoll) {
    clearTimeout(wechrssPoll);
    wechrssPoll = 0;
    if (cancelRemote) api("wechrss/login/cancel", {}).catch(() => {});
  }
}

modal.addEventListener("close", () => stopWechrssPoll(true));

async function followWechrss(data) {
  const r = await api("wechrss/follow", data);
  if (r.feed) {
    feedMode = r.feed;
    limit = 15;
  }
  await reload();
  if (r.pending) toast("链接已暂存，" + r.error);
  else toast(r.error || "已订阅 " + r.name + " · " + r.count + " 篇");
}

function renderWechrssModal(st) {
  const box = $("#wechrssQrBox");
  if (!box) return;
  const login = st.login || {};
  const msg = $("#wechrssQrMsg");
  if (msg) msg.textContent = login.message || "正在获取微信登录二维码…";
  const img = $("#wechrssQrImg");
  if (img && login.qr) {
    img.src = login.qr;
    img.hidden = false;
  }
}

async function act(action, el) {
  const [a, id, extra] = action.split(":");
  if (a === "zoomCover") {
    if (id === "cover") {
      const items = mine();
      show(
        "本期封面",
        `<div class="lightbox-wrap">
          <div class="lightbox-cover-art">${editionHeroSvg(items)}</div>
          <div class="modal-foot between wrap">
            <span class="fine">${esc((db?.today?.period || db?.time || "").slice(0, 10))} · 研讯每日科研晨报</span>
            ${btn("savePoster:mine", "下载整期晨报长图", "down", "btn ghost")}
          </div>
        </div>`,
        "EDITION COVER",
      );
      return;
    }
    const item = get(id);
    if (!item?.image) return;
    show(
      item.headline || item.title,
      `<div class="lightbox-wrap">
        <img class="lightbox-img" src="${esc(item.image)}" alt="" referrerpolicy="no-referrer">
        <div class="modal-foot between wrap">
          <span class="fine">${esc(item.journal || item.source)} · ${shortDate(item.date)}</span>
          ${ext(item.url, "阅读原文")}
        </div>
      </div>`,
      "COVER PREVIEW",
    );
    return;
  }
  if (a === "scrollItem") {
    const target = $("#brief-item-" + id);
    if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
    return;
  }
  if (a === "scrollTop") {
    window.scrollTo({ top: 0, behavior: "smooth" });
    return;
  }
  if (a === "savePoster") {
    const scope = id === "group" ? "group" : "mine";
    const link = document.createElement("a");
    link.href = "/api/poster/daily?scope=" + scope;
    link.download = "lab-brief-" + (db?.today?.period || "daily") + ".png";
    document.body.append(link);
    link.click();
    link.remove();
    toast("正在生成并下载报刊风晨报长图…");
    return;
  }
  if (a === "llmTest") {
    const old = el.innerHTML;
    el.disabled = true;
    el.textContent = "测试中…";
    try {
      const r = await api("llm/test", {});
      toast("连接成功 · " + r.model + "（" + r.ms + " ms）");
    } finally {
      el.disabled = false;
      el.innerHTML = old;
    }
    return;
  }
  if (a === "llmClear") {
    if (!confirm("清除你自己的大模型 API 配置和 Key？已生成的历史解读会保留。")) return;
    await api("llm/clear", {});
    await reload();
    toast("已清除个人模型 API 配置");
    return;
  }
  if (a === "searchTest") {
    const old = el.innerHTML;
    el.disabled = true;
    el.textContent = "测试中…";
    try {
      const q = id ? "?provider=" + encodeURIComponent(id) : "";
      const r = await api("search/test" + q, {});
      toast(`搜索正常 · ${r.provider.toUpperCase()} 返回 ${r.count} 条（${r.ms} ms）` + (r.sample ? "：" + r.sample : ""));
    } finally {
      el.disabled = false;
      el.innerHTML = old;
    }
    return;
  }
  if (a === "searchClear") {
    const label = id ? id.toUpperCase() : "全部联网搜索";
    if (!confirm(`清除你的 ${label} API Key？`)) return;
    const q = id ? "?provider=" + encodeURIComponent(id) : "";
    await api("search/clear" + q, {});
    await reload();
    toast(`已清除 ${label} 配置`);
    return;
  }
  if (a === "aiSummary") {
    const old = el.innerHTML;
    el.disabled = true;
    el.textContent = "解读中…";
    try {
      await api("doc/" + id + "/summarize", {});
      await reload();
      detail(id, extra === "1");
      toast("已生成中文标题与解读");
    } finally {
      el.disabled = false;
      el.innerHTML = old;
    }
    return;
  }
  if (a === "wechrssLogout") {
    if (!confirm("退出你自己的微信读书登录？已同步的文章和收藏会保留。")) return;
    await api("wechrss/logout", {});
    await reload();
    toast("已退出微信读书登录");
    return;
  }
  if (a === "wechrssLogin") {
    stopWechrssPoll(false);
    let st;
    try {
      st = await api("wechrss/login/start", {});
    } catch (err) {
      toast(err.message);
      return;
    }
    show(
      "个人微信读书扫码登录",
      `<div id="wechrssQrBox" class="stack">
        <p id="wechrssQrMsg">${esc(st.login?.message || "正在生成微信登录二维码…")}</p>
        <img id="wechrssQrImg" width="240" height="240" alt="微信读书登录二维码" style="background:white;align-self:center;border-radius:8px" ${st.login?.qr ? `src="${esc(st.login.qr)}"` : "hidden"}>
        <p class="fine">请在微信里核对授权页面，仅在确认是微信读书登录后确认。凭据仅保存在本机并归你本人使用。</p>
      </div>`,
      "WECHRSS",
    );
    const poll = async () => {
      if (!$("#wechrssQrBox")?.isConnected) return;
      try {
        const cur = await api("wechrss/status");
        const s = cur.login?.status || "idle";
        renderWechrssModal(cur);
        if (s === "success") {
          stopWechrssPoll(false);
          if (modal.open) modal.close();
          await reload();
          toast("微信读书登录成功");
          return;
        }
        if (["expired", "declined", "cancelled", "error"].includes(s)) {
          stopWechrssPoll(false);
          toast(cur.login?.message || "扫码登录未完成");
          return;
        }
        wechrssPoll = setTimeout(poll, 1500);
      } catch (err) {
        stopWechrssPoll(false);
        toast(err.message);
      }
    };
    wechrssPoll = setTimeout(poll, 1200);
    return;
  }
  if (a === "wechrssRetry" || a === "wechrssForget") {
    const p = db.wechat.pending[Number(id)];
    if (a === "wechrssRetry") return followWechrss(p);
    await api("wechrss/forget", p);
    return reload();
  }
  if (a === "wxView" || a === "wxMore") {
    if (a === "wxMore") limit += 15;
    else {
      feedMode = id;
      limit = 15;
    }
    page();
    if (a === "wxView") $("#wxPosts").scrollIntoView({ block: "start" });
    return;
  }
  if (a === "wxHide" || a === "wxRestore") {
    await api("wechat/mark/" + id + "?hide=" + (a === "wxHide"), {});
    modal.close();
    await reload();
    toast(a === "wxHide" ? "已过滤，可在公众号页恢复" : "已恢复");
    return;
  }
  if (["wxCatalog", "wxSync", "wxRemove"].includes(a)) {
    if (a === "wxRemove" && !confirm("停止这个公众号的个人订阅？已收藏的文章会保留。")) return;
    const old = el.innerHTML;
    el.textContent = "处理中…";
    try {
      const r = await api("wechat/" + { wxCatalog: "catalog", wxSync: "sync", wxRemove: "remove" }[a], {
        feed: id,
      });
      if (a === "wxRemove") feedMode = "all";
      await reload();
      toast(r.error || (a === "wxRemove" ? "已取消订阅" : a === "wxSync" ? "同步完成" : "目录已更新"));
    } finally {
      el.innerHTML = old;
    }
    return;
  }
  if (a === "issue" || a === "exportIssue") return openIssue(action);
  if (a === "go" && ["home", "log", "library", "group", "admin", "wechat"].includes(id))
    db = await api("dashboard");
  if (a === "go") return go(id);
  if (a === "menu") return drawer(!$(".drawer.open"));
  if (a === "closemenu") return drawer(false);
  if (a === "q") {
    const q = el?.dataset.q || "";
    term = q;
    limit = 15;
    topic = "all";
    feedMode = "all";
    const input = $("#search");
    if (input) input.value = q;
    if (!["home", "library", "saved", "group", "shared"].includes(view)) {
      view = "library";
      team = false;
      draft = null;
    }
    page();
    window.scrollTo({ top: 0, behavior: "instant" });
    return;
  }
  if (a === "clearsearch") {
    term = "";
    limit = 15;
    topic = "all";
    const input = $("#search");
    if (input) input.value = "";
    page();
    return;
  }
  if (a === "more") {
    limit += 20;
    page();
    return;
  }
  if (a === "board") {
    feedMode = id;
    limit = 15;
    topic = "all";
    page();
    return;
  }
  if (a === "topic") {
    topic = id;
    limit = 15;
    page();
    const filter = $(".filter-bar");
    if (
      filter.getBoundingClientRect().top <
      parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop)
    ) {
      filter.scrollIntoView({ block: "start", behavior: "instant" });
    }
    $('.topic-tabs [aria-pressed="true"]').focus({ preventScroll: true });
    return;
  }
  if (a === "close") return modal.close();
  if (a === "join" || a === "login") return login(a === "join");
  if (a === "account") return account();
  if (a === "as") {
    await api("login", { demo: +id });
    weekData = null;
    risText = "";
    db = await api("dashboard");
    return go("home");
  }
  if (a === "logout") {
    await api("logout", {});
    modal.close();
    if ($("#toast")) document.body.append($("#toast"));
    modal.replaceChildren();
    db = draft = weekData = null;
    risText = "";
    login();
    return;
  }
  if (a === "preview") return preview();
  if (a === "detail" || a === "gdetail") return detail(id, a === "gdetail");
  if (a === "save") {
    const unsave = get(id).activity.save;
    await api("item/" + id + "/" + (unsave ? "unsave" : "save"), {});
    modal.close();
    await reload();
    toast(unsave ? "已取消收藏" : "已加入我的收藏");
    return;
  }
  if (a === "share") {
    const o = get(id);
    show(
      "分享到课题组",
      `<h3 class="share-title">${esc(o.title)}</h3><p class="sub">${esc(o.authors)} · ${esc(o.journal)} ${date(o.date)}</p><p class="fine url-line">${esc(o.url)}</p><p class="hint">确认后，组员可在网站查看公开题录和分享记录。私人摘录不公开。请确保链接不含个人访问凭证。已有公共条目只记录分享。</p><div class="modal-foot">${btn("confirmshare:" + id, "确认分享", "shared", "btn primary")}</div>`,
      "SHARE",
    );
    return;
  }
  if (a === "confirmshare") {
    await api("item/" + id + "/share", {});
    modal.close();
    await reload();
    toast("已记录在课题组周报中");
    return;
  }
  if (a === "submit") return submitDialog();
  if (a === "ris") return importDialog();
  if (a === "readris") {
    risText = $("#ristext").value || (await $("#file").files[0]?.text());
    if (!risText) throw Error("请先选择文件或粘贴题录");
    const rows = await api("ris", { text: risText });
    show(
      `核对题录 · ${rows.length} 篇`,
      `<p class="hint">共 ${rows.filter((x) => x.duplicate).length} 条已有记录，将合并归档，公共来源不受影响。</p><div class="compact-list">${rows
        .map(
          (x) =>
            `<div class="compact"><strong class="compact-title">${esc(x.title)}</strong><p class="sub">${esc(x.authors)} · ${esc(x.journal)} · ${esc(x.date)}</p><div class="row wrap"><small class="mono-code">${esc(x.doi)}</small>${x.duplicate ? tag("已收录") : ""}${x.missing.length ? tag("缺少 " + x.missing.join(" / "), "warn") : ""}</div></div>`,
        )
        .join(
          "",
        )}</div><div class="modal-foot">${btn("confirmris", "导入到个人资料库", "upload", "btn primary")}</div>`,
      "RIS CHECK",
    );
    return;
  }
  if (a === "confirmris") {
    await api("ris?confirm=true", { text: risText });
    risText = "";
    await reload();
    await go("library");
    toast("已完成私人导入");
    return;
  }
  if (a === "lookup") {
    const v = id === "0" ? $("#submit [name=doi]")?.value || "" : get(id)?.candidates[0] || "";
    show(
      "核对 DOI",
      `<input id="doi" value="${esc(v)}" placeholder="10.…"><div class="sub">仅将 DOI 发送至 Crossref 检索公开题录。</div><div class="modal-foot">${btn("check:" + id, "查询题录", "search", "btn primary")}</div>`,
      "CROSSREF",
    );
    return;
  }
  if (a === "check") {
    const x = await api("lookup", { doi: $("#doi").value, clue: +id });
    modal.dataset.doi = x.doi;
    show(
      "请核对标题和作者",
      `<h3 class="share-title">${esc(x.title)}</h3><p class="sub">${esc(x.authors)}</p><small class="mono-date">${esc(x.journal)} · ${esc(x.date)}</small><div>${ext(x.url, "查看 DOI 页面")}</div><div class="modal-foot">${btn("link:" + id, "确认并收为私人题录", "", "btn primary")}</div>`,
      "CONFIRM RECORD",
    );
    return;
  }
  if (a === "link") {
    const r = await api("link", { doi: modal.dataset.doi, clue: +id });
    await reload();
    detail(r.id);
    return;
  }
  if (a === "scope" || a === "groupPrefs") {
    team = a === "groupPrefs" || id === "team";
    draft = null;
    if (a === "groupPrefs") {
      view = "prefs";
      term = "";
      draw();
      return;
    }
    if (view === "week") weekData = await api("week?group=" + team);
    page();
    return;
  }
  if (a === "toggleDateMenu") {
    dateMenuOpen = !dateMenuOpen;
    page();
    return;
  }
  if (a === "closeDateMenu") {
    dateMenuOpen = false;
    page();
    return;
  }
  if (a === "pickDailyDate") {
    dateMenuOpen = false;
    if (db.today && id === db.today.period) {
      activeEdition = null;
      page();
      window.scrollTo({ top: 0, behavior: "smooth" });
      return;
    }
    try {
      activeEdition = await api("edition/daily/" + encodeURIComponent(id) + "?group=false");
      page();
      window.scrollTo({ top: 0, behavior: "smooth" });
    } catch (err) {
      toast(err.message || "该日期暂无早报存档");
    }
    return;
  }
  if (a === "cycleFontSize") {
    const idx = FONT_MODES.findIndex(([k]) => k === fontSizeMode);
    fontSizeMode = FONT_MODES[(idx + 1) % FONT_MODES.length][0];
    localStorage.setItem("lab_brief_font_size", fontSizeMode);
    document.documentElement.dataset.fontSize = fontSizeMode;
    draw();
    toast("阅读字号已切换为：" + fontSizeLabel());
    return;
  }
  if (a === "shareBrief") {
    const issue = activeEdition || db.today;
    const entries = issue ? issue.entries : mine();
    const period = issue?.period || (db.time || "").slice(0, 10);
    const lines = [
      `研讯早报 · ${period}（共 ${entries.length} 条）`,
      ...entries.map((x, i) => `${i + 1}. ${x.headline || x.title}（${x.journal || x.source}）`),
    ];
    try {
      await navigator.clipboard.writeText(lines.join("\n"));
      toast("已复制本期早报目录到剪贴板");
    } catch {
      toast("复制失败，请手动选中复制");
    }
    return;
  }
  if (a === "fillProfile") {
    if (draft) {
      draft.profile = db.defaultProfile || "";
      page();
      toast("已填入默认模板，记得点击保存设置");
    }
    return;
  }
  if (a === "runCuration") {
    toast("正在调用个人大模型进行语义精筛与高密度解读，请稍候…");
    const r = await api("curation/run", {});
    await reload();
    toast(`精筛完成：入选 ${r.count} 篇` + (r.rejectedCount ? `，附 ${r.rejectedCount} 条取舍说明` : ""));
    return;
  }
  if (a === "source") {
    const v = db.sources.find((x) => x.code === id),
      q = draft.topics[v.topic];
    q.sources = q.sources.includes(v.name)
      ? q.sources.filter((n) => n !== v.name)
      : [...q.sources, v.name];
    page();
    return;
  }
  if (a === "simulate" || a === "saveRules") {
    const r = await api("rules?group=" + team + "&preview=" + (a === "simulate"), draft);
    if (a === "simulate") {
      show(
        `匹配预览 · ${r.items.length} 条`,
        `<p class="sub">仅预览本次修改，尚未保存。</p><div class="compact-list">${r.items
          .map(
            (x) =>
              `<div class="compact"><strong class="compact-title">${esc(x.title)}</strong><p class="sub">命中　${esc(x.reason)}</p></div>`,
          )
          .join(
            "",
          )}</div><details class="excerpt-fold"><summary>排除的条目</summary><div class="compact-list">${Object.entries(
          r.reject,
        )
          .map(
            ([k, v]) =>
              `<div class="compact"><strong>${esc(team ? "R" + k : get(k)?.title)}</strong><p class="sub">${esc(v)}</p></div>`,
          )
          .join("")}</div></details>`,
        "SIMULATION",
      );
      return;
    }
    draft = null;
    await reload();
    toast(team ? "群推荐规则已保存" : "个人订阅已保存");
    return;
  }
  if (a === "refresh") {
    await api("admin/refresh" + (id ? "?code=" + id : ""), {});
    db.refreshing = true;
    page();
    toast("已开始同步公开来源");
    const poll = async () => {
      try {
        if (view !== "admin") return;
        await reload();
        if (db.refreshing) setTimeout(poll, 1800);
        else toast("同步结束，请查看各来源状态");
      } catch (e) {
        toast(e.message);
      }
    };
    setTimeout(poll, 1500);
    return;
  }
  if (a === "enrich") {
    const r = await api("admin/enrich", {});
    await reload();
    toast("已生成 " + r.count + " 条摘要");
    return;
  }
  if (a === "export") return download();
  if (a === "analysis") {
    if (!confirm("本周条目的标题、摘要和操作类型将发送至已配置的模型，是否继续？")) return;
    const r = await api("analysis?group=" + team, {});
    show("本周主题回顾", `<p class="detail">${esc(r.result)}</p>`, "SYNTHESIS");
    return;
  }
  if (a === "invite") {
    show(
      "邀请新成员",
      '<form id="invite" class="stack"><label>成员名<input name="name" placeholder="输入成员姓名" required></label><div class="modal-foot"><button class="btn primary">生成一次性邀请码</button></div></form>',
      "INVITATION",
    );
    return;
  }
  if (a === "remove" && confirm("移除后，该成员将无法登录或接收新推送。继续吗？")) {
    await api("admin/remove/" + id, {});
    await reload();
    return;
  }
  if (a === "wecomSetup") {
    show(
      "连接智能机器人",
      `<form id="wecomSetup" class="stack" autocomplete="off" method="post">
    <p class="sub">填写专用长连接机器人的凭据。连接后会响应成员指令，定时外发保持当前设置。首次认证成功后，此库仅接受同一机器人。</p>
    <label>Bot ID<input type="password" name="bot" autocomplete="off" required maxlength="512"></label>
    <label>Secret<input type="password" name="secret" autocomplete="new-password" required maxlength="512"></label>
    <button class="btn primary">连接并开启企微交互</button></form>`,
      "WECOM",
    );
    return;
  }
  if (a === "wecomRefresh") {
    modal.close();
    await reload();
    toast(botLabel());
    return;
  }
  if (a === "testGroupBrief") {
    if (!confirm("确认立即向已关联的课题组企微群发送一条今天的晨报？（群内所有成员可见）")) return;
    const old = el.innerHTML;
    el.disabled = true;
    el.textContent = "正在生成并发送…";
    try {
      const r = await api("admin/wecom/test-group-brief", {});
      toast("已成功发送到课题组群（共 " + r.accepted + " 段）");
    } finally {
      el.disabled = false;
      el.innerHTML = old;
    }
    return;
  }
  if (a === "wecomHelp") {
    show(
      "企微指令",
      `<p>先从账号菜单生成绑定码，私聊发给机器人。群内操作需先关联课题组群，并 @机器人。</p>
    <p class="sub">把示例编号换成当前阅读室的条目编号。点击卡片上的「收藏到研讯」即可同步到网站，按钮有效 7 天。</p>
    <code class="code-box">卡片 R0001<br>收藏 R0001<br>取消收藏 R0001</code>
    <p>私聊收录仅自己可见，群里收录向全组公开。板块可选论文、AI。</p><code class="code-box">收录 论文 链接 标题</code>
    <p>以下内容请在私聊中查询或修改。</p><code class="code-box">我的收藏<br>我的周报<br>订阅晨报<br>退订</code>`,
      "WECOM",
    );
    return;
  }
  if (
    a === "detachGroup" &&
    confirm("解除当前群的互动关联？原群卡片将失效。单独配置的 Webhook 投递不受影响。")
  ) {
    await api("admin/detach-group", {});
    await reload();
    return;
  }
  if (a === "bind" || a === "pairGroup") {
    const pair = a === "pairGroup";
    const r = await api(pair ? "admin/pair-group" : "bind", {});
    show(
      pair ? "关联课题组群" : "企微绑定",
      `<p class="sub">${pair ? "把机器人加入目标内部群。请在 10 分钟内，用本人已绑定的企微，在群里 @机器人 后发送以下指令。" : "10 分钟内，向可信的课题组机器人私聊发送下方指令，请勿发到群里。"}</p><code class="code-box">${pair ? "关联群" : "绑定"} ${esc(r.token)}</code>${btn("wecomRefresh", "已发送，刷新状态", "sync", "btn ghost")}`,
      "BINDING",
    );
    return;
  }
  if (a === "unbind" && confirm("解除绑定并停止个人投递？")) {
    await api("unbind", {});
    modal.close();
    await reload();
  }
}

document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-act]");
  if (dateMenuOpen && !e.target.closest(".date-control")) {
    dateMenuOpen = false;
    page();
    if (!b) return;
  }
  if ($(".side.open") && !e.target.closest(".side") && b?.dataset.act !== "menu") {
    e.preventDefault();
    drawer(false);
    return;
  }
  if (!b || busy) return;
  if (b.closest(".drawer") && b.dataset.act !== "closemenu") drawer(false);
  busy = true;
  try {
    await act(b.dataset.act, b);
  } catch (err) {
    toast(err.message);
  } finally {
    busy = false;
  }
});

function updateFeedHint() {
  const select = $("#wxFeed"),
    hint = $("#wxHint");
  const missing = select.options.length === 1 && !select.value;
  hint.hidden = !missing && select.value !== "ai4mat-index";
  hint.textContent = missing
    ? "目录暂未收录。可尝试更新目录，或在「收录内容」粘贴单篇微信文章链接。"
    : "AI4Mat前沿来自开物量子公开转载索引。仅收录明确署名并附微信原文的文章，按转载日期排序，可能缺篇或滞后。";
  $("#wxAdd button").disabled = missing;
}

document.addEventListener("input", (e) => {
  const q = e.target;
  if (q.id === "wxQuery") {
    $("#wxFeed").innerHTML = wxChoices(q.value);
    if ($("#wxFeed").options.length > 1)
      $("#wxFeed").insertAdjacentHTML("afterbegin", '<option value="" selected>请选择公众号</option>');
    updateFeedHint();
    return;
  }
  if (q.id === "wxFeed") updateFeedHint();
  if (q.id === "search") {
    term = q.value.trim();
    limit = 15;
    topic = "all";
    feedMode = "all";
    if (!["home", "library", "saved", "group", "shared"].includes(view)) {
      view = "library";
      team = false;
      draft = null;
    }
    page();
  }
  if (q.dataset.rule) {
    const [a, b] = q.dataset.rule.split(".");
    if (b)
      draft.topics[a][b] =
        b === "limit"
          ? +q.value
          : q.value
              .split(/[,，;；\n]/)
              .map((t) => t.trim())
              .filter(Boolean);
    else draft[a] = a === "week_day" ? +q.value : q.value;
  }
});

document.addEventListener("change", async (e) => {
  const q = e.target,
    key = q.dataset.toggle;
  if (q.id === "searchProvider" && db?.websearch?.providers) {
    const p = db.websearch.providers[q.value] || db.websearch.providers.tavily;
    if (!p) return;
    const reg = $("#searchRegLink"),
      hint = $("#searchHint"),
      key = $("#searchKey");
    if (reg) {
      reg.href = p.regUrl || "";
      reg.hidden = !p.regUrl;
    }
    if (hint) hint.textContent = p.hint || "";
    if (key) key.value = "";
    return;
  }
  if (q.id === "llmProvider" && db?.llm?.providers) {
    const p = db.llm.providers[q.value] || db.llm.providers.custom;
    if (!p) return;
    const baseInput = $("#llmBaseUrl"),
      modelInput = $("#llmModel"),
      protoWrap = $("#llmProtoWrap"),
      protoInput = $("#llmProtocol"),
      modelsList = $("#llmModels"),
      regLink = $("#llmRegLink"),
      keyInput = $("#llmKey");
    if (baseInput) baseInput.value = p.baseUrl || "";
    if (modelInput) modelInput.value = p.model || "";
    if (protoInput) protoInput.value = p.protocol || "openai";
    if (protoWrap) protoWrap.hidden = q.value !== "custom";
    if (modelsList) modelsList.innerHTML = (p.models || []).map((m) => `<option value="${esc(m)}">`).join("");
    if (regLink) {
      regLink.href = p.regUrl || "";
      regLink.hidden = !p.regUrl;
    }
    if (keyInput) {
      keyInput.value = "";
      keyInput.placeholder = q.value === "ollama" ? "本地 Ollama 可留空" : "粘贴你的 API Key";
    }
    return;
  }
  if (q.id === "filter") {
    feedMode = q.value;
    limit = 15;
    page();
  }
  if (!key) return;
  if (key.startsWith("switch:")) {
    if (
      q.checked &&
      ["switch:bot", "switch:delivery", "switch:summary"].includes(key) &&
      !confirm("开启后会使用已配置的外部服务，是否确认？")
    ) {
      q.checked = false;
      return;
    }
    try {
      await api("admin/switch/" + key.split(":")[1] + "?on=" + q.checked, {});
      await reload();
    } catch (err) {
      q.checked = !q.checked;
      toast(err.message);
    }
    return;
  }
  const [a, b] = key.split(".");
  if (b) draft.topics[a][b] = q.checked;
  else draft[a] = q.checked;
  if (b === "enabled") page();
});

document.addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target,
    data = Object.fromEntries(new FormData(form));
  if (busy) return;
  busy = true;
  try {
    if (form.id === "searchForm") {
      const b = form.querySelector("button[type=submit]");
      b.disabled = true;
      b.textContent = "保存中…";
      try {
        const queries = String(data.queries || "")
          .split(/\r?\n/)
          .map((x) => x.trim())
          .filter(Boolean);
        const engines = {};
        for (const code of Object.keys(db?.websearch?.providers || { tavily: 1, bocha: 1 })) {
          const keyVal = String(data[`eng_${code}_key`] || "").trim();
          const checked = form.querySelector(`input[name="eng_${code}_on"]`)?.checked ?? false;
          engines[code] = {
            apiKey: keyVal,
            enabled: keyVal ? true : checked,
          };
        }
        await api("search/config", {
          engines,
          queries,
          days: +(data.days || 3),
          enabled: form.querySelector('input[name="enabled"]')?.checked ?? true,
        });
        await reload();
        toast("已保存个人联网搜索配置");
      } finally {
        b.disabled = false;
        b.textContent = "保存搜索配置";
      }
      return;
    }
    if (form.id === "llmForm") {
      const b = form.querySelector("button[type=submit]");
      b.disabled = true;
      b.textContent = "保存中…";
      try {
        await api("llm/config", {
          provider: data.provider,
          baseUrl: data.baseUrl,
          model: data.model,
          protocol: data.protocol || "openai",
          apiKey: data.apiKey || "",
          autoDaily: form.querySelector('input[name="autoDaily"]')?.checked ?? true,
        });
        await reload();
        toast("已保存个人模型 API 配置");
      } finally {
        b.disabled = false;
        b.textContent = "保存配置";
      }
      return;
    }
    if (form.id === "wechrssAdd") {
      const b = form.querySelector("button");
      b.disabled = true;
      b.textContent = "正在识别…";
      try {
        await followWechrss(data);
      } finally {
        b.disabled = false;
        b.textContent = "识别并订阅";
      }
      return;
    }
    if (form.id === "wxAdd") {
      const b = form.querySelector("button");
      b.textContent = "正在同步…";
      b.disabled = true;
      try {
        const r = await api("wechat/follow", data);
        feedMode = data.feed;
        limit = 15;
        await reload();
        toast(r.error || "已订阅，取得 " + r.count + " 篇文章");
      } finally {
        b.disabled = false;
        b.textContent = "订阅并同步";
      }
      return;
    }
    if (form.id === "wecomSetup") {
      form.reset();
      await api("admin/connect", data);
      modal.close();
      await reload();
      toast("正在连接，请稍后刷新状态");
      return;
    }
    if (form.id === "login") {
      await api("login", data);
      db = await api("dashboard");
      await go(location.hash === "#wechat" && db.wechat ? "wechat" : "home");
    }
    if (form.id === "submit") {
      if (data.public && !confirm("确认向全组公开此次填写的链接和摘录？")) return;
      const r = await api("submit", data);
      await reload();
      await go("library");
      detail(r.id);
    }
    if (form.id === "invite") {
      const r = await api("admin/invite", data);
      await reload();
      show(
        "邀请码 · 24 小时有效",
        `<p class="sub">请私下转交给对应成员，仅能激活一次。</p><code class="code-box">${esc(r.token)}</code>`,
        "INVITE CODE",
      );
    }
  } catch (err) {
    toast(err.message);
  } finally {
    busy = false;
  }
});

document.addEventListener("keydown", (e) => {
  if (e.isComposing || e.keyCode === 229) return;
  if ($(".drawer.open")) {
    if (e.key === "Escape") drawer(false);
    if (e.key === "Tab") {
      const buttons = $$(".drawer button:not(:disabled)");
      const start = buttons[0],
        end = buttons.at(-1);
      if (document.activeElement === (e.shiftKey ? start : end)) {
        e.preventDefault();
        (e.shiftKey ? end : start).focus();
      }
    }
    return;
  }
  const tagName = e.target?.tagName || "";
  const typing = ["INPUT", "TEXTAREA", "SELECT"].includes(tagName);
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && !modal.open && $("#search")) {
    e.preventDefault();
    $("#search").focus();
    $("#search").select();
    return;
  }
  if (e.key === "/" && !modal.open && $("#search") && !typing) {
    e.preventDefault();
    $("#search").focus();
    $("#search").select();
    return;
  }
  if (e.key === "Escape") {
    if (e.target?.id === "search") {
      if (term) {
        term = "";
        e.target.value = "";
        page();
      } else {
        e.target.blur();
      }
      return;
    }
  }
  if (
    !modal.open &&
    !typing &&
    !e.ctrlKey &&
    !e.metaKey &&
    !e.altKey &&
    (e.key === "j" || e.key === "k")
  ) {
    const items = $$(".lead-title-btn, .entry-title-btn");
    if (!items.length) return;
    e.preventDefault();
    const cur = items.indexOf(document.activeElement);
    const next =
      e.key === "j" ? Math.min(cur + 1, items.length - 1) : Math.max(cur <= 0 ? 0 : cur - 1, 0);
    items[next].focus({ preventScroll: true });
    items[next].scrollIntoView({ block: "nearest", behavior: "instant" });
  }
});

boot().catch((e) => {
  root.innerHTML = `<div class="loading"><span>研讯</span>未能打开阅读室：${esc(e.message)}</div>`;
});

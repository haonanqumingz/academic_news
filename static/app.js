import { esc, btn, icon, tag, heading } from "./js/ui.js";
import { mountReadingTool } from "./js/reading-settings.js";
import { provenance, relatedPapers, relatedResults, trackingOptions } from "./js/discovery.js";
import { mountWxFinder, wechatHelp, wxArticleLink, wxFinder, wxMatches, wxProvider } from "./js/wechat-finder.js";
import { mountWeread } from "./js/weread.js";
import { managementPage, manage } from "./js/data-management.js";
import { mountUpdates } from "./js/updates.js";
import { mountBackups, backupAction } from "./js/backups.js";
import { markKeys, readingHint, readingKey, rememberReadingFocus } from "./js/reading-keys.js";
import { watchSettings, topicPicker, mergedTopics } from "./js/zotero-topics.js";
import { settingsFrame, isSetting, toolsPage, pushPage } from "./js/settings.js";

const $ = (s) => document.querySelector(s),
  $$ = (s) => Array.from(document.querySelectorAll(s)),
  root = $("#root"),
  modal = $("#modal");

const titles = { paper: "专业论文", ai: "AI 新闻" },
  routes = {
    home: "我的晨报",
    library: "全部资讯",
    github: "GitHub 周报",
    wechat: "公众号",
    ablesci: "科研通",
    group: "群内推荐",
    saved: "我的收藏",
    insights: "科研洞察",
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
  personalMode = false,
  timer,
  draft,
  risText = "",
  weekData,
  readingTab = "all",
  projectFilter = "",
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

const isDailyPost = (o) => personalMode && o?.wx && o.type === "clue" && o.topic === "paper";

function columnFor(o) {
  if (o.topic === "ai") return "ai";
  if (isDailyPost(o)) return "wechat";
  const src = String(o.source || "");
  if (src.startsWith("联网检索") || o.wx || o.type === "clue") return "news";
  if (o.preprint || /arxiv/i.test(src) || /^arXiv:/i.test(String(o.journal || ""))) return "arxiv";
  return "journal";
}

function groupIntoColumns(items) {
  const defs = [
    ["journal", personalMode ? "期刊与个人收录" : "顶刊正式发表"],
    ["news", personalMode ? "高校新闻与其他线索" : "高校新闻与公众号"],
    ["arxiv", personalMode ? "预印本" : "arXiv 一手前沿"],
    ["ai", "AI 前沿动态"],
    ["wechat", "公众号精选"],
  ];
  const map = new Map(defs.map(([k, label]) => [k, { key: k, label, items: [] }]));
  for (const o of items) {
    const k = columnFor(o);
    (map.get(k) || map.get("journal")).items.push(o);
  }
  return [...map.values()].filter((g) => g.items.length > 0);
}

const brand = `<div class="brand"><img class="brand-seal" alt="" src="/assets/mark.svg"><div class="brand-text"><strong class="brand-name">研讯</strong><small class="brand-sub">LAB BRIEF</small></div></div>`;

const rubric = (t) => `<span class="rubric topic-${t}">${titles[t]}</span>`;

const markLabels = { save: "收藏", want: "想读", read: "已读", rated: "已评价", dismiss: "不感兴趣" };
const ratingLabels = ["未评价", "没有帮助", "帮助较少", "一般", "有帮助", "很有帮助"];
const emptyReading = {
  save: "还没有收藏。点击条目上的「收藏」即可保留。",
  want: "还没有想读的论文。标为想读后，可在详情里选择获取全文。",
  read: "读完一篇论文后，点「已读」就能在这里回顾。",
  rated: "还没有评价。在已读论文的详情里点亮星星，即可记录它对你的帮助。",
  dismiss: "还没有标记为「不感兴趣」的论文。以后可在这里恢复。",
};
const isPaper = (o) => personalMode && o?.topic === "paper" && o.type === "paper" && !o.wx;
const wantsPaper = (o) => isPaper(o) && !!o.activity.want && !o.activity.dismiss;

// Never use a snapshot's old reading state to authorize a PDF link.
function isPdfUrl(url) {
  if (!personalMode || !url) return false;
  try {
    url = decodeURIComponent(url);
  } catch {
    // A malformed escape elsewhere in the URL need not hide an obvious PDF suffix.
  }
  return /\.pdf(?:[/?#&;]|$)|\/(?:e?pdf|pdfdirect)(?:[/?#]|$)|[?&]pdf(?:=|&|$)|[?&](?:format|type)=pdf(?:[&#]|$)/i.test(url);
}

const canLink = (url, o) =>
  /^https?:\/\//i.test(url) && (!isPdfUrl(url) || (o && wantsPaper(get(o.id))));

const ext = (url, label = "阅读原文", o) =>
  canLink(url, o)
    ? `<a class="ext-link" rel="noreferrer noopener" target="_blank" href="${esc(url)}">${esc(label)}${icon("up")}</a>`
    : "";

const date = (s) => esc((s || "").slice(0, 16).replace("T", " "));
const shortDate = (s) => esc((s || "").slice(0, 10));
const itemDate = (o) => o.date || (personalMode && o.wx ? "日期未标注" : "");
const checked = (v) => (v ? "checked" : "");
const toggle = (key, label, on, aria = "") =>
  `<label class="toggle"><input type="checkbox" data-toggle="${key}" ${checked(on)}${aria ? ` aria-label="${esc(aria)}"` : ""}>${label ? `<span>${esc(label)}</span>` : ""}</label>`;

const empty = (title, more = "") =>
  `<div class="empty"><div class="empty-mark">§</div><p>${esc(title)}</p>${more}</div>`;

function show(title, html, kicker = "") {
  if ($("#toast")) document.body.append($("#toast"));
  modal.innerHTML = `<div class="modal-head"><div>${kicker ? `<div class="modal-kicker">${esc(kicker)}</div>` : ""}<h2 id="dialogTitle">${esc(title)}</h2></div>${btn("close", "关闭", "cross", "icon-btn only")}</div><div class="modal-body stack">${html}</div>`;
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
const mine = () => db.personal.map((r) => ({ ...get(r.id), reason: r.reason, exploration: r.exploration }));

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
  if (personalMode) {
    clearTimeout(refreshTimer);
    clearTimeout(enrichTimer);
    root.innerHTML = `<div class="login-wrap"><section class="login sheet stack">${brand}
      <h1>请重新打开研讯</h1><p class="sub">本机会话已失效。请从系统托盘退出研讯，再双击启动器。</p>
    </section></div>`;
    return;
  }
  root.innerHTML = `<div class="login-wrap"><form class="login sheet stack" id="login">${brand}
  <div class="login-head"><h1>${join ? "激活个人账号" : "登录课题组阅读室"}</h1><p class="sub">${join ? "输入管理员分发的一次性邀请码并设定口令。" : "面向课题组成员的文献晨报与研究情报摘编。"}</p></div>
  <label>${join ? "一次性邀请码" : "成员名"}<input name="${join ? "invite" : "name"}" autocomplete="${join ? "off" : "username"}" required></label>
  <label>${join ? "设置口令 · 至少 10 位" : "口令"}<input name="password" type="password" autocomplete="${join ? "new-password" : "current-password"}" required></label>
  <button class="btn primary full">${join ? "激活并登录" : "进入阅读室"}</button>
  <div class="login-alt">${btn(join ? "login" : "join", join ? "已有账号？直接登录" : "持有邀请码？激活账号", "", "text-link")}</div></form></div>`;
}

async function boot() {
  const { demo, personal } = await api("mode");
  personalMode = Boolean(personal);
  if (personalMode) {
    document.title = "研讯 · 个人版";
    if (sessionStorage.getItem("lab_restored")) view = "backups";
    if (sessionStorage.getItem("lab_reset")) {
      sessionStorage.removeItem("lab_reset");
      view = "setup";
      setTimeout(() => toast("已恢复默认设置，原订阅可从备份与恢复中找回"), 500);
    }
    Object.assign(routes, { library: "文献库", log: "往期存档", admin: "期刊与来源", prefs: "设置" });
  }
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
let refreshTimer = 0;
let dashboardRevision = 0;

// Only redraw reading views while a local sync is running. Preserve open forms and search focus.
function followRefresh() {
  clearTimeout(refreshTimer);
  if (!personalMode || !db.refreshing || !["home", "library", "admin", "prefs"].includes(view)) return;
  const reading = view;
  const paused = () => busy || modal.open || dateMenuOpen || view !== reading ||
    $(".drawer.open, .brief-popup:not([hidden])") || document.activeElement === $("#search");
  refreshTimer = setTimeout(async () => {
    if (paused()) return followRefresh();
    try {
      const revision = dashboardRevision;
      const next = await api("dashboard");
      if (revision !== dashboardRevision || paused()) return followRefresh();
      db = next;
      if (db.refreshing) followRefresh();
      else {
        if (view === "prefs") {
          const list = $("#journalList");
          if (list) {
            const open = list.open;
            $(".journal-subscriptions").outerHTML = journalSubscriptions();
            if ($("#journalList")) $("#journalList").open = open;
          }
        } else draw();
        toast("同步结束，可在「设置 → 期刊与来源」查看各来源状态");
      }
    } catch (e) {
      toast(e.message);
    }
  }, 2000);
}

async function reload() {
  clearTimeout(enrichTimer);
  const revision = ++dashboardRevision;
  const next = await api("dashboard");
  if (revision !== dashboardRevision) return;
  db = next;
  if (view === "week") weekData = await api("week?group=" + team);
  if (view === "insights") invalidateInsights();
  draw();
  if (db.enriching) {
    enrichTimer = setTimeout(() => {
      if (view === "home" && !modal.open && !busy) reload().catch(() => {});
    }, 4500);
  }
}

async function go(pageName, state = "all") {
  if (personalMode && isSetting(view)) {
    if (pageName === view) return;
    if (!leaveSettings(pageName)) return;
  }
  if (pageName === "ablesci" && personalMode) db.ablesci = await api("ablesci");
  if (pageName === "github" && personalMode) db.github = await api("github");
  view = pageName;
  team = false;
  topic = "all";
  term = "";
  feedMode = "all";
  limit = 15;
  if (!personalMode || !isSetting(pageName)) draft = null;
  if (pageName === "home") activeEdition = null;
  if (personalMode && pageName === "insights") {
    insights.list = null;
    invalidateInsights();
  }
  if (personalMode && pageName === "library") readingTab = state;
  dateMenuOpen = false;
  modal.close();
  window.scrollTo({ top: 0, behavior: "instant" });
  if (view === "week") weekData = await api("week");
  draw();
  if (view === "home") setTimeout(refreshMorning, 0);
}

function leaveSettings(next) {
  if ($("#readingTools[aria-busy], #backupPanel[aria-busy]")) {
    toast("设置正在保存，请稍候");
    return false;
  }
  const loseRules = !isSetting(next) && draft && JSON.stringify(draft) !== JSON.stringify(pref());
  if (loseRules || $("#page [data-edited]")) return confirm("还有设置未保存，离开会丢弃修改。确定离开吗？");
  return true;
}

function searchLibrary(value) {
  if (personalMode && isSetting(view) && !leaveSettings("library")) {
    $("#search").value = term;
    return;
  }
  term = value.trim();
  limit = 15;
  topic = "all";
  feedMode = "all";
  if (personalMode ? view !== "library" : !["home", "library", "saved", "group", "shared"].includes(view)) {
    view = "library";
    readingTab = "all";
    team = false;
    draft = null;
  }
  page();
}

function syncNav() {
  $$("[data-nav]").forEach((el) => {
    const active = el.dataset.nav === (personalMode && isSetting(view) ? "prefs" :
      personalMode && ["log", "week"].includes(view) ? "home" : view);
    el.classList.toggle("active", active);
    if (active) el.setAttribute("aria-current", "page");
    else el.removeAttribute("aria-current");
  });
}

function briefTools(id, label, contents) {
  return `<div class="brief-tools">
    <button type="button" id="${id}Trigger" class="icon-btn" aria-expanded="false" aria-controls="${id}Panel"
        data-act="briefTools:${id}" aria-label="${label}" title="${label}">
      ${icon("more")}
    </button>
    <div id="${id}Panel" class="brief-popup" role="group" aria-label="${label}" hidden>${contents}</div>
  </div>`;
}

function closeBriefTools(focus = false) {
  const panel = $(".brief-popup:not([hidden])");
  if (!panel) return;
  const trigger = panel.previousElementSibling;
  panel.hidden = true;
  trigger.setAttribute("aria-expanded", "false");
  if (focus) trigger.focus({ preventScroll: true });
}

function toggleBriefTools(id, last = false) {
  if (dateMenuOpen) {
    dateMenuOpen = false;
    page();
  }
  const panel = $("#" + id + "Panel");
  const open = panel.hidden;
  closeBriefTools(true);
  if (!open) return;
  panel.hidden = false;
  panel.previousElementSibling.setAttribute("aria-expanded", "true");
  const items = panel.querySelectorAll("button:enabled");
  items[last ? items.length - 1 : 0]?.focus({ preventScroll: true });
}

function normalizeProjectFilter() {
  if (!db.projects?.length || (projectFilter > 0 && !db.projects.some((p) => p.id === +projectFilter))) projectFilter = "";
}

function draw() {
  normalizeProjectFilter();
  if (view === "wechat" && !db.wechat) view = "home";
  if (db.trial && isSetting(view) && view !== "prefs") view = "prefs";
  if (view === "admin" && !db.user.admin) view = "home";
  const savedCount = !personalMode && db.modules.favorites ? db.items.filter((i) => i.activity.save).length : 0;
  const navTab = (k) =>
    `<button type="button" class="nav-tab ${view === k ? "active" : ""}" data-nav="${k}" data-act="go:${k}" ${view === k ? 'aria-current="page"' : ""}>${personalMode ? icon(k) : ""}<span>${routes[k]}</span>${k === "saved" && savedCount ? `<em>${savedCount}</em>` : ""}</button>`;
  const drawerTab = (k) =>
    `<button type="button" class="drawer-nav ${view === k ? "active" : ""}" data-nav="${k}" data-act="go:${k}">${icon(k)}<span>${routes[k]}</span>${k === "saved" ? `<em>${savedCount}</em>` : ""}</button>`;

  const primaryTabs = db.trial ? ["home", "library"] : personalMode ? ["home", "library", "insights", "github"] : ["home", "library", "group"];
  if (!personalMode) {
    if (db.wechat) primaryTabs.splice(2, 0, "wechat");
    if (db.modules.favorites) primaryTabs.push("saved");
    primaryTabs.push("shared");
    if (db.modules.weekly) primaryTabs.push("week");
  }
  const secondaryTabs = ["log"];
  if (db.user.admin) secondaryTabs.push("admin");
  const navigation = `<nav class="masthead-nav desk-only" aria-label="主导航">
        <div class="nav-group">${primaryTabs.map(navTab).join("")}</div>
        <div class="nav-group nav-secondary">${navTab("prefs")}${personalMode ? "" : secondaryTabs.map(navTab).join("")}</div>
      </nav>`;

  root.innerHTML = `<div class="shell${personalMode ? " personal" : ""}">
  <header class="masthead">
    <div class="masthead-inner">
      <div class="masthead-top">
        <div class="masthead-left">
          <button type="button" class="icon-btn mobile-only" data-act="menu" aria-label="打开导航" aria-expanded="false" aria-controls="mobile-nav">${icon("menu")}</button>
          <button type="button" class="brand-btn" data-act="go:home" aria-label="研讯早报首页">
            <img class="brand-seal" alt="" src="/assets/mark.svg" width="36" height="36">
            ${personalMode ? '<strong class="brand-name">研讯</strong><span class="brand-edition">个人版</span>'
              : '<span class="brand-text"><strong class="brand-name">研讯 · 科研早报</strong><small class="brand-sub">THE DAILY IN RESEARCH</small></span>'}
          </button>
        </div>
        ${personalMode ? navigation : ""}
        <div class="masthead-right">
          <div class="search-box">
            ${icon("search")}
            <input type="search" id="search" value="${esc(term)}" aria-label="搜索论文、方法、关键词或 DOI" placeholder="${personalMode ? "搜索论文、关键词或 DOI" : "搜索论文、方法、关键词或 DOI"}">
            <kbd class="desk-only" title="按 Ctrl K 或 / 快速检索">Ctrl K</kbd>
          </div>
          <div class="utility-actions">
            ${personalMode ? "" : `
            <button type="button" class="tool-pill" data-act="cycleFontSize" title="切换阅读字号">
              <span class="aa" aria-hidden="true">Aa</span>
              <span class="desk-only">${esc(fontSizeLabel())}</span>
            </button>
            <button type="button" class="tool-pill" data-act="shareBrief" title="分享本期早报">
              ${icon("upload")}
              <span class="desk-only">分享</span>
            </button>`}
            ${db.modules.manual ? btn("submit", "收录", "plus", "btn primary compact-btn") : ""}
            ${personalMode ? "" : `
            <button type="button" class="member-btn" data-act="account" title="${esc(db.user.name)} · 账号设置">
              <span class="member-initial">${esc(db.user.name.slice(0, 1))}</span>
              <span class="member-label desk-only">${esc(db.user.name)}${db.demo ? " · 切换" : ""}</span>
            </button>`}
          </div>
        </div>
      </div>
      ${personalMode ? "" : navigation}
    </div>
  </header>

  <aside id="mobile-nav" class="side drawer" aria-label="导航目录">
    <div class="drawer-head">${brand}${btn("closemenu", "关闭导航", "cross", "icon-btn only")}</div>
    ${personalMode ? `<div class="drawer-section">
      ${primaryTabs.map(drawerTab).join("")}${drawerTab("prefs")}
    </div>` : `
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
    </div>`}
  </aside>

  ${db.trial ? '<div class="trial-banner" role="status"><strong>新用户体验</strong>　临时资料库 · 不发送推送或调用付费模型　关闭窗口即结束</div>' : ""}
  <main id="page" class="page"></main>
</div>`;
  page();
  followRefresh();
}

function refreshButton(primary = false) {
  if (db.refreshing) return `<button type="button" class="btn ghost" disabled aria-live="polite">${icon("sync")}正在同步…</button>`;
  return btn("refresh", primary ? "同步公开来源" : "同步", "sync", primary ? "btn primary" : "btn ghost compact-btn");
}

const topicExamples = [
  ["大语言模型", "large language models"], ["城市热岛", "urban heat island"],
  ["睡眠质量", "sleep quality"], ["教育公平", "educational equity"],
  ["可再生能源", "renewable energy"], ["星系演化", "galaxy evolution"],
];

function githubProject(item, index) {
  const original = item.intro && item.detail && item.detail !== item.intro;
  return `<li class="repo-project">
    <span class="repo-rank" aria-hidden="true">${String(index + 1).padStart(2, "0")}</span>
    <article>
      <header class="between wrap">
        <h3>${ext(item.url, item.repo)}</h3>
        <div class="row wrap">
          ${item.language ? `<small>${esc(item.language)}</small>` : ""}
          <span class="repo-stars">${icon("rating")}${esc(item.title)}</span>
        </div>
      </header>
      <p>${esc(item.intro || item.detail || "暂无项目简介，点击项目名查看 README。")}</p>
      ${item.audience ? `<p class="repo-audience"><strong>适用场景</strong>　${esc(item.audience)}</p>` : ""}
      ${original ? `<details><summary>查看原文简介</summary><p>${esc(item.detail)}</p></details>` : ""}
    </article>
  </li>`;
}

function githubPage() {
  const g = db.github;
  const weekly = g.items.filter(x => x.kind === "weekly");
  const updates = g.items.filter(x => x.kind !== "weekly");
  const active = g.weekly || g.repos.length;
  const status = g.weeklyStatus;
  const desc = [];
  if (g.lastSync) desc.push("最近同步 " + g.lastSync.slice(0, 16).replace("T", " "));
  if (g.weekly && g.mobile) desc.push("微信周报 · 周一 08:10（北京时间）" + (g.nextWeekly ? " · 下期 " + g.nextWeekly : ""));
  const tools = (active ? btn("githubRefresh", "刷新", "sync", "btn ghost compact-btn") : "") +
    btn("githubSettings", "管理订阅", "prefs", "btn primary compact-btn");
  return `<div class="repo-report">
    ${heading("GitHub 周报", desc.join("\n"), tools, g.weekOf ? "WEEK OF " + g.weekOf : "GITHUB TRENDING")}
    ${g.error ? `<p class="issue-warning" role="status">${esc(g.error)}</p>` : ""}
    ${g.weekly && g.mobile && status?.message ? `<p class="fine" role="status">${shortDate(status.date)}　${esc(status.message)}</p>` : ""}
    ${!active ? empty("开启周报，每周阅读 GitHub 热门项目介绍，也可单独关注仓库。") : ""}
    ${g.weekly ? `<section aria-labelledby="repoWeekly">
      <div class="between wrap repo-heading">
        <h2 id="repoWeekly">本周热门${weekly.length ? `<small>${weekly.length} 个项目</small>` : ""}</h2>
        ${ext("https://github.com/trending?since=weekly", "GitHub Trending 周榜")}
      </div>
      ${g.generating ? '<p class="fine" role="status">正在生成中文项目介绍，完成后将自动更新。</p>'
        : weekly.some(x => x.intro) ? '<p class="fine">中文介绍由 AI 根据公开简介及可获取的 README 摘选整理，未经实测。点击项目名查看仓库。</p>' : ""}
      ${weekly.length ? `<ol class="repo-ranking">${weekly.map(githubProject).join("")}</ol>` :
        '<p class="sub">暂未取得本周榜单，请稍后刷新。</p>'}
    </section>` : ""}
    ${g.repos.length ? `<section aria-labelledby="repoFollowing">
      <div class="between wrap repo-heading">
        <h2 id="repoFollowing">关注的仓库<small>${g.repos.length} 个</small></h2>
        <small>${esc(({ daily: "每日更新", releases: "仅正式版", weekly: "每周一汇总" })[g.mode])}</small>
      </div>
      <div class="row wrap repo-follows">${g.repos.map(repo => ext("https://github.com/" + repo, repo)).join("")}</div>
      ${updates.map(x => `<div class="repo-entry">
        <div class="row wrap">${tag(x.kind === "release" ? "正式发布" : "代码更新")}
          ${ext(x.url, x.repo)}<small>${shortDate(x.date)}</small></div>
        <strong>${esc(x.title)}</strong>${x.detail ? `<p class="fine">${esc(x.detail)}</p>` : ""}
      </div>`).join("") || '<p class="sub">近一周暂无符合订阅条件的更新。</p>'}
    </section>` : ""}
  </div>`;
}

let githubTimer;
function followGithub() {
  clearTimeout(githubTimer);
  if (view !== "github" || !db.github.generating) return;
  const current = db.github;
  githubTimer = setTimeout(async () => {
    if (view !== "github" || current !== db.github) return;
    if (modal.open || busy || document.hidden) return followGithub();
    try {
      const next = await api("github");
      if (view !== "github" || current !== db.github) return;
      if (modal.open || busy || next.generating) return followGithub();
      db.github = next;
      page();
    } catch (err) {
      toast(err.message);
    }
  }, 4000);
}

function githubSettings() {
  const g = db.github;
  show("GitHub 周报与关注", `<form id="githubConfig" class="stack">
    <label class="check-row"><input name="weekly" type="checkbox" ${checked(g.weekly)}>订阅 GitHub 全站周榜前 10 个项目</label>
    <div>
      <label class="check-row"><input name="introductions" type="checkbox" aria-describedby="introPrivacy" ${checked(g.introductions)} ${g.weekly ? "" : "disabled"}>DeepSeek 中文项目介绍</label>
      <p class="fine" id="introPrivacy">每周最多 10 个项目。将公开项目名、简介和 README 摘选发送至已配置的 DeepSeek 账号，按量计费。本周榜单固定，刷新不会重复计费。</p>
    </div>
    <label>关注公开仓库
      <textarea name="repos" rows="3" placeholder="每行一个 owner/repo 或完整 GitHub 仓库网址">${esc(g.repos.join("\n"))}</textarea>
    </label>
    <p class="fine">最多 8 个仓库，无需登录。留空只看热门。</p>
    <label>关注项目更新
      <select name="mode">${[["daily","每天有正式版或代码更新时"],["releases","仅正式版本发布时"],["weekly","每周一汇总"]].map(([k,v]) =>
        `<option value="${k}" ${g.mode === k ? "selected" : ""}>${v}</option>`).join("")}</select>
    </label>
    <div>
      <label class="check-row"><input type="checkbox" name="mobile" ${checked(g.mobile)}>接收微信推送</label>
      <p class="fine">需在「设置 → 微信推送」开启自动推送。周榜每周一 08:10（北京时间）单独发送，错过可在当周补发。关注项目更新随自动晨报发送。</p>
    </div>
    <div class="row wrap"><button type="submit" class="btn primary">保存并同步</button>
      <span id="githubStatus" class="fine" role="status">${g.weekly && g.mobile && g.nextWeekly ? "下期周报 " + esc(g.nextWeekly) : ""}</span></div>
  </form>`);
  const { weekly, introductions } = $("#githubConfig").elements;
  weekly.addEventListener("change", () => { introductions.disabled = !weekly.checked; });
}

function postVotes(o) {
  const live = get(o.id);
  if (!isDailyPost(live)) return "";
  return `<div class="row wrap post-votes" data-post="${o.id}">
    ${[[1, "有帮助"], [-1, "不感兴趣"]].map(([vote, label]) => {
      const on = live.wxVote === vote;
      return `<button type="button" aria-pressed="${on}" class="pick-btn ${on ? "active" : ""}" data-act="postVote:${o.id}:${on ? 0 : vote}">${on ? "撤销" : ""}${label}</button>`;
    }).join("")}
  </div>`;
}

function postHistory() {
  const entries = db.items.filter(o => isDailyPost(o) && o.wxVote);
  show("推文反馈", `<p class="fine">只调整相近主题的推文顺序，不影响论文推荐。可随时撤销。</p>` +
    (entries.map(o => `<div class="repo-entry"><strong>${esc(o.title)}</strong>${postVotes(o)}</div>`).join("") || "还没有推文反馈。"), "WECHAT");
}

function queryNotice(p) {
  if ((!p.search_mode || p.search_mode === "default") && !db.modules.topic_search)
    return "沿用固定查询，本地筛选词不会自动用于数据库检索。";
  const search = p.query_terms?.length && p.search_mode !== "default" ? "单独填写的公开检索词" : "关注词";
  return p.search_mode === "bilingual"
    ? `同步时将${search}和词典匹配的中英文同义词发给检索平台，跨期刊查找。超过 18 个词时按日分批轮换。`
    : `同步时将前 18 个有效${search}发给检索平台，跨期刊查找。`;
}

function searchOptions(p) {
  const mode = p.search_mode || "default";
  const legacy = !db.modules.topic_search;
  return `<details id="searchOptions">
    <summary>主题检索<small>${mode === "bilingual" ? "中英文扩展" : legacy && mode === "default" ? "沿用原有检索" : "按原词检索"}</small></summary>
    <div class="stack">
      <label>OpenAlex 与 arXiv 的查询方式
        <select id="queryMode" data-rule="search_mode">
          <option value="default">${legacy ? "沿用旧版的固定查询，不发送本地关注词" : "直接使用关注词"}</option>
          ${legacy ? '<option value="literal"' + (mode === "literal" ? " selected" : "") + '>按主题检索</option>' : '<option value="literal"' + (mode === "literal" ? " selected" : "") + '>单独设置检索词</option>'}
          <option value="bilingual" ${mode === "bilingual" ? "selected" : ""}>按主题检索并补充中英文同义词</option>
        </select>
      </label>
      <label id="queryLabel" ${mode === "default" ? "hidden" : ""}>公开检索词（可选）
        <textarea id="queryTerms" rows="2" placeholder="留空时使用关注词，也可单独填写最多 18 个词">${esc((p.query_terms || []).join("，"))}</textarea>
      </label>
      <p class="fine">只填写可公开的词，每词最多 80 字。词典外的专业术语按原词检索，建议补上英文。可在「期刊与来源」选择平台。</p>
      <div class="row wrap">${btn("queryPreview", "预览检索式", "", "btn ghost")}</div>
      <div id="queryResult" class="query-result" role="status"></div>
    </div>
  </details>`;
}

async function previewQuery(start) {
  const target = $(start ? "#startPreview" : "#queryResult");
  const mode = start ? ($("#startExpand").checked ? "bilingual" : "literal") : $("#queryMode").value;
  const interests = splitTerms($(start ? "#startTerms" : "#paperTerms").value);
  const words = start ? (view === "setup" ? db.rules.query_terms || [] : []) :
    mode !== "default" ? splitTerms($("#queryTerms").value) : [];
  const fixed = !start && mode === "default" && !db.modules.topic_search;
  const result = await api("query-preview", { words: words.length ? words : interests, interests, bilingual: mode === "bilingual" });
  if (!target.isConnected) return;
  const providers = start ? Array.from($("#startTopics").querySelectorAll("input[name=source]:checked"), x => x.value)
    : ["openalex", "arxiv"].filter(k => db.modules[k] && (k !== "arxiv" || draft.topics.paper.preprints));
  target.innerHTML = (fixed ? "沿用原有固定检索，关注词仅在本机参与筛选。" : !providers.length ? "尚未启用主题检索来源。" :
    !result.terms.length ? "没有有效查询词，主题检索将暂停。" :
    `<p>今日检索 ${result.terms.length} 个词${result.batches > 1 ? ` · 共 ${result.total} 个词，每天轮换一批（${result.batch}/${result.batches}）` : ""}${result.added.length ? " · 扩展词 " + esc(result.added.join("、")) : ""}</p>` +
    providers.map(k => `<strong>${k === "arxiv" ? "arXiv" : "OpenAlex"}</strong>${result.queries[k].map(q => `<code>${esc(q)}</code>`).join("")}`).join("")) +
    (result.support.length ? `<p>辅助词 · ${esc(result.support.join("、"))}。仅命中辅助词且没有明确项目依据的论文不会补位。</p>` : "");
}

function firstSubscription() {
  return `<section class="welcome start-reading" aria-labelledby="welcomeTitle">
    <header class="between wrap"><span class="page-kicker">${view === "setup" ? "重新运行新手引导" : "设置第一份晨报"}</span>
      ${view === "setup" ? btn("go:management","取消并返回","","text-link") : '<span class="fine">随时可在「设置 → 论文订阅」中修改</span>'}</header>
    <div class="starter-layout">
      <form id="startTopics" class="stack">
        <h1 id="welcomeTitle">你想追踪什么研究？</h1>
        ${view === "setup" ? '<p class="fine">已填入现有关注词。保存会启用论文订阅并按新选择检索，保留其他筛选条件和单独填写的公开检索词。期刊订阅和 RIS 导入会即时生效。</p>' : ""}
        <label for="startTerms">输入你的研究方向，多个用逗号分隔。默认跨期刊检索。</label>
        <textarea id="startTerms" name="terms" rows="2" required aria-describedby="startHint" placeholder="输入研究主题，或点击下方示例"></textarea>
        <div class="row wrap topic-examples">${topicExamples.map(([label], i) => btn("example:" + i, label, "", "pick-btn")).join("")}</div>
        <fieldset class="search-options">
          <legend>检索来源</legend>
          <div class="row wrap">
            <label class="check-row"><input type="checkbox" name="source" value="openalex" ${checked(db.modules.openalex)}>OpenAlex · 期刊论文</label>
            <label class="check-row"><input type="checkbox" name="source" value="arxiv" ${checked(db.modules.arxiv && db.rules.topics.paper.preprints)}>arXiv · 预印本</label>
          </div>
        </fieldset>
        <div class="row wrap"><label class="check-row"><input id="startExpand" name="expand" type="checkbox" ${checked(db.rules.search_mode === "bilingual")}>补充已知的中英文同义词</label>
          ${btn("queryPreview:start", "预览检索式", "", "text-link")}</div>
        <div id="startPreview" class="query-result" role="status"></div>
        <p id="startHint" class="fine">同步时会把检索词发给所选平台。词典未收录的术语按原词检索，建议补上英文。开启扩展后，超过 18 个词会按日分批轮换。</p>
        <div class="row wrap"><button class="btn primary" type="submit">${icon("sync")}保存并同步</button>
          ${btn("go:prefs", "打开论文订阅", "", "text-link")}</div>
      </form>
      <aside class="stack">
        <h2>也可以从这里开始</h2>
        <div>${btn("learning", "从 Zotero 生成研究方向", "library", "btn ghost")}
          <p class="fine">打开本机 Zotero，选择文库或分类，勾选识别到的关键词。</p></div>
        <div>${btn("journalSearch", "添加期刊", "plus", "btn ghost")}
          <p class="fine">搜刊名或 ISSN，核对出版方后点「订阅」。可单独跟踪期刊，也可与主题检索一起用。</p></div>
        ${db.modules.ris ? `<div>${btn("ris", "导入 RIS", "upload", "btn ghost")}<p class="fine">已有文献清单？导入 RIS 文件即可在本机阅读题录。</p></div>` : ""}
        <p class="fine">微信、公众号和 AI 导读默认关闭。读论文无需配置这些服务。</p>
      </aside>
    </div>
  </section>`;
}

function journalSearch() {
  show("添加期刊", `<form class="stack" id="journalQuery">
    <p class="fine">① 搜索完整刊名或 ISSN　② 核对出版方和 ISSN　③ 点击「订阅」</p>
    <div class="journal-query">
      <input aria-label="期刊名称或 ISSN" name="query" type="search" maxlength="160" required placeholder="输入刊名全称或 8 位 ISSN">
      <button class="btn primary" type="submit">搜索期刊</button>
    </div>
    <p class="fine">搜索词将发送至 Crossref。ISSN 是期刊的 8 位编号，通常可在期刊官网的介绍页找到。</p>
    </form><div id="journalResults" class="stack" role="status"></div>
    <p class="fine">订阅即时生效，研讯将同步近期题录。晨报仍按你的关注词和筛选条件选文。</p>`);
  $("#journalQuery input").focus();
}

function journalResults(items) {
  return items.map(({ name, issn, publisher, code }) => {
    return `<div class="between source">
      <div class="source-info"><strong>${esc(name)}</strong><small>ISSN ${esc(issn)} · ${esc(publisher || "出版方未提供")}</small></div>
      ${code && db.modules[code] ? tag("已订阅", "ok") : btn("journalFollow:" + issn, code ? "恢复订阅" : "订阅", "", "btn ghost")}
    </div>`;
  }).join("") || `<p>Crossref 没找到这本期刊。请改用英文全称，或从期刊官网复制 ISSN 再搜一次。若仍未收录，可用研究方向跨期刊检索，或导入 RIS 题录。</p>`;
}

function welcome() {
  const paper = db.rules.topics.paper;
  if (db.modules.topic_search && paper.enabled && !paper.any.length && !db.refreshing &&
      !db.sources.some((v) => v.kind === "journal" && db.modules[v.code])) return firstSubscription();
  const terms = trackedKeywords();
  const errors = db.health.filter((h) => db.modules[h.code] && h.error).length;
  const message = db.refreshing
    ? "同步完成后会自动显示结果。你也可以先导入已有文献。"
    : errors
      ? `${errors} 个来源同步失败。可在「设置 → 期刊与来源」中查看原因，或先导入本地题录。`
      : db.modules.topic_search && db.health.some((h) => db.modules[h.code] && h.success)
        ? "暂未找到论文。试试更短的英文关键词，或在「设置 → 期刊与来源」里添加期刊，再同步一次。"
        : "从公开来源获取新论文，或导入已有题录。研讯会按关注词和阅读反馈筛选晨报。";
  return `<section class="welcome" aria-labelledby="welcomeTitle">
    <header class="between wrap"><span class="page-kicker">我的晨报</span><time class="mono-date">${formatToday()}</time></header>
    <div class="welcome-main">
      <div class="welcome-copy">
        <h1 id="welcomeTitle">${db.refreshing ? "正在更新文献库" : "开始追踪研究进展"}</h1>
        <p role="status">${message}</p>
        <div class="row wrap">
          ${refreshButton(true)}
          ${db.modules.ris ? btn("ris", "导入 RIS", "upload", "btn ghost") : ""}
          ${errors || db.refreshing ? btn("go:admin", "查看同步状态", "arrow", "text-link") : ""}
        </div>
      </div>
      ${db.modules.topic_search ? "" : '<img class="welcome-art" src="/assets/lattice.svg" alt="">'}
    </div>
    <footer class="between wrap">
      <div>
        <h2>我的关注词</h2>
        <p>${terms.length ? esc(terms.slice(0, 5).join("  /  ")) + (terms.length > 5 ? ` 等 ${terms.length} 个` : "") : "暂未限定关键词。可在「设置 → 论文订阅」里填写论文关注词。"}</p>
      </div>
      ${btn("go:prefs", "调整订阅", "prefs", "btn ghost")}
    </footer>
  </section>`;
}

function inProject(o) {
  return projectFilter === "" || (isPaper(o) && o.projectId === +projectFilter);
}

function projectName(id) {
  return db.projects.find((p) => p.id === id)?.name || "未分组";
}

function projectOptions(selected) {
  return [...db.projects, { id: 0, name: "未分组" }].map(({ id, name }) =>
    `<option value="${id}" ${String(id) === selected ? "selected" : ""}>${esc(name)}</option>`).join("");
}

function projectPicker() {
  if (!personalMode || !db.projects?.length) return "";
  return `<select id="projectFilter" class="inline-select" aria-label="按科研项目筛选">
    <option value="">全部项目</option>${projectOptions(projectFilter)}
  </select>`;
}

function inReadingTab(o, action) {
  if (action === "all") return !o.blocked && !o.archivedFeed && (!!term || o.libraryMatch === true);
  return !!o.activity[action] && (action === "save" || isPaper(o));
}

function readingTabs(items) {
  return `<div class="subnav-bar reading-tabs" role="group" aria-label="按阅读状态筛选">${Object.entries({ all: term ? "检索结果" : "相关", ...markLabels })
    .filter(([action]) => action !== "save" || db.modules.favorites)
    .map(([action, label]) => `<button type="button" class="subtab ${readingTab === action ? "active" : ""}" data-act="readingTab:${action}" aria-pressed="${readingTab === action}">${label} <span class="mono-num">${items.filter((o) => inReadingTab(o, action)).length}</span></button>`)
    .join("")}</div>`;
}

// The report contains local document IDs only. Rebuild drill-downs against the latest dashboard.
const insights = { days: 28, metric: "read", data: null, pending: null, rows: [], list: null, expanded: new Set() };
const impactMetrics = {
  saved: "收藏", wanted: "想读", read: "已读", rated: "已评价",
  high: "高星 · 4–5 星", low: "低星 · 1–2 星", dismissed: "不感兴趣", untouched: "无反馈",
};

function invalidateInsights() {
  insights.pending = insights.data = null;
}

async function loadInsights() {
  const project = projectFilter === "" ? "" : "project=" + encodeURIComponent(projectFilter);
  const task = Promise.all([
    insights.data || api(`reading/insights?days=${insights.days}${project ? "&" + project : ""}`),
    insights.expanded.has("insightWeights")
      ? api("reading/weights" + (project ? "?" + project : "")).catch((err) => ({ error: err.message }))
      : null,
  ]);
  insights.pending = task;
  try {
    const [report, weights] = await task;
    if (task !== insights.pending || view !== "insights" || !$("#page")) return;
    insights.data = { ...report, weights };
    const summary = document.activeElement?.closest(".insight-fold > summary")?.parentElement.id;
    page();
    if (summary) $(`#${summary} > summary`)?.focus({ preventScroll: true });
  } catch (err) {
    const status = $("#insightStatus");
    if (task === insights.pending && status) {
      status.innerHTML = empty("暂时无法读取科研洞察。" + err.message, btn("insightRefresh", "重试", "sync", "btn ghost"));
    }
  } finally {
    if (task === insights.pending) insights.pending = null;
  }
}

function insightChoices(action, choices, selected, label) {
  return `<div class="topic-tabs" role="group" aria-label="${label}">${Object.entries(choices)
    .map(([key, text]) => `<button type="button" class="topic-tab ${key === String(selected) ? "active" : ""}" data-act="${action}:${key}" aria-pressed="${key === String(selected)}">${esc(text)}</button>`)
    .join("")}</div>`;
}

function insightFold(id, title, note, body) {
  return `<details class="insight-fold" id="${id}" ${insights.expanded.has(id) ? "open" : ""}>
    <summary>${title}<span class="fine">${esc(note)}</span></summary>${body}
  </details>`;
}

function rememberInsightFold(section) {
  if (section.open) insights.expanded.add(section.id);
  else insights.expanded.delete(section.id);
}

// Compute 84-day weights only on demand.
document.addEventListener("toggle", ({ target }) => {
  if (!target.isConnected || !target.matches(".insight-fold")) return;
  rememberInsightFold(target);
  if (target.id === "insightWeights" && target.open && !insights.data?.weights && !insights.pending) loadInsights();
}, true);

function insightsPage() {
  // The browser may still have a pending toggle event when a user drills down immediately.
  $$(".insight-fold").forEach(rememberInsightFold);
  const { data, days, list } = insights;
  const weighting = list?.kind === "weights";
  const periods = weighting ? "" : insightChoices("insightDays", { 7: "近 7 天", 28: "近 28 天", 84: "近 84 天" }, days, "统计时段");
  const desc = weighting ? "近 84 天 · 仅在本机计算" : data ? `${data.start} 至 ${data.end} · 仅在本机统计` : "仅在本机统计";
  const tools = projectPicker() + `<div class="row wrap insight-period">${periods}${btn("insightRefresh", "刷新", "sync", "btn ghost compact-btn")}</div>`;
  const head = heading(routes.insights, desc, tools);
  if (!data) return head + '<div id="insightStatus" role="status" class="fine">正在汇总本机阅读记录…</div>';
  insights.rows = [];
  const profile = profileCharts(data);
  const impact = impactCharts(data.impact);
  const weights = data.weights;
  const enabled = weights?.enabled ?? db.modules.adaptive;
  const adjustments = weights?.error ? empty("暂时无法读取分值。" + weights.error, btn("insightRefresh", "重试", "sync", "btn ghost"))
    : weights ? weightCharts(weights) : '<p role="status" class="fine">正在计算推荐分值…</p>';
  const overview = profile.total || impact.total
    ? `<div class="insight-grid">${profile.summary}${impact.summary}</div>`
    : empty("这段时间还没有可统计的论文。可切换时段，或在文献库标记感兴趣的论文。", btn("go:library", "浏览文献库", "library", "btn ghost"));
  const charts = overview + profile.more + impact.more +
    insightFold("insightWeights", "自动调权", "固定近 84 天 · " + (enabled ? "已开启" : "已暂停"), adjustments);
  return head + `<section class="insights">${list ? insightPapers(list) : charts}</section>`;
}

// Titles identify a group even when feedback changes its order or removes it.
function insightTarget(title, sets, kind = "profile") {
  const index = insights.rows.push({ title, sets, kind }) - 1;
  return `data-act="insightList:${index}"`;
}

function insightBar(name, n, total, value, target, tone = "") {
  const width = total ? n / total * 100 : 0;
  const element = target ? "button" : "div";
  return `<${element} class="insight-bar ${tone}" ${target ? 'type="button" ' + target : ""}>
    <span class="insight-name" title="${esc(name)}">${esc(name)}</span>
    <span class="insight-track" aria-hidden="true"><span style="width:${width}%"></span></span>
    <span class="insight-value">${value}</span>
  </${element}>`;
}

function insightBlock(title, note, rows, fallback) {
  return `<section class="insight-block">
    <div class="between wrap"><h2>${esc(title)}</h2><span class="fine">${esc(note)}</span></div>
    ${rows ? `<div class="insight-bars">${rows}</div>` : `<p class="fine insight-none">${esc(fallback)}</p>`}
  </section>`;
}

function profileCharts({ profile, previousStart, previousEnd, zotero }) {
  const all = [...profile.positive, ...profile.neutral, ...profile.negative];
  const labels = [["正向", profile.positive, ""], ["中性", profile.neutral, "muted"], ["负向", profile.negative, "negative"]];
  const stats = labels.map(([name, ids, tone]) =>
    `<button type="button" class="insight-stat ${tone}" ${insightTarget(name, [["本期", ids]])} ${ids.length ? "" : "disabled"}>
      ${name} <strong>${ids.length}</strong>
    </button>`,
  ).join("");
  const chart = (key, title, hint, fallback) => {
    const group = profile[key];
    const max = Math.max(0, ...group.map((row) => row.ids.length));
    const rows = group.map(({ name, ids, previousIds }) => {
      const delta = ids.length - previousIds.length;
      const value = `${ids.length} 篇 <small>${delta > 0 ? "+" : ""}${delta || "持平"}</small>`;
      const target = insightTarget(title + " · " + name, [["本期", ids], ["上期", previousIds]]);
      return insightBar(name, ids.length, max, value, target, key === "avoided" ? "negative" : "");
    }).join("");
    return insightBlock(title, hint, rows, fallback);
  };
  const max = Math.max(0, ...zotero.map((t) => t.count));
  const terms = zotero.map(({ name, count }) => insightBar(name, count, max, count + " 篇", "", "muted")).join("");
  const negativeTopics = profile.avoided.length ? chart("avoided", "减少推荐的主题", "负向反馈") : "";
  const topics = profile.topics.length || !negativeTopics
    ? chart("topics", "关注主题", "篇数 · 较上期", "本期暂无可提取的正向主题。") : negativeTopics;
  const summary = `<section class="insight-overview">
    <div class="between wrap"><h2>兴趣画像</h2>
      ${all.length ? `<button type="button" class="text-link" ${insightTarget("全部标记", [["本期", all]])}>标记 ${all.length} 篇${icon("arrow")}</button>` : ""}
    </div>
    ${all.length ? `<div class="insight-stats">${stats}</div>` + topics
      : '<p class="fine insight-none">本期还没有标记。收藏、想读、已读和评价会更新画像。</p>'}
  </section>`;
  const extra = [
    profile.rising.length && (profile.previousPositive
      ? chart("rising", "上升主题", "至少 2 篇且较上期增加")
      : chart("rising", "本期重复关注", "上期无正向反馈")),
    profile.topics.length && negativeTopics,
    profile.authors.length && chart("authors", "关注作者", "正向反馈"),
    profile.journals.length && chart("journals", "关注期刊", "正向反馈"),
    terms && insightBlock("Zotero 学习快照", "各项目共用 · 不随时段变化", terms),
  ].filter(Boolean).join("");
  const more = all.length || terms ? insightFold("insightProfile", "兴趣明细", "主题变化、作者与期刊", `
    ${extra ? `<div class="insight-grid">${extra}</div>` : ""}
    <div class="insight-info">
      <p>与上期（${esc(previousStart)} 至 ${esc(previousEnd)}）的篇数比较。一篇可包含多个主题，点击统计行可回看论文。</p>
      <p>按不感兴趣、星级、已读、想读、收藏的优先顺序，每篇只取首项现有标记的时间。4–5 星、未评价的已读、想读和收藏为正向，3 星为中性，1–2 星和不感兴趣为负向。</p>
      <p>画像覆盖所选时段的全部有效标记。基础阅读反馈和语义推荐按项目分别参考最近标记的至多 100 篇论文。</p>
    </div>`) : "";
  return { total: all.length, summary, more };
}

function impactCharts({ overall, weeks, sources, issues, repeats }) {
  const total = overall.all.length;
  if (!total) return { total, more: "", summary: `<section class="insight-overview">
    <h2>推荐效果</h2><p class="fine insight-none">本期晨报中没有可统计的论文。可切换时段查看。</p>
    ${btn("go:log", "往期存档", "log", "text-link")}</section>` };
  const { metric } = insights;
  const bar = (row, key, name, title) => {
    const count = row[key].length, n = row.all.length;
    const rate = n ? (count * 100 / n).toFixed(1).replace(/\.0$/, "") + "%" : "—";
    const value = `${n ? count + "/" + n : "无样本"} <small>${rate}</small>`;
    const target = n ? insightTarget(title, [[impactMetrics[key], row[key]], ["全部", row.all]], "impact") : "";
    return insightBar(name, count, n, value, target, ["dismissed", "low"].includes(key) ? "negative" : key === "untouched" ? "muted" : "");
  };
  const options = Object.entries(impactMetrics).map(([k, name]) =>
    `<option value="${k}" ${metric === k ? "selected" : ""}>${name}</option>`,
  ).join("");
  const metrics = Object.entries(impactMetrics).map(([key, name]) => bar(overall, key, name, "全部推荐 · " + name)).join("");
  const timeRows = weeks.map((week) => bar(week, metric, week.start.slice(5) + " 至 " + week.end.slice(5), week.start + " 至 " + week.end)).join("");
  const sourceRows = sources.map((row) => bar(row, metric, row.name, "来源 · " + row.name)).join("");
  const summary = `<section class="insight-overview">
    <div class="between wrap">
      <h2>推荐效果</h2>
      <button type="button" class="text-link" ${insightTarget("全部推荐", [["全部", overall.all]], "impact")}>推荐 ${total} 篇${icon("arrow")}</button>
    </div>
    <p class="fine insight-note">${issues} 期晨报 · 仅统计推荐后的标记，各项可重叠。</p>
    <div class="insight-metrics">${metrics}</div>
  </section>`;
  const more = insightFold("insightImpact", "推荐效果对比", "按周和来源", `
    <div class="between wrap insight-compare">
      <label>指标　<select id="insightMetric" class="inline-select">${options}</select></label>
      <span class="fine">本期去除 ${repeats} 次重复推荐</span>
    </div>
    <div class="insight-grid">
      ${insightBlock("按周", "最近一周在前", timeRows, "暂无分周数据")}
      ${insightBlock("按来源", "按入选篇数排序", sourceRows, "暂无来源数据")}
    </div>
    <div class="insight-info">
      <p>比例为仍保留对应标记的论文数除以本组推荐论文数。想读转为已读后，想读数会减少。未记录打开次数，无反馈也可能已经阅读。</p>
      <p>每篇从本期首次入选晨报时开始统计，按实际生成日归入对应的 7 天。来源优先使用当期的期刊名，缺失时取来源名。</p>
    </div>`);
  return { total, summary, more };
}

function weightCharts(data) {
  const { enabled, topics, sources, topicSamples, sourceSamples } = data;
  const changed = [...topics, ...sources].some((row) => row.bonus);
  const state = !enabled ? "以下分值仅供预览" : changed ? "方向和来源合计最多加减 2 分" : "目前还没有影响排序的分值";
  const drawGroup = (title, rows, max, samples) => {
    const bars = rows.map((row) => {
      const { name, bonus, ids, positive, negative, recommended } = row;
      const project = db.projects?.length && projectFilter === "" ? projectName(row.projectId) + " · " : "";
      const target = insightTarget(title + " · " + project + name, [["有效反馈", ids]], "weights");
      const value = bonus ? (bonus > 0 ? "+" : "") + bonus.toFixed(1) : "持平";
      const caption = (recommended == null ? "" : `推荐 ${recommended} 篇 · `) + `正向 ${positive} · 负向 ${negative}`;
      return `<button type="button" class="insight-bar weight-bar ${bonus < 0 ? "negative" : !bonus ? "muted" : ""}" ${target}>
        <span class="insight-name">${esc(name)}<small>${esc(project + caption)}</small></span>
        <span class="weight-axis" aria-hidden="true"><span style="width:${Math.abs(bonus) / max * 50}%"></span></span>
        <strong class="insight-value">${value}</strong>
      </button>`;
    }).join("");
    const hint = title === "研究方向"
      ? "同一题名主题积累 3 篇有效反馈后显示分值。收藏、想读或读完后评价都能帮助识别方向。"
      : "同一期刊或来源至少有 3 篇论文在晨报推荐后收到有效反馈，才会显示分值。";
    return insightBlock(title, `共 ${samples} 篇有效反馈`, bars, hint);
  };
  return `<div class="between wrap insight-compare">
      <p class="sub">${state}。${db.projects?.length ? "各项目独立计分，开关对所有项目生效。" : ""}</p>
      ${btn("insightToggle", enabled ? "暂停调权" : "启用调权", "", enabled ? "btn ghost" : "btn primary")}
    </div>
    <div class="insight-grid">
      ${drawGroup("研究方向", topics, 2, topicSamples)}
      ${drawGroup("期刊与来源", sources, 1, sourceSamples)}
    </div>
    <div class="insight-info">
      <p>方向取自题名，包含手动收录的论文。来源只统计区间内首次推荐时及之后留下的反馈。点击条目可查看样本。</p>
      <p>每组至少 3 篇有效论文，跳过候选本身、3 星和无反馈。近 28 天按原权重，之前 56 天减半。方向取最强正负匹配各一项，来源最多加减 1 分。</p>
      <p>暂停调权保留阅读反馈与 Zotero 学习。订阅、排除词和已读限制仍优先，已生成的晨报保持原样。</p>
    </div>`;
}

function insightPapers(list) {
  const { data, rows } = insights;
  const row = rows.find((group) => group.title === list.title && group.kind === list.kind);
  const sets = row?.sets || [];
  const ids = sets[list.choice]?.[1] || [];
  const choices = sets.map(([name, docs]) => name + " " + docs.length);
  const range = list.kind === "weights" ? "近 84 天" : list.kind === "profile" && list.choice === 1
    ? data.previousStart + " 至 " + data.previousEnd : data.start + " 至 " + data.end;
  const items = new Map(db.items.map((o) => [o.id, o]));
  const papers = list.kind === "impact" ? new Map(data.impact.papers.map((p) => [p.id, p])) : null;
  const docs = ids.map((id) => items.get(id)).filter(Boolean);
  const body = docs.slice(0, limit).map((o) => {
    const p = papers?.get(o.id);
    if (!p) return entry(o);
    const issue = p.period === p.generated ? "" : "（" + p.period + " 期）";
    return entry({ ...o, actions: ["首次推荐 " + p.generated + issue, p.source] });
  }).join("");
  return `<section class="insight-list">
    ${btn("insightBack", "返回科研洞察", "", "text-link")}
    <h2 tabindex="-1">${esc(list.title)}</h2>
    <div class="between wrap">
      ${choices.length > 1 ? insightChoices("insightSet", choices, list.choice, "论文范围") : ""}
      <span class="fine">${esc(range)} · ${docs.length} 篇</span>
    </div>
    ${body ? `<div class="entry-stream">${body}</div>` : empty(list.kind === "weights" && data.weights?.error ? "读取失败，请刷新后重试" : "当前范围没有可显示的论文")}
    ${docs.length > limit ? `<div class="load-more">${btn("more", "继续展开 · 还有 " + (docs.length - limit) + " 篇", "", "btn ghost")}</div>` : ""}
  </section>`;
}

async function insightAction(action, id, button) {
  if (action === "insightToggle") {
    const weights = insights.data.weights;
    const enabled = !weights.enabled;
    button.disabled = true;
    try {
      await api("reading/weights", { enabled });
      weights.enabled = enabled;
      try {
        await reload();
        await insights.pending;
        $('[data-act="insightToggle"]')?.focus();
      } catch (err) {
        page();
        throw Error("设置已保存，请刷新后核对推荐结果。" + err.message);
      }
      toast(enabled ? "已启用自动调权" : "已暂停自动调权，保留原有阅读反馈");
    } finally {
      button.disabled = false;
    }
    return;
  }
  if (action === "insightRefresh") invalidateInsights();
  if (action === "insightDays") {
    if (insights.days === +id) return;
    insights.days = +id;
    insights.list = null;
    invalidateInsights();
  }
  if (action === "insightList") {
    const row = insights.rows[id];
    insights.list = { title: row.title, kind: row.kind, choice: 0, scroll: window.scrollY };
    limit = 15;
    page();
    window.scrollTo({ top: 0, behavior: "instant" });
    $(".insight-list h2").focus({ preventScroll: true });
    return;
  }
  if (action === "insightBack") {
    const { title, kind, scroll } = insights.list;
    insights.list = null;
    page();
    const index = insights.rows.findIndex((row) => row.title === title && row.kind === kind);
    window.scrollTo({ top: scroll, behavior: "instant" });
    $(`[data-act="insightList:${index}"]`)?.focus({ preventScroll: true });
    return;
  }
  if (action === "insightSet") {
    insights.list.choice = +id;
    limit = 15;
  }
  page();
  $(`[data-act="${button.dataset.act}"]`)?.focus({ preventScroll: true });
}

function page() {
  clearTimeout(autoGuideTimer);
  syncNav();
  let el = $("#page");
  if (personalMode && view === "setup") {
    el.innerHTML = firstSubscription();
    $("#startTerms").value = db.rules.topics.paper.any.join("，");
    $("#startTerms").focus();
    return;
  }
  if (personalMode && isSetting(view)) {
    el.innerHTML = settingsFrame(view, db);
    el = el.querySelector(".settings-body");
    if (view === "management") {
      el.innerHTML = managementPage(db);
      return;
    }
    if (view === "updates") {
      mountUpdates(el, api, db.version);
      return;
    }
    if (view === "backups") {
      mountBackups(el, api);
      return;
    }
    if (view === "push" || view === "tools") {
      el.innerHTML = view === "push" ? pushPage(db.rules) : toolsPage(db, fontSizeLabel());
      initReadingTool(view === "push");
      return;
    }
    if (view === "models") {
      el.innerHTML = optionalServices();
      return;
    }
  }
  if (personalMode && view === "github") {
    el.innerHTML = githubPage();
    followGithub();
    return;
  }
  if (personalMode && view === "insights") {
    el.innerHTML = insightsPage();
    if (!insights.data && !insights.pending) loadInsights();
    return;
  }
  if (personalMode && view === "ablesci") {
    el.innerHTML = ablesciPage();
    return;
  }
  if (view === "wechat" && db.wechat) {
    el.innerHTML = wechatPage();
    if (personalMode) mountWeread(el.querySelector(".wr-panel"), {
      api, reload, show, toast, modal, wechat: () => db.wechat,
    });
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
        routes.log,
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
      (personalMode || (team && !db.user.admin)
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

  if (personalMode && view === "home" && !term && !activeEdition && !db.items.length) {
    el.innerHTML = welcome();
    return;
  }

  const board = view === "group" && feedMode === "board";
  const library = personalMode && view === "library";
  const readingList = library && readingTab !== "all";
  const currentIssue = activeEdition || (personalMode && !db.today?.entries.length ? null : db.today);
  const viewingHistory = Boolean(activeEdition && db.today && activeEdition.period !== db.today.period);
  let a =
    view === "home"
      ? currentIssue
        ? currentIssue.entries.map((row) => {
            const live = get(row.id) || {};
            return {
              ...live,
              ...row,
              headline: (personalMode && row.guide?.heading) || live.headline || row.headline || "",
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
      [x.code, x.title, x.authors, x.journal, x.source, x.doi, x.summary, x.excerpt,
       x.libraryGuide?.heading, x.libraryGuide?.abstract_zh, x.libraryGuide?.method, ...x.tags]
        .join(" ")
        .toLowerCase()
        .includes(q),
    );
  }
  let statusTabs = "";
  if (library) {
    a = a.filter(inProject);
    statusTabs = readingTabs(a);
    a = a.filter((x) => inReadingTab(x, readingTab));
  } else if (term || !["saved", "shared"].includes(view)) {
    a = a.filter((x) => !x.blocked && !x.archivedFeed);
  }
  if (library && !readingList && !term) {
    a.sort((x, y) => x.libraryRank - y.libraryRank);
  } else if (term || ["library", "shared", "saved"].includes(view)) {
    const prop = readingList ? readingTab : view === "saved" ? "save" : view === "shared" ? "share" : "";
    a = [...a].sort((x, y) => (y.activity[prop] || y.date || "").localeCompare(x.activity[prop] || x.date || ""));
  }

  const isHome = view === "home" && !term,
    group = view === "group" && !term;
  // Respect today's live choices without modifying the stored edition or past issues.
  const todayView = isHome && personalMode && !activeEdition;
  const visibleToday = (row) => {
    if (!todayView) return true;
    const live = get(row.id);
    return !live?.activity.dismiss && !(isDailyPost(live) && (live.blocked || live.archivedFeed || live.wxMatch === false));
  };
  if (todayView) a = a.filter(visibleToday);

  const list = a.filter(
    (x) =>
      (topic === "all" || x.topic === topic) &&
      (board || feedMode === "all" || (feedMode === "clue") === (x.type === "clue")),
  );

  const tools = term
    ? btn("clearsearch", "清除检索", "cross", "btn ghost")
    : isHome
      ? btn("preview", "订阅预览", "paper", "btn ghost")
      : group && db.user.admin
        ? btn("groupPrefs", "群推荐设置", "prefs", "btn ghost")
        : "";

  let head = heading(
    term ? `检索“${term}”` : routes[view],
    term
      ? `共找到 ${a.length} 条可见内容`
      : isHome
        ? `本期共 ${a.length} 条`
        : group
          ? "由课题组独立设置，仅显示公共来源。"
          : view === "library"
            ? personalMode ? "" : `共 ${a.length} 条记录，包含个人收录与课题组公开内容。`
            : view === "saved"
              ? "仅本人可见的个人阅读清单。"
              : "你向课题组公开分享过的文献与资讯。",
    (library ? libraryTranslateButton(list.slice(0, limit), true) : "") +
      (library && !term ? refreshButton() : tools) + readingCheckButton(list.length),
    term && !library ? "SEARCH INDEX" : "",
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
    const enrichNote = db.enriching && !viewingHistory ? (personalMode ? " · 正在更新文献资料…" : " · 正在后台智能精筛与解读…") : "";
    const curateBtn =
      !viewingHistory && db.llm?.configured && (!personalMode || db.rules.smart_curate)
        ? btn("runCuration", "智能重筛", "star", "btn ghost compact-btn")
        : "";
    const posterBtn =
      !viewingHistory && a.length ? btn("savePoster:mine", "保存长图", "down", "btn ghost compact-btn") : "";
    const issueTools = (personalMode && issue && !viewingHistory ? tools : "") +
      readingCheckButton(list.length) + curateBtn + posterBtn +
      (personalMode && !viewingHistory && list.length ? btn("zoomCover:cover", "查看封面", "paper", "btn ghost") : "");
    const fourteen = recentFourteenDays(todayIso);
    const datePopover = dateMenuOpen
      ? `<div class="date-menu" id="dateMenu" role="dialog" aria-label="选择最近两周早报">
          <div class="date-menu-head">
            <strong>最近两周</strong>
            <button type="button" class="date-menu-close" data-act="closeDateMenu" aria-label="关闭">${icon("cross")}</button>
          </div>
          ${personalMode ? `<div class="date-archives">
            ${btn("go:log", "往期存档", "log", "text-link")}
            ${db.modules.weekly ? btn("go:week", "每周回顾", "week", "text-link") : ""}
          </div>` : ""}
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
        ${personalMode ? "" : `<p class="edition-kicker">第 ${issueNum} 期 · 晨间版${enrichNote}</p>`}
        <h1 id="editionTitle">${personalMode ? issue ? "第 " + issueNum + " 期晨报" : "订阅预览" : "研讯早报"}</h1>
        ${personalMode ? `<span class="edition-meta">${a.length} 条${issue?.created ? " · " + esc(issue.created.slice(11, 16)) + " 更新" : ""}${enrichNote}</span>` : ""}
        ${personalMode ? guideControl(issue) : ""}
      </div>
      <div class="edition-side">
        <div class="edition-controls">
          <div class="date-control">
            <button type="button" class="date-trigger" data-act="toggleDateMenu" ${personalMode ? 'title="选择日期、查看往期存档与回顾"' : ""} aria-haspopup="dialog" aria-expanded="${dateMenuOpen}">
              <span class="date-main"><strong>${esc(dp.md)}</strong><span class="date-wd">${esc(dp.wd)}</span></span>
              <svg viewBox="0 0 16 16" aria-hidden="true"><path d="${dateMenuOpen ? "m4 10 4-4 4 4" : "m4 6 4 4 4-4"}"/></svg>
            </button>
            ${datePopover}
          </div>
          ${personalMode && !viewingHistory ? refreshButton() : ""}
          ${personalMode && issueTools ? briefTools("issue", "本期工具", issueTools) : issueTools}
        </div>
        ${personalMode ? "" : `<p class="edition-meta">${columns.length} 个栏目 · ${a.length} 条${issue?.created ? " · " + esc(issue.created.slice(11, 16)) + " 更新" : ""}</p>`}
      </div>
    </section>`;
    if (issue?.problems?.length)
      head += `<p class="issue-warning">本期有 ${issue.problems.length} 个相关来源未同步成功，已保留可用内容。${personalMode && db.user.admin ? btn("go:admin", "查看来源", "arrow", "text-link") : ""}</p>`;
  }

  if (group) {
    head += `<div class="subnav-bar">${btn("board:all", "群内推荐", "", "subtab " + (!board ? "active" : ""))}${btn("board:board", "成员分享", "", "subtab " + (board ? "active" : ""))}</div>`;
  }

  const aiBanner =
    topic === "ai"
      ? `<div class="ext-banner"><span class="ext-banner-label">专栏延伸</span>${ext("https://www.bilibili.com/toy/AI-Daily/index.html", "阿梨 AI 早晚报 · 图文和视频")}</div>`
      : "";

  const multiTopic = !library || topic !== "all" || new Set(a.map((x) => x.topic)).size > 1;
  const hasClues = !library || feedMode !== "all" || a.some((x) => x.type === "clue");
  const tabs = `<div class="filter-bar">
    ${multiTopic ? `<div class="topic-tabs" role="group" aria-label="按主题筛选">${["all", ...topicList()]
      .map(
        (t) =>
          `<button type="button" class="topic-tab ${t === topic ? "active" : ""}" data-act="topic:${t}" aria-pressed="${t === topic}">${titles[t] || "全部"}</button>`,
      )
      .join("")}</div>` : ""}
    ${hasClues ? `<div class="filter-meta">${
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
        : `<span class="sort-note">${readingList ? "按标记时间倒序" : term ? "按日期排序" : isHome || (group && !board) ? "按匹配度排序" : "按时间排序"}</span>`
    }</div>` : ""}
  </div>`;

  if (isHome) {
    const issue = currentIssue;
    const dedupeNote = issue?.dedupeNote || (!viewingHistory ? db.curation?.dedupeNote : "") || "";
    const rejectedNotes =
      ((issue?.rejectedNotes?.length
        ? issue.rejectedNotes
        : !viewingHistory
          ? db.curation?.rejectedNotes
          : []) || []).filter(visibleToday);
    const columns = groupIntoColumns(list);
    let globalIdx = 0;
    const orderedList = columns.flatMap((col) => col.items);
    const compact = personalMode && columns.length === 1 && orderedList.length <= 5 && topic === "all";
    const tocOpen = $(".personal .magazine-toc details")?.open ?? !matchMedia("(max-width: 860px)").matches;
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
      ((issue?.roamingNotes?.length
        ? issue.roamingNotes
        : !viewingHistory
          ? db.curation?.roamingNotes
          : []) || []).filter(visibleToday);
    const renderPoolItem = (r, textKey) => {
      const live = r.id ? get(r.id) : null;
      const url = r.url || live?.url || "";
      const href = canLink(url, live) ? url : "";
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
      (personalMode
        ? dedupeNote ? `<p class="dedupe-note">${esc(dedupeNote)}</p>` : ""
        : orderedList.length ? tldrCard(orderedList, true, dedupeNote) : "") +
      (orderedList.length
        ? `<div class="magazine-grid${compact ? " brief-single" : ""}">
            ${compact ? "" : `<aside class="magazine-toc" aria-label="本期目录">
              <div class="magazine-toc-inner">
                ${personalMode ? `<details ${tocOpen ? "open" : ""}>
                  <summary class="magazine-toc-label">本期目录 · ${orderedList.length} 条</summary>
                  ${new Set(a.map((o) => o.topic)).size > 1 || topic !== "all" ? tabs : ""}`
                  : '<p class="magazine-toc-label">本期目录</p>'}
                ${columns
                  .map((col, ci) => {
                    const tocRows = col.items
                      .map((o) => {
                        const n = orderedList.indexOf(o) + 1;
                        const title = isDailyPost(o) ? o.title : o.headline || o.title;
                        return `<li><button type="button" class="magazine-toc-btn ${n === 1 ? "active" : ""}" data-toc-id="${o.id}" data-act="scrollItem:${o.id}"><span>${String(n).padStart(2, "0")}</span>${esc(title.slice(0, 24))}</button></li>`;
                      })
                      .join("");
                    return `<div class="toc-group"><p class="toc-group-label">${String(ci + 1).padStart(2, "0")} ${esc(col.label)}</p><ol class="magazine-toc-list">${tocRows}</ol></div>`;
                  })
                  .join("")}
                <button type="button" class="text-link magazine-top-btn" data-act="scrollTop">回到顶部</button>
                ${personalMode ? "</details>" : ""}
              </div>
            </aside>`}
            <div class="magazine-col">
              ${columns
                .map((col, ci) => {
                  const arts = col.items
                    .map((o) => {
                      globalIdx += 1;
                      return magazineArticle(o, globalIdx);
                    })
                    .join("");
                  return `<section class="brief-section" data-column="${col.key}">
                    ${personalMode && columns.length === 1 && col.key !== "wechat" ? "" : `<header class="section-head">
                      <span class="section-num">${String(ci + 1).padStart(2, "0")}</span>
                      <h2 class="section-name">${esc(col.label)}</h2>
                      <span class="section-count">${col.items.length} 条</span>
                    </header>`}
                    ${arts}
                  </section>`;
                })
                .join("")}
              ${roamingBlock}
              ${rejectedBlock}
              ${issueNav}
            </div>
            ${personalMode ? "" : rail(a, group)}
          </div>`
        : personalMode && topic !== "all" && a.length
          ? empty("当前板块没有可显示的内容。", btn("topic:all", "查看全部板块", "", "btn ghost"))
        : todayView && db.items.some((o) => o.activity.dismiss)
          ? empty("暂无可显示的推荐。可在「文献库 → 不感兴趣」中恢复论文。",
              btn("restoreList", "查看不感兴趣的论文", "arrow", "btn ghost") +
              btn("go:library", "浏览文献库", "library", "btn primary"))
        : empty(
            issue ? "本期该范围内没有新增条目" : "暂无符合条件的内容",
            btn("go:prefs", "调整订阅规则", "", "btn ghost") +
              (personalMode ? btn("go:library", "浏览文献库", "library", "btn primary") : ""),
          ));
    setupMagazineSpy();
    return;
  }

  const feed = `<div class="feed-col">
    ${library ? `<div class="library-filters">${statusTabs}<div class="library-selects">${projectPicker()}${multiTopic || hasClues ? tabs : ""}</div></div>` : tabs}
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
            readingList && !term && topic === "all"
              ? emptyReading[readingTab]
              : "暂无符合条件的内容",
            term
              ? ""
              : library && projectFilter !== ""
                ? btn("showAllProjects", "查看全部项目", "", "btn ghost")
              : library && !db.items.length
                ? btn("go:home", "开始追踪", "arrow", "btn primary")
                : library && !readingList && topic === "all" && feedMode === "all"
                ? btn("go:prefs", "调整论文关注词", "prefs", "btn ghost")
                : btn(
                  "go:library",
                  personalMode ? "浏览文献库" : "浏览全部资讯",
                  "",
                  "btn ghost",
                ),
          )
    }
  </div>`;

  if (library) {
    const entering = !$(".library-page");
    el.innerHTML = `<section class="library-page">${head}${feed}</section>`;
    if (db.autoGuides) {
      el.querySelector(".page-head-main").insertAdjacentHTML("beforeend", autoGuideControl());
      followLibraryGuides(entering);
    }
  } else {
    el.innerHTML = head + `<div class="editorial-grid">${feed}${rail(a, group)}</div>`;
  }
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
  const sub = tags.length ? tags.join(" · ") : "文献速览";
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
  const hero = allItems.find((x) => x.image && !isPdfUrl(x.image));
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

function summaryButton(o, group = false) {
  if (isDailyPost(o) || (personalMode && !db.llm?.configured)) return "";
  const canAi =
    (o.excerpt && (o.type !== "paper" || o.evidence === "论文摘要")) || (o.type === "paper" && o.doi);
  return canAi ? btn("aiSummary:" + o.id + ":" + (group ? 1 : 0), o.generated ? "重新解读" : "AI 解读", "star", "text-link") : "";
}

function guideSource(guide) {
  if (guide?.method || guide?.innovation || guide?.relevance || guide?.abstract_zh) return "AI 导读 · 依据摘要";
  return guide?.heading ? "AI 译题" : "";
}

function guideContent(guide, o, prose = "detail", compact = false) {
  if (!guide) return "";
  const points = [["主要研究", !compact && guide.method], ["创新点", guide.innovation], ["参考价值", guide.relevance]]
    .filter(([, text]) => text)
    .map(([label, text]) => `<p class="${prose}"><strong>${label}</strong>${esc(text)}</p>`)
    .join("");
  if (!points && !guide.abstract_zh) return "";
  const fold = (label, text, open = false) => text
    ? `<details${open ? " open" : ""}><summary>${label}</summary><p class="${prose}">${esc(text)}</p></details>` : "";
  // The archived excerpt may be shorter than the public source used for translation.
  const original = guide.original;
  return `<div class="daily-guide">
    ${points}
    ${fold(guide.abstract_excerpt ? "中文摘要（节选）" : "中文摘要", guide.abstract_zh, compact)}
    ${original ? fold("摘要原文", original) : fold("原始摘录", o.excerpt)}
    ${o.generated && o.summary !== o.excerpt ? fold("单篇 AI 解读", o.summary) : ""}
  </div>`;
}

function postExcerpt(o) {
  const text = (o.excerpt || "").trim();
  if (!text || text === o.title) return "";
  // Public feeds often stop mid-word at 100 characters.
  if (text.length <= 180 && /[。！？.!?…][”」’）)]?$/.test(text)) return text;
  const snippet = Array.from(text).slice(0, 180).join("").trimEnd();
  const sentence = snippet.match(/^([\s\S]{30,}[。！？][”」’）]?)/);
  return sentence ? sentence[1] : snippet + "…";
}

function dailyPost(o, idx) {
  const compact = idx === undefined;
  const excerpt = postExcerpt(o);
  const datePrefix = o.date && (o.index_url || o.evidence?.includes("转载")) ? "索引日期 " : "";
  const title = get(o.id)
    ? `<button type="button" title="查看推文详情" class="titlebtn ${compact ? "entry-title-btn" : "mag-title-btn"}" data-act="detail:${o.id}">${esc(o.title)}</button>`
    : esc(o.title);
  return `<article class="daily-post ${compact ? "compact" : "mag-article"}"${compact ? "" : ` id="brief-item-${o.id}"`}>
    <div class="${compact ? "row wrap fine" : "mag-meta"}">
      ${compact ? '<span class="marker">公众号精选</span>' : `<span class="mag-num">${String(idx).padStart(2, "0")}</span>`}
      <span>${esc(o.source)}</span>
      ${itemDate(o) ? `<span class="sep">·</span><span class="mono-date">${datePrefix}${shortDate(itemDate(o))}</span>` : ""}
    </div>
    <h3 class="${compact ? "compact-title" : "mag-title"}">${title}</h3>
    ${excerpt ? `<p class="${compact ? "sub" : "mag-prose"}">${esc(excerpt)}</p>` : ""}
    <div class="between wrap${compact ? "" : " mag-foot"}">
      ${o.reason ? `<small>入选依据　${esc(o.reason)}</small>` : ""}
      <div class="row wrap">${postVotes(o)}${ext(o.url, "阅读推文", o)}${saveButton(o)}</div>
    </div>
  </article>`;
}

function magazineArticle(o, idx) {
  if (isDailyPost(o)) return dailyPost(o, idx);
  const showOrig = o.headline && o.title && o.headline.trim() !== o.title.trim();
  const guide = personalMode && o.guide;
  const label = guideSource(guide);
  const content = guideContent(guide, o, "mag-prose");
  return `<article class="mag-article" id="brief-item-${o.id}">
    <div class="mag-meta">
      <span class="mag-num">${String(idx).padStart(2, "0")}</span>
      ${personalMode && o.exploration ? `<span class="marker" title="${esc(o.exploration)}">探索推荐</span>` : ""}
      ${personalMode && isPaper(o) ? "" : rubric(o.topic) + '<span class="sep">·</span>'}
      <span>${esc(o.journal || o.source)}</span>
      ${o.date ? `<span class="sep">·</span><span class="mono-date">${shortDate(o.date)}</span>` : ""}
      ${label ? `<span class="marker">${label}</span>` : ""}
      ${personalMode ? "" : `<span class="mono-code">${esc(o.code)}</span>`}
    </div>
    <h2 class="mag-title">${personalMode ? `<button type="button" title="${isPaper(o) ? readingHint : "查看详情"}" class="titlebtn mag-title-btn" data-act="detail:${o.id}">${esc(o.headline || o.title)}</button>` : esc(o.headline || o.title)}</h2>
    ${showOrig ? `<p class="mag-orig">${esc(o.title)}</p>` : ""}
    ${
      o.image && !isPdfUrl(o.image)
        ? `<figure class="mag-figure" role="button" tabindex="0" aria-label="放大查看配图" data-act="zoomCover:${o.id}"><img src="${esc(o.image)}" alt="" referrerpolicy="no-referrer" loading="lazy" onerror="this.parentElement.hidden=true">${ZOOM_BADGE}</figure>`
        : ""
    }
    <div class="mag-body">
      ${content || renderSummary(o.summary || o.excerpt || "暂无摘要。请通过原文核实研究结论。", "mag-prose")}
    </div>
    ${
      !content && o.summary && o.excerpt
        ? `<details class="mag-fold"><summary>查看原始摘录</summary><p class="fine">${esc(o.excerpt)}</p></details>`
        : ""
    }
    ${isPaper(get(o.id)) ? provenance(get(o.id), db.items, o.reason) : ""}
    ${readingMarker(o)}
    <div class="mag-foot between wrap">
      <div class="row wrap">
        ${ext(o.url, "阅读原文", o)}
        ${summaryButton(o)}
        ${personalMode ? "" : btn("detail:" + o.id, "完整档案", "", "text-link")}
      </div>
      <div class="row">${saveButton(o)}${shareButton(o)}</div>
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
        ${ext(o.url, "阅读原文", o)}
        <div class="lead-icon-tools">${saveButton(o)}${shareButton(o)}</div>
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

function shareButton(o, label = "分享到课题组", cls = "icon-btn only") {
  return personalMode ? "" : btn("share:" + o.id, label, "shared", cls);
}

// Keep checks local to this session. Rendering or filtering never contacts Zotero or reads a folder.
const readingCache = new Map();
const readingJobs = new Map();

function readingCheckButton(total) {
  if (!personalMode || !total) return "";
  return btn("readingCheck", total > 10 ? "检查收录 · 前 10 篇" : "检查收录", "library", "btn ghost reading-check");
}

function readingLabels({ zotero, note }) {
  let library = "状态未知";
  if (zotero?.state === "existing") {
    const pdf = zotero.pdf === true ? "有 PDF 附件" : zotero.pdf === false ? "无 PDF 记录" : "PDF 状态未知";
    library = "已收录 · " + pdf;
  } else if (zotero?.state === "missing") {
    library = "未收录";
  }
  const notes = { found: "已有笔记", missing: "未找到笔记", unconfigured: "未配置目录" };
  return [library, notes[note?.state] || "状态未知"];
}

function readingBadges(id) {
  const record = readingCache.get(id);
  if (!record) return "";
  const [library, notes] = readingLabels(record);
  return tag("Zotero · " + library, record.zotero?.state === "existing" ? "ok" : "") +
    tag("Obsidian · " + notes, record.note?.state === "found" ? "ok" : "");
}

function readingMarker(o) {
  return personalMode && ["home", "library", "saved"].includes(view)
    ? `<div data-reading-id="${o.id}" class="reading-badges row wrap">${readingBadges(o.id)}</div>`
    : "";
}

function readingDetail(o) {
  const record = readingCache.get(o.id);
  const { zotero, note } = record || {};
  const [library, notes] = record ? readingLabels(record) : ["正在检查…", "正在检查…"];
  const row = (name, label, more, tool) => `<div class="reading-row">
    <div><strong>${name}</strong>　${esc(label)}
      ${more ? `<small title="${esc(more)}">${esc(more)}</small>` : ""}
    </div>${tool}
  </div>`;
  const known = note?.state === "found" || note?.state === "missing";
  const noteButton = known
    ? btn("readingNote:" + o.id, note.state === "found" ? "打开笔记" : "存入 Obsidian", note.state === "found" ? "up" : "plus", "btn ghost")
    : btn("readingSettings:" + o.id, "设置笔记目录", "prefs", "btn ghost");
  const location = [zotero?.collection, zotero?.matchedBy && "按 " + zotero.matchedBy + " 匹配"].filter(Boolean).join(" · ");
  return `${row("Zotero", library, zotero?.reason || location, zoteroButton(o))}
    ${row("Obsidian", notes, note?.state === "unconfigured" ? "" : note?.reason || note?.name, noteButton)}
    <div class="between wrap"><small>PDF 状态仅依据本机 Zotero 附件元数据。</small>
      ${btn("readingRetry:" + o.id, "重新检查", "sync", "text-link")}</div>`;
}

function updateReading(id, changes) {
  readingJobs.delete(id);
  readingCache.set(id, { ...readingCache.get(id), ...changes });
  paintReading(id);
}

function paintReading(id) {
  const marker = $(`[data-reading-id="${id}"]`);
  const quick = $(`[data-reading-quick="${id}"]`);
  const panel = $(`#readingStatus[data-doc="${id}"]`);
  if (marker) marker.innerHTML = readingBadges(id);
  if (quick) quick.innerHTML = zoteroButton(get(id), true);
  if (panel && modal.open) {
    panel.innerHTML = readingDetail(get(id));
    refreshPdfLink(id);
  }
}

async function checkReading(ids, button) {
  const fresh = ids.filter((id) => !readingJobs.has(id));
  if (!fresh.length) return;
  const old = button?.innerHTML;
  if (button) {
    button.disabled = true;
    button.textContent = "检查中…";
  }
  const task = api("reading/check", { ids: fresh });
  fresh.forEach((id) => readingJobs.set(id, task));
  try {
    const { items } = await task;
    for (const id of fresh) {
      if (readingJobs.get(id) === task) updateReading(id, items[id] || { zotero: null, note: null });
    }
  } catch (err) {
    const unknown = { state: "unknown", reason: err.message };
    for (const id of fresh) {
      if (readingJobs.get(id) === task) updateReading(id, { zotero: unknown, note: unknown });
    }
  } finally {
    if (button?.isConnected) {
      button.innerHTML = old;
      button.disabled = false;
    }
  }
}

function zoteroButton(o, compact = false) {
  if (!personalMode) return "";
  if (readingCache.get(o.id)?.zotero?.key)
    return btn("readingOpen:" + o.id, compact ? "查看 Zotero" : "在 Zotero 中查看", "up", compact ? "text-link zotero-quick" : "btn ghost");
  return btn("zotero:" + o.id, "添加到 Zotero", compact ? "" : "plus", compact ? "text-link zotero-quick" : "btn ghost");
}

const oaJobs = new Map();
const pdfJobs = new Set();

function openAccessRow(o) {
  if (!isPaper(o) || o.activity.dismiss) return "";
  return `<div id="paperAccess" data-doc="${o.id}">
    ${wantsPaper(o) ? `
    <div class="between wrap">
      <div><strong>获取这篇论文</strong><div class="fine">已标为想读，按需选择全文来源</div></div>
      <div class="row wrap">
        ${btn("oa:" + o.id, "查开放全文", "world", "btn ghost")}
        ${btn("institution", "机构登录获取", "library", "btn ghost")}
      </div>
    </div>
    <div id="institutionHelp" class="oa-summary" hidden>
      <strong>在同一浏览器完成机构登录和下载</strong>
      <p>选用你已登录的浏览器。若需登录，点 Access through your institution，按提示选择中国科技云（CSTCloud）或所在单位，返回出版社确认这篇论文可下载。</p>
      <div class="row wrap">
        ${btn("publisher:default", "默认浏览器", "up", "btn ghost")}
        ${btn("publisher:edge", "Microsoft Edge", "up", "btn ghost")}
      </div>
      <p id="publisherStatus" role="status"></p>
      <p id="institutionAdvice"></p>
      <div class="between wrap">
        ${btn("checkPdf", "检查附件", "sync", "text-link")}
        ${ext("https://www.zotero.org/download/", "获取 Zotero Connector")}
      </div>
    </div>
    <div id="oaResults" role="status"></div>`
      : '<p class="fine">标为想读后，可查开放全文或通过机构获取。标记本身不会下载 PDF。</p>'}
    <div id="pdfLocal" hidden>
      <div class="between wrap">
        <div><strong>链接本地 PDF</strong><div class="fine">先将文件放在长期保存的目录</div></div>
        ${btn("pdfPick", "选择已下载 PDF", "paper", "btn ghost")}
      </div>
      <div id="pdfPreview"></div>
    </div>
    <div id="pdfStatus" role="status"></div>
  </div>`;
}

window.addEventListener("focus", () => {
  const panel = $("#paperAccess[data-recheck]");
  if (!modal.open || !panel) return;
  delete panel.dataset.recheck;
  checkReading([+panel.dataset.doc]);
});

function refreshPdfLink(id) {
  const panel = $(`#paperAccess[data-doc="${id}"]`);
  if (!panel) return;
  const z = readingCache.get(id)?.zotero;
  const key = z?.state === "existing" && z.pdf === false ? z.key : "";
  const local = $("#pdfLocal");
  if (local.dataset.key !== key) $("#pdfPreview").replaceChildren();
  local.dataset.key = key || "";
  local.hidden = !key;
  const advice = $("#institutionAdvice");
  if (advice) advice.textContent = key
    ? "已有题录。请在浏览器中下载这篇 PDF，再在下方选择文件链接到原条目，避免重复收录。"
    : z?.pdf === true ? "Zotero 已有 PDF 附件记录，可先在 Zotero 中查看。"
    : z?.state === "missing" ? "尚未收录。可在论文页点击浏览器里的 Zotero Connector 保存到个人库，再回来检查附件。"
    : "暂未确认附件状态。请打开 Zotero 并检查附件后再决定是否收录。";
}

function openAccessResults({ state, links, message, issues }, o) {
  const titles = { found: "找到开放版本线索", missing: "未找到公开版本", unavailable: "检索暂不可用", unsupported: "缺少可用标识" };
  const rows = links.map(({ url, source, kind, version, license, ticket }, index) => {
    let link;
    try {
      link = new URL(url);
    } catch {
      return "";
    }
    if (link.protocol !== "https:" || link.username || link.password) return "";
    const meta = [link.hostname, version, license].filter(Boolean).join(" · ");
    return `<div class="between wrap oa-link">
      <div><strong>${esc(source)}</strong>${meta ? `<div class="fine">${esc(meta)}</div>` : ""}</div>
      <div class="row wrap">
        ${ext(link.href, kind === "pdf" ? "打开 PDF" : "前往全文页", o)}
        ${kind === "pdf" && ticket ? btn("pdfSave:" + index, "保存 PDF", "down", "text-link") : ""}
      </div>
    </div>`;
  }).join("");
  return `<div class="oa-summary">
    ${tag(titles[state] || "状态未知", rows ? "ok" : "warn")}
    ${message ? `<p class="fine">${esc(message)}</p>` : ""}
    ${rows}
    ${issues.length ? `<p class="fine">${issues.map(esc).join(" · ")}</p>` : ""}
  </div>`;
}

function bindPaperAccess(o) {
  // Restrict tickets and async results to the article dialog that requested them.
  const panel = $("#paperAccess"), help = $("#institutionHelp"), results = $("#oaResults");
  const status = $("#pdfStatus"), publisher = $("#publisherStatus"), preview = $("#pdfPreview");
  const local = $("#pdfLocal"), institution = $('[data-act="institution"]');
  const current = () => modal.open && panel.isConnected;
  const reveal = (el) => el.scrollIntoView({ block: "nearest" });
  const fileInfo = (file) => file.name + " · " + (file.size / 1048576).toFixed(2) + " MB";
  const id = o.id;
  let links = [], selected;
  institution?.setAttribute("aria-controls", help.id);
  institution?.setAttribute("aria-expanded", "false");
  refreshPdfLink(id);

  async function search(button) {
    if ((o.private || o.has_private) && !confirm("此条目含私人资料。仅用 DOI 检索公开来源，arXiv 编号在本机处理。继续检索？")) return;
    button.disabled = true;
    results.textContent = "正在检索公开来源…";
    const job = oaJobs.get(id) || api("reading/oa/" + id, {});
    oaJobs.set(id, job);
    try {
      const result = await job;
      if (!current() || !wantsPaper(get(id)) || oaJobs.get(id) !== job) return;
      links = result.links;
      results.innerHTML = openAccessResults(result, o);
    } catch (err) {
      if (current()) results.textContent = err.message;
    } finally {
      if (oaJobs.get(id) === job) oaJobs.delete(id);
      if (current()) {
        button.disabled = false;
        if (button.getBoundingClientRect().bottom > modal.getBoundingClientRect().top) reveal(results);
      }
    }
  }

  panel.addEventListener("click", async (e) => {
    const button = e.target.closest("button[data-act]");
    if (!button) return;
    e.stopPropagation();
    if (button.disabled) return;
    const [action, option] = button.dataset.act.split(":");
    if (["institution", "publisher", "oa", "pdfSave"].includes(action) && !wantsPaper(get(id)))
      return toast("请先标为想读");
    if (action === "institution") {
      help.hidden = !help.hidden;
      institution.setAttribute("aria-expanded", String(!help.hidden));
      if (!help.hidden) reveal(help);
      return;
    }
    if (action === "checkPdf") {
      delete panel.dataset.recheck;
      await checkReading([id], button);
      if (current()) reveal(help);
      return;
    }
    if (pdfJobs.has(id)) return toast("这篇论文的操作仍在进行，请稍候。");
    if (action === "oa") return search(button);
    if (action === "pdfCancel") {
      selected = null;
      preview.replaceChildren();
      $('[data-act="pdfPick"]').focus();
      return;
    }
    const feedback = action === "publisher" ? publisher : status;
    const controls = panel.querySelectorAll("button:enabled");
    controls.forEach((el) => { el.disabled = true; });
    pdfJobs.add(id);
    feedback.classList.remove("tool-error");
    try {
      if (action === "publisher") {
        feedback.textContent = "正在打开论文页…";
        const result = await api("reading/institution/" + id, { browser: option });
        if (!result.opened) throw Error("未能打开浏览器，请尝试另一入口。");
        panel.dataset.recheck = "1";
        feedback.textContent = "已请求打开论文页。返回本窗口时会检查一次 Zotero 附件。";
      } else if (action === "pdfSave") {
        feedback.textContent = "请选择保存目录，正在等待下载…";
        reveal(feedback);
        const result = await api("reading/download/" + id, { ticket: links[option].ticket });
        if (result.cancelled) {
          feedback.textContent = "已取消保存。";
          return;
        }
        // Never leave an earlier file queued for confirmation after saving a different copy.
        selected = null;
        preview.replaceChildren();
        button.hidden = true;
        feedback.textContent = "已保存 " + fileInfo(result) + "，目录为 " + result.folder + "。请打开核对内容。";
      } else if (action === "pdfPick") {
        selected = null;
        preview.replaceChildren();
        feedback.textContent = "请选择这篇论文的 PDF…";
        const file = await api("reading/pdf/" + id + "/pick", {});
        if (!current()) return;
        if (file.cancelled) {
          feedback.textContent = "已取消选择。";
          return;
        }
        if (!file.ticket || file.mode !== "linked_file" || !file.key || file.key !== local.dataset.key)
          throw Error("题录或附件状态已变化，请重新检查。");
        selected = file;
        feedback.textContent = "";
        preview.innerHTML = `<div class="oa-summary">
          <strong>核对文件和 Zotero 题录</strong>
          <p>${esc(fileInfo(file))}</p><p>${esc(file.title)} · ${esc(file.key)}</p>
          <p class="fine">仅检查了文件格式和头尾，请确认内容对应这篇论文。原件留在本机，移动后链接会失效，文件本身不随 Zotero 同步。</p>
          <div class="row wrap">${btn("pdfAttach", "确认链接", "", "btn primary")}${btn("pdfCancel", "取消", "", "btn ghost")}</div>
        </div>`;
        $('[data-act="pdfCancel"]').focus({ preventScroll: true });
        reveal(preview);
      } else if (action === "pdfAttach") {
        if (!selected || selected.key !== local.dataset.key) throw Error("请重新选择已下载的 PDF。");
        preview.replaceChildren();
        feedback.textContent = "正在链接到本机 Zotero，请留意授权窗口…";
        const result = await api("reading/pdf/" + id + "/attach", { ticket: selected.ticket });
        if (!result.ok) throw Error("未确认链接结果，请在 Zotero 中核对。");
        feedback.textContent = "已在 Zotero 中链接本地 PDF，原文件请留在原处。";
      }
    } catch (err) {
      feedback.classList.add("tool-error");
      if (action === "pdfSave") button.hidden = true;
      feedback.textContent = err.message + (action === "pdfSave" ? " 可用浏览器打开，或重新检索后再保存。" : "");
    } finally {
      if (action === "pdfAttach") {
        selected = null;
        readingJobs.delete(id);
        await checkReading([id]);
      }
      pdfJobs.delete(id);
      controls.forEach((el) => { el.disabled = false; });
      if (current() && feedback.textContent) reveal(feedback);
    }
  });
}

function saveButton(o, inDetail = false) {
  const live = get(o.id);
  if (personalMode && !live) return "";
  if (isPaper(live)) {
    const dismissed = !!live.activity.dismiss;
    const actions = dismissed ? [] : ["want", "read"];
    if (db.modules.favorites) actions.unshift("save");
    const stars = live.rating ? `<span class="rating-score">${esc(live.rating)} 星</span>` : "";
    const switches = actions.map((action) => {
      const pressed = !!live.activity[action];
      const label = markLabels[action];
      const name = action === "save" ? label : "标为" + label;
      const title = pressed ? "取消" + label : name;
      const key = ["home", "library"].includes(view) && markKeys[action];
      return `<button type="button" class="paper-mark mark-${action}" data-act="${action}:${o.id}" aria-pressed="${pressed}" ${key ? `aria-keyshortcuts="${key}" title="${title}（${key}）"` : `title="${title}"`}>
        ${icon(action === "save" ? "saved" : action)}${inDetail && action === "want" && !pressed ? name : label}${!inDetail && action === "read" ? stars : ""}
      </button>`;
    }).join("");
    return `<div class="paper-marks" role="group" aria-label="阅读标记" data-marks-id="${o.id}">
      ${switches ? `<div class="paper-switches">${switches}</div>` : ""}
      ${dismissed
        ? `<span class="dismissed-label">不感兴趣${live.activity.read ? " · 已读" : ""} ${stars}</span>${btn("restore:" + o.id, "恢复", "", "text-link mark-restore")}`
        : `<button type="button" class="mark-dismiss" data-act="dismiss:${o.id}" title="不再推荐这篇论文，移除想读标记">不感兴趣</button>`}
    </div>`;
  }
  const yes = !!live?.activity.save;
  return db.modules.favorites
    ? btn("save:" + o.id, yes ? "取消收藏" : "收藏", "saved", "icon-btn only " + (yes ? "saved" : ""))
    : "";
}

function ratingRow(o) {
  if (o.activity.dismiss)
    return '<p class="rating-row fine">恢复后可更改阅读状态和评价。如需获取全文，请恢复后重新标为想读。</p>';
  if (!o.activity.read) return "";
  const rating = o.rating || 0;
  const stars = ratingLabels.slice(1).map((label, i) => {
    const n = i + 1;
    const name = n + " 星 · " + label;
    return `<button type="button" class="rating-star${n <= rating ? " filled" : ""}" data-act="rating:${o.id}:${n}" aria-pressed="${n === rating}" aria-label="${name}" title="${name}">${icon("rating")}</button>`;
  }).join("");
  return `<div class="between wrap rating-row">
    <div><strong>阅读评价</strong><div class="fine">${rating ? rating + " 星 · " + ratingLabels[rating] : "这篇论文对你有帮助吗？"}</div></div>
    <div class="row wrap">
      <div class="rating-stars" role="group" aria-label="阅读评价，1 星没有帮助，5 星很有帮助">${stars}</div>
      ${rating ? btn("rating:" + o.id + ":0", "清除评价", "", "text-link") : ""}
    </div>
  </div>`;
}

function feedbackReason(feedback, title = "阅读反馈") {
  if (!feedback) return "";
  const { bonus, reasons } = feedback;
  const label = bonus > 0 ? "+" + bonus : bonus < 0 ? String(bonus) : "0 · 已抵消";
  return `<div class="learning-match">${tag(title + " " + label, bonus > 0 ? "ok" : bonus < 0 ? "warn" : "")} ${reasons.map(esc).join(" · ")}</div>`;
}

function libraryIntro(o, guide) {
  const lead = guide.method || guide.abstract_zh || guide.innovation || o.summary || o.excerpt;
  return `${o.title !== guide.heading ? `<p class="entry-original">${esc(o.title)}</p>` : ""}
    ${renderSummary(lead, guide.method ? "entry-method" : "entry-summary")}`;
}

function entry(o, g = false) {
  const post = isDailyPost(o);
  const library = view === "library" && !g && isPaper(o);
  const guide = library && o.libraryGuide;
  const content = guideContent(guide, o, "detail", true);
  const kws = view === "library" && !term && readingTab === "all" && o.libraryReason
    ? "匹配 · " + o.libraryReason : (o.actions || o.tags.slice(0, 3)).join(" · ");
  return `<article class="entry topic-${o.topic}"${library ? ` data-library-doc="${o.id}"` : ""}>
    <div class="entry-gutter" aria-hidden="true">
      <span class="entry-code">${esc(o.code)}</span>
      <span class="entry-date">${shortDate(itemDate(o))}</span>
    </div>
    <div class="entry-body">
      <div class="entry-kicker">
        ${library ? `<span class="entry-code-inline">${esc(o.code)}</span>` : ""}
        ${post ? '<span class="marker">公众号推文</span>' : rubric(o.topic)}
        ${o.type === "clue" && !post ? `<span class="marker warn">线索</span>` : ""}
        ${o.private ? `<span class="marker">私有</span>` : ""}
        <span class="entry-source">${esc(o.journal || o.source)}</span>
        <span class="entry-date-inline">${shortDate(itemDate(o))}</span>
        ${guide ? `<span class="entry-guide-source">${icon("star")}${guideSource(guide)}</span>` : ""}
        ${library ? libraryTranslateButton([o]) : ""}
        ${library && kws ? `<span class="entry-match">${esc(kws)}</span>` : ""}
      </div>
      <div class="entry-main-row">
        <div class="entry-text-col">
          <h2 class="entry-title"><button type="button" class="titlebtn entry-title-btn" ${library ? `title="${readingHint}"` : ""} data-act="${(g ? "gdetail:" : "detail:") + o.id}">${esc(post ? o.title : guide?.heading || o.headline || o.title)}</button></h2>
          ${guide ? libraryIntro(o, guide) : renderSummary(post ? postExcerpt(o) : o.summary || o.excerpt)}
        </div>
        ${
          o.image && !isPdfUrl(o.image)
            ? `<img class="entry-thumb" src="${esc(o.image)}" alt="" referrerpolicy="no-referrer" loading="lazy" onerror="this.hidden=true">`
            : ""
        }
      </div>
      ${isPaper(o) && !g ? provenance(get(o.id) || o, db.items, o.reason) : ""}
      ${readingMarker(o)}
      <div class="entry-foot">
        <div class="entry-notes">
          ${!library ? `<span class="entry-code-inline">${esc(o.code)}</span>` : ""}
          ${kws && !library ? `<span class="entry-keywords">${esc(kws)}</span>` : ""}
          ${!library && kws && o.evidence ? `<span class="sep">·</span>` : ""}
          ${!guide && o.evidence ? `<span class="entry-evidence">${esc(o.evidence)}</span>` : ""}
        </div>
        ${content ? `<details class="entry-guide">
          <summary>${icon("want")}${guide.abstract_zh ? "研究导读与摘要" : "中文导读"}<svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4"/></svg></summary>
          ${content}
        </details>` : ""}
        <div class="entry-tools">${ext(o.url, "原文", o)}${personalMode && view === "library" ? `<span data-reading-quick="${o.id}">${zoteroButton(o, true)}</span>` : ""}${saveButton(o)}${shareButton(o, "分享")}</div>
      </div>
    </div>
  </article>`;
}

function trackedKeywords() {
  return [
    ...new Set(
      Object.values(db.rules.topics)
        .filter((t) => t.enabled)
        .flatMap((t) => [...t.any, ...t.must]),
    ),
  ];
}

function rail(a, g) {
  const n = (t) => a.filter((x) => x.topic === t).length,
    p = db.rules,
    health = db.health.filter((r) => r.success && db.modules[r.code]),
    last = health
      .map((r) => r.success)
      .sort()
      .at(-1),
    trackedTerms = trackedKeywords().slice(0, 14);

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

function openWxFinder(link = "") {
  const form = modal.querySelector("#submit");
  const edited = form && Array.from(form.querySelectorAll("input, textarea")).some((field) =>
    field.type === "checkbox" ? field.checked : field.value.trim());
  if (edited && !confirm("切换到添加公众号会清空当前未保存的收录内容，继续吗？")) return;
  show("添加公众号", wxFinder());
  modal.querySelector("#dialogTitle").insertAdjacentHTML("afterbegin", icon("wechat"));
  mountWxFinder(modal.querySelector(".wx-finder"), link, { wechat: () => db.wechat, api, reload, toast });
}

function wxChoices(q = "") {
  const entries = wxMatches(q, db.wechat, personalMode);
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
    .sort((a, b) => (b.published || b.date || "").localeCompare(a.published || a.date || ""));
  const hidden = rows.filter((x) => x.blocked);
  const showHidden = feedMode === "hidden";
  const showHistory = feedMode === "history";
  const counts = new Map();
  const recent = personalMode ? rows : rows.filter((x) => {
    const count = (counts.get(x.source) || 0) + 1;
    counts.set(x.source, count);
    return count <= 10;
  });
  const posts = showHidden
    ? hidden
    : showHistory
      ? rows.filter((x) => !x.blocked)
      : recent.filter((x) => !x.blocked && (feedMode === "all" ? !personalMode || x.wxMatch : x.wxFeed === feedMode));
  const modes = { all: "符合兴趣", history: "全部推文", hidden: "已过滤" };
  const source = subscriptions.find((x) => x.feed === feedMode)?.name;
  return `<section class="stack settings">
  ${personalMode ? heading("公众号", "管理订阅，按研究方向筛选推文。", btn("wxQuick", "添加公众号", "plus", "btn primary")) :
  `${heading("公众号", db.wechat.wechrss?.enabled ? "扫码登录微信读书后粘贴文章链接，或从下方公开目录选择。" : "从公开目录选择公众号并设置板块。", btn("wxCatalog", "更新目录", "sync", "btn ghost"), "WECHAT")}
  ${wechrssForm()}
  <div class="sheet stack">
    <div class="between wrap"><h2>从公开目录添加</h2><span class="fine">可搜索 ${count} 个来源</span></div>
    ${
      count
        ? `<form id="wxAdd" class="stack">
      <label>搜索目录<input id="wxQuery" type="search" placeholder="输入公众号名称" autocomplete="off"></label>
      <div id="wxHint" class="hint" hidden></div>
      <div class="wx-picker"><label>匹配的公众号<select name="feed" id="wxFeed" required><option value="">请选择公众号</option>${wxChoices()}</select></label>
      <label>纳入板块<select name="topic">${topicList()
        .map((t) => `<option value="${t}">${titles[t]}</option>`)
        .join("")}</select></label>
      <button class="btn primary" type="submit">订阅并同步</button></div></form>`
        : '<p class="hint">请先点右上角「更新目录」加载可订阅的公众号。</p>'
    }
    <p class="fine">每个公众号每次最多同步最新 10 篇，历史文章和收藏保留。个人晨报仍按板块、关键词、来源和条数筛选。</p>
  </div>`}
  ${personalMode ? '<section class="sheet wr-panel between wrap" aria-label="微信读书"><span class="fine" role="status">正在读取微信读书登录状态…</span></section>' : ""}
  <div class="sheet wx-subscriptions">
    <div class="sheet-head between wrap"><h2>我的订阅 · ${subscriptions.length}</h2>${btn("go:prefs", "设置晨报筛选", "arrow", "text-link")}</div>
    ${
      subscriptions
        .map(
          (
            x,
          ) => `<div class="source between wrap"><div>${btn("wxView:" + x.feed, x.name, "", "text-link")}　${personalMode && wxProvider(x.feed, db.wechat) ? tag(wxProvider(x.feed, db.wechat)) : rubric(x.topic)}
       <p class="fine">${x.feed.startsWith("wechrss-") ? "WechRss · " : !personalMode && x.feed === "ai4mat-index" ? "转载索引 · 收录不完整，按转载日期排序 · " : ""}${x.success ? date(x.success) + " 同步 · " + x.count + " 篇" : "尚未同步"} ${esc(x.error || "")}</p></div>
       <div class="row wrap">${btn("wxSync:" + x.feed, "同步", "sync", "btn ghost")}${btn("wxRemove:" + x.feed, "取消订阅", "", "text-link")}</div></div>`,
        )
        .join("") || (personalMode ? '<p class="sub">还没有手动订阅的公众号。点击「添加公众号」选择你想关注的账号。</p>' : '<p class="sub">还没有个人订阅。下方也会显示课题组内置的公众号文章。</p>')
    }
    ${personalMode ? wechatHelp() : ""}
  </div>
  <div id="wxPosts" class="sheet stack">
    ${personalMode ? `<div class="between wrap"><h2>${esc(modes[feedMode] || source || "推文")} · ${posts.length}</h2>
    <div class="topic-tabs" role="group" aria-label="推文筛选">${Object.entries(modes).map(([key, label]) =>
      `<button type="button" class="topic-tab ${key === feedMode ? "active" : ""}" data-act="wxView:${key}" aria-pressed="${key === feedMode}">${label}</button>`
    ).join("")}</div></div>
    <div class="wx-post-info between wrap">
    <p class="fine">${showHidden ? "这里保留自动过滤的广告和手动隐藏的推文，可逐篇恢复。" :
      feedMode === "all" ? "根据标题和公开摘录匹配论文关注词，并沿用必含词、排除词和来源设置。" :
      "这里也会显示未匹配兴趣的文章。广告和手动隐藏的文章可在「已过滤」中查看。"}</p>${btn("postHistory", "管理推文反馈", "log", "text-link")}</div>`
    : `<div class="between wrap"><h2>${showHidden ? "已过滤" : showHistory ? "历史文章" : esc(source || "最近更新")} · ${posts.length}</h2>
    <div class="row wrap">${btn("wxView:all", "最近更新", "", "text-link")}${btn("wxView:history", "历史文章", "", "text-link")}${btn("wxView:hidden", "已过滤 " + hidden.length, "", "text-link")}</div></div>
    <p class="fine">根据标题过滤推广、课程、招聘和会议广告。可手动标记漏掉的广告或恢复误判，操作仅影响自己。</p>`}
    ${
      posts
        .slice(0, limit)
        .map(
          (
            x,
          ) => `<div class="source wx-post"><div class="row" style="gap:12px;align-items:flex-start">${x.image && !isPdfUrl(x.image) ? `<img class="entry-thumb" style="width:76px;height:54px;flex:0 0 76px;margin-top:2px" src="${esc(x.image)}" alt="" referrerpolicy="no-referrer" loading="lazy" onerror="this.hidden=true">` : ""}<div><p class="fine">${esc(x.source)} · ${x.index_url && x.date ? "索引日期 " : ""}${shortDate(itemDate(x))} ${esc(x.blocked)} ${x.index_url ? ext(x.index_url, "核对出处") : ""}</p>
    ${btn("detail:" + x.id, x.headline || x.title, "", "text-link")}
    ${personalMode && !showHidden && x.wxReason ? `<p class="fine">${esc(x.wxReason)}</p>` : ""}</div></div><div class="row wrap">${ext(x.url, "原文")}${btn((showHidden ? "wxRestore:" : "wxHide:") + x.id, showHidden ? "恢复" : personalMode ? "不看这篇" : "标为广告", "", "text-link")}</div></div>`,
        )
        .join("") || (personalMode && feedMode === "all"
          ? empty("暂无符合兴趣的推文", btn("go:prefs", "调整论文关注词", "", "text-link"))
          : empty("此处暂无文章"))
    }
    ${posts.length > limit ? btn("wxMore", "显示更多", "", "btn ghost") : ""}
  </div></section>`;
}

function deliveryLabel(group) {
  if (personalMode) return db.jobs ? "本机生成存档 · 北京时间" : "本机定时生成未开启";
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
      <span class="fine">${cfg.configured ? "已配置 · " + esc(cfg.model) : personalMode ? "未配置" : "未配置（每成员自行接入）"}</span>
    </div>
    <p class="fine">用于英文论文生成「中文标题 + 约 200 字中文解读」与个人周报归纳。${personalMode ? "启用后，相关内容会发送至所选模型，可能产生费用。" : "API Key 仅保存在本机并归你本人使用，管理员和其他成员无法查看或共用。"}</p>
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
      <label class="check-row"><input name="autoDaily" type="checkbox" ${cfg.autoDaily && (!personalMode || cfg.configured) ? "checked" : ""}><span>每日晨报自动生成英文论文中文标题与约 200 字解读</span></label>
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
                <label class="check-row"><input name="eng_${esc(code)}_on" type="checkbox" ${st.enabled && (!personalMode || st.configured) ? "checked" : ""}><strong>${esc(meta.label || meta.name)}</strong></label>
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
        <label class="wide">中英双语检索词（每行一条，最多 6 条）<textarea class="profile-textarea" name="queries" rows="4" placeholder="${esc((cfg.defaultQueries || []).join("\n") || "填写要发送给搜索服务的检索词")}">${esc((cfg.queries || []).join("\n"))}</textarea></label>
      </div>
      <label class="check-row"><input name="enabled" type="checkbox" ${cfg.enabled && (!personalMode || activeNames.length) ? "checked" : ""}><span>在每日智能精筛前自动执行联网搜索</span></label>
      <div class="row wrap">
        <button type="submit" class="btn primary">保存搜索配置</button>
      </div>
    </form>
  </div>`;
}

const researchPresets = [
  // Subscriptions use literal keywords. Projects recognize bilingual equivalents.
  ["界面热输运", ["thermal boundary conductance", "thermal boundary resistance", "interfacial thermal", "Kapitza", "Si-on-SiC", "界面热导", "界面热阻"],
    ["界面热输运", "界面热导", "界面热阻", "Si-on-SiC", "声子透射"]],
  ["机器学习势与声子", ["machine learning potential", "machine-learned interatomic", "neuroevolution potential", "MLIP", "MLFF", "phonon", "phonons", "声子", "机器学习势"],
    ["机器学习势", "神经演化势", "声子", "GPUMD"]],
  ["器件自热", ["self-heating", "self heating", "electrothermal", "electro-thermal", "SOI MOSFET", "TCAD", "自热效应", "电热耦合"],
    ["器件自热", "电热耦合", "SOI MOSFET", "TCAD", "LDMOS"]],
];

function presetButtons(action) {
  if (db.modules.topic_search) return "";
  const label = action === "preset" ? "追加关注词" : "填写归类词";
  return `<div class="row wrap" role="group" aria-label="${label}"><span class="fine">${label}</span>
    ${researchPresets.map(([name], i) => btn(action + ":" + i, name, "", "pick-btn")).join("")}</div>`;
}

function projectDialog(focus) {
  const { semantic, explore } = db.recommendations;
  const setting = (key, label, enabled, note) => `<div class="project-setting">
    <label class="toggle"><input type="checkbox" id="${key}" data-recommendation ${checked(enabled)}><span>${label}</span></label>
    <p class="fine">${note}</p>
  </div>`;
  show("科研项目与推荐", `<section class="reading-tool">
    <div class="between wrap"><h3>我的项目</h3>${btn("projectEdit:0", "新建项目", "plus", "btn primary")}</div>
    <p class="sub">每篇论文归入一个项目。阅读反馈、语义关联和自动调权按组独立学习，Zotero 学习结果共用。</p>
    ${db.projects.map((p) => `<div class="reading-row project-row">
      <div><strong>${esc(p.name)}</strong>　<span class="fine">${p.count} 篇</span>
        <small>${esc(p.terms.join(" · ") || "仅手动归类")}</small></div>
      <button type="button" data-act="projectEdit:${p.id}" class="text-link" aria-label="编辑项目 ${esc(p.name)}">编辑</button>
    </div>`).join("")}
    <p class="fine">${db.projects.length ? "可在文献库和科研洞察中切换项目，在论文详情中修改归属。" : "还没有项目，所有论文在同一组学习。新建后会根据项目关键词归类现有论文。"}</p>
  </section>
  <section class="reading-tool">
    <h3>推荐方式</h3>
    ${setting("semantic", "语义推荐", semantic, "在本机识别中英文别名和相关概念，参考同组的正负反馈调整排序。")}
    ${setting("explore", "探索推荐", explore, "按规则选满至少 5 篇论文且有合适备选时，最后一篇可来自未覆盖的项目或相关新主题。保留订阅限制。")}
    <p class="fine">开关即时保存，适用于全部项目。已生成的晨报保持原样。</p>
  </section>`);
  if (focus) $(focus)?.focus({ preventScroll: true });
}

function projectEditor(id) {
  const project = db.projects.find((p) => p.id === id);
  show(project ? "编辑科研项目" : "新建科研项目", `<form id="projectForm" class="stack" data-id="${id}">
    ${project ? "" : presetButtons("projectPreset")}
    <label>项目名称<input name="name" required maxlength="40" value="${esc(project?.name)}" placeholder="填写你的课题名称"></label>
    <label>归类关键词<textarea name="terms" rows="4" placeholder="用逗号或换行分隔，留空仅手动归类">${esc(project?.terms.join("，"))}</textarea></label>
    <p class="fine">最多 24 个词，每词不超过 60 字。已收录的中英文同义词合计一次。论文归入命中词最多的项目，并列或无匹配时留在未分组。手动指定优先，订阅词保持原样。</p>
    <div class="modal-foot between wrap">
      ${project ? btn("projectRemove:" + id, "删除项目", "", "text-link") : ""}
      <div class="row wrap">${btn("projects", "取消", "", "btn ghost")}<button class="btn primary">保存项目</button></div>
    </div>
  </form>`);
  $('#projectForm [name="name"]').focus();
}

async function saveProject(path, data, control, message) {
  const result = await api("reading/" + path, data);
  try {
    // Leave unsaved subscription, model and search settings in the DOM.
    const previous = db;
    const latest = await api("dashboard");
    if (db !== previous) return;
    db = latest;
    normalizeProjectFilter();
  } catch (err) {
    modal.close();
    throw Error("设置已保存，请刷新后查看新的分组和推荐。" + err.message);
  }
  if (modal.open && control.isConnected) {
    if (path !== "recommendations") projectDialog(`[data-act="projectEdit:${result.id || 0}"]`);
    toast(message);
  }
}

function learningProfile(profile) {
  const groups = [["主题", profile.terms], ["作者", profile.authors], ["期刊", profile.journals]];
  return `<section class="reading-tool">
    <div class="between wrap"><strong>${esc(profile.scope)}</strong><small>${date(profile.learnedAt)}</small></div>
    <p class="fine">${profile.limited ? "仅纳入最近的" : "纳入"} ${esc(profile.count)} 篇论文。下方数字为相关论文篇数。${profile.count < 5 ? "样本较少，建议扩大范围。" : ""}</p>
    ${groups.map(([label, items]) => {
      if (!items.length) return "";
      const chips = items.map(({ name, count }) => tag(name + " · " + count));
      return `<div class="learning-group"><strong>${label}</strong><div>
        <div class="row wrap">${chips.slice(0, 5).join("")}</div>
        ${chips.length > 5 ? `<details><summary>更多${label}（${chips.length - 5}）</summary><div class="row wrap">${chips.slice(5).join("")}</div></details>` : ""}
      </div></div>`;
    }).join("")}
  </section>`;
}

function learningChanges(changes) {
  const rank = (n) => n == null ? "未入选" : "第 " + n + " 名";
  return `<section class="reading-tool">
    <h3>推荐排序预览</h3>
    <p class="fine">按已保存的订阅规则比较当前与预览名次，未调用 AI。主题匹配加 2 分，作者和期刊各加 1 分，合计最多 3 分。多项目共用时，项目依据薄弱的论文最多加 0.5 分。</p>
    ${changes.length ? `<div class="compact-list">${changes.map((o) => `<div class="compact">
      <div class="row wrap">${tag(rank(o.before) + " → " + rank(o.after), o.after && (!o.before || o.after < o.before) ? "ok" : "")}
        ${o.bonus ? `<small>+${esc(o.bonus)}　${o.reasons.map(esc).join(" · ")}</small>` : ""}
      </div>
      <strong class="compact-title">${esc(o.title)}</strong>
    </div>`).join("")}</div>` : '<p class="sub">当前候选论文没有新增匹配或名次变化。</p>'}
  </section>`;
}

function learningDialog() {
  show("Zotero 学习", `<div id="learningPanel" class="reading-tool">
    <p id="learnStatus" class="sub" role="status"></p><div id="learnView" class="stack"></div>
  </div>`, "ZOTERO");
  const panel = $("#learningPanel"), status = $("#learnStatus"), content = $("#learnView");
  const current = () => panel.isConnected && modal.open;
  let saved, proposal, choices = [], scope = "", loaded = false;
  const picker = (profile, preview) => topicPicker(profile,
    $("#startTerms") ? splitTerms($("#startTerms").value) : (draft || db.rules).topics.paper.any,
    (draft || db.rules).topics.paper.exclude, preview);
  function mergeWords() {
    const field = $("#startTerms") || $("#paperTerms");
    const existing = field ? splitTerms(field.value) : (draft || db.rules).topics.paper.any;
    const selected = Array.from(panel.querySelectorAll('input[name="zoteroTerm"]:checked'), el => el.value);
    return mergedTopics(existing, selected, $("#startTerms") && !$("#startExpand").checked ? 18 : 80);
  }
  async function fill(words) {
    if (!$("#startTerms") && !$("#paperTerms")) await go("prefs");
    const field = $("#startTerms") || $("#paperTerms");
    if (!field) throw Error("请打开论文订阅再填入关键词。");
    field.value = words.join("，");
    field.dispatchEvent(new Event("input", {bubbles:true}));
    if ($("#startTerms") && !$("#startTopics input[name=source]:checked")) {
      $("#startTopics input[value=openalex]").checked = true;
    }
    modal.close();
    field.focus();
    toast($("#startTerms") ? "请核对关键词和来源，点击保存并同步" : "已合并入草稿，请核对后保存设置");
  }

  function render() {
    const { active, enabled } = saved;
    modal.scrollTop = 0;
    if (proposal) {
      const profile = proposal.preview;
      const empty = !profile.terms.length && !profile.authors.length && !profile.journals.length;
      content.innerHTML = `<div class="between wrap">
          ${tag("预览 · 尚未保存", "warn")}
          <div class="row wrap">${btn("learnBack", "返回选择", "", "btn ghost")}
            ${btn("learnApply", active ? "替换并启用" : "启用学习结果", "", "btn primary")}</div>
        </div>
        ${empty ? '<p class="hint">没有提取到重复出现的主题、作者或期刊，请扩大范围后再试。</p>' : ""}
        ${watchSettings(active, true)}
        ${picker(profile, true)}
        ${learningProfile(profile)}
        ${empty ? "" : learningChanges(proposal.changes)}`;
      $('[data-act="learnApply"]').disabled = empty;
      return;
    }
    content.innerHTML = `<section class="reading-tool">
      <div class="between wrap">
        <h3>从文献库学习阅读偏好</h3>
        ${tag(enabled ? "已启用" : active ? "已停用" : "未启用", enabled ? "ok" : "")}
      </div>
      <p class="sub">先打开 Zotero，在「设置 → 高级」允许本机通信。研讯从最近 500 篇论文的题名和自动标签提取重复主题。仅启用学习结果可调整排序，勾选主题可生成订阅。</p>
      <div class="between wrap"><label for="learningScope">学习范围 · 含子分类</label>
        ${btn("learnLoad", loaded ? "刷新分类" : "加载分类", "sync", "text-link")}</div>
      <select id="learningScope"><option value="">我的文库（全部）</option>
        ${choices.map(({ key, name }) => `<option value="${esc(key)}">${esc(name)}</option>`).join("")}
      </select>
      <div class="row wrap">
        ${btn("learnPreview", active ? "重新学习并预览" : "学习并预览", "library", "btn primary")}
        ${active ? btn("learnToggle", enabled ? "停用" : "恢复启用", "", "btn ghost") +
          btn("learnClear", "清除学习结果", "", "text-link") : '<small>请先打开 Zotero，预览后再决定是否启用。</small>'}
      </div>
    </section>${active ? watchSettings(active, false) + picker(active, false) + learningProfile(active) : ""}`;
    $("#learningScope").value = scope;
  }

  async function update(action) {
    if (panel.hasAttribute("aria-busy")) return;
    if (action === "learnClear" && !confirm("清除本机保存的学习结果并停用加分？Zotero 文献和订阅设置会保留。")) return;
    if (action === "learnBack") {
      proposal = null;
      status.textContent = "";
      render();
      return;
    }
    const controls = panel.querySelectorAll("button:enabled, select:enabled");
    controls.forEach((el) => { el.disabled = true; });
    panel.setAttribute("aria-busy", "true");
    status.classList.remove("tool-error");
    status.textContent = action === "learnPreview" ? "正在读取本机 Zotero 题录并比较推荐排序…" :
      action === "learnLoad" ? "正在读取 Zotero 分类…" : "正在更新学习设置…";
    try {
      let note = "";
      if (action === "init") {
        saved = await api("learning");
        scope = saved.active?.collection || "";
        if (scope) choices = [{ key: scope, name: saved.active.scope }];
      } else if (action === "learnLoad") {
        choices = (await api("learning/collections")).collections;
        loaded = true;
        if (!choices.length) note = "没有可选分类，可直接从整个个人库学习。";
        if (scope && !choices.some((x) => x.key === scope)) {
          scope = "";
          note = "原分类已找不到，请重新选择学习范围。";
        }
      } else if (action === "learnPreview") {
        proposal = await api("learning/preview", { collection: scope });
      } else {
        if (action === "learnUse") return await fill(mergeWords());
        const words = action === "learnMerge" ? mergeWords() : null;
        const watch = $("#zoteroWatch")?.value || "off";
        if (watch === "append" && saved.active?.watch !== "append" &&
            ["learnMerge", "learnApply", "learnWatch"].includes(action) &&
            !confirm("允许每周自动追加新词？新增关注词可能发给已启用的检索平台，手动词和单独的公开检索词会保留。")) {
          status.textContent = "已取消，设置未更改。";
          return;
        }
        if (action === "learnApply" || words) saved = await api("learning/apply", { token: proposal.token, watch });
        if (action === "learnWatch") saved = await api("learning/watch", {watch});
        if (words && current()) return await fill(words);
        if (action === "learnToggle") saved = await api("learning/enabled", { enabled: !saved.enabled });
        if (action === "learnClear") {
          saved = await api("learning/clear", {});
          scope = "";
          loaded = false;
          choices = [];
        }
        proposal = null;
        note = action === "learnWatch" ? "已保存学习方式，停用学习期间不会自动更新。" : saved.enabled ? "已启用，新推荐将按学习结果加分。" : saved.active ? "已停用，学习结果已保留。" : "已清除学习结果。";
        // Keep the open preferences form intact, including edits outside the rules draft.
        try {
          const previous = db;
          const latest = await api("dashboard");
          if (db === previous) db = latest;
        } catch {
          note += "刷新推荐失败，请重新打开晨报。";
        }
      }
      if (current()) {
        status.textContent = note;
        render();
      }
    } catch (err) {
      if (!current()) return;
      status.classList.add("tool-error");
      status.textContent = err.message;
      if (action === "init") content.innerHTML = btn("init", "重试", "sync", "btn ghost");
      modal.scrollTop = 0;
    } finally {
      controls.forEach((el) => { el.disabled = false; });
      panel.removeAttribute("aria-busy");
    }
  }

  panel.addEventListener("change", (e) => { if (e.target.id === "learningScope") scope = e.target.value; });
  panel.addEventListener("click", (e) => {
    const button = e.target.closest("button[data-act]");
    if (!button) return;
    e.stopPropagation();
    update(button.dataset.act);
  });
  update("init");
}

function initReadingTool(push, returnId) {
  mountReadingTool($("#readingTools"), {
    push, returnId, db, api,
    onFolderChange() {
      readingCache.clear();
      readingJobs.clear();
      $$("[data-reading-id], #readingStatus").forEach((el) => paintReading(+(el.dataset.readingId || el.dataset.doc)));
    },
  });
}

function settings() {
  if (!draft) draft = structuredClone(pref());
  const p = draft;
  return `<section class="stack settings${personalMode ? " subscriptions" : ""}">
    ${personalMode ? personalSettings(p) : teamSettings(p)}
    <div class="sheet between foot">
      <span class="fine desk-only">${personalMode ? "预览不会保存修改" : team ? "当前编辑：群推荐规则" : "当前编辑：个人订阅规则"}</span>
      <div class="row">${btn("simulate", "预览匹配", "", "btn ghost")}${btn("saveRules", "保存设置", "", "btn primary")}</div>
    </div>
  </section>`;
}

function personalSettings(p) {
  const paper = p.topics.paper;
  const tools = btn("projects", "科研项目与推荐", "group", "text-link");
  return `${heading("论文订阅", "可以按研究方向跨期刊查找，也可以单独订阅期刊。两种方式可同时使用。", tools)}
    <div class="sheet stack subscription-main">
      <div class="between wrap">
        <label for="paperTerms">论文关注词</label>
        ${toggle("paper.enabled", "订阅论文", paper.enabled)}
      </div>
      <div class="stack" id="paperKeywords" ${paper.enabled ? "" : "hidden"}>
        <textarea id="paperTerms" data-rule="paper.any" rows="3" aria-describedby="termHint" placeholder="填写研究主题，按期刊订阅时可留空">${esc(paper.any.join("，"))}</textarea>
        <p id="termHint" class="fine">逗号或换行分隔。明确方向优先，只有宽泛词命中的论文不凑数。
          <span id="searchNotice">${queryNotice(p)}</span></p>
        <div class="row wrap">${btn("learning", "从 Zotero 更新关键词", "library", "btn ghost compact-btn")}
          ${db.zoteroChanges?.pending ? tag(db.zoteroChanges.pending+" 个新词待确认","ok") : ""}
          ${db.zoteroChanges?.unavailable ? tag("等待 Zotero 连接","warn") : ""}</div>
        ${presetButtons("preset")}
      </div>
      <div class="row wrap subscription-time">
        <label class="row">每期论文上限<input type="number" required min="1" max="30" data-rule="paper.limit" value="${paper.limit}"></label>
        ${toggle("daily", "每日晨报", p.daily)}
        <label class="row">北京时间<input type="time" required data-rule="time" value="${p.time}"></label>
      </div>
      <div class="between wrap subscription-delivery">
        <div id="paperClues" ${paper.enabled ? "" : "hidden"}>${toggle("paper.clues", "公众号精选 · 每期最多 2 篇", paper.clues)}</div>
        <span class="fine">${db.jobs ? "定时生成需保持研讯运行" : "本机定时生成未开启"}</span>
      </div>
    </div>
    ${journalSubscriptions()}
    <div class="sheet subscription-options">
      ${searchOptions(p)}
      ${trackingOptions(p, db.discovery, toggle)}
      <details id="paperFilters" ${paper.enabled ? "" : "hidden"}>
        <summary>本地筛选与预印本<small>${paperSummary(paper)}</small></summary>
        ${topicFields("paper", paper, true)}
        <p class="fine">仅筛选已采集的文献。限定来源会排除其他来源的结果，留空即可接受所有期刊。</p>
      </details>
      <details id="otherSubscriptions">
        <summary>${db.modules.weekly ? "AI 新闻与每周回顾" : "AI 新闻"}<small>${otherSummary(p)}</small></summary>
        <div class="stack">
          ${topicPanel("ai", p.topics.ai)}
          ${db.modules.weekly ? `<div class="fields">${weeklyFields(p)}</div>` : ""}
        </div>
      </details>
      <details id="modelFilters">
        <summary>模型筛选<small>${p.smart_curate ? "已开启" : "可选"}</small></summary>
        <div class="stack">
          ${toggle("smart_curate", "允许按研究方向调用模型筛选文献", Boolean(p.smart_curate))}
          <label>研究方向与筛选准则<textarea class="profile-textarea" rows="4" maxlength="1200" data-rule="profile" placeholder="${esc(db.defaultProfile || "")}">${esc(p.profile || "")}</textarea></label>
          <p class="fine">需在「模型与搜索」中配置模型并开启每日解读。自动筛选会把研究方向和候选论文发给模型，可能产生费用，篇数由模型决定。</p>
        </div>
      </details>
    </div>`;
}

function paperSummary(paper) {
  const limits = [["must", "必含"], ["exclude", "排除"], ["sources", "来源"]]
    .filter(([key]) => paper[key].length)
    .map(([key, name]) => `${name} ${paper[key].length}`);
  if (paper.preprints) limits.push("含预印本");
  return limits.join(" · ") || "不限期刊";
}

function otherSummary(p) {
  const active = [];
  if (p.topics.ai.enabled) active.push("已订阅 AI 新闻");
  if (db.modules.weekly && p.weekly) active.push("已开启周报");
  return active.join(" · ") || "未开启";
}

function teamSettings(p) {
  return `${heading("订阅设置", "用逗号或换行分隔多个关键词。英文短词按完整词匹配。", db.user.admin ? scopeSwitch() : "", "PREFERENCES")}
    <div class="hint">${team ? "正在编辑全组的公共推荐，不能使用成员私有资料。" : "仅影响你的个人晨报。新设置可先预览匹配效果，再保存。"}</div>
    ${llmPanel()}${websearchPanel()}
    ${team ? "" : `<div class="sheet stack">
      <div class="between sheet-head wrap">
        <h2>研究画像与智能精筛</h2>
        ${btn("fillProfile", "填入材料计算 / MLFF 模板", "", "text-link")}
      </div>
      <p class="hint">开启后，系统会先从高校新闻/媒体检索、公众号推文、顶刊与 arXiv 四路均衡召回，再由你的个人大模型按质量自主决定当日篇数（宁缺毋滥，不受下方固定条数限制），并生成「梗概 + 亮点 + 取舍说明」。</p>
      ${toggle("smart_curate", "启用大模型智能精筛与跨天去重", p.smart_curate !== false)}
      <label>研究方向与筛选准则<textarea class="profile-textarea" rows="4" data-rule="profile" placeholder="${esc(db.defaultProfile || "")}">${esc(p.profile || "")}</textarea></label>
    </div>`}
    <div class="sheet stack">
      <div class="sheet-head"><h2>推送时间</h2></div>
      <div class="fields">
        ${toggle("daily", "每日晨报", p.daily)}
        <label>北京时间<input type="time" data-rule="time" value="${p.time}"></label>
        ${db.modules.weekly ? weeklyFields(p) : ""}
        ${team ? "" : toggle("skip_group", "跳过已成功群推的条目", p.skip_group)}
        ${!team && !db.demo && db.modules.favorites ? toggle("cards", "个人晨报每个板块首条用收藏卡片发送", p.cards) : ""}
      </div>
      <p class="hint">${p.daily ? deliveryLabel(team) : "每日晨报已暂停"}。本机需在预定时间保持运行。错过后只补网页存档。</p>
    </div>
    ${topicList().map((t) => topicPanel(t, p.topics[t])).join("")}`;
}

function weeklyFields(p) {
  const days = Array.from("一二三四五六日", (d, i) =>
    `<option value="${i}" ${i === p.week_day ? "selected" : ""}>周${d}</option>`).join("");
  return `${toggle("weekly", personalMode ? "每周回顾" : "每周推送", p.weekly)}
    <div class="row"><select aria-label="每周几" data-rule="week_day">${days}</select>
      <input aria-label="周报时间" data-rule="week_time" type="time" required value="${p.week_time}"></div>
    ${db.modules.summary ? toggle("week_ai", "每周将条目标题、摘要和操作交给模型归纳", p.week_ai) : ""}`;
}

function topicPanel(t, q) {
  return `<div class="${personalMode ? "stack" : "sheet"}">
    <div class="between${!personalMode && q.enabled ? " sheet-head" : ""}">
      <h2 class="row"><span class="swatch topic-bg-${t}"></span>${titles[t]}</h2>
      ${toggle(t + ".enabled", "订阅此板块", q.enabled)}
    </div>
    ${topicFields(t, q)}
  </div>`;
}

function topicFields(t, q, advanced = false) {
  const fields = [
    ["must", "必须全部包含", "可留空"],
    ["exclude", "排除词 · 优先过滤", "如 广告，招聘"],
    ["sources", advanced ? "限定推荐来源（可选）" : "限定期刊或来源", "留空包含全部来源"],
  ];
  if (!advanced) fields.unshift(["any", "关注词 · 任一命中", t === "paper" ? "MLFF，DFT，分子动力学" : "编程，智能体"]);
  return `<div class="fields" id="${t}Fields" ${q.enabled ? "" : "hidden"}>
    ${fields.map(([f, label, ph]) =>
      `<label>${label}${personalMode && f === "any"
        ? `<textarea data-rule="${t}.${f}" placeholder="${ph}" rows="3">${esc(q[f].join("，"))}</textarea>`
        : `<input data-rule="${t}.${f}" placeholder="${ph}" value="${esc(q[f].join("，"))}">`}</label>`).join("")}
    <div class="stack compact-toggles">${advanced ? "" : toggle(t + ".clues", "收录公众号线索", q.clues)}${t === "paper" ? toggle(t + ".preprints", "包含预印本", q.preprints) : ""}</div>
    ${advanced ? "" : `<label>每期最多条数<input type="number" required min="1" max="30" data-rule="${t}.limit" value="${q.limit}"></label>`}
    ${advanced ? "" : `<div class="source-picks wide">${db.sources.filter((v) => v.topic === t).map((v) => {
      const on = q.sources.includes(v.name);
      return `<button type="button" data-act="source:${esc(v.code)}" aria-pressed="${on}" class="pick-btn${on ? " active" : ""}">${on ? "✓ " : "+ "}${esc(v.name)}</button>`;
    }).join("")}</div>`}
  </div>`;
}

function showSourcePicks(t) {
  for (const button of $$(`#${t}Fields .source-picks button`)) {
    const source = db.sources.find((v) => v.code === button.dataset.act.split(":")[1]);
    const on = draft.topics[t].sources.includes(source.name);
    button.setAttribute("aria-pressed", String(on));
    button.classList.toggle("active", on);
    button.textContent = (on ? "✓ " : "+ ") + source.name;
  }
}

function optionalServices() {
  return `<section class="stack settings personal-services">
    ${heading("模型与搜索", "这两项服务按需配置，分别保存。启用后会向服务商发送检索词或论文内容。")}
    <p class="fine">使用本机 DeepSeek 账号无需在这里填写密钥。新论文自动导读在「文献库」开启，晨报导读格式在「微信推送」选择。</p>
    ${llmPanel()}
    ${websearchPanel()}
  </section>`;
}

function scopeSwitch() {
  if (personalMode) return "";
  return `<div class="scope-switch" role="group" aria-label="范围切换">${btn("scope:mine", "个人", "", "scope-btn " + (!team ? "active" : ""))}${btn("scope:team", "课题组", "", "scope-btn " + (team ? "active" : ""))}</div>`;
}

function weekly() {
  const w = weekData;
  if (!w) return "";
  return `<section class="stack reader">
    ${heading(
      team ? "课题组周报" : "我的周报",
      `${w.start} 至 ${w.end} · ${personalMode ? "按收藏、想读和已读标记时间归档" : team ? "仅统计公开分享" : "按收藏和分享时间归档"}`,
      scopeSwitch(),
      "WEEKLY DIGEST",
    )}
    <div class="week-summary">
      ${(personalMode ? topicList() : Object.keys(titles))
        .map(
          (t) =>
            `<div class="week-stat"><span class="rubric topic-${t}">${titles[t]}</span><strong class="week-num">${String(w.counts[t] || 0).padStart(2, "0")}</strong></div>`,
        )
        .join("")}
    </div>
    <div class="between wrap week-bar">
      <h2>近七天${personalMode ? "标记" : "收录"} · ${w.entries.length} 篇</h2>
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
            "本周还没有" + (personalMode ? "收藏、想读或已读记录" : team ? "公开分享" : "分享或收藏"),
            btn("go:library", personalMode ? "浏览文献库" : "浏览全部资讯", "", "btn ghost"),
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

function journalSubscriptions() {
  const feeds = db.sources.filter(v => v.topic === "paper" && ["journal", "crossref", "rss"].includes(v.kind));
  const active = feeds.filter(v => db.modules[v.code]).length;
  return `<section class="sheet journal-subscriptions">
    <div class="between wrap">
      <h2>我的期刊</h2>
      ${btn("journalSearch", "添加期刊", "plus", "btn ghost")}
    </div>
    <p class="fine">按刊名或 ISSN 订阅新文。添加、暂停、取消会立即生效，保留已收录的文献和阅读记录。</p>
    ${feeds.length ? `<details id="journalList" ${feeds.length <= 3 ? "open" : ""}>
      <summary>管理期刊 <small>已开启 ${active} / ${feeds.length} 个来源</small></summary>
      <div class="source-list">${feeds.map(sourceRow).join("")}</div>
    </details>` : ""}
  </section>`;
}

function sourceRow(v) {
  const h = db.health.find(x => x.code === v.code);
  const custom = personalMode && v.kind === "journal";
  const label = v.kind === "wechat" ? "公众号线索" : custom ? "Crossref · ISSN " + v.code.slice(8) : v.kind.toUpperCase();
  return `<div class="source between">
    <div class="source-info">
      <strong>${esc(v.name)}</strong>
      <small>${titles[v.topic]} · ${esc(label)} · ${!db.modules[v.code] ? "已暂停" : h?.success ? "上次成功 " + date(h.success) : "未同步"}</small>
    </div>
    <div class="tools">
      ${h?.error ? tag(h.error, "warn") : h ? tag(h.count + " 条", "ok") : ""}
      ${db.modules[v.code] ? btn("refresh:" + v.code, "更新", "sync", "icon-btn only") : ""}
      ${toggle("switch:" + v.code, "", db.modules[v.code], "开关 " + v.name)}
      ${custom ? btn("journalUnfollow:" + v.code.slice(8), "取消订阅", "", "text-link") : ""}
    </div>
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
    ${personalMode ? heading("期刊与来源", db.modules.topic_search || (db.rules.search_mode && db.rules.search_mode !== "default")
      ? "OpenAlex 和 arXiv 跨期刊检索，没有检索词时暂停。使用 arXiv 需开启「包含预印本」。期刊独立订阅，关闭来源保留已有文献。"
      : "控制从哪里采集论文。暂停来源会保留文献库中已有的论文。") : heading(
      "管理后台",
      db.demo ? "本机演示 · 两位虚拟成员的资料仅供体验" : "仅管理公共来源、成员访问和群推荐",
      btn("groupPrefs", "群推荐设置", "prefs", "btn ghost"),
      "ADMINISTRATION",
    )}
    ${personalMode ? "" : wecomPanel()}
    <div class="sheet">
      <div class="between sheet-head wrap"><h2>信息源同步</h2>${personalMode ? `<div class="row wrap">${btn("journalSearch", "添加期刊", "plus", "btn ghost")}${refreshButton(true)}</div>` : btn("refresh", db.refreshing ? "同步中…" : "同步已开启来源", "sync", "btn primary")}</div>
      <div class="source-list">
        ${db.sources
          .filter((v) => !personalMode || db.modules[v.topic])
          .map(sourceRow)
          .join("")}
      </div>
    </div>

    ${personalMode ? "" : `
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
    </div>`}
  </section>`;
}

function projectAssignment(o) {
  if (!isPaper(o) || !db.projects?.length) return "";
  const auto = o.projectManual ? "恢复自动归类" : "自动 · " + projectName(o.projectId);
  return `<label class="between project-assignment">科研项目
    <select id="paperProject" data-doc="${o.id}" class="inline-select">
      <option value="">${esc(auto)}</option>${projectOptions(o.projectManual ? String(o.projectId) : "")}
    </select>
  </label>${o.relatedProjects?.length ? `<p class="fine">同时关联 ${esc(o.relatedProjects.map(projectName).join("、"))}。阅读反馈归入主项目。</p>` : ""}`;
}

function relevance(o) {
  const issue = activeEdition || (db.today?.entries.length ? db.today : null);
  const exploration = view === "home" && !term && (issue?.entries || db.personal).find((p) => p.id === o.id)?.exploration;
  const reasons = (exploration ? `<div class="learning-match">${tag("探索推荐")} ${esc(exploration)}</div>` : "") +
    feedbackReason(o.feedback) + feedbackReason(o.semantic, "语义推荐") + feedbackReason(o.adaptive, "自动调权") +
    (o.learning?.length ? `<div class="learning-match">${tag("Zotero 学习", "ok")} ${o.learning.map(esc).join(" · ")}</div>` : "");
  if (isPaper(o)) {
    const current = displayedDaily()?.entries.find((p) => p.id === o.id);
    return provenance(o, db.items, current?.reason, reasons);
  }
  const basis = db.personal.find((p) => p.id === o.id)?.basis || db.rejected[o.id] || "未入选";
  return `<details class="recommendation-reasons"><summary>查看推荐依据</summary>
    <p class="fine">当前订阅 · ${esc(basis)}</p>${reasons}</details>`;
}

function ruleReason(o, g) {
  if (g) return "群推荐规则 · " + (o.reason || "公开分享");
  return "个人规则 · " + (db.personal.find((a) => a.id === o.id)?.reason || db.rejected[o.id] || "未入选");
}

function detail(id, g, recheck = true) {
  const o = g
    ? [...db.group, ...db.board, ...(team && weekData ? weekData.entries : [])].find((i) => i.id === +id)
    : get(id);
  if (!o) return;
  const row = !g && displayedDaily()?.entries.find((x) => x.id === o.id);
  const post = isDailyPost(o);
  const library = view === "library" && !g && isPaper(o);
  const guide = !post && (library ? o.libraryGuide : row?.guide);
  const title = post ? o.title : guide?.heading || o.headline || o.title;
  const content = post ? renderSummary(o.excerpt || "暂无推文摘录，请打开原文阅读。", "detail") : guideContent(guide, o);
  const moreSources = o.origins.filter((x) => x.url && x.url !== o.url);
  const restoreTitle = !modal.open && rememberReadingFocus();
  show(
    `${o.code} · ${post ? "公众号推文" : titles[o.topic]}`,
    `<div class="detail-meta-block">
      <h3 class="detail-title">${esc(title)}</h3>
      ${title && o.title && title.trim() !== o.title.trim() ? `<div class="fine">${esc(o.title)}</div>` : ""}
      ${o.authors ? `<div class="detail-authors">${esc(o.authors)}</div>` : ""}
      <div class="detail-meta-line">
        ${post ? '<span class="marker">公众号推文</span>' : rubric(o.topic)}
        <span class="sep">·</span>
        <span>${esc(post ? o.source : o.journal || o.source)}</span>
        <span class="sep">·</span>
        <span class="mono-date">${date(itemDate(o))}</span>
        ${o.private ? `<span class="marker">私人资料</span>` : ""}
      </div>
      ${o.doi ? `<div class="detail-doi">DOI　<span>${esc(o.doi)}</span></div>` : ""}
      ${o.tags.length ? `<div class="detail-tags sub">${o.tags.map(esc).join(" · ")}</div>` : ""}
    </div>
    ${personalMode ? `<section class="reading-status">
      ${isPaper(o) ? `<div class="between wrap reading-actions"><strong>阅读标记</strong>${saveButton(o, true)}</div>${ratingRow(o)}` : ""}
      ${post ? postVotes(o) : ""}
      <div id="paperRecommendation">${post && row?.reason ? `<p class="fine">本期入选依据　${esc(row.reason)}</p>` : projectAssignment(o) + relevance(o)}</div>
      ${isPaper(o) ? relatedPapers(o, db.items, db.modules.openalex && db.rules.topics.paper.enabled) : ""}
      <div id="readingStatus" data-doc="${o.id}" aria-live="polite">${readingDetail(o)}</div>
      ${openAccessRow(o)}
    </section>` : ""}
    ${
      o.image && !isPdfUrl(o.image)
        ? `<figure class="detail-cover"><img src="${esc(o.image)}" alt="" referrerpolicy="no-referrer" loading="lazy" onerror="this.parentElement.hidden=true"></figure>`
        : ""
    }
    <div class="detail-prose-block">
      <div class="between wrap">
        <div class="detail-rubric">${post ? "推文摘录" : guideSource(guide) || (o.generated ? "AI 解读 · " : "") + esc(o.evidence)}${!post && o.abstract_source === "OpenAlex" ? " · OpenAlex" : ""}</div>
        ${library && o.canTranslateLibrary ? libraryTranslateButton([o]) : summaryButton(o, g)}
      </div>
      ${content || renderSummary(o.summary || o.excerpt || "暂无摘要。请通过原文核实研究结论。", "detail")}
    </div>
    ${!content && o.summary && o.excerpt ? `<details class="excerpt-fold"><summary>查看原始摘录</summary><p class="detail">${esc(o.excerpt)}</p></details>` : ""}
    ${personalMode ? "" : `<div class="hint">${esc(ruleReason(o, g))}</div>`}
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
            .map((x) => ext(x.url, x.name + (x.private ? " · 私人来源" : ""), o))
            .join("")}</div>`
        : ""
    }
    ${o.wx && !g ? btn((o.blocked ? "wxRestore:" : "wxHide:") + o.id, o.blocked ? "恢复这篇文章" : personalMode ? "不看这篇" : "标为广告", "", "text-link") : ""}
    <div class="modal-foot between wrap">
      <div class="row wrap">
        ${isPaper(o) ? "" : saveButton(o)}${shareButton(o, "分享到课题组", "btn ghost")}
        ${personalMode && o.type === "paper" ? btn("ablesciHelp:" + o.id, "科研通求助", "ablesci", "btn ghost") : ""}
        ${personalMode ? btn("exportNote:" + o.id, "导出笔记", "down", "btn ghost") : ""}
      </div>
      ${ext(o.url, "阅读原文", o)}
    </div>`,
  );
  if (restoreTitle) modal.addEventListener("close", restoreTitle, { once: true });
  if (personalMode) {
    if ($("#paperAccess")) bindPaperAccess(o);
    if (recheck) checkReading([o.id]);
  }
}

const ablesciUrls = {
  checkin: "https://www.ablesci.com/",
  mine: "https://www.ablesci.com/my/assist-my",
  create: "https://www.ablesci.com/assist/create",
};
const requestLabels = { pending: "待求助", posted: "已发布", received: "已获取" };

function ablesciLink(key, label, cls = "btn ghost", copyId = null) {
  // Keep the native external link independent of clipboard access. No metadata goes in the URL.
  return `<a class="${cls}" data-ablesci="${key}" ${copyId ? `data-act="ablesciPublish:${copyId}"` : ""}
    href="${ablesciUrls[key]}" target="_blank" rel="noopener noreferrer">${label}${icon("up")}</a>`;
}

function ablesciCheckin() {
  const state = db.ablesci;
  return `<section class="ablesci-checkin between wrap" aria-label="科研通签到">
    <div class="row wrap">
      ${ablesciLink("checkin", "去科研通签到", "text-link")}
      <span class="fine">登录后，点击首页右侧「今日打卡签到」。</span>
    </div>
    <div class="row wrap">
      ${state ? `<span class="mono-date">${esc(state.today)}</span>
        ${state.checked ? tag("已标记签到", "ok") : ""}
        ${btn("ablesciCheckin", state.checked ? "撤销标记" : "标记今日已签", "", "text-link")}`
        : btn("go:ablesci", "查看签到记录", "", "text-link")}
    </div>
  </section>`;
}

// A tray window can stay open overnight. Only replace the check-in strip, preserving drafts and dialogs.
let checkingAblesciDay = false;
async function refreshAblesciDay() {
  const state = db?.ablesci;
  if (!state || checkingAblesciDay || document.hidden || !$(".ablesci-checkin")) return;
  if (state.today === new Date().toLocaleDateString("sv-SE", { timeZone: "Asia/Shanghai" })) return;
  checkingAblesciDay = true;
  try {
    const next = await api("ablesci");
    if (db.ablesci !== state) return;
    db.ablesci = next;
    const bar = $(".ablesci-checkin");
    if (bar) bar.outerHTML = ablesciCheckin();
  } catch (err) {
    if ($(".ablesci-checkin")) toast(err.message);
  } finally {
    checkingAblesciDay = false;
  }
}

window.addEventListener("focus", refreshAblesciDay);
document.addEventListener("visibilitychange", refreshAblesciDay);

// A background WebView can outlive the previous day or wake before the daily job.
let checkingMorning = false;
async function refreshMorning() {
  const paused = () => document.hidden || view !== "home" || activeEdition || term || busy ||
    modal.open || dateMenuOpen || $(".drawer.open, .brief-popup:not([hidden])") ||
    document.activeElement === $("#search") || !$("#page");
  if (!personalMode || !db?.rules.daily || checkingMorning || paused()) return;
  const now = new Date().toLocaleString("sv-SE", { timeZone: "Asia/Shanghai" });
  const day = now.slice(0, 10);
  if (db.today?.period === day || now.slice(11, 16) < db.rules.time) return;
  const previous = db;
  const revision = dashboardRevision;
  checkingMorning = true;
  try {
    const next = await api("dashboard");
    if (previous !== db || revision !== dashboardRevision || paused() || !next.today) return;
    db = next;
    draw();
  } catch {
    // Keep the current page during a temporary local service interruption.
  } finally {
    checkingMorning = false;
  }
}

window.addEventListener("focus", refreshMorning);
document.addEventListener("visibilitychange", refreshMorning);
setInterval(refreshMorning, 60000);

function requestControls(id, state) {
  const set = (value, label) => btn("ablesciState:" + id + ":" + value, label, "", "text-link");
  return `<div class="row wrap ablesci-marks">
    ${state ? tag(requestLabels[state], state === "received" ? "ok" : state === "posted" ? "warn" : "") : ""}
    ${state !== "pending" ? set("pending", state ? "标为待求助" : "加入待求助") : ""}
    ${state !== "posted" ? set("posted", "标为已发布") : ""}
    ${state !== "received" ? set("received", "标为已获取") : ""}
    ${state ? set("remove", "移出清单") : ""}
  </div>`;
}

function ablesciPage() {
  const rows = db.ablesci.items;
  const tools = ablesciLink("mine", "我的求助") + ablesciLink("create", "发布求助", "btn primary");
  return `<section class="stack settings">
    ${heading("科研通", "签到和求助均在官网完成。下方标记由你手动维护，只保存在本机。", tools, "ABLESCI")}
    ${ablesciCheckin()}
    <div class="sheet" id="ablesciList">
      <div class="between wrap sheet-head"><h2>本地求助清单 · ${rows.length}</h2>
        ${btn("go:library", "从文献库选择", "library", "text-link")}
      </div>
      ${rows.map(({ doc, state, updated }) => {
        const item = get(doc);
        return `<article class="ablesci-entry">
          ${item ? btn("ablesciHelp:" + doc, item.title, "", "titlebtn entry-title-btn")
            : `<strong>条目 R${Number(doc)} 暂不可用</strong>`}
          <div class="between wrap">
            <small>${item?.doi ? "DOI " + esc(item.doi) + " · " : ""}${date(updated)} 更新</small>
            ${item ? requestControls(doc, state) : btn("ablesciState:" + doc + ":remove", "移出清单", "", "text-link")}
          </div>
        </article>`;
      }).join("") || empty("清单为空。在论文详情点击「科研通求助」，即可加入待求助清单。")}
    </div>
  </section>`;
}

function ablesciDialog(o) {
  if (!o || o.type !== "paper") return;
  const state = db.ablesci?.items.find((row) => row.doc === o.id)?.state;
  const year = String(o.date || "").match(/^\d{4}/)?.[0];
  const meta = [o.authors, o.journal || o.source, year].filter(Boolean).join(" · ");
  const citation = [o.title, meta, o.doi && "DOI " + o.doi].filter(Boolean).join("\n");
  const done = state === "posted" || state === "received";
  show("科研通求助", `<section id="ablesciDialog" class="stack">
    <div class="detail-meta-block">
      <h3 class="detail-title">${esc(o.title)}</h3>
      <p class="sub">${esc(meta)}</p>
      ${o.doi ? `<label>DOI<input id="ablesciQuery" readonly value="${esc(o.doi)}"></label>`
        : `<label>未收录 DOI，可用原题求助<textarea id="ablesciQuery" readonly rows="2">${esc(o.title)}</textarea></label>`}
      <textarea id="ablesciCitation" aria-label="完整题录" hidden readonly rows="4">${esc(citation)}</textarea>
      <div class="row wrap">${btn("ablesciCopy", "复制完整题录", "paper", "text-link")}
        <span class="fine" id="ablesciCopyStatus" role="status"></span></div>
    </div>
    <p class="hint">${done
      ? `本机已标记「${requestLabels[state]}」。请先查看「我的求助」，避免重复发布。`
      : "在科研通发布页粘贴检索内容，核对文献信息及悬赏后自行发布。发布后请回来标记。"}
    </p>
    <div class="row wrap">
      ${done ? ablesciLink("mine", "我的求助", "btn primary")
        : ablesciLink("create", o.doi ? "复制 DOI 并去求助" : "复制原题并去求助", "btn primary", o.id)}
    </div>
    <div class="modal-foot between wrap"><span class="fine">本地清单</span>${requestControls(o.id, state)}</div>
  </section>`, "ABLESCI");
}

async function copyForAblesci(citation) {
  const field = $(citation ? "#ablesciCitation" : "#ablesciQuery");
  const status = $("#ablesciCopyStatus");
  try {
    await navigator.clipboard.writeText(field.value);
    status.textContent = citation ? "已复制完整题录" : "已复制，请在官网粘贴";
  } catch {
    if (!modal.open || !field.isConnected) return;
    field.hidden = false;
    field.focus();
    field.select();
    status.textContent = "剪贴板不可用，请按 Ctrl+C 手动复制";
  }
}

const zoteroSaving = new Set();

function zoteroDialog(o) {
  if (!o || !personalMode) return;
  if (zoteroSaving.has(o.id)) return toast("这篇论文正在添加，请稍后再检查");
  show(
    "添加到 Zotero",
    `<section id="zoteroPanel" class="stack">
      <h3 class="detail-title">${esc(o.title)}</h3>
      <div id="zoteroInfo" class="stack"></div>
      <p class="hint" id="zoteroStatus" role="status" aria-live="polite"></p>
      <div class="modal-foot wrap"></div>
    </section>`,
    "ZOTERO",
  );
  const panel = $("#zoteroPanel");
  const info = $("#zoteroInfo");
  const status = $("#zoteroStatus");
  const actions = panel.querySelector(".modal-foot");
  const path = "zotero/" + o.id;
  let result;

  function render(record) {
    result = record;
    panel.querySelector("h3").textContent = result.title || o.title;
    if (result.state === "ready") {
      info.innerHTML = `<p class="sub">${esc(result.type)} · DOI　${esc(result.doi || "未提供")}</p>
        <label>保存到分类<select id="zoteroCollection">${result.collections.map(({ key, name }) =>
          `<option value="${esc(key)}" ${key === result.defaultKey ? "selected" : ""}>${esc(name)}</option>`,
        ).join("")}</select></label>`;
      status.textContent = "仅添加题录和可用的摘要，不包含 PDF 或个人笔记。确认后请留意 Zotero 的授权弹窗。";
      actions.innerHTML = btn("zoteroSave", "确认添加", "plus", "btn primary");
    } else if (result.state === "existing" || result.state === "saved") {
      updateReading(o.id, { zotero: { ...result, state: "existing", pdf: null } });
      info.innerHTML = `<p class="sub">所在位置　${esc(result.collection || "我的文库")}</p>`;
      status.textContent = result.state === "existing"
        ? "已在库中" + (result.matchedBy ? ` · 按${result.matchedBy}匹配` : "") + "，未重复添加。"
        : "已添加到 Zotero。";
      actions.innerHTML = btn("zoteroOpen", "在 Zotero 中查看", "up", "btn primary");
    } else {
      throw Error("未能确认条目状态，请重新检查。");
    }
  }

  // Each request belongs to this panel. Closing it must leave other dialogs usable.
  async function request(action) {
    if (panel.hasAttribute("aria-busy")) return;
    const active = () => modal.open && panel.isConnected;
    const loading = {
      zoteroRetry: "正在检查 Zotero 个人文库…",
      zoteroSave: "正在添加题录。如需授权，请切换至 Zotero 确认。",
      zoteroOpen: "正在打开 Zotero…",
      zoteroRis: "正在准备 RIS 文件…",
    };
    panel.setAttribute("aria-busy", "true");
    const controls = panel.querySelectorAll("button, select");
    controls.forEach((el) => { el.disabled = true; });
    status.classList.remove("error");
    status.textContent = loading[action];
    try {
      if (action === "zoteroRis") {
        const file = await api(path + "/ris");
        if (!active()) return;
        const filename = String(file.filename || "").replace(/[<>:"/\\|?*\x00-\x1f]/g, "_");
        saveText(file.text, /\.ris$/i.test(filename) ? filename : "研讯-" + o.id + ".ris", "application/x-research-info-systems");
        status.textContent = "已发起 RIS 下载。保存后可用 Zotero 导入。";
      } else if (action === "zoteroOpen") {
        await api("zotero/open/" + encodeURIComponent(result.key), {});
        if (active()) status.textContent = "已请求 Zotero 显示这篇论文。";
      } else {
        const save = action === "zoteroSave";
        if (save) zoteroSaving.add(o.id);
        const record = save
          ? await api(path + "/save", { collection: $("#zoteroCollection").value, preview: result.preview })
          : await api(path + "/prepare", {});
        if (active()) render(record);
      }
    } catch (err) {
      if (!active()) return;
      status.classList.add("error");
      status.textContent = err.message;
      // A failed save may have reached Zotero. Check for an existing item before retrying.
      info.replaceChildren();
      actions.innerHTML = btn("zoteroRetry", "重新检查", "sync", "btn primary") + btn("zoteroRis", "下载 RIS", "down", "btn ghost");
    } finally {
      if (action === "zoteroSave") zoteroSaving.delete(o.id);
      panel.removeAttribute("aria-busy");
      controls.forEach((el) => { el.disabled = false; });
    }
  }

  panel.addEventListener("click", (e) => {
    const button = e.target.closest("button[data-act]");
    if (!button) return;
    e.stopPropagation();
    request(button.dataset.act);
  });
  request("zoteroRetry");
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
    `${personalMode && db.wechat ? `<div class="wx-collect between wrap">
      <span>想持续关注一个公众号？</span>${btn("wxQuick", "添加公众号", "wechat", "btn ghost")}
    </div>` : ""}
    <form id="submit" class="stack">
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
        ${personalMode ? "" : `<label class="check-row"><input name="public" type="checkbox"><span>向课题组公开本次填写的全部内容</span></label>`}
      </div>
      <div class="modal-foot between wrap">${btn("lookup:0", "从 Crossref 核对 DOI", "search", "text-link")}<button class="btn primary">保存内容</button></div>
    </form>`,
    "MANUAL ENTRY",
  );
}

function preview() {
  show(
    "当前订阅预览",
    `<div class="hint">计划时间 ${db.rules.time} · ${db.rules.daily ? "已订阅" : "已暂停"}。这里展示当前规则的候选内容，${personalMode ? "存档可在「往期存档」中查看。" : "正式投递还会排除已发送条目。"}</div>
    <div class="compact-list">${
      mine()
        .map(
          (o) => isDailyPost(o) ? dailyPost(o) :
            `<div class="compact"><div class="compact-meta">${rubric(o.topic)}<span class="mono-code">${esc(o.code)}</span></div><strong class="compact-title">${esc(o.headline || o.title)}</strong><p class="sub">${esc(o.summary || (o.excerpt || "").slice(0, 260) || "仅题录")}</p><div class="between wrap"><small>${esc(o.reason)}</small>${ext(o.url, "原文", o)}</div></div>`,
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
            [x.title, (x.actions || []).join(" / "), x.summary || x.excerpt, canLink(x.url, x) ? x.url : ""].join("\n\n"),
          ),
      ]),
  ].join("\n\n");
  saveText(md, "weekly-" + w.end + ".md");
}

function saveText(text, filename, type = "text/markdown") {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type }));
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
  closeBriefTools();
  const toc = $(".personal .magazine-toc details");
  if (toc) toc.open = !matchMedia("(max-width: 860px)").matches;
});

let archivedDaily = null;
let guideTimer;
const guideRequests = new Set();
let libraryRequests = [];
let autoGuideTimer;

function autoGuideStatus(state) {
  if (!state.enabled) return "";
  if (state.running) return "生成中";
  if (state.pending) return `${state.pending} 篇待处理`;
  return state.failed ? `${state.failed} 篇未完成` : "";
}

function autoGuideControl() {
  const state = db.autoGuides;
  return `<div class="library-automation">
    <label class="toggle" title="使用本机 DeepSeek 为新入库的相关公开论文生成中文导读，按量计费">
      <input id="autoGuides" type="checkbox" role="switch" ${checked(state.enabled)} aria-describedby="autoGuideStatus">
      <span>自动导读</span>
    </label>
    <small id="autoGuideStatus" role="status">${autoGuideStatus(state)}</small>
  </div>`;
}

async function setAutoGuides(control) {
  const enabled = control.checked;
  if (busy || (enabled && !confirm("开启自动中文导读？\n\n仅处理今后新入库且符合科研兴趣的公开论文。已有译文会直接复用，私人资料、公众号推文和标为不感兴趣的论文不会发送。\n\n仅将公开标题和可用摘要发送至本机已登录的 DeepSeek 账号，按量计费。可随时关闭，不影响晨报或已有译文。"))) {
    control.checked = !enabled;
    return;
  }
  busy = control.disabled = true;
  clearTimeout(autoGuideTimer);
  try {
    db.autoGuides = await api("library/auto", { enabled });
    toast(db.autoGuides.enabled ? "已开启新入库论文自动导读" : "已关闭自动导读，晨报和已有译文不受影响");
  } catch (err) {
    toast(err.message);
  } finally {
    busy = control.disabled = false;
    if ($("#autoGuides")) {
      $("#autoGuides").checked = db.autoGuides.enabled;
      $("#autoGuideStatus").textContent = autoGuideStatus(db.autoGuides);
      followLibraryGuides();
    }
  }
}

// A completed batch may arrive while the reader is halfway through an expanded abstract.
function followLibraryGuides(entering = false) {
  clearTimeout(autoGuideTimer);
  const state = db.autoGuides;
  if (view !== "library" || !state || (!entering && !state.enabled)) return;
  const delay = entering ? 250 : (state.running || state.pending ? 8000 : 60000);
  autoGuideTimer = setTimeout(async () => {
    const paused = () => document.hidden || modal.open || busy || libraryRequests.length ||
      document.activeElement === $("#search") || db.refreshing || $(".drawer.open");
    if (view !== "library" || state !== db.autoGuides) return;
    if (paused()) return followLibraryGuides();
    try {
      const next = await api("library/auto");
      if (view !== "library" || state !== db.autoGuides) return;
      if (next.revision !== state.revision) {
        const latest = await api("dashboard");
        if (view !== "library" || state !== db.autoGuides) return;
        if (paused()) return followLibraryGuides();
        const rows = $$("#page [data-library-doc]");
        const anchor = rows.find((row) => row.getBoundingClientRect().bottom > 120);
        const top = anchor?.getBoundingClientRect().top;
        const opened = rows.filter((row) => row.querySelector(".entry-guide[open]"))
          .map((row) => [row.dataset.libraryDoc, Array.from(row.querySelectorAll("details"), (el) => el.open)]);
        db = latest;
        page();
        for (const [id, flags] of opened) {
          $$(`#page [data-library-doc="${id}"] details`).forEach((el, i) => { el.open = flags[i]; });
        }
        const target = anchor && $(`#page [data-library-doc="${anchor.dataset.libraryDoc}"]`);
        if (target) window.scrollBy(0, target.getBoundingClientRect().top - top);
        return;
      }
      db.autoGuides = next;
      $("#autoGuideStatus").textContent = autoGuideStatus(next);
    } catch {
      // Keep the last local guide visible while the desktop server recovers.
    }
    followLibraryGuides();
  }, delay);
}

function libraryTranslateButton(items, batch = false) {
  const docs = items.filter((x) => isPaper(x) && x.canTranslateLibrary).slice(0, 5).map((x) => x.id);
  if (!docs.length) return "";
  const pending = libraryRequests.length;
  const label = batch
    ? pending ? `正在生成 ${pending} 篇导读…` : `生成中文导读 · ${docs.length} 篇`
    : libraryRequests.includes(docs[0]) ? "正在生成…" : items[0].libraryGuide ? "补全中文导读" : "生成中文导读";
  return `<button type="button" class="${batch ? "btn ghost library-batch" : "text-link"}"
    data-act="translateLibrary" data-docs="${docs.join(",")}" ${pending ? "disabled" : ""}>${label}</button>`;
}

function refreshGuideButtons() {
  for (const button of $$('[data-act="translateLibrary"]')) {
    const batch = button.classList.contains("library-batch");
    const items = batch
      ? $$("#page [data-library-doc]").map((row) => get(row.dataset.libraryDoc))
      : [get(button.dataset.docs)];
    button.outerHTML = libraryTranslateButton(items, batch);
  }
}

async function translateLibrary(button) {
  if (libraryRequests.length || view !== "library") return;
  const docs = button.dataset.docs.split(",").map(Number);
  if (!docs.every((id) => get(id)?.canTranslateLibrary)) return;
  const codes = docs.map((id) => get(id).code).join("、");
  if (!confirm(`为 ${docs.length} 篇论文生成中文导读？\n${codes}\n\n仅将公开标题和可用摘要发送给本机已登录的 DeepSeek 账号，按量计费。缺少摘要时只翻译题名。不会下载全文或推送微信。`)) return;
  libraryRequests = docs;
  refreshGuideButtons();
  let result;
  try {
    result = await api("library/translate", { docs });
    const rows = $$("#page [data-library-doc]");
    const anchor = rows.find((row) => row.getBoundingClientRect().bottom > 0);
    const top = anchor?.getBoundingClientRect().top;
    for (const id of docs) {
      const item = get(id);
      if (!item?.canTranslateLibrary) continue;
      item.libraryGuide = result.guides[id] || item.libraryGuide;
      item.canTranslateLibrary = result.remaining.includes(id);
      const row = $(`#page [data-library-doc="${id}"]`);
      if (row) row.outerHTML = entry(item);
    }
    if (anchor && top < 0) {
      const next = $(`#page [data-library-doc="${anchor.dataset.libraryDoc}"]`);
      window.scrollBy(0, next.getBoundingClientRect().top - top);
    }
    const openDoc = Number($("#readingStatus")?.dataset.doc);
    if (modal.open && view === "library" && docs.includes(openDoc)) {
      const scroll = modal.scrollTop;
      detail(openDoc, false, false);
      modal.scrollTop = scroll;
    }
  } finally {
    libraryRequests = [];
    refreshGuideButtons();
  }
  const incomplete = docs.filter((id) => !result.guides[id] || result.remaining.includes(id)).length;
  toast(incomplete ? `已保留可用译文，${incomplete} 篇未完整生成或题录已变更` : `已更新 ${docs.length} 篇中文导读`);
}

function displayedDaily() {
  if (!personalMode || term) return null;
  if (view === "home") return activeEdition || db.today;
  return view === "log" && modal.open ? archivedDaily : null;
}

function guideControl(issue) {
  if (!issue) return "";
  const day = issue.period;
  if (guideRequests.has(day) || issue.guidePending) {
    if (!guideRequests.has(day)) followGuide(day);
    return `<span class="fine" role="status" data-guide-pending="${esc(day)}">正在生成中文导读…</span>`;
  }
  if (!issue.canTranslate) return "";
  const partial = issue.entries.some((row) => guideSource(row.guide));
  return btn("translateDaily:" + esc(day), partial ? "补全中文导读" : "生成中文导读", "", "text-link");
}

// Only update the edition that started the request. The reader can switch dates meanwhile.
async function applyDailyGuide(issue) {
  const day = issue.period;
  if (db.today?.period === day) db.today = issue;
  if (activeEdition?.period === day) activeEdition = issue;
  if (archivedDaily?.period === day) archivedDaily = issue;
  // Only the server can match archived translations to current public evidence.
  if (!issue.guidePending && issue.entries.some((x) => x.guide)) {
    const previous = db;
    const latest = await api("dashboard");
    if (db === previous) {
      db.items = latest.items;
      if (view === "library") page();
    }
  }
  if (displayedDaily()?.period !== day) return;
  if (view === "home" && $("#page")) page();
  if (view === "log" && $("#dailyArchive")) return openIssue("issue:mine:daily:" + day, issue);
}

function followGuide(day) {
  clearTimeout(guideTimer);
  guideTimer = setTimeout(async () => {
    const status = $("[data-guide-pending]");
    if (status?.dataset.guidePending !== day || guideRequests.has(day)) return;
    try {
      const issue = await api("edition/daily/" + encodeURIComponent(day) + "?group=false");
      if (!status.isConnected) return;
      if (issue.guidePending) followGuide(day);
      else await applyDailyGuide(issue);
    } catch {
      if (status.isConnected) status.textContent = "导读状态更新失败，请重新打开本期晨报";
    }
  }, 5000);
}

async function translateDaily(day, button) {
  const issue = displayedDaily();
  if (issue?.period !== day || !issue.canTranslate || issue.guidePending || guideRequests.has(day)) return;
  if (!confirm(`为 ${day} 的晨报生成中文导读？\n\n将通过本机已登录的 DeepSeek 账号发送最多 5 篇公开论文的题名、摘要和按关注词概括的研究方向。按量计费，仅更新桌面晨报，不发送微信。`)) return;
  guideRequests.add(day);
  button.outerHTML = guideControl(issue);
  let result;
  try {
    result = await api("edition/daily/" + encodeURIComponent(day) + "/translate", {});
  } finally {
    guideRequests.delete(day);
    const status = $("[data-guide-pending]");
    if (!result && status?.dataset.guidePending === day) status.outerHTML = guideControl(displayedDaily());
  }
  await applyDailyGuide(result);
  if (!result.guidePending) toast(result.canTranslate ? "仍有部分内容未翻译，已保留可用内容" : "中文导读已更新");
}

async function openIssue(action, updated) {
  const [operation, scope, kind, day] = action.split(":");
  const group = scope === "group";
  const report = updated || await api("edition/" + kind + "/" + day + "?group=" + group);
  const title = (group ? "课题组" : "个人") + (kind === "daily" ? "晨报" : "周报");
  const origin = report.mode === "catchup" ? "补生成" : "生成";
  const stamp =
    report.period + " · 计划 " + report.scheduled + " · " + report.created.slice(11, 16) + " " + origin;
  const warning = report.problems
    .map((x) => x.source + "（" + (x.last ? "上次成功 " + x.last.slice(0, 10) : "未成功采集") + "）")
    .join("、");
  const note = (x) => isDailyPost(x) ? postExcerpt(x) : x.summary || x.excerpt || "仅题录，暂无可核实摘要。";
  const reason = (x) => x.reason || (x.actions || []).join(" / ");
  const source = (x, guide) =>
    [x.journal || x.source, itemDate(x), guideSource(guide) || (x.generated ? "AI 解读" : x.evidence)].filter(Boolean).join(" · ");
  if (operation === "exportIssue") {
    const safe = (s) =>
      String(s || "")
        .replace(/\s+/g, " ")
        .replace(/[\\\x60*_#<>\[\]!|]/g, "\\$&");
    const sections = ["# " + title, stamp];
    if (warning) sections.push("部分来源未同步成功 · " + safe(warning));
    for (const [topic, name] of Object.entries({ ...titles, wechat: "公众号精选" })) {
      const rows = report.entries.filter((x) => (isDailyPost(x) ? "wechat" : x.topic) === topic);
      if (!rows.length) continue;
      sections.push("## " + name);
      for (const x of rows) {
        sections.push(
          "### " + x.code + " " + safe(isDailyPost(x) ? x.title : x.headline || x.title),
          safe(source(x)),
          safe(reason(x)),
          safe(note(x)),
        );
        if (canLink(x.url, x)) sections.push("<" + x.url + ">");
      }
    }
    if (!report.entries.length) sections.push("本期没有可见条目。");
    saveText(sections.join("\n\n"), scope + "-" + kind + "-" + day + ".md");
    return;
  }
  archivedDaily = personalMode && !group && kind === "daily" ? report : null;
  show(
    title + " · " + day,
    `<div class="between wrap"><small>${esc(stamp)}</small>${guideControl(archivedDaily)}${btn("exportIssue:" + scope + ":" + kind + ":" + day, "导出 Markdown", "down", "btn ghost")}</div>
    ${warning ? `<p class="issue-warning">部分来源未同步成功 · ${esc(warning)}</p>` : ""}
    ${report.hidden ? `<p class="fine">按当前可见范围隐藏了 ${report.hidden} 条。</p>` : ""}
    <div class="compact-list"${archivedDaily ? ' id="dailyArchive"' : ""}>${
      report.entries
        .map((x) => {
          if (archivedDaily && isDailyPost(x)) return dailyPost(x);
          const guide = archivedDaily && x.guide;
          return `<article class="compact">
      <div class="compact-meta">${rubric(x.topic)} <span class="mono-code">${esc(x.code)}</span> ${esc(source(x, guide))}</div>
      <h3 class="compact-title">${esc(guide?.heading || x.headline || x.title)}</h3>
      ${guide?.heading && guide.heading !== x.title ? `<p class="fine">${esc(x.title)}</p>` : ""}
      ${guideContent(guide, x) || `<p class="detail">${esc(note(x))}</p>`}
      <div class="between wrap"><small>${esc(reason(x))}</small><div class="row wrap">${ext(x.url)}${isPaper(get(x.id)) ? btn("detail:" + x.id, "完整档案", "", "text-link") : ""}${get(x.id) ? saveButton(x) : ""}</div></div>
    </article>`;
        })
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

async function markPaper(o, action, button, rating) {
  const id = o.id;
  if (pdfJobs.has(id)) return toast("这篇论文的文件操作仍在进行，请稍候。");
  if (o.activity.dismiss && !["save", "restore"].includes(action)) return toast("请先恢复这篇论文");
  if (action === "rating" && (!o.activity.read || rating === o.rating)) return;
  const undo = ["save", "want", "read"].includes(action) && !!o.activity[action];
  const verb = undo ? (action === "save" ? "unsave" : "unmark") : action;
  let path = "item/" + id + "/" + verb;
  if (o.rating && (verb === "want" || verb === "unmark")) {
    const change = verb === "want" ? "改为想读" : "取消已读";
    if (!confirm(`${change}会清除你给这篇论文的 ${o.rating} 星评价。确认${change}吗？`)) return;
    path += "?clear_rating=" + o.rating;
  }
  const inDialog = modal.contains(button);
  const restoreTitle = !inDialog && rememberReadingFocus();
  const inDetail = button.closest(".reading-status");
  const access = $("#paperAccess");
  const scroll = modal.scrollTop;
  if (access) access.inert = true;
  try {
    if (action === "rating") await api("reading/rating/" + id, { rating });
    else await api(path, {});
    if (view === "insights") invalidateInsights();
    oaJobs.delete(id);
    // If the refresh fails, an old snapshot must not leave PDF actions enabled.
    if (action !== "save") delete o.activity.want;
    try {
      await reload();
    } catch (err) {
      if (modal.open) modal.close();
      if ($("#page")) draw();
      throw Error("标记已保存，请刷新页面以同步最新状态。" + err.message);
    }
    if (inDialog && modal.open && button.isConnected) {
      if (inDetail) detail(id, false, false);
      else button.closest(".paper-marks").outerHTML = saveButton(o);
      modal.scrollTop = scroll;
    }
    const container = inDialog ? modal : root;
    const next = action === "dismiss" ? "restore" : action === "restore" ? "dismiss" : action;
    const target = action === "rating" ? `rating:${id}:${rating || 1}` : `${next}:${id}`;
    const focus = container.querySelector(`[data-act="${target}"]`) ||
      container.querySelector('.reading-tabs [aria-pressed="true"], [data-act="restoreList"]');
    if (restoreTitle) restoreTitle();
    else focus?.focus({ preventScroll: true });
    toast(undo ? "已取消" + markLabels[action] : {
      save: "已收藏",
      want: "已标为想读，可在详情中选择获取全文",
      read: "已读，后续不再推荐这篇论文",
      dismiss: "已标为不感兴趣，可在「文献库 → 不感兴趣」恢复",
      restore: "已取消不感兴趣",
      rating: rating ? `已评价 ${rating} 星 · ${ratingLabels[rating]}` : "已清除评价",
    }[action]);
  } finally {
    if (access) access.inert = false;
  }
}

async function act(action, el) {
  const [a, id, extra] = action.split(":");
  if (personalMode && a === "related") {
    const output = modal.querySelector(`[data-relations="${Number(id)}"]`);
    if (!output || !get(id)?.canDiscover) return;
    el.disabled = true;
    output.textContent = "正在核对引用关系与相似论文…";
    try {
      const result = await api("related/" + Number(id), {});
      if (result.ids.length) await reload();
      if (!modal.open || !output.isConnected) return;
      const results = relatedResults(get(id), db.items);
      const message = result.warning || (results ? "以下为已找到的关联论文，已隐藏不感兴趣的记录。" : "暂未找到可展示的关联论文，平台收录可能不完整。");
      output.innerHTML = `<p class="fine">${esc(message)}</p>` + results;
      output.querySelectorAll("details").forEach((d) => d.open = true);
    } catch (err) {
      output.textContent = err.message;
    } finally {
      el.disabled = false;
    }
    return;
  }
  if (personalMode && view === "management" && a === "manage") {
    return manage(id, {api, show, modal, toast, edited: draft && JSON.stringify(draft) !== JSON.stringify(pref())});
  }
  if (personalMode && view === "backups" && a === "backup") {
    return backupAction(id, el, { api, show, modal, edited: draft && JSON.stringify(draft) !== JSON.stringify(pref()) });
  }
  if (personalMode && a === "example") {
    const field = $("#startTerms");
    const words = new Set([...splitTerms(field.value), ...topicExamples[id]]);
    field.value = [...words].join("，");
    $("#startPreview").replaceChildren();
    field.focus();
    return;
  }
  if (personalMode && a === "queryPreview") return previewQuery(id === "start");
  if (personalMode && a === "githubSettings") return githubSettings();
  if (personalMode && a === "githubRefresh") {
    const previous = db.github.lastSync;
    el.disabled = true;
    el.querySelector("span").textContent = "同步中…";
    try {
      db.github = await api("github/refresh", {});
      if (view === "github") page();
      toast(db.github.error || (previous === db.github.lastSync ? "已读取最近同步的内容" : "GitHub 周报已更新"));
    } finally {
      el.disabled = false;
      el.querySelector("span").textContent = "刷新";
    }
    return;
  }
  if (personalMode && a === "postHistory") return postHistory();
  if (personalMode && a === "postVote") {
    const result = await api("wechat/posts/" + id + "/vote", { vote: Number(extra) });
    const history = modal.open && modal.querySelector(".modal-kicker")?.textContent === "WECHAT";
    const inDetail = el.closest(".reading-status");
    await reload();
    if (history) postHistory();
    else if (inDetail) detail(id, false, false);
    else if (modal.open && get(id)) {
      for (const node of modal.querySelectorAll('[data-post="' + id + '"]')) node.outerHTML = postVotes(get(id));
    }
    toast(result.vote ? "已记录，仅调整公众号推荐。可在「设置 → 公众号」中撤销。" : "已撤销推文反馈");
    return;
  }
  if (personalMode && a === "journalSearch") return journalSearch();
  if (personalMode && a === "journalUnfollow") {
    const source = db.sources.find(v => v.kind === "journal" && v.code === "journal-" + id);
    if (!source || !confirm(`取消订阅《${source.name}》？已收录的文献和阅读记录会保留。`)) return;
    await api("journals/unfollow", { issn: id });
    await reload();
    if ($("#journalList")) $("#journalList").open = true;
    toast("已取消期刊订阅，历史记录已保留");
    return;
  }
  if (personalMode && a === "journalFollow") {
    const original = el.innerHTML;
    el.disabled = true;
    el.textContent = "核对中…";
    try {
      const saved = await api("journals/follow", { issn: id });
      modal.close();
      if ($("#startTerms")?.value.trim()) {
        // Do not erase an unfinished first-time topic setup or publish its terms.
        db = await api("dashboard");
        return toast("期刊已订阅，点击「保存并同步」一起更新期刊和研究方向");
      }
      await reload();
      if ($("#journalList")) $("#journalList").open = true;
      if (!db.rules.topics.paper.enabled) return toast("期刊已添加，开启「订阅论文」后将同步新文");
      if (db.refreshing) return toast("期刊已订阅，将在下次同步时更新");
      return await act("refresh:" + saved.code);
    } finally {
      el.disabled = false;
      el.innerHTML = original;
    }
  }
  if (personalMode && view === "insights" && a.startsWith("insight")) return insightAction(a, id, el);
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
    if (!item?.image || isPdfUrl(item.image)) return;
    show(
      item.headline || item.title,
      `<div class="lightbox-wrap">
        <img class="lightbox-img" src="${esc(item.image)}" alt="" referrerpolicy="no-referrer">
        <div class="modal-foot between wrap">
          <span class="fine">${esc(item.journal || item.source)} · ${shortDate(itemDate(item))}</span>
          ${ext(item.url, "阅读原文", item)}
        </div>
      </div>`,
      "COVER PREVIEW",
    );
    return;
  }
  if (a === "scrollItem") {
    const target = $("#brief-item-" + id);
    if (personalMode && matchMedia("(max-width: 860px)").matches) {
      const toc = $(".magazine-toc details");
      if (toc) toc.open = false;
    }
    target?.querySelector(".mag-title-btn")?.focus({ preventScroll: true });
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
    await reloadService("searchForm");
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
    await reloadService("llmForm");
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
  if (a === "wxQuick" && personalMode && db.wechat) return openWxFinder();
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
  if (personalMode && a === "translateLibrary") {
    translateLibrary(el).catch((err) => toast(err.message));
    return;
  }
  if (personalMode && a === "translateDaily") {
    // Keep the rest of the reader interactive while the model is working.
    translateDaily(id, el).catch((err) => toast(err.message));
    return;
  }
  if (personalMode && a === "ablesciCheckin") {
    const { today, checked } = db.ablesci;
    db.ablesci = await api("ablesci/checkin", { date: today, checked: !checked });
    page();
    return;
  }
  if (personalMode && a === "ablesciHelp") return ablesciDialog(get(id));
  if (personalMode && (a === "ablesciCopy" || a === "ablesciPublish")) return copyForAblesci(a === "ablesciCopy");
  if (personalMode && a === "ablesciState") {
    db.ablesci = await api("ablesci/request/" + id, { state: extra });
    if (view === "ablesci") page();
    if (modal.open && el.isConnected) ablesciDialog(get(id));
    toast(extra === "remove" ? "已从本地清单移出" : "本地已标记为「" + requestLabels[extra] + "」");
    return;
  }
  if (personalMode && a === "zotero") return zoteroDialog(get(id));
  if (personalMode && a === "projects") return projectDialog();
  if (personalMode && a === "projectEdit") return projectEditor(+id);
  if (personalMode && a === "projectPreset") {
    const [name, , terms] = researchPresets[id];
    const inputs = $("#projectForm").elements;
    const previous = inputs.terms.value.trim();
    if (previous && !researchPresets.some(([, , words]) => previous === words.join("，")) && !confirm("用预设替换当前归类关键词吗？")) return;
    if (!inputs.name.value.trim() || researchPresets.some(([n]) => n === inputs.name.value)) inputs.name.value = name;
    inputs.terms.value = terms.join("，");
    inputs.name.focus();
    return;
  }
  if (personalMode && a === "projectRemove") {
    if (!confirm(`删除「${projectName(+id)}」？将解除该项目的手动归属，并按剩余项目重新归类。文献和阅读标记全部保留。`)) return;
    return saveProject("projects/" + id + "/remove", {}, el, "项目已删除，已重新归类");
  }
  if (personalMode && a === "showAllProjects") {
    projectFilter = "";
    page();
    $("#projectFilter")?.focus();
    return;
  }
  if (personalMode && a === "learning") return learningDialog();
  if (personalMode && a === "readingSettings") {
    show("Obsidian 文献笔记", '<div id="readingTools" class="stack">正在读取本机设置…</div>');
    return initReadingTool(false, id);
  }
  if (personalMode && (a === "readingCheck" || a === "readingRetry")) {
    const ids = id ? [+id] : $$("#page [data-reading-id]").slice(0, 10).map((row) => +row.dataset.readingId);
    if (!ids.length) return toast("当前筛选范围内没有可检查的文献");
    checkReading(ids, el);
    return;
  }
  if (personalMode && a === "readingOpen") {
    const key = readingCache.get(+id)?.zotero?.key;
    if (!key) return toast("请先重新检查收录状态");
    await api("zotero/open/" + encodeURIComponent(key), {});
    return;
  }
  if (personalMode && a === "readingNote") {
    const result = await api("reading/note/" + id, {});
    updateReading(+id, { note: { state: "found", name: result.name } });
    if (modal.open && $("#readingStatus")?.dataset.doc === id) {
      const message = result.state === "created" ? "已保存 " : "笔记已存在，保留原文 ";
      toast(message + result.name + (result.opened ? "" : "，未能自动打开"));
    }
    return;
  }
  if (personalMode && a === "exportNote") {
    const file = await api("reading/export/" + id);
    if (el.isConnected && modal.open) saveText(file.text, file.filename);
    return;
  }
  if (a === "go" && ["home", "log", "library", "group", "admin", "wechat"].includes(id))
    db = await api("dashboard");
  if (a === "go") return go(id);
  if (a === "menu") return drawer(!$(".drawer.open"));
  if (a === "briefTools") return toggleBriefTools(id);
  if (a === "closemenu") return drawer(false);
  if (a === "q") {
    const q = el?.dataset.q || "";
    const input = $("#search");
    if (input) input.value = q;
    searchLibrary(q);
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
  if (a === "restoreList") {
    projectFilter = "";
    return go("library", "dismiss");
  }
  if (a === "readingTab") {
    readingTab = id;
    topic = feedMode = "all";
    limit = 15;
    page();
    $('.reading-tabs [aria-pressed="true"]').focus({ preventScroll: true });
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
    if (!filter) return;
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
  if (["save", "want", "read", "dismiss", "restore", "rating"].includes(a) && isPaper(get(id)))
    return markPaper(get(id), a, el, Number(extra));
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
    if (personalMode) el.querySelector("span").textContent = fontSizeLabel();
    else draw();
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
    if (r.previewIds) {
      const rows = r.previewIds.map(get).filter(Boolean);
      show("智能重筛结果", `<p class="sub">本次重筛仅供查看。已归档晨报和推送记录保持不变。</p>
        <div class="stack">${rows.map(o => btn("detail:" + o.id, o.title, "arrow", "text-link")).join("") || "暂无符合条件的文献"}</div>`);
      return;
    }
    toast(`精筛完成：入选 ${r.count} 篇` + (r.rejectedCount ? `，附 ${r.rejectedCount} 条取舍说明` : ""));
    return;
  }
  if (personalMode && a === "preset") {
    const paper = draft.topics.paper;
    const seen = new Set(paper.any.map((t) => t.toLowerCase()));
    const additions = researchPresets[id][1].filter((t) => !seen.has(t.toLowerCase()));
    if (paper.any.length + additions.length > 80) return toast("每组最多 80 个关注词，请先精简现有词条");
    paper.any.push(...additions);
    $("#paperTerms").value = paper.any.join("，");
    toast(additions.length ? `已添加 ${additions.length} 个关注词，请保存设置` : "这组关注词已在列表中");
    return;
  }
  if (a === "source") {
    const v = db.sources.find((x) => x.code === id),
      q = draft.topics[v.topic];
    q.sources = q.sources.includes(v.name)
      ? q.sources.filter((n) => n !== v.name)
      : [...q.sources, v.name];
    $(`[data-rule="${v.topic}.sources"]`).value = q.sources.join("，");
    showSourcePicks(v.topic);
    if (personalMode && v.topic === "paper") $("#paperFilters summary small").textContent = paperSummary(q);
    return;
  }
  if (a === "simulate" || a === "saveRules") {
    if (personalMode) {
      const invalid = $(".subscriptions [data-rule]:invalid");
      if (invalid) {
        const section = invalid.closest("details");
        if (section) section.open = true;
        if (invalid.closest("[hidden]")) return toast("请打开 AI 新闻并将每期上限设为 1 到 30。");
        invalid.reportValidity();
        return;
      }
    }
    const r = await api("rules?group=" + team + "&preview=" + (a === "simulate"), draft);
    if (a === "simulate") {
      show(
        `匹配预览 · ${r.items.length} 条`,
        `<p class="sub">仅预览本次修改，尚未保存。</p><div class="compact-list">${r.items
          .map(
            (x) => isDailyPost(get(x.id)) ? dailyPost({ ...get(x.id), ...x }) :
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
    if (db.refreshing) return toast("来源同步中，请稍候");
    await api("admin/refresh" + (id ? "?code=" + id : ""), {});
    db.refreshing = true;
    if (!personalMode || view !== "prefs") page();
    toast("已开始同步公开来源");
    if (personalMode) return followRefresh();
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

document.addEventListener("focusin", (e) => {
  if (personalMode && !e.target.closest(".brief-tools")) closeBriefTools();
});

document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-act]");
  if (personalMode && b?.closest(".brief-popup")) closeBriefTools(true);
  else if (personalMode && !e.target.closest(".brief-tools")) closeBriefTools();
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
  if (personalMode && q.closest(".personal-services form")) q.form.dataset.edited = "true";
  if (q.id === "wxQuery") {
    $("#wxFeed").innerHTML = wxChoices(q.value);
    if ($("#wxFeed").options.length > 1)
      $("#wxFeed").insertAdjacentHTML("afterbegin", '<option value="" selected>请选择公众号</option>');
    updateFeedHint();
    return;
  }
  if (q.id === "wxFeed") updateFeedHint();
  if (q.id === "search") {
    if (personalMode && db.wechat && e.inputType === "insertFromPaste" && wxArticleLink(q.value)) {
      const link = q.value;
      q.value = term;
      openWxFinder(link);
      return;
    }
    searchLibrary(q.value);
  }
  if (personalMode && q.matches("#startTerms, #startExpand, #startTopics input[name=source]")) $("#startPreview").replaceChildren();
  if (personalMode && q.matches("#queryTerms, #paperTerms, #queryMode")) $("#queryResult")?.replaceChildren();
  if (personalMode && q.id === "queryTerms") {
    draft.query_terms = [...new Set(splitTerms(q.value))];
    $("#searchNotice").textContent = queryNotice(draft);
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
    if (a === "search_mode") {
      $("#queryLabel").hidden = q.value === "default";
      $("#searchNotice").textContent = queryNotice(draft);
      $("#searchOptions summary small").textContent = q.selectedOptions[0].text;
    }
    if (b === "sources") showSourcePicks(a);
    if (personalMode && a === "paper") $("#paperFilters summary small").textContent = paperSummary(draft.topics.paper);
  }
});

document.addEventListener("change", async (e) => {
  const q = e.target,
    key = q.dataset.toggle;
  if (personalMode && q.id === "autoGuides") return setAutoGuides(q);
  if (personalMode && q.hasAttribute("data-recommendation")) {
    if (busy) {
      q.checked = !q.checked;
      return;
    }
    busy = true;
    try {
      await saveProject("recommendations", { semantic: $("#semantic").checked, explore: $("#explore").checked }, q, "推荐方式已保存");
    } catch (err) {
      q.checked = !q.checked;
      toast(err.message);
    } finally {
      busy = false;
    }
    return;
  }
  if (personalMode && q.id === "paperProject") {
    const doc = +q.dataset.doc;
    const before = get(doc);
    const original = before.projectManual ? String(before.projectId) : "";
    if (busy) {
      q.value = original;
      return;
    }
    busy = true;
    q.disabled = true;
    try {
      await api("reading/project/" + doc, { project: q.value === "" ? null : +q.value });
      try {
        await reload();
      } catch (err) {
        modal.close();
        throw Error("归属已保存，请刷新后查看新的分组。" + err.message);
      }
      // Refresh only the changed fields. Keep the current PDF picker and any OA results.
      if (modal.open && q.isConnected) {
        const o = get(doc);
        const open = $(".recommendation-reasons")?.open;
        $("#paperRecommendation").innerHTML = projectAssignment(o) + relevance(o);
        if (open && $(".recommendation-reasons")) $(".recommendation-reasons").open = true;
        $("#paperProject")?.focus({ preventScroll: true });
        toast("已归入「" + projectName(o.projectId) + "」");
      }
    } catch (err) {
      q.value = original;
      toast(err.message);
    } finally {
      q.disabled = false;
      busy = false;
    }
    return;
  }
  if (q.id === "projectFilter") {
    projectFilter = q.value;
    limit = 15;
    topic = feedMode = "all";
    insights.list = null;
    invalidateInsights();
    page();
    $("#projectFilter").focus({ preventScroll: true });
    return;
  }
  if (q.id === "insightMetric") {
    insights.metric = q.value;
    page();
    $("#insightMetric").focus({ preventScroll: true });
    return;
  }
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
      if ($("#journalList")) $("#journalList").open = true;
    } catch (err) {
      q.checked = !q.checked;
      toast(err.message);
    }
    return;
  }
  const [a, b] = key.split(".");
  if (b) draft.topics[a][b] = q.checked;
  else draft[a] = q.checked;
  if (a === "track_citations" || a === "find_similar") {
    $(".tracking-options summary small").textContent =
      [draft.track_citations && "引文追踪", draft.find_similar && "相似论文"].filter(Boolean).join(" · ") || "仅手动";
  }
  if (b === "enabled") {
    if (!personalMode) return page();
    $("#" + a + "Fields").hidden = !q.checked;
    if (a === "paper") {
      $("#paperKeywords").hidden = !q.checked;
      $("#paperFilters").hidden = !q.checked;
      $("#paperClues").hidden = !q.checked;
    }
  }
  if (personalMode) {
    if (a === "smart_curate") $("#modelFilters summary small").textContent = q.checked ? "已开启" : "可选";
    $("#otherSubscriptions summary small").textContent = otherSummary(draft);
    $("#paperFilters summary small").textContent = paperSummary(draft.topics.paper);
  }
});

const splitTerms = (text) => text.split(/[,，;；\n]/).map((v) => v.trim()).filter(Boolean);

async function reloadService(otherId) {
  const other = personalMode && document.getElementById(otherId);
  await reload();
  if (other?.dataset?.edited && view === "models") document.getElementById(otherId)?.replaceWith(other);
}

document.addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target,
    data = Object.fromEntries(new FormData(form));
  if (busy) return;
  busy = true;
  try {
    if (personalMode && form.id === "startTopics") {
      const words = [...new Set(splitTerms(data.terms))];
      const maxWords = data.expand ? 80 : 18;
      if (!words.length || words.length > maxWords || words.some((t) => t.length > 80))
        return toast(`请输入 1 到 ${maxWords} 个关注词，每词最多 80 字`);
      const providers = new FormData(form).getAll("source");
      if (!providers.length) return toast("请选择至少一个检索来源，或直接按期刊订阅");
      const prefs = structuredClone(db.rules);
      prefs.topics.paper.any = words;
      prefs.search_mode = data.expand ? "bilingual" : "literal";
      if (view === "setup") {
        if (!confirm("保存这些关注词并启用选中的检索来源？公开检索词会提交给所选平台，其他订阅和阅读记录会保留。")) return;
        prefs.topics.paper.enabled = true;
      } else delete prefs.query_terms;
      if (providers.includes("arxiv")) prefs.topics.paper.preprints = true;
      await api("rules", { ...prefs, search_sources: providers });
      if (view === "setup") view = "home";
      await reload();
      return await act("refresh");
    }
    if (personalMode && form.id === "githubConfig") {
      const repos = [...new Set(splitTerms(data.repos))];
      if (repos.length > 8) return toast("最多关注 8 个公开仓库");
      const message = $("#githubStatus");
      message.textContent = "正在保存…";
      try {
        db.github = await api("github", {
          weekly: !!data.weekly, introductions: !!data.introductions, mobile: !!data.mobile, mode: data.mode, repos,
        });
        message.textContent = "已保存，正在同步公开项目…";
        if (repos.length || data.weekly) db.github = await api("github/refresh", {});
        if (view === "github") page();
        if (form.isConnected) modal.close();
        toast(db.github.error || "GitHub 订阅已保存");
      } catch (err) {
        message.textContent = err.message;
      }
      return;
    }
    if (personalMode && form.id === "journalQuery") {
      const area = $("#journalResults");
      area.textContent = "正在查询 Crossref 期刊目录…";
      try {
        const result = await api("journals/search", { query: data.query.trim() });
        area.innerHTML = journalResults(result.items);
      } catch (err) {
        area.textContent = err.message;
      }
      return;
    }
    if (personalMode && form.id === "projectForm") {
      const terms = data.terms.split(/[,，;；\n]/).map((t) => t.trim()).filter(Boolean);
      if (!data.name.trim()) return toast("请填写项目名称");
      if (terms.length > 24 || terms.some((t) => t.length > 60)) return toast("每个项目最多 24 个关键词，每个词不超过 60 字");
      await saveProject("projects", { id: +form.dataset.id, name: data.name.trim(), terms }, form, "项目已保存");
      return;
    }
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
            enabled: personalMode ? checked : keyVal ? true : checked,
          };
        }
        await api("search/config", {
          engines,
          queries,
          days: +(data.days || 3),
          enabled: form.querySelector('input[name="enabled"]')?.checked ?? !personalMode,
        });
        await reloadService("llmForm");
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
          autoDaily: form.querySelector('input[name="autoDaily"]')?.checked ?? !personalMode,
        });
        await reloadService("searchForm");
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
  if (personalMode && !modal.open) {
    const panel = $(".brief-popup:not([hidden])");
    if (e.key === "Escape" && (panel || dateMenuOpen)) {
      e.preventDefault();
      if (panel) closeBriefTools(true);
      else {
        dateMenuOpen = false;
        page();
        $(".date-trigger")?.focus({ preventScroll: true });
      }
      return;
    }
    if (e.target.closest(".brief-tools") && ["ArrowDown", "ArrowUp", "Home", "End"].includes(e.key)) {
      e.preventDefault();
      const reverse = e.key === "ArrowUp" || e.key === "End";
      if (!panel) return toggleBriefTools(e.target.dataset.act.split(":")[1], reverse);
      const items = Array.from(panel.querySelectorAll("button:enabled"));
      const i = items.indexOf(e.target);
      const next = e.key === "Home" ? 0 : e.key === "End" ? items.length - 1 :
        (i + (reverse ? -1 : 1) + items.length) % items.length;
      items[next]?.focus();
      return;
    }
  }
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
  if (personalMode) {
    if (!busy && !dateMenuOpen && !$(".brief-popup:not([hidden])") && ["home", "library"].includes(view))
      readingKey(e, modal);
    return;
  }
  if (
    !modal.open &&
    !typing &&
    !e.ctrlKey &&
    !e.metaKey &&
    !e.altKey &&
    (e.key === "j" || e.key === "k")
  ) {
    const items = $$(".lead-title-btn, .entry-title-btn, .mag-title-btn");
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

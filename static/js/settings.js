import { btn, esc, heading, icon } from "./ui.js";

const sections = [
  ["prefs", "论文订阅", "paper"],
  ["admin", "期刊与来源", "world"],
  ["wechat", "公众号", "wechat"],
  ["push", "微信推送", "mobile"],
  ["tools", "文献工具", "library"],
  ["models", "模型与搜索", "ai"],
  ["backups", "备份与恢复", "backup"],
  ["management", "数据管理", "prefs"],
  ["updates", "检查更新", "sync"],
];

export const isSetting = (name) => sections.some(([key]) => key === name);

export function settingsFrame(view, db) {
  const tabs = sections
    .filter(([key]) => (!db.trial || key === "prefs") && (key !== "admin" || db.user.admin) && (key !== "wechat" || db.wechat))
    .map(([key, name, glyph]) => `<button type="button" data-act="go:${key}"
      ${view === key ? 'aria-current="page"' : ""}>${icon(glyph)}<span>${name}</span></button>`);
  return `<div class="settings-frame">
    <nav class="settings-nav" aria-label="设置分类">
      <strong>设置</strong>${tabs.join("")}
    </nav>
    <div class="settings-body"></div>
  </div>`;
}

const loading = '<div class="sheet" id="readingTools"><span role="status">正在读取本机设置…</span></div>';

export function pushPage(rules) {
  const schedule = rules.daily ? `晨报每天 ${esc(rules.time)} 生成（北京时间）` : "每日晨报已关闭";
  return `<section class="settings stack">
    ${heading("微信推送", schedule, btn("go:prefs", "调整晨报时间", "prefs", "text-link"))}
    ${loading}
  </section>`;
}

export function toolsPage(db, fontSize) {
  const row = (name, detail, action, label) => `<div class="tool-row between wrap">
    <div><h3>${name}</h3><p class="fine">${detail}</p></div>
    ${btn(action, label, "", "btn ghost compact-btn")}
  </div>`;
  return `<section class="settings stack">
    ${heading("文献工具", "管理文献、整理笔记和调整阅读字号。")}
    <div class="sheet">
      ${row("Zotero 学习", "从本机文献库学习阅读偏好。", "learning", "设置学习范围")}
      ${db.modules.ris ? row("导入 RIS", "把数据库导出的题录加入文献库。", "ris", "选择文件") : ""}
      ${row("科研通", "查看文献求助记录，前往官网签到。", "go:ablesci", "打开科研通")}
      ${row("阅读字号", "点击切换标准、大号和特大字号。", "cycleFontSize", fontSize)}
    </div>
    ${loading}
  </section>`;
}

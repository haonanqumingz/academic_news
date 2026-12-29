import { esc, icon, tag } from "./ui.js";

export const wxNameKey = (v) =>
  v.normalize("NFKC").toLowerCase().replace(/[\s\u200b-\u200f\-_.·]+/gu, "")
    .replace(/([a-z0-9])[与和&](?=[a-z0-9])/g, "$1&");

// Subject aliases expand an explicit query only, never a shared article or a subscription.
const deviceSources = ["半导体先进技术与仿真", "Tom聊芯片智造", "功率半导体生态圈", "行家说三代半",
  "学晶圆", "Jeff的芯片世界", "半导体行业观察", "半导体芯闻", "圣邦微电子", "新思科技Synopsys"];
const powerSources = ["功率半导体生态圈", "行家说三代半", "碳化硅MOS与SiC模块技术漫谈",
  "SiC产学研", "碳化硅技术", "碳化硅内参"];

function topicSources(query) {
  if (/^(芯片器件|芯片|半导体器件|半导体|微电子|集成电路|器件)$/.test(query)) return deviceSources;
  if (/^(sic|碳化硅|功率器件|功率半导体|mosfet|第三代半导体|三代半|宽禁带)$/.test(query)) return powerSources;
  if (/^(氮化镓|gan)$/.test(query)) return ["行家说三代半", "功率半导体生态圈", "晏小北"];
  if (/^(芯片工艺|半导体工艺|晶圆制造|光刻|薄膜工艺)$/.test(query))
    return ["Tom聊芯片智造", "学晶圆", "微纳米工坊", "半导体工程师潇威", "苏州实验室的半导体之窗"];
  if (/^(封装|先进封装|芯片封装|键合)$/.test(query))
    return ["半导体封装", "锐芯闻", "资深半导体人", "Tom聊芯片智造", "半导体先进技术与仿真"];
  return [];
}

const sameChannel = (a, b) => a.toLowerCase().replace(/\s/g, "") === b.toLowerCase().replace(/\s/g, "");

export function wxMatches(query, data, personalMode, byTopic = true) {
  const q = wxNameKey(query);
  const group = personalMode && byTopic ? topicSources(q) : [];
  const matches = (key, name) => wxNameKey(name).includes(q) || group.includes(name) ||
    (group === deviceSources && (key.startsWith("chip-") || key === "jos-index")) ||
    (!key.startsWith("chip-") && wxNameKey(key).includes(q));
  const entries = Object.entries(data.catalog).filter(([key, name]) => matches(key, name));
  if (!personalMode) return entries;
  for (const [key, { name }] of Object.entries(data.builtins || {})) {
    if (wxNameKey(name).includes(q) && !entries.some(([feed]) => feed === key)) entries.push([key, name]);
  }
  for (const { feed, name } of data.subscriptions) {
    if (!data.catalog[feed] && matches(feed, name)) {
      const i = entries.findIndex(([, title]) => sameChannel(title, name));
      if (i < 0) entries.push([feed, name]);
      else entries[i] = [feed, name];
    }
  }
  const rank = (name) => wxNameKey(name) === q ? -1 : group.includes(name) ? group.indexOf(name) : group.length;
  return entries.sort((a, b) => rank(a[1]) - rank(b[1]));
}

export const wxArticleLink = (text) =>
  text.split("://").length === 2 && /https?:\/\/mp\.weixin\.qq\.com\/s(?:\/[\w-]+|\?[^\s]+)/i.test(text);

function wxRssOffer(url) {
  if (/^https?:\/\/mp\.weixin\.qq\.com(?:\/|$)/i.test(url))
    return '<p class="sub">请粘贴完整的微信文章链接，或该公众号的公开 RSS/Atom 地址。</p>';
  // Only a local format check. The server validates the host and its resolved addresses.
  const host = /^https:\/\/([a-z0-9.-]+\.[a-z]{2,63})(?::443)?(?:\/[\w./~-]*)?$/i.exec(url)?.[1];
  if (!host || /\.(?:local|localhost|internal|lan|home\.arpa)$/i.test(host) || url.length > 2048)
    return '<p class="sub">请使用单个公众号的公开 HTTPS 订阅地址，不含登录信息、密钥或查询参数。</p>';
  return `<div class="wx-result between wrap">
    <div><strong>${esc(host)}</strong><p class="fine">仅支持单个公众号的公开 RSS 或 Atom 源。点击订阅后读取。</p></div>
    <button type="button" class="btn primary" data-wx-rss>订阅此 RSS</button>
  </div>`;
}

const methods = {
  name: {
    title: "搜名称", icon: "search", placeholder: "输入公众号名称、简称或主题",
    hint: "找不到时自动联网更新公开目录。名称只在本机匹配。",
  },
  article: {
    title: "推文链接", icon: "link", placeholder: "粘贴 mp.weixin.qq.com 文章链接",
    hint: "在微信文章右上角选择「复制链接」。识别后请核对账号，没有更新源时可只收藏这篇。",
  },
  rss: {
    title: "RSS / Atom", icon: "rss", placeholder: "https://…",
    hint: "无需收录在目录中。请粘贴单个公众号的公开 HTTPS 订阅地址。",
  },
};

export function wxFinder() {
  return `<div class="wx-finder">
    <div class="wx-methods" role="group" aria-label="添加方式">
      ${Object.entries(methods).map(([key, m]) =>
        `<button type="button" data-wx-mode="${key}" aria-pressed="false">${icon(m.icon)}${m.title}</button>`
      ).join("")}
    </div>
    <div class="wx-input">
      <span class="wx-glyph"></span>
      <input type="search" class="wx-query" aria-describedby="wxHint" autocomplete="off" spellcheck="false" maxlength="4096">
    </div>
    <p class="wx-hint" id="wxHint"></p>
    <div class="wx-notice" role="status"></div>
    <div class="wx-matches" aria-live="polite"></div>
    <div class="wx-article"></div>
    <details class="wx-tips" hidden>
      <summary>在哪里找 RSS 地址？</summary>
      <p>先用「搜名称」自动查找。也可在公众号官网或 <a href="https://wechat2rss.xlab.app/list/all" target="_blank" rel="noopener noreferrer">Wechat2RSS 公开列表 ↗</a> 复制单个账号的 RSS 链接。地址须免登录，不含密钥或查询参数。</p>
      <p>只有微信文章链接时，选「推文链接」尝试识别公众号。若没有可用的更新源，仍可收藏单篇。</p>
    </details>
    <div class="wx-directory">
      <span class="wx-count"></span>
      <button type="button" class="text-link" data-wx-refresh>更新目录</button>
    </div>
  </div>`;
}

export const wxProvider = (feed, data) => data.providers?.[feed] ||
  (feed.startsWith("wr-") ? "微信读书" : feed.endsWith("-index") ? "公开索引 · 部分收录" : feed.startsWith("rss-") ? "RSS" :
    feed.endsWith(".xml") ? "Wechat-Scholar" : "");

function wxResult([feed, name], data) {
  const builtin = data.builtins?.[feed];
  const provider = wxProvider(feed, data);
  const followed = data.subscriptions.some((row) => row.feed === feed || sameChannel(row.name, name));
  const state = builtin ? (builtin.active ? "已内置" : "内置未启用") : followed ? "已订阅" : "";
  return `<div class="wx-result between">
    <div class="wx-candidate"><strong>${esc(name)}</strong>${provider ? tag(provider) : ""}</div>
    ${state ? tag(state, builtin && !builtin.active ? "" : "ok") :
      `<button type="button" class="btn" data-wx-follow="${esc(feed)}" aria-label="订阅${esc(name)}">订阅</button>`}
  </div>`;
}

export function mountWxFinder(panel, initial, { wechat, api, reload, toast }) {
  const field = panel.querySelector(".wx-query");
  const notice = panel.querySelector(".wx-notice");
  const results = panel.querySelector(".wx-matches");
  const article = panel.querySelector(".wx-article");
  const refresh = panel.querySelector("[data-wx-refresh]");
  let request = 0, delay, resolved, subscribedRss, maxRows = 6, saving = false;

  let mode = "name", lookup = "idle", directoryIssue = "";
  const drafts = { name: "", article: "", rss: "" };
  const methodButtons = panel.querySelectorAll("[data-wx-mode]");

  function selectMode(next) {
    mode = next;
    const method = methods[mode];
    methodButtons.forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.wxMode === mode)));
    field.setAttribute("aria-label", method.title);
    field.placeholder = method.placeholder;
    field.inputMode = mode === "name" ? "search" : "url";
    panel.querySelector(".wx-glyph").innerHTML = icon(method.icon);
    panel.querySelector(".wx-hint").textContent = method.hint;
    panel.querySelector(".wx-directory").hidden = mode !== "name";
    panel.querySelector(".wx-tips").hidden = mode !== "rss";
  }

  function changeMethod(next, value = drafts[next]) {
    selectMode(next);
    field.value = value;
    search();
    field.focus();
  }

  function options(text, allowArticle) {
    return `<div class="wx-missing"><p>${esc(text)}</p><div class="row wrap">
      ${allowArticle ? '<button type="button" class="text-link" data-wx-switch="article">粘贴推文识别</button>'
        : '<button type="button" class="text-link" data-wx-switch="name">按名称搜索</button>'}
      <button type="button" class="text-link" data-wx-switch="rss">用 RSS 订阅</button>
    </div></div>`;
  }

  async function updateDirectory(automatic) {
    if (!panel.isConnected || lookup === "loading") return;
    lookup = "loading";
    directoryIssue = "";
    refresh.disabled = true;
    refresh.textContent = "正在更新…";
    if (mode === "name") showResults();
    try {
      const { catalog, providers, failed } = await api(automatic ? "wechat/catalog?auto=true" : "wechat/catalog", {});
      if (!panel.isConnected) return;
      Object.assign(wechat(), { catalog, providers });
      if (failed.length) directoryIssue = `${failed.join("、")} 暂时不可用，已保留原目录。`;
      if (!automatic && mode === "name") toast(directoryIssue || "目录已更新");
    } catch (err) {
      directoryIssue = "目录更新失败，已保留本机结果。可稍后点「更新目录」重试。";
      if (!automatic && panel.isConnected && mode === "name") toast(err.message);
    } finally {
      lookup = "checked";
      refresh.disabled = false;
      refresh.textContent = "更新目录";
      if (panel.isConnected && mode === "name" && !saving) showResults();
    }
  }

  function showResults() {
    const feedData = wechat();
    const catalog = feedData.catalog;
    const count = Object.keys(catalog).length;
    panel.querySelector(".wx-count").textContent = count
      ? `公开目录 · ${count} 个来源` : "首次使用，请更新公开目录";
    const query = field.value.trim();
    if (!query || (mode === "name" && !wxNameKey(query))) {
      results.replaceChildren();
      return;
    }
    if (mode === "rss") {
      results.innerHTML = subscribedRss
        ? wxResult([subscribedRss.feed, subscribedRss.name], feedData) : wxRssOffer(query);
      return;
    }
    const fromArticle = mode === "article";
    if (fromArticle && !resolved) {
      results.replaceChildren();
      return;
    }
    const name = fromArticle ? resolved.name : query;
    const rows = resolved?.feed
      ? [[resolved.feed, name || catalog[resolved.feed]]]
      : name ? wxMatches(name, feedData, true, !fromArticle) : [];
    const more = rows.length > maxRows
      ? `<button type="button" class="text-link" data-wx-more>显示更多 · 剩余 ${rows.length - maxRows} 个</button>` : "";
    let hint = "";
    if (rows.some(([key]) => key.startsWith("chip-"))) {
      hint = '<p class="wx-hint">芯知精选只收录部分微信原文，更新可能滞后。订阅后可查看最新一篇的发布日期。</p>';
    }
    if (fromArticle && !resolved.feed) {
      hint = options(name ? `未找到「${name}」的唯一订阅源。可核对候选账号，或仅收藏文章。`
        : "未能识别公众号，可换一篇推文或仅收藏文章。", false);
    } else if (!rows.length) {
      if (lookup !== "checked") {
        results.innerHTML = '<div class="wx-missing">正在查找更多公开来源…</div>';
        if (lookup === "idle") delay = setTimeout(() => updateDirectory(true), 500);
        return;
      }
      hint = options(directoryIssue
        ? `${directoryIssue} 当前目录未匹配到该名称。`
        : "暂未找到这个号的公开订阅源。试试简称，或在「设置 → 公众号」从微信读书书架导入。", true);
    }
    results.innerHTML = hint + rows.slice(0, maxRows).map((row) => wxResult(row, feedData)).join("") + more;
  }

  function showBookmark() {
    article.innerHTML = resolved.saved ? `<p class="sub">${esc(resolved.title)} ${tag("这篇文章已收藏", "ok")}</p>` :
      `<div class="wx-bookmark row wrap">
        <input aria-label="文章标题（选填）" placeholder="文章标题（选填）" maxlength="700" value="${esc(resolved.title || "")}"${resolved.doc ? " readonly" : ""}>
        <button type="button" class="btn ghost" data-wx-bookmark>收藏这篇</button>
      </div>`;
  }

  function search() {
    clearTimeout(delay);
    const current = ++request;
    const link = field.value.trim();
    if (wxArticleLink(link) || /^https?:\/\/mp\.weixin\.qq\.com\//i.test(link)) selectMode("article");
    else if (/^https?:\/\/[^/]+\//i.test(link)) selectMode("rss");
    drafts[mode] = field.value;
    resolved = null;
    subscribedRss = null;
    maxRows = 6;
    results.scrollTop = 0;
    article.replaceChildren();
    notice.textContent = "";
    showResults();
    if (mode !== "article" || !link) return;
    if (!wxArticleLink(link)) {
      notice.textContent = "请粘贴完整的微信文章链接。";
      return;
    }
    notice.textContent = "正在识别微信文章…";
    delay = setTimeout(async () => {
      if (!panel.isConnected) return;
      try {
        const info = await api("wechat/resolve", { link });
        if (current !== request || !panel.isConnected) return;
        resolved = info;
        notice.textContent = "";
        showResults();
        showBookmark();
      } catch (err) {
        if (current === request && panel.isConnected) {
          notice.textContent = err.message;
          results.innerHTML = options("也可以换一种方式添加。", false);
        }
      }
    }, 250);
  }

  // A native search input otherwise consumes the first Escape to clear the URL.
  field.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !e.isComposing) {
      e.preventDefault();
      panel.closest("dialog").close();
    }
  });
  field.addEventListener("input", (e) => {
    if (e.isComposing) clearTimeout(delay);
    else search();
  });
  field.addEventListener("compositionend", search);
  panel.addEventListener("click", async (e) => {
    const button = e.target.closest("button");
    if (!button || button.disabled || saving) return;
    if (button.dataset.wxMode) {
      if (button.dataset.wxMode === mode) field.focus();
      else changeMethod(button.dataset.wxMode);
      return;
    }
    if (button.dataset.wxSwitch) {
      const next = button.dataset.wxSwitch;
      changeMethod(next, next === "name" && resolved?.name ? resolved.name : "");
      return;
    }
    if (button.hasAttribute("data-wx-more")) {
      maxRows += 12;
      showResults();
      return;
    }
    if (button === refresh) {
      clearTimeout(delay);
      await updateDirectory(false);
      return;
    }

    const feed = button.dataset.wxFollow;
    const rss = button.hasAttribute("data-wx-rss");
    if (!feed && !rss && !button.hasAttribute("data-wx-bookmark")) return;
    saving = true;
    methodButtons.forEach((method) => method.disabled = true);
    notice.textContent = "";
    const label = button.textContent;
    button.disabled = true;
    field.readOnly = true;
    button.textContent = feed || rss ? "订阅中…" : "收藏中…";
    try {
      let message;
      if (feed || rss) {
        const r = rss
          ? await api("wechat/rss", { url: field.value.trim() })
          : await api("wechat/follow", { feed, topic: "paper" });
        if (rss) subscribedRss = r;
        message = r.error ? "已订阅，同步失败 · " + r.error
          : `已订阅，已同步 ${r.count} 篇${r.matched == null ? "" : "，符合兴趣 " + r.matched + " 篇"}`;
        if (r.latestDate) message += "。最近收录的文章发表于 " + r.latestDate;
      } else {
        const title = article.querySelector("input").value.trim();
        await api("wechat/bookmark", { link: resolved.url, title });
        if (!resolved.doc) resolved.title = title;
        resolved.saved = true;
        showBookmark();
        message = "已加入文献库的「收藏」";
      }
      try {
        await reload();
        if (panel.isConnected) showResults();
      } catch {
        message += "。未能刷新列表，请稍后刷新";
      }
      if (panel.isConnected) notice.textContent = message;
      else toast(message);
    } catch (err) {
      notice.textContent = err.message;
    } finally {
      button.disabled = false;
      saving = false;
      methodButtons.forEach((method) => method.disabled = false);
      field.readOnly = false;
      button.textContent = label;
    }
  });
  changeMethod(initial ? "article" : "name", initial);
}

export function wechatHelp() {
  return `<details class="subscription-how"><summary>如何添加自己关心的公众号？</summary>
    <ol>
      <li>点「添加公众号」选择「搜名称」，输入名称、简称或主题（如「芯片器件」「功率器件」）。没有匹配时自动更新多个公开目录，名称留在本机。核对账号和来源后点「订阅」。</li>
      <li>找不到时，选「推文链接」粘贴一篇公开文章，核对识别出的账号。只收藏单篇不会跟踪后续文章。</li>
      <li>也可先在手机微信读书里把公众号加入书架。回到本页，在「微信读书」中扫码登录，点「从书架导入」，找到名称后点「订阅」。登录失效时请重新扫码。</li>
      <li>目录外可以选「RSS / Atom」，粘贴该号公开的 HTTPS 订阅地址，点「订阅此 RSS」。</li>
      <li>回到「我的订阅」核对名称，点名称看已同步的文章。「符合兴趣」只显示命中论文关注词的推文，公开索引可能只收录部分文章。</li>
      <li>要加入晨报，在「设置 → 论文订阅」开启「公众号精选」。要在微信收到自订来源，还需在「微信推送」里开启相应选项。</li>
    </ol></details>`;
}

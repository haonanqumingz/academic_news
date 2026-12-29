import { esc, btn, tag } from "./ui.js";

function readingToolsForm(notes, returnId, push, db) {
  const vaults = notes.vaults?.length ? notes.vaults : notes.suggestedFolder ? [notes.suggestedFolder] : [];
  if (!push) return `<section class="reading-tool">
    <h3>Obsidian 文献笔记</h3>
    <p class="fine">选仓库根目录会使用其下的「研讯文献」，首次存笔记时创建。也可选已有专用目录。仅在该目录检查 Markdown 笔记，已有笔记保留原文。</p>
    ${vaults.length ? `<label class="vault-choice">已登记的仓库
      <select id="notesVault"><option value="">选择仓库，填入下方路径</option>
        ${vaults.map((path) => `<option value="${esc(path)}">${esc(path)}</option>`).join("")}
      </select></label>` : ""}
    <div class="path-picker">
      <input id="notesFolder" value="${esc(notes.folder)}" aria-label="笔记目录" autocomplete="off" placeholder="粘贴绝对路径，留空保存可关闭">
      ${btn("readingPick", "选择目录", "", "btn ghost")}
    </div>
    <div class="row wrap">${btn("readingFolderSave", "保存目录", "", "btn primary")}
      <span class="fine" id="notesFeedback" role="status">${notes.configured ? "当前目录　" + esc(notes.folder) : "未启用 · 保存后生效"}</span>
    </div>
  </section>
  ${returnId ? `<div class="modal-foot">${btn("detail:" + Number(returnId), "返回文献详情", "", "text-link")}</div>` : ""}`;
  return `<section class="reading-tool">
    <div class="between wrap"><h3>Server酱 Turbo</h3><span id="mobileState"></span></div>
    <p class="fine">在 Server酱 Turbo 绑定微信后填入 SendKey，安卓和 iPhone 均可接收。密钥仅在本机受保护保存。</p>
    <input id="mobileKey" type="password" aria-label="Server酱 SendKey" autocomplete="off" spellcheck="false">
    <label>晨报内容
      <select id="mobileFormat" aria-describedby="mobileFormatHint">
        <option value="links">原题与链接</option>
        <option value="digest">本地导读</option>
        <option value="deepseek">中文科研导读（DeepSeek 账号）</option>
        <option value="review">中文导读（已配置的模型 API）</option>
      </select>
    </label>
    <p class="fine" id="mobileFormatHint" aria-live="polite"></p>
    <label class="check-row"><input id="mobileEnabled" type="checkbox"><span>微信自动推送晨报和已订阅的 GitHub 周报</span></label>
    <label class="check-row"><input id="mobileWechatPosts" type="checkbox" aria-describedby="mobileWechatHint"><span>随微信晨报附上公众号精选</span></label>
    <label class="check-row wechat-subscriptions"><input id="mobileWechatSubscriptions" type="checkbox" aria-describedby="mobileWechatHint mobileWechatPrivacy" disabled><span>包含我订阅的公众号</span></label>
    <p class="fine" id="mobileWechatHint">需在「论文订阅」中开启「公众号精选」。只选近 7 天符合兴趣的公开推文，每天最多 2 篇。${db.modules.topic_search ? "新用户请同时勾选「包含我订阅的公众号」。" : ""}</p>
    <p class="fine" id="mobileWechatPrivacy">默认随论文发送公众号名、标题、日期和原文链接，不发送 RSS 地址或个人收藏摘录。取消订阅后不再入选。</p>
    <label class="check-row wechat-subscriptions"><input id="mobileWechatGuides" type="checkbox" aria-describedby="mobileGuideHint mobileGuidePrivacy" disabled><span>推文中文导读</span></label>
    <p class="fine" id="mobileGuideHint">需选择「中文科研导读（DeepSeek 账号）」并开启微信自动推送和公众号精选。</p>
    <p class="fine wechat-subscriptions" id="mobileGuidePrivacy">每天最多 2 篇。仅将入选推文的公开标题、必要的公开正文节选和匹配的研究方向发送给 DeepSeek，按量消耗账号额度。微信会附上主要内容、可核对的关键结果和科研建议。本机只缓存导读和选中的结果句，不保存完整正文。无法核实来源、访问受限或生成失败时保留标题和原文链接。</p>
    <p class="fine">请保持研讯运行。连接失败且尚未提交时自动重试，也可手动推送。已提交或结果未知时当天不再重发。测试消息仅验证微信通道。</p>
    <div class="row wrap">
      ${btn("mobileSave", "保存推送设置", "", "btn primary")}
      ${btn("mobileTest", "发送测试消息", "", "btn ghost")}
      ${btn("mobileToday", "推送今日", "", "btn ghost")}
      ${btn("mobileClear", "清除密钥", "", "text-link")}
    </div>
    <p class="fine" id="mobileLast"></p>
    <p class="fine" id="mobileModel"></p>
    <p class="fine" id="mobileFeedback" role="status"></p>
  </section>`;
}

export function mountReadingTool(panel, { push, returnId, db, api, onFolderChange }) {
  const $ = (selector) => panel.querySelector(selector);
  const active = () => panel.isConnected && (!returnId || panel.closest("dialog")?.open);
  const formatHints = {
    links: "论文仅展示原题和原文链接。",
    digest: "前 2 篇优先展示，其余列入速览。本机整理作者、期刊、主题和公开摘要的原文摘录，不调用模型。没有摘要时只列题录。",
    deepseek: `使用本机已登录的 DeepSeek Harness 和 Node.js。每期最多将 5 篇公开论文的题名、摘要${db.modules.topic_search ? "" : "和按关注词概括的研究方向"}发给 DeepSeek Flash，会消耗账号额度。桌面和微信共用中文译题、主要研究、摘要译文、创新点和参考价值。无摘要只译题，模型不可用时改用本地导读。`,
    review: (db.llm?.configured ? "" : "暂未配置模型，可在「设置 → 模型与搜索」中设置。") +
      "每期最多将 5 篇公开论文的题名和摘要发给已配置的模型，可能产生费用。中文导读会随晨报发送到微信。此选项不发送研究方向，模型不可用时改用本地导读。",
  };
  let mobile;

  function syncWechatOptions() {
    const subscriptions = $("#mobileWechatSubscriptions");
    subscriptions.disabled = !$("#mobileWechatPosts").checked;
    if (subscriptions.disabled) subscriptions.checked = false;
    const guides = $("#mobileWechatGuides");
    guides.disabled = subscriptions.disabled || !$("#mobileEnabled").checked || $("#mobileFormat").value !== "deepseek";
    if (guides.disabled) guides.checked = false;
    $("#mobileGuideHint").hidden = !guides.disabled;
    $("#mobileGuidePrivacy").hidden = guides.disabled;
  }

  function renderMobile(value) {
    const { configured, enabled, last, dailyStatus, modelStatus } = value;
    const wechatPosts = !!(configured && value.wechatPosts);
    mobile = { ...value, format: configured ? value.format || "links" : "digest",
      wechatPosts, wechatSubscriptions: wechatPosts && !!value.wechatSubscriptions,
      wechatGuides: wechatPosts && !!enabled && value.format === "deepseek" && value.wechatGuides === true };
    $("#mobileState").innerHTML = enabled ? tag("自动推送已开启", "ok") : tag(configured ? "已配置 · 自动推送关闭" : "未配置");
    delete panel.dataset.edited;
    $("#mobileKey").value = "";
    $("#mobileKey").placeholder = configured ? "密钥已保存，留空保持不变" : "粘贴 SendKey";
    $("#mobileFormat").value = mobile.format;
    $("#mobileFormatHint").textContent = formatHints[mobile.format];
    $("#mobileEnabled").checked = enabled;
    $("#mobileWechatPosts").checked = mobile.wechatPosts;
    $("#mobileWechatSubscriptions").checked = mobile.wechatSubscriptions;
    $("#mobileWechatGuides").checked = mobile.wechatGuides;
    syncWechatOptions();
    $('[data-act="mobileTest"]').disabled = !configured;
    $('[data-act="mobileToday"]').disabled = !configured || !enabled;
    $('[data-act="mobileClear"]').hidden = !configured;
    const status = dailyStatus || last;
    $("#mobileLast").textContent = status ? [status.date, status.message].filter(Boolean).join(" · ") : "";
    $("#mobileLast").classList.toggle("tool-error", ["rejected", "uncertain"].includes(status?.state));
    $("#mobileModel").textContent = modelStatus || "";
  }

  function fillPath(folder) {
    $("#notesFolder").value = folder;
    panel.dataset.edited = "true";
    $("#notesFeedback").textContent = "路径已填入，请保存目录";
  }

  async function update(action) {
    if (panel.hasAttribute("aria-busy")) return;
    const isMobile = action.startsWith("mobile");
    if (isMobile !== push) return;
    const feedback = $(isMobile ? "#mobileFeedback" : "#notesFeedback");
    const sendkey = push ? $("#mobileKey").value.trim() : "";
    const enabled = push && $("#mobileEnabled").checked;
    const wechatPosts = push && $("#mobileWechatPosts").checked;
    const wechatSubscriptions = wechatPosts && $("#mobileWechatSubscriptions").checked;
    const format = push && $("#mobileFormat").value;
    const wechatGuides = enabled && wechatPosts && format === "deepseek" && $("#mobileWechatGuides").checked;
    const manual = action === "mobileTest" || action === "mobileToday";
    feedback.classList.remove("tool-error");
    if (manual && (sendkey || enabled !== mobile.enabled || format !== mobile.format ||
        wechatPosts !== mobile.wechatPosts || wechatSubscriptions !== mobile.wechatSubscriptions ||
        wechatGuides !== mobile.wechatGuides)) {
      feedback.textContent = "请先保存推送设置，再发送消息";
      return;
    }
    if (action === "mobileSave") {
      const changes = [];
      if (["review", "deepseek"].includes(format) && mobile.format !== format)
        changes.push("确认启用微信晨报的中文导读？\n" + formatHints[format]);
      if (wechatSubscriptions && !mobile.wechatSubscriptions)
        changes.push("确认微信晨报包含当前和今后手动订阅的公众号？\n" + $("#mobileWechatPrivacy").textContent);
      if (wechatGuides && !mobile.wechatGuides)
        changes.push("确认开启推文中文导读？\n" + $("#mobileGuidePrivacy").textContent);
      if (changes.length && !confirm(changes.join("\n\n"))) return;
    }
    if (manual && !confirm(action === "mobileTest"
      ? "确认通过 Server酱向已绑定的微信发送一条测试消息？"
      : `确认通过 Server酱向已绑定的微信推送今日晨报的公开论文${wechatPosts ? "及符合条件的公众号精选" : ""}${wechatSubscriptions ? "（含我订阅的公众号）" : ""}？今天将不再自动推送晨报。`)) return;
    if (action === "mobileClear" && !confirm("确认清除本机 SendKey 并关闭手机推送？")) return;
    panel.setAttribute("aria-busy", "true");
    const controls = panel.querySelectorAll("button:enabled, input:enabled, select:enabled");
    controls.forEach((el) => { el.disabled = true; });
    feedback.textContent = manual ? "正在发送，请稍候…" : "处理中…";
    let updated;
    try {
      if (action === "readingPick") {
        const { folder } = await api("reading/pick", {});
        if (!active()) return;
        if (folder) fillPath(folder);
        else feedback.textContent = "已取消选择";
      } else if (action === "readingFolderSave") {
        const notes = await api("reading/notes", { folder: $("#notesFolder").value.trim() });
        onFolderChange();
        if (!active()) return;
        delete panel.dataset.edited;
        $("#notesFolder").value = notes.folder;
        feedback.textContent = notes.configured ? "已保存　" + notes.folder : "已关闭笔记目录";
      } else {
        const routes = { mobileSave: "config", mobileClear: "clear", mobileTest: "test", mobileToday: "today" };
        updated = await api("mobile/" + routes[action], action === "mobileSave" ? { sendkey, enabled, format, wechatPosts, wechatSubscriptions, wechatGuides } : {});
        if (!active()) return;
        feedback.textContent = action === "mobileTest" ? updated.last?.message || "" :
          manual ? "" : action === "mobileClear" ? "已清除密钥" : "推送设置已保存";
      }
    } catch (err) {
      feedback.classList.add("tool-error");
      feedback.textContent = sendkey ? err.message.replaceAll(sendkey, "••••") : err.message;
    } finally {
      panel.removeAttribute("aria-busy");
      controls.forEach((el) => { el.disabled = false; });
      if (active() && updated) renderMobile(updated);
    }
  }

  panel.addEventListener("click", (e) => {
    const button = e.target.closest("button[data-act]");
    if (!button || button.dataset.act.startsWith("detail:")) return;
    e.stopPropagation();
    update(button.dataset.act);
  });
  panel.addEventListener("input", () => { panel.dataset.edited = "true"; });
  panel.addEventListener("change", (e) => {
    if (e.target.id === "notesVault" && e.target.value) fillPath(e.target.value);
    if (e.target.id === "mobileFormat") $("#mobileFormatHint").textContent = formatHints[e.target.value];
    if (["mobileWechatPosts", "mobileEnabled", "mobileFormat"].includes(e.target.id)) syncWechatOptions();
  });
  api("reading/settings").then(({ notes, mobile }) => {
    if (!active()) return;
    panel.innerHTML = readingToolsForm(notes, returnId, push, db);
    if (push) renderMobile(mobile);
  }).catch((err) => {
    if (active()) panel.textContent = err.message;
  });
}

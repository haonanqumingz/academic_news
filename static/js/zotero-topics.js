import { btn, esc } from "./ui.js";

const norm = word => word.normalize("NFKC").trim().toLowerCase();

export function watchSettings(profile, preview) {
  const mode = profile?.watch || (preview ? "review" : "off");
  return `<div class="stack zotero-watch">
    ${profile?.newCount && !preview ? '<p class="fine">上次自动学习新增 ' + esc(profile.newCount) + ' 篇论文</p>' : ""}
    <label for="zoteroWatch">新增文献</label>
    <select id="zoteroWatch">
      <option value="off" ${mode === "off" ? "selected" : ""}>仅手动学习</option>
      <option value="review" ${mode === "review" ? "selected" : ""}>每周学习，确认后添加关键词</option>
      <option value="append" ${mode === "append" ? "selected" : ""}>每周学习，自动追加高频新词</option>
    </select>
    <p class="fine">每周从原范围重新统计。自动追加最多 3 个新词，须出现在至少 3 篇论文中。保留原词、排除词和独立检索词。自动追加的词可能随同步发给检索平台。</p>
    ${preview ? "" : btn("learnWatch", "保存学习方式", "", "btn ghost compact-btn")}
    ${profile?.unavailable ? '<p class="fine">上次未能读取，请打开 Zotero 并检查分类。已保留上次结果，后台稍后重试。</p>' : ""}
    ${profile?.added?.length ? '<p class="fine">上次自动追加 · ' + esc(profile.added.join("、")) + '</p>' : ""}
  </div>`;
}

export function topicPicker(profile, current, excluded, preview) {
  const terms = profile.directions || profile.terms;
  if (!terms?.length) return '<p class="fine">未找到重复主题，可扩大范围或手动填写。</p>';
  const existing = new Set(current.map(norm));
  const blocked = new Set(excluded.map(norm));
  const fresh = new Set((profile.pending || []).map(norm));
  return `<section class="zotero-topics stack">
    <strong>研究方向与订阅关键词</strong>
    <p class="fine">数字代表不同论文的篇数。勾选后填入关注词，保存订阅时才会生效。</p>
    <div class="row wrap">${terms.map(({name,count}) => {
      const k = norm(name);
      const state = existing.has(k) ? "已关注" : blocked.has(k) ? "已排除" : "";
      return `<label class="check-row"><input type="checkbox" name="zoteroTerm" value="${esc(name)}"
        ${state ? "disabled" : ""}>${esc(name)} · ${esc(count)}${state ? " · "+state : fresh.has(k) ? " · 新" : ""}</label>`;
    }).join("")}</div>
    ${btn(preview ? "learnMerge" : "learnUse", preview ? "启用学习并填入选中词" : "填入选中词", "", "btn primary")}
  </section>`;
}

export function mergedTopics(current, selected, limit) {
  if (!selected.length) throw Error("请先勾选想追踪的研究方向。");
  const seen = new Set(current.map(norm));
  const values = current.slice();
  for (const word of selected) {
    if (!seen.has(norm(word))) values.push(word);
    seen.add(norm(word));
  }
  if (values.length > limit) throw Error(`合并后超过 ${limit} 个词，请减少勾选数量。`);
  return values;
}

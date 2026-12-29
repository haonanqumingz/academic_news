import { esc, btn } from "./ui.js";

export function trackingOptions(p, state, toggle) {
  const last = state?.last;
  const status = state?.learned
    ? "暂无可追踪的收藏或已读论文。可根据 Zotero 兴趣从已匹配的公开论文中查找相似研究。"
    : state?.count ? "可追踪 " + state.count + " 篇收藏或已读论文。" : "先收藏或读完一篇带 DOI 的公开论文。";
  return `<details class="tracking-options">
    <summary>引文与相似论文<small>${[p.track_citations && "引文追踪", p.find_similar && "相似论文"].filter(Boolean).join(" · ") || "仅手动"}</small></summary>
    <div class="stack">
      ${toggle("track_citations", "追踪引用了我的收藏或已读论文的新文章", p.track_citations)}
      ${toggle("find_similar", "根据收藏、已读或 Zotero 兴趣查找相似论文", p.find_similar)}
      <p class="fine">同步时每天轮换最多 3 篇，只向 OpenAlex 提交公开 DOI。跳过私人记录、不感兴趣和低评分论文。未做阅读标记时，相似检索可从符合 Zotero 兴趣的公开论文开始，Zotero 资料保留在本机。</p>
      <p class="fine">${esc(status)} 可在单篇详情中直接查找，自动推荐仍按订阅筛选。</p>
      ${last ? `<p class="fine">最近自动检索　${esc(last.attempted.slice(0, 16).replace("T", " "))} · 找到 ${last.count} 篇${last.error ? " · " + esc(last.error) : ""}</p>` : ""}
    </div>
  </details>`;
}

function sourceLinks(o, items) {
  return (o.related || []).map(({ kind, doi }) => {
    const seed = items.find((item) => item.doi === doi);
    const title = seed ? btn("detail:" + seed.id, seed.title, "", "text-link") : esc(doi);
    return `<p>${kind === "citation" ? "本文引用了" : "与这篇论文相似"}　${title}</p>`;
  }).join("");
}

export function provenance(o, items, issueReason, ranking = "") {
  const found = o.channels?.join("、") || o.source || "本地题录";
  const reason = o.matchReason || o.libraryReason;
  const why = issueReason || (o.matchesSubscription && (o.libraryReason || reason));
  const keep = o.activity?.read ? "已读" : o.activity?.want ? "想读" : o.activity?.save ? "收藏" : "";
  return `<details class="paper-trace recommendation-reasons">
    <summary><strong>来源与推荐理由</strong><span>${esc(found)}${why ? " · " + esc(why) : ""}</span></summary>
    <div class="trace-body">
      <p>获取渠道　${esc(found)}</p>
      ${sourceLinks(o, items)}
      ${o.searchHits?.length ? `<p>检索词命中　${esc(o.searchHits.join("、"))}</p>` : ""}
      ${issueReason ? `<p>本期入选　${esc(issueReason)}</p>` : ""}
      ${reason && reason !== issueReason ? `<p>${o.matchesSubscription ? "订阅匹配" : "当前筛选"}　${esc(reason)}</p>` : ""}
      ${keep ? `<p>阅读标记　${keep}</p>` : ""}
      ${o.abstract_source ? `<p>摘要来源　${esc(o.abstract_source)}</p>` : ""}
      ${ranking}
    </div>
  </details>`;
}

export function relatedPapers(o, items, enabled) {
  if (!o.canDiscover) return `<p class="fine">${o.has_private ? "含私人记录，未向外部平台查询关联论文。" : "暂无可用于引文和相似论文检索的公开 DOI。"}</p>`;
  const results = relatedResults(o, items);
  return `<section class="trace-search">
    <div class="row wrap">${enabled ? btn("related:" + o.id, "查引文与相似论文", "search", "btn ghost") : ""}
    <small>${enabled ? "只向 OpenAlex 提交本篇 DOI" : "启用论文订阅和 OpenAlex 后可检索"}</small></div>
    <div data-relations="${o.id}" aria-live="polite">${results}</div>
  </section>`;
}

export function relatedResults(o, items) {
  const groups = [["citation", "引用本篇"], ["similar", "相似论文"]];
  return groups.map(([kind, label]) => {
    const matches = items.filter((v) => !v.activity?.dismiss &&
      v.related?.some((r) => r.doi === o.doi && r.kind === kind));
    if (!matches.length) return "";
    matches.sort((a, b) => (b.date || "").localeCompare(a.date || ""));
    return `<details class="trace-group"><summary>${label} · ${matches.length}</summary>
      ${matches.map((v) => `<div>${btn("detail:" + v.id, v.libraryGuide?.heading || v.title, "", "text-link")}
        <small>${esc([v.journal, v.date, v.libraryMatch ? "已在相关文献中" : v.matchReason].filter(Boolean).join(" · "))}</small></div>`).join("")}
    </details>`;
  }).join("");
}

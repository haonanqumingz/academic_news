const esc = (x) =>
  String(x ?? "").replace(
    /[&<>"']/g,
    (s) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[s],
  );

const paths = {
  rss: "M4 5a15 15 0 0 1 15 15M4 11a9 9 0 0 1 9 9M6 18a1 1 0 1 1-2 0 1 1 0 1 1 2 0",
  link: "M9 15l6-6M7 11l-2 2a4.25 4.25 0 0 0 6 6l2-2M11 7l2-2a4.25 4.25 0 0 1 6 6l-2 2",
  backup: "M4 5a1 1 0 0 1 1-1h14a1 1 0 0 1 1 1v4H4zM5 9v10a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V9m-9 4h4",
  ablesci: "M3 5h7l2 2h9v13H3zM8 13l3 3 5-5",
  wechat: "M3 4h18v13H9l-5 4v-4H3zM7 9h10M7 13h6",
  home: "M3 18h18M6 21h12M12 3v3M3 7l2 2M21 7l-2 2M2 14h2m16 0h2M7 15a5 5 0 0 1 10 0",
  library: "M4 4h6v16H4zM14 5l4-1 3 15-4 1zM5 8h4",
  github: "M8 7l-5 5 5 5M16 7l5 5-5 5M14 4l-4 16",
  saved: "M6 3h12v18l-6-4-6 4z",
  insights: "M3 3v18h18M7 17v-5m5 5V7m5 10V4",
  want: "M12 6Q8 3 2 5v15q6-2 10 1 4-3 10-1V5q-6-2-10 1v15",
  read: "M4 12l5 5L20 6",
  rating: "m12 2 3.1 6.3 7 .99-5.05 4.93 1.19 6.96L12 17.9l-6.24 3.28 1.19-6.96L1.9 9.29l7-.99z",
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
  mobile: "M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2M11 18h2",
  more: "M5 12h.2m6.7 0h.2m6.7 0h.2",
};

const icon = (k) =>
  `<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="${k === "more" ? 3.5 : 1.7}" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[k]}"/></svg>`;

const btn = (action, label, ic = "", cls = "btn") =>
  `<button type="button" class="${cls}" data-act="${action}" title="${esc(label)}" aria-label="${esc(label)}">${ic ? icon(ic) : ""}<span>${esc(label)}</span></button>`;

const tag = (t, cls = "") => `<span class="tag ${cls}">${esc(t)}</span>`;

function heading(title, desc, tools = "", kicker = "") {
  return `<header class="page-head"><div class="page-head-main">${kicker ? `<div class="page-kicker">${esc(kicker)}</div>` : ""}<h1>${esc(title)}</h1>${desc ? `<p class="page-desc">${esc(desc)}</p>` : ""}</div>${tools ? `<div class="page-head-tools">${tools}</div>` : ""}</header>`;
}

export { esc, icon, btn, tag, heading };

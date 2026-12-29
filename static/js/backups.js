import { btn, esc, heading, tag } from "./ui.js";

const when = (item) => esc(item.created.slice(0, 19).replace("T", " "));
const metrics = (item) => `${item.documents} 条文献 · ${item.marked} 篇已标记 · ${item.projects} 个项目`;

function row(item) {
  if (item.invalid) return `<li><span class="fine">${esc(item.name)}　文件不可用</span></li>`;
  const size = item.size < 1048576 ? Math.ceil(item.size / 1024) + " KB" : (item.size / 1048576).toFixed(1) + " MB";
  return `<li class="between wrap">
    <div><strong>${when(item)}</strong> ${item.automatic ? tag("恢复前自动备份") : ""}
      <p class="fine">${metrics(item)} · ${size}</p>
    </div>
    <button type="button" class="btn ghost compact-btn" data-act="backup:preview" data-name="${esc(item.name)}"
      aria-label="恢复 ${when(item)} 的备份">恢复</button>
  </li>`;
}

async function refresh(panel, api) {
  const data = await api("backups");
  if (!panel.isConnected) return;
  panel.querySelector("#backupCurrent").textContent = metrics(data.current);
  panel.querySelector("#backupPath").textContent = data.folder;
  panel.querySelector("#backupList").innerHTML = data.items.map(row).join("") ||
    '<li class="fine">还没有备份。点击「立即备份」保存当前资料。</li>';
}

export function mountBackups(el, api) {
  const restored = sessionStorage.getItem("lab_restored");
  sessionStorage.removeItem("lab_restored");
  el.innerHTML = `<section class="stack settings" id="backupPanel">
    ${heading("备份与恢复", "备份保存在这台电脑上。可以把备份文件复制到移动硬盘，留一份副本。")}
    <div class="sheet stack">
      <div class="between wrap">
        <div><h2>当前资料</h2><p id="backupCurrent" class="fine"></p></div>
        ${btn("backup:create", "立即备份", "backup", "btn primary")}
      </div>
      <p class="fine">保存已生效的订阅、文献、导读、阅读反馈和科研项目。备份未加密，请妥善保管。密钥、Zotero 文献、Obsidian 笔记和 PDF 文件不在备份中。</p>
      <p id="backupStatus" role="status">${restored ? "恢复完成。恢复前的资料已自动备份，可从下方恢复。" : ""}</p>
    </div>
    <div class="sheet">
      <div class="between wrap"><h2>本机备份</h2>
        <div class="row wrap">${btn("backup:refresh", "刷新", "sync", "text-link")}
        ${btn("backup:folder", "打开备份文件夹", "up", "text-link")}</div>
      </div>
      <p id="backupPath" class="fine"></p>
      <ul id="backupList"><li>正在读取备份…</li></ul>
      <p class="fine">从其他位置恢复时，把研讯生成的 .sqlite3 文件按原名复制到上方文件夹，再点「刷新」。仅使用自己信任的备份。</p>
    </div>
  </section>`;
  const panel = el.querySelector("#backupPanel");
  refresh(panel, api).catch(e => { panel.querySelector("#backupList").textContent = e.message; });
}

export async function backupAction(action, el, { api, show, modal, edited }) {
  const panel = document.querySelector("#backupPanel");
  const status = panel.querySelector("#backupStatus");
  const name = el.dataset.name;
  if (action === "folder") return api("backups/folder", {});
  if (action === "preview") {
    const data = await api("backups");
    const item = data.items.find(i => !i.invalid && i.name === name);
    if (!item) throw Error("备份已变更，请刷新列表。");
    show("确认恢复这份备份？", `<div class="stack restore-preview">
      <div><strong>当前资料</strong><p>${metrics(data.current)}</p></div>
      <div><strong>恢复到 ${when(item)}</strong><p>${metrics(item)}</p></div>
      <p>研讯会先备份当前资料，再用所选备份替换文献、阅读记录和订阅。保留本机密钥、笔记目录和微信投递记录。</p>
      <p class="fine">恢复后不再处理旧的自动导读队列，也不会重新启用你已关闭的付费服务。</p>
      ${edited ? '<strong>你还有未保存的论文订阅修改，恢复后这些修改将丢失。</strong>' : ""}
      <div class="modal-foot">${btn("close", "取消", "", "btn ghost")}
        <button type="button" class="btn primary" data-act="backup:restore" data-name="${esc(name)}">确认恢复</button>
      </div></div>`);
    return;
  }
  panel.setAttribute("aria-busy", "true");
  status.classList.remove("tool-error");
  try {
    if (action === "restore") {
      modal.close();
      status.textContent = "正在校验备份并保存当前资料，请稍候…";
      await api("backups/restore", { name, confirm: true });
      // Drop stale paper IDs, download choices and form drafts from the old library.
      sessionStorage.setItem("lab_restored", "1");
      location.reload();
      return;
    }
    if (action === "create") {
      status.textContent = "正在备份…";
      const saved = await api("backups", {});
      status.textContent = "已保存　" + saved.name;
    } else status.textContent = "";
    await refresh(panel, api);
  } catch (error) {
    status.textContent = error.message;
    status.classList.add("tool-error");
  } finally {
    panel.removeAttribute("aria-busy");
  }
}

import { btn, heading } from "./ui.js";

const actions = {
  reset: ["恢复默认设置", "重置论文关注词、来源、推荐选项和晨报时间，暂停自订期刊、公众号与 Zotero 学习。保留文献、项目、阅读记录、推送账号和 GitHub 设置。"],
  clear: ["清空个人数据", "备份后清除当前文献、阅读记录、订阅、登录信息和密钥，重启后显示首次引导。保留本地备份，恢复备份后需重新配置账号。"],
  uninstall: ["彻底卸载", "退出研讯，移除当前程序及匹配的快捷方式、启动项和晨报计划任务。默认保留个人资料，重装后可继续使用。"],
  purge: ["卸载并删除数据", "移除当前程序及匹配的启动项，并永久删除本机研讯资料、账号配置和本地备份。操作无法撤销。"],
};

export function managementPage(db) {
  const row = (name, note, button) => `<div class="tool-row between wrap">
    <div><h3>${name}</h3><p class="fine">${note}</p></div>${button}</div>`;
  const action = (key, label) => row(...actions[key], btn("manage:" + key, label, "", "btn ghost compact-btn"));
  if (db.trial) return `<section class="settings stack">${heading("新用户体验", "关闭窗口即结束体验。原资料库和推送继续由主窗口管理。")}</section>`;
  return `<section class="settings stack" id="management">
    ${heading("数据管理", "可重新设置研究方向，或用临时资料库体验第一次使用。", btn("go:backups","备份与恢复","backup","text-link"))}
    <div class="sheet">
      ${row("重新运行新手引导", "带入当前关注词与检索来源。保存后更新订阅，已有文献和阅读记录会保留。",
            btn("go:setup", "重新引导", "paper", "btn primary compact-btn"))}
      ${db.desktop ? row("新用户体验模式", "另开空白窗口，主窗口保持运行。体验窗口不推送、不调用付费模型，关闭后丢弃体验数据。",
            btn("manage:trial","开始体验","","btn ghost compact-btn")) : ""}
    </div>
    <h3>重置与移除</h3>
    <div class="sheet data-risk">
      ${action("reset", "恢复默认设置")}
      ${db.desktop ? action("clear", "清空个人数据") + action("uninstall", "卸载研讯") : ""}
    </div>
    <p class="fine">重置和清空前将自动创建未加密的本地备份。备份不含密钥。研讯不会删除 Zotero 文献库、Obsidian 笔记或下载的论文。</p>
  </section>`;
}

export async function manage(action, {api, show, modal, toast, edited}) {
  if (action === "trial") {
    await api("data/trial", {});
    toast("体验窗口正在启动，关闭它即可回到这里。");
    return;
  }
  if (action === "apply") {
    const field = modal.querySelector("#dataPhrase");
    const key = field?.dataset.key;
    if (!actions[key] || field.value !== actions[key][0]) return;
    const button = modal.querySelector('[data-act="manage:apply"]');
    button.disabled = true;
    try {
      const result = await api("data/manage", {action:key, confirm:true, phrase:field.value});
      if (result.backup) {
        sessionStorage.setItem("lab_reset", "1");
        location.reload();
      } else toast("研讯正在退出，请等待操作完成。");
    } catch (error) {
      button.disabled = false;
      throw error;
    }
    return;
  }
  if (!actions[action]) return;
  const [title, detail] = actions[action];
  show(title, `<div class="stack" id="dataConfirm">
    <p>${detail}</p>
    ${action === "uninstall" ? '<label class="check-row"><input type="checkbox" id="purgeData">同时删除全部个人资料和研讯备份，无法恢复</label>' : ""}
    ${action === "reset" || action === "clear" ? '<p class="fine">程序将先保存本地备份。备份失败时会停止操作。</p>' : ""}
    ${edited ? '<strong>还有未保存的订阅修改，继续后会丢失这些修改。</strong>' : ""}
    <label for="dataPhrase" id="phraseHint"></label>
    <input type="text" id="dataPhrase" autocomplete="off">
    <div class="modal-foot">${btn("close","取消","","btn ghost")}${btn("manage:apply","确认","","btn primary")}</div>
  </div>`, "数据管理");
  const field = modal.querySelector("#dataPhrase"), submit = modal.querySelector('[data-act="manage:apply"]');
  function select() {
    const key = modal.querySelector("#purgeData")?.checked ? "purge" : action;
    const phrase = actions[key][0];
    field.value = "";
    field.dataset.key = key;
    modal.querySelector("#phraseHint").textContent = "请输入「" + phrase + "」确认";
    submit.disabled = true;
    submit.textContent = phrase;
    submit.setAttribute("aria-label", phrase);
    submit.title = phrase;
  }
  select();
  modal.querySelector("#purgeData")?.addEventListener("change", select);
  field.addEventListener("input", () => { submit.disabled = field.value !== actions[field.dataset.key][0]; });
  field.focus();
}

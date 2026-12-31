import { btn, esc, heading } from "./ui.js";

export function mountUpdates(el, api, current) {
  el.innerHTML = `<section class="settings stack">
    ${heading("检查更新", "Windows 个人版 · 当前版本 " + esc(current))}
    <div class="sheet stack">
      <div class="between wrap"><strong>研讯 · Lab Brief</strong>
        ${btn("checkVersion", "检查更新", "sync", "btn ghost")}</div>
      <p class="fine">版本与 SHA-256 来自 GitHub 正式发布记录。可选第三方加速镜像或 GitHub 官方下载。更新会备份资料库并重启研讯。</p>
      <p role="status" id="updateStatus">点击检查后才连接 GitHub。程序未签名。</p>
      <div class="row wrap" id="updateRoutes"></div>
    </div></section>`;
  const status = el.querySelector("#updateStatus"), routes = el.querySelector("#updateRoutes");
  const section = el.querySelector("section");
  let release;
  section.addEventListener("click", async event => {
    const button = event.target.closest("button[data-act]");
    if (!button) return;
    event.stopPropagation();
    if (section.ariaBusy === "true") return;
    section.ariaBusy = "true";
    const disabled = value => section.querySelectorAll("button").forEach(b => b.disabled = value);
    disabled(true);
    try {
      if (button.dataset.act === "checkVersion") {
        routes.replaceChildren();
        status.textContent = "正在核对 GitHub 正式版…";
        release = await api("updates/check", {});
        if (!release.available) {
          status.textContent = "当前无需更新。GitHub 最新正式版为 " + release.version + "。";
          return;
        }
        status.textContent = "发现 " + release.version + " · " + (release.size / 1000000).toFixed(1) + " MB";
        if (!release.desktop) {
          status.textContent += "，请在 Windows 免安装版中操作。";
          return;
        }
        routes.innerHTML = btn("mirror", "大陆加速 · gh-proxy.com", "", "btn primary") +
          btn("github", "GitHub 官方下载", "", "btn ghost");
      } else {
        const route = button.dataset.act;
        if (!confirm("从" + button.textContent.trim() + "下载并安装 " + release.version +
          "？安装后会自动重启。请先保存未提交的设置。")) return;
        status.textContent = "正在下载并校验文件，请勿退出研讯…";
        await api("updates/install", {route, version:release.version, confirm:true});
        routes.replaceChildren();
        status.textContent = "校验通过，正在重启研讯。";
      }
    } catch (err) {
      status.textContent = err.message;
    } finally {
      section.ariaBusy = "false";
      disabled(false);
    }
  });
}

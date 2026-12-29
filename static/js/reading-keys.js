// Operate on the visible paper controls, so filters, permissions and confirmations
// are exactly the same for keyboard and pointer users.
const rowSelector = ".library-page [data-library-doc], .magazine-col .mag-article:has(.paper-marks)";
const titleSelector = ".mag-title-btn, .entry-title-btn";
const papers = () => Array.from(document.querySelectorAll(rowSelector));
export const markKeys = { save: "1", want: "2", read: "3" };
export const readingHint = "J / K 切换论文，Enter 打开详情，1 收藏，2 想读，3 已读，Esc 关闭详情";

function focusPaper(row) {
  if (!row) {
    document.querySelector('.reading-tabs [aria-pressed="true"]')?.focus();
    return;
  }
  const title = row.querySelector(titleSelector);
  title.focus({ preventScroll: true });
  const top = document.querySelector(".masthead").getBoundingClientRect().bottom + 12;
  const box = title.getBoundingClientRect();
  if (box.top < top || box.bottom > innerHeight - 36) {
    window.scrollBy({ top: row.getBoundingClientRect().top - top, behavior: "instant" });
  }
}

// Saving a mark redraws the list. The old title no longer exists when a dialog
// closes, and the current paper may have left a filtered list.
export function rememberReadingFocus() {
  const title = document.activeElement;
  if (!title.matches(titleSelector)) return;
  const row = title.closest(rowSelector);
  if (!row) return;
  const index = papers().indexOf(row);
  const id = title.dataset.act;
  return () => {
    const rows = papers();
    focusPaper(rows.find(r => r.querySelector(titleSelector).dataset.act === id)
      || rows[Math.min(index, rows.length - 1)]);
  };
}

export function readingKey(event, modal) {
  const { target, key } = event;
  if (event.defaultPrevented || event.ctrlKey || event.metaKey || event.altKey || event.shiftKey ||
      target.isContentEditable || target.closest("input, textarea, select, [role=textbox], [role=menu], [role=combobox]")) return;
  if (event.repeat) {
    if (key === "Enter" && (target.matches(titleSelector + ", .paper-mark") || modal.querySelector("#readingStatus")))
      event.preventDefault();
    return;
  }
  const row = target.closest(rowSelector);
  const direction = key.toLowerCase();
  if (!modal.open && (direction === "j" || direction === "k")) {
    if (target.closest("summary, a, .brief-tools")) return;
    let rows = papers();
    const index = rows.indexOf(row);
    if (!rows.length) return;
    event.preventDefault();
    if (direction === "j" && index === rows.length - 1) {
      // The existing local pagination action synchronously renders the next rows.
      document.querySelector('.library-page [data-act="more"]')?.click();
      rows = papers();
    }
    const top = document.querySelector(".masthead").getBoundingClientRect().bottom;
    const next = index < 0 ? rows.findIndex(r => r.getBoundingClientRect().bottom > top)
      : index + (direction === "j" ? 1 : -1);
    focusPaper(rows[Math.max(0, Math.min(next, rows.length - 1))]);
    return;
  }
  // Enter and Escape already have native button and dialog behavior.
  if (!Object.values(markKeys).includes(key)) return;
  if (modal.open) {
    if (!modal.querySelector("#readingStatus") || !target.matches('.modal-head [data-act="close"], .paper-mark')) return;
  } else if (!row || !target.matches(titleSelector + ", .paper-mark")) return;
  const button = (modal.open ? modal : row).querySelector(`.paper-mark[aria-keyshortcuts="${key}"]:enabled`);
  if (button) {
    event.preventDefault();
    button.click();
  }
}

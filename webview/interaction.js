"use strict";

let inputHeight = 0, gripDrag;
let findRanges = [], findIndex = 0;
let historyVersion = 0, historyOffset = 0, historyTimer;
let selectedTurn, activeTurn = 0, navFrame = 0;
const turns = new Map();
const defaults = {font: 13, background: "#F8FAFF"};
let lastNativeAppearance, appearanceFrame = 0, appearanceDirty = false, editedShortcut, expandAction;

function icon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  const use = document.createElementNS(svg.namespaceURI, "use");
  use.setAttribute("href", "#icon-" + name);
  svg.append(use);
  return svg;
}

function tool(text, action, title = text, symbol) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = text;
  if (symbol) button.prepend(icon(symbol));
  button.title = title;
  if (title !== text) button.setAttribute("aria-label", title);
  button.onclick = action;
  return button;
}

function settingsRow(name, index, count, edit, move, remove) {
  const row = document.createElement("div");
  row.className = "profile-row";
  const label = tool("", edit, "编辑 " + name, "edit");
  label.className = "label";
  const caption = document.createElement("span");
  caption.textContent = name;
  label.append(caption);
  const up = tool("", () => move(-1), "上移 " + name, "up");
  const down = tool("", () => move(1), "下移 " + name, "down");
  up.disabled = index === 0;
  down.disabled = index === count - 1;
  row.append(label, up, down, tool("", remove, "删除 " + name, "delete"));
  return row;
}

function copied(text) {
  if (desktop("copy", {value: text})) note("已复制", false, 1200);
}

function readableMath(node) {
  const parts = Array.from(node.children).filter(item => item.localName !== "annotation").map(readableMath);
  const [base, first, second] = parts;
  switch (node.localName) {
    case "mfrac": return `(${base})/(${first})`;
    case "msup": return `${base}^(${first})`;
    case "msub": return `${base}_(${first})`;
    case "msubsup": return `${base}_(${first})^(${second})`;
    case "msqrt": return `√(${parts.join("")})`;
    case "mroot": return `(${first})√(${base})`;
    case "mtr": return parts.join(", ") + "; ";
    default: return parts.length ? parts.join("") : node.textContent;
  }
}

function plainText(node, trim = true) {
  const copy = node.cloneNode(true);
  for (const element of copy.querySelectorAll(".copy-bar,.source-list,.google-suggestions,.image-actions,.inline-citation"))
    element.remove();
  for (const expression of copy.querySelectorAll(".katex")) {
    const notation = expression.querySelector("math");
    if (notation) expression.replaceWith(document.createTextNode(readableMath(notation)));
  }
  for (const separator of copy.querySelectorAll("br")) separator.replaceWith(document.createTextNode("\n"));
  for (const table of copy.querySelectorAll("table"))
    table.replaceWith(document.createTextNode(tableTSV(table) + "\n"));
  for (const block of copy.querySelectorAll("p,li,pre,blockquote,h1,h2,h3,h4,h5,h6"))
    block.append(document.createTextNode("\n"));
  return trim ? copy.textContent.trim() : copy.textContent;
}

function tableTSV(table) {
  function field(cell) {
    const value = plainText(cell, false).replace(/\n$/, "");
    return /[\t\r\n"]/.test(value) ? '"' + value.replace(/"/g, '""') + '"' : value;
  }
  return Array.from(table.rows, row => Array.from(row.cells, field).join("\t")).join("\n");
}

function decorateCopies(body) {
  for (const pre of body.querySelectorAll("pre")) {
    const code = pre.querySelector("code");
    if (!code) continue;
    const language = Array.from(code.classList).find(value => value.startsWith("language-"));
    wrapCopy(pre, language ? language.slice(9) : "代码", "code", "复制", "复制代码", () => code.textContent);
  }
  for (const scroller of body.querySelectorAll(".table-scroll")) {
    const table = scroller.querySelector("table");
    if (table) wrapCopy(scroller, "表格", "table", "复制 TSV", "复制表格", () => tableTSV(table));
  }
}

function wrapCopy(node, label, symbol, action, title, select) {
  const box = document.createElement("div");
  box.className = "copy-box";
  const bar = document.createElement("div");
  bar.className = "copy-bar";
  const name = document.createElement("span");
  name.className = "block-label";
  name.append(icon(symbol), label);
  bar.append(name, tool(action, () => copied(select()), title, "copy"));
  node.replaceWith(box);
  box.append(bar, node);
}

function jump(entry) {
  if (entry) entry.item.scrollIntoView({
    behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
    block: "start",
  });
}

function addTurnActions(bubble, item, ready) {
  bubble.actions?.remove();
  bubble.entry = item;
  bubble.item.dataset.node = item.id;
  turns.set(item.id, bubble);
  if (!ready) return;
  const actions = document.createElement("div");
  actions.className = "turn-actions";
  if (item.role === "user") {
    actions.append(tool("编辑", () => openTurnEditor(item), "编辑重问", "edit"));
  } else {
    actions.append(tool("重答", () => send(null, {retry: item.parent}), "用当前模型重答", "repeat"));
    if (bubble.raw) {
      actions.append(tool("复制", () => copied(plainText(bubble.body)), "复制文本", "copy"),
        tool("源码", () => copied(bubble.raw), "复制 Markdown", "markdown"));
    }
  }
  const branch = item.branch;
  if (branch?.count > 1) {
    const previous = tool("‹", () => switchBranch(branch.prev), "上一版本");
    const following = tool("›", () => switchBranch(branch.next), "下一版本");
    previous.disabled = !branch.prev;
    following.disabled = !branch.next;
    const count = document.createElement("span");
    count.textContent = branch.index + "/" + branch.count;
    actions.append(previous, count, following);
  }
  bubble.actions = actions;
  bubble.item.append(actions);
}

function enableReplyActions(reply) {
  if (reply.entry) addTurnActions(reply, reply.entry, true);
}

function renderDialogue(path, streamingId) {
  messages.replaceChildren();
  turns.clear();
  for (const item of path) {
    let entry;
    if (item.role === "user") {
      entry = sentMessage({question: item.question, quote: item.quote, files: item.attachments || []});
      for (const attachment of item.attachments || []) {
        if (attachment.mime?.startsWith("image/")) {
          const button = tool(attachment.name, () => preview(attachment.name, "", "media/history/" + attachment.digest));
          button.className = "history-attachment";
          entry.body.append(button);
        }
      }
    } else {
      entry = bubble(item.name, item.role);
      if (item.id !== streamingId) renderReply(entry, item.result || {complete: false});
    }
    addTurnActions(entry, item, item.id !== streamingId);
  }
  syncTurnNav();
  refreshFind();
}

function streamTurn(job, sent, value) {
  if (value.path) {
    renderDialogue(value.path, value.assistant.id);
    job.reply = turns.get(value.assistant.id);
    job.node = document.createTextNode("");
    job.reply.body.append(job.node);
    jump(turns.get(value.user.id));
  } else {
    if (sent) addTurnActions(sent, value.user, true);
    addTurnActions(job.reply, value.assistant, false);
  }
  syncTurnNav();
}

function openTurnEditor(item) {
  if (run) return;
  selectedTurn = item.id;
  $("turn-question").value = item.question;
  $("turn-editor").showModal();
  $("turn-question").focus();
  reportState();
}

async function switchBranch(id) {
  if (!id || run) return;
  try {
    renderDialogue((await api("branch", {id})).path);
    jump(turns.get(id));
  } catch (error) { note(error.message, true); }
}

$("turn-edit-form").addEventListener("submit", event => {
  event.preventDefault();
  if (!$("turn-question").value.trim()) return;
  $("turn-editor").close();
  send(null, {edit: selectedTurn, question: $("turn-question").value});
});
$("turn-edit-cancel").onclick = () => $("turn-editor").close();

function userTurns() {
  return Array.from(turns.values()).filter(item => item.entry.role === "user");
}

function updateActiveTurn() {
  navFrame = 0;
  const nodes = userTurns();
  const travel = transcript.scrollHeight - transcript.clientHeight;
  if (travel > 3) {
    const edge = transcript.getBoundingClientRect().top + Math.min(80, transcript.clientHeight / 4);
    activeTurn = 0;
    nodes.forEach((item, index) => {
      if (item.item.getBoundingClientRect().top <= edge) activeTurn = index;
    });
    if (travel - transcript.scrollTop <= 3) activeTurn = nodes.length - 1;
  }
  activeTurn = Math.max(0, Math.min(activeTurn, nodes.length - 1));
  paintTurnNav();
}

function paintTurnNav() {
  const dots = $("turn-dots");
  Array.from(dots.children).forEach((item, index) => item.setAttribute("aria-current", String(index === activeTurn)));
  $("turn-prev").disabled = activeTurn <= 0;
  $("turn-next").disabled = activeTurn >= dots.children.length - 1;
}

function jumpToTurn(index) {
  const entry = userTurns()[index];
  if (!entry) return;
  activeTurn = index;
  paintTurnNav();
  jump(entry);
}

function syncTurnNav() {
  const nodes = userTurns();
  $("turn-nav").hidden = nodes.length < 2;
  $("turn-dots").replaceChildren(...nodes.map((item, index) => tool(
    "", () => jumpToTurn(index), (index + 1) + " · " + (item.entry.question.split("\n")[0] || "附件").slice(0, 65),
  )));
  updateActiveTurn();
}

$("turn-prev").onclick = () => jumpToTurn(activeTurn - 1);
$("turn-next").onclick = () => jumpToTurn(activeTurn + 1);
transcript.addEventListener("scroll", () => {
  if (!$("turn-nav").hidden && !navFrame) navFrame = requestAnimationFrame(updateActiveTurn);
}, {passive: true});

function refreshFind() {
  if ($("find-bar").hidden) return;
  findRanges = [];
  findIndex = 0;
  const query = $("find-query").value.trim();
  if (query) {
    const pattern = new RegExp(query.replace(/[.*+?^$(){}|[\]\\]/g, "\\$&"), "giu");
    const walker = document.createTreeWalker(messages, NodeFilter.SHOW_TEXT);
    while (walker.nextNode()) {
      const node = walker.currentNode;
      if (node.parentElement.closest(".katex-mathml,.turn-actions,.copy-bar,.image-actions")) continue;
      for (const match of node.data.matchAll(pattern)) {
        const range = document.createRange();
        range.setStart(node, match.index);
        range.setEnd(node, match.index + match[0].length);
        findRanges.push(range);
      }
    }
  }
  if (window.Highlight && CSS.highlights) {
    const matches = new Highlight();
    for (const range of findRanges) matches.add(range);
    CSS.highlights.set("askai-find", matches);
  }
  showMatch(false);
}

function showMatch(scroll) {
  const result = findRanges[findIndex];
  if (window.Highlight && CSS.highlights)
    CSS.highlights.set("askai-current", result ? new Highlight(result) : new Highlight());
  $("find-count").textContent = result ? (findIndex + 1) + "/" + findRanges.length : "0/0";
  $("find-prev").disabled = $("find-next").disabled = !result;
  if (result && scroll) {
    const match = result.getBoundingClientRect();
    const panel = transcript.getBoundingClientRect();
    transcript.scrollTop += match.top - panel.top - (panel.height - match.height) / 2;
  }
}

function advanceFind(step) {
  if (!findRanges.length) return;
  findIndex = (findIndex + step + findRanges.length) % findRanges.length;
  showMatch(true);
}

function openFind() {
  if (!$("history-drawer").hidden) closeHistory();
  $("find-bar").hidden = false;
  const input = $("find-query");
  input.focus();
  input.select();
  refreshFind();
  reportState();
}

function closeFind() {
  $("find-bar").hidden = true;
  CSS.highlights?.delete("askai-find");
  CSS.highlights?.delete("askai-current");
  findRanges = [];
  promptBox.focus();
  reportState();
}

$("find-query").oninput = () => { refreshFind(); showMatch(true); };
$("find-query").onkeydown = event => {
  if (event.key === "Enter") {
    event.preventDefault();
    advanceFind(event.shiftKey ? -1 : 1);
  }
};
$("find-prev").onclick = () => advanceFind(-1);
$("find-next").onclick = () => advanceFind(1);
$("find-close").onclick = closeFind;

function historyNote(text) { $("history-note").textContent = text; }

let historyDates;

function historyRow(item) {
  const row = document.createElement("div");
  row.className = "history-row";
  const open = tool("", async () => {
    if (run) return historyNote("请等待当前回复结束后再加载。");
    try {
      const loaded = await api("history/load", {id: item.id});
      renderDialogue(loaded.path);
      showDialogue(loaded);
      closeHistory();
      transcript.scrollTop = transcript.scrollHeight;
    } catch (error) { historyNote(error.message); }
  }, item.title);
  open.className = "history-open";
  const title = document.createElement("strong"), info = document.createElement("small");
  title.textContent = item.title;
  historyDates ??= new Intl.DateTimeFormat("zh-CN", {
    month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
  info.textContent = [item.model, historyDates.format(item.time)].filter(Boolean).join(" · ");
  open.append(title, info);
  row.append(open, tool("×", async () => {
    try {
      await api("history/delete", {id: item.id});
      await readHistory();
    } catch (error) { historyNote(error.message); }
  }, "删除 " + item.title));
  return row;
}

async function readHistory(append = false) {
  const requestNumber = ++historyVersion;
  if (!append) historyOffset = 0;
  try {
    const query = encodeURIComponent($("history-search").value.trim());
    const data = await api("history?q=" + query + "&offset=" + historyOffset);
    if (requestNumber !== historyVersion || $("history-drawer").hidden) return;
    const rows = $("history-rows");
    if (!append) rows.replaceChildren();
    rows.append(...data.rows.map(historyRow));
    historyOffset += data.rows.length;
    $("history-more").hidden = !data.more;
    historyNote(historyOffset ? "" : "没有匹配的聊天记录");
  } catch (error) {
    if (requestNumber === historyVersion) historyNote(error.message);
  }
}

function openHistory() {
  if (!$("find-bar").hidden) closeFind();
  $("history-drawer").hidden = false;
  $("history-button").setAttribute("aria-expanded", "true");
  $("history-search").focus();
  readHistory();
  reportState();
}

function closeHistory() {
  ++historyVersion;
  clearTimeout(historyTimer);
  $("history-drawer").hidden = true;
  $("history-confirmation").hidden = true;
  $("history-clear").hidden = false;
  $("history-button").setAttribute("aria-expanded", "false");
  promptBox.focus({preventScroll: true});
  reportState();
}

$("history-button").onclick = () => afterExpand(() => $("history-drawer").hidden ? openHistory() : closeHistory());
$("history-close").onclick = closeHistory;
$("history-search").oninput = () => {
  clearTimeout(historyTimer);
  historyTimer = setTimeout(() => { if (!$("history-drawer").hidden) readHistory(); }, 100);
};
$("history-more").onclick = () => readHistory(true);
$("history-clear").onclick = () => {
  $("history-confirmation").hidden = false;
  $("history-clear").hidden = true;
};
$("history-cancel").onclick = () => {
  $("history-confirmation").hidden = true;
  $("history-clear").hidden = false;
};
$("history-confirm").onclick = async () => {
  try {
    await api("history/clear", {confirmed: true});
    $("history-cancel").click();
    readHistory();
  } catch (error) { historyNote(error.message); }
};
function applyAppearance(value) {
  const merged = {...defaults, ...value};
  const root = document.documentElement;
  root.style.setProperty("--chat-font", merged.font + "px");
  root.style.setProperty("--surface", merged.background);
  cancelAnimationFrame(appearanceFrame);
  if (merged.background !== lastNativeAppearance) {
    appearanceFrame = requestAnimationFrame(() => {
      lastNativeAppearance = merged.background;
      desktop("appearance", {background: merged.background});
    });
  }
  resizeInput();
}

function appearanceValues() {
  return {font: Number($("appearance-font").value),
    background: $("settings-appearance-page").elements.background.value};
}

function updateAppearanceLabels(value) {
  $("font-value").value = value.font + " px";
}

function fillAppearance(value) {
  $("appearance-font").value = value.font;
  $("settings-appearance-page").elements.background.value = value.background;
  updateAppearanceLabels(value);
}

function restoreAppearance() {
  if (appearanceDirty && config) applyAppearance(config.preferences.appearance);
  appearanceDirty = false;
}

function syncDisplayPreferences(prefs) {
  config.preferences = prefs;
  if (!appearanceDirty) {
    applyAppearance(prefs.appearance);
    if ($("settings").open) fillAppearance({...defaults, ...prefs.appearance});
  }
  if ($("settings").open) renderShortcutList();
  controls();
}

$("settings-appearance-page").oninput = () => {
  appearanceDirty = true;
  const values = appearanceValues();
  updateAppearanceLabels(values);
  applyAppearance(values);
};
$("appearance-default").onclick = () => {
  fillAppearance(defaults);
  $("settings-appearance-page").dispatchEvent(new Event("input"));
};
$("settings-appearance-page").onsubmit = async event => {
  event.preventDefault();
  try {
    const saved = await api("preferences", {name: "appearance", value: appearanceValues()});
    appearanceDirty = false;
    syncDisplayPreferences(saved);
    settingNote("已保存外观");
  } catch (error) { settingNote(error.message, true); }
};

function setSettingsPage(page) {
  for (const button of document.querySelectorAll(".settings-tabs button")) {
    const active = button.dataset.page === page;
    if (active) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
    $("settings-" + button.dataset.page + "-page").hidden = !active;
  }
  settingNote();
  document.querySelector(".settings-scroll").scrollTop = 0;
  if (page === "appearance") fillAppearance(appearanceDirty ? appearanceValues() : {...defaults, ...config.preferences.appearance});
  if (page === "shortcuts") renderShortcutList();
}

for (const tab of document.querySelectorAll(".settings-tabs button")) tab.onclick = () => setSettingsPage(tab.dataset.page);

function quickChips() {
  const box = $("quick-chips");
  if (!config || run || newDialogue || promptBox.value || uploading() || draw || !activeModel() || (!quotes.length && !added.length)) {
    box.hidden = true;
    return;
  }
  const text = !!(quotes.length || added.some(item => item.text));
  const image = added.some(item => item.image);
  const list = (config.preferences.shortcuts || []).filter(item =>
    (text && item.scene !== "image") || (image && item.scene !== "text"));
  box.hidden = !list.length;
  box.replaceChildren(...list.map(item => tool(item.name, () => send(null, {
    shortcut: true, question: item.prompt, offline: item.offline,
  }))));
}

function editShortcut(item) {
  if (!$("shortcut-editor").hidden) return settingNote("请先保存或取消正在编辑的快捷指令。", true);
  editedShortcut = item;
  $("shortcut-name").value = item?.name || "";
  $("shortcut-prompt").value = item?.prompt || "";
  $("shortcut-scene").value = item?.scene || "both";
  $("shortcut-offline").checked = item?.offline ?? true;
  $("shortcut-editor").hidden = false;
  $("shortcut-name").focus();
  $("shortcut-editor").scrollIntoView({block: "nearest"});
  settingNote();
}

function renderShortcutList() {
  const list = $("shortcut-list");
  const shortcuts = config.preferences.shortcuts || [];
  list.replaceChildren(...shortcuts.map((item, index) => settingsRow(
    item.name, index, shortcuts.length, () => editShortcut(item),
    direction => moveShortcut(index, direction),
    () => saveShortcuts(shortcuts.filter(value => value.id !== item.id), false)
  )));
}

async function saveShortcuts(values, finishEditing = true) {
  try {
    const prefs = await api("preferences", {name: "shortcuts", value: values, previous: config.preferences.shortcuts});
    if (finishEditing) $("shortcut-editor").hidden = true;
    syncDisplayPreferences(prefs);
    settingNote("已保存快捷指令");
  } catch (error) { settingNote(error.message, true); }
}

function moveShortcut(index, direction) {
  const list = config.preferences.shortcuts.slice(), target = index + direction;
  if (target < 0 || target >= list.length) return;
  [list[index], list[target]] = [list[target], list[index]];
  saveShortcuts(list, false);
}

$("shortcut-add").onclick = () => editShortcut(null);
$("shortcut-cancel").onclick = () => { $("shortcut-editor").hidden = true; renderShortcutList(); settingNote(); };
$("shortcut-editor").onsubmit = event => {
  event.preventDefault();
  const list = config.preferences.shortcuts.slice();
  const index = editedShortcut ? list.findIndex(item => item.id === editedShortcut.id) : -1;
  if (editedShortcut && (!list[index] || ["name", "prompt", "offline", "scene"].some(key => editedShortcut[key] !== list[index][key])))
    return settingNote("这条指令已在其他窗口修改或删除，请取消编辑后重新选择。", true);
  const entry = {id: editedShortcut?.id || crypto.randomUUID(), name: $("shortcut-name").value,
    prompt: $("shortcut-prompt").value, scene: $("shortcut-scene").value, offline: $("shortcut-offline").checked};
  if (!entry.name.trim() || !entry.prompt.trim()) return settingNote("请输入显示名称和提示词。", true);
  if (index < 0) list.push(entry);
  else list[index] = entry;
  saveShortcuts(list);
};

const grip = $("input-grip");
grip.onpointerdown = event => {
  if (event.button !== 0) return;
  event.preventDefault();
  gripDrag = {origin: event.clientY, height: promptBox.getBoundingClientRect().height};
  grip.setPointerCapture(event.pointerId);
  grip.classList.add("dragging");
};
grip.onpointermove = event => {
  if (!gripDrag) return;
  inputHeight = Math.max(1, gripDrag.height + gripDrag.origin - event.clientY);
  resizeInput();
};
grip.onlostpointercapture = () => {
  gripDrag = null;
  grip.classList.remove("dragging");
};
grip.ondblclick = () => { inputHeight = 0; resizeInput(); };
window.addEventListener("resize", resizeInput);

function applyCollapsed(value) {
  document.body.classList.toggle("is-collapsed", value);
  const button = $("collapse");
  button.setAttribute("aria-pressed", String(value));
  button.querySelector("use").setAttribute("href", value ? "#icon-unfold" : "#icon-fold");
  button.title = value ? "展开窗口" : "收拢窗口";
  button.setAttribute("aria-label", button.title);
  if (!value) {
    resizeInput();
    const then = expandAction;
    expandAction = undefined;
    if (then) then();
  }
}

function toggleCollapsed() {
  const enabled = !document.body.classList.contains("is-collapsed");
  $("menu").open = false;
  if (!desktop("collapse", {enabled})) applyCollapsed(enabled);
}

function afterExpand(action) {
  if (!document.body.classList.contains("is-collapsed")) return action();
  expandAction = action;
  toggleCollapsed();
}

$("collapse").onclick = toggleCollapsed;
const toolbar = document.querySelector(".toolbar");
const isToolbarControl = target => target.closest("button, summary, details, select, input, a");
let toolbarPress;
toolbar.addEventListener("pointerdown", event => {
  if (event.button === 0 && !isToolbarControl(event.target))
    toolbarPress = {id: event.pointerId, x: event.clientX, y: event.clientY};
});
document.addEventListener("pointermove", event => {
  if (toolbarPress?.id !== event.pointerId || !(event.buttons & 1)) return;
  if (Math.hypot(event.clientX - toolbarPress.x, event.clientY - toolbarPress.y) < 4) return;
  toolbarPress = undefined;
  desktop("drag-window");
});
for (const event of ["pointerup", "pointercancel"])
  document.addEventListener(event, ({pointerId}) => {
    if (toolbarPress?.id === pointerId) toolbarPress = undefined;
  });
window.addEventListener("blur", () => { toolbarPress = undefined; });
toolbar.addEventListener("dblclick", event => {
  if (event.button === 0 && !isToolbarControl(event.target)) toggleCollapsed();
});
$("menu").querySelector("summary").addEventListener("click", event => {
  if (!document.body.classList.contains("is-collapsed")) return;
  event.preventDefault();
  afterExpand(() => { $("menu").open = true; });
});

function resetAfterHide() {
  inputHeight = 0;
  gripDrag = null;
  toolbarPress = undefined;
  expandAction = undefined;
  grip.classList.remove("dragging");
  applyCollapsed(false);
  $("menu").open = false;
  if (!$("history-drawer").hidden) closeHistory();
  if (!$("find-bar").hidden) closeFind();
}

start();

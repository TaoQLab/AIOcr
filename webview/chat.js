"use strict";

const $ = id => document.getElementById(id);
const promptBox = $("prompt"), transcript = $("transcript"), messages = $("messages"), drafts = $("drafts");
const model = $("model"), intensity = $("strength"), picker = $("files");
const added = [], quotes = [];
const receivedTitles = new Map();
let config, profiles, run, dialogueId, newDialogue, pinned = false, draw = false, quoteIntent = "", searchOverride;
let latestWake = 0, clipboardNumber = 0, revision = 0, statusTimeout, lastState;
let settingsState, editId, modelDirty = false, instructionsDirty = false, settingBusy = false;
const defaultPlaceholder = promptBox.placeholder;
const profileBases = {openai_responses: "https://api.openai.com/v1", openai_chat: "https://api.openai.com/v1",
  gemini: "https://generativelanguage.googleapis.com/v1beta", deepseek: "https://api.deepseek.com"};
const appTitle = "AI小窗";

function safeUrl(value) {
  try {
    const uri = new URL(value);
    return ["https:", "http:"].includes(uri.protocol) && !uri.username && !uri.password;
  } catch { return false; }
}

const md = window.markdownit({html: false, linkify: true});
const escapeHtml = md.utils.escapeHtml;
const math = {
  renderToString(value, opts) {
    try {
      return window.katex.renderToString(value.trim(), {
        ...opts, trust: false, throwOnError: true, strict: "ignore", maxExpand: 750, maxSize: 25,
      });
    } catch {
      return '<code class="math-fallback">' + escapeHtml(value.trim()) + "</code>";
    }
  },
};
md.use(window.texmath, {engine: math, delimiters: ["dollars", "brackets", "beg_end"]});
md.validateLink = imageLink;
md.renderer.rules.link_open = (tokens, index, options, _env, render) => {
  const token = tokens[index];
  if (!safeUrl(token.attrGet("href"))) token.attrs = token.attrs.filter(([name]) => name !== "href");
  return render.renderToken(tokens, index, options);
};
md.renderer.rules.table_open = () => '<div class="table-scroll" tabindex="0" aria-label="表格"><table>\n';
md.renderer.rules.table_close = () => "</table></div>\n";
md.renderer.rules.paragraph_open = (tokens, index, options, _env, render) => {
  const token = tokens[index];
  if (token.map) token.attrSet("data-lines", token.map.join(":"));
  return render.renderToken(tokens, index, options);
};
md.renderer.rules.image = (tokens, index) => {
  const token = tokens[index], alt = token.content || "查看图片", source = imageSource(token.attrGet("src"));
  return source ? imageMarkup(source, alt, source.startsWith("data:image/svg+xml")) : escapeHtml(alt);
};
const codeFence = md.renderer.rules.fence;
md.renderer.rules.fence = (tokens, index, options, env, render) => {
  const token = tokens[index], info = token.info.trim(), content = token.content.trim();
  const wrapped = content.match(/^\\\[([\s\S]*)\\\]$|^\$\$([\s\S]*)\$\$$|^\\\(([\s\S]*)\\\)$/);
  if (/^(math|latex|tex)$/i.test(info) || (!info && wrapped)) {
    return math.renderToString(wrapped ? wrapped.slice(1).find(value => value !== undefined) : content,
      {displayMode: true}) + "\n";
  }
  if (/^svg(?:\s|$)/i.test(info)) {
    const source = svgImage(content);
    if (source) return '<div class="reply-image">' + imageMarkup(source, "模型绘制的 SVG 图像", true) + '</div>' +
      '<details class="svg-source"><summary>SVG 源码</summary>' + codeFence(tokens, index, options, env, render) + "</details>\n";
  }
  return codeFence(tokens, index, options, env, render);
};

function desktop(op, extra = {}) {
  const host = window.chrome?.webview;
  if (!host) return false;
  host.postMessage({op, ...extra});
  return true;
}

function request(action, body, extra = {}) {
  const options = {headers: {"X-AskAI-UI": "1"}, cache: "no-store", ...extra};
  if (body !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  return fetch("api/" + action, options);
}

async function api(action, body) {
  const response = await request(action, body);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "小窗请求失败。");
  return result;
}

function note(text = "", error = false, duration = 0) {
  clearTimeout(statusTimeout);
  $("status").textContent = text;
  $("status").classList.toggle("error", error);
  $("status").hidden = !text;
  if (duration) statusTimeout = setTimeout(() => note(), duration);
}

function activeModel() { return profiles?.models.find(item => item.id === model.value); }
function searchEnabled() { return quoteIntent === "translate" ? searchOverride ?? false : config?.preferences.web_search !== false; }
function hasDraft() { return !!(promptBox.value.trim() || added.length || quotes.length); }
function uploading() { return added.some(item => item.uploading); }

function showDialogue(value) {
  dialogueId = value.dialogue;
  const title = receivedTitles.get(dialogueId) || value.title || appTitle;
  const label = $("window-title");
  if (label.textContent === title) return;
  label.textContent = label.title = title;
  document.title = title === appTitle ? title : title + " · " + appTitle;
  desktop("title", {value: title});
}

function startNewDialogue() {
  if (!newDialogue) {
    newDialogue = api("reset", {}).then(value => {
      renderDialogue([]);
      showDialogue(value);
      note();
    }).finally(() => { newDialogue = undefined; controls(); });
    controls();
  }
  return newDialogue;
}

function reportState(op = "state", extra = {}) {
  if (!config) return;
  const state = {busy: !!run, hasDraft: hasDraft(),
    overlay: $("preview").open || $("menu").open || $("settings").open || $("turn-editor").open ||
      !$("history-drawer").hidden || !$("find-bar").hidden};
  const marker = JSON.stringify(state);
  if (op === "state" && marker === lastState) return;
  lastState = marker;
  desktop(op, {...state, ...extra});
}

function controls() {
  model.disabled = !!run || !config;
  promptBox.disabled = !config;
  intensity.disabled = !!run || !activeModel() || draw;
  $("attach").disabled = !config;
  $("reset").disabled = !!run || !!newDialogue || !config;
  $("draw").disabled = !!run || !config;
  $("draw").setAttribute("aria-pressed", String(draw));
  $("pin").setAttribute("aria-pressed", String(pinned));
  $("search").disabled = !config || draw || activeModel()?.search === false;
  $("search").setAttribute("aria-pressed", String(searchEnabled() && !draw && activeModel()?.search !== false));
  const send = $("send");
  $("send-label").textContent = run ? "停止" : "发送";
  send.querySelector("use").setAttribute("href", run ? "#icon-stop" : "#icon-send");
  send.classList.toggle("stopping", !!run);
  send.disabled = !run && (!config || !!newDialogue || !activeModel() || uploading() || (!promptBox.value.trim() && !added.length));
  promptBox.placeholder = draw ? "描述想生成的图片…" : quotes.length ? "针对引用内容提问…" : defaultPlaceholder;
  quickChips();
  reportState();
}

function resizeInput() {
  promptBox.style.height = "auto";
  const style = getComputedStyle(promptBox);
  const min = parseFloat(style.lineHeight) + parseFloat(style.paddingTop) + parseFloat(style.paddingBottom);
  const tools = $("composer").offsetHeight - promptBox.offsetHeight;
  const available = Math.max(min, innerHeight - toolbar.offsetHeight - tools - 42);
  const height = Math.min(available, inputHeight ? Math.min(inputHeight, innerHeight * .61) : Math.min(142, promptBox.scrollHeight));
  promptBox.style.height = Math.max(min, height) + "px";
}

function preview(title, text, imageUrl, replyImage = false) {
  const body = $("preview-body");
  const actions = $("preview-actions");
  body.replaceChildren();
  actions.replaceChildren();
  actions.hidden = !replyImage;
  $("preview-title").textContent = title;
  if (imageUrl) {
    const img = document.createElement("img");
    img.alt = title;
    img.referrerPolicy = "no-referrer";
    img.onerror = () => { imageFailure(img, imageUrl, title); actions.hidden = true; };
    img.src = imageUrl;
    body.append(img);
    if (replyImage) imageActions(actions, imageUrl);
  } else {
    body.textContent = text;
  }
  if (!$("preview").open) $("preview").showModal();
  reportState();
}

function attachmentUrl(item) { return "media/attachment/" + encodeURIComponent(item.id); }

async function previewAttachment(item) {
  if (item.image) {
    preview(item.name, "", attachmentUrl(item));
  } else if (item.text) {
    try { preview(item.label || item.name, (await api("attachment-text/" + item.id)).text); }
    catch (error) { note(error.message, true); }
  }
}

function dropAttachment(item) {
  const index = added.indexOf(item);
  if (index >= 0) added.splice(index, 1);
  if (item.id) api("drop-attachment", {id: item.id}).catch(() => {});
}

function chip(label, open, remove, thumbnail) {
  const node = document.createElement("div");
  node.className = "draft";
  const title = document.createElement(open ? "button" : "span");
  title.title = label;
  if (open) { title.type = "button"; title.addEventListener("click", open); }
  if (thumbnail) {
    const img = document.createElement("img");
    img.alt = "";
    img.src = thumbnail;
    title.append(img);
  }
  const span = document.createElement("span");
  span.className = "name";
  span.textContent = label;
  title.append(span);
  const removeButton = document.createElement("button");
  removeButton.type = "button";
  removeButton.className = "remove";
  removeButton.textContent = "×";
  removeButton.setAttribute("aria-label", "移除" + label);
  removeButton.onclick = () => { remove(); renderDrafts(); note(); promptBox.focus(); };
  node.append(title, removeButton);
  drafts.append(node);
}

function renderDrafts() {
  drafts.replaceChildren();
  for (const item of quotes) {
    chip(("引用 · " + item.text.replace(/\s+/g, " ")).slice(0, 80),
      () => preview("引用原文", item.text), () => quotes.splice(quotes.indexOf(item), 1));
  }
  for (const item of added) {
    const open = !item.uploading && (item.image || item.text) ? () => previewAttachment(item) : null;
    chip(item.label || item.name, open, () => dropAttachment(item), item.image ? attachmentUrl(item) : null);
  }
  drafts.hidden = !drafts.childElementCount;
  controls();
  resizeInput();
}

function fits(size) {
  return added.length < config.count && added.reduce((sum, item) => sum + item.size, size) <= config.limit;
}

async function upload(file, name, label) {
  if (!config || !fits(file.size) || !file.size) {
    note("附件为空，或已达到附件数量和体积上限。", true);
    return;
  }
  const item = {name, label, size: file.size, uploading: true};
  added.push(item);
  revision++;
  renderDrafts();
  try {
    const response = await fetch("api/attachments", {
      method: "POST", headers: {"X-AskAI-UI": "1", "Content-Type": "application/octet-stream",
        "X-AskAI-Filename": encodeURIComponent(name)}, body: file,
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error);
    if (added.includes(item)) Object.assign(item, result, {uploading: false});
    else await api("drop-attachment", {id: result.id});
  } catch (error) {
    dropAttachment(item);
    note(error.message || "附件读取失败。", true);
  } finally {
    renderDrafts();
  }
}

function addFiles(files, clipboard = false) {
  if (!config) return;
  for (const file of files) {
    const rawExt = file.name.slice(file.name.lastIndexOf(".")).toLowerCase();
    let name = file.name;
    if (clipboard && file.type.startsWith("image/") && (!file.name || /^(image|clipboard|blob)(\.[a-z0-9]+)?$/i.test(file.name))) {
      const ext = config.images.includes(rawExt) ? rawExt : ".png";
      name = "粘贴图片-" + (++clipboardNumber) + ext;
    }
    if (!config.extensions.some(ext => name.toLowerCase().endsWith(ext))) note("此文件类型暂不支持。", true);
    else upload(file, name);
  }
  promptBox.focus();
}

async function applyContext(context, seq) {
  if (!context || !config) return;
  if (seq && seq <= latestWake) { reportState("applied", {seq, inputReady: false}); return; }
  if (seq) latestWake = seq;
  const editingTurn = $("turn-editor").open && $("turn-question").value !== turns.get(selectedTurn)?.entry.question;
  const editingSettings = $("settings").open && (modelDirty || instructionsDirty || appearanceDirty || settingBusy || !$("shortcut-editor").hidden);
  if (context.newConversation && (run || editingTurn || editingSettings)) {
    desktop("fork-wake", {seq});
    return;
  }
  if ((context.newConversation && messages.childElementCount) || newDialogue) {
    try { await startNewDialogue(); }
    catch (error) {
      note(error.message, true);
      if (context.newConversation && desktop("fork-wake", {seq})) return;
    }
  }
  if (context.newConversation) {
    model.value = profiles.default;
    updateIntensity();
    quoteIntent = "";
    searchOverride = undefined;
    if (!$("find-bar").hidden) closeFind();
    if (!$("history-drawer").hidden) closeHistory();
    for (const id of ["preview", "turn-editor", "settings"]) if ($(id).open) $(id).close();
  }
  if (context.quote || context.question || context.attachments?.length) revision++;
  if (context.quote) quotes.push({text: context.quote});
  for (const item of context.attachments || []) {
    if (fits(item.size)) added.push(item);
    else api("drop-attachment", {id: item.id}).catch(() => {});
  }
  if (context.intent === "translate") { quoteIntent = "translate"; searchOverride = undefined; }
  if (context.question && !promptBox.value.trim()) { promptBox.value = context.question; resizeInput(); }
  if (context.notice) note(context.notice, true);
  renderDrafts();
  if (context.intent === "settings") openSettings();
  else promptBox.focus({preventScroll: true});
  if (seq) reportState("applied", {seq, inputReady: document.activeElement === promptBox});
}

function bubble(who, kind) {
  const item = document.createElement("article");
  item.className = "message " + kind;
  const label = document.createElement("div");
  label.className = "speaker";
  label.textContent = who;
  if (kind === "assistant") label.prepend(icon("bot"));
  else label.hidden = true;
  const body = document.createElement("div");
  body.className = kind === "assistant" ? "answer stream-text" : "body";
  item.append(label, body);
  messages.append(item);
  return {item, label, body};
}

function sentMessage(snapshot) {
  const sent = bubble("你", "user");
  if (snapshot.quote) {
    const summary = document.createElement("div");
    summary.className = "quote-summary";
    const text = snapshot.quote.replace(/\s+/g, " ").trim();
    summary.textContent = "引用 · " + text.slice(0, 90) + (text.length > 90 ? "…" : "");
    sent.body.append(summary);
  }
  sent.body.append(document.createTextNode(snapshot.question));
  if (snapshot.files.length) {
    const meta = document.createElement("div");
    meta.className = "sent-attachments";
    meta.textContent = snapshot.files.map(item => item.label || item.name).join("、");
    sent.body.append(meta);
  }
  return sent;
}

function appendStatus(reply, text) {
  const footer = document.createElement("div");
  footer.className = "answer-meta";
  footer.textContent = text;
  reply.item.append(footer);
}

function mountSources(body, result) {
  const sources = new Map((result.sources || []).filter(source => safeUrl(source.url)).map(source => [source.id, source]));
  const lines = [0];
  let offset = 0;
  for (const char of result.text || "") { if (char === "\n") lines.push(offset + 1); offset++; }
  const paragraphs = Array.from(body.querySelectorAll("p[data-lines]"));
  const marks = new Set();
  for (const mark of result.citations || []) {
    const source = sources.get(mark.id);
    const paragraph = paragraphs.find(node => {
      const [first, last] = node.dataset.lines.split(":").map(Number);
      return mark.end > lines[first] && mark.end <= (lines[last] ?? offset);
    });
    if (!source || !paragraph) continue;
    const key = paragraph.dataset.lines + ":" + mark.id;
    if (marks.has(key)) continue;
    marks.add(key);
    const link = document.createElement("a");
    link.className = "inline-citation";
    link.textContent = "[" + mark.id + "]";
    link.href = source.url;
    link.title = source.title || source.url;
    paragraph.append(link);
  }
  if (sources.size) {
    const details = document.createElement("details");
    details.className = "source-list";
    const summary = document.createElement("summary");
    summary.textContent = "来源 · " + sources.size;
    const domains = [...new Set([...sources.values()].map(s => new URL(s.url).hostname.replace(/^www\./, "")))];
    for (const domain of domains.slice(0, 3)) {
      const label = document.createElement("span");
      label.className = "source-chip";
      label.textContent = domain;
      summary.append(label);
    }
    const list = document.createElement("ul");
    for (const source of sources.values()) {
      const li = document.createElement("li"), link = document.createElement("a");
      link.href = source.url;
      link.textContent = "[" + source.id + "] " + (source.title || source.url);
      li.append(link);
      list.append(li);
    }
    details.append(summary, list);
    body.append(details);
  }
  if (/^[a-f0-9]{32}$/.test(result.suggestions || "")) {
    const frame = document.createElement("iframe");
    frame.className = "google-suggestions";
    frame.title = "Google 搜索建议";
    frame.setAttribute("sandbox", "allow-popups allow-popups-to-escape-sandbox");
    frame.src = "suggestions/" + result.suggestions;
    body.append(frame);
  }
}

function follow() {
  return transcript.scrollHeight - transcript.clientHeight - transcript.scrollTop < 40;
}

function flushText(job) {
  if (job.frame) cancelAnimationFrame(job.frame);
  job.frame = 0;
  if (job.buffer) {
    const scroll = follow();
    job.node.appendData(job.buffer);
    job.buffer = "";
    if (scroll) transcript.scrollTop = transcript.scrollHeight;
  }
}

function renderReply(reply, result) {
  reply.body.classList.remove("stream-text");
  reply.body.innerHTML = md.render(result.text || "");
  mountReplyImages(reply.body, result);
  mountSources(reply.body, result);
  if (result.complete === false) appendStatus(reply, result.stopped ? "已停止" : "回复未完成");
  decorateCopies(reply.body);
  reply.raw = result.text || "";
}

function complete(job, result) {
  const scroll = follow();
  flushText(job);
  renderReply(job.reply, result);
  enableReplyActions(job.reply);
  if (scroll) transcript.scrollTop = transcript.scrollHeight;
  refreshFind();
}

async function readEvents(response, callback) {
  if (!response.ok) throw new Error((await response.json()).error || "请求失败。");
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let rest = "";
  let data = [], kind = "";
  try {
    for (;;) {
      const part = await reader.read();
      rest += decoder.decode(part.value, {stream: !part.done});
      for (let index; (index = rest.indexOf("\n")) >= 0;) {
        const line = rest.slice(0, index).replace(/\r$/, "");
        rest = rest.slice(index + 1);
        if (line.startsWith("event:")) kind = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
        else if (!line) {
          if (data.length) callback(kind, JSON.parse(data.join("\n")));
          data = [];
          kind = "";
        }
      }
      if (part.done) break;
    }
  } finally { reader.releaseLock(); }
}

function stop() {
  const job = run;
  if (!job || job.finished) return;
  job.stopping = true;
  api("stop", {request_id: job.id}).catch(() => {});
  job.abort.abort();
  flushText(job);
  appendStatus(job.reply, "已停止");
  job.reply.raw = job.node.data;
  enableReplyActions(job.reply);
  job.finished = true;
  note("已停止", false, 1500);
}

async function send(event, action = null) {
  event?.preventDefault();
  const branch = !!(action?.edit || action?.retry);
  if (run || newDialogue || (!branch && uploading())) return;
  if (!branch && !action?.shortcut && $("send").disabled) return;
  const chosen = activeModel();
  if (!chosen) return;
  const snapshot = {
    model: chosen.id, question: action?.question ?? promptBox.value, quote: branch ? "" : quotes.map(entry => entry.text).join("\n\n"),
    quotes: branch ? [] : quotes.splice(0), files: branch ? [] : added.splice(0), intent: quoteIntent,
    override: searchOverride, web_search: action?.offline ? false : searchEnabled(),
    mode: action?.shortcut ? "chat" : draw ? "image" : "chat", strength: intensity.value,
  };
  const before = revision;
  if (!branch) {
    quoteIntent = "";
    searchOverride = undefined;
    promptBox.value = "";
    resizeInput();
  }
  const sent = branch ? null : sentMessage(snapshot);
  const reply = bubble(snapshot.mode === "image" ? "OpenAI 生图" : chosen.name, "assistant");
  const node = document.createTextNode("");
  reply.body.append(node);
  const job = {id: crypto.randomUUID(), abort: new AbortController(), reply, node, frame: 0, buffer: ""};
  run = job;
  renderDrafts();
  transcript.scrollTop = transcript.scrollHeight;
  note(snapshot.mode === "image" ? "正在生成图片…" : "正在等待回复…");
  try {
    const response = await request("ask", {
      request_id: job.id, model: snapshot.model, question: snapshot.question, quote: snapshot.quote,
      attachments: snapshot.files.map(item => item.id), intent: snapshot.intent,
      web_search: snapshot.web_search, mode: snapshot.mode, strength: snapshot.strength,
      edit: action?.edit, retry: action?.retry,
    }, {signal: job.abort.signal});
    await readEvents(response, (event, value) => {
      if (job.finished) return;
      if (event === "turn") {
        streamTurn(job, sent, value);
      } else if (event === "delta") {
        job.buffer += value.text;
        if (!job.frame) job.frame = requestAnimationFrame(() => flushText(job));
        if ($("status").textContent) note();
      } else if (event === "finish") {
        job.finished = true;
        complete(job, value);
        if (receivedTitles.has(dialogueId)) showDialogue({dialogue: dialogueId});
        note();
      } else if (event === "stopped") {
        job.finished = true;
        flushText(job);
        appendStatus(job.reply, "已停止");
        job.reply.raw = job.node.data;
        enableReplyActions(job.reply);
      } else if (event === "error") throw new Error(value.error);
    });
    if (!job.finished) throw new Error("回复连接提前结束。");
  } catch (error) {
    if (!job.stopping) {
      job.abort.abort();
      api("stop", {request_id: job.id}).catch(() => {});
      flushText(job);
      if (job.node.data || job.reply.entry) {
        appendStatus(job.reply, "回复未完成");
        job.reply.raw = job.node.data;
        enableReplyActions(job.reply);
      }
      else {
        job.reply.item.remove();
        if (!branch && revision === before && !hasDraft()) {
          sent?.item.remove();
          quotes.push(...snapshot.quotes);
          added.push(...snapshot.files);
          promptBox.value = snapshot.question;
          quoteIntent = snapshot.intent;
          searchOverride = snapshot.override;
          resizeInput();
        } else if (sent) {
          sent.label.hidden = false;
          sent.label.textContent = "发送失败";
        }
      }
      note(error.message, true);
    }
  } finally {
    flushText(job);
    run = null;
    renderDrafts();
    syncTurnNav();
  }
}

function refreshModels() {
  const selected = model.value;
  const firstChanged = model.options[0]?.value !== profiles.default;
  model.replaceChildren();
  for (const item of profiles.models) model.add(new Option(item.name, item.id));
  const keepSelection = !(firstChanged && !messages.childElementCount && !run)
    && profiles.models.some(item => item.id === selected);
  model.value = keepSelection ? selected : profiles.default;
  updateIntensity();
}

function updateIntensity() {
  const item = activeModel();
  model.title = item?.name || "模型";
  $("compact-model").textContent = model.title.replace(/^OpenAI\s+(?=GPT)/i, "");
  intensity.options[0].disabled = item?.minimum === "low";
  intensity.value = item ? item.strength : "low";
  if (intensity.value === "none" && intensity.options[0].disabled) intensity.value = "low";
  controls();
}

async function changePreference(name, value) {
  try {
    const saved = await api("preferences", {name, value});
    config.preferences[name] = saved[name];
  } catch (error) { note(error.message, true); }
  controls();
}

function settingNote(text = "", error = false) {
  const status = $("settings-status");
  status.textContent = text;
  status.hidden = !text;
  status.classList.toggle("error", error);
}

function renderSettings() {
  const list = $("settings-models");
  list.replaceChildren(...settingsState.models.map((item, index) => settingsRow(
    item.name, index, settingsState.models.length, () => editModel(item),
    direction => saveSetting("move", {id: item.id, direction}), () => confirmDelete(item.id)
  )));
  if (!instructionsDirty) {
    $("global-instructions").value = settingsState.instructions;
    $("global-enabled").checked = settingsState.instructions_enabled;
  }
}

function confirmDelete(id) {
  const row = Array.from($("settings-models").children).find((node, index) => settingsState.models[index]?.id === id);
  if (!row) return;
  const action = row.lastElementChild;
  action.classList.add("confirm");
  action.textContent = "确认删除";
  action.onclick = () => saveSetting("delete", {id});
  action.onblur = () => {
    action.classList.remove("confirm");
    action.replaceChildren(icon("delete"));
    action.onclick = () => confirmDelete(id);
  };
}

function editModel(item, focus = true) {
  if (modelDirty) {
    settingNote("请先保存或取消正在编辑的模型。", true);
    $("model-editor").scrollIntoView({block: "nearest"});
    return;
  }
  editId = item?.id || "";
  $("model-editor").hidden = false;
  $("profile-name").value = item?.name || "";
  $("profile-model").value = item?.model || "";
  $("profile-protocol").value = item?.protocol || "openai_chat";
  $("profile-base").value = item?.base_url || profileBases.openai_chat;
  $("profile-key").value = "";
  $("profile-key").placeholder = item?.has_key ? "已配置 · 留空保留" : "可留空复用同协议同主机的 Key";
  $("profile-vision").checked = item?.vision ?? false;
  $("profile-search").checked = item?.search ?? false;
  $("profile-minimum").value = item?.minimum || "low";
  $("profile-rounds").value = item?.history_rounds || 30;
  $("profile-chat-effort").checked = item?.chat_effort ?? false;
  $("chat-effort-label").hidden = $("profile-protocol").value !== "openai_chat";
  $("profile-instructions").value = item?.instructions || "";
  if (focus) {
    $("profile-name").focus();
    $("model-editor").scrollIntoView({block: "start"});
    settingNote();
  }
}

function closeModelEditor() {
  modelDirty = false;
  editId = "";
  $("profile-key").value = "";
  $("model-editor").hidden = true;
}

function modelFields() {
  return {
    name: $("profile-name").value, model: $("profile-model").value, protocol: $("profile-protocol").value,
    base_url: $("profile-base").value, key: $("profile-key").value, vision: $("profile-vision").checked,
    search: $("profile-search").checked, minimum: $("profile-minimum").value,
    chat_effort: $("profile-chat-effort").checked, instructions: $("profile-instructions").value,
    history_rounds: $("profile-rounds").valueAsNumber,
  };
}

async function saveSetting(action, data, success = "已保存") {
  if (settingBusy) return;
  settingBusy = true;
  try {
    const updated = await api("settings", {action, revision: settingsState.revision, ...data});
    profiles = settingsState = updated;
    if (action === "instructions") instructionsDirty = false;
    if (action === "add" || action === "edit" || (action === "delete" && data.id === editId)) closeModelEditor();
    refreshModels();
    renderSettings();
    settingNote(success);
  } catch (error) { settingNote(error.message, true); }
  finally { settingBusy = false; }
}

async function openSettings() {
  try {
    if ($("settings").open) return;
    settingsState = await api("settings");
    instructionsDirty = false;
    closeModelEditor();
    $("shortcut-editor").hidden = true;
    renderSettings();
    setSettingsPage("models");
    if (!$("settings").open) $("settings").showModal();
    reportState();
  } catch (error) { note(error.message, true); }
}

async function refreshSettings() {
  try {
    const [models, preferences] = await Promise.all([api("settings"), api("preferences")]);
    profiles = models;
    syncDisplayPreferences(preferences);
    refreshModels();
    if ($("settings").open && !modelDirty && !instructionsDirty && !settingBusy) {
      settingsState = profiles;
      if (editId) {
        const edited = profiles.models.find(item => item.id === editId);
        if (edited) editModel(edited, false);
        else closeModelEditor();
      }
      renderSettings();
    }
  } catch (error) { note(error.message, true); }
}

$("composer").addEventListener("submit", send);
$("send").addEventListener("click", event => {
  if (!run) return;
  event.preventDefault();
  stop();
});
$("attach").onclick = () => picker.click();
picker.onchange = () => { addFiles(picker.files); picker.value = ""; };
promptBox.addEventListener("input", () => { revision++; resizeInput(); controls(); });
promptBox.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
    event.preventDefault();
    if (!run) $("composer").requestSubmit();
  }
});
document.addEventListener("paste", event => {
  if (!config || $("preview").open || $("settings").open) return;
  const files = Array.from(event.clipboardData?.files || []);
  if (files.length) {
    event.preventDefault();
    addFiles(files, true);
  } else if (event.target === promptBox) {
    const text = event.clipboardData?.getData("text/plain") || "";
    const length = Array.from(text).length;
    if (length > 600) {
      event.preventDefault();
      upload(new Blob([text], {type: "text/plain"}), "粘贴文本.txt", "粘贴文本 (" + length + "字)");
    }
  }
});
document.addEventListener("dragover", event => {
  if (event.dataTransfer?.types.includes("Files")) {
    event.preventDefault();
    document.body.classList.add("dragging");
    event.dataTransfer.dropEffect = "copy";
  }
});
document.addEventListener("dragleave", event => {
  if (!event.relatedTarget) document.body.classList.remove("dragging");
});
document.addEventListener("drop", event => {
  document.body.classList.remove("dragging");
  if (event.dataTransfer?.types.includes("Files")) {
    event.preventDefault();
    if (!$("settings").open && !$("preview").open) addFiles(event.dataTransfer.files);
  }
});
transcript.addEventListener("click", event => {
  const anchor = event.target.closest("a[href]");
  if (anchor) {
    event.preventDefault();
    if (safeUrl(anchor.href)) desktop("source", {value: anchor.href});
  }
});
model.onchange = () => { updateIntensity(); promptBox.focus(); };
intensity.onchange = async () => {
  promptBox.focus();
  try {
    profiles = await api("settings", {action: "strength", id: model.value, strength: intensity.value});
    updateIntensity();
  } catch (error) { note(error.message, true); updateIntensity(); }
};
$("pin").onclick = () => { pinned = !pinned; desktop("pin", {enabled: pinned}); controls(); };
$("draw").onclick = () => { draw = !draw; controls(); promptBox.focus(); };
$("search").onclick = () => {
  if (!config) return;
  promptBox.focus();
  if (quoteIntent === "translate") { searchOverride = !searchEnabled(); controls(); }
  else changePreference("web_search", !searchEnabled());
};
$("reset").onclick = () => afterExpand(async () => {
  try {
    await startNewDialogue();
    promptBox.focus();
  } catch (error) { note(error.message, true); }
});
$("new-window").onclick = () => { $("menu").open = false; desktop("new-window"); };
$("settings-button").onclick = () => afterExpand(() => { $("menu").open = false; openSettings(); });
$("close-window").onclick = () => desktop("close");
$("exit").onclick = () => { $("menu").open = false; desktop("exit"); };
$("add-model").onclick = () => editModel(null);
$("model-cancel").onclick = () => { closeModelEditor(); settingNote(); };
$("model-editor").oninput = () => { modelDirty = true; };
$("global-editor").oninput = () => { instructionsDirty = true; };
$("clear-instructions").onclick = () => {
  $("global-instructions").value = "";
  instructionsDirty = true;
  $("global-instructions").focus();
};
$("profile-protocol").onchange = () => {
  const protocol = $("profile-protocol").value;
  $("profile-base").value = profileBases[protocol];
  $("profile-key").value = "";
  $("chat-effort-label").hidden = protocol !== "openai_chat";
  if (protocol !== "openai_chat") $("profile-chat-effort").checked = false;
  modelDirty = true;
};
$("model-editor").onsubmit = event => {
  event.preventDefault();
  saveSetting(editId ? "edit" : "add", {id: editId, model: modelFields()});
};
$("global-editor").onsubmit = event => {
  event.preventDefault();
  saveSetting("instructions", {text: $("global-instructions").value, enabled: $("global-enabled").checked}, "已保存指令");
};
$("test-connection").onclick = async () => {
  $("test-connection").disabled = true;
  settingNote("正在测试连接…");
  try {
    await api("test-connection", {id: editId, model: modelFields()});
    settingNote("连接成功");
  } catch (error) { settingNote(error.message, true); }
  finally { $("test-connection").disabled = false; }
};

document.addEventListener("keydown", event => {
  if (event.isComposing || event.keyCode === 229) return;
  if (event.ctrlKey && event.shiftKey && event.key.toLowerCase() === "n") {
    event.preventDefault();
    desktop("new-window");
    return;
  }
  if (event.ctrlKey && event.key.toLowerCase() === "f" && !$("settings").open && !$("preview").open && !$("turn-editor").open) {
    event.preventDefault();
    afterExpand(openFind);
    return;
  }
  if (event.key !== "Escape") return;
  if ($("preview").open) { event.preventDefault(); $("preview").close(); }
  else if ($("settings").open) { event.preventDefault(); $("settings").close(); }
  else if ($("turn-editor").open) { event.preventDefault(); $("turn-editor").close(); }
  else if ($("menu").open) { event.preventDefault(); $("menu").open = false; }
  else if (!$("find-bar").hidden) { event.preventDefault(); closeFind(); }
  else if (!$("history-drawer").hidden) { event.preventDefault(); closeHistory(); }
  else if (run) { event.preventDefault(); stop(); }
  else if (!pinned) { event.preventDefault(); desktop("hide"); }
});
for (const id of ["preview", "settings", "turn-editor"]) $(id).addEventListener("close", () => {
  if (id === "preview") {
    $("preview-body").replaceChildren();
    $("preview-actions").replaceChildren();
    $("preview-actions").hidden = true;
  }
  if (id === "settings") {
    closeModelEditor();
    restoreAppearance();
    promptBox.focus();
  }
  reportState();
});
$("menu").addEventListener("toggle", () => reportState());
document.addEventListener("pointerdown", event => {
  if (!event.target.closest("#menu")) $("menu").open = false;
});

async function start() {
  try {
    try {
      config = await api("setup");
    } catch (error) {
      // Retry only a failed local read. Never replay a submitted question.
      if (!(error instanceof TypeError)) throw error;
      await new Promise(resolve => setTimeout(resolve, 120));
      config = await api("setup");
    }
    profiles = config.profiles;
    showDialogue(config);
    applyAppearance(config.preferences.appearance);
    pinned = config.preferences.topmost === true;
    picker.accept = config.extensions.join(",");
    refreshModels();
    window.chrome?.webview?.addEventListener?.("message", event => {
      const data = event.data;
      if (data?.op === "wake") applyContext(data.context, data.seq);
      if (data?.op === "window") { pinned = data.pinned === true; controls(); }
      if (data?.op === "presented") {
        promptBox.focus({preventScroll: true});
        desktop("presented-ready", {inputReady: document.activeElement === promptBox});
      }
      if (data?.op === "settings-changed") refreshSettings();
      if (data?.op === "hidden") resetAfterHide();
      if (data?.op === "collapsed") applyCollapsed(data.enabled);
      if (data?.op === "title") {
        receivedTitles.set(data.dialogue, data.value);
        if (receivedTitles.size > 32) receivedTitles.delete(receivedTitles.keys().next().value);
        if (data.dialogue === dialogueId && (!run || run.finished)) showDialogue({dialogue: dialogueId});
      }
      if (data?.op === "notice") note(data.text, data.error, data.error ? 0 : 1500);
    });
    promptBox.focus();
    reportState("ready");
  } catch {
    note("小窗连接失败，请重新打开。", true);
  }
}

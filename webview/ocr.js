"use strict";

(() => {
  const $ = id => document.getElementById(id);
  const toolbar = document.querySelector(".toolbar");
  const editor = $("source-editor"), preview = $("preview"), model = $("ocr-model");
  const temporary = $("temporary"), settings = $("settings");
  const paper = $("paper");
  const modeNames = {text_formula: "文字+公式", latex: "纯 LaTeX 公式", markdown: "结构化 Markdown"};
  const copiedLabels = {plain: "已复制纯文本", markdown: "已复制 Markdown", latex: "已复制 LaTeX",
    word: "已复制 Word 格式", mathtype: "已复制 MathType 格式"};
  const bridge = window.chrome?.webview;
  const desktop = (op, fields = {}) => bridge?.postMessage({op, ...fields});
  let setup = null, session = "", mode = "text_formula", view = "source", editing = false, job = null, pinned = false;
  let source = "", original = "", originalDisplay = "", translated = "", bilingual = null;
  let focusedRange = null, queuedWake = null, promptMode = "", renderVersion = 0, setupVersion = 0;
  let selectedEquation = null, copyingMathType = false;
  let composing = false, localModel = "", findIndex = -1;
  let modelSaves = Promise.resolve(), modelChange = 0, loading = false;
  let history = new Map();

  async function api(name, data) {
    const headers = {"X-AskAI-UI": "1"};
    const options = {headers, cache: "no-store"};
    if (data !== undefined) {
      options.method = "POST";
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(data);
    }
    const response = await fetch("api/" + name, options);
    const result = await response.json();
    if (!response.ok || result.error) throw new Error(result.error || "操作失败，请重试。");
    return result;
  }

  async function stream(name, data, active, delta) {
    const response = await fetch("api/" + name, {
      method: "POST", cache: "no-store", signal: active.abort.signal,
      headers: {"X-AskAI-UI": "1", "Content-Type": "application/json", Accept: "text/event-stream"},
      body: JSON.stringify(data),
    });
    if (!response.ok) throw new Error((await response.json()).error || "OCR 请求失败。");
    const reader = response.body.getReader(), decoder = new TextDecoder();
    let remaining = "";
    try {
      for (;;) {
        const {value, done} = await reader.read();
        remaining += decoder.decode(value, {stream: !done});
        for (let end; (end = remaining.indexOf("\n\n")) >= 0;) {
          const frame = remaining.slice(0, end).split("\n");
          remaining = remaining.slice(end + 2);
          const kind = frame.find(line => line.startsWith("event: "))?.slice(7);
          const result = JSON.parse(frame.filter(line => line.startsWith("data: ")).map(line => line.slice(6)).join("\n"));
          if (kind === "delta") delta(result.text);
          if (kind === "error") throw new Error(result.error || "OCR 处理中断。");
          if (kind === "finish") return result;
        }
        if (done) throw new Error("OCR 回复提前结束，请重试。");
      }
    } finally { await reader.cancel().catch(() => {}); }
  }

  function note(message, error = false) {
    $("status").textContent = message;
    $("status").title = message;
    $("status").dataset.error = String(error);
    $("status").dataset.ok = String(!error && /^(已|识别完成|翻译完成)/.test(message) && message !== "已取消");
  }

  function comparison(left, right, pure) {
    const display = text => pure && !/\$|\\\[|\\\(/.test(text) ? "$$\n" + text + "\n$$" : text;
    return "## 原文\n\n" + display(left) + "\n\n## 译文\n\n" + display(right);
  }

  function body() {
    if (job?.draft !== undefined) return job.draft;
    if (view === "source") return source;
    if (view === "translated") return translated;
    return bilingual ?? comparison(source, translated, mode === "latex");
  }

  function contentMode() {
    if (job?.draft !== undefined) return job.draftMode;
    return view !== "bilingual" && mode === "latex" ? "latex" : "";
  }

  function stateChanged() {
    desktop("state", {busy: !!job || copyingMathType, hasDraft: !!source,
      overlay: settings.open || temporary.open || $("delete-model-dialog").open});
  }

  function controls() {
    const hasText = !!body().trim();
    model.disabled = !setup?.ocr.models.length;
    $("recognize").disabled = !session || !setup?.ocr.models.length;
    $("translate").disabled = !source.trim() || !!job;
    $("copy").disabled = !hasText || copyingMathType;
    for (const item of toolbar.querySelectorAll("[data-recognize]")) item.disabled = $("recognize").disabled;
    for (const item of toolbar.querySelectorAll("[data-translate]")) item.disabled = $("translate").disabled;
    for (const item of toolbar.querySelectorAll("[data-format], [data-save]")) item.disabled = !hasText || !!job;
    for (const item of document.querySelectorAll("[data-view], #source-mode, #preview-mode, #replace-all, #replace-current"))
      item.disabled = !!job;
    for (const item of document.querySelectorAll("[data-copy], [data-formula-copy]")) item.disabled = !hasText || copyingMathType;
    toolbar.querySelector('[data-ask="text"]').disabled = !hasText;
    toolbar.querySelector('[data-ask="images"]').disabled = !session;
    const empty = !hasText && document.activeElement !== preview;
    $("empty-label").textContent = !setup ? (loading ? "正在连接小窗…" : "暂时无法读取本机配置")
      : job ? "正在等待首段结果…" : session ? "可用「重识」再次识别这张截图" : "从 Quicker 取图开始识别";
    $("retry-setup").hidden = !!setup || loading;
    $("settings-button").disabled = !setup;
    $("empty").hidden = editing || !empty;
    preview.hidden = editing || empty;
    preview.contentEditable = job ? "false" : "true";
    editor.readOnly = !!job;
    editor.hidden = !editing;
    $("preview-mode").setAttribute("aria-pressed", String(!editing));
    $("source-mode").setAttribute("aria-pressed", String(editing));
    $("mode-badge").textContent = job ? job.kind === "recognize" ? modeNames[job.mode] : "翻译中"
      : view === "source" ? modeNames[mode] : view === "translated" ? "译文" : "双语对照";
    $("translation-views").hidden = !translated.trim();
    for (const button of $("translation-views").querySelectorAll("[data-view]"))
      button.setAttribute("aria-pressed", String(button.dataset.view === view));
  }

  function useSetup(value) {
    ++setupVersion;
    const welcome = $("first-setup");
    if (welcome) {
      const usable = value.ocr.models.some(item => item.available);
      if (usable && !setup?.ocr.models.some(item => item.available)) localModel = "";
      welcome.hidden = usable;
    }
    setup = value;
    model.replaceChildren(...value.ocr.models.map(item => new Option(item.name, item.id)));
    model.value = value.ocr.models.some(item => item.id === localModel) ? localModel : value.ocr.model;
    localModel = model.value;
    setup.ocr.model = localModel;
    model.title = model.selectedOptions[0]?.text || "AI 模型";
    document.documentElement.style.setProperty("--surface", value.appearance.background);
    desktop("appearance", {background: value.appearance.background});
    panel.sync();
    controls();
  }

  async function refresh(initial = false) {
    const previous = setupVersion;
    try {
      let value;
      try { value = await api("setup"); }
      catch (error) {
        if (!initial || !(error instanceof TypeError)) throw error;
        await new Promise(resolve => setTimeout(resolve, 120));
        value = await api("setup");
      }
      if (previous === setupVersion) useSetup(value);
    } catch (error) { note(error.message, true); }
  }

  async function initialize() {
    if (loading || setup) return;
    loading = true;
    note("");
    controls();
    await refresh(true);
    loading = false;
    if (setup) {
      mode = setup.ocr.mode;
      pin(setup.appearance.pinned);
    }
    controls();
    if (setup && queuedWake) {
      const message = queuedWake;
      queuedWake = null;
      applyWake(message);
    }
  }

  const panel = window.OcrSettings({api, getSetup: () => setup, useSetup, stateChanged});
  const renderer = new window.OcrPreview(preview);
  let documentVersion = 0;

  function selectEquation(element = null) {
    selectedEquation?.classList.remove("selected");
    selectedEquation = element;
    selectedEquation?.classList.add("selected");
    $("formula-tools").hidden = selectedEquation === null;
  }

  function redraw(caret = null) {
    const version = ++renderVersion;
    const text = body();
    if (!text.trim() || editing) return;
    try {
      const plan = window.OcrPreview.plan(text, contentMode() === "latex");
      if (version === renderVersion && !editing && !composing) {
        const scroll = paper.scrollTop;
        const follow = job?.draft !== undefined && (!job.painted || paper.scrollHeight - paper.clientHeight - scroll < 48);
        selectEquation();
        preview.classList.toggle("pure-formula", contentMode() === "latex");
        renderer.render(plan, text);
        if (follow) paper.scrollTop = paper.scrollHeight;
        else paper.scrollTop = scroll;
        if (job?.draft !== undefined) job.painted = true;
        if (caret !== null) {
          preview.focus({preventScroll: true});
          const target = renderer.sourceRange(caret, caret);
          if (target) window.getSelection().setBaseAndExtent(target.startContainer, target.startOffset, target.endContainer, target.endOffset);
        }
        if (!$("find-box").hidden) highlightFind(false);
      }
    } catch (error) { if (version === renderVersion) note(error.message, true); }
  }

  function showEditor(value, focus = true) {
    editing = value;
    focusedRange = null;
    selectEquation();
    if (editing) {
      editor.value = body();
      if (focus) editor.focus();
    } else {
      redraw();
      if (focus) preview.focus({preventScroll: true});
    }
    controls();
  }

  function setView(value) {
    view = value;
    showEditor(editing, false);
  }

  function write(value) {
    if (view === "source") { source = value; bilingual = null; }
    else if (view === "translated") { translated = value; bilingual = null; }
    else bilingual = value;
    controls();
  }

  function position() {
    if (editing) return {start: editor.selectionStart, end: editor.selectionEnd};
    const range = renderer.selection();
    if (Number.isInteger(range?.start)) return range;
    const selection = window.getSelection();
    const leaf = renderer.leaves.find(item => item.node === selection?.anchorNode && item.first !== null);
    const offset = selection?.anchorOffset || 0;
    const point = leaf ? leaf.first + (leaf.encode ? leaf.encode(leaf.node.data.slice(0, offset)).length : offset) : body().length;
    return {start: point, end: point};
  }

  function edits() {
    if (!history.has(view)) history.set(view, {undo: [], redo: [], last: 0});
    return history.get(view);
  }

  function remember(typing = false) {
    const state = edits(), now = performance.now();
    if (!typing || now - state.last > 420 || !state.undo.length) {
      state.undo.push({text: body(), ...position()});
      if (state.undo.length > 28) state.undo.shift();
    }
    state.last = typing ? now : 0;
    state.redo.length = 0;
  }

  function undo(redo) {
    const state = edits(), previous = (redo ? state.redo : state.undo).pop();
    if (!previous) return;
    (redo ? state.undo : state.redo).push({text: body(), ...position()});
    write(previous.text);
    if (editing) {
      editor.value = previous.text;
      editor.setSelectionRange(previous.start, previous.end);
    } else if (previous.text) {
      redraw(previous.start);
    } else {
      preview.replaceChildren();
      renderer.commit();
    }
    state.last = 0;
  }

  function selection() {
    if (editing && editor.selectionEnd > editor.selectionStart)
      return {start: editor.selectionStart, end: editor.selectionEnd, text: editor.value.slice(editor.selectionStart, editor.selectionEnd)};
    if (!editing && renderer.source === body()) return renderer.selection();
    return null;
  }

  function selectedRange() {
    const result = selection() || focusedRange;
    focusedRange = null;
    return result;
  }

  function documentPayload(format, range) {
    const value = body();
    if (!range?.text) return {text: format === "markdown" && view === "source" && source === originalDisplay ? original : value,
      mode: contentMode()};
    const margin = typeof range.start === "number" ? {before: value.slice(0, range.start), after: value.slice(range.end)} : {};
    return {text: range.text, mode: contentMode(), ...margin};
  }

  async function copy(action, chosen = null, automatic = false) {
    if (copyingMathType) return;
    const selection = chosen ? null : selectedRange();
    const range = chosen || documentPayload(action, selection);
    const version = documentVersion;
    if (!range.text) return;
    const mathType = action === "mathtype";
    if (mathType) {
      copyingMathType = true;
      const count = chosen ? 1 : renderer.source === body()
        ? renderer.formulas.filter(formula => !selection || !Number.isInteger(selection.start) ||
          (formula.end > selection.start && formula.start < selection.end)).length : 0;
      note(count ? `正在转换 MathType 公式（共 ${count} 处）…` : "正在准备 MathType 格式…");
      controls();
      stateChanged();
    }
    try {
      const payload = {action, session, ...range};
      if (action === "word" || mathType) {
        const {formulas} = window.OcrPreview.plan(range.text, range.mode === "latex", range.before, range.after);
        payload.mathml = Object.create(null);
        for (const formula of formulas) {
          const key = JSON.stringify([formula.bare, formula.display]);
          if (!(key in payload.mathml)) {
            payload.mathml[key] = window.katex.renderToString(formula.bare, {output: "mathml", displayMode: formula.display,
              throwOnError: true, trust: false, strict: "ignore", maxExpand: 1000});
          }
        }
      }
      await api("copy", payload);
      if (version === documentVersion) note(automatic ? "识别完成，已复制纯文本" : copiedLabels[action]);
    } catch (error) { if (version === documentVersion) note(error.message, true); }
    finally {
      if (mathType && version === documentVersion) {
        copyingMathType = false;
        controls();
        stateChanged();
      }
    }
  }

  function stop(announce = true) {
    if (!job) return;
    const active = job;
    active.abort.abort();
    clearTimeout(active.timer);
    api("cancel", {request_id: active.id}).catch(() => {});
    job = null;
    $("job").hidden = true;
    if (active.draft !== undefined) showEditor(false, false);
    else controls();
    if (announce) note("已取消");
    stateChanged();
  }

  async function work(kind, options = {}) {
    if (!setup) return;
    const recognize = kind === "recognize";
    if (recognize && session && $("first-setup") && !setup.ocr.models.find(m => m.id === model.value)?.available) {
      note("请先配置视觉模型，保存后点击「重识」使用本次截图。", true);
      panel.open();
      return;
    }
    if (recognize && (!session || !model.value) || !recognize && (!source.trim() || job)) return;
    stop(false);
    const editedTranslation = !recognize && view !== "source" && history.get(view)?.undo.length;
    const input = editedTranslation ? body() : source;
    const requestedMode = editedTranslation && view === "bilingual" ? "markdown" : options.mode || mode;
    const direction = options.direction && options.direction !== "bilingual" ? options.direction : setup.translation.direction;
    const shownView = options.direction === "bilingual" ? "bilingual" : setup.translation.view;
    const chosen = recognize ? model.value : setup.translation.model || model.value;
    const name = setup.profiles.models.find(item => item.id === chosen)?.name || "当前模型";
    const id = crypto.randomUUID().replaceAll("-", "");
    const active = {id, kind, mode: requestedMode, temporary: options.temporary, abort: new AbortController()};
    job = active;
    $("job-label").textContent = `正在使用 ${name} ${recognize ? "识别" : "翻译"}…`;
    $("job").hidden = false;
    note("");
    stateChanged();
    controls();
    try {
      const payload = {request_id: id, session, mode: requestedMode, model: model.value};
      if (recognize && options.temporary !== undefined) payload.temporary_prompt = options.temporary;
      if (!recognize) Object.assign(payload, {text: input, direction});
      let partial = "";
      const result = await stream(kind, payload, active, delta => {
        if (job !== active || !delta) return;
        partial += delta;
        if (active.timer) return;
        active.timer = setTimeout(() => {
          active.timer = null;
          if (job !== active) return;
          const two = !recognize && shownView === "bilingual";
          const text = partial.replace(/\r\n?/g, "\n");
          active.draft = two ? comparison(input, text, requestedMode === "latex") : text;
          active.draftMode = !two && requestedMode === "latex" ? "latex" : "";
          showEditor(false, false);
        }, partial.length > 12000 ? 135 : 75);
      });
      if (job !== active || result.cancelled) return;
      clearTimeout(active.timer);
      delete active.draft;
      if (recognize) {
        mode = result.mode;
        source = result.text.replace(/\r\n?/g, "\n");
        original = result.raw_text ?? result.text;
        originalDisplay = source;
        translated = "";
        bilingual = null;
        history = new Map();
        view = "source";
        showEditor(false, false);
        await copy("plain", {text: source, mode: contentMode()}, true);
      } else {
        translated = result.text.replace(/\r\n?/g, "\n");
        bilingual = editedTranslation ? comparison(input, translated, requestedMode === "latex") : null;
        history.delete("translated");
        history.delete("bilingual");
        setView(shownView);
        if (result.warning) note(result.warning, true);
        else note("翻译完成");
      }
    } catch (error) { if (job === active) note(error.message, true); }
    finally {
      if (job === active) {
        clearTimeout(active.timer);
        job = null;
        $("job").hidden = true;
        if (active.draft !== undefined) showEditor(false, false);
        else controls();
        stateChanged();
      }
    }
  }

  function openPrompt(useMode = mode) {
    if (temporary.open) return;
    promptMode = useMode;
    $("temporary-text").value = setup?.prompts.last_temporary || "";
    temporary.showModal();
    $("temporary-text").focus();
    stateChanged();
  }

  function applyWake(message) {
    if (!setup) { queuedWake = message; initialize(); return; }
    const context = message.context || {};
    if (context.intent === "ocr-settings") panel.open();
    else if (context.session && !context.reuse) {
      stop(false);
      if (temporary.open) temporary.close();
      session = context.session;
      mode = setup.ocr.mode;
      source = original = originalDisplay = translated = "";
      bilingual = null;
      history = new Map();
      preview.replaceChildren();
      view = "source";
      showEditor(false);
      if (context.intent === "ocr-prompt") openPrompt();
      else work("recognize");
    }
    if (message.seq) desktop("applied", {seq: message.seq, inputReady: true});
  }

  function clearStandby() {
    documentVersion++;
    modelChange++;
    localModel = "";
    renderVersion++;
    queuedWake = null;
    stop(false);
    session = source = original = originalDisplay = translated = "";
    bilingual = null;
    history.clear();
    copyingMathType = composing = false;
    view = "source";
    mode = setup?.ocr.mode || "text_formula";
    editor.value = "";
    renderer.render({markdown: "", formulas: []}, "");
    $("job").hidden = true;
    $("find-box").hidden = true;
    $("find-text").value = $("replace-text").value = $("find-count").textContent = $("temporary-text").value = "";
    CSS.highlights?.delete("ocr-find");
    findIndex = -1;
    for (const dialog of document.querySelectorAll("dialog[open]")) dialog.close("cancel");
    for (const detail of toolbar.querySelectorAll("details[open]")) detail.open = false;
    showEditor(false, false);
    note("");
    stateChanged();
  }

  async function format(action) {
    if (job) return;
    const range = selectedRange();
    if (range && typeof range.start !== "number") { note("请在源码中选中需要排版的部分。", true); showEditor(true); return; }
    const current = body(), currentView = view;
    try {
      const {text, changed, count, style} = await api("format", {action, ...documentPayload(action, range)});
      if (view !== currentView || body() !== current) return;
      if (!changed) { note("当前内容无需调整（未发生变化）"); return; }
      if (range) replace(range.start, range.end, text);
      else replace(0, current.length, text);
      const notices = {merge: "已合并正文换行", paragraphs: "已整理段落与硬折行", split: "已按句拆分",
        spaces: "已清理多余空格", "punct-auto": "已统一标点", "punct-zh": "已转换为中文标点", "punct-en": "已转换为英文标点"};
      if (action === "delimiters") {
        if (!editing) showEditor(true);
        const label = {brackets: "\\(...\\) / \\[...\\]", dollars: "$...$ / $$...$$", mixed: "另一种写法"}[style];
        note("已切换 " + count + " 处公式分隔符为 " + label);
      } else note(notices[action]);
    } catch (error) { note(error.message, true); }
  }

  function replace(start, end, text) {
    const value = body();
    if (value.slice(start, end) === text) return;
    remember();
    const updated = value.slice(0, start) + text + value.slice(end);
    write(updated);
    if (editing) {
      editor.value = updated;
      editor.setSelectionRange(start, start + text.length);
    } else redraw();
  }

  function openFind() {
    $("find-box").hidden = false;
    $("find-text").focus();
    $("find-text").select();
    findIndex = 0;
    highlightFind();
  }

  function findPositions() {
    const needle = $("find-text").value, value = body();
    const matches = [];
    if (needle) for (let start = 0; (start = value.indexOf(needle, start)) >= 0; start += needle.length) matches.push(start);
    return {needle, matches};
  }

  function highlightFind(scroll = true) {
    const {needle, matches} = findPositions();
    CSS.highlights?.delete("ocr-find");
    findIndex = matches.length ? (Math.max(0, findIndex) % matches.length) : -1;
    $("find-count").textContent = findIndex >= 0 ? "第 " + (findIndex + 1) + " / " + matches.length + " 处"
      : needle ? "0 处" : "";
    if (findIndex < 0) return;
    const start = matches[findIndex], end = start + needle.length;
    if (editing) {
      editor.setSelectionRange(start, end);
      if (scroll) {
        const lines = body().slice(0, start).split("\n").length - 1;
        const height = parseFloat(getComputedStyle(editor).lineHeight) || 20;
        editor.scrollTop = Math.max(0, lines * height - editor.clientHeight / 3);
      }
    } else {
      const range = renderer.source === body() ? renderer.sourceRange(start, end) : null;
      if (range) {
        if (CSS.highlights && window.Highlight) CSS.highlights.set("ocr-find", new Highlight(range));
        if (scroll) {
          const top = range.getBoundingClientRect().top - paper.getBoundingClientRect().top;
          if (top < 0 || top > paper.clientHeight - 30) paper.scrollTop += top - paper.clientHeight / 3;
        }
      }
    }
  }

  $("replace-current").onclick = () => {
    const {needle, matches} = findPositions();
    if (job || !matches.length) return;
    const start = matches[Math.max(0, findIndex) % matches.length];
    replace(start, start + needle.length, $("replace-text").value);
    highlightFind();
  };
  $("replace-all").onclick = () => {
    const needle = $("find-text").value;
    if (job || !needle) return;
    const parts = body().split(needle);
    replace(0, body().length, parts.join($("replace-text").value));
    highlightFind();
    note(parts.length > 1 ? `已替换 ${parts.length - 1} 处` : "没有找到匹配内容");
  };
  function moveFind(backward) {
    if (backward) findIndex = findIndex > 0 ? findIndex - 1 : findPositions().matches.length - 1;
    else findIndex++;
    highlightFind();
  }
  $("find-previous").onclick = () => moveFind(true);
  $("find-next").onclick = () => moveFind(false);
  $("find-close").onclick = () => {
    $("find-box").hidden = true;
    CSS.highlights?.delete("ocr-find");
    (editing ? editor : preview).focus({preventScroll: true});
  };
  $("find-text").oninput = () => { findIndex = 0; highlightFind(); };
  $("find-text").onkeydown = event => {
    if (event.key === "Enter" && !event.isComposing) { event.preventDefault(); moveFind(event.shiftKey); }
  };

  async function save(action) {
    try {
      const value = await api("export", {...documentPayload(action === "md" ? "markdown" : "plain", selectedRange()), action});
      desktop("save-text", {action, value: value.text});
    } catch (error) { note(error.message, true); }
  }

  async function ask(images) {
    try {
      await api("ask-chat", {text: documentPayload("markdown", selectedRange()).text, session, images});
      note("已发往 AI小窗");
    } catch (error) { note(error.message, true); }
  }

  model.onchange = () => {
    if (!setup || model.value === localModel) return;
    const token = ++modelChange, value = model.value;
    localModel = setup.ocr.model = value;
    model.title = model.selectedOptions[0]?.text || "AI 模型";
    // The request carries its own model. A delayed preference write must never start a new job.
    if (job?.kind === "recognize") work("recognize", {mode: job.mode, temporary: job.temporary});
    modelSaves = modelSaves.then(async () => {
      if (token !== modelChange) return;
      try {
        const previous = setupVersion;
        const saved = await api("ocr-settings", {action: "model", value});
        if (token === modelChange && previous === setupVersion) useSetup(saved);
      } catch (error) {
        if (token === modelChange) {
          note("模型偏好未保存，请核对设置。", true);
          await refresh();
        }
      }
    });
  };
  $("recognize").onclick = () => work("recognize");
  $("translate").onclick = () => work("translate");
  $("copy").onclick = () => copy("plain");
  $("cancel-job").onclick = () => stop();
  $("settings-button").onclick = () => panel.open();
  $("retry-setup").onclick = initialize;
  $("find-open").onclick = openFind;
  $("preview-mode").onclick = () => showEditor(false);
  $("source-mode").onclick = () => showEditor(true);
  preview.ondblclick = event => {
    const equation = event.target.closest(".equation");
    const range = equation && renderer.atFormula(equation);
    if (!range || job) return;
    event.preventDefault();
    showEditor(true);
    editor.setSelectionRange(range.first, range.last);
  };
  preview.onclick = event => {
    const link = event.target.closest("a[href]");
    if (!link) return;
    event.preventDefault();
    desktop("source", {value: link.href});
  };
  $("paper").onclick = event => {
    const equation = event.target.closest(".katex")?.closest(".equation");
    selectEquation(!editing && equation && window.getSelection()?.isCollapsed ? equation : null);
  };
  $("formula-tools").onclick = event => {
    const format = event.target.closest("[data-formula-copy]")?.dataset.formulaCopy;
    const formula = renderer.formulas[Number(selectedEquation?.dataset.equation ?? -1)];
    if (format && formula) copy(format, {text: formula.latex, mode: "latex"});
  };
  editor.onbeforeinput = event => {
    if (["historyUndo", "historyRedo"].includes(event.inputType)) { event.preventDefault(); undo(event.inputType === "historyRedo"); }
    else remember(true);
  };
  editor.oninput = () => {
    write(editor.value);
    if (!$("find-box").hidden) highlightFind(false);
  };
  const commitPreview = () => {
    if (composing || editing || job) return;
    ++renderVersion;
    focusedRange = null;
    if (selectedEquation && !preview.contains(selectedEquation)) selectEquation();
    write(renderer.commit());
    if (!$("find-box").hidden) highlightFind(false);
    stateChanged();
  };
  preview.onbeforeinput = event => {
    if (composing) return;
    if (["historyUndo", "historyRedo"].includes(event.inputType)) {
      event.preventDefault();
      undo(event.inputType === "historyRedo");
    } else remember(event.inputType === "insertText" || event.inputType === "deleteContentBackward");
  };
  preview.oninput = commitPreview;
  preview.addEventListener("compositionstart", () => { ++renderVersion; remember(); composing = true; });
  preview.addEventListener("compositionend", () => { composing = false; commitPreview(); });
  preview.addEventListener("paste", event => {
    event.preventDefault();
    if (!job) document.execCommand("insertText", false, event.clipboardData?.getData("text/plain") || "");
  });
  $("translation-views").onclick = event => { if (event.target.dataset.view) setView(event.target.dataset.view); };
  $("temporary-form").onsubmit = event => {
    event.preventDefault();
    const value = $("temporary-text").value;
    setup.prompts.last_temporary = value;
    temporary.close();
    work("recognize", {mode: promptMode, temporary: value});
  };
  for (const id of ["close-prompt", "cancel-prompt"]) $(id).onclick = () => temporary.close();
  $("clear-prompt").onclick = () => { $("temporary-text").value = ""; $("temporary-text").focus(); };
  temporary.addEventListener("close", stateChanged);
  $("delete-model-dialog").addEventListener("close", stateChanged);
  toolbar.onpointerdown = () => { focusedRange = selection() || (toolbar.querySelector("details[open]") ? focusedRange : null); };
  $("paper").onpointerdown = () => { focusedRange = null; };
  toolbar.addEventListener("click", event => {
    const summary = event.target.closest("summary");
    if (summary) for (const detail of toolbar.querySelectorAll("details[open]")) if (detail !== summary.parentNode) detail.open = false;
    const button = event.target.closest(".menu button");
    if (!button || button.disabled) return;
    button.closest("details").open = false;
    const data = button.dataset;
    if (data.recognize === "prompt") openPrompt();
    else if (data.recognize) work("recognize", {mode: data.recognize});
    else if (data.translate) work("translate", {direction: data.translate});
    else if (data.format) format(data.format);
    else if (data.copy) copy(data.copy);
    else if (data.save) save(data.save);
    else if (data.ask) ask(data.ask === "images");
  });
  document.addEventListener("pointerdown", event => {
    for (const detail of toolbar.querySelectorAll("details[open]")) if (!detail.contains(event.target)) detail.open = false;
  });

  function pin(value) {
    pinned = value;
    $("pin").setAttribute("aria-pressed", String(pinned));
    $("pin").title = pinned ? "取消置顶" : "置顶";
  }

  $("pin").onclick = async () => {
    pin(!pinned);
    desktop("pin", {enabled: pinned});
    try { await api("ocr-settings", {action: "pin", value: pinned}); }
    catch (error) { note(error.message, true); }
  };
  $("minimize").onclick = () => desktop("minimize");
  $("maximize").onclick = () => desktop("maximize");
  $("close-window").onclick = () => desktop("close");
  $("resize-grip").onpointerdown = event => {
    if (event.button !== 0) return;
    event.preventDefault();
    desktop("resize-window", {value: "se"});
  };
  $("caption").addEventListener("pointerdown", event => { if (event.button === 0 && event.detail !== 2) desktop("drag-window"); });
  $("caption").addEventListener("dblclick", () => desktop("maximize"));

  const insideControl = target => target?.closest?.("dialog, .finder input, select, input");
  document.addEventListener("keydown", event => {
    if (event.isComposing || composing) return;
    const key = event.key.toLowerCase(), command = event.ctrlKey || event.metaKey;
    if (command && key === "c" && !insideControl(event.target)) { event.preventDefault(); copy(event.shiftKey ? "markdown" : "plain"); }
    if (command && key === "s" && !event.target.closest("dialog")) {
      event.preventDefault();
      if (!job && body().trim()) save(event.shiftKey ? "txt" : "md");
    }
    if (command && key === "f" && !event.target?.closest?.("dialog")) { event.preventDefault(); openFind(); }
    if (command && ["z", "y"].includes(key) && (event.target === editor || preview.contains(event.target)) && !composing) {
      event.preventDefault();
      if (!job) undo(key === "y" || event.shiftKey);
    }
    if (event.key === "Escape" && !settings.open && !temporary.open && !$("delete-model-dialog").open) {
      const menu = toolbar.querySelector("details[open]");
      if (menu) { menu.open = false; menu.querySelector("summary").focus(); }
      else if (!$("find-box").hidden) $("find-close").click();
      else selectEquation();
    }
  });
  document.addEventListener("copy", event => {
    if (!insideControl(event.target)) { event.preventDefault(); copy("plain"); }
  });

  bridge?.addEventListener("message", event => {
    const message = event.data || {};
    if (message.op === "wake") applyWake(message);
    if (message.op === "hidden") clearStandby();
    if (message.op === "settings-changed") setup ? refresh() : initialize();
    if (message.op === "window") pin(!!message.pinned);
    if (message.op === "save-result") note(message.ok ? "已保存 " + message.name : message.cancelled
      ? "已取消保存" : "文件保存失败", !message.ok && !message.cancelled);
    if (message.op === "window-state") {
      $("resize-grip").hidden = !!message.maximized;
      const label = message.maximized ? "还原" : "最大化";
      $("maximize").setAttribute("aria-label", label);
      $("maximize").title = label;
      $("maximize").querySelector("use").setAttribute("href", message.maximized ? "#i-restore" : "#i-max");
    }
  });
  initialize().then(() => desktop("ready"));
})();

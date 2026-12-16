"use strict";

window.OcrSettings = function ({api, getSetup, useSetup, stateChanged}) {
  const byId = id => document.getElementById(id);
  const settings = byId("settings"), modelForm = byId("model-form"), recognition = byId("panel-recognition");
  const translation = byId("panel-translation"), deleteDialog = byId("delete-model-dialog");
  const protocols = {openai_responses: "OpenAI Responses", openai_chat: "OpenAI Chat", gemini: "Gemini", deepseek: "DeepSeek"};
  const effort = {none: "关", low: "低", medium: "中", high: "高"};
  const colorNames = ["冰蓝白", "纯净白", "云雾灰", "暖米纸", "豆沙绿", "淡雾紫"];
  const draft = new Map(), saved = new Map();
  const tabs = [...settings.querySelectorAll("[data-tab]")];
  const forms = new Map([[modelForm, "models"], [recognition, "recognition"], [translation, "translation"]]);
  let edited = null, editingRevision = "", deletion = null, pending = false, testVersion = 0;

  function status(message, error = false) {
    const node = byId("settings-status");
    node.hidden = !message;
    node.textContent = message;
    node.dataset.error = String(error);
  }

  function tab(name) {
    for (const button of tabs) {
      const active = button.dataset.tab === name;
      button.setAttribute("aria-selected", String(active));
      button.tabIndex = active ? 0 : -1;
      byId(button.getAttribute("aria-controls")).hidden = !active;
    }
    hideKey();
    settings.querySelector(".panels").scrollTop = 0;
    status("");
  }

  function element(tag, value, className) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.textContent = value;
    return node;
  }

  function action(label, callback, disabled = false) {
    const button = element("button", label);
    button.type = "button";
    button.disabled = disabled;
    button.onclick = callback;
    return button;
  }

  function iconButton(icon, label, callback, disabled) {
    const button = action("", callback, disabled);
    button.title = label;
    button.setAttribute("aria-label", label);
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    const use = document.createElementNS(svg.namespaceURI, "use");
    use.setAttribute("href", "#i-" + icon);
    svg.append(use);
    button.append(svg);
    return button;
  }

  function models() {
    const config = getSetup();
    if (!config) return;
    const rows = config.profiles.models;
    const list = byId("model-list");
    list.replaceChildren();
    for (const [index, model] of rows.entries()) {
      const row = element("article", "", "model-row");
      row.dataset.modelId = model.id;
      row.dataset.current = String(model.id === config.ocr.model);
      const left = document.createElement("div");
      const heading = element("div", "", "model-heading");
      heading.append(element("strong", model.name, "model-name"));
      if (model.id === config.ocr.model) heading.append(element("span", "当前识图", "pill current-model"));
      left.append(heading);
      const detail = element("div", "", "model-detail");
      detail.append(element("code", model.model), element("span", protocols[model.protocol] || model.protocol),
        element("span", model.vision ? "视觉识图" : "仅文本", `pill${model.vision ? "" : " neutral"}`),
        element("span", model.has_key ? "已配密钥" : "待配密钥", `pill${model.has_key ? "" : " neutral"}`));
      left.append(detail);
      const buttons = element("div", "", "model-actions");
      buttons.append(iconButton("edit", "修改", () => edit(model)),
        iconButton("up", "上移 ↑", () => mutation("move", {id: model.id, direction: -1}), index === 0),
        iconButton("down", "下移 ↓", () => mutation("move", {id: model.id, direction: 1}), index === rows.length - 1),
        iconButton("delete", "删除", () => {
          deletion = {id: model.id, revision: config.profiles.revision};
          deleteDialog.returnValue = "cancel";
          byId("delete-message").textContent = `删除「${model.name}」？两个窗口的模型列表都会更新。`;
          deleteDialog.showModal();
        }));
      row.append(left, buttons);
      list.append(row);
    }
    if (!rows.length) list.append(element("p", "请新增一个模型。"));
  }

  function protocolFields(resetBase) {
    const fields = modelForm.elements;
    if (resetBase) fields.base_url.value = getSetup().bases[fields.protocol.value];
    byId("chat-effort-row").hidden = fields.protocol.value !== "openai_chat";
  }

  function hideKey() {
    modelForm.elements.key.type = "password";
    byId("show-key").textContent = "显示";
    byId("show-key").setAttribute("aria-pressed", "false");
  }

  function invalidateTest() {
    ++testVersion;
    byId("test-connection").disabled = false;
    byId("connection-status").textContent = "";
  }

  function edit(model) {
    const fields = modelForm.elements;
    edited = model?.id || null;
    editingRevision = getSetup().profiles.revision;
    fields.name.value = model?.name || "";
    fields.model.value = model?.model || "";
    fields.protocol.value = model?.protocol || "openai_responses";
    fields.base_url.value = model?.base_url || getSetup().bases[fields.protocol.value];
    fields.minimum.value = model?.minimum || "low";
    fields.vision.checked = model?.vision ?? true;
    fields.chat_effort.checked = model?.chat_effort ?? false;
    fields.key.value = "";
    hideKey();
    fields.key.placeholder = model?.has_key ? "留空保留同接口密钥" : "可复用同协议、同主机的密钥";
    status("");
    byId("model-editor-title").textContent = model ? "修改模型" : "新增模型";
    invalidateTest();
    byId("model-list-view").hidden = true;
    modelForm.hidden = false;
    protocolFields(false);
    saved.set(modelForm, readForm(modelForm));
    settings.querySelector(".panels").scrollTop = 0;
    fields.name.focus();
  }

  function listView() {
    edited = null;
    invalidateTest();
    hideKey();
    modelForm.elements.key.value = "";
    saved.delete(modelForm);
    markDirty(modelForm);
    modelForm.hidden = true;
    byId("model-list-view").hidden = false;
  }

  function fields() {
    const form = modelForm.elements;
    return Object.fromEntries(["name", "model", "protocol", "base_url", "minimum", "key", "vision", "chat_effort"]
      .map(name => [name, form[name].type === "checkbox" ? form[name].checked : form[name].value]));
  }

  function setPending(value) {
    pending = value;
    settings.querySelector(".panels").inert = value;
    settings.querySelector(".tabs").inert = value;
    byId("close-settings").disabled = value;
    settings.setAttribute("aria-busy", String(value));
  }

  async function mutation(kind, data = {}, revision = getSetup().profiles.revision) {
    if (pending) return;
    setPending(true);
    try {
      await api("settings", {action: kind, revision, ...data});
      if (kind === "add" || kind === "edit") listView();
      useSetup(await api("setup"));
      status(kind === "delete" ? "模型已删除" : "模型列表已更新");
    } catch (error) {
      status(error.message, true);
    } finally { setPending(false); }
  }

  function fillTemplate(form, values) {
    const fields = form.elements;
    const mode = fields.template_mode.value;
    draft.set(form, {values: {...values}, mode});
    fields.template.value = values[mode] || "";
  }

  function currentTemplates(form) {
    const current = draft.get(form);
    current.values[current.mode] = form.elements.template.value;
    return current.values;
  }

  for (const form of [recognition, translation]) form.elements.template_mode.onchange = () => {
    const values = currentTemplates(form);
    fillTemplate(form, values);
  };

  function snapshot(form) {
    const {ocr, profiles, appearance, prompts, translation: config} = getSetup();
    if (form === recognition) return {
      mode: ocr.mode, model: ocr.model, show_window: ocr.show_window, background: appearance.background,
      strength: ocr.models.find(item => item.id === ocr.model)?.strength || "",
      additional: prompts.additional, templates: prompts.templates,
    };
    return {direction: config.direction, view: config.view,
      model: profiles.models.some(item => item.id === config.model) ? config.model : "",
      additional: config.additional, templates: config.templates};
  }

  function readForm(form) {
    if (form === modelForm) return fields();
    const f = form.elements;
    const common = {additional: f.additional.value, templates: {...currentTemplates(form)}};
    if (form === recognition) return {...common, mode: f.mode.value, model: saved.get(form).model,
      show_window: f.show_window.checked, background: f.background.value, strength: f.strength.value};
    return {...common, direction: f.direction.value, view: f.view.value, model: f.model.value};
  }

  function same(a, b) {
    if (typeof a === "string" && typeof b === "string") return a.replace(/\r\n?/g, "\n") === b.replace(/\r\n?/g, "\n");
    return a === b;
  }

  function changed(form) {
    if (!saved.has(form)) return false;
    const old = saved.get(form), now = readForm(form);
    return Object.keys(now).some(key => key === "templates"
      ? Object.keys(now.templates).some(mode => !same(now.templates[mode], old.templates[mode]))
      : !same(now[key], old[key]));
  }

  function markDirty(form) {
    byId("tab-" + forms.get(form)).dataset.dirty = String(changed(form));
  }

  function strengthChoices(current) {
    const f = recognition.elements;
    f.strength.replaceChildren(...(current?.strengths || []).map(level => new Option(effort[level], level)));
    f.strength.disabled = !current;
    f.strength.value = current?.strength || "";
  }

  function fillPreferences(form, resetMode = false) {
    const {ocr, colors, profiles} = getSetup(), value = snapshot(form);
    const f = form.elements;
    saved.set(form, value);
    if (form === recognition) {
      f.mode.value = value.mode;
      f.show_window.checked = value.show_window;
      strengthChoices(ocr.models.find(item => item.id === value.model));
      byId("ocr-colors").replaceChildren(...colors.map((color, index) => {
        const label = element("label", colorNames[index]);
        label.style.setProperty("--sample", color);
        const input = document.createElement("input");
        input.type = "radio";
        input.name = "background";
        input.value = color;
        input.checked = color === value.background;
        label.prepend(input);
        return label;
      }));
    } else {
      f.direction.value = value.direction;
      f.view.value = value.view;
      f.model.replaceChildren(new Option("跟随当前识别模型", ""), ...profiles.models.map(item => new Option(item.name, item.id)));
      f.model.value = value.model;
    }
    f.additional.value = value.additional;
    if (resetMode) f.template_mode.value = value.mode || value.direction;
    fillTemplate(form, value.templates);
    markDirty(form);
  }

  // Rebase unrelated changes, including edits to different prompt templates.
  // For conflicting fields let the user decide before replacing another window's text.
  function merge(base, local, remote, conflicts) {
    const result = {...remote};
    for (const key of Object.keys(base)) {
      if (key === "templates") result.templates = merge(base.templates, local.templates, remote.templates, conflicts);
      else if (!same(local[key], base[key])) {
        if (!same(remote[key], base[key]) && !same(local[key], remote[key])) conflicts.push(key);
        result[key] = local[key];
      }
    }
    return result;
  }

  async function save(form, confirmed) {
    if (pending) return;
    const previous = snapshot(form), base = saved.get(form), conflicts = [];
    const current = getSetup().ocr.models.find(m => m.id === previous.model);
    if (form === recognition && (base.model !== previous.model ||
        (current && !current.strengths.includes(form.elements.strength.value)))) {
      status("识图模型已变更，请核对思考强度后再保存。", true);
      strengthChoices(current);
      saved.set(form, {...base, model: previous.model, strength: previous.strength});
      markDirty(form);
      return;
    }
    const data = merge(base, readForm(form), previous, conflicts);
    const version = getSetup();
    if (conflicts.length && confirmed !== version) {
      status("其他窗口已修改同一设置。", true);
      byId("settings-status").append(action("使用本页修改", () => save(form, version)),
        action("载入最新设置", () => { fillPreferences(form); status("已载入最新设置"); }));
      return;
    }
    setPending(true);
    try {
      const result = await api("ocr-settings", {action: forms.get(form), previous, ...data});
      useSetup(result);
      fillPreferences(form);
      status("设置已保存");
    } catch (error) {
      status(error.message, true);
      // A competing save can commit between the UI check and the locked write.
      try { useSetup(await api("setup")); } catch { /* Keep the original error. */ }
    } finally { setPending(false); }
  }

  for (const form of [recognition, translation]) form.onsubmit = event => {
    event.preventDefault();
    save(form);
  };
  for (const [button, form, key] of [["reset-ocr-prompts", recognition, "prompts"], ["reset-translation-prompts", translation, "translation"]]) {
    byId(button).onclick = () => {
      form.elements.additional.value = "";
      fillTemplate(form, getSetup()[key].defaults);
      markDirty(form);
      status("已恢复默认提示词，保存后生效");
    };
  }
  for (const form of forms.keys()) {
    form.addEventListener("input", event => {
      if (event.target.name === "template_mode") return;
      status("");
      markDirty(form);
      if (form === modelForm) invalidateTest();
    });
  }
  settings.querySelector(".tabs").onclick = event => {
    const requested = event.target.closest("[data-tab]");
    if (requested) tab(requested.dataset.tab);
  };
  settings.querySelector(".tabs").onkeydown = event => {
    const index = tabs.indexOf(event.target);
    const next = {ArrowLeft: index - 1, ArrowRight: index + 1, Home: 0, End: tabs.length - 1}[event.key];
    if (index < 0 || !Number.isInteger(next)) return;
    event.preventDefault();
    const target = tabs[(next + tabs.length) % tabs.length];
    tab(target.dataset.tab);
    target.focus();
  };
  settings.addEventListener("keydown", event => {
    if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "s" || event.isComposing) return;
    event.preventDefault();
    const active = [...forms.keys()].find(form => !form.closest("[hidden]"));
    if (!pending) active?.requestSubmit();
  });
  function confirmDiscard(affected, submit, label) {
    if (pending) return;
    const dirty = affected.filter(changed);
    if (!dirty.length) return submit();
    status("有修改尚未保存。", true);
    const keep = action("继续编辑", () => {
      tab(forms.get(dirty[0]));
      const control = dirty[0].querySelector("input:not([disabled]), select:not([disabled]), textarea");
      control?.focus();
    });
    byId("settings-status").append(keep, action(label, submit));
    keep.focus();
  }
  byId("add-model").onclick = () => edit(null);
  byId("cancel-model").onclick = () => confirmDiscard([modelForm], () => { listView(); status(""); }, "放弃修改");
  modelForm.elements.protocol.onchange = () => { protocolFields(true); markDirty(modelForm); };
  byId("show-key").onclick = event => {
    const show = modelForm.elements.key.type === "password";
    modelForm.elements.key.type = show ? "text" : "password";
    event.currentTarget.textContent = show ? "隐藏" : "显示";
    event.currentTarget.setAttribute("aria-pressed", String(show));
  };
  byId("test-connection").onclick = async event => {
    if (!modelForm.reportValidity()) return;
    const button = event.currentTarget;
    const result = byId("connection-status");
    const version = ++testVersion;
    button.disabled = true;
    result.dataset.error = "false";
    result.textContent = "测试中…";
    try {
      await api("test-connection", {id: edited, model: fields()});
      if (version === testVersion) result.textContent = "连接成功";
    } catch (error) {
      if (version !== testVersion) return;
      result.dataset.error = "true";
      result.textContent = error.message;
    } finally { if (version === testVersion) button.disabled = false; }
  };
  modelForm.onsubmit = event => {
    event.preventDefault();
    mutation(edited ? "edit" : "add", {id: edited, model: fields()}, editingRevision);
  };
  deleteDialog.addEventListener("close", () => {
    if (deleteDialog.returnValue === "delete" && deletion) mutation("delete", {id: deletion.id}, deletion.revision);
    deletion = null;
  });
  const requestClose = () => confirmDiscard([...forms.keys()], () => settings.close(), "放弃并关闭");
  byId("close-settings").onclick = requestClose;
  settings.addEventListener("cancel", event => { event.preventDefault(); requestClose(); });
  settings.addEventListener("close", () => {
    if (settings.open) return;
    listView();
    saved.clear();
    draft.clear();
    status("");
    stateChanged();
  });

  return {
    open() {
      if (!getSetup()) return;
      if (!settings.open) {
        listView();
        models();
        for (const form of [recognition, translation]) fillPreferences(form, true);
        tab("models");
        settings.showModal();
        stateChanged();
      }
    },
    sync() {
      if (!settings.open) return;
      models();
      for (const form of [recognition, translation]) if (!changed(form)) fillPreferences(form);
    },
  };
};

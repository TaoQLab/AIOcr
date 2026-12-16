"use strict";

const localReplyImage = /^(?:\.\/|\/)?media\/(generated|attachment|history)\/([a-f0-9]{32}|[a-f0-9]{64})$/;
const rasterData = /^data:image\/(?:png|jpeg|jpg|gif|webp|avif|bmp|tiff|x-icon);base64,[a-z\d+/_-]+={0,2}$/i;
const svgData = /^data:image\/svg\+xml;base64,([a-z\d+/]+={0,2})$/i;
const svgNamespace = "http://www.w3.org/2000/svg";

function svgImage(source) {
  if (typeof source !== "string" || source.length > 165000 || /<!\s*(doctype|entity)/i.test(source)) return "";
  const doc = new DOMParser().parseFromString(source, "image/svg+xml");
  const root = doc.documentElement;
  if (root.localName !== "svg" || root.namespaceURI !== svgNamespace || doc.querySelector("parsererror")) return "";
  const unsafeNode = /^(script|foreignobject|object|iframe|embed|link)$/i;
  const remoteStyle = /@import|(?:url|image-set)\(\s*['"]?(?!#)[^#\s'\")]/i;
  for (const element of [root, ...root.querySelectorAll("*")]) {
    if (unsafeNode.test(element.localName) || (element.localName === "style" && remoteStyle.test(element.textContent))) {
      element.remove();
      continue;
    }
    for (const attribute of [...element.attributes]) {
      const name = attribute.localName.toLowerCase();
      if (name.startsWith("on") || name === "src" || name === "base"
          || (name === "href" && !attribute.value.startsWith("#") && !rasterData.test(attribute.value))
          || remoteStyle.test(attribute.value)) element.removeAttributeNode(attribute);
    }
  }
  const utf8 = new TextEncoder().encode(new XMLSerializer().serializeToString(root));
  if (utf8.length > 165000) return "";
  let binary = "";
  for (let start = 0; start < utf8.length; start += 8192)
    binary += String.fromCharCode(...utf8.subarray(start, start + 8192));
  return "data:image/svg+xml;base64," + btoa(binary);
}

function imageLink(source) {
  return typeof source === "string" && (safeUrl(source) || localReplyImage.test(source)
    || (source.length <= 44000000 && rasterData.test(source)) || (source.length <= 220040 && svgData.test(source)));
}

function imageSource(source) {
  if (!imageLink(source)) return "";
  const local = source.match(localReplyImage);
  if (local) return "media/" + local[1] + "/" + local[2];
  if (source.toLowerCase().startsWith("data:image/svg+xml")) {
    try {
      const bytes = Uint8Array.from(atob(source.match(svgData)[1]), char => char.charCodeAt(0));
      return svgImage(new TextDecoder().decode(bytes));
    } catch { return ""; }
  }
  return source;
}

function imageMarkup(source, alt, vector = false) {
  return '<button type="button" class="generated-image" aria-label="预览' + escapeHtml(alt) + '">' +
    '<img loading="lazy" referrerpolicy="no-referrer" class="chat-image' + (vector ? " chat-svg" : "") +
    '" alt="' + escapeHtml(alt) + '" data-image-source="' + escapeHtml(source) + '"></button>';
}

function imageFailure(target, source, alt) {
  const fallback = document.createElement(safeUrl(source) ? "a" : "span");
  fallback.className = "image-fallback";
  fallback.textContent = alt + (safeUrl(source) ? " · 打开原图" : " · 图片不可用");
  if (fallback instanceof HTMLAnchorElement) {
    fallback.href = source;
    fallback.onclick = event => { event.preventDefault(); event.stopPropagation(); desktop("source", {value: source}); };
  }
  target.replaceWith(fallback);
}

function mountReplyImages(body, result) {
  const inline = new Set();
  for (const img of body.querySelectorAll("img[data-image-source]")) {
    const source = img.dataset.imageSource;
    inline.add(source);
    const button = img.parentElement;
    img.onerror = () => imageFailure(button, source, img.alt);
    button.onclick = event => { event.preventDefault(); event.stopPropagation(); preview(img.alt, "", source, true); };
    img.removeAttribute("data-image-source");
    img.src = source;
  }
  const listed = Array.isArray(result.images) ? result.images : [];
  for (const reference of new Set([...listed, result.image])) {
    if (typeof reference !== "string") continue;
    const source = /^[a-f0-9]{32}$/.test(reference) ? "media/generated/" + reference : imageSource(reference);
    if (!source || inline.has(source)) continue;
    const group = document.createElement("div");
    group.className = "reply-image";
    group.innerHTML = imageMarkup(source, "生成的图片", source.startsWith("data:image/svg+xml"));
    const img = group.querySelector("img"), button = img.parentElement;
    img.onerror = () => imageFailure(group, source, img.alt);
    button.onclick = () => preview(img.alt, "", source, true);
    img.removeAttribute("data-image-source");
    img.src = source;
    body.append(group);
    if (reference === result.image) {
      const actions = document.createElement("div");
      actions.className = "image-actions";
      imageActions(actions, source);
      group.append(actions);
    }
  }
}

async function rasterPng(source) {
  const img = new Image();
  if (safeUrl(source)) img.crossOrigin = "anonymous";
  img.referrerPolicy = "no-referrer";
  const loaded = new Promise((resolve, reject) => {
    img.onload = resolve;
    img.onerror = () => reject(new Error("浏览器无法读取图片像素。"));
  });
  img.src = source;
  let timer;
  try {
    await Promise.race([loaded, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error("读取图片超时。")), 4500);
    })]);
  } catch (error) {
    img.removeAttribute("src");
    throw error;
  } finally { clearTimeout(timer); }
  const canvas = document.createElement("canvas");
  const factor = Math.min(1, 3072 / Math.max(img.naturalWidth, img.naturalHeight),
    Math.sqrt(2700000 / (img.naturalWidth * img.naturalHeight)));
  canvas.width = Math.max(1, Math.round(img.naturalWidth * factor));
  canvas.height = Math.max(1, Math.round(img.naturalHeight * factor));
  canvas.getContext("2d").drawImage(img, 0, 0, canvas.width, canvas.height);
  return await new Promise((resolve, reject) => canvas.toBlob(blob => {
    if (blob) resolve(blob);
    else reject(new Error("无法转换图片。"));
  }, "image/png"));
}

async function registerReplyImage(source) {
  const local = source.match(localReplyImage);
  if (local?.[1] === "generated") return local[2];
  let blob;
  try { blob = await rasterPng(source); }
  catch (error) {
    if (!safeUrl(source)) throw error;
    const remote = await api("image-import", {url: source});
    if (remote.id) return remote.id;
    const vector = svgImage(remote.svg);
    if (!vector) throw new Error("无法读取远程 SVG 图像。");
    blob = await rasterPng(vector);
  }
  const response = await fetch("api/image-import", {method: "POST", body: blob,
    headers: {"X-AskAI-UI": "1", "Content-Type": "image/png"}});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "无法准备图片。");
  return result.id;
}

function imageActions(actions, source) {
  let ready;
  for (const [action, text] of [["copy", "复制图片"], ["save", "另存为…"]]) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = text;
    button.onclick = async () => {
      button.disabled = true;
      try {
        ready ??= registerReplyImage(source);
        desktop("image-action", {id: await ready, action});
      } catch (error) { ready = null; note(error.message, true); }
      finally { button.disabled = false; }
    };
    actions.append(button);
  }
}

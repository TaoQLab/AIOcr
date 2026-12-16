"use strict";

function ocrProtectedSpans(text) {
  const escaped = index => {
    let start = index;
    while (start > 0 && text[start - 1] === "\\") start--;
    return (index - start) % 2 !== 0;
  };
  const fence = /^ {0,3}(\x60{3,}|~{3,})[^\r\n]*/gm;
  const blocks = [];
  for (let open; (open = fence.exec(text)); ) {
    const marker = open[1];
    const closing = new RegExp("^ {0,3}" + marker[0] + "{" + marker.length + ",}[ \\t]*(?=\\r?$)", "gm");
    closing.lastIndex = fence.lastIndex;
    const found = closing.exec(text);
    fence.lastIndex = found ? closing.lastIndex : text.length;
    blocks.push({start: open.index, end: fence.lastIndex, kind: "code"});
  }
  const result = [];
  let offset = 0;
  for (const block of [...blocks, {start: text.length, end: text.length, kind: "end"}]) {
    const candidates = [];
    const opener = /\x60+|\\[([]|\$\$|\$/g;
    opener.lastIndex = offset;
    for (let open; (open = opener.exec(text)) && opener.lastIndex <= block.start; ) {
      const mark = open[0], after = opener.lastIndex;
      if (escaped(open.index) || mark === "$" && (after === block.start || /\s/.test(text[after]))) continue;
      let close, kind;
      if (mark[0] === "\x60") {
        close = new RegExp("(?<!\\x60)" + mark + "(?!\\x60)", "g");
        kind = "code";
      } else if (mark[0] === "$") {
        close = mark === "$" ? /(?<!\$)\$(?!\$)/g : /(?<!\$)\$\$(?!\$)/g;
        kind = mark === "$" ? "math" : "display";
      } else {
        close = mark === "\\(" ? /\\\)/g : /\\\]/g;
        kind = mark === "\\(" ? "math" : "display";
      }
      const newline = kind === "math" ? text.indexOf("\n", after) : -1;
      const limit = newline >= 0 ? Math.min(newline, block.start) : block.start;
      close.lastIndex = after;
      for (let end; (end = close.exec(text)) && close.lastIndex <= limit; ) {
        if (escaped(end.index) || (mark === "$" && /\s/.test(text[end.index - 1]))) continue;
        opener.lastIndex = close.lastIndex;
        candidates.push({start: open.index, end: close.lastIndex, kind});
        break;
      }
    }
    const code = /^(?: {4}|\t)[^\r\n]+/gm;
    code.lastIndex = offset;
    for (let line; (line = code.exec(text)) && code.lastIndex <= block.start; ) {
      candidates.push({start: line.index, end: code.lastIndex, kind: "code"});
    }
    for (const candidate of candidates.sort((a,b) => a.start - b.start || b.end - a.end)) {
      const previous = result.at(-1);
      if (!previous || previous.end <= candidate.start) result.push(candidate);
      else if (previous.end < candidate.end) {
        result.pop();
        result.push({start: previous.start, end: candidate.end, kind: "code"});
      }
    }
    if (block.kind === "code") result.push(block);
    offset = block.end;
  }
  return result;
}

function ocrEquationBody(value) {
  const trimmed = value.trim();
  const equation = /^\\begin\{equation\*?\}([\s\S]*?)\\end\{equation\*?\}$/.exec(trimmed);
  return equation ? equation[1].trim() : trimmed;
}

function ocrUnnumbered(latex) {
  let depth = 0;
  for (const token of latex.matchAll(/\\[A-Za-z]+|\\[\s\S]|[{}]/g)) {
    if (token[0] === "{") depth++;
    else if (token[0] === "}") depth--;
    else if (!depth && token[0] === "\\tag") {
      const after = token.index + token[0].length;
      const tag = /^\*?\s*\{([^{}]+)\}/.exec(latex.slice(after));
      if (tag?.[1].trim()) return (latex.slice(0, token.index) + latex.slice(after + tag[0].length)).trim();
    }
  }
  return latex;
}

function ocrBareEquation(text) {
  if (!(/[=^_±×÷≤≥≠∑∫√]|\\(?:frac|dfrac|tfrac|sqrt|sum|prod|int|lim|binom|nabla|partial)\b/.test(text))
      || /^\s*(?:#|>|[-*] )|\x60{3}|\*\*|https?:/m.test(text)) return false;
  const unlabelled = text.replace(/\\(?:text|mathrm|mathsf|mathbf|operatorname)\{[^{}]*\}/g, "")
    .replace(/\\[a-zA-Z]+/g, "");
  return !/[\u2e80-\u9fff!?]/.test(unlabelled) && (unlabelled.match(/[A-Za-z]{3,}/g) || [])
    .every(word => /^(?:sin|cos|tan|cot|sec|csc|sinh|cosh|tanh|exp|log|ln|lim|min|max)$/.test(word));
}

function ocrPlan(text, pure = false, before = "", after = "") {
  const documentText = before + text + after;
  const start = before.length, end = start + text.length;
  const spans = ocrProtectedSpans(documentText);
  const found = [];
  const add = (first, last, value, display) => {
    const latex = ocrEquationBody(value);
    if (latex) found.push({start: first, end: last, latex, bare: ocrUnnumbered(latex), display,
      raw: text.slice(first, last)});
  };
  for (const span of spans) {
    if (span.kind === "code" || span.end <= start || span.start >= end) continue;
    const n = span.kind === "math" && documentText[span.start] === "$" ? 1 : 2;
    add(Math.max(start, span.start) - start, Math.min(end, span.end) - start,
        documentText.slice(Math.max(start, span.start + n), Math.min(end, span.end - n)), span.kind === "display");
  }
  const environment = /\\begin\{(align\*?|aligned|equation\*?|gather\*?|gathered|multline\*?|split|[bpvBV]?matrix|cases)\}[\s\S]*?\\end\{\1\}/g;
  environment.lastIndex = start;
  for (let match; (match = environment.exec(documentText)) && environment.lastIndex <= end; ) {
    if (!spans.some(s => s.start < environment.lastIndex && match.index < s.end)) {
      add(match.index - start, environment.lastIndex - start, match[0], true);
    }
  }
  if (!found.length && text.trim()) {
    const fence = /^\s*(\x60{3,}|~{3,})(?:latex|tex|math)?[ \t]*\r?\n([\s\S]*?)\r?\n\1\s*$/di.exec(text);
    if (fence && (pure || /^\s*(?:\x60{3,}|~{3,})(?:latex|tex|math)\b/i.test(text))) {
      const plan = ocrPlan(fence[2], true);
      const offset = fence.indices[2][0];
      return {markdown: plan.markdown, formulas: plan.formulas.map(formula =>
        ({...formula, start: formula.start + offset, end: formula.end + offset}))};
    }
    if (!fence && (pure || ocrBareEquation(text))) {
      const lines = [...text.matchAll(/[^\r\n]+/g)];
      if (lines.length > 1 && lines.every(line => ocrBareEquation(line[0])
          && (line[0].match(/\{/g) || []).length === (line[0].match(/\}/g) || []).length && !line[0].includes("\\\\"))) {
        lines.forEach(line => add(line.index, line.index + line[0].length, line[0], true));
      } else add(0, text.length, text, true);
    }
  }
  if (!found.length) return {markdown: text, formulas: []};
  const prefix = "QK" + Array.from(crypto.getRandomValues(new Uint8Array(10)), number =>
    number.toString(16).padStart(2, "0")).join("").toUpperCase() + "M";
  const parts = [];
  let cursor = 0;
  for (const [index, formula] of found.sort((a,b) => a.start - b.start).entries()) {
    formula.marker = prefix + index + "Z";
    parts.push(text.slice(cursor, formula.start), formula.marker);
    cursor = formula.end;
  }
  parts.push(text.slice(cursor));
  return {markdown: parts.join(""), formulas: found};
}

function escapePreviewText(value) {
  return value.replace(/\u00a0/g, " ").replace(/[\\\x60*_~$[|\]]/g, "\\$&");
}

window.OcrPreview = class OcrPreview {
  static plan(text, pure, before, after) {
    return ocrPlan(text, pure, before, after);
  }

  constructor(element) {
    this.element = element;
    this.md = window.markdownit({html: false, breaks: true});
    this.options = {throwOnError: false, trust: false, strict: "ignore", maxExpand: 1000};
    this.md.use(window.texmath, {engine: window.katex, delimiters: ["dollars", "brackets", "beg_end"], katexOptions: this.options});
    // markdown-it normally adds a newline *after* <br>. In an editable DOM
    // that pretty-printing newline becomes a second line break on export.
    this.md.renderer.rules.softbreak = this.md.renderer.rules.hardbreak = () => "<br>";
    this.md.renderer.rules.image = (tokens, index) => this.md.utils.escapeHtml(tokens[index].content);
    this.leaves = [];
    this.formulas = [];
    this.math = new Map();
    this.changes = new MutationObserver(records => this.trackChanges(records));
  }

  equation(formula, index, previous) {
    const box = document.createElement("span");
    box.className = formula.display ? "equation display-math" : "equation";
    box.contentEditable = 'false';
    box.dataset.source = formula.raw;
    box.dataset.equation = String(index);
    const expression = document.createElement("span");
    const key = (formula.display ? "D" : "I") + formula.latex;
    const html = this.math.get(key) ?? previous.get(key)
      ?? window.texmath.render(formula.latex, formula.display, {...this.options});
    if (this.math.size < 64 && html.length <= 16384) this.math.set(key, html);
    expression.innerHTML = html;
    box.append(expression);
    return box;
  }

  render(plan, source) {
    this.changes.disconnect();
    this.changedNode = null;
    // During a stream each frame usually has the same closed equations.
    // Retain only formulas in this frame, dropping everything on hide.
    const previous = this.math;
    this.math = new Map();
    this.source = source;
    this.formulas = plan.formulas;
    this.leaves = [];
    this.element.innerHTML = this.md.render(plan.markdown);
    const markers = new Map(plan.formulas.map((formula, index) => [formula.marker, {formula, index}]));
    const markerPattern = /QK[0-9A-F]{20}M\d+Z/g;
    const positions = [...plan.markdown.matchAll(markerPattern)].flatMap(match => {
      const marker = markers.get(match[0]);
      return marker ? [[match.index, match.index + match[0].length, marker.formula]] : [];
    });
    // The text walker advances in source order. Skip consumed markers once.
    let position = 0, delta = 0;
    const toSource = point => {
      while (position < positions.length && positions[position][1] <= point) {
        const [, last, formula] = positions[position++];
        delta = formula.end - last;
      }
      const next = positions[position];
      return next && point >= next[0] ? next[2].start : point + delta;
    };
    const walker = document.createTreeWalker(this.element, NodeFilter.SHOW_TEXT);
    const texts = [];
    for (let node; (node = walker.nextNode()); ) if (node.data.trim()) texts.push(node);
    let cursor = 0;
    for (const node of texts) {
      const fragment = document.createDocumentFragment();
      let offset = 0;
      const addText = value => {
        if (!value) return;
        const text = document.createTextNode(value);
        const beginning = plan.markdown.indexOf(value, cursor);
        let first = null, last = null;
        if (beginning >= 0) {
          first = toSource(beginning);
          cursor = beginning + value.length;
          last = toSource(cursor);
          if (last > source.length) first = last = null;
        }
        if (value.trim()) this.leaves.push({node: text, first, last});
        fragment.append(text);
      };
      for (const match of node.data.matchAll(markerPattern)) {
        const marker = markers.get(match[0]);
        if (!marker) continue;
        addText(node.data.slice(offset, match.index));
        const box = this.equation(marker.formula, marker.index, previous);
        this.leaves.push({node: box, first: marker.formula.start, last: marker.formula.end, whole: true});
        fragment.append(box);
        offset = match.index + match[0].length;
        const beginning = plan.markdown.indexOf(match[0], cursor);
        if (beginning !== -1) cursor = beginning + match[0].length;
      }
      addText(node.data.slice(offset));
      node.parentNode.replaceChild(fragment, node);
    }
    // Visible text may also occur in hidden Markdown syntax (e.g. the "2"
    // in "2. 2", or text after a link matching part of its URL). Only patch
    // raw source in place if forward and reverse mapping agree.
    this.canPatch = true;
    let limit = source.length;
    for (let i = this.leaves.length - 1; i >= 0; i--) {
      const leaf = this.leaves[i];
      if (leaf.first === null) {
        this.canPatch = false;
        continue;
      }
      const first = leaf.first;
      if (!leaf.whole && source.lastIndexOf(leaf.node.data, limit - leaf.node.length) !== first) {
        leaf.first = leaf.last = null;
        this.canPatch = false;
      }
      limit = first;
    }
    this.changes.observe(this.element, {childList: true, characterData: true, subtree: true});
  }

  selection() {
    const selection = window.getSelection();
    if (!selection || selection.isCollapsed || !selection.rangeCount) return null;
    const range = selection.getRangeAt(0);
    if (!this.element.contains(range.commonAncestorContainer)) return null;
    const selected = this.leaves.filter(leaf => range.intersectsNode(leaf.node));
    // A browser's select-all usually starts just inside the first heading
    // and ends before the final Markdown delimiter. Keep the full source.
    if (selected.length && selected.length === this.leaves.length) {
      const first = selected[0].node, last = selected.at(-1).node;
      if (range.comparePoint(first, 0) === 0 &&
          range.comparePoint(last, last.nodeType === Node.TEXT_NODE ? last.length : last.childNodes.length) === 0) {
        return {start: 0, end: this.source.length, text: this.source};
      }
    }
    if (selected.length && selected.every(leaf => leaf.first !== null)) {
      const first = selected[0], last = selected[selected.length - 1];
      const offset = (leaf, index) => leaf.encode ? leaf.encode(leaf.node.data.slice(0, index)).length : index;
      const start = first.first + (!first.whole && range.startContainer === first.node ? offset(first, range.startOffset) : 0);
      const end = !last.whole && range.endContainer === last.node ? last.first + offset(last, range.endOffset) : last.last;
      if (end > start && selected.every((leaf, index) => index === 0 || selected[index - 1].last <= leaf.first))
        return {start, end, text: this.source.slice(start, end)};
    }
    return {text: this.serialize(range.cloneContents()).text};
  }

  trackChanges(records) {
    for (const record of records) {
      if (record.type !== "characterData" || this.changedNode && this.changedNode !== record.target) {
        this.changedNode = this.element; // Structural or multi-node edit.
        break;
      }
      this.changedNode = record.target;
    }
  }

  commit() {
    this.trackChanges(this.changes.takeRecords());
    const changed = this.changedNode;
    this.changedNode = null;
    if (!changed) return this.source;
    const index = this.leaves.findIndex(leaf => leaf.node === changed && leaf.first !== null);
    // Most OCR corrections change just one text node. Preserve all original
    // Markdown outside it, including link targets, tables and line endings.
    if (this.canPatch && index !== -1 && changed.length && !changed.parentElement.closest("code, pre")) {
      const leaf = this.leaves[index];
      const value = escapePreviewText(changed.data);
      const shift = value.length - (leaf.last - leaf.first);
      this.source = this.source.slice(0, leaf.first) + value + this.source.slice(leaf.last);
      leaf.encode = escapePreviewText;
      leaf.last += shift;
      for (let i = index + 1; shift && i < this.leaves.length; i++) {
        const next = this.leaves[i];
        if (next.first !== null) { next.first += shift; next.last += shift; }
      }
    } else {
      const {text, leaves} = this.serialize(this.element);
      this.source = text;
      this.leaves = leaves;
      this.canPatch = true;
    }
    const formulas = [];
    for (const leaf of this.leaves) {
      if (!leaf.whole || leaf.node.dataset?.equation === undefined) continue;
      const formula = this.formulas[Number(leaf.node.dataset.equation)];
      if (!formula) continue;
      leaf.node.dataset.equation = String(formulas.length);
      formulas.push({...formula, start: leaf.first, end: leaf.last});
    }
    this.formulas = formulas;
    return this.source;
  }

  atFormula(element) {
    return this.leaves.find(leaf => leaf.node === element);
  }

  sourceRange(start, end) {
    const leaves = this.leaves.filter(leaf => leaf.first !== null && this.element.contains(leaf.node));
    const first = leaves.find(leaf => leaf.last > start || leaf.first === start) || leaves.at(-1);
    const last = [...leaves].reverse().find(leaf => leaf.first < end || leaf.last === end) || first;
    if (!first || !last || last.last < first.first) return null;
    const range = document.createRange();
    for (const [leaf, point, edge] of [[first, start, "Start"], [end === start ? first : last, end, "End"]]) {
      if (leaf.whole) {
        range["set" + edge + (edge === "End" && end !== start ? "After" : "Before")](leaf.node);
      } else {
        let offset = Math.min(leaf.node.length, Math.max(0, point - leaf.first));
        if (leaf.encode) {
          let low = 0, high = leaf.node.length;
          while (low < high) {
            const middle = (low + high) >> 1;
            if (leaf.encode(leaf.node.data.slice(0, middle)).length < point - leaf.first) low = middle + 1;
            else high = middle;
          }
          offset = low;
        }
        range["set" + edge](leaf.node, offset);
      }
    }
    return range;
  }

  serialize(root) {
    let text = "", pendingBreak = 0;
    const leaves = [];
    const block = tag => /^(?:P|DIV|H[1-6]|PRE|BLOCKQUOTE|UL|OL|TABLE|HR)$/.test(tag);
    const gap = n => { pendingBreak = Math.max(pendingBreak, n); };
    const append = (value, node = null, whole = false, encode = null) => {
      if (!value) return;
      if (pendingBreak) {
        if (text) {
          const existing = text.endsWith("\n\n") ? 2 : Number(text.endsWith("\n"));
          text += "\n".repeat(Math.max(0, pendingBreak - existing));
        }
        pendingBreak = 0;
      }
      if (node) leaves.push({node, first: text.length, last: text.length + value.length, whole, encode});
      text += value;
    };
    const children = (node, context) => Array.from(node.childNodes).forEach(child => visit(child, context));
    const visit = (node, context = {}) => {
      const {cell, depth = 0, inline} = context;
      if (node.nodeType === Node.TEXT_NODE) {
        if (/^\s*$/.test(node.data) && /^(?:ARTICLE|UL|OL|TABLE|TR|THEAD|TBODY|BLOCKQUOTE)$/.test(node.parentNode?.nodeName)) return;
        if (context.literal) append(node.data, node);
        else append(escapePreviewText(node.data), node, false, escapePreviewText);
        return;
      }
      const tag = node.nodeName;
      if (node.dataset?.equation !== undefined) {
        append(node.dataset.source, node, true);
        return;
      }
      if (node.classList?.contains("katex")) {
        const latex = node.querySelector("annotation")?.textContent;
        if (latex) append("$" + latex + "$", node, true);
        return;
      }
      if (tag === "BR") {
        append(cell ? "\u2028" : "\n");
        return;
      }
      if (tag === "UL" || tag === "OL") {
        gap(depth ? 1 : 2);
        const start = Number(node.getAttribute("start") || 1);
        Array.from(node.children).forEach((item, index) => {
          gap(1);
          append("   ".repeat(depth) + (tag === "OL" ? (start + index) + ". " : "- "));
          children(item, {depth: depth + 1, inline: true});
        });
        gap(depth ? 1 : 2);
        return;
      }
      if (tag === "TABLE") {
        gap(2);
        Array.from(node.rows).forEach((row, index) => {
          append("|");
          for (const entry of row.cells) {
            append(" ");
            children(entry, {cell: true, inline: true});
            append(" |");
          }
          if (!index) {
            append("\n|" + Array.from(row.cells, entry => {
              const align = entry.style.textAlign;
              return align === "center" ? " :---: |" : align === "right" ? " ---: |" : align === "left" ? " :--- |" : " --- |";
            }).join(""));
          }
          gap(1);
        });
        gap(2);
        return;
      }
      if (tag === "BLOCKQUOTE") {
        gap(2);
        const quote = this.serialize(node);
        append("> ");
        const base = text.length;
        append(quote.text.replaceAll("\n", "\n> "));
        let line = 0, next = quote.text.indexOf("\n");
        const quotedOffset = offset => {
          while (next !== -1 && next < offset) {
            line++;
            next = quote.text.indexOf("\n", next + 1);
          }
          return base + offset + 2 * line;
        };
        for (const leaf of quote.leaves) {
          leaves.push({...leaf, first: quotedOffset(leaf.first), last: quotedOffset(leaf.last)});
        }
        gap(2);
        return;
      }
      if (tag === "PRE" || tag === "CODE") {
        const code = node.textContent;
        const runs = [...code.matchAll(/\x60+/g)].map(match => match[0].length);
        const ticks = "\x60".repeat(Math.max(tag === "PRE" ? 3 : 1, 1 + Math.max(0, ...runs)));
        const fenced = tag === "PRE";
        if (fenced) gap(2);
        const pad = !fenced && (/^\x60|\x60$/.test(code) || /^ .* $/.test(code)) ? " " : "";
        const language = node.firstElementChild?.className.match(/^language-(\S+)$/)?.[1] || "";
        append(ticks + (fenced ? language + "\n" : pad));
        const body = fenced && node.firstElementChild?.nodeName === "CODE" ? node.firstElementChild : node;
        children(body, {literal: true, inline: true});
        append((fenced && !code.endsWith("\n") ? "\n" : pad) + ticks);
        if (fenced) gap(2);
        return;
      }
      if (tag === "HR") {
        gap(2);
        append("---");
        gap(2);
        return;
      }
      if (block(tag) && !inline) gap(2);
      if (/^H[1-6]$/.test(tag)) append("#".repeat(Number(tag[1])) + " ");
      const wrap = {STRONG: "**", B: "**", EM: "*", I: "*", S: "~~", DEL: "~~", A: "["}[tag];
      if (wrap) append(wrap);
      children(node, context);
      if (tag === "A") append("](" + (node.getAttribute("href") || "").replace(/[() ]/g, encodeURIComponent) + ")");
      else if (wrap) append(wrap);
      if (block(tag)) gap(cell ? 0 : inline ? 1 : 2);
    };
    children(root, {});
    return {text, leaves};
  }
};

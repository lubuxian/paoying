#!/usr/bin/env node
/**
 * Ahead-of-Time (AOT) Tailwind CSS precompiler for Paoying ('泡影').
 * Extracts every static & dynamic utility token from paoying.html and paoying.js
 * and feeds them into vendored tailwindcss.js in Node so WKWebView never runs JIT.
 */

const fs = require("fs");
const path = require("path");

const ROOT_DIR = path.resolve(__dirname, "..");
const HTML_PATH = path.join(ROOT_DIR, "app", "static", "paoying.html");
const JS_PATH = path.join(ROOT_DIR, "app", "static", "paoying.js");
const TAILWIND_JS = path.join(ROOT_DIR, "app", "static", "vendor", "tailwindcss.js");
const OUT_CSS = path.join(ROOT_DIR, "app", "static", "tailwind.compiled.css");

function extractTokens() {
  const html = fs.readFileSync(HTML_PATH, "utf8");
  const js = fs.readFileSync(JS_PATH, "utf8");
  const tokenSet = new Set();

  const addWords = (str) => {
    for (const raw of String(str || "").split(/\s+/)) {
      const w = raw.trim().replace(/^['"`]|['"`]$/g, "");
      if (!w || w.length > 96) continue;
      if (w.startsWith("/") || w.startsWith("http") || w.includes("://")) continue;
      if (/^#/.test(w)) continue;
      if (/^[a-zA-Z0-9_\-:\/.\[\]()%!,]+$/.test(w)) {
        tokenSet.add(w);
      }
    }
  };

  // 1. Static class="..." in HTML
  for (const m of html.matchAll(/\bclass="([^"]+)"/g)) {
    addWords(m[1]);
  }

  // 2. Dynamic :class="..." quoted segments in HTML
  for (const m of html.matchAll(/:class="([^"]+)"/g)) {
    for (const qm of m[1].matchAll(/'([^']+)'/g)) {
      addWords(qm[1]);
    }
  }

  // 3. String literals containing class-like tokens in JS
  for (const m of js.matchAll(/(["'`])([^"'`\n]{2,180})\1/g)) {
    const val = m[2];
    if (
      val.includes("-") &&
      !val.includes("/api/") &&
      !val.includes("://") &&
      /(?:bg-|text-|border-|rounded|px-|py-|pt-|pb-|pl-|pr-|p-|gap-|w-|h-|min-|max-|flex|grid|shadow|opacity-|hover:|focus:|z-)/.test(val)
    ) {
      addWords(val);
    }
  }

  return Array.from(tokenSet);
}

function main() {
  const tokens = extractTokens();
  const joined = tokens.join(" ");
  let compiledStyleEl = null;

  const makeMockEl = (tag) => {
    const obj = {
      tagName: String(tag || "DIV").toUpperCase(),
      attributes: new Map(),
      classList: tokens,
      className: joined,
      textContent: "",
      innerHTML: "",
      outerHTML: `<div class="${joined}"></div>`,
      style: {},
      setAttribute(k, v) { this.attributes.set(k, String(v)); },
      getAttribute(k) {
        if (k === "class") return joined;
        return this.attributes.get(k) || null;
      },
      hasAttribute(k) { return k === "class" || this.attributes.has(k); },
      appendChild(c) { return c; },
      append(c) { return c; },
      remove() {},
    };
    return obj;
  };

  global.window = global;
  global.self = global;
  global.location = { href: "http://127.0.0.1:18960/", pathname: "/" };
  global.MutationObserver = class {
    observe() {}
    disconnect() {}
  };

  const headChildren = [];
  const head = {
    appendChild(el) { headChildren.push(el); return el; },
    append(el) { headChildren.push(el); return el; },
    querySelector() { return null; },
    querySelectorAll() { return []; },
  };
  const body = makeMockEl("body");
  const docEl = makeMockEl("html");

  global.document = {
    head,
    body,
    documentElement: docEl,
    currentScript: { src: "" },
    createElement(tag) {
      const el = makeMockEl(tag);
      if (String(tag).toLowerCase() === "style") compiledStyleEl = el;
      return el;
    },
    createTextNode(t) { return { textContent: String(t || "") }; },
    querySelector(sel) {
      if (sel === 'script[type="text/tailwindcss"]') return null;
      return null;
    },
    querySelectorAll(sel) {
      if (sel && sel.includes("[class]")) return [body];
      return [];
    },
    addEventListener() {},
  };

  require(TAILWIND_JS);

  if (global.window.tailwind) {
    global.window.tailwind.config = {
      theme: { extend: {} },
    };
  }

  setTimeout(() => {
    const css = String(
      (compiledStyleEl && compiledStyleEl.textContent) ||
      headChildren.map((c) => c.textContent || "").join("\n")
    ).trim();

    if (!css || css.length < 25000) {
      console.error(`ERROR: Compiled CSS too small (${css.length} bytes)`);
      process.exit(1);
    }

    const requiredSnippets = ["w-\\[980px\\]", "w-\\[680px\\]", "text-\\[19px\\]", "grid-cols-2"];
    const missing = requiredSnippets.filter((s) => !css.includes(s));
    if (missing.length > 0) {
      console.error("ERROR: Missing expected Tailwind utilities:", missing.join(", "));
      process.exit(1);
    }

    const header = "/* Precompiled AOT Tailwind CSS for Paoying (泡影) — Zero Runtime JIT */\n";
    fs.writeFileSync(OUT_CSS, header + css + "\n", "utf8");
    console.log(`TAILWIND_AOT_OK tokens=${tokens.length} bytes=${Buffer.byteLength(css, "utf8")}`);
  }, 250);
}

main();

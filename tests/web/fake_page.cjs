// app.js와 provider-login.js를 브라우저 없이 실행하는 작은 대역.
// 실제 템플릿이 내보낸 HTML을 읽어 요소를 만들므로 템플릿과 스크립트의 연결도 함께 확인된다.
// 화면 모양과 실제 파일 저장은 확인하지 않는다.
"use strict";
const fs = require("node:fs");

const VOID = new Set(["meta", "link", "input", "br", "img", "hr"]);
const decode = (text) => text.replace(/&#10;/g, "\n").replace(/&lt;/g, "<").replace(/&gt;/g, ">")
  .replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, "&");
const dataName = (key) => `data-${key.replace(/[A-Z]/g, (char) => `-${char.toLowerCase()}`)}`;

class FakeNode {
  constructor(tag, attributes = {}) {
    this.tagName = tag;
    this.attributes = { ...attributes };
    this.children = [];
    this.parent = null;
    this.handlers = {};
    this.hidden = "hidden" in attributes;
    this.disabled = "disabled" in attributes;
    this.checked = "checked" in attributes;
    this.value = attributes.value ?? "";
    this.files = [];
    if (attributes.type === "file") {
      Object.defineProperty(this, "value", {
        get: () => this.files[0]?.name || "",
        set: (value) => { if (value === "") this.files = []; },
      });
    }
    this.style = {};
    this.dataset = new Proxy({}, {
      get: (_, key) => this.attributes[dataName(String(key))],
      set: (_, key, value) => { this.attributes[dataName(String(key))] = String(value); return true; },
    });
    const names = () => new Set((this.attributes.class || "").split(/\s+/).filter(Boolean));
    const save = (set) => { this.attributes.class = [...set].join(" "); };
    this.classList = {
      contains: (name) => names().has(name),
      add: (name) => { const set = names(); set.add(name); save(set); },
      remove: (name) => { const set = names(); set.delete(name); save(set); },
      toggle: (name, force) => {
        const on = force ?? !names().has(name);
        this.classList[on ? "add" : "remove"](name);
        return on;
      },
    };
  }
  get className() { return this.attributes.class || ""; }
  set className(value) { this.attributes.class = value; }
  get textContent() {
    return this.children.map((child) => (typeof child === "string" ? child : child.textContent)).join("");
  }
  set textContent(value) { this.children = [String(value)]; }
  append(...items) {
    items.forEach((item) => { if (typeof item !== "string") item.parent = this; this.children.push(item); });
  }
  replaceChildren(...items) { this.children = []; this.append(...items); }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter((child) => child !== this); }
  removeAttribute(name) { delete this.attributes[name]; if (name in this) this[name] = false; }
  setAttribute(name, value) { this.attributes[name] = String(value); if (typeof this[name] === "boolean") this[name] = true; }
  addEventListener(type, handler) { (this.handlers[type] ||= []).push(handler); }
  removeEventListener(type, handler) { this.handlers[type] = (this.handlers[type] || []).filter((one) => one !== handler); }
  dispatchEvent(event) {
    const seen = { type: event.type, target: this, preventDefault() {} };
    for (let node = this; node; node = event.bubbles ? node.parent : null) {
      (node.handlers[event.type] || []).forEach((handler) => handler(seen));
    }
  }
  click() {
    if (this.tagName === "a" && this.download) page.downloads.push(this.download);
    else this.dispatchEvent(new Event("click", { bubbles: true }));
  }
  scrollIntoView() {}
  focus() { page.focused = this; }
  *walk() {
    for (const child of this.children) {
      if (typeof child !== "string") { yield child; yield* child.walk(); }
    }
  }
  matches(selector) {
    return selector.split(",").some((part) => {
      const [, tag, rest] = /^\s*([a-z0-9]*)(.*?)\s*$/.exec(part);
      if (tag && tag !== this.tagName) return false;
      const tests = rest.match(/\[[^\]]+\]|:checked|\.[\w-]+|#[\w-]+/g) || [];
      if (tests.join("") !== rest) throw new Error(`대역이 모르는 선택자: ${selector}`);
      return tests.every((test) => {
        if (test === ":checked") return this.checked;
        if (test[0] === ".") return this.classList.contains(test.slice(1));
        if (test[0] === "#") return this.attributes.id === test.slice(1);
        const [, name, , value] = /^\[([\w-]+)(="(.*)")?\]$/.exec(test);
        return name in this.attributes && (value === undefined || this.attributes[name] === value);
      });
    });
  }
  querySelectorAll(selector) { return [...this.walk()].filter((node) => node.matches(selector)); }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

const parse = (html) => {
  const root = new FakeNode("root");
  let current = root;
  for (const [, closing, tag, attributes, text] of html.matchAll(/<(\/?)([a-zA-Z0-9]+)([^>]*)>|([^<]+)|<!/g)) {
    if (text !== undefined) current.append(decode(text));
    else if (!tag) continue;
    else if (closing) {
      while (current !== root && current.tagName !== tag) current = current.parent;
      if (current !== root) current = current.parent;
    } else {
      const found = {};
      for (const [, name, , value] of attributes.matchAll(/([\w-]+)(="([^"]*)")?/g)) found[name] = decode(value ?? "");
      const node = new FakeNode(tag, found);
      current.append(node);
      if (!VOID.has(tag)) current = node;
    }
  }
  return root;
};

const input = JSON.parse(fs.readFileSync(0, "utf8"));
const root = parse(input.html);
const page = { calls: [], downloads: [], asked: [], answer: true, mocks: input.mocks, focused: null };
globalThis.document = {
  body: root.querySelector("body"),
  getElementById: (id) => root.querySelector(`#${id}`),
  querySelector: (selector) => root.querySelector(selector),
  querySelectorAll: (selector) => root.querySelectorAll(selector),
  createElement: (tag) => new FakeNode(tag),
  addEventListener() {},
};
globalThis.window = globalThis;
const onWindow = {};
globalThis.addEventListener = (name, listener) => (onWindow[name] ??= []).push(listener);
globalThis.confirm = (message) => { page.asked.push(message); return page.answer; };
// 창을 닫을 때 브라우저가 되묻게 했는지
page.leaveIsQuestioned = () => {
  const event = new Event("beforeunload", { cancelable: true });
  (onWindow.beforeunload ?? []).forEach((listener) => listener(event));
  return event.defaultPrevented;
};
globalThis.print = () => {};
globalThis.Option = function Option(text, value) {
  const node = new FakeNode("option", { value });
  node.textContent = text;
  return node;
};
URL.createObjectURL = () => "blob:fake";
URL.revokeObjectURL = () => {};

const used = {};
globalThis.fetch = async (url, options = {}) => {
  const record = { url: String(url), fields: {} };
  if (typeof options.body === "string") record.fields = JSON.parse(options.body);
  else if (options.body) for (const [key, value] of options.body.entries()) record.fields[key] = value.name ?? value;
  page.calls.push(record);
  const list = [].concat(page.mocks[url] ?? { status: 404 });
  const mock = list[Math.min(used[url] = (used[url] ?? -1) + 1, list.length - 1)];
  if (mock.delay) {
    await new Promise((done, fail) => {
      setTimeout(done, mock.delay);
      options.signal?.addEventListener("abort", () => fail(options.signal.reason));
    });
  }
  if (mock.networkError) throw new TypeError("Failed to fetch");
  const body = typeof mock.body === "string" ? mock.body : JSON.stringify(mock.body ?? {});
  return new Response(body, { status: mock.status ?? 200, headers: mock.headers ?? {} });
};

// 시나리오에서 쓰는 짧은 이름들
const $ = (selector) => document.querySelector(selector);
const wait = (ms = 20) => new Promise((done) => setTimeout(done, ms));
const tick = async (selector) => { $(selector).click(); await wait(); };
const type = (selector, value) => { $(selector).value = value; $(selector).dispatchEvent(new Event("input", { bubbles: true })); };
const pick = async (selector) => {
  const node = $(selector);
  if (node.disabled) throw new Error(`꺼져 있어 고를 수 없음: ${selector}`);
  root.querySelectorAll(`input[name="${node.attributes.name}"]`).forEach((other) => { other.checked = false; });
  node.checked = true;
  node.dispatchEvent(new Event("change", { bubbles: true }));
  await wait();
};
const attach = async (selector, name, text = "x") => {
  $(selector).files = [new File([text], name)];
  $(selector).dispatchEvent(new Event("change", { bubbles: true }));
  await wait();
};
const submit = async (ms = 20) => { $("#generator-form").dispatchEvent(new Event("submit")); await wait(ms); };
const lastCall = (url) => page.calls.filter((call) => call.url === url).at(-1);

(async () => {
  for (const script of input.scripts) new Function(script)();
  const scenario = new Function(
    "page", "$", "wait", "tick", "type", "pick", "attach", "submit", "lastCall",
    `return (async () => { ${input.scenario} })();`,
  );
  const result = await scenario(page, $, wait, tick, type, pick, attach, submit, lastCall);
  fs.writeSync(1, JSON.stringify(result ?? null));
  process.exit(0);
})().catch((error) => { console.error(error); process.exit(1); });

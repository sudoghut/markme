/**
 * 小图 ↔ 表格行定位（docs/add-card-row-link.md，M23）的测试（`npm test`，Node 内置 `node:test`）。
 *
 * `public/jump.js` 放进一个**手写的最小假 DOM** 里执行（`node:vm`，不引测试框架、不引 jsdom）：
 * 只实现脚本用到的那几个 API，几何由一个「文档 + 一个可滚动的表格框」的小模型算出来。
 * 组件输出不在这里测（`.tsx` + `@/` 别名，`node --test` 跑不了，规格 §5「测试」）：由实测核对 DOM 计数。
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, test } from "node:test";
import { inspect } from "node:util";
import vm from "node:vm";
import { JUMP_HINT, JUMP_SRC, jumpEnabled, toCardLabel, toRowLabel } from "./jump.ts";

const SRC = readFileSync(join(import.meta.dirname, "..", "public", "jump.js"), "utf8").replace(/\r\n/g, "\n");

// ---------------------------------------------------------------------------
// 假 DOM
// ---------------------------------------------------------------------------

type Rect = { top: number; bottom: number };

/** 只认 `tag`、`.class`、`[attr]`、`[attr="v"]` 的组合，逗号分隔；引号里的反斜杠转义按 CSS 规则还原。 */
function matches(el: El, selector: string): boolean {
  return selector.split(",").some((one) => {
    const s = one.trim();
    const tag = /^[a-z]+/.exec(s)?.[0];
    if (tag && el.tagName !== tag.toUpperCase()) return false;
    for (const m of s.replace(/\[[^\]]*\]/g, "").matchAll(/\.([\w-]+)/g)) if (!el.classList.contains(m[1]!)) return false;
    for (const m of s.matchAll(/\[([\w-]+)(?:="((?:\\.|[^"\\])*)")?\]/g)) {
      const v = el.getAttribute(m[1]!);
      if (v === null) return false;
      if (m[2] !== undefined && v !== m[2].replace(/\\(.)/g, "$1")) return false;
    }
    return true;
  });
}

class El {
  tagName: string;
  attrs = new Map<string, string>();
  classList: { contains(c: string): boolean; add(c: string): void; remove(c: string): void; set: Set<string> };
  parentNode: El | null = null;
  children: El[] = [];
  /** 显式设过的 tabIndex；没设过时按浏览器的默认值（按钮 0，其余 -1）。 */
  private tabSet: number | null = null;
  /** 类名操作与回流的先后（核对「摘类 → 回流 → 加类」）。 */
  log: string[] = [];
  reflows = 0;
  scrollTop = 0;
  clientHeight = 0;
  clientTop = 0;
  scrollHeight = 0;
  offsetHeight = 0;
  rect: () => Rect = () => ({ top: 0, bottom: 0 });
  doc!: FakeDoc;
  scrolledIntoView: unknown[] = [];
  focusCalls: unknown[] = [];
  constructor(tag: string, attrs: Record<string, string> = {}) {
    this.tagName = tag.toUpperCase();
    for (const [k, v] of Object.entries(attrs)) this.attrs.set(k, v);
    const set = new Set((attrs.class ?? "").split(" ").filter(Boolean));
    this.classList = {
      set,
      contains: (c) => set.has(c),
      add: (c) => {
        this.log.push(`add:${c}`);
        set.add(c);
      },
      remove: (c) => {
        this.log.push(`remove:${c}`);
        set.delete(c);
      },
    };
  }
  append(...kids: El[]): this {
    for (const k of kids) {
      k.parentNode = this;
      this.children.push(k);
    }
    return this;
  }
  getAttribute(k: string): string | null {
    return this.attrs.get(k) ?? null;
  }
  closest(sel: string): El | null {
    for (let e: El | null = this; e; e = e.parentNode) if (matches(e, sel)) return e;
    return null;
  }
  querySelector(sel: string): El | null {
    for (const k of this.children) {
      if (matches(k, sel)) return k;
      const hit = k.querySelector(sel);
      if (hit) return hit;
    }
    return null;
  }
  getBoundingClientRect(): Rect {
    return this.rect();
  }
  get offsetWidth(): number {
    this.reflows++;
    this.log.push("reflow");
    return 136;
  }
  get tabIndex(): number {
    return this.tabSet ?? (this.tagName === "BUTTON" ? 0 : -1);
  }
  set tabIndex(v: number) {
    this.tabSet = v;
  }
  /** 断言失败时只打印一行：默认会把整个互相引用的假 DOM 展开，慢到像是卡死。 */
  [inspect.custom](): string {
    return `<${this.tagName.toLowerCase()} ${[...this.attrs].map(([k, v]) => `${k}="${v}"`).join(" ")}>`;
  }
  /** 与浏览器一致：<th> / <figure> 这类元素**没显式设过 tabindex 就不可聚焦**，focus() 什么都不做。 */
  focus(opts?: unknown): void {
    this.focusCalls.push(opts);
    if (this.tagName !== "BUTTON" && this.tabSet === null) return;
    this.doc.activeElement = this;
  }
  /** 卡片被滚进视口时文档跟着滚（由 build 接上），好核对 pushState 是否在这之前。 */
  onScrollIntoView: (() => void) | null = null;
  scrollIntoView(opts?: unknown): void {
    this.scrolledIntoView.push(opts);
    this.onScrollIntoView?.();
  }
}

type Listener = (e: unknown) => void;
type FakeDoc = { activeElement: El | null };

const BOX_TOP = 1000; // 表格框在文档里的顶边
const HEAD = 60; // sticky 表头高
const ROW = 40;
const CLIENT = 400; // 框的可视高度

type World = ReturnType<typeof build>;

/**
 * 一页：一个可滚动的表格框（`role="region"`，sticky 表头），每只一行；下方一个小图阵列。
 * `missing` 里的代码是「数据缺失」行：有行表头（`th[data-s]`），没有 `td.jr`。
 */
function build(symbols: string[], opts: { missing?: string[]; scripting?: boolean; border?: number } = {}) {
  const doc: FakeDoc & {
    listeners: Map<string, Listener[]>;
    root: El;
    querySelector(s: string): El | null;
    addEventListener(t: string, f: Listener): void;
  } = {
    activeElement: null,
    listeners: new Map(),
    root: new El("body"),
    querySelector(s) {
      return this.root.querySelector(s);
    },
    addEventListener(t, f) {
      this.listeners.set(t, [...(this.listeners.get(t) ?? []), f]);
    },
  };
  const win = {
    scrollY: 0,
    scrollCalls: [] as { top: number; behavior: string }[],
    pushCalls: [] as unknown[][],
    pushAt: [] as { y: number; boxTop: number }[],
    listeners: new Map<string, Listener[]>(),
    selection: "",
    addEventListener(t: string, f: Listener) {
      this.listeners.set(t, [...(this.listeners.get(t) ?? []), f]);
    },
    matchMedia: (q: string) => ({ matches: q === "(scripting: enabled)" && opts.scripting !== false }),
    scrollTo(o: { top: number; behavior: string }) {
      this.scrollCalls.push(o);
      this.scrollY = o.top;
    },
    getSelection() {
      return { toString: () => win.selection };
    },
    history: {
      // 记下调用那一刻的滚动状态：浏览器在 pushState 时把**离开的那一条**记录的滚动位置存下来，
      // 所以 pushState 必须在任何滚动之前，「后退」才回得到出发处。
      pushState: (...a: unknown[]) => {
        win.pushCalls.push(a);
        win.pushAt.push({ y: win.scrollY, boxTop: box.scrollTop });
      },
    },
  };
  const mk = (tag: string, attrs: Record<string, string> = {}) => {
    const e = new El(tag, attrs);
    e.doc = doc;
    return e;
  };

  const box = mk("div", { role: "region" });
  const boxTop = () => BOX_TOP - win.scrollY;
  box.rect = () => ({ top: boxTop(), bottom: boxTop() + CLIENT });
  box.clientHeight = CLIENT;
  box.clientTop = opts.border ?? 0; // 框的上边框：内容（表头、行）从边框之下开始
  box.scrollHeight = HEAD + ROW * symbols.length;
  // <thead> 本身**不是** sticky（钉住的是它的格子），所以它的矩形随框内滚动走；脚本只能用它的高度。
  const thead = mk("thead");
  thead.offsetHeight = HEAD;
  thead.rect = () => ({ top: boxTop() + box.clientTop - box.scrollTop, bottom: boxTop() + box.clientTop - box.scrollTop + HEAD });
  const tbody = mk("tbody");
  const rows = new Map<string, { tr: El; th: El; td: El | null; btn: El | null }>();
  symbols.forEach((sym, i) => {
    const tr = mk("tr");
    tr.rect = () => {
      const top = boxTop() + box.clientTop + HEAD + ROW * i - box.scrollTop;
      return { top, bottom: top + ROW };
    };
    const th = mk("th", { scope: "row", class: "frozen-col", "data-s": sym });
    tr.append(th);
    let td: El | null = null;
    let btn: El | null = null;
    if (!opts.missing?.includes(sym)) {
      td = mk("td", { class: "jr" });
      btn = mk("button", { class: "jump" });
      td.append(mk("span"), btn);
      tr.append(td);
    }
    tbody.append(tr);
    rows.set(sym, { tr, th, td, btn });
  });
  box.append(mk("table").append(thead, tbody));
  const grid = mk("div");
  const cards = new Map<string, { fig: El; btn: El; svg: El }>();
  for (const sym of symbols) {
    const fig = mk("figure", { "data-c": sym });
    const svg = mk("svg");
    const btn = mk("button", { class: "jump" });
    fig.append(mk("figcaption"), mk("div").append(svg), btn);
    grid.append(fig);
    fig.onScrollIntoView = () => {
      win.scrollY = 3000 + 160 * cards.size; // 阵列在表格下方
    };
    cards.set(sym, { fig, btn, svg });
  }
  const elsewhere = mk("p");
  doc.root.append(box, grid, elsewhere);

  const escape = (s: string) => s.replace(/[^A-Za-z0-9_-]/g, (c) => `\\${c}`);
  vm.runInNewContext(SRC, { window: win, document: doc, CSS: { escape } });

  const click = (target: El, init: Partial<{ button: number; detail: number; ctrlKey: boolean; metaKey: boolean; shiftKey: boolean; altKey: boolean }> = {}) => {
    const e = { target, button: 0, detail: 1, ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, defaultPrevented: false, ...init };
    for (const f of doc.listeners.get("click") ?? []) f(e);
  };
  const popstate = () => {
    for (const f of win.listeners.get("popstate") ?? []) f({ state: null });
  };
  return { doc, win, box, rows, cards, elsewhere, click, popstate };
}

const SYMS = Array.from({ length: 17 }, (_, i) => `S${String(i).padStart(2, "0")}`);
/** vm 里的对象原型来自另一个 realm，deepStrictEqual 会因原型不同而失败；比较前转成本 realm 的纯数据。 */
const plain = (x: unknown) => JSON.parse(JSON.stringify(x)) as unknown;
/**
 * 焦点断言只比引用。不用 `assert.equal`：它失败时生成的差异会忽略 `inspect.custom`、把整个互相引用的假 DOM
 * 逐层展开，慢到像是卡死（实测超过 90 秒）。
 */
function focusIs(w: World, want: El | null): void {
  const got = w.doc.activeElement;
  assert.ok(got === want, `焦点应在 ${want ? inspect(want) : "null"}，实际在 ${got ? inspect(got) : "null"}`);
}
const row = (w: World, s: string) => w.rows.get(s)!;
const card = (w: World, s: string) => w.cards.get(s)!;

// ---------------------------------------------------------------------------

describe("lib/jump.ts", () => {
  test("jumpEnabled：只有 ok 为真（§4.1）", () => {
    assert.equal(jumpEnabled("ok"), true);
    for (const m of ["unavailable", "hidden", "", null, undefined]) assert.equal(jumpEnabled(m), false, String(m));
  });
  test("文案", () => {
    assert.equal(toRowLabel("NVDA"), "表中定位 NVDA");
    assert.equal(toCardLabel("NVDA"), "NVDA 的分布小图");
    assert.match(JUMP_HINT, /10日区间/);
    assert.equal(JUMP_SRC, "/jump.js");
  });
  // 按 LF 计：`.gitattributes` 是 `* text=auto eol=lf`，检出与部署的都是 LF。
  test("public/jump.js ≤ 3 KB（§5 的上限，按 LF 计）", () => {
    assert.ok(Buffer.byteLength(SRC, "utf8") <= 3072, `${Buffer.byteLength(SRC, "utf8")} B`);
  });
});

describe("小图 → 行（§4.2）", () => {
  test("URL 不变：pushState(null, \"\") 一次、不带 URL", () => {
    const w = build(SYMS);
    w.click(card(w, "S10").svg);
    assert.deepEqual(plain(w.win.pushCalls), [[null, ""]]);
  });

  test("pushState 在任何滚动之前（否则出发那一条历史记录存下的是落点，「后退」回不去）", () => {
    const w = build(SYMS);
    w.win.scrollY = 2500;
    w.click(card(w, "S08").svg);
    assert.deepEqual(plain(w.win.pushAt), [{ y: 2500, boxTop: 0 }]);
    assert.notEqual(w.win.scrollY, 2500);
    assert.notEqual(w.box.scrollTop, 0);
  });

  test("行不完整可见 → 框内把行顶放到表头下 8px；文档把框顶滚到 y=8，instant", () => {
    const w = build(SYMS);
    w.click(card(w, "S08").svg);
    // 行在框内容里是 380–420，可视区只有 400 → 要滚：380 − 60 − 8 = 312
    assert.equal(w.box.scrollTop, 312);
    assert.deepEqual(plain(w.win.scrollCalls), [{ top: BOX_TOP - 8, behavior: "instant" }]);
  });

  test("行已完整可见 → 框内不动", () => {
    const w = build(SYMS);
    w.click(card(w, "S02").svg);
    assert.equal(w.box.scrollTop, 0);
    assert.equal(w.win.scrollCalls.length, 1);
  });

  test("被表头盖住的行（框已往下滚）→ 往回滚，夹在 0", () => {
    const w = build(SYMS);
    w.box.scrollTop = 300;
    w.click(card(w, "S00").svg);
    assert.equal(w.box.scrollTop, 0);
    w.box.scrollTop = 300;
    w.click(card(w, "S03").svg); // 60+120−300 → 顶边在表头之上
    assert.equal(w.box.scrollTop, 300 + (60 + 120 - 300) - 60 - 8);
  });

  test("框已滚过、目标行藏在钉住的表头底下 → 也算不可见，要滚（<thead> 的矩形已随框滚走，不能拿来比）", () => {
    const w = build(SYMS);
    w.box.scrollTop = 200; // S04 在内容 220–260 → 框内 20–60，正好被 60px 的表头盖住
    w.click(card(w, "S04").svg);
    assert.equal(w.box.scrollTop, 200 + (60 + 160 - 200) - 60 - 8);
  });

  test("框有上边框时，表头底边从边框之下算（clientTop）", () => {
    const w = build(SYMS, { border: 1 });
    w.click(card(w, "S08").svg);
    assert.equal(w.box.scrollTop, 312);
  });

  test("末行 → 夹在最大滚动量", () => {
    const w = build(SYMS);
    w.click(card(w, "S16").svg);
    assert.equal(w.box.scrollTop, HEAD + ROW * 17 - CLIENT);
  });

  test("文档已经滚过：框顶仍落在 y=8", () => {
    const w = build(SYMS);
    w.win.scrollY = 2500;
    w.click(card(w, "S05").svg);
    assert.deepEqual(plain(w.win.scrollCalls), [{ top: BOX_TOP - 8, behavior: "instant" }]);
  });

  test("同一目标连点两次：摘类 → 回流 → 加类（动画才会重放）", () => {
    const w = build(SYMS);
    w.click(card(w, "S01").svg);
    const tr = row(w, "S01").tr;
    tr.log.length = 0;
    w.click(card(w, "S01").svg);
    assert.deepEqual(tr.log, ["remove:jump-hit", "remove:jump-hit", "reflow", "add:jump-hit"]);
  });

  test("目标 <tr> 拿到 jump-hit，并强制回流；上一个目标被摘掉", () => {
    const w = build(SYMS);
    w.click(card(w, "S01").svg);
    const a = row(w, "S01").tr;
    assert.ok(a.classList.contains("jump-hit"));
    assert.ok(a.reflows >= 1);
    w.click(card(w, "S04").svg);
    assert.ok(!a.classList.contains("jump-hit"));
    assert.ok(row(w, "S04").tr.classList.contains("jump-hit"));
  });

  test("焦点落在行表头：tabIndex -1，preventScroll", () => {
    const w = build(SYMS);
    w.click(card(w, "S07").svg);
    const th = row(w, "S07").th;
    assert.equal(th.tabIndex, -1);
    assert.deepEqual(plain(th.focusCalls), [{ preventScroll: true }]);
    focusIs(w, th);
  });

  test("「数据缺失」行（没有 td.jr）照样能被定位到", () => {
    const w = build(SYMS, { missing: ["S09"] });
    w.click(card(w, "S09").svg);
    focusIs(w, row(w, "S09").th);
    assert.ok(row(w, "S09").tr.classList.contains("jump-hit"));
  });

  test("代码里带 . 的标的（BRK.B）被正确转义", () => {
    const w = build(["AAPL", "BRK.B", "BRKXB"]);
    w.click(card(w, "BRK.B").svg);
    focusIs(w, row(w, "BRK.B").th);
  });
});

describe("行 → 小图（§4.3）", () => {
  test("点 td.jr（或里面的内容）→ 卡片居中、高亮、拿到焦点，pushState 一次", () => {
    const w = build(SYMS);
    w.click(row(w, "S12").td!.children[0]!);
    const c = card(w, "S12").fig;
    assert.deepEqual(plain(c.scrolledIntoView), [{ block: "center", behavior: "instant" }]);
    assert.ok(c.classList.contains("jump-hit"));
    assert.equal(c.tabIndex, -1);
    focusIs(w, c);
    assert.deepEqual(plain(w.win.pushCalls), [[null, ""]]);
    assert.equal(w.win.scrollCalls.length, 0);
  });

  test("pushState 在卡片滚进视口之前（否则「后退」停在卡片上，回不到表格那一行）", () => {
    const w = build(SYMS);
    w.win.scrollY = 1200;
    w.click(row(w, "S12").td!.children[0]!);
    assert.deepEqual(plain(w.win.pushAt), [{ y: 1200, boxTop: 0 }]);
    assert.notEqual(w.win.scrollY, 1200);
  });

  test("点行里别的格子（行表头）不触发", () => {
    const w = build(SYMS);
    w.click(row(w, "S12").th);
    assert.equal(w.win.pushCalls.length, 0);
  });
});

describe("往返：键盘定位后「后退」把焦点还回去（§4.2）", () => {
  test("键盘（detail 0）→ popstate → 焦点回到出发的按钮", () => {
    const w = build(SYMS);
    const btn = card(w, "S03").btn;
    w.click(btn, { detail: 0 });
    focusIs(w, row(w, "S03").th);
    w.popstate();
    focusIs(w, btn);
    assert.deepEqual(plain(btn.focusCalls.at(-1)), { preventScroll: true });
  });

  test("反方向同样还原", () => {
    const w = build(SYMS);
    const btn = row(w, "S03").btn!;
    w.click(btn, { detail: 0 });
    w.popstate();
    focusIs(w, btn);
  });

  test("焦点已被读者移走 → 不动", () => {
    const w = build(SYMS);
    w.click(card(w, "S03").btn, { detail: 0 });
    const other = row(w, "S08").th;
    other.tabIndex = -1; // 读者 Tab 到了别处（这里用一个可聚焦的元素代替）
    other.focus();
    w.popstate();
    focusIs(w, other);
  });

  test("鼠标定位不记", () => {
    const w = build(SYMS);
    const svg = card(w, "S03").svg;
    svg.tabIndex = -1; // 让「误把鼠标出发点记下来」在这里看得见：它若被还原焦点，焦点就会落到这里
    w.click(svg);
    w.popstate();
    focusIs(w, row(w, "S03").th);
    assert.equal(svg.focusCalls.length, 0);
  });

  test("键盘定位之后又用鼠标定位一次 → 旧记录被清掉", () => {
    const w = build(SYMS);
    w.click(card(w, "S03").btn, { detail: 0 });
    w.click(card(w, "S03").svg); // 同一目标，焦点仍在 S03 的行表头
    w.popstate();
    focusIs(w, row(w, "S03").th);
  });

  test("popstate 监听挂在 window 上，document 上没有", () => {
    const w = build(SYMS);
    assert.equal(w.win.listeners.get("popstate")?.length, 1);
    assert.equal(w.doc.listeners.get("popstate"), undefined);
  });
});

describe("不触发、不抛错（§4.2、§4.4）", () => {
  const none = (w: World) => {
    assert.equal(w.win.pushCalls.length, 0);
    assert.equal(w.win.scrollCalls.length, 0);
    assert.equal(w.box.scrollTop, 0);
    focusIs(w, null);
  };
  for (const k of ["ctrlKey", "metaKey", "shiftKey", "altKey"] as const) {
    test(`按着 ${k}`, () => {
      const w = build(SYMS);
      w.click(card(w, "S10").svg, { [k]: true });
      none(w);
    });
  }
  test("非主键（中键）", () => {
    const w = build(SYMS);
    w.click(card(w, "S10").svg, { button: 1 });
    none(w);
  });
  test("鼠标点击时有文字选择", () => {
    const w = build(SYMS);
    w.win.selection = "S10";
    w.click(card(w, "S10").svg);
    none(w);
  });
  test("有残留选择、但是键盘触发 → 照常定位", () => {
    const w = build(SYMS);
    w.win.selection = "S10";
    w.click(card(w, "S10").btn, { detail: 0 });
    assert.equal(w.win.pushCalls.length, 1);
  });
  test("点在别处", () => {
    const w = build(SYMS);
    w.click(w.elsewhere);
    none(w);
  });
  test("找不到目标", () => {
    const w = build(SYMS);
    card(w, "S10").fig.attrs.set("data-c", "NOPE");
    assert.doesNotThrow(() => w.click(card(w, "S10").svg));
    none(w);
  });
  test("不认识 scripting 媒体特性（matches 为假）→ 根本不挂监听器", () => {
    const w = build(SYMS, { scripting: false });
    assert.equal(w.doc.listeners.size, 0);
    assert.equal(w.win.listeners.size, 0);
  });
});

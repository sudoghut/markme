/* 小图 ↔ 表格行的双向定位（docs/add-card-row-link.md，约定见 lib/jump.ts）。
   URL 不变，不发请求，不持久化。≤ 3 KB（lib/jump.test.ts）。 */
(function () {
  "use strict";
  var w = window, d = document;
  // 与 CSS 同一门槛（§4.4）
  if (!w.matchMedia || !w.matchMedia("(scripting: enabled)").matches) return;
  var hit = null; // 上一个高亮
  var back = null; // 键盘定位的出发点 { from, to }（§4.2）

  function find(tag, attr, sym) {
    return d.querySelector(tag + "[data-" + attr + '="' + CSS.escape(sym) + '"]');
  }

  function flash(el) {
    if (hit) hit.classList.remove("jump-hit");
    el.classList.remove("jump-hit");
    void el.offsetWidth; // 回流：连点同一个目标也重放动画
    el.classList.add("jump-hit");
    hit = el;
  }

  // 小图 → 行：框内把行带到表头下方（已完整可见不动），框顶滚到视口 y=8（§4.2）
  function toRow(th) {
    var tr = th.parentNode, box = th.closest('[role="region"]'), head = box && box.querySelector("thead");
    if (box && head) {
      // 钉住的是表头格子，<thead> 会随框滚走：表头底边 = 框顶 + 表头高
      var b = box.getBoundingClientRect(), r = tr.getBoundingClientRect();
      var hb = b.top + box.clientTop + head.offsetHeight;
      if (r.top < hb || r.bottom > b.top + box.clientTop + box.clientHeight) {
        var max = box.scrollHeight - box.clientHeight;
        box.scrollTop = Math.max(0, Math.min(max, box.scrollTop + r.top - hb - 8));
      }
      w.scrollTo({ top: box.getBoundingClientRect().top + w.scrollY - 8, behavior: "instant" });
    }
    flash(tr);
  }

  d.addEventListener("click", function (e) {
    if (e.defaultPrevented || e.button !== 0 || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    var src = e.target && e.target.closest ? e.target.closest("figure[data-c],td.jr") : null;
    if (!src) return;
    // 鼠标拖选文字时不定位；键盘触发（detail 0）不看残留的选择
    if (e.detail > 0 && String(w.getSelection()) !== "") return;
    var target, row = src.tagName === "FIGURE";
    if (row) {
      target = find("th", "s", src.getAttribute("data-c"));
    } else {
      var tr = src.closest("tr"), th = tr && tr.querySelector("th[data-s]");
      target = th && find("figure", "c", th.getAttribute("data-s"));
    }
    if (!target) return;
    back = null;
    w.history.pushState(null, "");
    if (row) {
      toRow(target);
    } else {
      target.scrollIntoView({ block: "center", behavior: "instant" });
      flash(target);
    }
    target.tabIndex = -1;
    target.focus({ preventScroll: true });
    if (e.detail === 0) back = { from: e.target, to: target };
  });

  // 「后退」：滚动由浏览器还原；键盘定位的焦点在这里还原（已被移走就不动）
  w.addEventListener("popstate", function () {
    if (back && d.activeElement === back.to) back.from.focus({ preventScroll: true });
    back = null;
  });
})();

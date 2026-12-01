/* 公共前端工具。所有请求只打本文件定义的两个函数，不许各页面自己写 fetch，
   否则错误码处理会散在各处，最后没人记得 1004 该不该报错。 */

const EL = (sel, root = document) => root.querySelector(sel);
const ELS = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/** 金额：后端一律传元，这里才转万元展示 */
const wan = (v) => (v === null || v === undefined || isNaN(v)) ? "—" : (Number(v) / 10000).toFixed(1) + " 万";
const num = (v) => (v === null || v === undefined || v === "") ? "—" : Number(v).toLocaleString("zh-CN");

/** 统一请求：HTTP 200 + 业务 code，只有超限是 413 */
async function api(path, { method = "GET", body = null, form = null } = {}) {
  const opt = { method, headers: {} };
  if (form) { opt.body = form; }
  else if (body) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const res = await fetch(path, opt);
  let json;
  try { json = await res.json(); } catch (e) { json = { code: 1003, msg: "响应不是 JSON" }; }
  if (json.code !== 0) {
    const err = new Error(json.msg || "请求失败");
    err.code = json.code;
    throw err;
  }
  return json.data;
}

/** 错误码 → 页面提示，1004 不当成失败，只提示降级 */
function errText(e) {
  const map = {
    1001: "参数不全", 1002: "只接受 .docx", 1003: "抽取失败",
    1004: "样本不足，已降级", 1005: "超过最大步数",
  };
  return map[e.code] ? `${map[e.code]}（${e.message}）` : e.message;
}

/** 降级口径 → 中文标注，绝不许把 L2 显示成标准口径 */
const FALLBACK_LABEL = {
  1: { text: "标准口径", cls: "ok" },
  2: { text: "全市口径，岗位族差异已忽略", cls: "warn" },
  3: { text: "区域口径，含跨城差异", cls: "warn" },
  4: { text: "仅参考，不建议直接使用", cls: "danger" },
};

function tag(text, cls) { return `<span class="tag ${cls}">${text}</span>`; }

/** 健康检查：正常时不打扰（常态不显示），只有服务异常才在右上角亮一条 */
async function probe() {
  const el = EL("#conn");
  if (!el) return;
  try {
    await api("/api/health");
    el.hidden = true;
  } catch (e) {
    el.hidden = false;
    el.textContent = "服务异常";
    el.className = "conn bad";
    // 离线演示：页面本身与内置示例照常可见，只是不能上传/实时推演
    if (!EL("#offlineTip")) {
      const d = document.createElement("div");
      d.id = "offlineTip";
      d.className = "bar";
      d.style.cssText = "margin:12px 18px 0;border-color:#ecd9a8;background:#fff8e6;color:#7a5510";
      d.innerHTML = "<b>离线演示模式</b>：后端接口不可达，页面结构与内置示例仍可查看；上传、实时推演与导出需等接口恢复。";
      const nav = EL(".topbar");
      if (nav && nav.parentNode) nav.parentNode.insertBefore(d, nav.nextSibling);
      else document.body.insertBefore(d, document.body.firstChild);
    }
  }
}

document.addEventListener("DOMContentLoaded", probe);


/* ================= 动效层（v9） =================
   三条规矩：位移 ≤16px、只播一次、必须能被 prefers-reduced-motion 关掉。
   动态插入的内容（推演八块、时间轴）渲染完调用一次 boostMotion() 即可。 */
const MOTION_OK = !(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);

function fmtCount(v, dec) {
  const n = Number(v);
  return dec > 0 ? n.toFixed(dec) : Math.round(n).toLocaleString("zh-CN");
}

/** 数字滚动：元素进入视口才涨，涨完停在准确值（不是四舍五入后的假数） */
function initCount() {
  const els = ELS("[data-count-to]");
  if (!els.length) return;
  const run = (el) => {
    if (el.dataset.done) return;
    el.dataset.done = "1";
    const to = Number(el.dataset.countTo || 0);
    const dec = Number(el.dataset.countDec || 0);
    const suffix = el.dataset.countSuffix || "";
    if (!MOTION_OK) { el.textContent = fmtCount(to, dec) + suffix; return; }
    const t0 = performance.now(), dur = 900;
    const step = (t) => {
      const p = Math.min(1, (t - t0) / dur);
      const e = 1 - Math.pow(1 - p, 3);
      el.textContent = fmtCount(to * e, dec) + (p < 1 ? "" : suffix);
      if (p < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  };
  if (!MOTION_OK || !("IntersectionObserver" in window)) { els.forEach(run); return; }
  const io = new IntersectionObserver((ents) => {
    ents.forEach(en => { if (en.isIntersecting) { run(en.target); io.unobserve(en.target); } });
  }, { threshold: 0.35 });
  els.forEach(e => io.observe(e));
}

/** 滚动进入：JS 先挂 .rv 再等进入视口加 .in —— 这样脚本没跑时内容是可见的 */
function initReveal() {
  const els = ELS("[data-reveal]:not(.rv):not(.in)");
  if (!els.length) return;
  if (!MOTION_OK || !("IntersectionObserver" in window)) { els.forEach(e => e.classList.add("in")); return; }
  els.forEach(e => e.classList.add("rv"));
  const io = new IntersectionObserver((ents) => {
    ents.forEach(en => {
      if (!en.isIntersecting) return;
      const el = en.target;
      const d = Number(el.dataset.delay || 0);
      setTimeout(() => el.classList.add("in"), d);
      io.unobserve(el);
    });
  }, { threshold: 0.1, rootMargin: "0px 0px -6% 0px" });
  els.forEach(e => io.observe(e));
}

/** 图片轻微视差：只改 --py，图片本身在 CSS 里 scale(1.03)，不重排 */
function initParallax() {
  const items = ELS("[data-parallax]");
  if (!items.length || !MOTION_OK) return;
  let tick = false;
  const run = () => {
    tick = false;
    const vh = window.innerHeight || 800;
    items.forEach(el => {
      const r = el.getBoundingClientRect();
      if (r.bottom < -120 || r.top > vh + 120) return;
      const p = Math.max(-1, Math.min(1, (r.top + r.height / 2 - vh / 2) / vh));
      el.style.setProperty("--py", (p * 18).toFixed(1) + "px");
    });
  };
  addEventListener("scroll", () => { if (!tick) { tick = true; requestAnimationFrame(run); } }, { passive: true });
  addEventListener("resize", run);
  run();
}

/** 动态内容渲染后调用：重扫一遍 reveal / count / parallax */
window.boostMotion = () => { initReveal(); initCount(); initParallax(); };

document.addEventListener("DOMContentLoaded", () => {
  initReveal(); initCount(); initParallax();
  // 字体换好后重排一次，避免图片块用后备字体的行高算高度
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => initParallax());
});

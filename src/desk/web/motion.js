"use strict";
// Every movement on the screen comes from here or from the tokens at the top of app.css.
// Movement shows what changed. It never holds up a click, and it stops when the reader asks for less motion.

const calm = matchMedia("(prefers-reduced-motion: reduce)");
const token_ = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const TIME = Object.fromEntries(["fast", "base", "slow"].map((k) => [k, parseFloat(token_(`--${k}`))]));
const EASE = Object.fromEntries(["smooth", "out", "bouncy"].map((k) => [k, token_(`--${k}`)]));
const wait = (ms) => new Promise((done) => setTimeout(done, ms));

// Resolves when the movement ends. The timer covers a hidden tab, where movements never end.
function move(node, frames, { time = TIME.base, ease = EASE.smooth, delay = 0, fill = "backwards" } = {}) {
  if (calm.matches || !node?.isConnected) return Promise.resolve();
  const run = node.animate(frames, { duration: time, easing: ease, delay, fill });
  return Promise.race([run.finished.catch(() => {}), wait(time + delay + 100)]);
}

// One marker per list slides from the old choice to the new one.
const marks = new WeakMap();
function mark(list, chosen) {
  const marker = document.createElement("i");
  marker.className = "marker";
  marker.setAttribute("aria-hidden", "true");
  if (!chosen) return marks.delete(list);
  const now = { x: chosen.offsetLeft, y: chosen.offsetTop, w: chosen.offsetWidth, h: chosen.offsetHeight };
  const was = marks.get(list);
  Object.assign(marker.style, { left: `${now.x}px`, top: `${now.y}px`, width: `${now.w}px`, height: `${now.h}px` });
  list.prepend(marker);
  marks.set(list, now);
  if (was && now.w && (was.x !== now.x || was.y !== now.y))
    move(marker, [{ transform: `translate(${was.x - now.x}px, ${was.y - now.y}px) scale(${was.w / now.w}, ${was.h / now.h})` }, { transform: "none" }]);
}

// Rows that stay glide to their new place, new rows slide in, and a list seen for the first time builds itself.
function settleRows(list, draw, first) {
  const top = list.scrollTop, focused = document.activeElement?.closest?.("[data-id]")?.dataset.id;
  const held = list.contains(document.activeElement);
  const was = new Map([...list.querySelectorAll("[data-id]")].map((row) => [row.dataset.id, row.offsetTop]));
  draw();
  list.scrollTop = first ? 0 : top;
  if (held && focused) list.querySelector(`[data-id="${focused}"]`)?.focus({ preventScroll: true });
  const seen = [...list.querySelectorAll("[data-id]")]
    .filter((row) => row.offsetTop + row.offsetHeight > list.scrollTop && row.offsetTop < list.scrollTop + list.clientHeight);
  seen.forEach((row, n) => {
    const old = was.get(row.dataset.id);
    if (first) move(row, [{ opacity: 0, transform: "translateY(12px)" }, { opacity: 1, transform: "none" }], { delay: Math.min(n, 8) * 35 });
    else if (old === undefined) move(row, [{ opacity: 0, transform: "translateX(-24px)" }, { opacity: 1, transform: "none" }]);
    else if (old !== row.offsetTop) move(row, [{ transform: `translateY(${old - row.offsetTop}px)` }, { transform: "none" }]);
  });
}

// Scrolls the list only, never the page around it.
function bringIntoView(list, row) {
  if (!row) return;
  const above = row.offsetTop - 8, below = row.offsetTop + row.offsetHeight + 8 - list.clientHeight;
  if (list.scrollTop > above || list.scrollTop < below) list.scrollTop = list.scrollTop > above ? above : below;
}

// The digits that changed roll. The text itself is always the true number.
function roll(node, before, after) {
  if (before === undefined || before === after || calm.matches) return;
  const was = String(before).padStart(String(after).length), way = after > before ? 1 : -1;
  const digits = [...String(after)].map((d) => Object.assign(document.createElement("span"), { textContent: d }));
  node.replaceChildren(...digits);
  Promise.all(digits.map((d, n) => was.at(n - digits.length) === d.textContent ? null
    : move(d, [{ opacity: 0, transform: `translateY(${way * 0.9}em)` }, { opacity: 1, transform: "none" }], { time: TIME.slow, delay: (digits.length - n) * 25 })))
    .then(() => (node.textContent = String(after)));
}

const shake = (node) => move(node, [0, -6, 6, -4, 4, 0].map((x) => ({ transform: `translateX(${x}px)` })), { time: 300, ease: "ease-out" });

// Swap whole screens. Where both screens show the invoice page, the page itself travels between them.
async function crossOver(work) {
  if (!document.startViewTransition || calm.matches || document.hidden) return work();
  const run = document.startViewTransition(work);
  run.ready.catch(() => {});
  run.finished.catch(() => {});
  await run.updateCallbackDone;
  await Promise.race([run.finished.catch(() => {}), wait(900)]);
}

// Dark is the desk with its lamp lit, light is daylight. The new light spreads from the lamp or button that was pulled.
const root = document.documentElement;
function nameSwitches() {
  const dark = root.dataset.theme !== "light";
  document.querySelectorAll("[data-switch]").forEach((b) => {
    b.querySelector("span").textContent = dark ? "Light mode" : "Dark mode";
  });
}
async function pull(button) {
  const next = root.dataset.theme === "light" ? "dark" : "light";
  const change = () => {
    root.dataset.theme = next;
    try { localStorage.setItem("theme", next); } catch { /* it lasts until the page is closed */ }
    nameSwitches();
  };
  move(button, [{ transform: "none" }, { transform: "translateY(12px)", offset: 0.4 }, { transform: "none" }], { time: TIME.slow, ease: EASE.bouncy });
  root.classList.add("switched"); // the paper is already on the desk: its entrance does not run again
  if (!document.startViewTransition || calm.matches) return change();
  const at = button.getBoundingClientRect(), x = at.left + at.width / 2, y = at.top;
  const far = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
  root.classList.add("switching");
  const run = document.startViewTransition(change);
  run.ready.then(() => root.animate(
    { clipPath: [`circle(0 at ${x}px ${y}px)`, `circle(${far}px at ${x}px ${y}px)`] },
    { duration: TIME.slow * 1.5, easing: EASE.out, pseudoElement: "::view-transition-new(root)" },
  )).catch(() => {});
  await run.finished.catch(() => {});
  root.classList.remove("switching");
}
document.querySelectorAll("[data-switch]").forEach((b) => b.addEventListener("click", () => pull(b)));
nameSwitches();

// The thread: a line from a reason or a field to the place on the invoice it is about.
let tied = null;
function tie(from) {
  tied?.classList.remove("tied");
  tied = from && document.querySelector(".spot.now") ? from : null;
  tied?.classList.add("tied");
  const until = performance.now() + 1000, by = tied;
  const track = () => { follow(); if (by && tied === by && performance.now() < until) requestAnimationFrame(track); };
  track(); // the page may still be sliding in
  if (tied) {
    move(document.querySelector("#thread path"), [{ strokeDashoffset: 1 }, { strokeDashoffset: 0 }], { time: TIME.slow, ease: EASE.out });
    move(document.querySelector("#thread circle:last-of-type"), [{ opacity: 0 }, { opacity: 1 }], { time: TIME.fast, delay: TIME.slow - 80 });
  }
}
function follow() {
  const thread = document.getElementById("thread"), spot = document.querySelector(".spot.now");
  const middle = (box) => box.top + box.height / 2;
  let shown = false;
  if (tied?.isConnected && spot && innerWidth > 960) {
    const a = tied.getBoundingClientRect(), b = spot.getBoundingClientRect();
    const paper = document.getElementById("paper").getBoundingClientRect(), side = document.getElementById("side").getBoundingClientRect();
    const floor = document.getElementById("act")?.getBoundingClientRect().top ?? side.bottom;
    const [x1, y1, x2, y2] = [a.left, middle(a), b.right + 11, middle(b)];
    shown = y1 > side.top && y1 < floor && y2 > paper.top && y2 < paper.bottom && x2 < paper.right && x2 > paper.left;
    if (shown) {
      const bend = Math.max(40, (x1 - x2) / 2);
      thread.querySelector("path").setAttribute("d", `M${x1} ${y1}C${x1 - bend} ${y1} ${x2 + bend} ${y2} ${x2} ${y2}`);
      const [start, end] = thread.querySelectorAll("circle");
      start.setAttribute("cx", x1); start.setAttribute("cy", y1);
      end.setAttribute("cx", x2); end.setAttribute("cy", y2);
    }
  }
  thread.classList.toggle("on", shown);
}
document.addEventListener("scroll", follow, { capture: true, passive: true });
addEventListener("resize", () => {
  follow();
  for (const id of ["states", "roles", "queue"]) {
    const list = document.getElementById(id), old = list.querySelector(".marker");
    old?.remove();
    marks.delete(list); // it jumps to its new place, since nothing was chosen
    if (old) mark(list, list.querySelector("[aria-current=true], [aria-pressed=true]"));
  }
});

// The rubber stamp, on the part of the page that is in view.
async function stamp(word, kind, small) {
  const sheet = document.querySelector("#paper .sheet"), paper = document.getElementById("paper");
  if (!sheet) return;
  const mark = document.createElement("p");
  mark.className = `stamp ${kind}`;
  mark.append(word, Object.assign(document.createElement("small"), { textContent: small }));
  const seen = Math.max(paper.getBoundingClientRect().top, 0), page = sheet.getBoundingClientRect();
  const room = Math.min(paper.getBoundingClientRect().bottom, innerHeight) - seen;
  mark.style.top = `${Math.max(20, Math.min(page.height - 160, seen - page.top + room * 0.45))}px`;
  sheet.append(mark);
  move(sheet, [{ transform: "none" }, { transform: "scale(.992)", offset: 0.4 }, { transform: "none" }], { time: TIME.base, delay: 90 });
  await move(mark, [
    { opacity: 0, transform: "translate(-50%, -50%) rotate(-14deg) scale(2.1)" },
    { opacity: 1, transform: "translate(-50%, -50%) rotate(-7deg) scale(.95)", offset: 0.45 },
    { opacity: 1, transform: "translate(-50%, -50%) rotate(-7deg) scale(1)" },
  ], { time: 200, ease: "ease-in" });
  await wait(calm.matches ? 400 : 180); // long enough to read the word
  await move(sheet, kind === "approve"
    ? [{ transform: "none" }, { opacity: 1, offset: 0.7 }, { opacity: 0, transform: "translateY(-70%) rotate(-2deg)" }]
    : [{ transform: "none" }, { opacity: 0, transform: "translateY(24px) scale(.96)" }], { time: TIME.fast, ease: "ease-in", fill: "forwards" });
}

"use strict";
const $ = s => document.querySelector(s);
const KIOSK = document.documentElement.classList.contains("kiosk");   // /home：只显示首页，没有导航、编辑和设置
const BUILD = document.documentElement.dataset.build;
let HOME = null, SET = null, TAB = "all", EDIT = false;
let ST = {};                     // did → {online, local, p:{"siid/piid":[值, 时间]}}，服务器推过来的
const PEND = new Map();          // "did/siid/piid" → 刚点下去、还没收到结果的值
const SPARK = {};                // did → 近 24 小时的温湿度
let CLOUD = { kind:"ok", msg:"" }, LIVE = false;

/* ---------- 小工具 ---------- */
function el(tag, props = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (k === "cls") e.className = v; else if (k === "html") e.innerHTML = v;
    else if (k.startsWith("on") || k in e) e[k] = v; else e.setAttribute(k, v);
  }
  e.append(...kids.filter(x => x !== null && x !== undefined));
  return e;
}
const setText = (e, t) => { if (e.textContent !== t) e.textContent = t; };
const ICONS = {
  power:'<path d="M12 3v9M6.6 6.6a7.6 7.6 0 1 0 10.8 0"/>', close:'<path d="m6 6 12 12M18 6 6 18"/>', edit:'<path d="m4 20 1-4L16 5l3 3L8 19zM14 7l3 3"/>', done:'<path d="m5 12.5 4.5 4.5L19 7.5"/>',
  gear:'<path d="M4 7h9M17.5 7H20M4 17h2.5M11 17h9"/><circle cx="15.200" cy="7" r="2.300"/><circle cx="8.800" cy="17" r="2.300"/>',
  star:'<path d="m12 4 2.5 5.1 5.6.8-4 4 .9 5.6-5-2.7-5 2.7.9-5.6-4-4 5.6-.8z"/>', home:'<path d="M4 11.5 12 5l8 6.5V20h-5.5v-5h-5v5H4z"/>', grid:'<rect x="4" y="4" width="6.5" height="6.5" rx="1.5"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.5"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.5"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.5"/>',
  sofa:'<path d="M5 11V8.500a3 3 0 0 1 3-3h8a3 3 0 0 1 3 3V11M3 12.500a2 2 0 0 1 4 0V14h10v-1.500a2 2 0 0 1 4 0V18H3zM5.500 18v1.500M18.500 18v1.500"/>', bed:'<path d="M3.500 5v14M3.500 16h17M20.500 19v-5.500a3 3 0 0 0-3-3H11V16M7.200 12.300h.1"/><circle cx="7.300" cy="11.500" r="1.800"/>', fork:'<path d="M7 4v16M4.500 4v4.500a2.500 2.500 0 0 0 5 0V4M17 20v-6M17 14c-2 0-3-2-3-5s1.500-5 3-5z"/>', drop:'<path d="M12 3.500c3.500 4 6 6.800 6 10.200a6 6 0 0 1-12 0c0-3.400 2.500-6.200 6-10.200z"/>', desk2:'<path d="M3 9h18M5 9v10M19 9v10M13 9v5h6"/>',
  door:'<path d="M6 20V4.5h12V20M3.5 20h17M14.5 12v1"/>', play:'<path d="M8 5.5v13l10.5-6.5z"/>', alert:'<path d="M12 4 3 19.5h18zM12 10v4.5M12 17v.2"/>',
  bulb:'<path d="M9 17.5h6M10 20.5h4M8.6 14.6A6 6 0 1 1 15.4 14.6c-.6.6-.9 1.2-.9 2.9h-5c0-1.700-.3-2.300-.9-2.900z"/>', desk:'<path d="M5 20.500h9M9.500 20.500 7 11l7-6M11.500 4.200l5.500 6.300M14 13.500a4.500 4.500 0 0 0 6-5l-5.500-4.300"/>', strip:'<path d="M3 9.500h18v5H3zM7 12h.1M12 12h.1M17 12h.1M6 6.500V5M12 6.500V5M18 6.500V5"/>',
  plug:'<path d="M9 4v4M15 4v4M7 8h10v3.500a5 5 0 0 1-10 0zM12 16.500V20.500"/>', fan:'<circle cx="12" cy="12" r="1.800"/><path d="M12 10.200C11 5.500 13 3.500 15 3.800c2.500.4 2 4.500-1.500 7M13.800 12c4.700-1 6.700 1 6.400 3-.4 2.500-4.500 2-7-1.500M12 13.800c1 4.700-1 6.700-3 6.400-2.500-.4-2-4.500 1.500-7M10.200 12c-4.700 1-6.700-1-6.400-3 .4-2.500 4.500-2 7 1.500"/>',
  pc:'<rect x="6" y="3.500" width="12" height="17" rx="2"/><path d="M9.500 7.500h5M9.500 10.500h5M12 16.500h.1"/>', monitor:'<rect x="3" y="4.500" width="18" height="12" rx="2"/><path d="M12 16.500v4M8 20.500h8"/>', tv:'<rect x="3" y="7" width="18" height="12.500" rx="2"/><path d="m8.500 3.500 3.500 3.500 3.500-3.500"/>',
  signal:'<path d="M12 12v8.500M8.500 15.500a5 5 0 1 1 7 0M5.800 18a8.700 8.700 0 1 1 12.400 0"/>', speaker:'<rect x="6" y="3.500" width="12" height="17" rx="3"/><circle cx="12" cy="14" r="3.200"/><path d="M12 7.500h.1"/>', camera:'<circle cx="12" cy="10" r="6.500"/><circle cx="12" cy="10" r="2.500"/><path d="M8 20.500h8M12 16.500v4"/>', bell:'<rect x="7" y="3" width="10" height="18" rx="3"/><circle cx="12" cy="8.500" r="2"/><circle cx="12" cy="15.500" r="1.500"/>',
  thermo:'<path d="M10 14V5.500a2 2 0 1 1 4 0V14a4 4 0 1 1-4 0zM12 9v8"/>', person:'<circle cx="12" cy="7.500" r="3.500"/><path d="M5.500 20.500a6.500 6.500 0 0 1 13 0"/>', remote:'<rect x="6" y="4" width="12" height="16" rx="3"/><path d="M6 12h12"/>', printer:'<path d="M7 8V4h10v4M7 16H4V8h16v8h-3M7 13.500h10V20H7z"/>', watch:'<rect x="7" y="7" width="10" height="10" rx="3"/><path d="M9 7V3.500h6V7M9 17v3.500h6V17"/>',
  heater:'<rect x="4" y="6" width="16" height="11" rx="2"/><path d="M8 9.500v4M12 9.500v4M16 9.500v4M7 17v2.500M17 17v2.500"/>', ac:'<rect x="3" y="5" width="18" height="8" rx="2"/><path d="M6.500 10h11M8 16c0 1.500-1 1.500-1 3M12 16c0 1.500-1 1.500-1 3M16 16c0 1.500-1 1.500-1 3"/>', curtain:'<path d="M3.500 4h17M5 4v16c3-1 5-6 5-16M19 4v16c-3-1-5-6-5-16"/>', box:'<path d="M4 8l8-4 8 4v8l-8 4-8-4zM4 8l8 4 8-4M12 12v8"/>', lock:'<rect x="5.500" y="11" width="13" height="9" rx="2"/><path d="M8.500 11V8a3.500 3.500 0 0 1 7 0v3"/>',
};
const icon = n => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true">${ICONS[n] || ICONS.box}</svg>`;
// 先看名字（插座上接的是什么只有名字知道），再看型号
const ICON_NAME = [[/(^|[^灶])台灯|挂灯/, "desk"], [/灯带/, "strip"], [/灯/, "bulb"], [/显示器|屏幕/, "monitor"], [/电脑|主机|\bPC\b|服务器/i, "pc"], [/扇|排气|换气/, "fan"], [/电视天线|天线|路由/, "signal"], [/电视/, "tv"], [/暖/, "heater"], [/空调/, "ac"]];
const ICON_MODEL = [[/light\.lamp/, "desk"], [/light\.strip/, "strip"], [/\.light\./, "bulb"], [/speaker/, "speaker"], [/camera/, "camera"], [/cateye|doorbell/, "bell"], [/sensor_ht|weather/, "thermo"], [/occupy|motion/, "person"], [/remote|\.switch\./, "remote"], [/printer/, "printer"], [/watch|band/, "watch"], [/aircon|airc/, "ac"], [/curtain/, "curtain"], [/\.lock/, "lock"], [/\.tv\./, "tv"], [/fan/, "fan"], [/heater/, "heater"], [/plug|outlet/, "plug"]];
const ROOM_ICON = [[/客厅|起居/, "sofa"], [/卧|房间|儿童|宝宝/, "bed"], [/厨|餐/, "fork"], [/浴|卫|洗/, "drop"], [/书房|工作|办公/, "desk2"]];
const iconOf = d => (/sensor/.test(d.model) ? null : ICON_NAME.find(([r]) => r.test(d.name))?.[1]) || ICON_MODEL.find(([r]) => r.test(d.model))?.[1] || "box";

async function api(path, body) {
  try {
    const r = await fetch(path, body ? { method:"POST", headers:{ "Content-Type":"application/json" }, body:JSON.stringify(body) } : { cache:"no-store" });
    return await r.json();
  } catch { return { ok:false, error:"连不上中控台服务器" }; }
}
function toast(msg, err) {
  const t = $("#toast"); t.textContent = msg; t.className = err ? "err" : "";
  if (t.matches(":popover-open")) t.hidePopover();
  t.showPopover();   // 用 popover 是为了盖在弹窗上面
  clearTimeout(toast.t); toast.t = setTimeout(() => t.hidePopover(), err ? 4500 : 1800);
}
const report = (r, what) => r.ok ? toast(`${what} · ${r.via} ${r.ms}ms`) : toast(`${what}失败：${r.error || "没有执行成功"}`, true);
// 自己的确认框：页面被别的站点内嵌时（比如 hiyori 里），浏览器会直接屏蔽 confirm / prompt
function ask({ title, text = "", ok = "确定", danger = false, input }) {
  const d = $("#ask"), inp = d.querySelector("input"), b = d.querySelector("[value=ok]");
  d.querySelector("h2").textContent = title; d.querySelector("p").textContent = text;
  b.textContent = ok; b.classList.toggle("danger", danger);
  inp.hidden = input === undefined; inp.value = input ?? "";
  d.returnValue = ""; d.showModal(); if (input !== undefined) inp.select(); else b.focus();
  return new Promise(res => d.addEventListener("close", () => res(d.returnValue === "ok" ? (input === undefined ? true : inp.value) : null), { once:true }));
}
$("#ask form").addEventListener("keydown", e => { if (e.key === "Enter" && e.target.tagName === "INPUT") { e.preventDefault(); $("#ask").close("ok"); } });
function ago(ts) {
  const m = Math.max(Math.round((Date.now() / 1000 - ts) / 60), 0);
  return m < 1 ? "刚刚" : m < 60 ? `${m} 分钟` : m < 1440 ? `${Math.floor(m / 60)} 小时` : `${Math.floor(m / 1440)} 天`;
}
const UNIT = { celsius:"°C", percentage:"%", watt:" W", kWh:" kWh", lux:" lx", minutes:" 分钟", seconds:" 秒", kelvin:" K", metre:" 米", weeks:" 周" };
const round = (v, n = 1) => typeof v === "number" ? Math.round(v * 10 ** n) / 10 ** n : v;
const isClock = p => p.unit === "minutes" && p.range && p.range[1] >= 1439 && /(start|end)-time/.test(p.key);
function fmt(p, v) {
  if (v === undefined || v === null || v === "") return "—";
  const e = p.values.find(x => x.value === v); if (e) return e.name;
  if (typeof v === "boolean") return v ? "开" : "关";
  if (isClock(p)) return clock(v);
  return round(v, 2) + (UNIT[p.unit] ?? (p.unit ? " " + p.unit : ""));
}
const clock = m => `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
// 色温（K）→ 屏幕上的颜色：比真实的再浓一点，不然 4000K 以上都是一片白
const CT_LIGHT = [[255, 150, 60], [255, 184, 92], [255, 211, 136], [255, 230, 178], [214, 229, 255], [168, 204, 255]];
const CT_DEEP = [[255, 112, 20], [255, 140, 28], [255, 165, 42], [246, 182, 78], [128, 165, 238], [84, 140, 255]];   // 深色底上垫底用：浅色叠在黑上会发浑
function kelvin(k, stops = CT_LIGHT) {
  const t = Math.min(Math.max((k - 1700) / 4800, 0), 1);
  const x = t * 5, i = Math.min(Math.floor(x), 4), f = x - i;
  return `rgb(${stops[i].map((a, j) => Math.round(a + (stops[i + 1][j] - a) * f)).join(" ")})`;
}
const hex = n => "#" + Number(n).toString(16).padStart(6, "0");

/* ---------- 状态 ---------- */
const at = sp => sp && `${sp[0]}/${sp[1]}`;
const val = (d, sp) => { if (!sp) return undefined; const k = `${d.did}/${at(sp)}`; return PEND.has(k) ? PEND.get(k) : ST[d.did]?.p[at(sp)]?.[0]; };
const since = (d, sp) => sp && ST[d.did]?.p[at(sp)]?.[1];
const online = d => ST[d.did] ? ST[d.did].online : true;
const isOn = d => online(d) && val(d, d.card.power) === true;
const isLight = d => !!(d.card.power && (d.card.bright || /灯/.test(d.name)));
const roomName = id => HOME.rooms.find(r => r.id === id)?.name || "未分配";
const dev = did => HOME.devices.find(d => d.did === did);
const visible = d => !SET.hidden.includes(d.did);
const climate = d => d.card.readings.length && !d.card.occupancy;
const temp = d => val(d, d.card.readings[0]), humi = d => val(d, d.card.readings[1]);
const outdoor = d => /室外|户外|阳台|院/.test(d.name);
const present = d => d.card.occupancy && online(d) && val(d, d.card.readings[0]) > 0;
const battery = d => val(d, d.card.battery);
const STALE = 6 * 3600;   // 温湿度计多久没上报算有问题
const stale = d => climate(d) && since(d, d.card.readings[0]) && Date.now() / 1000 - since(d, d.card.readings[0]) > STALE;

async function setProp(d, sp, v, what) {
  const k = `${d.did}/${at(sp)}`; PEND.set(k, v); update();
  const r = await api("/api/set", { did:d.did, siid:sp[0], piid:sp[1], value:v });
  if (r.ok && ST[d.did]) ST[d.did].p[at(sp)] = [v, Date.now() / 1000];
  if (PEND.get(k) === v) PEND.delete(k);
  update(); report(r, what); return r;
}
const toggle = d => { const v = !isOn(d); return setProp(d, d.card.power, v, `${d.name}已${v ? "开" : "关"}`); };
const act = async (d, siid, aiid, what) => report(await api("/api/action", { did:d.did, siid, aiid, in:[] }), what);
async function runScene(s) { toast(`正在执行「${s.name}」…`); report(await api("/api/scene", { id:s.id }), `「${s.name}」已执行`); }

/* ---------- 导航和顶部摘要 ---------- */
function tabs() {
  return [{ id:"pinned", name:"首页", icon:"home" }, { id:"all", name:"全部", icon:"grid" },
    ...HOME.rooms.filter(r => HOME.devices.some(d => d.room === r.id)).map(r => ({ ...r, icon:ROOM_ICON.find(([x]) => x.test(r.name))?.[1] || "door" })),
    ...(HOME.scenes.length ? [{ id:"scenes", name:"场景", icon:"play" }] : [])];
}
function go(id) { TAB = id; EDIT = false; renderNav(); render(); scrollTo(0, 0); }
function renderNav() {
  const nav = $("#nav"), keep = nav.scrollLeft; nav.innerHTML = "";
  nav.append(el("div", { cls:"brand", html:"<b></b><span></span>" }));
  nav.querySelector("b").textContent = HOME.home; nav.querySelector("span").textContent = `${HOME.devices.length} 台设备`;
  for (const t of tabs()) {
    const b = el("button", { cls:"tab" + (t.id === TAB ? " on" : ""), html:icon(t.icon), onclick:() => go(t.id) }, t.name, el("span", { cls:"meta" }));
    b.dataset.id = t.id; if (t.id === TAB) b.setAttribute("aria-current", "page"); nav.append(b);
  }
  nav.append(el("div", { cls:"spacer" }), el("button", { cls:"tab", html:icon("gear"), onclick:openSettings }, "设置"));
  nav.scrollLeft = keep; const on = nav.querySelector(".on");
  if (on && nav.scrollWidth > nav.clientWidth && (on.offsetLeft < nav.scrollLeft || on.offsetLeft + on.offsetWidth > nav.scrollLeft + nav.clientWidth)) nav.scrollLeft = on.offsetLeft - 40;
  updateNav();
}
function updateNav() {
  for (const b of $("#nav").querySelectorAll(".tab[data-id]")) {
    const ds = HOME.devices.filter(d => d.room === b.dataset.id && visible(d)), m = b.querySelector(".meta");
    const t = ds.filter(d => climate(d) && !outdoor(d)).map(temp).find(v => v !== undefined);
    const html = (ds.some(present) ? '<i class="dot" title="有人"></i>' : "") + (ds.some(d => isLight(d) && isOn(d)) ? '<i class="dot lit" title="有灯亮着"></i>' : "") + (t !== undefined ? `<b style="font-weight:400">${round(t)}°</b>` : "");
    if (m.innerHTML !== html) m.innerHTML = html;
  }
}
const waiting = () => CLOUD.kind === "ok" ? "读取中…" : "读不到";   // 还没有值：刚打开，或者小米云连不上
const lit = () => HOME.devices.filter(d => isLight(d) && isOn(d));
function attention() {   // 要留意的：连不上、快没电、很久没上报
  const out = [];
  for (const d of HOME.devices.filter(visible)) {
    if (!online(d)) { if (!d.useless) out.push([d, "连不上，可能断电了"]); continue; }
    const b = battery(d); if (typeof b === "number" && b <= 20) out.push([d, `电量只剩 ${b}%`]);
    if (stale(d)) out.push([d, `${ago(since(d, d.card.readings[0]))}没有上报，可能没电或离网关太远`]);
  }
  return out;
}
function updateSummary() {
  const box = $("#summary"), chips = [], n = lit().length, att = attention();
  const out = HOME.devices.find(d => visible(d) && climate(d) && outdoor(d) && temp(d) !== undefined);
  if (out) chips.push(["span", "", "thermo", `室外 ${round(temp(out))}°`]);
  chips.push(n ? ["button", "lit", "bulb", `${n} 盏灯亮着`, openLit] : ["span", "", "bulb", "灯都关着"]);
  const rooms = [...new Set(HOME.devices.filter(present).map(d => roomName(d.room)))];
  if (HOME.devices.some(d => d.card.occupancy && val(d, d.card.readings[0]) !== undefined)) chips.push(["span", rooms.length ? "occ" : "", "person", rooms.length ? `${rooms.join("、")}有人` : "没有人"]);
  if (att.length && !KIOSK) chips.push(["button", "warn", "alert", `${att.length} 台要留意`, openAttention]);
  const key = JSON.stringify(chips); if (box.dataset.key === key) return; box.dataset.key = key; box.innerHTML = "";
  for (const [tag, cls, ic, text, fn] of chips) box.append(el(tag, { cls:"chip " + cls, html:icon(ic), ...(fn ? { onclick:fn } : {}) }, text));
}
function updateBanner() {
  const b = $("#banner"), off = !LIVE && updateBanner.lost;
  document.body.classList.toggle("stale", !!off);
  const msg = off ? "和中控台服务器断开了，正在重连。下面是断开前的状态" : CLOUD.kind === "ok" ? "" : CLOUD.kind === "login" ? `${CLOUD.msg}。局域网里的灯和插座照常能用` : `${CLOUD.msg}。局域网里的灯和插座照常能用，蓝牙、红外设备暂时不行`;
  b.hidden = !msg; if (b.dataset.msg === msg) return; b.dataset.msg = msg; b.innerHTML = icon("alert"); b.append(el("span", {}, msg));
  if (!off && CLOUD.kind === "login" && !KIOSK) b.append(el("button", { cls:"btn", onclick:openSettings }, "重新登录"));
}

/* ---------- 卡片 ---------- */
const TILES = new Map();         // key → {el, item, update}，状态变了只改动到的地方，不整页重画
let KEYS = "";
const KINDS = ["电器", "温湿度", "人体传感器", "其他设备", "场景"];
const kindOf = it => !it.did ? 4 : it.card.power || it.card.onoff ? 0 : !it.card.readings.length ? 3 : it.card.occupancy ? 2 : 1;
const keyOf = it => it.did ? "d:" + it.did : "s:" + it.id;
const pinned = () => SET.pinned.map(k => k.startsWith("s:") ? HOME.scenes.find(s => s.id === k.slice(2)) : dev(k.slice(2))).filter(Boolean);
function shown() {
  if (TAB === "scenes") return HOME.scenes;
  if (TAB === "pinned") return pinned();
  const pos = new Map(SET.order.map((did, i) => [did, i]));  // 拖过的按拖出来的顺序，没拖过的按默认规则排在后面
  return HOME.devices.filter(d => (TAB === "all" || d.room === TAB) && visible(d) && !(SET.hide_offline && !online(d)) && !(SET.hide_useless && d.useless))
    .sort((a, b) => ((pos.get(a.did) ?? 1e9) - (pos.get(b.did) ?? 1e9)) || (!!b.card.power - !!a.card.power) || a.name.localeCompare(b.name, "zh"));
}
function render() {
  if (DRAG || !HOME?.ready) return;   // 正在拖，等松手再重画
  const g = $("#grid"), items = shown(), canEdit = !KIOSK && ["pinned", "all", "scenes"].includes(TAB) && HOME.devices.length;
  const t = tabs().find(x => x.id === TAB); setText($("#title"), t?.name || "");
  const tools = $("#tools"); tools.innerHTML = "";
  if (canEdit) tools.append(el("button", { cls:"btn" + (EDIT ? " primary" : ""), html:icon(EDIT ? "done" : "edit"), onclick:() => { EDIT = !EDIT; render(); } }, EDIT ? "完成" : "编辑"));
  g.classList.toggle("editing", EDIT);
  const keys = JSON.stringify([TAB, EDIT, items.map(it => [keyOf(it), it.name, kindOf(it), SET.pinned.includes(keyOf(it))])]);
  if (keys !== KEYS) {
    KEYS = keys; g.innerHTML = ""; TILES.clear();
    if (!items.length) g.append(el("p", { cls:"empty" }, TAB !== "pinned" ? "这里没有设备" : KIOSK ? "首页还是空的：在电脑或手机上打开完整页面（去掉地址里的 /home），把常用的加到首页" : "首页还是空的。到「全部」点「编辑」，再点卡片角上的星星，就会出现在这里"));
    KINDS.forEach((title, k) => {
      const list = items.filter(it => kindOf(it) === k); if (!list.length) return;
      if (TAB !== "scenes") g.append(el("h2", { cls:"sec" }, title, el("span", {}, String(list.length))));
      for (const it of list) {
        const t = it.did ? [applianceTile, climateTile, occupancyTile, otherTile][k](it) : sceneTile(it);
        t.el.dataset.k = keyOf(it); t.el.dataset.kind = k; TILES.set(keyOf(it), t); if (EDIT) editable(t.el, it); g.append(t.el);
      }
    });
  }
  update();
}
let QUEUED = false;
function update() {   // 合并同一帧里的多次状态变化
  if (QUEUED || !HOME?.ready) return; QUEUED = true;
  requestAnimationFrame(() => { QUEUED = false; for (const t of TILES.values()) t.update(); updateSummary(); updateNav(); updateBanner(); SHEET.update?.(); });
}
const where = d => TAB === "all" || TAB === "pinned" ? roomName(d.room) : "";
const join = (...a) => a.filter(Boolean).join(" · ");
function tileBase(d, cls, inner) {
  const e = el("div", { cls:"tile " + cls, html:inner, tabIndex:0, role:"button" });
  e.addEventListener("click", ev => { if (!EDIT && !ev.target.closest("button")) openDevice(d); });
  e.addEventListener("keydown", ev => { if (ev.key === "Enter" && ev.target === e && !EDIT) openDevice(d); });
  e.querySelector(".name").textContent = d.name; return e;
}
const LABEL = '<div class="label"><div class="name"></div><div class="info"></div></div>';
function powerButton(d) {
  const b = el("button", { cls:"pwr", html:icon("power"), role:"switch", onclick:async () => { buzz(); b.classList.add("busy"); await toggle(d); b.classList.remove("busy"); } });
  b.setAttribute("aria-label", d.name + "开关"); return b;
}
function lampLook(e, d) {
  const ct = val(d, d.card.ct); if (!isLight(d)) return;
  const c = kelvin(ct || 3200); e.style.setProperty("--glow", c); e.style.setProperty("--deep", kelvin(ct || 3200, CT_DEEP)); e.style.setProperty("--lamp-btn", c);
}
function applianceTile(d) {
  const c = d.card, e = tileBase(d, isLight(d) ? "lamp" : "", `<div class="fill"></div><div class="ico">${icon(iconOf(d))}</div>${LABEL}`);
  const info = e.querySelector(".info"), pwr = c.power && powerButton(d);
  if (pwr) e.append(pwr);
  else e.append(el("div", { cls:"pair" }, ...[["开", c.onoff[1]], ["关", c.onoff[2]]].map(([t, aiid]) => el("button", { onclick:() => { buzz(); act(d, c.onoff[0], aiid, `${d.name}已${t}`); }, "aria-label":d.name + t }, t))));
  if (c.bright) dimmer(e, d);
  return { el:e, update() {
    const on = isOn(d), off = !online(d), b = val(d, c.bright), w = val(d, c.watt);
    e.classList.toggle("on", on); e.classList.toggle("off-line", off); e.classList.toggle("dim", on && !!c.bright && !EDIT);
    if (pwr) { pwr.setAttribute("aria-checked", on); pwr.hidden = off; }
    if (!e.classList.contains("dimming")) e.style.setProperty("--level", on && c.bright && b ? Math.max(b / 100, .04) : 1);
    lampLook(e, d);
    const state = off ? "连不上" : !c.power ? "" : val(d, c.power) === undefined ? waiting() : !on ? "关" : c.bright && b ? `${b}%` : w !== undefined ? `${round(w, 0)} W` : "开";
    setText(info, join(where(d), state));
  } };
}
// 横向拖动灯的卡片＝调亮度。竖着动照常滚动页面；松手才真正发指令
function dimmer(e, d) {
  let s = null;
  e.addEventListener("pointerdown", ev => { if (ev.button === 0 && e.classList.contains("dim") && !ev.target.closest("button")) s = { x:ev.clientX, y:ev.clientY, b:val(d, d.card.bright) || 1, on:false, id:ev.pointerId }; });
  e.addEventListener("pointermove", ev => {
    if (!s || ev.pointerId !== s.id) return;
    let dx = ev.clientX - s.x;
    if (!s.on) { if (Math.abs(ev.clientY - s.y) > 14) return s = null; if (Math.abs(dx) < 12) return; s.on = true; s.x += Math.sign(dx) * 12; e.classList.add("dimming"); e.setPointerCapture(s.id); }
    dx = ev.clientX - s.x; const [lo, hi] = d.card.bright.slice(2); s.v = Math.min(Math.max(Math.round(s.b + dx / e.clientWidth * 100), lo), hi);
    e.style.setProperty("--level", Math.max(s.v / 100, .04)); setText(e.querySelector(".info"), `亮度 ${s.v}%`);
  });
  const end = ev => {
    if (!s) return; const { on, v } = s; s = null; if (!on) return;
    e.classList.remove("dimming"); SWALLOW = Date.now();
    if (ev.type === "pointerup" && v !== undefined) setProp(d, d.card.bright, v, `${d.name}亮度 ${v}%`); else update();
  };
  e.addEventListener("pointerup", end); e.addEventListener("pointercancel", end);
}
const tempClass = t => t < 12 ? "cold" : t < 18 ? "cool" : t < 27 ? "" : t < 31 ? "warm" : "hot";
function climateTile(d) {
  const e = tileBase(d, "climate", `${LABEL}<div class="nums"><span class="t"></span><span class="h"></span></div><svg class="spark" preserveAspectRatio="none" viewBox="0 0 100 32" aria-hidden="true"></svg>`);
  const t = e.querySelector(".t"), h = e.querySelector(".h"), sp = e.querySelector(".spark"); let drawn = null;
  return { el:e, update() {
    const v = temp(d), u = humi(d), out = outdoor(d), b = battery(d);
    const T = v === undefined ? "—" : `${round(v).toFixed(1)}<small>°</small>`; if (t.innerHTML !== T) t.innerHTML = T;
    t.className = "t " + (v === undefined ? "" : tempClass(v));
    const note = out || u === undefined ? "" : u >= 80 ? "偏潮" : u <= 30 ? "偏干" : "";
    setText(h, u === undefined ? "" : join(`${round(u, 0)}%`, note)); h.className = "h" + (note === "偏潮" ? " damp" : note ? " dry" : "");
    const info = e.querySelector(".info"), warn = b <= 20 ? `电量 ${b}%` : stale(d) ? `${ago(since(d, d.card.readings[0]))}没上报` : !online(d) ? "连不上" : "";
    setText(info, join(where(d), warn)); info.classList.toggle("low", !!warn);
    if (SPARK[d.did]?.t !== drawn) { drawn = SPARK[d.did]?.t; sp.innerHTML = spark(drawn); }
  } };
}
function spark(pts) {
  if (!pts || pts.length < 4) return "";
  const t1 = Date.now() / 1000, t0 = t1 - 86400, vs = pts.map(p => p[1]), lo = Math.min(...vs), hi = Math.max(...vs), span = Math.max(hi - lo, 2), mid = (hi + lo) / 2;
  const xy = pts.map(p => [(p[0] - t0) / 864, 16 - (p[1] - mid) / span * 22]), line = "M" + xy.map(p => p.map(n => n.toFixed(1)).join(" ")).join("L");
  return `<path class="area" d="${line}L${xy.at(-1)[0].toFixed(1)} 32L${xy[0][0].toFixed(1)} 32Z"/><path d="${line}"/>`;
}
function occupancyTile(d) {
  const e = tileBase(d, "row-tile", `<div class="ico">${icon("person")}</div>${LABEL}`), r = d.card.readings[0];
  return { el:e, update() {
    const p = present(d), s = since(d, r); e.classList.toggle("present", !!p);
    setText(e.querySelector(".info"), !online(d) ? "连不上" : val(d, r) === undefined ? waiting() : join(p ? "有人" : "没人", s && ago(s)));
  } };
}
function otherTile(d) {
  const e = tileBase(d, "row-tile", `<div class="ico">${icon(iconOf(d))}</div>${LABEL}`);
  return { el:e, update() {
    const b = battery(d), low = b <= 20; e.classList.toggle("off-line", !online(d));
    setText(e.querySelector(".info"), join(where(d), !online(d) ? "连不上" : typeof b === "number" ? `电量 ${b}%` : "")); e.querySelector(".info").classList.toggle("low", !!low);
  } };
}
function sceneTile(s) {
  const e = el("div", { cls:"tile row-tile scene", role:"button", tabIndex:0, html:`<div class="ico">${icon("play")}</div><div class="label"><div class="name"></div></div>`, onclick:() => { if (!EDIT) { buzz(); runScene(s); } }, onkeydown:ev => { if (ev.key === "Enter" && !EDIT) runScene(s); } });
  e.querySelector(".name").textContent = s.name; return { el:e, update() {} };
}
const buzz = () => navigator.vibrate?.(10);

/* ---------- 编辑模式：拖动排序（同一栏里换位置）、加到首页 / 移出首页 ---------- */
let DRAG = null, SWALLOW = 0;
async function save(patch) { const r = await api("/api/settings", patch); if (r.ok === false) toast("没存上：" + r.error, true); else SET = r; render(); return r; }
async function pin(k, name) {
  const on = SET.pinned.includes(k);
  await save({ pinned: on ? SET.pinned.filter(x => x !== k) : [...SET.pinned, k] }); toast(on ? `「${name}」已移出首页` : `「${name}」已加到首页`);
}
function editable(c, it) {
  const k = keyOf(it), on = SET.pinned.includes(k), out = TAB === "pinned", b = el("button", { cls:"pin" + (on && !out ? " on" : ""), html:icon(out ? "close" : "star"), onclick:() => pin(k, it.name) });
  b.setAttribute("aria-label", on ? "移出首页" : "加到首页"); b.title = on ? "移出首页" : "加到首页"; c.append(b);
  if (TAB === "scenes") return;
  c.addEventListener("pointerdown", e => {
    if (e.button !== 0 || e.target.closest(".pin") || DRAG) return;
    const sx = e.clientX, sy = e.clientY, r = c.getBoundingClientRect(), types = ["pointermove", "pointerup", "pointercancel"];
    const move = ev => {
      if (ev.pointerId !== e.pointerId) return;
      if (ev.type !== "pointermove") { types.forEach(t => removeEventListener(t, move)); return DRAG && drop(); }
      if (!DRAG) { if (Math.hypot(ev.clientX - sx, ev.clientY - sy) < 5) return; DRAG = { c, gx:sx - r.left, gy:sy - r.top }; c.classList.add("dragging"); buzz(); }
      place(ev.clientX, ev.clientY);
    };
    types.forEach(t => addEventListener(t, move));
  });
}
function place(x, y) {
  const c = DRAG.c, under = document.elementFromPoint(x, y)?.closest(".tile");
  if (under && under !== c && under.dataset.kind === c.dataset.kind) { const all = [...c.parentNode.children]; if (all.indexOf(under) < all.indexOf(c)) under.before(c); else under.after(c); }
  c.style.transform = ""; const r = c.getBoundingClientRect();
  c.style.transform = `translate(${x - DRAG.gx - r.left}px,${y - DRAG.gy - r.top}px) scale(1.03)`;
  if (y < 90) scrollBy(0, -14); else if (y > innerHeight - 60) scrollBy(0, 14);   // 拖到边上自动滚
}
function drop() {
  const c = DRAG.c; DRAG = null; SWALLOW = Date.now(); c.classList.remove("dragging"); c.style.transform = "";
  const keys = [...$("#grid").querySelectorAll(".tile")].map(x => x.dataset.k);
  if (TAB === "pinned") return save({ pinned:[...keys, ...SET.pinned.filter(k => !keys.includes(k))] });
  const dids = keys.map(k => k.slice(2)); save({ order:[...dids, ...SET.order.filter(d => !dids.includes(d))] });
}
document.addEventListener("click", e => { if (Date.now() - SWALLOW < 350) { e.stopPropagation(); e.preventDefault(); } }, true);   // 拖完松手那一下不算点击
document.addEventListener("touchmove", e => { if (DRAG) e.preventDefault(); }, { passive:false });

/* ---------- 弹窗 ---------- */
const SHEET = { update:null, id:0 };
function sheet(title, sub = "") {
  const d = $("#sheet"), h = $("#sheet-title"); h.textContent = title; if (sub) h.append(el("small", {}, sub));
  const body = $("#sheet-body"); body.innerHTML = ""; body.scrollTop = 0; SHEET.update = null; SHEET.id++;
  if (!d.open) d.showModal(); return body;
}
$("#sheet-close").innerHTML = icon("close"); $("#sheet-close").onclick = () => $("#sheet").close();
$("#sheet").addEventListener("close", () => { SHEET.update = null; SHEET.id++; });
let downOut = false;   // 按下和松开都在弹窗外才关，拖滑块拖出去不会误关
$("#sheet").addEventListener("pointerdown", e => downOut = e.target === $("#sheet")); $("#sheet").addEventListener("click", e => { if (downOut && e.target === $("#sheet")) $("#sheet").close(); });

const row = (k, v, wide) => el("div", { cls:"row" + (wide ? " wide" : "") }, el("div", { cls:"k" }, ...[k].flat()), v);
const group = (title, ...kids) => el("section", { cls:"group" }, title ? el("h3", {}, title) : null, ...kids);
const btn = (text, onclick, cls = "") => el("button", { cls:"btn " + cls, onclick }, text);
function sw(on, onchange, label) {
  const b = el("button", { cls:"sw", role:"switch", onclick:async () => { const v = b.getAttribute("aria-checked") !== "true"; b.setAttribute("aria-checked", v); buzz(); if (await onchange(v) === false) b.setAttribute("aria-checked", !v); } });
  b.setAttribute("aria-checked", !!on); if (label) b.setAttribute("aria-label", label); return b;
}
function seg(opts, value, onchange) {
  const s = el("div", { cls:"seg" }, ...opts.map(([v, t]) => el("button", { onclick:async e => { const old = s.querySelector("[aria-pressed=true]"); mark(e.currentTarget); if (await onchange(v) === false) mark(old); } }, t)));
  const mark = b => [...s.children].forEach(x => x.setAttribute("aria-pressed", x === b)); [...s.children].forEach((b, i) => b.setAttribute("aria-pressed", opts[i][0] === value)); return s;
}
function select(opts, value, onchange) {
  const s = el("select", { onchange:() => onchange(opts[s.selectedIndex][0]) }, ...opts.map(([v, t]) => new Option(t, v)));
  s.selectedIndex = opts.findIndex(o => o[0] === value); return s;
}
function slider({ min, max, step = 1, value, track, show, onset }) {
  const inp = el("input", { type:"range", min, max, step }), fill = () => inp.style.setProperty("--p", `calc(14px + (100% - 28px) * ${(inp.value - min) / (max - min || 1)})`);
  inp.value = value ?? min; if (track) inp.style.setProperty("--track", track); fill();
  inp.oninput = () => { inp.dataset.busy = 1; fill(); show(Number(inp.value)); };
  inp.onchange = () => { delete inp.dataset.busy; onset(Number(inp.value)); };
  inp.sync = v => { if (v !== undefined && !inp.dataset.busy && Number(inp.value) !== v) { inp.value = v; fill(); show(v); } }; return inp;
}

async function openDevice(d) {
  const body = sheet(d.name, join(roomName(d.room), d.cloud_name !== d.name ? `米家里叫「${d.cloud_name}」` : "")), id = SHEET.id, c = d.card, live = [];
  SHEET.update = () => live.forEach(f => f()); const done = () => { live.forEach(f => f()); };
  if (!online(d)) body.append(el("p", { cls:"hint" }, "这台设备现在连不上，可能断电了，或者离开了 Wi-Fi。恢复供电后这里会自动更新。"));
  if (c.power && online(d)) hero(d, body, live);
  if (climate(d)) charts(d, body);
  const more = el("div", {}, d.has_spec ? el("p", { cls:"hint", style:"padding:12px 0" }, "正在读取其他设置…") : el("p", { cls:"hint" }, "这台设备没有公开规格，只能在米家 App 里控制")); body.append(more);
  if (!KIOSK) {
    const k = "d:" + d.did, p = btn(SET.pinned.includes(k) ? "移出首页" : "加到首页", async () => { await pin(k, d.name); p.textContent = SET.pinned.includes(k) ? "移出首页" : "加到首页"; });
    body.append(el("div", { cls:"foot" }, p, btn("改名", () => rename(d)), btn("隐藏", () => hide(d))));
  }
  const via = el("p", { cls:"hint", style:"margin-top:14px" }); body.append(via); live.push(() => setText(via, join(d.model, ST[d.did]?.local ? "局域网直连" : "走小米云")));
  done(); if (!d.has_spec) return;
  const [s, vals] = await Promise.all([api(`/api/spec/${encodeURIComponent(d.did)}`), online(d) ? api("/api/get", { did:d.did }) : {}]);
  if (SHEET.id !== id) return; more.innerHTML = "";
  if (!s.services) return more.append(el("p", { cls:"hint" }, s.error || "规格读取失败"));
  const mine = new Set([c.power, c.bright, c.ct, c.color, ...(climate(d) ? c.readings : [])].filter(Boolean).map(at)), raw = [];   // 上面已经有大控件的，下面不再重复
  let first = true;
  if (online(d) && !Object.keys(vals).some(k => k.includes("/")) && s.services.some(x => x.props.some(p => p.r))) more.append(el("p", { cls:"hint", style:"padding:10px 0" }, "这会儿读不到它的状态。用电池的设备（比如门铃）平时在睡眠，这很正常，设置照样可以改。"));
  for (const svc of s.services) {
    const ps = svc.props.filter(p => !mine.has(`${svc.siid}/${p.piid}`)), get = p => vals[`${svc.siid}/${p.piid}`];
    raw.push(...ps.filter(p => p.raw && p.r).map(p => propRow(d, svc, p, get(p))));
    const rows = ps.filter(p => !p.raw).map(p => propRow(d, svc, p, get(p))), acts = svc.actions.filter(a => !a.in.length && !(c.power && a.key === "toggle"));
    if (acts.length) rows.push(el("div", { cls:"acts" }, ...acts.map(a => { const b = btn(a.name, () => action(d, svc, a), a.danger ? "danger" : ""); b.disabled = !online(d); return b; })));
    if (!rows.length) continue;
    if (first || s.services.length <= 3) more.append(group(svc.name, ...rows)); else more.append(el("details", {}, el("summary", {}, svc.name), el("div", {}, ...rows)));
    first = false;
  }
  if (raw.length) more.append(el("details", {}, el("summary", {}, "厂家内部参数"), el("div", {}, el("p", { cls:"hint" }, "米家 App 自己用的，一般不用管"), ...raw)));
}
async function action(d, svc, a) {
  if (a.danger && !await ask({ title:`${a.name}？`, text:`要对「${d.name}」执行「${a.name}」。这个操作可能没法撤销。`, ok:"执行", danger:true })) return;
  buzz(); act(d, svc.siid, a.aiid, a.name);
}
function hero(d, body, live) {
  const c = d.card, h = el("div", { cls:"hero" + (isLight(d) ? " lamp" : "") }), st = el("div", { cls:"state" }), pw = powerButton(d), sub = el("small", {}), main = document.createTextNode("");
  st.append(main, sub); h.append(st, pw); body.append(h);
  live.push(() => {
    const on = isOn(d); h.classList.toggle("on", on); pw.setAttribute("aria-checked", on); lampLook(body, d); main.data = val(d, c.power) === undefined ? waiting() : on ? "开着" : "关着";
    const w = val(d, c.watt); setText(sub, w !== undefined ? `现在 ${round(w, 0)} W` : "");
  });
  const knob = (title, sp, unit, track) => {
    const [, , min, max] = sp, b = el("b"), show = v => b.textContent = v === undefined ? "—" : v + unit, s = slider({ min, max, value:val(d, sp), track, show, onset:v => setProp(d, sp, v, `${d.name}${title} ${v}${unit}`) });
    show(val(d, sp)); s.setAttribute("aria-label", title); body.append(el("div", { cls:"knob" }, el("div", {}, title, b), s)); live.push(() => s.sync(val(d, sp)));
  };
  if (c.bright) knob("亮度", c.bright, "%", "linear-gradient(90deg,var(--lamp-btn) var(--p,0%),var(--card-2) 0)");
  if (c.ct) knob("色温", c.ct, " K", `linear-gradient(90deg,${[0, .2, .4, .6, .8, 1].map(f => kelvin(c.ct[2] + (c.ct[3] - c.ct[2]) * f)).join(",")})`);
  if (c.color) {
    const box = el("div", { cls:"swatches" }), put = n => setProp(d, c.color, n, `${d.name}颜色`);
    for (const n of [0xff5a3c, 0xffa53c, 0xffe14d, 0x5ce07a, 0x3cc8ff, 0x4a6cff, 0xa95cff, 0xff5cc0]) { const b = el("button", { onclick:() => put(n), style:`--c:${hex(n)}` }); b.setAttribute("aria-label", "颜色 " + hex(n)); box.append(b); }
    const inp = el("input", { type:"color", value:hex(val(d, c.color) || 0xffffff), onchange:() => put(Math.max(parseInt(inp.value.slice(1), 16), 1)) }); inp.setAttribute("aria-label", "自选颜色");
    box.append(el("label", { title:"自选颜色" }, inp)); body.append(el("div", { cls:"knob" }, el("div", {}, "颜色"), box));
  }
}
function propRow(d, svc, p, v) {
  const set = async x => (await setProp(d, [svc.siid, p.piid], x, `${p.name}：${fmt(p, x)}`)).ok, name = p.name;
  if (!p.w || !online(d) || p.raw) return row(name, el("span", { cls:"v" }, fmt(p, v)));
  if (p.format === "bool") return row(name, sw(v, async x => {
    // 摄像机的开关关掉是休眠：停监控、停录像，先确认
    if (!x && svc.key === "camera-control" && p.key === "on" && !await ask({ title:`关闭「${d.name}」？`, text:"摄像机会休眠：不出画面，也不录像。", ok:"关闭", danger:true })) return false;
    return set(x);
  }, name));
  if (p.values.length) {
    const opts = p.values.map(x => [x.value, x.name]);
    return opts.length <= 5 && opts.every(o => o[1].length <= 6) ? row(name, seg(opts, v, set), opts.length > 3) : row(name, select(opts, v, set));
  }
  if (isClock(p)) { const i = el("input", { type:"time", value:v === undefined ? "" : clock(v), onchange:() => { const [h, m] = i.value.split(":"); if (m) set(h * 60 + Number(m)); } }); return row(name, i); }
  if (p.range) {
    const [min, max, step = 1] = p.range;
    if ((max - min) / step <= 400) { const o = el("span", { cls:"v" }, fmt(p, v)); const r = row(name, o, true); r.append(slider({ min, max, step, value:v, show:x => o.textContent = fmt(p, x), onset:set })); return r; }
    const i = el("input", { type:"number", min, max, step, value:v ?? "", onchange:() => i.reportValidity() && i.value !== "" && set(Number(i.value)) }); return row([name, el("small", {}, `${min}～${max}${UNIT[p.unit] ?? ""}`)], i);
  }
  return row(name, el("span", { cls:"v" }, fmt(p, v)));
}

/* ---------- 温湿度曲线 ---------- */
function charts(d, body) {
  const box = el("div"), load = async hours => {
    const r = (await api(`/api/history?dids=${encodeURIComponent(d.did)}&hours=${hours}&points=${hours === 24 ? 96 : 168}`))[d.did] || {}; box.innerHTML = "";
    const n = Math.max(r.t?.length || 0, r.h?.length || 0); if (n < 3) return box.append(el("p", { cls:"hero" }, el("span", { cls:"state" }, `${temp(d) === undefined ? "—" : round(temp(d)) + "°"}　${humi(d) === undefined ? "" : round(humi(d), 0) + "%"}`)), el("p", { cls:"hint" }, "历史记录刚开始攒，过一两个小时就能看到曲线（每 10 分钟记一次，保留 90 天）。"));
    if (r.t) chart(box, "温度", r.t, "°", "var(--hot)", hours, 1, temp(d)); if (r.h) chart(box, "湿度", r.h, "%", "var(--damp)", hours, 0, humi(d));
  };
  body.append(seg([[24, "24 小时"], [168, "7 天"], [720, "30 天"]], 24, h => { load(h); }), box); load(24);
}
function chart(box, title, pts, unit, color, hours, dec, now) {
  const W = Math.max(box.clientWidth, 280), H = 150, L = 34, B = 20, t1 = Date.now() / 1000, t0 = Math.max(t1 - hours * 3600, pts[0][0] - 60), vs = pts.flatMap(p => [p[2], p[3]]);
  let lo = Math.min(...vs), hi = Math.max(...vs); const step = [1, 2, 5, 10, 20].find(s => (hi - lo) / s <= 4) || 25; lo = Math.floor(lo / step) * step; hi = Math.max(Math.ceil(hi / step) * step, lo + step);
  const x = t => L + (t - t0) / (t1 - t0) * (W - L - 6), y = v => 8 + (hi - v) / (hi - lo) * (H - B - 8), P = (i, a) => a.map((p, n) => `${n ? "L" : "M"}${x(p[0]).toFixed(1)} ${y(p[i]).toFixed(1)}`).join("");
  const span = t1 - t0, tick = [3600, 7200, 14400, 21600, 86400, 172800, 432000].find(s => span / s <= Math.max(W / 90, 3)) || 604800, tz = new Date().getTimezoneOffset() * 60, marks = [];
  for (let t = Math.ceil((t0 - tz) / tick) * tick + tz; t < t1; t += tick) marks.push(t);
  const day = t => { const z = new Date(t * 1000); return `${z.getMonth() + 1}/${z.getDate()}`; }, hm = t => new Date(t * 1000).toTimeString().slice(0, 5); let g = "";
  for (let v = lo; v <= hi + 1e-6; v += step) g += `<line class="gridline" x1="${L}" x2="${W}" y1="${y(v)}" y2="${y(v)}"/><text x="${L - 6}" y="${y(v) + 4}" text-anchor="end">${v}</text>`;
  for (const t of marks) if (x(t) < W - 20) g += `<text x="${x(t)}" y="${H - 3}" text-anchor="middle">${tick >= 86400 ? day(t) : hm(t)}</text>`;
  const band = hours > 24 ? `<path class="band" d="${P(3, pts)}${P(2, [...pts].reverse()).replace("M", "L")}Z"/>` : "", last = now ?? pts.at(-1)[1], real = pts.flatMap(p => [p[2], p[3]]);
  const head = `<b>${last.toFixed(dec)}${unit}</b><span>${title} · 最低 ${Math.min(...real).toFixed(dec)}${unit}，最高 ${Math.max(...real).toFixed(dec)}${unit}</span>`;
  const f = el("div", { cls:"chart", style:`--s:${color}`, html:`<header>${head}</header><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${title}曲线">${g}${band}<path class="line" d="${P(1, pts)}"/><g hidden><line class="cur" y1="8" y2="${H - B}"/><circle class="pt" r="5"/></g></svg>` });
  const svg = f.querySelector("svg"), cur = svg.querySelector("g:last-child"), hd = f.querySelector("header");
  const move = e => {
    const r = svg.getBoundingClientRect(), t = t0 + ((e.clientX - r.left) / r.width * W - L) / (W - L - 6) * (t1 - t0), p = pts.reduce((a, b) => Math.abs(b[0] - t) < Math.abs(a[0] - t) ? b : a);
    cur.removeAttribute("hidden"); cur.firstChild.setAttribute("x1", x(p[0])); cur.firstChild.setAttribute("x2", x(p[0])); cur.lastChild.setAttribute("cx", x(p[0])); cur.lastChild.setAttribute("cy", y(p[1]));
    hd.innerHTML = `<b>${p[1].toFixed(dec)}${unit}</b><span>${title} · ${day(p[0])} ${hm(p[0])}</span>`;
  };
  svg.addEventListener("pointermove", move); svg.addEventListener("pointerdown", move); svg.addEventListener("pointerleave", () => { cur.setAttribute("hidden", ""); hd.innerHTML = head; }); box.append(f);
}
async function loadSparks() {
  const dids = HOME?.ready ? HOME.devices.filter(climate).map(d => d.did) : []; if (!dids.length) return;
  const r = await api(`/api/history?dids=${encodeURIComponent(dids.join(","))}&hours=24&points=48`); if (r.ok !== false) { Object.assign(SPARK, r); update(); }
}

/* ---------- 亮着的灯、要留意的 ---------- */
function openLit() {
  const body = sheet("亮着的灯"), all = lit(), live = [];
  for (const d of all) { const s = sw(true, async v => (await setProp(d, d.card.power, v, `${d.name}已${v ? "开" : "关"}`)).ok, d.name); live.push(() => s.setAttribute("aria-checked", isOn(d))); body.append(row([d.name, el("small", {}, join(roomName(d.room), val(d, d.card.bright) ? `${val(d, d.card.bright)}%` : ""))], s)); }
  SHEET.update = () => live.forEach(f => f());
  if (all.length > 1) body.append(el("div", { cls:"foot" }, btn(`全部关掉`, async () => {
    const on = all.filter(isOn); if (!on.length || !await ask({ title:`关掉这 ${on.length} 盏灯？`, text:on.map(d => d.name).join("、"), ok:"全部关掉" })) return;
    const rs = await Promise.all(on.map(d => setProp(d, d.card.power, false, d.name))), bad = on.filter((_, i) => !rs[i].ok);
    toast(bad.length ? `这几盏没关上：${bad.map(d => d.name).join("、")}` : `${on.length} 盏灯都关了`, bad.length > 0); if (!bad.length) $("#sheet").close();
  }, "primary")));
}
function openAttention() { const body = sheet("要留意的设备"); for (const [d, why] of attention()) body.append(row([d.name, el("small", {}, join(roomName(d.room), why))], btn("查看", () => openDevice(d)))); body.append(el("p", { cls:"hint", style:"margin-top:14px" }, "不再用的设备可以点「查看」再「隐藏」，就不会出现在这里。")); }
async function rename(d) {
  const n = await ask({ title:"改名", text:"只在这个页面生效，不改米家 App 里的名字。留空就恢复原名。", ok:"保存", input:d.name }); if (n === null) return;
  const names = { ...SET.names }; if (n.trim() && n.trim() !== d.cloud_name) names[d.did] = n.trim(); else delete names[d.did];
  await save({ names }); await loadHome(); $("#sheet").close();
}
async function hide(d) { if (await ask({ title:`隐藏「${d.name}」？`, text:"房间和「全部」里不再显示，也不再提醒。之后可以在设置里恢复；首页上的不受影响。", ok:"隐藏" })) { await save({ hidden:[...SET.hidden, d.did] }); $("#sheet").close(); } }

/* ---------- 登录和设置 ---------- */
function loginBox(box, msg) {
  const area = el("div"), hint = t => { area.innerHTML = ""; area.append(el("p", { cls:"hint" }, t)); };
  const b = btn("扫码登录米家", async () => {
    b.disabled = true; hint("正在获取二维码…"); let r = await api("/api/login", {}), shownQr = "";
    for (;;) {
      if (r.state === "waiting") { if (shownQr !== r.svg) { shownQr = r.svg; area.innerHTML = `<div class="qr">${r.svg}</div>`; area.append(el("p", { cls:"hint" }, r.msg)); } }
      else if (r.state === "ok") { hint("登录成功，正在加载设备…"); return setTimeout(() => location.reload(), 800); }
      else { b.disabled = false; return hint(r.msg || r.error || "登录失败，请重试"); }
      await new Promise(res => setTimeout(res, 2000)); r = (await api("/api/settings")).login || r; if (!box.isConnected) return;
    }
  }, "primary");
  box.innerHTML = ""; box.append(el("div", { cls:"login" }, el("h2", {}, msg), el("p", { cls:"hint" }, "用手机上的米家 App 扫码。登录凭据只存在这台服务器上。"), b, area));
}
async function openSettings() {
  SET = await api("/api/settings"); const body = sheet("设置"), reopen = async p => { await save(p); openSettings(); }, byId = Object.fromEntries((HOME?.devices || []).map(d => [d.did, d]));
  const acct = el("div"), login = () => loginBox(acct, "重新登录会替换当前的登录凭据"), when = SET.loaded_at ? `设备列表 ${ago(SET.loaded_at)}${SET.loaded_at > Date.now() / 1000 - 60 ? "更新" : "前更新"}` : "这次启动后还没连上过小米云";
  if (SET.logged_in && CLOUD.kind !== "login") acct.append(row(["已登录", el("small", {}, CLOUD.kind === "ok" ? when : CLOUD.msg)], btn("重新扫码", login))); else loginBox(acct, CLOUD.msg || "还没有登录米家账号");
  const rf = btn("刷新", async () => { rf.disabled = true; const r = await api("/api/refresh", {}); rf.disabled = false; toast(r.ok ? "设备列表已更新" : r.error, !r.ok); if (r.ok) { await loadHome(); openSettings(); } });
  body.append(group("米家账号", acct, row(["设备列表", el("small", {}, "在米家 App 里加了设备、改了名字或房间之后点一下")], rf), SET.homes.length > 1 ? row("家庭", select(SET.homes.map(h => [h, h]), SET.current_home, async v => { await save({ home:v }); await loadHome(); go("all"); $("#sheet").close(); })) : null));
  body.append(group("显示",
    row("隐藏连不上的设备", sw(SET.hide_offline, v => save({ hide_offline:v }).then(r => r.ok !== false), "隐藏连不上的设备")),
    row(["隐藏没有可用功能的设备", el("small", {}, "无线开关、打印机等")], sw(SET.hide_useless, v => save({ hide_useless:v }).then(r => r.ok !== false), "隐藏没有可用功能的设备")),
    row("打开页面时显示", select((HOME?.ready ? tabs() : []).map(t => [t.id, t.name]), SET.default_tab, v => save({ default_tab:v }))),
    row(["状态刷新间隔", el("small", {}, "局域网直连的设备；走小米云的固定 30 秒")], select([[3, "3 秒"], [5, "5 秒"], [10, "10 秒"], [30, "30 秒"], [60, "1 分钟"]], SET.refresh_sec, v => save({ refresh_sec:v }))),
    SET.order.length ? row(["卡片顺序", el("small", {}, "「全部」和各房间里拖动过的顺序")], btn("恢复默认", () => reopen({ order:[] }))) : null));
  body.append(group("挂屏", row([`${location.origin}/home`, el("small", {}, "只显示首页，固定深色，适合平板常亮挂着")], btn("打开", () => open("/home")))));
  const hidden = SET.hidden.filter(id => byId[id]), named = Object.keys(SET.names).filter(id => byId[id]);
  if (hidden.length) body.append(group("已隐藏的设备", ...hidden.map(id => row([byId[id].name, el("small", {}, roomName(byId[id].room))], btn("恢复", () => reopen({ hidden:SET.hidden.filter(x => x !== id) }))))));
  if (named.length) body.append(group("改过名的设备", ...named.map(id => row([SET.names[id], el("small", {}, "米家里叫：" + byId[id].cloud_name)], btn("恢复原名", async () => { const names = { ...SET.names }; delete names[id]; await save({ names }); await loadHome(); openSettings(); })))));
}

/* ---------- 启动和实时推送 ---------- */
async function loadHome() {
  const h = await api("/api/home"); if (h.ok === false) return false;
  HOME = h; CLOUD = h.cloud || CLOUD; document.body.classList.toggle("bare", !h.ready);
  if (!h.ready) { $("#nav").innerHTML = ""; $("#summary").innerHTML = ""; TILES.clear(); KEYS = ""; setText($("#title"), "米家中控台"); if (CLOUD.kind === "login" && !KIOSK) loginBox($("#grid"), h.error); else $("#grid").innerHTML = ""; if (CLOUD.kind !== "login" || KIOSK) $("#grid").append(el("p", { cls:"empty" }, CLOUD.kind === "login" ? `${h.error}。在电脑或手机上打开完整页面登录` : `${h.error}${CLOUD.kind === "ok" ? "" : "，会自动重试"}`)); return true; }
  if (!tabs().some(t => t.id === TAB)) TAB = "all"; KEYS = ""; renderNav(); render(); loadSparks(); return true;
}
function connect() {
  const es = new EventSource("/api/events"), on = (n, f) => es.addEventListener(n, e => f(JSON.parse(e.data)));
  let timer = 0, wasLost = false;
  es.onopen = () => { LIVE = true; updateBanner.lost = false; clearTimeout(timer); timer = 0; if (wasLost) { wasLost = false; loadHome(); } update(); };
  es.onerror = () => { LIVE = false; if (!timer) timer = setTimeout(() => { wasLost = true; updateBanner.lost = true; update(); }, 4000); if (es.readyState === 2) { es.close(); setTimeout(connect, 5000); } };
  on("hello", h => { if (h.build !== BUILD && sessionStorage.getItem("build") !== h.build) { sessionStorage.setItem("build", h.build); reloadWhenIdle(); } });   // 服务器更新过：没在操作的时候自己换成新页面（挂屏不用人去刷新）
  on("state", s => { if (!Object.keys(ST).length) setTimeout(() => document.body.classList.add("live"), 1500); const before = SET.hide_offline && Object.values(ST).filter(x => x.online).length; Object.assign(ST, s); if (SET.hide_offline && before !== Object.values(ST).filter(x => x.online).length) render(); else update(); });
  on("settings", s => { SET = s; if (JSON.stringify(s.names) !== connect.names) { connect.names = JSON.stringify(s.names); loadHome(); } else render(); });
  on("home", loadHome); on("cloud", c => { const back = c.kind === "ok" && !HOME.ready; CLOUD = c; back ? loadHome() : HOME.ready ? update() : loadHome(); });
}
function reloadWhenIdle() { if ($("#sheet").open || $("#ask").open || EDIT || DRAG) setTimeout(reloadWhenIdle, 5000); else location.reload(); }
(async function start() {
  for (;;) { SET = await api("/api/settings"); if (SET.ok !== false && await loadHome0()) break; $("#grid").innerHTML = '<p class="empty">连不上中控台服务器，正在重试…</p>'; await new Promise(r => setTimeout(r, 3000)); }
  connect.names = JSON.stringify(SET.names); connect();
  setInterval(update, 30000);          // 「无人 37 分钟」这类时间自己往前走
  setInterval(loadSparks, 600000);
})();
async function loadHome0() { TAB = KIOSK ? "pinned" : SET.default_tab; return loadHome(); }
document.addEventListener("touchstart", () => {}, { passive:true });   // 让 iOS 上 :active 按下效果生效
document.addEventListener("visibilitychange", () => { if (!document.hidden) update(); });

"use strict";
// The dashboard asks the same questions an agent asks, through the same door. Every word on the page is put in as plain text, never as HTML.
const $ = s => document.querySelector(s);
const el = (tag, props = {}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) k in e ? (e[k] = v) : e.setAttribute(k, v);
  e.append(...kids.filter(k => k !== null && k !== undefined));
  return e;
};
const svg = (tag, at = {}, text) => {
  const e = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(at)) e.setAttribute(k, v);
  if (text !== undefined) e.textContent = text;
  return e;
};
const money = v => v === null || v === undefined ? "" : v >= 1e9 ? "$" + (v / 1e9).toFixed(1) + "bn" : v >= 1e6 ? "$" + (v / 1e6).toFixed(1) + "m" : v >= 1e4 ? "$" + Math.round(v / 1e3) + "k" : "$" + v.toLocaleString("en-US", v < 100 && v % 1 ? { minimumFractionDigits: 2, maximumFractionDigits: 2 } : { maximumFractionDigits: 0 });
const num = v => v === null || v === undefined ? "" : typeof v === "number" ? v.toLocaleString("en-US", { maximumSignificantDigits: 6 }) : String(v);
const cash = v => v === null || v === undefined ? "" : (v < 0 ? "-$" : "$") + Math.abs(v).toFixed(2);
const say = t => (t[0].toUpperCase() + t.slice(1)).replace(/^Usd must/, "The amount must").replace(/^Days must/, "The days must").replace(/^Asset /, "The coin ");
const read = s => Number(String(s).replace(/[$,\s]/g, "").replace(/k$/i, "e3").replace(/m$/i, "e6"));

class Down extends Error {}                    // the copy itself can't be reached: that belongs in the top line, not next to one question
async function post(path, body) {
  let r;
  try {
    r = await fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body), credentials: "same-origin" });
  } catch {
    throw new Down("Just Right is not running. Type 'justright start' in a terminal, then 'justright open'.");
  }
  if (r.status === 401) throw new Down("This page has been signed out. Type 'justright open' in a terminal to get back in.");
  const d = await r.json();
  if (!r.ok && !d.error) d.error = "Something went wrong.";
  return d;
}
const ask = async (tool, args = {}) => {
  const d = await post("/ask", { tool, args });
  if (d.error) throw new Error(d.error);
  return d;
};

// ---------------------------------------------------------------- small parts
const tip = $("#tip");
function hover(g, head, lines) {
  const show = (x, y) => {
    tip.replaceChildren(el("b", {}, head), ...lines.filter(Boolean).map(l => el("div", {}, l)));
    tip.hidden = false;
    tip.style.left = Math.max(8, Math.min(x + 14, innerWidth - tip.offsetWidth - 10)) + "px";
    tip.style.top = (y + 18 + tip.offsetHeight > innerHeight ? y - tip.offsetHeight - 12 : y + 18) + "px";
  };
  g.addEventListener("pointermove", e => show(e.clientX, e.clientY));
  g.addEventListener("pointerleave", () => { tip.hidden = true; });
  g.addEventListener("focus", () => { const b = g.getBoundingClientRect(); show(b.left + b.width / 2, b.top + b.height / 2); });
  g.addEventListener("blur", () => { tip.hidden = true; });
  g.setAttribute("tabindex", "0");
  g.setAttribute("role", "img");
  g.setAttribute("aria-label", [head, ...lines.filter(Boolean)].join(". "));
}
function table(rows, cols) {
  const use = cols.filter(([k]) => rows.some(r => (typeof k === "function" ? k(r) : r[k]) !== undefined && (typeof k === "function" ? k(r) : r[k]) !== null));
  const cell = ([k, , f]) => r => { const v = typeof k === "function" ? k(r) : r[k]; return v instanceof Node ? v : f && v !== null && v !== undefined ? f(v) : num(v); };
  return el("table", {}, el("thead", {}, el("tr", {}, ...use.map(c => el("th", { className: c[3] || "" }, c[1])))),
    el("tbody", {}, ...rows.map(r => el("tr", {}, ...use.map(c => el("td", { className: c[3] || "" }, cell(c)(r)))))));
}
const bps = v => (v / 100).toFixed(3) + "%";

// ---------------------------------------------------------------- where, and how much
function sizes(places, usd) {
  const W = Math.max(330, $("#decide").clientWidth - 2 * parseFloat(getComputedStyle($("#decide")).paddingLeft)), small = W < 560;
  const left = small ? 108 : 150, right = small ? 58 : 76, rowH = 34, top = 30, H = top + rowH * places.length + 26;
  const lo = Math.min(1e3, usd / 3), hi = Math.max(1e7, usd * 3, ...places.map(p => (p.too_much_usd || p.just_right_usd || 0) * 1.3));
  const x = v => left + (W - left - right) * (Math.log10(Math.max(v, lo)) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo));
  const s = svg("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H });
  for (let t = Math.ceil(Math.log10(lo)); 10 ** t <= hi; t += small ? 2 : 1) {
    s.append(svg("line", { x1: x(10 ** t), x2: x(10 ** t), y1: top, y2: H - 24, class: "grid" }), svg("text", { x: x(10 ** t), y: H - 6, "text-anchor": "middle", class: "s" }, money(10 ** t).replace(".0", "")));
  }
  places.forEach((p, i) => {
    const y = top + rowH * i + rowH / 2, g = svg("g", { class: "row" });
    g.append(svg("rect", { x: 0, y: y - rowH / 2, width: W, height: rowH, class: "hit" }), svg("text", { x: 0, y: y + 5 }, small && p.place.length > 14 ? p.place.slice(0, 13) + "." : p.place));
    if (p.just_right_usd > lo) g.append(svg("rect", { x: x(lo), y: y - 4, width: Math.max(3, x(p.just_right_usd) - x(lo)), height: 8, rx: 4, fill: "var(--right)" }));
    if (p.too_much_usd) g.append(svg("line", { x1: x(p.just_right_usd) + 3, x2: x(p.too_much_usd) - 3, y1: y, y2: y, stroke: "var(--soft)", "stroke-width": 1, "stroke-dasharray": "2 4" }), svg("rect", { x: x(p.too_much_usd) - 1.5, y: y - 9, width: 3, height: 18, fill: "var(--much)" }));
    g.append(svg("text", { x: W, y: y + 5, "text-anchor": "end" }, money(p.just_right_usd)));
    hover(g, `${money(p.just_right_usd)} is just right on ${p.place}`, [p.too_much_usd ? `${money(p.too_much_usd)} is too much` : "", p.limited_by ? `Held back because ${p.limited_by}` : "", p.note || ""]);
    s.append(g);
  });
  const u = x(usd), end = u > W - 190;
  s.append(svg("line", { x1: u, x2: u, y1: top - 6, y2: H - 24, stroke: "var(--ink)", "stroke-width": 2 }), svg("text", { x: u + (end ? -8 : 8), y: top - 10, "text-anchor": end ? "end" : "start", "font-weight": 600 }, `you, ${money(usd)}`));
  $("#sizes .plot").replaceChildren(s);
  $("#sizes").hidden = false;
}

// the six deepest places, with the recommended one always among them and first
function pickRows(all, best) {
  const good = all.filter(p => p.just_right_usd), top = best && good.find(p => p.place === best.place);
  return top ? [top, ...good.filter(p => p !== top).slice(0, 5)] : good.slice(0, 6);
}
let last = null;
async function decide(quiet) {
  const f = $("#say"), side = f.side.value, usd = read(f.usd.value), asset = f.asset.value.trim(), days = read(f.days.value) || 7;
  const h = $("#verdict"), b = $("#best"), spot = side === "buy" || side === "sell";
  $("#fordays").hidden = spot;
  if (!(usd >= 10)) { h.className = "wait"; h.textContent = "How many dollars?"; b.textContent = "Type an amount of $10 or more."; return; }
  if (!asset) { h.className = "wait"; h.textContent = "Which coin?"; b.textContent = "Type a ticker, for example ETH or TSLA."; return; }
  const go = f.querySelector("button");
  if (!quiet) {
    go.disabled = true;
    if (last) { $("#decide").querySelectorAll("figure,h1,#best").forEach(e => e.classList.add("stale")); } else { h.className = "wait"; h.textContent = "Reading the markets"; b.textContent = "29 exchange feeds and 17 chains. The first read takes up to a minute, after that it's quick."; }
  }
  try {
    const args = { asset, side, usd };
    const w = await ask("where", spot ? args : { ...args, days });
    const z = await ask("size", { ...args, ...(w.best ? { include: w.best.place } : {}) }).catch(e => ({ error: e.message }));
    last = Date.now();
    const y = z.your_size, best = w.best, short = String(w.answer || "").startsWith("INCOMPLETE");
    const ok = y && y.verdict === "just right";
    h.className = !best || (y && !ok) ? "much" : "right";
    h.textContent = !best ? "Nowhere takes that" : y && !ok ? "Too much" : "Just right";
    const paid = best && best.cost_usd < 0;
    const most = (z.places || []).reduce((a, p) => (p.just_right_usd || 0) > (a ? a.just_right_usd : 0) ? p : a, null);
    if (best && y && !ok && most) b.replaceChildren("The most any one place takes at a fair cost is ", el("b", {}, `${money(most.just_right_usd)} on ${most.place}`), ". Split it up, spread it over days, or go smaller.", el("small", {}, `All at once on ${best.place} it would cost about ${money(Math.abs(best.cost_usd))}. Fair price $${num(w.fair_price)}.`));
    else b.replaceChildren(...(best ? [`${{ long: "Go long", short: "Go short", buy: "Buy", sell: "Sell" }[side]} on `, el("b", {}, best.place), paid ? `. You'd be paid about ${money(-best.cost_usd)}` : `. It costs about ${money(best.cost_usd)}`, spot ? " after fees." : ` for ${days} day${days === 1 ? "" : "s"}, in and out.`] : [w.answer]),
      el("small", {}, best ? `${w.places_compared} places compared.${w.worst.place === best.place ? "" : ` The worst was ${w.worst.place} at ${money(Math.abs(w.worst.cost_usd))}${w.worst.cost_usd < 0 ? " paid to you" : ""}.`} Fair price $${num(w.fair_price)}.` : ""),
      ...(short ? [el("small", { className: "warn" }, "Too much of the market is missing right now, so a better place may be hidden. Try again in a minute.")] : []),
      ...(w.warnings || []).slice(0, 2).map(t => el("small", { className: "warn" }, t[0].toUpperCase() + t.slice(1) + ".")));
    if (z.places && z.places.length) sizes(pickRows(z.places, best), usd); else $("#sizes").hidden = true;
    const all = best ? [best, ...w.others] : [];
    $("#alltable").hidden = !all.length;
    $("#alltable .body").replaceChildren(table(all, [["place", "place"], ["kind", "kind", undefined, "t"], ["cost_usd", "total", cash], ["in_bps", "getting in", bps], ["out_bps", "getting out", bps], ["hold_bps", "holding", bps], ["gas_usd", "gas", v => "$" + v], ["route", "route", undefined, "t"]]), el("p", {}, w.how || ""));
  } catch (e) {
    if (!quiet || !last) { h.className = "wait"; h.textContent = "Can't say"; b.textContent = say(e.message); $("#sizes").hidden = true; $("#alltable").hidden = true; }
    if (e instanceof Down) note(e.message, true);
  }
  go.disabled = false;
  $("#decide").querySelectorAll(".stale").forEach(e => e.classList.remove("stale"));
}

// ---------------------------------------------------------------- QWAP
function band(rows) {
  const box = $("#band .plot"), W = Math.max(320, $("#qwap").clientWidth - parseFloat(getComputedStyle($("#qwap")).paddingLeft) - parseFloat(getComputedStyle($("#qwap")).paddingRight));
  const left = 92, right = 108, rowH = 40, top = 26, H = top + rowH * rows.length + 24, far = Math.max(.6, ...rows.map(r => Math.abs(r.off_by_pct) * 1.08));
  const x = v => left + (W - left - right) * (v + far) / (2 * far), s = svg("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H });
  s.append(svg("rect", { x: x(-.5), y: top - 4, width: x(.5) - x(-.5), height: H - top - 18, fill: "#ffffff08" }));
  for (const [v, t] of [[-.5, "-0.5%"], [0, "fair"], [.5, "+0.5%"]]) s.append(svg("line", { x1: x(v), x2: x(v), y1: top - 4, y2: H - 22, class: "edge", ...(v ? { "stroke-dasharray": "3 4" } : {}) }), svg("text", { x: x(v), y: H - 5, "text-anchor": "middle", class: "s" }, t));
  s.append(svg("text", { x: x(-far), y: 12, class: "s" }, "cheap"), svg("text", { x: x(far), y: 12, "text-anchor": "end", class: "s" }, "dear"));
  rows.forEach((r, i) => {
    const y = top + rowH * i + rowH / 2 - 4, g = svg("g", { class: "row" }), v = r.off_by_pct, n = r.usually_off_by_in_an_hour_pct, c = Math.abs(v) < .05 ? "var(--soft)" : v < 0 ? "var(--cool)" : "var(--much)";
    g.append(svg("rect", { x: 0, y: y - rowH / 2, width: W, height: rowH, class: "hit" }), svg("text", { x: 0, y: y + 5 }, r.pool));
    if (n !== undefined) g.append(svg("line", { x1: x(v), x2: x(n), y1: y, y2: y, stroke: "var(--soft)", "stroke-width": 2 }), svg("circle", { cx: x(n), cy: y, r: 5, fill: "var(--deep)", stroke: "var(--soft)", "stroke-width": 2 }));
    g.append(svg("circle", { cx: x(v), cy: y, r: 8, fill: c, stroke: "var(--deep)", "stroke-width": 2 }));
    const h = r.next_reset_in_about_hours;
    g.append(svg("text", { x: W, y: h === undefined ? y + 5 : y - 1, "text-anchor": "end" }, "$" + num(r.price_here)));
    if (h !== undefined) g.append(svg("text", { x: W, y: y + 15, "text-anchor": "end", class: "s", "font-size": 12 }, h < .2 ? "reset due now" : `reset in ~${h < 1 ? Math.round(h * 60) + " min" : h.toFixed(1) + " h"}`));
    hover(g, `${r.pool}: ${Math.abs(v).toFixed(2)}% ${v < 0 ? "cheap" : "dear"}`, [`Now $${num(r.price_here)}, fair $${num(r.fair_price)}`, n !== undefined ? `Usually ${Math.abs(n).toFixed(2)}% ${n < 0 ? "cheap" : "dear"} an hour later` : "", `Up to ${money(r.just_right_buy_usd)} to buy, ${money(r.just_right_sell_usd)} to sell`, r.last_hour ? `${num(r.last_hour.trades)} trades in the last hour` : ""]);
    s.append(g);
  });
  box.replaceChildren(s);
  $("#band").hidden = false;
}
async function qwap() {
  try {
    const d = await ask("qwap");
    const live = d.pools.filter(p => p.pool_usd > 1000 && p.pool !== "USDT/USDC"), h = d.last_hour;
    $("#qlead").textContent = (h ? `${num(h.trades)} trades in the last hour, ${money(h.dollars)} of test money. ` : "") + (d.round_trip && d.round_trip.pays ? `A round trip pays: ${d.round_trip.path.join(", ")}, about ${money(d.round_trip.profit_usd)}.` : "No round trip pays after fees.") + (d.warnings ? " " + d.warnings.join(". ") + "." : "");
    band(live);
    const lh = k => r => r.last_hour ? r.last_hour[k] : undefined;
    $("#qtable .body").replaceChildren(table(d.pools, [["pool", "pool"], [lh("trades"), "trades"], [lh("wallets"), "wallets"], [lh("bought_usd"), "bought", money], [lh("sold_usd"), "sold", money], ["just_right_buy_usd", "most to buy", money], ["just_right_sell_usd", "most to sell", money], ["pool_usd", "in the pool", money]]), el("p", {}, d.how));
  } catch (e) { if (e instanceof Down) note(e.message, true); else $("#qlead").textContent = e.message; }
}
async function route() {
  const f = $("#route"), o = $("#routeout"), usd = read(f.usd.value);
  if (f.sell.value === f.buy.value) { o.textContent = "Pick two different coins."; return; }
  if (!(usd > 0)) { o.textContent = "Type an amount above zero."; return; }
  o.textContent = "Working it out.";
  try {
    const d = await ask("qwap_route", { sell: f.sell.value, buy: f.buy.value, usd });
    const w = d.waiting_an_hour_bps;
    if (d.answer.startsWith("Too much")) { o.replaceChildren(d.answer); return; }
    o.replaceChildren(`${d.route}. You'd get about ${num(d.get)} ${f.buy.value}, ${bps(Math.abs(d.cost_bps))} ${d.cost_bps >= 0 ? "under" : "over"} fair.`, el("small", {}, (Math.abs(w) >= 8 ? (w > 0 ? `Waiting an hour usually gets you ${bps(w)} more. ` : `Go now: waiting an hour usually costs ${bps(-w)}. `) : "Waiting makes little difference. ") + (d.split ? `Split over ${d.split.length} routes for ${bps(d.split_gain_bps)} more.` : "")));
  } catch (e) { o.textContent = e.message; }
}

// ---------------------------------------------------------------- your own words: the answer comes back as light markdown
function rich(text) {
  const out = [], lines = text.split("\n"), bits = t => t.split(/\*\*(.+?)\*\*/g).map((p, i) => i % 2 ? el("b", {}, p) : p.replace(/`/g, ""));
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i].trim();
    if (!l) continue;
    if (l.startsWith("|") && (lines[i + 1] || "").replace(/[|\-:\s]/g, "") === "") {
      const row = r => r.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim()), head = row(l), rows = [];
      for (i += 2; i < lines.length && lines[i].trim().startsWith("|"); i++) rows.push(row(lines[i]));
      i--;
      out.push(el("div", { className: "body" }, el("table", {}, el("thead", {}, el("tr", {}, ...head.map(c => el("th", {}, ...bits(c))))), el("tbody", {}, ...rows.map(r => el("tr", {}, ...r.map(c => el("td", {}, ...bits(c)))))))));
    } else if (/^[-*] /.test(l)) {
      const li = [];
      for (; i < lines.length && /^\s*[-*] /.test(lines[i]); i++) li.push(el("li", {}, ...bits(lines[i].replace(/^\s*[-*] /, ""))));
      i--;
      out.push(el("ul", {}, ...li));
    } else out.push(el("p", {}, ...bits(l.replace(/^#+ /, ""))));
  }
  return out;
}
async function free() {
  const q = $("#q").value.trim(), o = $("#said"), go = $("#free button");
  if (!q) { $("#q").focus(); return; }
  go.disabled = true;
  const t0 = Date.now(), p = el("p", {}, "Thinking, and reading the markets. Up to a minute.");
  o.replaceChildren(p);
  const t = setInterval(() => { p.textContent = `Thinking, and reading the markets. ${Math.round((Date.now() - t0) / 1000)} seconds so far.`; }, 1000);
  try {
    const d = await post("/talk", { question: q });
    if (d.error) throw new Error(d.error);
    o.replaceChildren(...rich(d.text));
  } catch (e) { o.replaceChildren(el("p", { className: "warn" }, e.message)); }
  clearInterval(t);
  go.disabled = false;
}

// ---------------------------------------------------------------- the drawers: a one-line summary up front, the rest when opened
const peek = (id, t) => { $(id + " .peek").textContent = t; };
const drawers = {
  "#d-arb": async (body, open) => {
    const d = await ask("arbitrage"), g = (d.price_gaps || []).filter(x => x.real), h = (d.holding_cost_gaps || []).filter(x => x.real);
    peek("#d-arb", g.length ? `${g[0].coin} pays about ${money(g[0].after_bridge_usd)} on $5,000` : h.length ? `no price gap pays, ${h.length} holding-cost gaps might` : "nothing pays after costs");
    if (!open) return;
    body.replaceChildren(el("p", {}, d.answer), table((d.price_gaps || []), [["coin", "price gap in"], ["buy", "buy on", undefined, "t"], ["sell", "sell on", undefined, "t"], ["after_bridge_usd", "left after costs", cash], [r => r.blocked ? "no: " + r.blocked : r.real ? "yes" : "no", "real?", undefined, "t"]]), el("p", {}, ""),
      table((d.holding_cost_gaps || []), [["coin", "holding-cost gap in"], ["long_on", "long on", undefined, "t"], ["short_on", "short on", undefined, "t"], ["realistic_usd", "likely over a week", cash], ["bad_case_usd", "in a bad week", cash]]));
  },
  "#d-watch": async (body, open) => {
    const d = await ask("alerts");
    peek("#d-watch", `${d.watches.length} live, ${d.alerts.length} gone off`);
    if (!open) return;
    const when = m => m < 60 ? Math.round(m) + " min ago" : m < 1440 ? (m / 60).toFixed(1) + " h ago" : Math.round(m / 1440) + " days ago";
    body.replaceChildren(...(d.alerts.length ? [table(d.alerts.slice().reverse(), [["what", "gone off", undefined, "t"], ["value", "it was"], ["minutes_ago", "when", when], ["note", "note", undefined, "t"]]), el("p", {}, "")] : []),
      d.watches.length ? table(d.watches, [["what", "watching for", undefined, "t"], ["now", "it is"], ["days_left", "days left"], ["trouble", "trouble", undefined, "t"], [r => el("button", { type: "button", onclick: async e => { e.target.disabled = true; await ask("unwatch", { watch: r.watch }).catch(() => {}); drawer("#d-watch"); } }, "Remove"), ""]]) : el("p", {}, "No watches yet. Ask an agent 'tell me when ETH goes under $1,500', or type: justright watch price coin=ETH below=1500"));
  },
  "#d-record": async (body, open) => {
    const d = await ask("record");
    peek("#d-record", d.where ? `${d.where.scored} calls scored` : `${d.waiting} calls waiting to be scored`);
    if (!open) return;
    const t = await ask("evidence");
    body.replaceChildren(el("p", {}, d.answer), el("p", {}, "Tested on past data it had not seen (a bps is a hundredth of a percent):"), el("ul", {}, ...t.works.map(x => el("li", {}, x))), el("p", {}, "Tested and doesn't work:"), el("ul", {}, ...t.does_not_work.map(x => el("li", {}, x))));
  },
  "#d-past": async (body, open) => {
    const coin = $("#say").asset.value.trim() || "ETH";
    let d;
    try { d = await ask("past", { what: "depth", coin }); } catch (e) { peek("#d-past", "nothing recorded yet"); body.replaceChildren(el("p", {}, e.message)); return; }
    peek("#d-past", `recording since ${d.record_starts}`);
    if (open) body.replaceChildren(el("p", {}, `${coin.toUpperCase()}: dollars you could buy for under 0.1%, the middle reading of each day. One reading an hour while this machine is on.`), table(d.rows, [["place", "place"], ["first", "first day", money], ["last", "latest", money], ["change_pct", "change", v => (v > 0 ? "+" : "") + v + "%"], ["days_seen", "days"]]));
  },
  "#d-sources": async (body, open) => {
    const d = await ask("sources"), bad = Object.entries(d.not_answering || {});
    peek("#d-sources", bad.length ? `${bad.length} not answering` : "everything is answering");
    if (open) body.replaceChildren(el("p", {}, d.answer), el("p", {}, d.privacy), ...(bad.length ? [table(bad.map(([k, v]) => ({ k, v })), [["k", "not answering"], ["v", "why", undefined, "t"]])] : []));
  },
};
async function drawer(id) {
  const d = $(id), body = d.querySelector(".body");
  try { await drawers[id](body, d.open); } catch (e) { peek(id, "not available right now"); if (d.open) body.replaceChildren(el("p", {}, e.message)); }
}

// ---------------------------------------------------------------- keeping it fresh, only while somebody is looking
let lastGood = null, trouble = "";
function note(t, bad) { trouble = bad ? t : ""; line(); }
function line() {
  const s = $("#state"), age = lastGood ? Math.round((Date.now() - lastGood) / 1000) : null;
  s.className = trouble ? "bad" : "";
  s.textContent = trouble ? trouble : age === null ? "Reading the markets for the first time" : `On this machine only. Read ${age < 5 ? "just now" : age < 90 ? age + " seconds ago" : Math.round(age / 60) + " minutes ago"}`;
}
let busy = false;
let turn = 0;
async function round(quiet) {
  if (busy) return;
  busy = true;
  trouble = "";
  $("#again").disabled = !quiet;
  // on its own it re-reads QWAP every minute, and the order books behind the big answer only every five: those are heavy
  await Promise.all([quiet && ++turn % 5 ? null : decide(quiet), qwap()]);
  if (!trouble) lastGood = Date.now();
  line();
  $("#again").disabled = false;
  for (const id of ["#d-watch", "#d-record", "#d-past", "#d-sources", "#d-arb"]) if (!quiet || turn % 5 === 0 || id === "#d-watch") await drawer(id);
  busy = false;
}
$("#say").addEventListener("submit", e => { e.preventDefault(); decide(false); });
$("#say").side.addEventListener("change", () => { $("#fordays").hidden = ["buy", "sell"].includes($("#say").side.value); });
$("#route").addEventListener("submit", e => { e.preventDefault(); route(); });
$("#free").addEventListener("submit", e => { e.preventDefault(); free(); });
$("#again").addEventListener("click", () => round(false));
for (const id of Object.keys(drawers)) $(id).addEventListener("toggle", () => { if ($(id).open) drawer(id); });
setInterval(line, 5000);
setInterval(() => { if (!document.hidden) round(true); }, 60000);
document.addEventListener("visibilitychange", () => { if (!document.hidden && lastGood && Date.now() - lastGood > 60000) round(true); });
round(false);

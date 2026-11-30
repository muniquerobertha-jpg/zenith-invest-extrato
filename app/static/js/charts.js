/* Zenith Charts — gráficos SVG leves, responsivos e acessíveis.
   Os dados chegam já calculados pelo servidor (centavos). Aqui só desenhamos. */
(function () {
  "use strict";
  const NS = "http://www.w3.org/2000/svg";
  const brlFmt = new Intl.NumberFormat("pt-BR", { style: "currency", currency: "BRL" });
  const compact = new Intl.NumberFormat("pt-BR", { notation: "compact", maximumFractionDigits: 1 });
  const numFmt = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 2, minimumFractionDigits: 2 });

  const fmt = {
    brl: (cents) => brlFmt.format(cents / 100),
    brlShort: (cents) => "R$ " + compact.format(cents / 100),
    num: (v) => numFmt.format(v),
  };

  function el(tag, attrs, parent) {
    const n = document.createElementNS(NS, tag);
    for (const k in attrs || {}) n.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(n);
    return n;
  }

  function niceMax(v) {
    if (v <= 0) return 1;
    const p = Math.pow(10, Math.floor(Math.log10(v)));
    const m = v / p;
    const n = m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10;
    return n * p;
  }

  function ensureTooltip(host) {
    let t = host.querySelector(".tooltip");
    if (!t) {
      t = document.createElement("div");
      t.className = "tooltip";
      t.setAttribute("role", "status");
      host.appendChild(t);
    }
    return t;
  }

  function showTip(host, html, x, y) {
    const t = ensureTooltip(host);
    t.innerHTML = html;
    const w = host.clientWidth;
    t.classList.add("is-on");
    const tw = t.offsetWidth, th = t.offsetHeight;
    let left = x + 14;
    if (left + tw > w) left = x - tw - 14;
    if (left < 0) left = 4;
    let top = y - th - 10;
    if (top < 0) top = y + 14;
    t.style.left = left + "px";
    t.style.top = top + "px";
  }

  function hideTip(host) {
    const t = host.querySelector(".tooltip");
    if (t) t.classList.remove("is-on");
    host.classList.remove("is-hovering");
  }

  function esc(s) {
    return String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  }

  function legend(host, series, onToggle) {
    let lg = host.parentElement.querySelector(":scope > .legend[data-for='" + host.id + "']");
    if (!lg) {
      lg = document.createElement("div");
      lg.className = "legend";
      lg.dataset.for = host.id;
      host.after(lg);
    }
    lg.innerHTML = "";
    series.forEach((s, i) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = s.off ? "is-off" : "";
      b.setAttribute("aria-pressed", s.off ? "false" : "true");
      b.innerHTML = `<span class="sw" style="background:${s.color}"></span>${esc(s.name)}`;
      if (onToggle) b.addEventListener("click", () => onToggle(i));
      else b.disabled = true;
      lg.appendChild(b);
    });
  }

  /* ------------------------------------------------ Barras agrupadas */
  function bars(host, cfg) {
    const state = { series: cfg.series.map((s) => Object.assign({ off: false }, s)) };
    function draw(animate) {
      host.querySelectorAll("svg").forEach((s) => s.remove());
      const W = Math.max(host.clientWidth, 280);
      const H = cfg.height || 260;
      const pad = { l: 58, r: 8, t: 10, b: 30 };
      const vis = state.series.filter((s) => !s.off);
      const labels = cfg.labels;
      const n = labels.length;
      const vals = vis.flatMap((s) => s.values);
      const maxV = niceMax(Math.max(1, ...vals.map(Math.abs)));
      const minRaw = Math.min(0, ...vals);
      const minV = minRaw < 0 ? -niceMax(-minRaw) : 0;
      const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": cfg.aria || "Gráfico de barras" }, host);
      if (animate) host.classList.add("chart-anim"); else host.classList.remove("chart-anim");
      const y = (v) => pad.t + (H - pad.t - pad.b) * (1 - (v - minV) / (maxV - minV));
      for (let i = 0; i <= 4; i++) {
        const v = minV + ((maxV - minV) * i) / 4;
        const yy = y(v);
        el("line", { x1: pad.l, x2: W - pad.r, y1: yy, y2: yy, class: "grid-line" }, svg);
        const t = el("text", { x: pad.l - 8, y: yy + 4, "text-anchor": "end", class: "axis-text" }, svg);
        t.textContent = fmt.brlShort(v);
      }
      const gw = (W - pad.l - pad.r) / Math.max(n, 1);
      const inner = Math.min(gw * 0.72, 26 * vis.length + 8);
      const bw = Math.max(3, (inner - (vis.length - 1) * 3) / Math.max(vis.length, 1));
      const step = Math.max(1, Math.ceil(n / Math.floor((W - pad.l) / 56)));
      labels.forEach((lab, i) => {
        const gx = pad.l + gw * i + (gw - inner) / 2;
        if (i % step === 0) {
          const t = el("text", { x: pad.l + gw * i + gw / 2, y: H - 8, "text-anchor": "middle", class: "axis-text" }, svg);
          t.textContent = lab;
        }
        vis.forEach((s, j) => {
          const v = s.values[i] || 0;
          const y0 = y(0), y1 = y(v);
          const r = el("rect", {
            x: gx + j * (bw + 3), y: Math.min(y0, y1), width: bw, height: Math.max(1, Math.abs(y1 - y0)),
            rx: Math.min(6, bw / 2), fill: s.color, class: "bar", tabindex: 0,
            "aria-label": `${lab}: ${s.name} ${fmt.brl(v)}`,
          }, svg);
          r.style.animationDelay = i * 35 + "ms";
          const enter = (ev) => {
            host.classList.add("is-hovering");
            svg.querySelectorAll(".bar").forEach((b) => b.classList.remove("is-hot"));
            svg.querySelectorAll(`.bar[data-g='${i}']`).forEach((b) => b.classList.add("is-hot"));
            const rows = vis.map((ss) => `<div class="t-row"><span><span class="sw" style="background:${ss.color}"></span>${esc(ss.name)}</span><b>${fmt.brl(ss.values[i] || 0)}</b></div>`).join("");
            const extra = cfg.extra ? cfg.extra(i) : "";
            const box = host.getBoundingClientRect();
            const p = ev.touches ? ev.touches[0] : ev;
            const px = p && p.clientX ? p.clientX - box.left : gx;
            const py = p && p.clientY ? p.clientY - box.top : y1;
            showTip(host, `<div class="t-title">${esc(cfg.titles ? cfg.titles[i] : lab)}</div>${rows}${extra}`, px, py);
          };
          r.dataset.g = i;
          r.addEventListener("mousemove", enter);
          r.addEventListener("focus", enter);
          r.addEventListener("touchstart", enter, { passive: true });
          r.addEventListener("mouseleave", () => hideTip(host));
          r.addEventListener("blur", () => hideTip(host));
        });
      });
      if (minV < 0) el("line", { x1: pad.l, x2: W - pad.r, y1: y(0), y2: y(0), stroke: "rgba(255,255,255,.25)" }, svg);
    }
    const toggle = (i) => {
      state.series[i].off = !state.series[i].off;
      if (state.series.every((s) => s.off)) state.series[i].off = false;
      legend(host, state.series, toggle);
      draw(false);
    };
    legend(host, state.series, cfg.noToggle ? null : toggle);
    draw(true);
    observe(host, () => draw(false));
  }

  /* ------------------------------------------------ Linha / área */
  function line(host, cfg) {
    function draw(animate) {
      host.querySelectorAll("svg").forEach((s) => s.remove());
      const pts = cfg.points;
      if (!pts.length) return;
      const W = Math.max(host.clientWidth, 280);
      const H = cfg.height || 240;
      const pad = { l: cfg.isMoney === false ? 44 : 60, r: 10, t: 12, b: 28 };
      const vs = pts.map((p) => p.y);
      let minV = Math.min(...vs), maxV = Math.max(...vs);
      if (cfg.zero !== false) { minV = Math.min(0, minV); }
      if (minV === maxV) { maxV = maxV + Math.abs(maxV || 1) * 0.1; minV = minV - Math.abs(minV || 1) * 0.1; }
      const span = maxV - minV;
      maxV += span * 0.08; if (minV !== 0) minV -= span * 0.08;
      const svg = el("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": cfg.aria || "Gráfico de linha" }, host);
      if (animate) host.classList.add("chart-anim"); else host.classList.remove("chart-anim");
      const x = (i) => pad.l + ((W - pad.l - pad.r) * i) / Math.max(pts.length - 1, 1);
      const y = (v) => pad.t + (H - pad.t - pad.b) * (1 - (v - minV) / (maxV - minV));
      const fmtY = cfg.isMoney === false ? (v) => fmt.num(v) : fmt.brlShort;
      for (let i = 0; i <= 4; i++) {
        const v = minV + ((maxV - minV) * i) / 4;
        el("line", { x1: pad.l, x2: W - pad.r, y1: y(v), y2: y(v), class: "grid-line" }, svg);
        const t = el("text", { x: pad.l - 8, y: y(v) + 4, "text-anchor": "end", class: "axis-text" }, svg);
        t.textContent = fmtY(v);
      }
      const id = "g" + Math.random().toString(36).slice(2, 8);
      const defs = el("defs", {}, svg);
      const lg = el("linearGradient", { id, x1: 0, y1: 0, x2: 0, y2: 1 }, defs);
      el("stop", { offset: "0%", "stop-color": cfg.color, "stop-opacity": 0.35 }, lg);
      el("stop", { offset: "100%", "stop-color": cfg.color, "stop-opacity": 0 }, lg);
      let d = "";
      pts.forEach((p, i) => { d += (i ? "L" : "M") + x(i).toFixed(1) + "," + y(p.y).toFixed(1); });
      const base = y(Math.max(minV, 0));
      el("path", { d: d + `L${x(pts.length - 1)},${base}L${x(0)},${base}Z`, fill: `url(#${id})` }, svg);
      if (minV < 0 && maxV > 0) el("line", { x1: pad.l, x2: W - pad.r, y1: y(0), y2: y(0), stroke: "rgba(255,255,255,.22)", "stroke-dasharray": "4 4" }, svg);
      const path = el("path", { d, fill: "none", stroke: cfg.color, "stroke-width": 2.4, "stroke-linejoin": "round", "stroke-linecap": "round", class: "line" }, svg);
      try { path.style.setProperty("--len", Math.ceil(path.getTotalLength())); } catch (e) { /* noop */ }
      const step = Math.max(1, Math.ceil(pts.length / Math.floor((W - pad.l) / 70)));
      pts.forEach((p, i) => {
        if ((i % step === 0 && pts.length - 1 - i >= step * 0.6) || i === pts.length - 1) {
          const t = el("text", { x: x(i), y: H - 8, "text-anchor": i === 0 ? "start" : i === pts.length - 1 ? "end" : "middle", class: "axis-text" }, svg);
          t.textContent = p.label;
        }
      });
      const cross = el("line", { y1: pad.t, y2: H - pad.b, class: "crosshair", visibility: "hidden" }, svg);
      const dot = el("circle", { r: 5, fill: cfg.color, class: "dot", visibility: "hidden" }, svg);
      const hit = el("rect", { x: pad.l, y: pad.t, width: W - pad.l - pad.r, height: H - pad.t - pad.b, fill: "transparent", tabindex: 0, "aria-label": "Passe o cursor para ver os valores" }, svg);
      const move = (ev) => {
        const box = svg.getBoundingClientRect();
        const p = ev.touches ? ev.touches[0] : ev;
        const sx = ((p.clientX - box.left) / box.width) * W;
        const i = Math.max(0, Math.min(pts.length - 1, Math.round(((sx - pad.l) / (W - pad.l - pad.r)) * (pts.length - 1))));
        const pt = pts[i];
        cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
        dot.setAttribute("cx", x(i)); dot.setAttribute("cy", y(pt.y)); dot.setAttribute("visibility", "visible");
        const val = cfg.isMoney === false ? fmt.num(pt.y) + (cfg.unit ? " " + cfg.unit : "") : fmt.brl(pt.y);
        showTip(host, `<div class="t-title">${esc(pt.title || pt.label)}</div><div class="t-row"><span><span class="sw" style="background:${cfg.color}"></span>${esc(cfg.name || "Valor")}</span><b>${val}</b></div>`,
          (x(i) / W) * box.width, (y(pt.y) / H) * box.height);
      };
      hit.addEventListener("mousemove", move);
      hit.addEventListener("touchmove", move, { passive: true });
      hit.addEventListener("touchstart", move, { passive: true });
      hit.addEventListener("mouseleave", () => { cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); hideTip(host); });
    }
    draw(true);
    observe(host, () => draw(false));
  }

  /* ------------------------------------------------ Rosca */
  function donut(host, cfg) {
    const items = cfg.items.filter((i) => i.value > 0);
    const total = items.reduce((a, b) => a + b.value, 0);
    host.querySelectorAll("svg").forEach((s) => s.remove());
    const S = 220, R = 100, r = 66, cx = S / 2, cy = S / 2;
    const svg = el("svg", { viewBox: `0 0 ${S} ${S}`, role: "img", "aria-label": cfg.aria || "Gráfico de rosca" }, host);
    let a0 = -Math.PI / 2;
    const center = el("g", {}, svg);
    const t1 = el("text", { x: cx, y: cy - 4, "text-anchor": "middle", fill: "#EDF0FA", "font-size": 17, "font-weight": 700, class: "donut-center" }, center);
    const t2 = el("text", { x: cx, y: cy + 16, "text-anchor": "middle", class: "axis-text" }, center);
    const reset = () => { t1.textContent = fmt.brlShort(total); t2.textContent = cfg.centerLabel || "total"; };
    reset();
    items.forEach((it, idx) => {
      const frac = it.value / total;
      const a1 = a0 + frac * Math.PI * 2;
      const large = a1 - a0 > Math.PI ? 1 : 0;
      const gap = items.length > 1 ? 0.012 : 0;
      const s0 = a0 + gap, s1 = a1 - gap;
      const p = (rad, ang) => [cx + rad * Math.cos(ang), cy + rad * Math.sin(ang)];
      let d;
      if (items.length === 1) {
        d = `M${cx},${cy - R}A${R},${R} 0 1 1 ${cx - 0.01},${cy - R}L${cx - 0.01},${cy - r}A${r},${r} 0 1 0 ${cx},${cy - r}Z`;
      } else {
        const [x0, y0] = p(R, s0), [x1, y1] = p(R, s1), [x2, y2] = p(r, s1), [x3, y3] = p(r, s0);
        d = `M${x0},${y0}A${R},${R} 0 ${large} 1 ${x1},${y1}L${x2},${y2}A${r},${r} 0 ${large} 0 ${x3},${y3}Z`;
      }
      const path = el("path", { d, fill: it.color, class: "slice", tabindex: 0, "aria-label": `${it.label}: ${fmt.brl(it.value)}` }, svg);
      path.style.animation = `reveal .6s ${idx * 60}ms both`;
      const enter = (ev) => {
        host.classList.add("is-hovering");
        svg.querySelectorAll(".slice").forEach((s) => s.classList.remove("is-hot"));
        path.classList.add("is-hot");
        t1.textContent = (frac * 100).toFixed(1).replace(".", ",") + "%";
        t2.textContent = it.label.length > 18 ? it.label.slice(0, 17) + "…" : it.label;
        const box = host.getBoundingClientRect();
        const pnt = ev && (ev.touches ? ev.touches[0] : ev);
        showTip(host, `<div class="t-title">${esc(it.label)}</div><div class="t-row"><span>Valor</span><b>${fmt.brl(it.value)}</b></div><div class="t-row"><span>Participação</span><b>${(frac * 100).toFixed(1).replace(".", ",")}%</b></div>`,
          pnt && pnt.clientX ? pnt.clientX - box.left : box.width / 2, pnt && pnt.clientY ? pnt.clientY - box.top : 20);
      };
      const leave = () => { path.classList.remove("is-hot"); reset(); hideTip(host); };
      path.addEventListener("mousemove", enter);
      path.addEventListener("focus", enter);
      path.addEventListener("touchstart", enter, { passive: true });
      path.addEventListener("mouseleave", leave);
      path.addEventListener("blur", leave);
      a0 = a1;
    });
    svg.appendChild(center);
  }

  /* ------------------------------------------------ Barras horizontais */
  function hbars(host, cfg) {
    const items = cfg.items;
    host.innerHTML = "";
    const max = Math.max(1, ...items.map((i) => i.value));
    const list = document.createElement("div");
    list.className = "rank";
    items.forEach((it, i) => {
      const row = document.createElement("div");
      row.className = "rank-row";
      row.style.gridTemplateColumns = "minmax(0,1fr) auto";
      row.innerHTML = `<div style="min-width:0"><div class="name">${esc(it.label)}</div><div class="bar-track"><span style="width:${(it.value / max) * 100}%;background:${it.color};animation-delay:${i * 50}ms"></span></div></div><div class="val">${fmt.brl(it.value)}</div>`;
      list.appendChild(row);
    });
    host.appendChild(list);
  }

  /* ------------------------------------------------ Comparativo lado a lado */
  function compareBars(host, cfg) {
    bars(host, {
      labels: cfg.rows.map((r) => r.label.length > 12 ? r.label.slice(0, 11) + "…" : r.label),
      titles: cfg.rows.map((r) => r.label),
      series: [
        { name: cfg.a, color: "#6D6BFF", values: cfg.rows.map((r) => r.a) },
        { name: cfg.b, color: "#5B6688", values: cfg.rows.map((r) => r.b) },
      ],
      height: cfg.height || 280,
      aria: "Comparativo de despesas por categoria entre dois meses",
    });
  }

  const observers = new WeakMap();
  function observe(host, fn) {
    if (!("ResizeObserver" in window)) return;
    if (observers.has(host)) observers.get(host).disconnect();
    let w = host.clientWidth, t;
    const ro = new ResizeObserver(() => {
      if (Math.abs(host.clientWidth - w) < 8) return;
      w = host.clientWidth;
      clearTimeout(t);
      t = setTimeout(fn, 120);
    });
    ro.observe(host);
    observers.set(host, ro);
  }

  window.ZenithCharts = { bars, line, donut, hbars, compareBars, fmt };
})();

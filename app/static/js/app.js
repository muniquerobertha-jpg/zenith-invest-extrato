/* Zenith Invest — interações da interface (sem lógica financeira). */
(function () {
  "use strict";
  const $ = (s, r) => (r || document).querySelector(s);
  const $$ = (s, r) => Array.from((r || document).querySelectorAll(s));

  // Menu lateral no celular
  $$("[data-drawer-toggle]").forEach((b) => b.addEventListener("click", () => {
    document.body.classList.toggle("drawer-open");
  }));
  const backdrop = $(".drawer-backdrop");
  if (backdrop) backdrop.addEventListener("click", () => document.body.classList.remove("drawer-open"));
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") document.body.classList.remove("drawer-open"); });

  // Mensagens temporárias
  $$(".toast").forEach((t, i) => {
    const close = () => { t.classList.add("is-leaving"); setTimeout(() => t.remove(), 300); };
    const btn = $(".toast-close", t);
    if (btn) btn.addEventListener("click", close);
    if (!t.classList.contains("is-sticky")) setTimeout(close, 6000 + i * 800);
  });

  // Mostrar/ocultar senha e medidor de força
  $$(".pw-toggle").forEach((b) => b.addEventListener("click", () => {
    const input = b.parentElement.querySelector("input");
    const show = input.type === "password";
    input.type = show ? "text" : "password";
    b.setAttribute("aria-label", show ? "Ocultar senha" : "Mostrar senha");
    b.querySelector("use").setAttribute("href", show ? "#i-eyeoff" : "#i-eye");
  }));
  $$("[data-pw-meter]").forEach((input) => {
    const bar = $(input.dataset.pwMeter + " span");
    const label = $(input.dataset.pwMeter + "-label");
    input.addEventListener("input", () => {
      const v = input.value;
      let s = 0;
      if (v.length >= 10) s++;
      if (v.length >= 14) s++;
      if (/[a-zà-ÿ]/i.test(v) && /\d/.test(v)) s++;
      if (/[^a-z0-9à-ÿ]/i.test(v) || (/[a-z]/.test(v) && /[A-Z]/.test(v))) s++;
      const colors = ["#FF6E7A", "#FF6E7A", "#FFC15E", "#3BDC9E", "#2ED3C0"];
      const words = ["Muito fraca", "Fraca", "Razoável", "Boa", "Forte"];
      bar.style.width = (v ? Math.max(12, s * 25) : 0) + "%";
      bar.style.background = colors[s];
      if (label) label.textContent = v ? words[s] : "";
    });
  });

  // Botões com estado de carregamento ao enviar formulário
  $$("form[data-loading]").forEach((f) => f.addEventListener("submit", () => {
    const b = $("button[type=submit].btn", f) || $("button.btn", f);
    if (b) { b.classList.add("is-loading"); setTimeout(() => b.setAttribute("disabled", ""), 10); }
  }));

  // Confirmação antes de ações destrutivas (modal próprio, sem alert do navegador)
  const modal = $("#confirm-modal");
  let pending = null;
  $$("[data-confirm]").forEach((btn) => btn.addEventListener("click", (e) => {
    if (!modal) return;
    if (btn.dataset.confirmed === "1") return;
    e.preventDefault();
    pending = btn;
    $("#confirm-text", modal).textContent = btn.dataset.confirm;
    modal.classList.add("is-open");
    $("#confirm-ok", modal).focus();
  }));
  if (modal) {
    $("#confirm-cancel", modal).addEventListener("click", () => { modal.classList.remove("is-open"); pending = null; });
    $("#confirm-ok", modal).addEventListener("click", () => {
      modal.classList.remove("is-open");
      if (!pending) return;
      pending.dataset.confirmed = "1";
      const form = pending.closest("form");
      if (form) { if (pending.name) { const h = document.createElement("input"); h.type = "hidden"; h.name = pending.name; h.value = pending.value; form.appendChild(h); } form.requestSubmit ? form.requestSubmit() : form.submit(); }
      else if (pending.href) window.location = pending.href;
    });
  }

  // Período personalizado
  $$("[data-custom-toggle]").forEach((b) => b.addEventListener("click", () => {
    const f = $(b.dataset.customToggle);
    if (f) f.classList.toggle("is-open");
  }));

  // Ocultar valores (privacidade em lugares públicos)
  const hideBtn = $("[data-hide-values]");
  const KEY = "zenith-ocultar";
  function applyHide(on) {
    document.body.classList.toggle("hidden-values", on);
    if (hideBtn) {
      hideBtn.setAttribute("aria-pressed", on ? "true" : "false");
      const u = hideBtn.querySelector("use");
      if (u) u.setAttribute("href", on ? "#i-eyeoff" : "#i-eye");
    }
  }
  let initial = document.body.dataset.hideDefault === "1";
  try { const s = localStorage.getItem(KEY); if (s !== null) initial = s === "1"; } catch (e) { /* armazenamento indisponível */ }
  applyHide(initial);
  if (hideBtn) hideBtn.addEventListener("click", () => {
    const on = !document.body.classList.contains("hidden-values");
    applyHide(on);
    try { localStorage.setItem(KEY, on ? "1" : "0"); } catch (e) { /* noop */ }
  });

  // Área de envio de arquivo
  const dz = $(".dropzone");
  if (dz) {
    const input = $("input[type=file]", dz);
    const name = $(".file-chosen span", dz);
    const set = () => {
      const f = input.files && input.files[0];
      dz.classList.toggle("has-file", !!f);
      if (f && name) name.textContent = f.name + " · " + (f.size / 1024 / 1024).toFixed(2).replace(".", ",") + " MB";
      const btn = $("#upload-btn");
      if (btn) btn.toggleAttribute("disabled", !f);
    };
    ["dragenter", "dragover"].forEach((ev) => dz.addEventListener(ev, (e) => { e.preventDefault(); dz.classList.add("is-drag"); }));
    ["dragleave", "drop"].forEach((ev) => dz.addEventListener(ev, () => dz.classList.remove("is-drag")));
    dz.addEventListener("drop", (e) => {
      e.preventDefault();
      if (e.dataTransfer.files.length) { input.files = e.dataTransfer.files; set(); }
    });
    input.addEventListener("change", set);
    set();
  }
  const upForm = $("#upload-form");
  const proc = $("#processing");
  if (upForm && proc) {
    upForm.addEventListener("submit", (e) => {
      const input = $("input[type=file]", upForm);
      const max = Number(upForm.dataset.maxMb || 10) * 1024 * 1024;
      if (input.files[0] && input.files[0].size > max) {
        e.preventDefault();
        const err = $("#upload-client-error");
        if (err) { err.hidden = false; err.querySelector("span").textContent = `O arquivo passa do limite de ${upForm.dataset.maxMb} MB.`; }
        return;
      }
      proc.classList.add("is-open");
      const steps = $$("li", proc);
      let i = 0;
      steps[0].classList.add("is-active");
      const tick = setInterval(() => {
        if (i >= steps.length - 1) { clearInterval(tick); return; }
        steps[i].classList.remove("is-active"); steps[i].classList.add("is-done");
        i++; steps[i].classList.add("is-active");
      }, 900);
    });
  }

  // Revisão: marcar linha ao excluir/incluir
  $$("[data-row-include]").forEach((cb) => {
    const tr = cb.closest("tr");
    const upd = () => tr.classList.toggle("is-excluded", !cb.checked);
    cb.addEventListener("change", upd); upd();
  });
  const allToggle = $("[data-include-all]");
  if (allToggle) allToggle.addEventListener("change", () => {
    $$("[data-row-include]").forEach((cb) => { cb.checked = allToggle.checked; cb.dispatchEvent(new Event("change")); });
  });

  // Filtros que enviam ao mudar
  $$("[data-autosubmit]").forEach((s) => s.addEventListener("change", () => s.form.submit()));

  // Gráficos
  const dataEl = $("#chart-data");
  if (dataEl && window.ZenithCharts) {
    const D = JSON.parse(dataEl.textContent);
    const C = window.ZenithCharts;
    const br = (iso) => iso.slice(8, 10) + "/" + iso.slice(5, 7) + "/" + iso.slice(0, 4);
    const shortDate = (iso) => iso.slice(8, 10) + "/" + iso.slice(5, 7);
    const MESES = ["jan", "fev", "mar", "abr", "mai", "jun", "jul", "ago", "set", "out", "nov", "dez"];
    const ym = (iso) => MESES[Number(iso.slice(5, 7)) - 1] + "/" + iso.slice(2, 4);
    $$("[data-chart]").forEach((host) => {
      const kind = host.dataset.chart;
      try {
        if (kind === "months-bars" && D.months) {
          C.bars(host, {
            labels: D.months.map((m) => m.label),
            series: [
              { name: "Entradas", color: "#3BDC9E", values: D.months.map((m) => m.income) },
              { name: "Saídas", color: "#FF6E7A", values: D.months.map((m) => m.expenses) },
            ],
            extra: (i) => `<div class="t-row" style="margin-top:.3rem;border-top:1px solid rgba(160,176,230,.15);padding-top:.3rem"><span>Resultado</span><b>${C.fmt.brl(D.months[i].result)}</b></div>`,
            aria: "Entradas e saídas por mês", height: Number(host.dataset.height) || 260,
          });
        } else if (kind === "months-result" && D.months) {
          C.bars(host, {
            labels: D.months.map((m) => m.label),
            series: [{ name: "Resultado do mês", color: "#6D6BFF", values: D.months.map((m) => m.result) }],
            noToggle: true, aria: "Resultado mensal",
          });
        } else if (kind === "months-lines" && D.months) {
          C.bars(host, {
            labels: D.months.map((m) => m.label),
            series: [{ name: host.dataset.field === "income" ? "Entradas" : "Saídas", color: host.dataset.field === "income" ? "#3BDC9E" : "#FF6E7A",
              values: D.months.map((m) => m[host.dataset.field]) }],
            noToggle: true,
          });
        } else if (kind === "series-line" && D.series) {
          const pts = D.series.points.map((p) => ({ y: p.value, label: shortDate(p.date), title: br(p.date) }));
          C.line(host, { points: pts, color: "#8B7CFF", height: Number(host.dataset.height) || 240, name: D.series.kind === "saldo_informado" ? "Saldo informado" : "Resultado acumulado", aria: "Evolução financeira" });
        } else if (kind === "cats-donut" && D.cats) {
          C.donut(host, { items: D.cats.map((c) => ({ label: c.label, value: c.value, color: c.color })), centerLabel: "em saídas", aria: "Saídas por categoria" });
        } else if (kind === "cats-hbars" && D.cats) {
          C.hbars(host, { items: D.cats });
        } else if (kind === "rec-hbars" && D.rec) {
          C.hbars(host, { items: D.rec });
        } else if (kind === "fv-donut" && D.fv) {
          C.donut(host, { items: [{ label: "Fixas (estimativa)", value: D.fv.fixed, color: "#6D6BFF" }, { label: "Variáveis", value: D.fv.variable, color: "#2ED3C0" }], centerLabel: "em saídas" });
        } else if (kind === "comp-bars" && D.comp) {
          C.compareBars(host, D.comp);
        } else if (kind === "indicator" && D[host.dataset.key]) {
          const s = D[host.dataset.key];
          const pts = s.points.map((p) => ({ y: p.value, label: ym(p.date), title: br(p.date) }));
          C.line(host, { points: pts, color: host.dataset.color || "#2ED3C0", name: s.name, isMoney: false, unit: s.unit, zero: false, height: 170 });
        }
      } catch (err) {
        host.innerHTML = '<p class="muted small">Não foi possível desenhar este gráfico.</p>';
      }
    });
  }
})();

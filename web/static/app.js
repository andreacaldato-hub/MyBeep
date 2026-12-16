"use strict";

/* ============================================================
 * MyBeep — frontend Vanilla JS (nessuna dipendenza oltre Tailwind CDN)
 * ============================================================ */

const CATEGORY_LABELS = {
  Slide_e_Appunti_Lezioni: "Slide e Appunti Lezioni",
  Esercitazioni: "Esercitazioni",
  Materiali_Extra_e_Dispense: "Materiali Extra e Dispense",
};
const CATEGORY_ICONS = {
  Slide_e_Appunti_Lezioni: "📊",
  Esercitazioni: "✏️",
  Materiali_Extra_e_Dispense: "📚",
};

const BOOK_CATEGORIES = {
  theory: {
    label: "Libro Teoria",
    hint: "Testi consigliati per la teoria",
    iconBg: "bg-indigo-50 text-indigo-600",
    button: "text-indigo-600 hover:bg-indigo-50",
  },
  practice: {
    label: "Libro Esercizi",
    hint: "Testi per esercizi e pratica",
    iconBg: "bg-emerald-50 text-emerald-600",
    button: "text-emerald-600 hover:bg-emerald-50",
  },
};

const EXAM_GRADES = [
  "18", "19", "20", "21", "22", "23", "24", "25", "26", "27", "28", "29", "30", "30L", "Idoneo",
];

const state = {
  courses: [],
  degrees: [],
  year: null,
  degree: null,
  examFilter: "all",
  query: "",
  selected: null,
  groupOpen: new Map(),
};

let dataRevision = null;
let revisionBusy = false;
let revisionTimer = null;
const REVISION_POLL_MS = 5000;

const DEVICE_VIEW_KEY = "mybeep-device-view-v1";
const REC_FILTERS_KEY = "mybeep-rec-filters-v1";

let deviceStateHydrated = false;
let activeRecordingsCourseKey = null;

function loadDeviceViewState() {
  try {
    const raw = localStorage.getItem(DEVICE_VIEW_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : null;
  } catch (err) {
    return null;
  }
}

function saveDeviceViewState() {
  if (!deviceStateHydrated) return;
  try {
    const payload = {
      selected: state.selected || null,
      degree: state.degree || null,
      year: state.year == null ? null : state.year,
      examFilter: state.examFilter || "all",
      recordingsModalCourse: activeRecordingsCourseKey || null,
    };
    localStorage.setItem(DEVICE_VIEW_KEY, JSON.stringify(payload));
  } catch (err) {
    /* localStorage non disponibile */
  }
}

function loadAllRecordingFilters() {
  try {
    const raw = localStorage.getItem(REC_FILTERS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch (err) {
    return {};
  }
}

function loadCourseRecordingFilters(courseKey) {
  if (!courseKey) return null;
  const all = loadAllRecordingFilters();
  const entry = all[courseKey];
  return entry && typeof entry === "object" ? entry : null;
}

function saveCourseRecordingFilters(courseKey, filters) {
  if (!courseKey) return;
  try {
    const all = loadAllRecordingFilters();
    const prev = all[courseKey] && typeof all[courseKey] === "object" ? all[courseKey] : {};
    all[courseKey] = {
      ...prev,
      ...(filters.source !== undefined ? { source: String(filters.source) } : {}),
      ...(filters.contesto !== undefined ? { contesto: String(filters.contesto ?? "") } : {}),
      ...(filters.aa !== undefined ? { aa: String(filters.aa ?? "") } : {}),
      ...(filters.tipologia !== undefined ? { tipologia: String(filters.tipologia ?? "") } : {}),
      ...(filters.profFilter !== undefined ? { profFilter: String(filters.profFilter ?? "") } : {}),
      ...(filters.sort !== undefined ? { sort: String(filters.sort || "date_desc") } : {}),
      ...(filters.wbSearch !== undefined ? { wbSearch: String(filters.wbSearch ?? "") } : {}),
      ...(filters.wbKind !== undefined ? { wbKind: String(filters.wbKind ?? "") } : {}),
      ...(filters.wbSort !== undefined ? { wbSort: String(filters.wbSort || "order_desc") } : {}),
    };
    localStorage.setItem(REC_FILTERS_KEY, JSON.stringify(all));
  } catch (err) {
    /* localStorage non disponibile */
  }
}

function clearCourseRecordingFilters(courseKey) {
  if (!courseKey) return;
  try {
    const all = loadAllRecordingFilters();
    delete all[courseKey];
    localStorage.setItem(REC_FILTERS_KEY, JSON.stringify(all));
  } catch (err) {
    /* ignore */
  }
}

const $ = (sel) => document.querySelector(sel);

function esc(value) {
  const div = document.createElement("div");
  div.textContent = value == null ? "" : String(value);
  return div.innerHTML;
}

function fmtSize(n) {
  if (n == null) return "";
  if (n < 1024) return n + " B";
  if (n < 1048576) return (n / 1024).toFixed(1) + " KB";
  if (n < 1073741824) return (n / 1048576).toFixed(1) + " MB";
  return (n / 1073741824).toFixed(2) + " GB";
}

function encPath(path) {
  return String(path || "").split("/").map(encodeURIComponent).join("/");
}

function typeBadge(type) {
  if (type === "a scelta") {
    return '<span class="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-amber-100 text-amber-700 border border-amber-200">A Scelta</span>';
  }
  return '<span class="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-sky-100 text-sky-700 border border-sky-200">Obbligatorio</span>';
}

function examGradeLabel(grade) {
  if (!grade) return "";
  return grade === "30L" ? "30L" : String(grade);
}

function examStatusBadge(course) {
  if (course.exam_status === "superato") {
    const grade = examGradeLabel(course.exam_grade);
    return `<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-700 border border-emerald-200 font-semibold">✓ Superato${grade ? ` · ${esc(grade)}` : ""}</span>`;
  }
  return '<span class="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-amber-50 text-amber-700 border border-amber-200 font-semibold">In corso</span>';
}

function computeExamStats(pool) {
  const passed = pool.filter((c) => c.exam_status === "superato");
  const inProgress = pool.length - passed.length;
  let weightedSum = 0;
  let weightTotal = 0;
  let plainSum = 0;
  let numericCount = 0;
  for (const c of passed) {
    const raw = c.exam_grade;
    if (!raw || raw === "Idoneo") continue;
    const val = raw === "30L" ? 30 : Number(raw);
    if (!Number.isFinite(val)) continue;
    plainSum += val;
    numericCount += 1;
    const cfu = Number(c.cfu);
    if (Number.isFinite(cfu) && cfu > 0) {
      weightedSum += val * cfu;
      weightTotal += cfu;
    }
  }
  const avg = numericCount
    ? (weightTotal > 0 ? weightedSum / weightTotal : plainSum / numericCount)
    : null;
  return { total: pool.length, passed: passed.length, inProgress, avg, weighted: weightTotal > 0 };
}

function fileIcon(name) {
  const ext = (name.split(".").pop() || "").toLowerCase();
  if (ext === "pdf") return "📄";
  if (ext === "zip" || ext === "7z" || ext === "rar") return "🗜️";
  if (["ppt", "pptx"].includes(ext)) return "📽️";
  if (["doc", "docx"].includes(ext)) return "📝";
  if (["xls", "xlsx", "csv"].includes(ext)) return "📈";
  return "📎";
}

async function api(url, opts) {
  const res = await fetch(url, opts);
  if (!res.ok) {
    let message = res.statusText;
    try {
      const body = await res.json();
      if (body.detail) message = body.detail;
    } catch (err) {
      /* risposta non JSON */
    }
    const err = new Error(message);
    err.status = res.status;
    throw err;
  }
  return res.json();
}

/* ---------------- Icone SVG ---------------- */

const SVG_PATHS = {
  pencil: '<path d="M12 20h9"/><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z"/>',
  eye: '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/>',
  trash: '<polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/><path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><line x1="10" y1="11" x2="10" y2="17"/><line x1="14" y1="11" x2="14" y2="17"/>',
  plus: '<line x1="12" y1="5" x2="12" y2="19"/><line x1="5" y1="12" x2="19" y2="12"/>',
  folder: '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2Z"/>',
  "folder-plus": '<path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2Z"/><line x1="12" y1="11" x2="12" y2="17"/><line x1="9" y1="14" x2="15" y2="14"/>',
  chevron: '<polyline points="9 18 15 12 9 6"/>',
  "chevron-down": '<polyline points="6 9 12 15 18 9"/>',
  move: '<polyline points="5 9 2 12 5 15"/><polyline points="9 5 12 2 15 5"/><polyline points="15 19 12 22 9 19"/><polyline points="19 9 22 12 19 15"/><line x1="2" y1="12" x2="22" y2="12"/><line x1="12" y1="2" x2="12" y2="22"/>',
  book: '<path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2Z"/>',
  check: '<polyline points="20 6 9 17 4 12"/>',
  x: '<line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>',
  refresh: '<path d="M21 12a9 9 0 1 1-3-6.7"/><polyline points="21 3 21 9 15 9"/>',
  alert: '<path d="M10.29 3.86 1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0Z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/>',
  search: '<circle cx="11" cy="11" r="8"/><line x1="21" y1="21" x2="16.65" y2="16.65"/>',
  cloud: '<path d="M17.5 19H9a7 7 0 1 1 6.71-9h1.79a4.5 4.5 0 1 1 0 9Z"/>',
  key: '<circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6"/><path d="m15.5 7.5 3 3L22 7l-3-3"/>',
  video: '<polygon points="23 7 16 12 23 17 23 7"/><rect x="1" y="5" width="15" height="14" rx="2" ry="2"/>',
  "external-link": '<path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/><polyline points="15 3 21 3 21 9"/><line x1="10" y1="14" x2="21" y2="3"/>',
  archive: '<rect x="2" y="4" width="20" height="5" rx="2"/><path d="M4 9v9a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9"/><path d="M10 13h4"/>',
  grip: '<circle cx="9" cy="6" r="1.2" fill="currentColor" stroke="none"/><circle cx="15" cy="6" r="1.2" fill="currentColor" stroke="none"/><circle cx="9" cy="12" r="1.2" fill="currentColor" stroke="none"/><circle cx="15" cy="12" r="1.2" fill="currentColor" stroke="none"/><circle cx="9" cy="18" r="1.2" fill="currentColor" stroke="none"/><circle cx="15" cy="18" r="1.2" fill="currentColor" stroke="none"/>',
};

function svgIcon(name, cls = "w-4 h-4") {
  const path = SVG_PATHS[name];
  if (!path) return "";
  return `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${path}</svg>`;
}

/* ---------------- Selettori personalizzati ---------------- */

let openCustomSelect = null;

function enhanceSelect(select) {
  if (!select || select.dataset.customSelect === "1") {
    return select ? select._customSelect : null;
  }
  select.dataset.customSelect = "1";
  select.classList.add("custom-select-native");
  select.setAttribute("tabindex", "-1");

  const wrap = document.createElement("div");
  wrap.className = "custom-select relative w-full";
  select.parentNode.insertBefore(wrap, select);
  wrap.appendChild(select);

  const btn = document.createElement("button");
  btn.type = "button";
  btn.id = `${select.id || "select"}-custom-btn`;
  if (select.id) {
    const label = document.querySelector(`label[for="${select.id}"]`);
    if (label) label.setAttribute("for", btn.id);
  }
  const spacing = Array.from(select.classList)
    .filter((c) => /^m[trblxy]?-/.test(c))
    .join(" ");
  btn.className =
    `custom-select-btn w-full flex items-center justify-between gap-2 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-left transition focus:outline-none focus:ring-2 focus:ring-indigo-500 ${spacing}`.trim();
  btn.setAttribute("aria-haspopup", "listbox");
  btn.setAttribute("aria-expanded", "false");
  btn.innerHTML = `<span class="custom-select-label truncate"></span><span class="custom-select-chev shrink-0 text-slate-400">${svgIcon("chevron-down", "w-4 h-4")}</span>`;
  wrap.appendChild(btn);

  const panel = document.createElement("div");
  panel.className =
    "custom-select-panel hidden rounded-xl border border-slate-200 bg-white shadow-xl p-1.5 overflow-y-auto";
  panel.setAttribute("role", "listbox");
  document.body.appendChild(panel);

  let open = false;

  function positionPanel() {
    const r = btn.getBoundingClientRect();
    const margin = 6;
    const below = window.innerHeight - r.bottom - margin - 8;
    const above = r.top - margin - 8;
    let maxH = Math.min(288, Math.max(96, below));
    let top = r.bottom + margin;
    if (below < 160 && above > below) {
      maxH = Math.min(288, Math.max(96, above));
      top = Math.max(8, r.top - margin - Math.min(maxH, panel.scrollHeight || maxH));
    }
    panel.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - r.width - 8))}px`;
    panel.style.width = `${r.width}px`;
    panel.style.top = `${top}px`;
    panel.style.maxHeight = `${maxH}px`;
  }

  function refresh() {
    const selected = select.options[select.selectedIndex];
    const label = btn.querySelector(".custom-select-label");
    label.textContent = selected ? selected.textContent.trim() : "";
    btn.classList.toggle("text-slate-400", !selected);
    panel.innerHTML = Array.from(select.options)
      .map((opt, idx) => {
        const isSel = idx === select.selectedIndex;
        return `<button type="button" role="option" data-idx="${idx}" aria-selected="${isSel}" class="custom-select-option w-full flex items-center justify-between gap-2 rounded-lg px-3 py-2 text-sm text-left transition ${
          isSel
            ? "bg-indigo-50 text-indigo-700 font-semibold"
            : "text-slate-700 hover:bg-indigo-50"
        }">
          <span class="truncate">${esc(opt.textContent)}</span>
          ${isSel ? `<span class="shrink-0 text-indigo-500">${svgIcon("check", "w-4 h-4")}</span>` : ""}
        </button>`;
      })
      .join("");
    panel.querySelectorAll(".custom-select-option").forEach((el) => {
      el.onclick = () => choose(Number(el.dataset.idx));
    });
    if (open) positionPanel();
  }

  function openPanel() {
    if (open) return;
    if (openCustomSelect && openCustomSelect !== api) openCustomSelect.close();
    openCustomSelect = api;
    open = true;
    panel.classList.remove("hidden");
    btn.setAttribute("aria-expanded", "true");
    refresh();
    positionPanel();
    const selectedEl =
      panel.querySelector('[aria-selected="true"]') ||
      panel.querySelector(".custom-select-option");
    if (selectedEl) selectedEl.focus({ preventScroll: true });
  }

  function closePanel() {
    if (!open) return;
    open = false;
    panel.classList.add("hidden");
    btn.setAttribute("aria-expanded", "false");
    if (openCustomSelect === api) openCustomSelect = null;
  }

  function choose(idx) {
    const opt = select.options[idx];
    if (!opt) return;
    closePanel();
    select.value = opt.value;
    select.dispatchEvent(new Event("change", { bubbles: true }));
    refresh();
    btn.focus({ preventScroll: true });
  }

  function destroy() {
    closePanel();
    observer.disconnect();
    document.removeEventListener("click", onDocClick);
    window.removeEventListener("resize", onResize);
    window.removeEventListener("scroll", onScroll, true);
    panel.remove();
    delete select._customSelect;
    delete select.dataset.customSelect;
  }

  btn.onclick = (ev) => {
    ev.preventDefault();
    ev.stopPropagation();
    if (open) closePanel();
    else openPanel();
  };

  btn.onkeydown = (ev) => {
    if (["ArrowDown", "ArrowUp", "Enter", " "].includes(ev.key)) {
      ev.preventDefault();
      openPanel();
    }
  };

  panel.onkeydown = (ev) => {
    const items = Array.from(panel.querySelectorAll(".custom-select-option"));
    const i = items.indexOf(document.activeElement);
    if (ev.key === "ArrowDown") {
      ev.preventDefault();
      ev.stopPropagation();
      items[Math.min(items.length - 1, i + 1)]?.focus();
    } else if (ev.key === "ArrowUp") {
      ev.preventDefault();
      ev.stopPropagation();
      items[Math.max(0, i - 1)]?.focus();
    } else if (ev.key === "Home") {
      ev.preventDefault();
      ev.stopPropagation();
      items[0]?.focus();
    } else if (ev.key === "End") {
      ev.preventDefault();
      ev.stopPropagation();
      items[items.length - 1]?.focus();
    } else if (ev.key === "Escape") {
      ev.preventDefault();
      ev.stopPropagation();
      closePanel();
      btn.focus();
    } else if (ev.key === "Tab") {
      closePanel();
    }
  };

  panel.onclick = (ev) => ev.stopPropagation();

  function onDocClick(ev) {
    if (!open) return;
    if (wrap.contains(ev.target) || panel.contains(ev.target)) return;
    closePanel();
  }

  function onResize() {
    if (open) positionPanel();
  }

  function onScroll(ev) {
    if (open && !panel.contains(ev.target)) closePanel();
  }

  document.addEventListener("click", onDocClick);
  window.addEventListener("resize", onResize);
  window.addEventListener("scroll", onScroll, true);

  const observer = new MutationObserver(() => refresh());
  observer.observe(select, {
    childList: true,
    subtree: true,
    characterData: true,
  });

  const api = { refresh, close: closePanel, open: openPanel, destroy };
  select._customSelect = api;
  refresh();
  return api;
}

/* ---------------- Notifiche e modal ---------------- */

function toast(message, type = "success") {
  const container = $("#toasts");
  if (!container) return;
  const palette =
    type === "error"
      ? "border-rose-200 text-rose-700"
      : "border-emerald-200 text-slate-700";
  const badge =
    type === "error"
      ? "bg-rose-50 text-rose-600"
      : "bg-emerald-50 text-emerald-600";
  const box = document.createElement("div");
  box.className = `toast pointer-events-auto flex items-start gap-2.5 rounded-xl border ${palette} bg-white shadow-lg px-4 py-3 text-sm max-w-sm`;
  box.innerHTML = `<span class="shrink-0 w-6 h-6 rounded-full ${badge} flex items-center justify-center">${svgIcon(type === "error" ? "x" : "check", "w-3.5 h-3.5")}</span><span class="leading-snug pt-0.5">${esc(message)}</span>`;
  container.appendChild(box);
  setTimeout(() => {
    box.classList.add("hide");
    setTimeout(() => box.remove(), 300);
  }, 3600);
}

let dialogResolver = null;

function openModal(html, { wide = false } = {}) {
  const box = $("#modal-box");
  box.querySelectorAll("select").forEach((sel) => sel._customSelect?.destroy());
  box.classList.toggle("max-w-4xl", !!wide);
  box.classList.toggle("max-w-lg", !wide);
  box.innerHTML = html;
  $("#modal-overlay").classList.remove("hidden");
}

function closeModal() {
  syncModalOpen = false;
  gdriveModalOpen = false;
  if (activeRecordingsCourseKey) {
    activeRecordingsCourseKey = null;
    saveDeviceViewState();
  }
  stopSyncPolling();
  stopGdrivePolling();
  stopZipPolling();
  const box = $("#modal-box");
  box.querySelectorAll("select").forEach((sel) => sel._customSelect?.destroy());
  box.classList.remove("max-w-4xl");
  box.classList.add("max-w-lg");
  $("#modal-overlay").classList.add("hidden");
  box.innerHTML = "";
}

function openDialog(html) {
  $("#dialog-box").innerHTML = html;
  $("#dialog-overlay").classList.remove("hidden");
}

function closeDialog(result) {
  $("#dialog-overlay").classList.add("hidden");
  $("#dialog-box").innerHTML = "";
  if (dialogResolver) {
    const resolve = dialogResolver;
    dialogResolver = null;
    resolve(result);
  }
}

function promptModal({ title, message = "", value = "", placeholder = "", confirmLabel = "Salva", iconName = "pencil" }) {
  return new Promise((resolve) => {
    openDialog(`
      <div class="flex items-start gap-3">
        <span class="shrink-0 w-10 h-10 rounded-xl bg-indigo-50 text-indigo-600 flex items-center justify-center">${svgIcon(iconName, "w-5 h-5")}</span>
        <div class="min-w-0 flex-1">
          <h3 class="text-lg font-bold text-slate-800">${esc(title)}</h3>
          ${message ? `<p class="text-sm text-slate-500 mt-0.5 leading-relaxed break-words">${esc(message)}</p>` : ""}
        </div>
      </div>
      <input id="prompt-input" class="mt-4 w-full rounded-xl border border-slate-300 px-3.5 py-2.5 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:border-indigo-400" placeholder="${esc(placeholder)}" value="${esc(value)}">
      <div class="flex justify-end gap-2 pt-5">
        <button id="prompt-cancel" class="text-sm px-4 py-2 rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-50">Annulla</button>
        <button id="prompt-ok" class="text-sm px-4 py-2 rounded-xl bg-indigo-600 text-white font-semibold hover:bg-indigo-700">${esc(confirmLabel)}</button>
      </div>`);
    dialogResolver = resolve;
    const input = $("#prompt-input");
    const submit = () => {
      const val = input.value.trim();
      if (!val) {
        input.focus();
        input.classList.add("ring-2", "ring-rose-300", "border-rose-300");
        return;
      }
      closeDialog(val);
    };
    input.addEventListener("input", () => input.classList.remove("ring-2", "ring-rose-300", "border-rose-300"));
    input.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter") {
        ev.preventDefault();
        submit();
      }
    });
    $("#prompt-cancel").onclick = () => closeDialog(null);
    $("#prompt-ok").onclick = submit;
    $("#dialog-overlay").onclick = (ev) => {
      if (ev.target === $("#dialog-overlay")) closeDialog(null);
    };
    setTimeout(() => {
      input.focus();
      input.select();
    }, 0);
  });
}

function confirmModal({ title, message = "", confirmLabel = "Elimina", iconName = "trash", danger = true }) {
  return new Promise((resolve) => {
    openDialog(`
      <div class="flex items-start gap-3">
        <span class="shrink-0 w-10 h-10 rounded-xl ${danger ? "bg-rose-50 text-rose-600" : "bg-indigo-50 text-indigo-600"} flex items-center justify-center">${svgIcon(iconName, "w-5 h-5")}</span>
        <div class="min-w-0 flex-1">
          <h3 class="text-lg font-bold text-slate-800">${esc(title)}</h3>
          ${message ? `<p class="text-sm text-slate-500 mt-1 leading-relaxed break-words">${esc(message)}</p>` : ""}
        </div>
      </div>
      <div class="flex justify-end gap-2 pt-6">
        <button id="confirm-cancel" class="text-sm px-4 py-2 rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-50">Annulla</button>
        <button id="confirm-ok" class="text-sm px-4 py-2 rounded-xl text-white font-semibold ${danger ? "bg-rose-600 hover:bg-rose-700" : "bg-indigo-600 hover:bg-indigo-700"}">${esc(confirmLabel)}</button>
      </div>`);
    dialogResolver = resolve;
    $("#confirm-cancel").onclick = () => closeDialog(false);
    $("#confirm-ok").onclick = () => closeDialog(true);
    $("#dialog-overlay").onclick = (ev) => {
      if (ev.target === $("#dialog-overlay")) closeDialog(false);
    };
    setTimeout(() => $("#confirm-ok").focus(), 0);
  });
}

/* ---------------- Filtri ---------------- */

function matchesQuery(course) {
  if (!state.query) return true;
  const q = state.query.toLowerCase();
  const fileNames = Object.values(course.files || {})
    .flat()
    .map((f) => f.name)
    .join(" ");
  const bookText = Object.values(course.books || {})
    .flat()
    .map((b) => [b?.title, b?.author, b?.file_name].filter(Boolean).join(" "))
    .join(" ");
  return (
    course.title + " " + (course.teacher || "") + " " + (course.notes || "") + " " + fileNames + " " + bookText
  )
    .toLowerCase()
    .includes(q);
}

function filteredBase() {
  return state.courses.filter(
    (c) =>
      (!state.year || c.year_index === state.year) &&
      (!state.degree || c.degree === state.degree) &&
      matchesQuery(c)
  );
}

function filtered() {
  const base = filteredBase();
  if (state.examFilter === "superato") {
    return base.filter((c) => c.exam_status === "superato");
  }
  if (state.examFilter === "in_corso") {
    return base.filter((c) => c.exam_status !== "superato");
  }
  return base;
}

/* ---------------- Sidebar ---------------- */

function renderSidebar() {
  const el = $("#year-filters");
  const pool = state.courses.filter(
    (c) => !state.degree || c.degree === state.degree
  );
  const years = [...new Set(pool.map((c) => c.year_index))].sort();
  let html =
    `<button data-year="null" class="year-chip ${state.year == null ? "active" : ""} w-full text-left text-sm font-semibold px-3 py-2 rounded-lg hover:bg-indigo-50">
       Tutti gli anni (${pool.length})
     </button>`;
  for (const y of years) {
    const courses = pool.filter((c) => c.year_index === y);
    const nScelta = courses.filter((c) => c.type === "a scelta").length;
    html += `<button data-year="${y}" class="year-chip ${state.year === y ? "active" : ""} w-full text-left text-sm font-semibold px-3 py-2 rounded-lg hover:bg-indigo-50">
       ${y}° Anno (${courses.length})
       ${nScelta ? `<span class="ml-1 text-[10px] font-normal rounded-full bg-amber-100 text-amber-700 px-1.5 py-0.5">${nScelta} a scelta</span>` : ""}
     </button>`;
  }
  el.innerHTML = html;
  el.querySelectorAll(".year-chip").forEach((btn) => {
    btn.onclick = () => {
      state.year = btn.dataset.year === "null" ? null : parseInt(btn.dataset.year, 10);
      state.selected = null;
      history.replaceState(null, "", location.pathname);
      renderSidebar();
      render();
    };
  });
}

function renderDegreeSelect() {
  const sel = $("#degree-select");
  sel.innerHTML =
    `<option value="">Tutti i percorsi di studi</option>` +
    state.degrees
      .map(
        (d) =>
          `<option value="${esc(d.name)}" ${state.degree === d.name ? "selected" : ""}>${esc(d.name)}</option>`
      )
      .join("");
  sel.onchange = () => {
    state.degree = sel.value || null;
    state.selected = null;
    renderSidebar();
    render();
  };
}

/* ---------------- Griglia corsi ---------------- */

function courseCard(course) {
  const isPassed = course.exam_status === "superato";
  return `<button data-course="${course.year_folder}/${course.folder_name}"
            class="course-card text-left bg-white rounded-xl border ${isPassed ? "border-emerald-200" : "border-slate-200"} p-5 hover:shadow-md transition w-full group">
    <div class="flex items-start justify-between gap-2">
      ${typeBadge(course.type)}
      <span class="text-xs text-slate-400">${course.file_count} file</span>
    </div>
    <div class="mt-3 font-semibold text-slate-800 group-hover:text-indigo-700 leading-snug">${esc(course.title)}</div>
    <div class="mt-1 text-sm text-slate-500">${esc(course.teacher || "Docente n/d")}${course.custom ? ' · <span class="text-indigo-500">custom</span>' : ""}</div>
    <div class="mt-1 text-xs text-slate-400">${esc(course.degree)}</div>
    <div class="mt-3 flex flex-wrap gap-1.5 text-[11px]">
      ${examStatusBadge(course)}
      <span class="px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 border border-slate-200">
        A.A. ${esc(course.academic_year || "n/d")}
      </span>
      ${course.demo ? '<span class="px-2 py-0.5 rounded-full bg-orange-50 text-orange-600 border border-orange-200">demo</span>' : ""}
    </div>
  </button>`;
}

function examFilterBarHtml(stats) {
  const pills = [
    { key: "all", label: `Tutti (${stats.total})` },
    { key: "in_corso", label: `In corso (${stats.inProgress})` },
    { key: "superato", label: `Superati (${stats.passed})` },
  ];
  const avgBadge =
    stats.avg !== null
      ? `<span class="inline-flex items-center gap-1 rounded-full border border-emerald-200 bg-emerald-50 px-2.5 py-1 text-xs font-semibold text-emerald-700" title="${stats.weighted ? "Media ponderata sui CFU" : "Media aritmetica"}">Media: ${stats.avg.toFixed(2)}</span>`
      : "";
  return `<div class="mb-6 flex flex-wrap items-center justify-between gap-3">
    <div class="flex flex-wrap items-center gap-2.5">
      <h2 class="text-2xl font-bold text-slate-800">I miei corsi</h2>
      ${avgBadge}
    </div>
    <div class="flex flex-wrap items-center gap-1.5">
      ${pills
        .map(
          (p) => `<button type="button" data-exam-filter="${p.key}" class="exam-filter-btn rounded-full px-3 py-1 text-xs font-semibold border transition ${
            state.examFilter === p.key
              ? "bg-indigo-600 text-white border-indigo-600"
              : "bg-white text-slate-600 border-slate-200 hover:bg-indigo-50 hover:text-indigo-700"
          }">${p.label}</button>`
        )
        .join("")}
    </div>
  </div>`;
}

function renderGrid() {
  const base = filteredBase();
  const stats = computeExamStats(base);
  const list = filtered();
  const content = $("#content");
  if (!list.length) {
    content.innerHTML = `${base.length ? examFilterBarHtml(stats) : ""}
      <div class="text-center py-24 text-slate-500">
        <div class="text-5xl mb-4">🔍</div>
        <p class="text-lg font-medium">Nessun corso trovato</p>
        <p class="text-sm mt-1">${base.length ? "Nessun esame corrisponde al filtro selezionato." : "Prova a cambiare percorso di studi, anno o termine di ricerca."}</p>
        ${base.length ? `<button id="reset-exam-filter" class="mt-4 text-sm font-medium text-indigo-600 hover:underline">Mostra tutti gli esami</button>` : `<button id="empty-add" class="mt-4 text-sm font-medium text-indigo-600 hover:underline">➕ Aggiungi un corso</button>`}
      </div>`;
    content.querySelectorAll(".exam-filter-btn").forEach((btn) => {
      btn.onclick = () => {
        state.examFilter = btn.dataset.examFilter;
        renderGrid();
      };
    });
    const resetBtn = content.querySelector("#reset-exam-filter");
    if (resetBtn) {
      resetBtn.onclick = () => {
        state.examFilter = "all";
        renderGrid();
      };
    }
    const emptyAdd = content.querySelector("#empty-add");
    if (emptyAdd) emptyAdd.onclick = () => openCourseModal(null);
    return;
  }
  const byYear = {};
  for (const c of list) (byYear[c.year_index] ||= []).push(c);
  let html = examFilterBarHtml(stats);
  for (const y of Object.keys(byYear).sort()) {
    html += `<div class="mt-2 mb-3 flex flex-wrap items-center justify-between gap-2">
        <h3 class="text-lg font-semibold text-slate-600">${y}° Anno</h3>
        <button type="button" data-zip-year="${y}" class="zip-year-btn inline-flex items-center gap-1.5 rounded-xl border border-indigo-200 bg-indigo-50 px-3 py-1.5 text-xs font-semibold text-indigo-700 hover:bg-indigo-100 transition" title="Crea ZIP del ${y}° Anno per Notewise">
          ${svgIcon("archive", "w-3.5 h-3.5")}
          <span>Crea ZIP</span>
        </button>
      </div>
      <div class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4 mb-8">`;
    for (const c of byYear[y]) html += courseCard(c);
    html += `</div>`;
  }
  content.innerHTML = html;
  if (!state.query) {
    content.querySelectorAll(".course-card").forEach((card, idx) => {
      if (idx < 12) {
        card.style.setProperty("--card-i", String(idx));
        card.classList.add("card-stagger");
      }
    });
  }
  content.querySelectorAll(".exam-filter-btn").forEach((btn) => {
    btn.onclick = () => {
      state.examFilter = btn.dataset.examFilter;
      renderGrid();
    };
  });
  content.querySelectorAll(".zip-year-btn").forEach((btn) => {
    btn.onclick = () => {
      openZipExportModal({
        scope: "year",
        yearIndex: parseInt(btn.dataset.zipYear, 10),
        degree: state.degree || null,
      });
    };
  });
  content.querySelectorAll("[data-course]").forEach((el) => {
    el.onclick = () => selectCourse(el.dataset.course);
  });
}

/* ---------------- Esportazione ZIP per Notewise ---------------- */

let zipPollTimer = null;

function stopZipPolling() {
  if (zipPollTimer) {
    clearTimeout(zipPollTimer);
    zipPollTimer = null;
  }
}

function triggerFileDownload(url, filename) {
  const link = document.createElement("a");
  link.href = url;
  if (filename) link.download = filename;
  link.rel = "noopener";
  link.style.display = "none";
  document.body.appendChild(link);
  link.click();
  setTimeout(() => link.remove(), 1000);
}

async function openZipExportModal({ scope, yearIndex = null, degree = null, yearFolder = null, folderName = null, title = null }) {
  stopZipPolling();
  const fallbackTitle = title || (scope === "year" ? `${yearIndex}° Anno${degree ? ` — ${degree}` : ""}` : "Corso");

  openModal(`
    <div class="flex items-start gap-3">
      <span class="shrink-0 w-10 h-10 rounded-xl bg-indigo-50 text-indigo-600 flex items-center justify-center">${svgIcon("archive", "w-5 h-5")}</span>
      <div class="min-w-0 flex-1">
        <h3 class="text-lg font-bold text-slate-800">Crea ZIP per Notewise</h3>
        <p class="text-xs text-slate-500 mt-0.5 truncate">${esc(fallbackTitle)}</p>
      </div>
    </div>
    <div class="mt-5 py-6 text-center text-sm text-slate-500">Calcolo dei file disponibili…</div>
    <div class="flex justify-end gap-2 pt-4">
      <button id="zip-cancel" type="button" class="text-sm px-4 py-2 rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-50">Chiudi</button>
    </div>`);

  $("#modal-overlay").onclick = (ev) => {
    if (ev.target === $("#modal-overlay")) closeModal();
  };
  $("#zip-cancel").onclick = closeModal;

  const params = new URLSearchParams({ scope });
  if (scope === "year") {
    params.set("year_index", String(yearIndex));
    if (degree) params.set("degree", degree);
  } else {
    params.set("year_folder", yearFolder);
    params.set("folder_name", folderName);
  }

  let preview;
  try {
    preview = await api(`/api/export/zip/preview?${params.toString()}`);
  } catch (err) {
    toast(err.message, "error");
    closeModal();
    return;
  }

  let notewiseOnly = true;
  let includeBooks = true;
  const hasBooks = preview.book_all_files > 0;

  function currentSelectionStats() {
    const regFiles = notewiseOnly ? preview.regular_notewise_files : preview.regular_all_files;
    const regBytes = notewiseOnly ? preview.regular_notewise_bytes : preview.regular_all_bytes;
    const bookFiles = includeBooks
      ? (notewiseOnly ? preview.book_notewise_files : preview.book_all_files)
      : 0;
    const bookBytes = includeBooks
      ? (notewiseOnly ? preview.book_notewise_bytes : preview.book_all_bytes)
      : 0;
    return {
      files: regFiles + bookFiles,
      bytes: regBytes + bookBytes,
      bookCount: notewiseOnly ? preview.book_notewise_files : preview.book_all_files,
    };
  }

  function renderConfigure() {
    const stats = currentSelectionStats();
    const courseHint =
      scope === "year"
        ? ` · ${preview.course_count} ${preview.course_count === 1 ? "corso" : "corsi"}`
        : "";

    openModal(`
      <div class="flex items-start gap-3">
        <span class="shrink-0 w-10 h-10 rounded-xl bg-indigo-50 text-indigo-600 flex items-center justify-center">${svgIcon("archive", "w-5 h-5")}</span>
        <div class="min-w-0 flex-1">
          <h3 class="text-lg font-bold text-slate-800">Crea ZIP per Notewise</h3>
          <p class="text-xs text-slate-500 mt-0.5 truncate">${esc(preview.label)}${courseHint}</p>
        </div>
      </div>

      <div id="zip-summary" class="mt-4 rounded-xl border border-indigo-200 bg-indigo-50/60 px-4 py-3 flex items-center justify-between gap-3">
        <div class="min-w-0">
          <div class="text-xs font-semibold uppercase tracking-wide text-indigo-600">Contenuto archivio</div>
          <div id="zip-summary-text" class="text-sm font-bold text-slate-800 mt-0.5">${stats.files} file · ${fmtSize(stats.bytes)}</div>
        </div>
        <span class="shrink-0 rounded-lg bg-white/80 border border-indigo-200 px-2.5 py-1 text-xs font-mono text-indigo-700 truncate max-w-[180px]" title="${esc(preview.filename)}">${esc(preview.filename)}</span>
      </div>

      <div class="mt-4 space-y-2.5 text-sm">
        <label class="flex items-start gap-2.5 rounded-xl border border-slate-200 p-3 cursor-pointer hover:bg-slate-50 transition">
          <input id="zip-opt-notewise" type="checkbox" class="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-600" ${notewiseOnly ? "checked" : ""}>
          <span class="min-w-0">
            <span class="block font-semibold text-slate-700">Solo formati compatibili con Notewise</span>
            <span class="block text-xs text-slate-500 mt-0.5">Include PDF, slide (PPT/PPTX), documenti (DOC/DOCX) e immagini, escludendo codice e file non supportati.</span>
          </span>
        </label>
        ${
          hasBooks
            ? `<label class="flex items-start gap-2.5 rounded-xl border border-slate-200 p-3 cursor-pointer hover:bg-slate-50 transition">
                <input id="zip-opt-books" type="checkbox" class="mt-0.5 h-4 w-4 rounded border-slate-300 text-indigo-600" ${includeBooks ? "checked" : ""}>
                <span class="min-w-0">
                  <span class="block font-semibold text-slate-700">Includi libri (<span id="zip-book-count">${stats.bookCount}</span> file in Libri/)</span>
                  <span class="block text-xs text-slate-500 mt-0.5">Aggiunge anche i PDF caricati in Teoria ed Esercizi.</span>
                </span>
              </label>`
            : ""
        }
      </div>

      <p class="mt-3 text-xs text-slate-500 leading-relaxed">
        L'archivio mantiene tutte le cartelle (sezioni e sottocartelle) così da poterlo importare direttamente su Notewise.
      </p>

      <div class="flex justify-end gap-2 pt-5">
        <button id="zip-cancel" type="button" class="text-sm px-4 py-2 rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-50">Annulla</button>
        <button id="zip-start" type="button" ${stats.files === 0 ? "disabled" : ""} class="inline-flex items-center gap-1.5 text-sm px-4 py-2 rounded-xl bg-indigo-600 text-white font-semibold hover:bg-indigo-700 disabled:opacity-40 disabled:cursor-not-allowed transition">
          ${svgIcon("archive", "w-4 h-4")} Crea e scarica ZIP
        </button>
      </div>`);

    $("#modal-overlay").onclick = (ev) => {
      if (ev.target === $("#modal-overlay")) closeModal();
    };
    $("#zip-cancel").onclick = closeModal;

    const updateSummary = () => {
      const s = currentSelectionStats();
      const summaryText = $("#zip-summary-text");
      if (summaryText) summaryText.textContent = `${s.files} file · ${fmtSize(s.bytes)}`;
      const bookCountEl = $("#zip-book-count");
      if (bookCountEl) bookCountEl.textContent = String(s.bookCount);
      const startBtn = $("#zip-start");
      if (startBtn) startBtn.disabled = s.files === 0;
    };

    const nwCheck = $("#zip-opt-notewise");
    if (nwCheck) {
      nwCheck.onchange = () => {
        notewiseOnly = nwCheck.checked;
        updateSummary();
      };
    }
    const booksCheck = $("#zip-opt-books");
    if (booksCheck) {
      booksCheck.onchange = () => {
        includeBooks = booksCheck.checked;
        updateSummary();
      };
    }
    $("#zip-start").onclick = () => void startBuild();
  }

  function renderProgress(job) {
    const pct = Math.max(0, Math.min(100, Number(job.percent || 0)));
    openModal(`
      <div class="flex items-start gap-3">
        <span class="shrink-0 w-10 h-10 rounded-xl bg-indigo-50 text-indigo-600 flex items-center justify-center">${svgIcon("archive", "w-5 h-5")}</span>
        <div class="min-w-0 flex-1">
          <h3 class="text-lg font-bold text-slate-800">Creazione ZIP in corso…</h3>
          <p class="text-xs text-slate-500 mt-0.5 truncate">${esc(job.label || preview.label)}</p>
        </div>
      </div>
      <div class="mt-5 space-y-2">
        <div class="flex items-center justify-between text-xs font-semibold text-slate-600">
          <span id="zip-prog-files">${job.done_files || 0} / ${job.total_files || 0} file</span>
          <span id="zip-prog-pct" class="tabular-nums text-indigo-600">${pct}%</span>
        </div>
        <div class="h-2.5 rounded-full bg-slate-200 overflow-hidden">
          <div id="zip-prog-bar" class="h-full rounded-full bg-indigo-600 transition-all duration-200" style="width:${pct}%"></div>
        </div>
        <p id="zip-prog-current" class="text-xs text-slate-400 truncate">${esc(job.current || "Preparazione archivio…")}</p>
      </div>
      <div class="flex justify-end gap-2 pt-5">
        <button id="zip-close-bg" type="button" class="text-sm px-4 py-2 rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-50">Chiudi</button>
      </div>`);
    $("#modal-overlay").onclick = (ev) => {
      if (ev.target === $("#modal-overlay")) closeModal();
    };
    $("#zip-close-bg").onclick = closeModal;
  }

  function renderDone(job) {
    const downloadUrl = job.download_url;
    openModal(`
      <div class="flex items-start gap-3">
        <span class="shrink-0 w-10 h-10 rounded-xl bg-emerald-50 text-emerald-600 flex items-center justify-center">${svgIcon("check", "w-5 h-5")}</span>
        <div class="min-w-0 flex-1">
          <h3 class="text-lg font-bold text-slate-800">ZIP pronto per Notewise</h3>
          <p class="text-xs text-slate-500 mt-0.5 truncate">${esc(job.label || preview.label)}</p>
        </div>
      </div>
      <div class="mt-4 rounded-xl border border-emerald-200 bg-emerald-50/70 px-4 py-3 space-y-1">
        <div class="text-sm font-semibold text-slate-800 break-all">${esc(job.filename)}</div>
        <div class="text-xs text-emerald-700 font-medium">${job.total_files} file · ${fmtSize(job.zip_size)}</div>
      </div>
      <p class="mt-3 text-xs text-slate-500 leading-relaxed">
        Il download è stato avviato automaticamente. Se non parte (es. su tablet), tocca il pulsante <strong>Scarica ZIP</strong> qui sotto. Poi apri <strong>Notewise</strong> → <strong>+</strong> → <strong>Importa file/ZIP</strong>.
      </p>
      <div class="flex flex-wrap justify-end gap-2 pt-5">
        <button id="zip-done-close" type="button" class="text-sm px-4 py-2 rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-50">Chiudi</button>
        <a id="zip-download-link" href="${esc(downloadUrl)}" download="${esc(job.filename)}" class="inline-flex items-center gap-1.5 text-sm px-4 py-2 rounded-xl bg-emerald-600 text-white font-semibold hover:bg-emerald-700 transition">
          ${svgIcon("download", "w-4 h-4")} Scarica ZIP
        </a>
      </div>`);
    $("#modal-overlay").onclick = (ev) => {
      if (ev.target === $("#modal-overlay")) closeModal();
    };
    $("#zip-done-close").onclick = closeModal;
    toast(`ZIP creato (${job.total_files} file · ${fmtSize(job.zip_size)}).`);
    triggerFileDownload(downloadUrl, job.filename);
  }

  function renderError(message) {
    openModal(`
      <div class="flex items-start gap-3">
        <span class="shrink-0 w-10 h-10 rounded-xl bg-rose-50 text-rose-600 flex items-center justify-center">${svgIcon("alert", "w-5 h-5")}</span>
        <div class="min-w-0 flex-1">
          <h3 class="text-lg font-bold text-slate-800">Errore creazione ZIP</h3>
          <p class="text-sm text-slate-600 mt-1 break-words">${esc(message || "Errore sconosciuto")}</p>
        </div>
      </div>
      <div class="flex justify-end gap-2 pt-5">
        <button id="zip-err-close" type="button" class="text-sm px-4 py-2 rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-50">Chiudi</button>
        <button id="zip-err-retry" type="button" class="text-sm px-4 py-2 rounded-xl bg-indigo-600 text-white font-semibold hover:bg-indigo-700">Riprova</button>
      </div>`);
    $("#modal-overlay").onclick = (ev) => {
      if (ev.target === $("#modal-overlay")) closeModal();
    };
    $("#zip-err-close").onclick = closeModal;
    $("#zip-err-retry").onclick = renderConfigure;
  }

  async function startBuild() {
    const payload = {
      scope,
      notewise_only: notewiseOnly,
      include_books: includeBooks,
    };
    if (scope === "year") {
      payload.year_index = yearIndex;
      if (degree) payload.degree = degree;
    } else {
      payload.year_folder = yearFolder;
      payload.folder_name = folderName;
    }

    let job;
    try {
      job = await api("/api/export/zip/build", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
    } catch (err) {
      renderError(err.message);
      return;
    }

    renderProgress(job);

    const poll = async () => {
      try {
        const status = await api(`/api/export/zip/status/${encodeURIComponent(job.job_id)}`);
        if (status.status === "done") {
          stopZipPolling();
          renderDone(status);
          return;
        }
        if (status.status === "error") {
          stopZipPolling();
          renderError(status.error);
          return;
        }
        const pct = Math.max(0, Math.min(100, Number(status.percent || 0)));
        const filesEl = $("#zip-prog-files");
        const pctEl = $("#zip-prog-pct");
        const barEl = $("#zip-prog-bar");
        const curEl = $("#zip-prog-current");
        if (filesEl) filesEl.textContent = `${status.done_files || 0} / ${status.total_files || 0} file`;
        if (pctEl) pctEl.textContent = `${pct}%`;
        if (barEl) barEl.style.width = `${pct}%`;
        if (curEl) curEl.textContent = status.current || "Preparazione archivio…";
        zipPollTimer = setTimeout(poll, 250);
      } catch (err) {
        stopZipPolling();
        renderError(err.message);
      }
    };
    zipPollTimer = setTimeout(poll, 180);
  }

  renderConfigure();
}

/* ---------------- Modal ---------------- */

function degreeOptionsHtml(selected) {
  return (
    state.degrees
      .map((d) => `<option value="${esc(d.name)}" ${selected === d.name ? "selected" : ""}>${esc(d.name)}</option>`)
      .join("") + `<option value="__new__">➕ Nuovo percorso…</option>`
  );
}

function examGradeOptionsHtml(selected) {
  return (
    `<option value="" ${!selected ? "selected" : ""}>Nessun voto</option>` +
    EXAM_GRADES.map(
      (g) =>
        `<option value="${g}" ${selected === g ? "selected" : ""}>${g === "30L" ? "30 e lode" : g}</option>`
    ).join("")
  );
}

function openExamStatusModal(course) {
  let chosenStatus = course.exam_status === "superato" ? "superato" : "in_corso";
  let chosenGrade = chosenStatus === "superato" ? (course.exam_grade || "") : "";

  function renderBody() {
    const isPassed = chosenStatus === "superato";
    const gradeButtons = [
      ...EXAM_GRADES.map((g) => ({ value: g, label: g === "30L" ? "30L" : g })),
      { value: "", label: "Nessun voto" },
    ]
      .map((item) => {
        const active = chosenGrade === item.value;
        return `<button type="button" data-grade="${esc(item.value)}" class="exam-grade-opt rounded-xl border px-2.5 py-2 text-xs font-semibold transition ${
          item.value === "" ? "col-span-2" : ""
        } ${
          active
            ? "border-emerald-500 bg-emerald-600 text-white shadow-sm"
            : "border-slate-200 bg-white text-slate-700 hover:border-emerald-300 hover:bg-emerald-50"
        }">${esc(item.label)}</button>`;
      })
      .join("");

    openModal(`
      <h3 class="text-lg font-bold text-slate-800">Stato esame</h3>
      <p class="mt-0.5 text-xs text-slate-500 truncate">${esc(course.title)}</p>
      <div class="mt-4 grid grid-cols-2 gap-2.5">
        <button type="button" data-status="in_corso" class="exam-status-opt flex items-center justify-center gap-2 rounded-xl border px-3 py-2.5 text-sm font-semibold transition ${
          !isPassed
            ? "border-amber-400 bg-amber-50 text-amber-800 ring-2 ring-amber-200"
            : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
        }">In corso</button>
        <button type="button" data-status="superato" class="exam-status-opt flex items-center justify-center gap-2 rounded-xl border px-3 py-2.5 text-sm font-semibold transition ${
          isPassed
            ? "border-emerald-500 bg-emerald-50 text-emerald-700 ring-2 ring-emerald-200"
            : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
        }">✓ Superato</button>
      </div>
      ${
        isPassed
          ? `<div class="mt-4">
              <div class="mb-2 text-xs font-semibold text-slate-500">Voto conseguito</div>
              <div class="grid grid-cols-5 gap-1.5">${gradeButtons}</div>
            </div>`
          : `<p class="mt-4 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs text-slate-500">Quando imposti l'esame come <strong>Superato</strong> puoi registrare il voto (18–30, 30L o Idoneo).</p>`
      }
      <div class="flex justify-end gap-2 pt-5">
        <button id="exam-cancel" class="text-sm px-4 py-2 rounded-lg border border-slate-300 text-slate-600 hover:bg-slate-50">Annulla</button>
        <button id="exam-save" class="text-sm px-4 py-2 rounded-lg bg-indigo-600 text-white font-semibold hover:bg-indigo-700">Salva</button>
      </div>`);

    $("#modal-overlay").onclick = (ev) => {
      if (ev.target === $("#modal-overlay")) closeModal();
    };
    $("#exam-cancel").onclick = closeModal;
    $("#modal-box").querySelectorAll(".exam-status-opt").forEach((btn) => {
      btn.onclick = () => {
        chosenStatus = btn.dataset.status;
        if (chosenStatus !== "superato") chosenGrade = "";
        renderBody();
      };
    });
    $("#modal-box").querySelectorAll(".exam-grade-opt").forEach((btn) => {
      btn.onclick = () => {
        chosenGrade = btn.dataset.grade;
        renderBody();
      };
    });
    $("#exam-save").onclick = async () => {
      try {
        await api(
          `/api/courses/${encPath(course.year_folder)}/${encPath(course.folder_name)}/update`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              exam_status: chosenStatus,
              exam_grade: chosenStatus === "superato" ? chosenGrade || null : null,
            }),
          }
        );
        closeModal();
        await loadCourses();
        const msg =
          chosenStatus === "superato"
            ? chosenGrade
              ? `Esame segnato come superato (${chosenGrade}).`
              : "Esame segnato come superato."
            : "Esame segnato come in corso.";
        toast(msg);
      } catch (err) {
        toast(err.message, "error");
      }
    };
  }

  renderBody();
}

function openCourseModal(existing) {
  // Difesa: se arriva un evento click o un oggetto incompleto, tratta come nuovo.
  if (!existing || typeof existing !== "object" || !existing.folder_name) {
    existing = null;
  }
  const c = existing || {};
  const examStatus = c.exam_status === "superato" ? "superato" : "in_corso";
  const examGrade = examStatus === "superato" ? (c.exam_grade || "") : "";
  const degreeOptions = degreeOptionsHtml(c.degree || state.degree || "");
  openModal(`
    <h3 class="text-lg font-bold mb-4">${existing ? "Modifica corso" : "Nuovo corso"}</h3>
    <div class="space-y-3">
      <div>
        <label class="text-xs font-semibold text-slate-500">Nome corso</label>
        <input id="f-name" class="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm mt-1" value="${esc(c.title || "")}">
      </div>
      <div class="grid grid-cols-2 gap-3">
        <div>
          <label class="text-xs font-semibold text-slate-500">Anno</label>
          <select id="f-year" class="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm mt-1 bg-white">
            ${[1, 2, 3, 4, 5, 6].map((y) => `<option value="${y}" ${(c.year_index || 1) === y ? "selected" : ""}>${y}° Anno</option>`).join("")}
          </select>
        </div>
        <div>
          <label class="text-xs font-semibold text-slate-500">Tipo</label>
          <select id="f-type" class="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm mt-1 bg-white">
            <option value="obbligatorio" ${(c.type || "obbligatorio") === "obbligatorio" ? "selected" : ""}>Obbligatorio</option>
            <option value="a scelta" ${c.type === "a scelta" ? "selected" : ""}>A scelta</option>
          </select>
        </div>
      </div>
      <div>
        <label class="text-xs font-semibold text-slate-500">Percorso di studi</label>
        <select id="f-degree" class="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm mt-1 bg-white">${degreeOptions}</select>
      </div>
      <div class="grid grid-cols-2 gap-3">
        <div>
          <label class="text-xs font-semibold text-slate-500">Docente</label>
          <input id="f-teacher" class="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm mt-1" value="${esc(c.teacher || "")}">
        </div>
        <div>
          <label class="text-xs font-semibold text-slate-500">Anno accademico</label>
          <input id="f-aa" class="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm mt-1" value="${esc(c.academic_year || "2025/2026")}">
        </div>
      </div>
      <div class="grid grid-cols-2 gap-3">
        <div>
          <label class="text-xs font-semibold text-slate-500">Stato esame</label>
          <select id="f-exam-status" class="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm mt-1 bg-white">
            <option value="in_corso" ${examStatus !== "superato" ? "selected" : ""}>In corso</option>
            <option value="superato" ${examStatus === "superato" ? "selected" : ""}>Superato</option>
          </select>
        </div>
        <div id="f-exam-grade-wrap" class="${examStatus === "superato" ? "" : "opacity-50 pointer-events-none"}">
          <label class="text-xs font-semibold text-slate-500">Voto</label>
          <select id="f-exam-grade" class="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm mt-1 bg-white">${examGradeOptionsHtml(examGrade)}</select>
        </div>
      </div>
      <div>
        <label class="text-xs font-semibold text-slate-500">URL sezione Registrazioni WeBeep (opzionale)</label>
        <input id="f-webeep-rec-url" type="url" placeholder="https://webeep.polimi.it/course/section.php?id=..." class="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm mt-1" value="${esc(c.webeep_recordings_url || "")}">
      </div>
      <div class="flex justify-end gap-2 pt-3">
        <button id="modal-cancel" class="text-sm px-4 py-2 rounded-lg border border-slate-300 text-slate-600 hover:bg-slate-50">Annulla</button>
        <button id="modal-save" class="text-sm px-4 py-2 rounded-lg bg-indigo-600 text-white font-semibold hover:bg-indigo-700">Salva</button>
      </div>
    </div>`);
  $("#modal-cancel").onclick = closeModal;
  $("#modal-overlay").onclick = (ev) => {
    if (ev.target === $("#modal-overlay")) closeModal();
  };
  $("#f-exam-status").onchange = (ev) => {
    const passed = ev.target.value === "superato";
    const wrap = $("#f-exam-grade-wrap");
    if (wrap) {
      wrap.classList.toggle("opacity-50", !passed);
      wrap.classList.toggle("pointer-events-none", !passed);
    }
    if (!passed) {
      const gSel = $("#f-exam-grade");
      if (gSel) {
        gSel.value = "";
        gSel._customSelect?.refresh();
      }
    }
  };
  $("#f-degree").onchange = async (ev) => {
    if (ev.target.value !== "__new__") return;
    const name = await promptModal({
      title: "Nuovo percorso di studi",
      message: "Verrà aggiunto all'elenco dei percorsi disponibili.",
      placeholder: "Es. Ingegneria Informatica",
      confirmLabel: "Aggiungi percorso",
      iconName: "folder-plus",
    });
    if (!name) {
      ev.target.value = c.degree || state.degrees[0]?.name || "";
      ev.target._customSelect?.refresh();
      return;
    }
    const existing = state.degrees.find((d) => d.name.toLowerCase() === name.toLowerCase());
    if (existing) {
      const sel = $("#f-degree");
      sel.innerHTML = degreeOptionsHtml(existing.name);
      sel.value = existing.name;
      sel._customSelect?.refresh();
      toast(`Il percorso "${existing.name}" esiste già.`, "error");
      return;
    }
    try {
      state.degrees = await api("/api/degrees", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name }),
      });
      const sel = $("#f-degree");
      sel.innerHTML = degreeOptionsHtml(name);
      sel.value = name;
      sel._customSelect?.refresh();
      toast(`Percorso di studi "${name}" aggiunto.`);
    } catch (err) {
      toast(err.message, "error");
    }
  };
  $("#modal-save").onclick = async () => {
    const selectedStatus = $("#f-exam-status").value;
    const selectedGrade = selectedStatus === "superato" ? ($("#f-exam-grade").value || null) : null;
    const payload = {
      name: $("#f-name").value.trim(),
      teacher: $("#f-teacher").value.trim(),
      academic_year: $("#f-aa").value.trim(),
      degree: $("#f-degree").value,
      type: $("#f-type").value,
      exam_status: selectedStatus,
      exam_grade: selectedGrade,
      webeep_recordings_url: $("#f-webeep-rec-url").value.trim(),
    };
    if (!payload.name) {
      toast("Inserisci il nome del corso.", "error");
      $("#f-name").focus();
      return;
    }
    try {
      if (existing) {
        payload.year_index = parseInt($("#f-year").value, 10);
        const res = await api(`/api/courses/${encPath(existing.year_folder)}/${encPath(existing.folder_name)}/update`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        if (res.year_folder && res.folder_name) {
          const oldKey = `${existing.year_folder}/${existing.folder_name}`;
          const newKey = `${res.year_folder}/${res.folder_name}`;
          if (state.selected === oldKey) {
            state.selected = newKey;
            location.hash = newKey;
          }
        }
        toast(res.moved_year ? `Corso spostato al ${payload.year_index}° Anno.` : "Corso aggiornato.");
      } else {
        payload.year_index = parseInt($("#f-year").value, 10);
        const res = await api("/api/courses/add", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        state.selected = `${res.year_folder}/${res.folder_name}`;
        toast("Corso creato.");
      }
      closeModal();
      await loadCourses();
    } catch (err) {
      toast(err.message, "error");
    }
  };
  ["#f-year", "#f-type", "#f-degree", "#f-exam-status", "#f-exam-grade"].forEach((id) => enhanceSelect($(id)));
}

/* ---------------- Dettaglio corso ---------------- */

function selectCourse(key) {
  state.selected = key;
  location.hash = key;
  render();
}

function sectionLabel(name) {
  return CATEGORY_LABELS[name] || name;
}

function sectionIcon(name) {
  return CATEGORY_ICONS[name] || "📁";
}

function bookItems(course, category) {
  const value = course?.books?.[category];
  if (Array.isArray(value)) {
    return value.filter((book) => book && typeof book === "object");
  }
  if (value && typeof value === "object") {
    return ["title", "author", "note", "raw"].some((key) => value[key]) ? [value] : [];
  }
  return [];
}

function booksPayload(course) {
  const payload = { theory: [], practice: [] };
  for (const category of Object.keys(payload)) {
    payload[category] = bookItems(course, category).map((book) => ({ ...book }));
  }
  return payload;
}

function bookExternalUrl(raw) {
  const value = String(raw || "").trim();
  if (!value) return "";
  if (/^https?:\/\//i.test(value)) return value;
  return "";
}

function bookCardHtml(course, category) {
  const meta = BOOK_CATEGORIES[category];
  const books = bookItems(course, category);
  const rows = books.length
    ? books
        .map((book, index) => {
          const title = book.title || book.file_name || "Libro senza titolo";
          const filePath = book.file_path || "";
          const fileHref = filePath ? `/files/${encPath(filePath)}` : "";
          const fileName = book.file_name || (book.file ? book.file.split("/").pop() : "");
          const externalUrl = bookExternalUrl(book.url);
          const sourcePath = book.source && !/^WeBeep/i.test(book.source) ? book.source : "";
          const sourceHref = sourcePath ? `/files/${encPath([course.year_folder, course.folder_name, sourcePath].join("/"))}` : "";
          const primaryHref = fileHref || externalUrl;
          const titleNode = primaryHref
            ? `<a draggable="false" class="truncate text-sm font-semibold text-slate-700 hover:text-indigo-700 hover:underline" href="${fileHref ? fileHref : esc(externalUrl)}" target="_blank" rel="noopener noreferrer" title="${esc(title)}">${esc(title)}</a>`
            : `<div class="truncate text-sm font-semibold text-slate-700" title="${esc(title)}">${esc(title)}</div>`;
          const authorLine = book.author
            ? `<div class="mt-0.5 truncate text-xs text-slate-500" title="${esc(book.author)}">${esc(book.author)}</div>`
            : !fileHref
              ? `<div class="mt-0.5 truncate text-xs text-slate-500">Autore non indicato</div>`
              : "";
          const fileMetaLine = fileHref
            ? `<div class="mt-1 flex min-w-0 items-center gap-1.5 text-[11px] text-slate-400">
                 <a draggable="false" class="inline-flex min-w-0 items-center gap-1 truncate text-indigo-500 hover:text-indigo-700 hover:underline" href="${fileHref}" target="_blank" rel="noopener" title="${esc(fileName)}">${fileIcon(fileName)} <span class="truncate">${esc(fileName)}</span></a>
                 ${book.file_size != null ? `<span class="shrink-0">· ${fmtSize(book.file_size)}</span>` : ""}
               </div>`
            : "";
          const urlLine = externalUrl
            ? `<a draggable="false" class="mt-1 inline-flex max-w-full items-center gap-1 truncate text-[11px] text-indigo-500 hover:text-indigo-700 hover:underline" href="${esc(externalUrl)}" target="_blank" rel="noopener noreferrer" title="${esc(externalUrl)}">🔗 <span class="truncate">${esc(externalUrl)}</span></a>`
            : "";
          const dragAttrs = fileHref
            ? `draggable="true" data-drag-type="book-file" data-category="${category}" data-file="${esc(book.file || "")}" data-label="${esc(title)}"`
            : "";
          return `<div ${dragAttrs} class="file-row flex items-start justify-between gap-2.5 rounded-xl border border-slate-200/80 bg-slate-50 px-3 py-2.5 hover:border-indigo-200 transition ${fileHref ? "cursor-grab active:cursor-grabbing" : ""}">
            <div class="flex min-w-0 items-start gap-2">
              ${fileHref ? `<span class="mt-2 shrink-0 text-slate-300" title="Trascina per spostare">${svgIcon("grip", "w-3.5 h-3.5")}</span>` : ""}
              ${fileHref ? `<span class="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white text-base shadow-sm">${fileIcon(fileName)}</span>` : ""}
              <div class="min-w-0">
                <div class="flex min-w-0 items-center gap-1.5">
                  ${titleNode}
                  ${book.origin === "auto" ? '<span class="shrink-0 rounded bg-indigo-100 px-1 py-0.5 text-[9px] font-bold uppercase tracking-wide text-indigo-500" title="Rilevato automaticamente dai materiali">auto</span>' : ""}
                </div>
                ${authorLine}
                ${fileMetaLine}
                ${book.note ? `<div class="mt-1 truncate text-[11px] text-slate-400" title="${esc(book.note)}">${esc(book.note)}</div>` : ""}
                ${urlLine}
                ${sourcePath ? `<a draggable="false" class="mt-1 inline-flex max-w-full items-center gap-1 truncate text-[10px] text-indigo-500 hover:text-indigo-700 hover:underline" href="${sourceHref}" target="_blank" rel="noopener" title="Fonte: ${esc(sourcePath)}">📄 ${esc(sourcePath.split("/").pop())}</a>` : ""}
              </div>
            </div>
            <div class="flex shrink-0 items-center gap-0.5">
              ${fileHref ? `<a draggable="false" class="icon-btn" href="${fileHref}" target="_blank" rel="noopener" title="Apri libro">${svgIcon("eye")}</a>` : externalUrl ? `<a draggable="false" class="icon-btn" href="${esc(externalUrl)}" target="_blank" rel="noopener noreferrer" title="Apri link libro">${svgIcon("eye")}</a>` : ""}
              ${fileHref ? `<a draggable="false" class="icon-btn" href="${fileHref}?download=1" title="Scarica libro">${svgIcon("download")}</a>` : ""}
              ${fileHref ? `<button class="move-book-file icon-btn" data-category="${category}" data-index="${index}" title="Sposta in un'altra sezione">${svgIcon("move")}</button>` : ""}
              <button class="edit-book icon-btn" data-category="${category}" data-index="${index}" title="Modifica libro">${svgIcon("pencil")}</button>
              <button class="del-book icon-btn text-rose-400" data-category="${category}" data-index="${index}" title="Elimina libro">${svgIcon("trash")}</button>
            </div>
          </div>`;
        })
        .join("")
    : `<div class="rounded-xl border border-dashed border-slate-200 px-3 py-4 text-center text-xs text-slate-400">Nessun libro indicato. Trascina un file qui o usa i pulsanti in alto.</div>`;
  return `<section class="min-w-0 rounded-2xl border border-slate-200 bg-white p-4 shadow-sm transition" data-books-category="${category}" data-drop-kind="book">
    <div class="flex items-start justify-between gap-2">
      <div class="flex min-w-0 items-center gap-2.5">
        <span class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl ${meta.iconBg}">${svgIcon("book")}</span>
        <div class="min-w-0">
          <h3 class="truncate text-sm font-bold text-slate-700">${meta.label}</h3>
          <p class="truncate text-[11px] text-slate-400">${books.length ? `${books.length} ${books.length === 1 ? "libro" : "libri"}` : meta.hint}</p>
        </div>
      </div>
      <div class="flex shrink-0 items-center gap-1">
        <span class="upload-book-file file-picker-trigger inline-flex shrink-0 items-center gap-1 rounded-lg px-2 py-1.5 text-xs font-semibold transition ${meta.button}" data-category="${category}" title="Carica file libro">${svgIcon("folder-plus", "w-3.5 h-3.5")}<span class="hidden sm:inline">File</span><input type="file" multiple class="file-picker-input" title="Carica file libro" aria-label="Carica file libro"></span>
        <button class="add-book inline-flex shrink-0 items-center gap-1 rounded-lg px-2.5 py-1.5 text-xs font-semibold transition ${meta.button}" data-category="${category}" title="Aggiungi libro">${svgIcon("plus", "w-3.5 h-3.5")}<span>Aggiungi</span></button>
      </div>
    </div>
    <div class="mt-3 space-y-2">${rows}</div>
  </section>`;
}

function bookSourcesHtml(course) {
  const sources = Array.isArray(course.book_sources) ? course.book_sources : [];
  const open = state.groupOpen.get("books:sources") === true;
  const rows = sources
    .map((source) => {
      const href = `/files/${encPath([course.year_folder, course.folder_name, source.path].join("/"))}`;
      const category = source.category === "practice" ? "Esercizi" : "Teoria";
      return `<div class="rounded-xl border border-slate-200/80 bg-slate-50 px-3 py-2.5">
        <div class="flex items-start justify-between gap-2">
          <div class="min-w-0">
            <div class="truncate text-xs font-semibold text-slate-700" title="${esc(source.title || source.path)}">${esc(source.title || source.path)}</div>
            <div class="mt-0.5 flex min-w-0 items-center gap-1.5 text-[10px] text-slate-400">
              <span class="shrink-0 rounded-full border border-slate-200 bg-white px-1.5 py-0.5">${category}</span>
              <a class="truncate text-indigo-500 hover:text-indigo-700 hover:underline" href="${href}" target="_blank" rel="noopener" title="${esc(source.path)}">${esc(source.path)}</a>
            </div>
          </div>
          <a class="icon-btn shrink-0" href="${href}" target="_blank" rel="noopener" title="Apri il PDF">${svgIcon("eye")}</a>
        </div>
        ${source.snippet ? `<pre class="mt-2 max-h-40 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-white/70 p-2 text-[10px] leading-relaxed text-slate-500">${esc(source.snippet)}</pre>` : ""}
      </div>`;
    })
    .join("");
  const lastScan = course.book_scan?.last_scan ? `ultima scansione ${fmtDateTime(course.book_scan.last_scan)}` : "mai scansionato";
  return `<div class="mt-4" data-book-sources>
    <details data-key="books:sources" ${open ? "open" : ""} class="rounded-2xl border border-slate-200 bg-white px-4 py-3 shadow-sm">
      <summary class="flex cursor-pointer list-none flex-wrap items-center justify-between gap-2">
        <span class="flex items-center gap-2 text-sm font-bold text-slate-700">${svgIcon("search", "w-4 h-4 text-indigo-500")} Fonti bibliografiche <span class="rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">${sources.length}</span></span>
        <span class="text-[10px] text-slate-400">${esc(lastScan)}</span>
      </summary>
      <div class="mt-3 space-y-2">
        ${sources.length ? rows : `<p class="text-xs text-slate-400">Nessuna bibliografia trovata. Usa “Cerca nei materiali” per analizzare i PDF del corso.</p>`}
      </div>
    </details>
  </div>`;
}

function booksSectionHtml(course) {
  const ignored = Number(course.book_scan?.ignored_count || 0);
  return `<div class="mt-6" data-books-section>
    <div class="mb-3 flex flex-wrap items-center justify-between gap-2">
      <div class="flex items-baseline gap-2">
        <h3 class="text-sm font-bold text-slate-700">Libri</h3>
        <span class="text-[11px] text-slate-400">Testi consigliati per teoria ed esercizi</span>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        ${ignored ? `<button id="reset-ignored-books" class="inline-flex items-center gap-1.5 rounded-xl border border-indigo-200 px-3 py-1.5 text-xs font-semibold text-indigo-600 transition hover:bg-indigo-50">${svgIcon("refresh", "w-3.5 h-3.5")}<span>Ripristina ${ignored} libr${ignored === 1 ? "o" : "i"} ignorat${ignored === 1 ? "o" : "i"}</span></button>` : ""}
        <button id="scan-books" class="inline-flex items-center gap-1.5 rounded-xl border border-slate-300 px-3 py-1.5 text-xs font-semibold text-slate-600 transition hover:bg-slate-50 disabled:cursor-wait disabled:opacity-60">${svgIcon("search", "w-3.5 h-3.5")}<span>Cerca nei materiali</span></button>
      </div>
    </div>
    <div class="grid min-w-0 gap-4 md:grid-cols-2">
      ${bookCardHtml(course, "theory")}
      ${bookCardHtml(course, "practice")}
    </div>
    ${bookSourcesHtml(course)}
  </div>`;
}

async function saveBooks(course, books) {
  await api(`/api/courses/${encPath(course.year_folder)}/${encPath(course.folder_name)}/update`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ books }),
  });
  await loadCourses();
}

function openBookModal(course, category, index = null) {
  const meta = BOOK_CATEGORIES[category];
  if (!meta) return;
  const books = bookItems(course, category);
  const editing = Number.isInteger(index) && index >= 0 && index < books.length;
  const book = editing ? books[index] : {};
  const fileHref = book.file_path ? `/files/${encPath(book.file_path)}` : "";
  const fileName = book.file_name || (book.file ? book.file.split("/").pop() : "");
  openModal(`
    <h3 class="mb-1 text-lg font-bold">${editing ? "Modifica" : "Aggiungi"} ${meta.label.toLowerCase()}</h3>
    <p class="mb-4 text-xs text-slate-400">${meta.hint}.</p>
    <div class="space-y-3">
      ${fileHref ? `<div class="flex items-center justify-between gap-2 rounded-xl border border-indigo-200 bg-indigo-50/60 px-3 py-2 text-xs">
        <span class="truncate text-slate-600">${fileIcon(fileName)} <strong>${esc(fileName)}</strong>${book.file_size != null ? ` (${fmtSize(book.file_size)})` : ""}</span>
        <a class="shrink-0 font-semibold text-indigo-600 hover:underline" href="${fileHref}" target="_blank" rel="noopener">Apri</a>
      </div>` : ""}
      <div>
        <label class="text-xs font-semibold text-slate-500">Titolo</label>
        <input id="book-title" class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" value="${esc(book.title || "")}" placeholder="Es. Analisi Matematica 1">
      </div>
      <div>
        <label class="text-xs font-semibold text-slate-500">Autore</label>
        <input id="book-author" class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" value="${esc(book.author || "")}" placeholder="Es. Paolo Marcellini">
      </div>
      <div>
        <label class="text-xs font-semibold text-slate-500">Link (opzionale)</label>
        <input id="book-url" type="url" class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" value="${esc(book.url || "")}" placeholder="https://...">
      </div>
      <div>
        <label class="text-xs font-semibold text-slate-500">Note (opzionale)</label>
        <textarea id="book-note" rows="3" class="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm" placeholder="Edizione, dettagli...">${esc(book.note || "")}</textarea>
      </div>
      <div class="flex justify-end gap-2 pt-3">
        <button id="book-cancel" class="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-600 hover:bg-slate-50">Annulla</button>
        <button id="book-save" class="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700">Salva</button>
      </div>
    </div>`);
  $("#book-cancel").onclick = closeModal;
  $("#modal-overlay").onclick = (ev) => {
    if (ev.target === $("#modal-overlay")) closeModal();
  };
  $("#book-title").focus();
  $("#book-save").onclick = async () => {
    const title = $("#book-title").value.trim();
    const rawUrl = $("#book-url").value.trim();
    if (!title) {
      toast("Inserisci il titolo del libro.", "error");
      $("#book-title").focus();
      return;
    }
    if (rawUrl && !/^https?:\/\//i.test(rawUrl)) {
      toast("Il link deve iniziare con http:// o https://", "error");
      $("#book-url").focus();
      return;
    }
    const next = booksPayload(course);
    const updated = {
      ...book,
      title,
      author: $("#book-author").value.trim() || null,
      note: $("#book-note").value.trim() || null,
      url: rawUrl || null,
    };
    if (editing) next[category][index] = updated;
    else next[category].push(updated);
    try {
      await saveBooks(course, next);
      closeModal();
      toast(editing ? "Libro aggiornato." : "Libro aggiunto.");
    } catch (err) {
      toast(err.message, "error");
    }
  };
}

function bindBookActions(course, root) {
  const courseApi = `/api/courses/${encPath(course.year_folder)}/${encPath(course.folder_name)}`;
  root.querySelectorAll(".upload-book-file").forEach((trigger) => {
    const category = trigger.dataset.category;
    const meta = BOOK_CATEGORIES[category];
    const input = trigger.querySelector("input[type='file']");
    if (!input) return;
    input.addEventListener("change", async () => {
      const files = Array.from(input.files || []);
      if (!files.length) return;
      const form = new FormData();
      for (const file of files) form.append("files", file);
      try {
        const res = await api(`${courseApi}/books/upload?category=${encodeURIComponent(category)}`, {
          method: "POST",
          body: form,
        });
        toast(`Caricati ${res.uploaded.length} file in "${meta?.label || category}".`);
        await loadCourses();
      } catch (err) {
        toast(err.message, "error");
      } finally {
        input.value = "";
      }
    });
  });
  root.querySelectorAll(".add-book").forEach((btn) => {
    btn.onclick = () => openBookModal(course, btn.dataset.category);
  });
  root.querySelectorAll(".edit-book").forEach((btn) => {
    btn.onclick = () => openBookModal(course, btn.dataset.category, Number(btn.dataset.index));
  });
  root.querySelectorAll(".move-book-file").forEach((btn) => {
    btn.onclick = () => {
      const category = btn.dataset.category;
      const index = Number(btn.dataset.index);
      const book = bookItems(course, category)[index];
      if (!book || !book.file) return;
      openMoveBookFileModal(course, category, book, courseApi);
    };
  });
  root.querySelectorAll(".del-book").forEach((btn) => {
    btn.onclick = async () => {
      const category = btn.dataset.category;
      const index = Number(btn.dataset.index);
      const book = bookItems(course, category)[index];
      if (!book) return;
      const hasFile = Boolean(book.file);
      const fileLabel = book.file_name || (book.file ? book.file.split("/").pop() : "");
      const ok = await confirmModal({
        title: "Elimina libro",
        message: hasFile
          ? `"${book.title || fileLabel}" e il relativo file (${fileLabel}) verranno rimossi definitivamente.`
          : `"${book.title || "Libro senza titolo"}" verrà rimosso dall'elenco.`,
        confirmLabel: "Elimina libro",
      });
      if (!ok) return;
      try {
        await api(`${courseApi}/books/delete`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            category,
            index,
            file: book.file || null,
          }),
        });
        await loadCourses();
        toast("Libro rimosso.");
      } catch (err) {
        toast(err.message, "error");
      }
    };
  });

  const scanBtn = root.querySelector("#scan-books");
  if (scanBtn) {
    scanBtn.onclick = async () => {
      const label = scanBtn.querySelector("span");
      const original = label ? label.textContent : "";
      scanBtn.disabled = true;
      if (label) label.textContent = "Scansione…";
      try {
        const res = await api(`${courseApi}/scan-books`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({}),
        });
        await loadCourses();
        const parts = [];
        if (res.scanned) parts.push(`${res.scanned} PDF analizzati`);
        parts.push(`${res.found} libri in elenco`);
        toast(`Scansione completata: ${parts.join(", ")}.`);
      } catch (err) {
        scanBtn.disabled = false;
        if (label) label.textContent = original;
        toast(err.message, "error");
      }
    };
  }
  const resetBtn = root.querySelector("#reset-ignored-books");
  if (resetBtn) {
    resetBtn.onclick = async () => {
      const ok = await confirmModal({
        title: "Ripristina libri automatici",
        message: "I libri eliminati manualmente potranno ricomparire se sono ancora indicati nei materiali del corso.",
        confirmLabel: "Ripristina",
      });
      if (!ok) return;
      try {
        const res = await api(`${courseApi}/scan-books`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ reset_ignored: true }),
        });
        await loadCourses();
        toast(`Ripristino completato: ${res.found} libri in elenco.`);
      } catch (err) {
        toast(err.message, "error");
      }
    };
  }
}

function groupKey(prefix, kind, section, sub) {
  return `${prefix}${kind}:${section}${sub ? ":" + sub : ""}`;
}

function isGroupOpen(key, defaultOpen) {
  const value = state.groupOpen.get(key);
  return value === undefined ? defaultOpen : value;
}

function isCollapsibleEl(el) {
  return !!el && (el.tagName === "DETAILS" || el.hasAttribute("data-collapsible"));
}

function isCollapsibleOpen(el) {
  if (!el) return false;
  return el.tagName === "DETAILS" ? el.open : el.dataset.open === "true";
}

function setCollapsibleOpen(el, open) {
  if (!el) return;
  if (el.tagName === "DETAILS") {
    el.open = open;
  } else {
    el.dataset.open = open ? "true" : "false";
    const toggle = el.querySelector(":scope > .group-header .group-toggle");
    if (toggle) toggle.setAttribute("aria-expanded", open ? "true" : "false");
  }
  if (el.dataset.key) state.groupOpen.set(el.dataset.key, open);
}

function bindGroupToggles(root) {
  root.querySelectorAll("details[data-key]").forEach((det) => {
    det.ontoggle = () => state.groupOpen.set(det.dataset.key, det.open);
  });
  root.querySelectorAll("[data-collapsible][data-key]").forEach((group) => {
    const toggle = group.querySelector(":scope > .group-header .group-toggle");
    if (!toggle) return;
    const flip = () => setCollapsibleOpen(group, !isCollapsibleOpen(group));
    toggle.addEventListener("click", flip);
    if (toggle.tagName !== "BUTTON") {
      toggle.addEventListener("keydown", (ev) => {
        if (ev.key === "Enter" || ev.key === " ") {
          ev.preventDefault();
          flip();
        }
      });
    }
  });
}

function fileRow(course, section, file) {
  const subdir = file.subdir || "";
  return `<div draggable="true" data-drag-type="file" data-section="${esc(section)}" data-subdir="${esc(subdir)}" data-file="${esc(file.name)}" class="file-row flex items-center justify-between gap-3 rounded-xl border border-slate-200/80 bg-white px-3 py-2 hover:border-indigo-200 hover:shadow-sm transition cursor-grab active:cursor-grabbing">
    <div class="flex items-center gap-2 min-w-0">
      <span class="shrink-0 text-slate-300" title="Trascina per spostare">${svgIcon("grip", "w-3.5 h-3.5")}</span>
      <span class="w-8 h-8 shrink-0 rounded-lg bg-slate-50 flex items-center justify-center text-base">${fileIcon(file.name)}</span>
      <div class="min-w-0">
        <a draggable="false" href="/files/${encPath(file.path)}" target="_blank" rel="noopener" class="block truncate text-sm font-medium text-slate-700 hover:text-indigo-700 hover:underline" title="${esc(file.name)}">${esc(file.name)}</a>
        <div class="text-[11px] text-slate-400">${fmtSize(file.size)}</div>
      </div>
    </div>
    <div class="file-actions flex items-center gap-0.5 shrink-0">
      <button class="move-file icon-btn" data-section="${esc(section)}" data-subdir="${esc(subdir)}" data-file="${esc(file.name)}" title="Sposta in un'altra cartella">${svgIcon("move")}</button>
      <button class="rename-file icon-btn" data-section="${esc(section)}" data-subdir="${esc(subdir)}" data-file="${esc(file.name)}" title="Rinomina">${svgIcon("pencil")}</button>
      <a draggable="false" class="icon-btn" href="/files/${encPath(file.path)}" target="_blank" rel="noopener" title="Apri">${svgIcon("eye")}</a>
      <a draggable="false" class="icon-btn" href="/files/${encPath(file.path)}?download=1" title="Scarica">${svgIcon("download")}</a>
      <button class="del-file icon-btn text-rose-400" data-section="${esc(section)}" data-subdir="${esc(subdir)}" data-file="${esc(file.name)}" title="Elimina">${svgIcon("trash")}</button>
    </div>
  </div>`;
}

const subCollator = new Intl.Collator("it", { numeric: true, sensitivity: "base" });

function buildSubTree(course, section) {
  const nodes = new Map();
  const ensure = (path) => {
    if (nodes.has(path)) return nodes.get(path);
    const parts = path.split("/");
    const parentPath = parts.slice(0, -1).join("/");
    const node = {
      path,
      name: parts[parts.length - 1],
      files: [],
      children: [],
      parent: null,
    };
    nodes.set(path, node);
    if (parentPath) node.parent = ensure(parentPath);
    return node;
  };
  for (const sub of course.subfolders?.[section] || []) ensure(sub);
  for (const file of course.files?.[section] || []) {
    if (file.subdir) ensure(file.subdir).files.push(file);
  }
  const roots = [];
  for (const node of nodes.values()) {
    if (node.parent) node.parent.children.push(node);
    else roots.push(node);
  }
  const sortNode = (node) => {
    node.files.sort((a, b) => subCollator.compare(a.name, b.name));
    node.children.sort((a, b) => subCollator.compare(a.name, b.name));
    node.children.forEach(sortNode);
  };
  roots.sort((a, b) => subCollator.compare(a.name, b.name));
  roots.forEach(sortNode);
  return roots;
}

function countNodeFiles(node) {
  return (
    node.files.length +
    node.children.reduce((total, child) => total + countNodeFiles(child), 0)
  );
}

function subFolderBlock(course, section, node, prefix) {
  const key = groupKey(prefix, "sub", section, node.path);
  const open = isGroupOpen(key, false);
  const total = countNodeFiles(node);
  const children = node.children
    .map((child) => subFolderBlock(course, section, child, prefix))
    .join("");
  return `<div class="subfolder-group rounded-xl border border-indigo-100 bg-indigo-50/30 overflow-hidden transition" data-collapsible="1" data-open="${open ? "true" : "false"}" data-key="${esc(key)}" data-drop-kind="subfolder" data-drop-section="${esc(section)}" data-drop-subdir="${esc(node.path)}">
    <div class="group-header flex items-center justify-between gap-2 px-3 py-2 bg-indigo-50/70 border-b border-indigo-100 hover:bg-indigo-50 transition">
      <div draggable="true" data-drag-type="subfolder" data-section="${esc(section)}" data-subdir="${esc(node.path)}" class="group-toggle flex-1 flex items-center gap-2 min-w-0 cursor-pointer select-none" role="button" tabindex="0" aria-expanded="${open ? "true" : "false"}">
        <span class="shrink-0 text-indigo-300 cursor-grab active:cursor-grabbing" title="Trascina per spostare la cartella">${svgIcon("grip", "w-3.5 h-3.5")}</span>
        <span class="chev text-indigo-400">${svgIcon("chevron", "w-3.5 h-3.5")}</span>
        <span class="text-indigo-500">${svgIcon("folder", "w-4 h-4")}</span>
        <span class="text-sm font-medium text-slate-700 truncate" title="${esc(node.path)}">${esc(node.name)}</span>
      </div>
      <div class="flex items-center gap-1 shrink-0">
        <span class="text-xs text-slate-400 mr-1">${total} file</span>
        <span class="add-file file-picker-trigger icon-btn" data-section="${esc(section)}" data-subdir="${esc(node.path)}" title="Aggiungi file qui">${svgIcon("plus")}<input type="file" multiple class="file-picker-input" title="Aggiungi file qui" aria-label="Aggiungi file qui"></span>
        <button type="button" class="move-subfolder icon-btn" data-section="${esc(section)}" data-subdir="${esc(node.path)}" title="Sposta in un'altra sezione o cartella">${svgIcon("move")}</button>
        <button type="button" class="del-subfolder icon-btn text-rose-400" data-section="${esc(section)}" data-subdir="${esc(node.path)}" title="Elimina sottocartella">${svgIcon("trash")}</button>
      </div>
    </div>
    <div class="group-body p-2 space-y-2 bg-white/60">
      ${node.files.map((f) => fileRow(course, section, f)).join("")}
      ${children}
      ${!total ? '<p class="text-sm text-slate-400 px-2 py-2">Sottocartella vuota.</p>' : ""}
    </div>
  </div>`;
}

function filesAccordion(course) {
  const prefix = `${state.selected}|`;
  let html = `<div class="mt-6 space-y-3">`;
  for (const section of course.sections) {
    const files = course.files?.[section] || [];
    const rootFiles = files.filter((f) => !f.subdir);
    const key = groupKey(prefix, "sec", section, "");
    const open = isGroupOpen(key, false);
    html += `<div class="file-group bg-white rounded-xl border border-slate-200 overflow-hidden transition" data-collapsible="1" data-open="${open ? "true" : "false"}" data-key="${esc(key)}" data-drop-kind="section" data-drop-section="${esc(section)}">
      <div class="group-header flex items-center justify-between gap-3 px-4 py-3 hover:bg-slate-50/80 transition">
        <button type="button" class="group-toggle flex-1 flex items-center gap-2.5 min-w-0 text-left cursor-pointer select-none" aria-expanded="${open ? "true" : "false"}">
          <span class="chev text-slate-400">${svgIcon("chevron", "w-4 h-4")}</span>
          <span class="w-8 h-8 shrink-0 rounded-lg bg-slate-100 flex items-center justify-center">${sectionIcon(section)}</span>
          <span class="font-semibold text-slate-700 truncate">${esc(sectionLabel(section))}</span>
        </button>
        <div class="flex items-center gap-1 shrink-0">
          <span class="text-xs text-slate-400 mr-1.5">${files.length} file</span>
          <span class="add-file file-picker-trigger inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-600 hover:bg-indigo-50 rounded-lg px-2.5 py-1.5 transition" data-section="${esc(section)}" data-subdir="" title="Aggiungi file">${svgIcon("plus", "w-3.5 h-3.5")}<span class="hidden sm:inline">Aggiungi file</span><input type="file" multiple class="file-picker-input" title="Aggiungi file" aria-label="Aggiungi file"></span>
          <button type="button" class="add-subfolder inline-flex items-center gap-1.5 text-xs font-semibold text-indigo-600 hover:bg-indigo-50 rounded-lg px-2.5 py-1.5 transition" data-section="${esc(section)}" title="Nuova sottocartella">${svgIcon("folder-plus", "w-3.5 h-3.5")}<span class="hidden sm:inline">Sottocartella</span></button>
          <button type="button" class="del-section icon-btn text-rose-400" data-section="${esc(section)}" title="Elimina sezione">${svgIcon("trash")}</button>
        </div>
      </div>
      <div class="group-body px-3 pb-3 pt-1 space-y-2 border-t border-slate-100">
        ${rootFiles.length ? rootFiles.map((f) => fileRow(course, section, f)).join("") : ""}
        ${buildSubTree(course, section).map((node) => subFolderBlock(course, section, node, prefix)).join("")}
        ${!files.length ? '<p class="text-sm text-slate-400 px-2 py-2">Nessun file in questa sezione.</p>' : ""}
      </div>
    </div>`;
  }
  html += `<button class="add-section w-full flex items-center justify-center gap-2 text-sm font-semibold text-indigo-600 border border-dashed border-indigo-300 rounded-xl py-3 hover:bg-indigo-50 transition">${svgIcon("plus")} Nuova sezione</button>`;
  return html + `</div>`;
}

function collectMoveDestinations(course) {
  const destinations = [];
  for (const s of course.sections) {
    destinations.push({ section: s, subdir: "", label: sectionLabel(s), icon: sectionIcon(s), depth: 0 });
    const walk = (nodes) => {
      for (const node of nodes) {
        destinations.push({
          section: s,
          subdir: node.path,
          label: node.path,
          depth: node.path.split("/").length,
        });
        walk(node.children);
      }
    };
    walk(buildSubTree(course, s));
  }
  return destinations;
}

function openDestinationModal({ title, subtitle, destinations, describeState, onPick }) {
  const rows = destinations
    .map((d, idx) => {
      const info = describeState(d) || {};
      const disabled = !!info.disabled;
      const badge = info.badge || "";
      return `<button data-idx="${idx}" ${disabled ? "disabled" : ""} class="w-full flex items-center gap-2.5 rounded-xl border px-3 py-2 text-left text-sm transition ${
        disabled
          ? "border-indigo-200 bg-indigo-50/60 text-indigo-700 cursor-default"
          : "border-slate-200 text-slate-700 hover:border-indigo-300 hover:bg-indigo-50/40"
      }">
        <span style="padding-left:${d.depth * 14}px">${d.depth ? svgIcon("folder", "w-4 h-4 text-indigo-400") : d.icon}</span>
        <span class="flex-1 min-w-0 truncate">${esc(d.label)}</span>
        ${badge ? `<span class="text-[11px] font-semibold text-indigo-500 shrink-0">${esc(badge)}</span>` : ""}
      </button>`;
    })
    .join("");
  openModal(`
    <div class="flex items-start gap-3">
      <span class="shrink-0 w-10 h-10 rounded-xl bg-indigo-50 text-indigo-600 flex items-center justify-center">${svgIcon("move", "w-5 h-5")}</span>
      <div class="min-w-0 flex-1">
        <h3 class="text-lg font-bold text-slate-800">${esc(title)}</h3>
        <p class="text-sm text-slate-500 mt-0.5 break-all">${esc(subtitle)}</p>
      </div>
    </div>
    <div class="mt-4 max-h-72 overflow-y-auto space-y-1.5 pr-1">${rows}</div>
    <div class="flex justify-end pt-4">
      <button id="move-cancel" class="text-sm px-4 py-2 rounded-xl border border-slate-300 text-slate-600 hover:bg-slate-50">Annulla</button>
    </div>`);
  $("#move-cancel").onclick = () => closeModal();
  $("#modal-overlay").onclick = (ev) => {
    if (ev.target === $("#modal-overlay")) closeModal();
  };
  $("#modal-box").querySelectorAll("[data-idx]").forEach((btn) => {
    if (btn.disabled) return;
    btn.onclick = async () => {
      const d = destinations[Number(btn.dataset.idx)];
      closeModal();
      await onPick(d);
    };
  });
}

function collectBookDestinations() {
  return [
    { kind: "book", bookCategory: "theory", label: "Libro Teoria", icon: "📖", depth: 0 },
    { kind: "book", bookCategory: "practice", label: "Libro Esercizi", icon: "📖", depth: 0 },
  ];
}

function openMoveModal(course, section, file, courseApi) {
  const currentSub = file.subdir || "";
  const destinations = [...collectBookDestinations(), ...collectMoveDestinations(course)];
  openDestinationModal({
    title: "Sposta file",
    subtitle: file.name,
    destinations,
    describeState: (d) => {
      if (d.kind === "book") {
        return { disabled: false, badge: "Libri" };
      }
      return d.section === section && d.subdir === currentSub
        ? { disabled: true, badge: "Posizione attuale" }
        : { disabled: false, badge: "" };
    },
    onPick: async (d) => {
      try {
        if (d.kind === "book") {
          await api(`${courseApi}/files/move`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              section,
              subdir: currentSub,
              filename: file.name,
              target_book_category: d.bookCategory,
            }),
          });
          toast(`File spostato in "${d.label}".`);
        } else {
          await api(`${courseApi}/files/move`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              section,
              subdir: currentSub,
              filename: file.name,
              target_section: d.section,
              target_subdir: d.subdir,
            }),
          });
          toast(`File spostato in "${sectionLabel(d.section)}${d.subdir ? " › " + d.subdir : ""}".`);
        }
        await loadCourses();
      } catch (err) {
        toast(err.message, "error");
      }
    },
  });
}

function openMoveBookFileModal(course, category, book, courseApi) {
  const fileLabel = book.file_name || book.title || (book.file ? book.file.split("/").pop() : "");
  const destinations = [...collectBookDestinations(), ...collectMoveDestinations(course)];
  openDestinationModal({
    title: "Sposta libro",
    subtitle: fileLabel,
    destinations,
    describeState: (d) => {
      if (d.kind === "book") {
        return d.bookCategory === category
          ? { disabled: true, badge: "Posizione attuale" }
          : { disabled: false, badge: "Libri" };
      }
      return { disabled: false, badge: "" };
    },
    onPick: async (d) => {
      try {
        const payload =
          d.kind === "book"
            ? { category, file: book.file, target_book_category: d.bookCategory }
            : { category, file: book.file, target_section: d.section, target_subdir: d.subdir };
        await api(`${courseApi}/books/move`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        const destLabel =
          d.kind === "book"
            ? d.label
            : `${sectionLabel(d.section)}${d.subdir ? " › " + d.subdir : ""}`;
        toast(`Libro spostato in "${destLabel}".`);
        await loadCourses();
      } catch (err) {
        toast(err.message, "error");
      }
    },
  });
}

function openMoveSubfolderModal(course, section, subdir, courseApi) {
  const parts = subdir.split("/");
  const folderName = parts[parts.length - 1];
  const parentSub = parts.slice(0, -1).join("/");
  openDestinationModal({
    title: "Sposta cartella",
    subtitle: `${sectionLabel(section)} › ${subdir}`,
    destinations: collectMoveDestinations(course),
    describeState: (d) => {
      if (d.section === section && d.subdir === parentSub) {
        return { disabled: true, badge: "Posizione attuale" };
      }
      if (d.section === section && d.subdir === subdir) {
        return { disabled: true, badge: "Cartella selezionata" };
      }
      if (d.section === section && d.subdir.startsWith(subdir + "/")) {
        return { disabled: true, badge: "Sottocartella interna" };
      }
      return { disabled: false, badge: "" };
    },
    onPick: async (d) => {
      try {
        const res = await api(`${courseApi}/subfolders/move`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            source_section: section,
            source_subdir: subdir,
            target_section: d.section,
            target_subdir: d.subdir,
          }),
        });
        if (!res.moved) {
          toast(res.reason || "Nessuno spostamento necessario.");
          return;
        }
        const prefix = `${state.selected}|`;
        state.groupOpen.set(groupKey(prefix, "sec", d.section, ""), true);
        if (d.subdir) {
          const segs = d.subdir.split("/");
          for (let i = 1; i <= segs.length; i += 1) {
            state.groupOpen.set(groupKey(prefix, "sub", d.section, segs.slice(0, i).join("/")), true);
          }
        }
        const movedName = res.to?.name || folderName;
        const destLabel = `${sectionLabel(d.section)}${d.subdir ? " › " + d.subdir : ""}`;
        const renameNote = movedName !== folderName ? ` (rinominata in "${movedName}")` : "";
        toast(`Cartella spostata in "${destLabel}"${renameNote}.`);
        await loadCourses();
      } catch (err) {
        toast(err.message, "error");
      }
    },
  });
}

/* ---------------- Drag & Drop ---------------- */

let activeDrag = null;
let activeDropTarget = null;
let dndExpandTimer = null;
let dndExpandEl = null;

function clearDndExpand() {
  if (dndExpandTimer) {
    clearTimeout(dndExpandTimer);
    dndExpandTimer = null;
  }
  dndExpandEl = null;
}

function setDndHint(text) {
  let el = $("#dnd-hint");
  if (!text) {
    if (el) el.remove();
    return;
  }
  if (!el) {
    el = document.createElement("div");
    el.id = "dnd-hint";
    el.className =
      "rounded-full border border-indigo-200 bg-white px-4 py-2 text-xs font-semibold text-indigo-700 shadow-lg flex items-center gap-2 max-w-[90vw] truncate";
    document.body.appendChild(el);
  }
  el.textContent = text;
}

function clearDropHighlight() {
  if (activeDropTarget) {
    activeDropTarget.classList.remove("drop-target-active");
    activeDropTarget = null;
  }
  clearDndExpand();
  setDndHint("");
}

function resetDragState() {
  clearDropHighlight();
  document.querySelectorAll(".is-dragging").forEach((el) => el.classList.remove("is-dragging"));
  activeDrag = null;
}

function isExternalFileDrag(ev) {
  const types = ev.dataTransfer?.types;
  if (!types) return false;
  return Array.from(types).includes("Files");
}

function describeDropTarget(el) {
  const kind = el?.dataset?.dropKind;
  if (kind === "book") {
    const cat = el.dataset.booksCategory;
    return { kind: "book", category: cat, label: BOOK_CATEGORIES[cat]?.label || cat };
  }
  if (kind === "subfolder") {
    const section = el.dataset.dropSection || "";
    const subdir = el.dataset.dropSubdir || "";
    return {
      kind: "subfolder",
      section,
      subdir,
      label: `${sectionLabel(section)} › ${subdir}`,
    };
  }
  if (kind === "section") {
    const section = el.dataset.dropSection || "";
    return { kind: "section", section, subdir: "", label: sectionLabel(section) };
  }
  return null;
}

function canDropOn(drag, target) {
  if (!drag || !target) return false;
  if (drag.type === "external") return true;
  if (drag.type === "file") {
    if (target.kind === "book") return true;
    return !(target.section === drag.section && (target.subdir || "") === (drag.subdir || ""));
  }
  if (drag.type === "book-file") {
    if (target.kind === "book") return target.category !== drag.category;
    return true;
  }
  if (drag.type === "subfolder") {
    if (target.kind === "book") return false;
    const parts = (drag.subdir || "").split("/");
    const parentSub = parts.slice(0, -1).join("/");
    const targetSub = target.subdir || "";
    if (target.section === drag.section && targetSub === parentSub) return false;
    if (target.section === drag.section && targetSub === drag.subdir) return false;
    if (target.section === drag.section && targetSub.startsWith(drag.subdir + "/")) return false;
    return true;
  }
  return false;
}

function scheduleDndExpand(el) {
  if (!isCollapsibleEl(el) || isCollapsibleOpen(el)) {
    if (dndExpandEl !== el) clearDndExpand();
    return;
  }
  if (dndExpandEl === el) return;
  clearDndExpand();
  dndExpandEl = el;
  dndExpandTimer = setTimeout(() => {
    if (dndExpandEl === el) {
      setCollapsibleOpen(el, true);
    }
    clearDndExpand();
  }, 550);
}

function bindDragAndDrop(course, root, courseApi) {
  // Elementi trascinabili: file, libri con file, sottocartelle
  root.querySelectorAll("[draggable='true'][data-drag-type]").forEach((el) => {
    el.addEventListener("dragstart", (ev) => {
      if (ev.target && ev.target.closest("button, input, label, textarea, select")) {
        ev.preventDefault();
        return;
      }
      const type = el.dataset.dragType;
      if (type === "file") {
        activeDrag = {
          type: "file",
          section: el.dataset.section || "",
          subdir: el.dataset.subdir || "",
          filename: el.dataset.file || "",
          label: el.dataset.file || "",
        };
      } else if (type === "book-file") {
        activeDrag = {
          type: "book-file",
          category: el.dataset.category || "",
          file: el.dataset.file || "",
          label: el.dataset.label || el.dataset.file || "",
        };
      } else if (type === "subfolder") {
        const sub = el.dataset.subdir || "";
        activeDrag = {
          type: "subfolder",
          section: el.dataset.section || "",
          subdir: sub,
          label: sub.split("/").pop() || sub,
        };
      } else {
        return;
      }
      ev.stopPropagation();
      ev.dataTransfer.effectAllowed = "move";
      try {
        ev.dataTransfer.setData("application/x-mybeep-drag", JSON.stringify(activeDrag));
        ev.dataTransfer.setData("text/plain", activeDrag.label);
      } catch (err) {
        /* fallback */
      }
      const visualEl = type === "subfolder" ? el.closest(".subfolder-group, details") || el : el;
      requestAnimationFrame(() => visualEl.classList.add("is-dragging"));
    });

    el.addEventListener("dragend", () => {
      resetDragState();
    });
  });

  // Aree di rilascio: card libri, sezioni, sottocartelle
  const dropZones = root.querySelectorAll("[data-drop-kind]");
  dropZones.forEach((zone) => {
    zone.addEventListener("dragover", (ev) => {
      const drag = activeDrag || (isExternalFileDrag(ev) ? { type: "external" } : null);
      const target = describeDropTarget(zone);
      if (!canDropOn(drag, target)) return;
      ev.preventDefault();
      ev.stopPropagation();
      ev.dataTransfer.dropEffect = drag.type === "external" ? "copy" : "move";

      if (activeDropTarget !== zone) {
        if (activeDropTarget) activeDropTarget.classList.remove("drop-target-active");
        activeDropTarget = zone;
        zone.classList.add("drop-target-active");
      }
      scheduleDndExpand(zone);
      if (drag.type === "external") {
        setDndHint(`Carica file in "${target.label}"`);
      } else {
        setDndHint(`Sposta "${drag.label}" in "${target.label}"`);
      }
    });

    zone.addEventListener("dragleave", (ev) => {
      if (activeDropTarget !== zone) return;
      const related = ev.relatedTarget;
      if (related && zone.contains(related)) return;
      zone.classList.remove("drop-target-active");
      activeDropTarget = null;
      if (dndExpandEl === zone) clearDndExpand();
      setDndHint("");
    });

    zone.addEventListener("drop", async (ev) => {
      const drag = activeDrag || (isExternalFileDrag(ev) ? { type: "external" } : null);
      const target = describeDropTarget(zone);
      if (!canDropOn(drag, target)) {
        resetDragState();
        return;
      }
      ev.preventDefault();
      ev.stopPropagation();
      const droppedFiles = drag.type === "external" ? Array.from(ev.dataTransfer?.files || []) : [];
      resetDragState();

      try {
        if (drag.type === "external") {
          if (!droppedFiles.length) return;
          const form = new FormData();
          for (const file of droppedFiles) form.append("files", file);
          if (target.kind === "book") {
            const res = await api(
              `${courseApi}/books/upload?category=${encodeURIComponent(target.category)}`,
              { method: "POST", body: form }
            );
            toast(`Caricati ${res.uploaded.length} file in "${target.label}".`);
          } else {
            const subQuery = target.subdir ? `&subdir=${encodeURIComponent(target.subdir)}` : "";
            const res = await api(
              `${courseApi}/files/upload?section=${encodeURIComponent(target.section)}${subQuery}`,
              { method: "POST", body: form }
            );
            toast(`Caricati ${res.uploaded.length} file in "${target.label}".`);
          }
          await loadCourses();
          return;
        }

        if (drag.type === "file") {
          const payload =
            target.kind === "book"
              ? {
                  section: drag.section,
                  subdir: drag.subdir,
                  filename: drag.filename,
                  target_book_category: target.category,
                }
              : {
                  section: drag.section,
                  subdir: drag.subdir,
                  filename: drag.filename,
                  target_section: target.section,
                  target_subdir: target.subdir || "",
                };
          await api(`${courseApi}/files/move`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
          toast(`File spostato in "${target.label}".`);
          await loadCourses();
          return;
        }

        if (drag.type === "book-file") {
          const payload =
            target.kind === "book"
              ? { category: drag.category, file: drag.file, target_book_category: target.category }
              : {
                  category: drag.category,
                  file: drag.file,
                  target_section: target.section,
                  target_subdir: target.subdir || "",
                };
          await api(`${courseApi}/books/move`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
          toast(`Libro spostato in "${target.label}".`);
          await loadCourses();
          return;
        }

        if (drag.type === "subfolder") {
          const res = await api(`${courseApi}/subfolders/move`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              source_section: drag.section,
              source_subdir: drag.subdir,
              target_section: target.section,
              target_subdir: target.subdir || "",
            }),
          });
          if (!res.moved) {
            toast(res.reason || "Nessuno spostamento necessario.");
            return;
          }
          const prefix = `${state.selected}|`;
          state.groupOpen.set(groupKey(prefix, "sec", target.section, ""), true);
          if (target.subdir) {
            const segs = target.subdir.split("/");
            for (let i = 1; i <= segs.length; i += 1) {
              state.groupOpen.set(
                groupKey(prefix, "sub", target.section, segs.slice(0, i).join("/")),
                true
              );
            }
          }
          const movedName = res.to?.name || drag.label;
          const renameNote = movedName !== drag.label ? ` (rinominata in "${movedName}")` : "";
          toast(`Cartella spostata in "${target.label}"${renameNote}.`);
          await loadCourses();
        }
      } catch (err) {
        toast(err.message, "error");
      }
    });
  });
}

const POLIMI_ARCHIVE_URL = "https://aunicalogin.polimi.it/aunicalogin/getservizio.xml?id_servizio=2314";
const IS_ANDROID = /Android/i.test(navigator.userAgent || "");

function buildWebexAndroidIntent(httpsUrl) {
  const clean = String(httpsUrl || "").trim();
  const stripped = clean.replace(/^https?:\/\//i, "");
  const fallback = encodeURIComponent(clean);
  return `intent://${stripped}#Intent;scheme=https;package=com.cisco.wx2.android;S.browser_fallback_url=${fallback};end`;
}

function parseAcademicYearStart(ay) {
  const m = String(ay || "").match(/(20\d{2})/);
  return m ? m[1] : "";
}

function defaultRecordingsQuery(course) {
  if (course.recordings_query) return String(course.recordings_query).trim();
  let raw = String(course.title || course.name || "").trim();
  // Rimuove tag tra parentesi quadre ([C.I.], [sezione A], [2025-26], ecc.)
  raw = raw.replace(/\s*\[[^\]]*\]/g, "");
  // Rimuove eventuali "+ Laboratorio ..." o moduli secondari uniti con '+'
  raw = raw.replace(/\s*\+\s*.*$/, "");
  // Rimuove qualificatori tra parentesi tonde che restringono troppo ("(Per Ing. Fisica)", "(Passoni Matteo)", "(E. Rodaro)")
  // ma mantiene "(Modulo 1)", "(Modulo 2)", "(Ingegneria del Software)", "(Progetto di ...)"
  raw = raw.replace(/\s*\(([^)]*)\)\s*$/, (full, inner) => {
    const low = inner.trim().toLowerCase();
    if (/^(modulo\s*\d|progetto\b|ingegneria\s+del\b)/.test(low)) return full;
    return "";
  });
  // Rimuove eventuale lettera di sezione singola in coda (es. "Analisi Matematica III a" -> "Analisi Matematica III")
  raw = raw.replace(/\s+[a-z]$/, "");
  return raw.replace(/\s+/g, " ").trim().toUpperCase();
}

function courseTeacherTokens(course) {
  let raw = String(course.recordings_teacher || course.teacher || "").trim();
  // Se il docente è vuoto ma compare tra parentesi nel titolo (es. "Fisica del Nucleo (Passoni Matteo)"), lo estrae
  if (!raw) {
    const m = String(course.title || course.name || "").match(/\(([^)]+)\)\s*$/);
    if (m) {
      const inner = m[1].trim();
      const low = inner.toLowerCase();
      if (!/^(per\b|modulo\b|progetto\b|ingegneria\b|ing\.)/.test(low)) raw = inner;
    }
  }
  if (!raw) return [];
  return raw
    .split(/[\s,;/]+/)
    .map((t) => t.replace(/^[^A-Za-zÀ-ÖØ-öø-ÿ']+|[^A-Za-zÀ-ÖØ-öø-ÿ']+$/g, ""))
    .filter((t) => t.length >= 3);
}

function matchTeacherInData(course, data) {
  const tokens = courseTeacherTokens(course);
  if (!tokens.length || !data) return "";
  const teachers = data.teachers || [];
  let bestName = "";
  let bestScore = 0;
  for (const t of teachers) {
    const low = String(t.name || "").toLowerCase();
    const hits = tokens.filter((tok) => low.includes(tok.toLowerCase())).length;
    if (hits > bestScore) {
      bestScore = hits;
      bestName = t.name;
    }
  }
  if (bestName) return bestName;
  // Fallback su qualsiasi token che compaia negli item
  for (const tok of tokens) {
    const tl = tok.toLowerCase();
    if ((data.items || []).some((it) => `${it.teacher || ""} ${it.course || ""}`.toLowerCase().includes(tl))) {
      return tok;
    }
  }
  return "";
}

function preferredTeacherSurname(course) {
  const raw = String(course.recordings_teacher || course.teacher || "").trim();
  if (!raw) {
    const tokens = courseTeacherTokens(course);
    return tokens[0] || "";
  }
  const tokens = courseTeacherTokens(course);
  if (!tokens.length) return "";
  // Se tutto MAIUSCOLO (es. "CONTI MONICA", "CERULLO GIULIO NICOLA") il cognome è il primo token;
  // altrimenti (es. "Cecilia Rizzi") proviamo l'ultimo token.
  const isAllUpper = raw === raw.toUpperCase() && raw !== raw.toLowerCase();
  return isAllUpper ? tokens[0] : tokens[tokens.length - 1];
}

function formatAyLabel(yStart) {
  const n = parseInt(yStart, 10);
  if (!Number.isFinite(n)) return "Tutti";
  return `${n}/${String(n + 1).slice(-2)}`;
}

function parsePolimiDate(dateStr) {
  const m = String(dateStr || "").match(/^(\d{2})\/(\d{2})\/(\d{4})(?:\s+(\d{2}):(\d{2}))?/);
  if (!m) return 0;
  return new Date(
    Number(m[3]),
    Number(m[2]) - 1,
    Number(m[1]),
    Number(m[4] || 0),
    Number(m[5] || 0)
  ).getTime();
}

function parsePolimiDuration(durStr) {
  const m = String(durStr || "").match(/(\d+)/);
  return m ? Number(m[1]) : 0;
}

function kindBadgeClass(kind) {
  const k = String(kind || "").toLowerCase();
  if (k.includes("lezione")) return "bg-indigo-50 text-indigo-700 border-indigo-200";
  if (k.includes("esercit")) return "bg-emerald-50 text-emerald-700 border-emerald-200";
  if (k.includes("laborat")) return "bg-violet-50 text-violet-700 border-violet-200";
  return "bg-slate-100 text-slate-600 border-slate-200";
}

function renderPolimiLoginFormHtml({ prefix = "pl", title = "Accedi a PoliMi", subtitle = "" } = {}) {
  return `<div class="rounded-xl border border-slate-200 bg-slate-50 p-4 space-y-3">
    <div class="flex items-start gap-2.5">
      <span class="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-indigo-50 text-indigo-600">${svgIcon("key", "w-4 h-4")}</span>
      <div class="min-w-0">
        <h4 class="text-sm font-bold text-slate-800">${esc(title)}</h4>
        <p class="text-xs text-slate-500 mt-0.5">${esc(subtitle || "Accedi da questo dispositivo: la sessione PoliMi viene salvata sul server e funzionerà subito su PC, tablet e telefono.")}</p>
      </div>
    </div>

    <div id="${prefix}-err" class="hidden rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-medium text-rose-700"></div>

    <form id="${prefix}-cred-form" class="space-y-2.5">
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
        <div>
          <label class="block text-[11px] font-semibold text-slate-500 mb-1">Codice Persona</label>
          <input id="${prefix}-user" type="text" autocomplete="username" inputmode="numeric" placeholder="Es. 10963458" class="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500" required>
        </div>
        <div>
          <label class="block text-[11px] font-semibold text-slate-500 mb-1">Password PoliMi</label>
          <input id="${prefix}-pass" type="password" autocomplete="current-password" placeholder="Password" class="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500" required>
        </div>
      </div>
      <div class="flex items-center justify-between gap-2 flex-wrap pt-0.5">
        <label class="inline-flex items-center gap-2 text-xs text-slate-600 cursor-pointer select-none">
          <input id="${prefix}-remember" type="checkbox" checked class="rounded border-slate-300 text-indigo-600 focus:ring-indigo-500">
          <span>Resta connesso</span>
        </label>
        <div class="flex items-center gap-2 flex-wrap">
          <button id="${prefix}-ff-btn" type="button" class="rounded-lg border border-slate-300 bg-white hover:bg-slate-50 px-3 py-1.5 text-xs font-semibold text-slate-600 transition" title="Se hai già fatto login su Firefox del PC (es. con CIE/SPID), importa i cookie da lì">Importa da Firefox (PC)</button>
          <button id="${prefix}-submit" type="submit" class="rounded-lg bg-indigo-600 hover:bg-indigo-700 px-4 py-1.5 text-xs font-semibold text-white transition">Accedi a PoliMi</button>
        </div>
      </div>
    </form>

    <form id="${prefix}-otp-form" class="hidden space-y-2.5">
      <p id="${prefix}-otp-msg" class="text-xs font-medium text-indigo-700"></p>
      <div class="flex items-center gap-2">
        <input id="${prefix}-otp-input" type="text" inputmode="numeric" autocomplete="one-time-code" placeholder="Codice OTP 2FA" class="flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500" required>
        <button id="${prefix}-otp-submit" type="submit" class="rounded-lg bg-indigo-600 hover:bg-indigo-700 px-4 py-2 text-xs font-semibold text-white transition">Verifica OTP</button>
      </div>
    </form>

    <p class="text-[11px] text-slate-400">Le credenziali vengono usate solo per aprire la sessione PoliMi e non vengono mai salvate su disco.</p>
  </div>`;
}

function bindPolimiLoginForm(root, { prefix = "pl", onSuccess } = {}) {
  const errBox = root.querySelector(`#${prefix}-err`);
  const credForm = root.querySelector(`#${prefix}-cred-form`);
  const otpForm = root.querySelector(`#${prefix}-otp-form`);
  const otpMsg = root.querySelector(`#${prefix}-otp-msg`);
  const otpInput = root.querySelector(`#${prefix}-otp-input`);
  const submitBtn = root.querySelector(`#${prefix}-submit`);
  const otpSubmitBtn = root.querySelector(`#${prefix}-otp-submit`);
  const ffBtn = root.querySelector(`#${prefix}-ff-btn`);
  let pendingToken = null;

  const showErr = (msg) => {
    if (!errBox) return;
    if (!msg) {
      errBox.classList.add("hidden");
      errBox.textContent = "";
    } else {
      errBox.textContent = msg;
      errBox.classList.remove("hidden");
    }
  };

  if (credForm) {
    credForm.onsubmit = async (ev) => {
      ev.preventDefault();
      showErr("");
      const username = (root.querySelector(`#${prefix}-user`)?.value || "").trim();
      const password = root.querySelector(`#${prefix}-pass`)?.value || "";
      const remember = !!root.querySelector(`#${prefix}-remember`)?.checked;
      if (!username || !password) {
        showErr("Inserisci Codice Persona e Password.");
        return;
      }
      submitBtn.disabled = true;
      const oldTxt = submitBtn.textContent;
      submitBtn.textContent = "Accesso…";
      try {
        const res = await api("/api/polimi/login", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ username, password, remember }),
        });
        if (res.status === "otp_required") {
          pendingToken = res.login_token;
          credForm.classList.add("hidden");
          otpForm.classList.remove("hidden");
          if (otpMsg) otpMsg.textContent = res.message || "Inserisci il codice OTP 2FA PoliMi.";
          otpInput?.focus();
          return;
        }
        toast(res.message || "Accesso PoliMi completato!");
        if (onSuccess) onSuccess(res);
      } catch (err) {
        showErr(err.message || "Errore durante l'accesso PoliMi.");
      } finally {
        submitBtn.disabled = false;
        submitBtn.textContent = oldTxt;
      }
    };
  }

  if (otpForm) {
    otpForm.onsubmit = async (ev) => {
      ev.preventDefault();
      showErr("");
      const otp = (otpInput?.value || "").trim();
      if (!otp || !pendingToken) {
        showErr("Inserisci il codice OTP.");
        return;
      }
      otpSubmitBtn.disabled = true;
      const oldTxt = otpSubmitBtn.textContent;
      otpSubmitBtn.textContent = "Verifica…";
      try {
        const res = await api("/api/polimi/login/otp", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ login_token: pendingToken, otp }),
        });
        toast(res.message || "Accesso PoliMi completato!");
        if (onSuccess) onSuccess(res);
      } catch (err) {
        showErr(err.message || "Codice OTP non valido.");
      } finally {
        otpSubmitBtn.disabled = false;
        otpSubmitBtn.textContent = oldTxt;
      }
    };
  }

  if (ffBtn) {
    ffBtn.onclick = async () => {
      showErr("");
      ffBtn.disabled = true;
      const oldTxt = ffBtn.textContent;
      ffBtn.textContent = "Importo…";
      try {
        const res = await api("/api/polimi/login/firefox", { method: "POST" });
        toast(res.message || "Sessione importata da Firefox!");
        if (onSuccess) onSuccess(res);
      } catch (err) {
        showErr(err.message || "Impossibile importare la sessione da Firefox.");
      } finally {
        ffBtn.disabled = false;
        ffBtn.textContent = oldTxt;
      }
    };
  }
}

function openPolimiLoginDialog({ onSuccess } = {}) {
  openDialog(`
    <div class="flex items-center justify-between gap-2 mb-3">
      <h3 class="text-base font-bold text-slate-800">Sessione PoliMi</h3>
      <button id="pld-close" type="button" class="icon-btn" title="Chiudi" aria-label="Chiudi">${svgIcon("x")}</button>
    </div>
    ${renderPolimiLoginFormHtml({ prefix: "pld" })}
  `);
  $("#pld-close").onclick = () => closeDialog(null);
  $("#dialog-overlay").onclick = (ev) => {
    if (ev.target === $("#dialog-overlay")) closeDialog(null);
  };
  bindPolimiLoginForm($("#dialog-box"), {
    prefix: "pld",
    onSuccess: (res) => {
      closeDialog(res);
      if (onSuccess) onSuccess(res);
    },
  });
  $("#pld-user")?.focus();
}

function openRecordingsModal(course, opts = {}) {
  const courseKey = `${course.year_folder}/${course.folder_name}`;
  const savedFilters = opts.ignoreSaved ? null : loadCourseRecordingFilters(courseKey);
  const defaultQuery = defaultRecordingsQuery(course);
  const siteYear = parseAcademicYearStart(course.academic_year) || "2025";
  const initialAa = opts.aa !== undefined ? String(opts.aa) : (savedFilters && savedFilters.aa !== undefined ? savedFilters.aa : siteYear);
  const initialContesto = opts.contesto !== undefined ? String(opts.contesto) : (savedFilters && savedFilters.contesto !== undefined ? savedFilters.contesto : defaultQuery);
  const initialTipologia = savedFilters?.tipologia || "";
  const initialProfFilter = savedFilters?.profFilter || "";
  const initialSort = savedFilters?.sort || "date_desc";
  const initialWbSearch = savedFilters?.wbSearch || "";
  const initialWbKind = savedFilters?.wbKind || "";
  const initialWbSort = savedFilters?.wbSort || "order_desc";
  const hasSavedPolimiFilters = !!(savedFilters && savedFilters.contesto !== undefined);
  const profHint = preferredTeacherSurname(course);
  const archiveUrl = course.recordings_archive_url || POLIMI_ARCHIVE_URL;
  let currentWeBeepUrl = String(course.webeep_recordings_url || "").trim();
  let activeSource =
    opts.source ||
    (savedFilters?.source === "webeep" || savedFilters?.source === "polimi"
      ? savedFilters.source
      : (currentWeBeepUrl ? "webeep" : "polimi"));

  activeRecordingsCourseKey = courseKey;
  saveDeviceViewState();

  const allYearOptions = [
    { v: "", l: "Tutti gli anni" },
    { v: "2026", l: "2026 / 27" },
    { v: "2025", l: "2025 / 26" },
    { v: "2024", l: "2024 / 25" },
    { v: "2023", l: "2023 / 24" },
    { v: "2022", l: "2022 / 23" },
    { v: "2021", l: "2021 / 22" },
    { v: "2020", l: "2020 / 21" },
  ];

  openModal(`
    <div class="flex items-start justify-between gap-3">
      <div class="flex items-center gap-2.5 min-w-0">
        <span class="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-sky-100 text-sky-700">${svgIcon("video", "w-5 h-5")}</span>
        <div class="min-w-0">
          <h3 class="text-lg font-bold text-slate-800 truncate">Registrazioni — ${esc(course.title)}</h3>
          <p id="rec-subtitle" class="text-xs text-slate-400"></p>
        </div>
      </div>
      <div class="flex items-center gap-1.5 shrink-0">
        <button id="rec-login-btn" type="button" class="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-100 hover:text-indigo-600 transition" title="Accedi o rinnova la sessione PoliMi da questo dispositivo">
          ${svgIcon("key", "w-3.5 h-3.5")}<span class="hidden sm:inline">Login PoliMi</span>
        </button>
        <a id="rec-ext-link" href="${esc(currentWeBeepUrl && activeSource === "webeep" ? currentWeBeepUrl : archiveUrl)}" target="_blank" rel="noopener" class="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-100 hover:text-indigo-600 transition" title="Apri la pagina originale">
          <span id="rec-ext-label" class="hidden sm:inline">${activeSource === "webeep" && currentWeBeepUrl ? "WeBeep" : "PoliMi"}</span>${svgIcon("external-link", "w-3.5 h-3.5")}
        </a>
        <button id="rec-close" type="button" class="icon-btn" title="Chiudi" aria-label="Chiudi">${svgIcon("x")}</button>
      </div>
    </div>

    <div class="mt-3 flex items-center gap-1.5 rounded-xl border border-slate-200 bg-slate-100 p-1">
      <button id="rec-tab-webeep" type="button" class="flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition">
        <span>WeBeep</span>
        <span id="rec-tab-webeep-dot" class="${currentWeBeepUrl ? "" : "hidden "}inline-block w-1.5 h-1.5 rounded-full bg-emerald-500"></span>
      </button>
      <button id="rec-tab-polimi" type="button" class="flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition">
        <span>Archivio PoliMi</span>
      </button>
    </div>

    <!-- Pannello WeBeep -->
    <div id="rec-webeep-panel" class="${activeSource === "webeep" ? "" : "hidden"} mt-3 space-y-3">
      <form id="rec-wb-url-form" class="${currentWeBeepUrl ? "hidden " : ""}rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-2">
        <div class="flex items-center justify-between gap-2">
          <label for="rec-wb-url-input" class="block text-xs font-semibold text-slate-600">Link sezione Registrazioni su WeBeep</label>
          <button id="rec-wb-url-cancel" type="button" class="${currentWeBeepUrl ? "" : "hidden "}text-xs font-semibold text-slate-400 hover:text-slate-600">Annulla</button>
        </div>
        <div class="flex flex-col sm:flex-row gap-2">
          <input id="rec-wb-url-input" type="url" value="${esc(currentWeBeepUrl)}" placeholder="https://webeep.polimi.it/course/section.php?id=..." class="flex-1 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-sky-500">
          <div class="flex items-center gap-1.5 shrink-0">
            <button id="rec-wb-url-save" type="submit" class="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 hover:bg-sky-700 text-white text-xs font-semibold px-3.5 py-2 transition">Salva e carica</button>
            <button id="rec-wb-url-clear" type="button" class="${currentWeBeepUrl ? "" : "hidden "}rounded-lg border border-rose-200 bg-rose-50 hover:bg-rose-100 text-rose-600 text-xs font-semibold px-2.5 py-2 transition" title="Rimuovi link WeBeep">Rimuovi</button>
          </div>
        </div>
        <p class="text-[11px] text-slate-400">Incolla l'URL della sezione Registrazioni del corso su WeBeep (es. <code>https://webeep.polimi.it/course/section.php?id=120084</code>): verrà salvato per questo corso.</p>
      </form>

      <div id="rec-wb-bar" class="${currentWeBeepUrl ? "" : "hidden "}space-y-2">
        <div class="flex flex-wrap items-center gap-2">
          <div class="relative flex-1 min-w-[180px]">
            <input id="rec-wb-search" type="search" value="${esc(initialWbSearch)}" placeholder="Cerca lezione, esercitazione o data…" class="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-sky-500">
          </div>
          <div class="w-36 shrink-0">
            <select id="rec-wb-kind" aria-label="Tipo registrazione WeBeep" class="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-sky-500">
              <option value="" ${initialWbKind === "" ? "selected" : ""}>Tutte</option>
              <option value="Lezione" ${initialWbKind === "Lezione" ? "selected" : ""}>Lezione</option>
              <option value="Esercitazione" ${initialWbKind === "Esercitazione" ? "selected" : ""}>Esercitazione</option>
              <option value="Laboratorio" ${initialWbKind === "Laboratorio" ? "selected" : ""}>Laboratorio</option>
            </select>
          </div>
          <div class="w-52 shrink-0">
            <select id="rec-wb-sort" aria-label="Ordina registrazioni WeBeep" class="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-sky-500">
              <option value="order_desc" ${initialWbSort === "order_desc" ? "selected" : ""}>Più recenti prima</option>
              <option value="order_asc" ${initialWbSort === "order_asc" ? "selected" : ""}>Dalla prima lezione</option>
              <option value="date_desc" ${initialWbSort === "date_desc" ? "selected" : ""}>Data: più recenti prima</option>
              <option value="date_asc" ${initialWbSort === "date_asc" ? "selected" : ""}>Data: dalla prima</option>
            </select>
          </div>
          <button id="rec-wb-refresh" type="button" class="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 hover:bg-slate-100 px-2.5 py-2 text-xs font-semibold text-slate-600 transition" title="Ricarica le registrazioni da WeBeep">${svgIcon("refresh", "w-3.5 h-3.5")}<span class="hidden sm:inline">Aggiorna</span></button>
          <button id="rec-wb-edit-url" type="button" class="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-slate-50 hover:bg-slate-100 px-2.5 py-2 text-xs font-semibold text-slate-500 hover:text-slate-700 transition" title="Modifica link sezione WeBeep">${svgIcon("pencil", "w-3.5 h-3.5")}</button>
          <span id="rec-wb-count" class="text-xs font-semibold text-slate-500"></span>
        </div>
      </div>

      <div id="rec-wb-results" class="space-y-2 max-h-[52vh] overflow-y-auto pr-0.5"></div>
    </div>

    <!-- Pannello Archivio PoliMi -->
    <div id="rec-polimi-panel" class="${activeSource === "polimi" ? "" : "hidden"} mt-3">
      <form id="rec-search-form" class="rounded-xl border border-slate-200 bg-slate-50 p-3 space-y-2.5">
        <div class="grid grid-cols-1 sm:grid-cols-12 gap-2">
          <div class="sm:col-span-6">
            <label class="block text-[11px] font-semibold text-slate-500 mb-1">Corso (filtro PoliMi)</label>
            <input id="rec-contesto" type="text" value="${esc(initialContesto)}" placeholder="Es. ANALISI MATEMATICA 1" class="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-sky-500">
          </div>
          <div class="sm:col-span-3">
            <label class="block text-[11px] font-semibold text-slate-500 mb-1">Anno Accademico</label>
            <select id="rec-aa" class="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-sky-500">
              ${allYearOptions.map((o) => `<option value="${o.v}" ${o.v === initialAa ? "selected" : ""}>${o.l}</option>`).join("")}
            </select>
          </div>
          <div class="sm:col-span-3 flex items-end gap-1.5">
            <div class="flex-1 min-w-0">
              <label class="block text-[11px] font-semibold text-slate-500 mb-1">Tipo</label>
              <select id="rec-tipologia" class="w-full rounded-lg border border-slate-300 bg-white px-2 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-sky-500">
                <option value="" ${initialTipologia === "" ? "selected" : ""}>Tutte</option>
                <option value="LE" ${initialTipologia === "LE" ? "selected" : ""}>Lezione</option>
                <option value="ES" ${initialTipologia === "ES" ? "selected" : ""}>Esercitazione</option>
                <option value="LA" ${initialTipologia === "LA" ? "selected" : ""}>Laboratorio</option>
                <option value="OT" ${initialTipologia === "OT" ? "selected" : ""}>Altro</option>
              </select>
            </div>
            <button id="rec-submit" type="submit" class="shrink-0 inline-flex items-center gap-1.5 rounded-lg bg-sky-600 hover:bg-sky-700 text-white text-sm font-semibold px-3.5 py-2 transition">
              ${svgIcon("search", "w-4 h-4")}<span>Cerca</span>
            </button>
          </div>
        </div>
      </form>

      <div id="rec-local-bar" class="hidden mt-3 space-y-2">
        <div class="flex flex-wrap items-center gap-2">
          <div class="relative flex-1 min-w-[200px]">
            <input id="rec-prof-filter" type="search" value="${esc(initialProfFilter)}" placeholder="Filtra per nome professore o argomento…" class="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500">
          </div>
          <div class="w-52 shrink-0">
            <select id="rec-sort" aria-label="Ordina registrazioni" class="w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-indigo-500">
              <option value="date_desc" ${initialSort === "date_desc" ? "selected" : ""}>Data: più recenti prima</option>
              <option value="date_asc" ${initialSort === "date_asc" ? "selected" : ""}>Data: dalla prima lezione</option>
              <option value="dur_desc" ${initialSort === "dur_desc" ? "selected" : ""}>Durata: più lunghe prima</option>
              <option value="dur_asc" ${initialSort === "dur_asc" ? "selected" : ""}>Durata: più brevi prima</option>
            </select>
          </div>
          <button id="rec-reset-filters" type="button" class="rounded-lg border border-slate-200 bg-slate-50 hover:bg-slate-100 px-2.5 py-2 text-xs font-semibold text-slate-500 hover:text-slate-700 transition" title="Ripristina i filtri predefiniti del corso">Reset</button>
          <span id="rec-count-label" class="text-xs font-semibold text-slate-500"></span>
        </div>
        <div id="rec-teacher-chips" class="flex flex-wrap gap-1.5"></div>
        <div id="rec-trunc-banner" class="hidden rounded-xl border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800 flex items-center justify-between gap-2 flex-wrap"></div>
      </div>

      <div id="rec-results" class="mt-3 space-y-2 max-h-[52vh] overflow-y-auto pr-0.5"></div>
    </div>
  `, { wide: true });

  $("#rec-close").onclick = closeModal;
  $("#modal-overlay").onclick = (ev) => {
    if (ev.target === $("#modal-overlay")) closeModal();
  };

  let lastData = null;
  let lastWeBeepData = null;
  let polimiLoaded = false;
  let webeepLoaded = false;
  let requestSeq = 0;
  let wbRequestSeq = 0;

  const persistCurrentFilters = () => {
    saveCourseRecordingFilters(courseKey, {
      source: activeSource,
      contesto: ($("#rec-contesto")?.value || "").trim(),
      aa: $("#rec-aa")?.value || "",
      tipologia: $("#rec-tipologia")?.value || "",
      profFilter: ($("#rec-prof-filter")?.value || "").trim(),
      sort: $("#rec-sort")?.value || "date_desc",
      wbSearch: ($("#rec-wb-search")?.value || "").trim(),
      wbKind: $("#rec-wb-kind")?.value || "",
      wbSort: $("#rec-wb-sort")?.value || "order_desc",
    });
  };

  const bindAndroidPlayButtons = (container, onRelogin) => {
    if (!IS_ANDROID || !container) return;
    container.querySelectorAll(".rec-android-play").forEach((btn) => {
      btn.onclick = async () => {
        const directUrl = btn.dataset.directUrl || "";
        const directProv = btn.dataset.provider || "";
        const basePlayUrl = btn.dataset.playUrl || "";
        activeRecordingsCourseKey = courseKey;
        persistCurrentFilters();
        saveDeviceViewState();
        if (directUrl) {
          if (directProv === "webex") {
            window.location.href = buildWebexAndroidIntent(directUrl);
          } else {
            const opened = window.open(directUrl, "_blank", "noopener");
            if (!opened) window.location.href = directUrl;
          }
          return;
        }
        if (!basePlayUrl) return;
        const prevHtml = btn.innerHTML;
        btn.disabled = true;
        btn.textContent = "Apro…";
        try {
          const sep = basePlayUrl.includes("?") ? "&" : "?";
          const res = await api(`${basePlayUrl}${sep}format=json`);
          if (res.provider === "webex" && res.url) {
            window.location.href = buildWebexAndroidIntent(res.url);
          } else if (res.url) {
            const opened = window.open(res.url, "_blank", "noopener");
            if (!opened) window.location.href = res.url;
          }
        } catch (err) {
          if (err.status === 401) {
            openPolimiLoginDialog({ onSuccess: onRelogin });
          } else {
            toast(err.message, "error");
          }
        } finally {
          btn.disabled = false;
          btn.innerHTML = prevHtml;
        }
      };
    });
  };

  const updateTabUi = () => {
    const wbTab = $("#rec-tab-webeep");
    const pmTab = $("#rec-tab-polimi");
    const wbPanel = $("#rec-webeep-panel");
    const pmPanel = $("#rec-polimi-panel");
    const sub = $("#rec-subtitle");
    const extLink = $("#rec-ext-link");
    const extLabel = $("#rec-ext-label");
    const wbDot = $("#rec-tab-webeep-dot");
    const isWb = activeSource === "webeep";

    const activeCls = "bg-white text-sky-700 shadow-sm border border-slate-200/80";
    const idleCls = "text-slate-500 hover:text-slate-700 border border-transparent";
    if (wbTab) wbTab.className = `flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${isWb ? activeCls : idleCls}`;
    if (pmTab) pmTab.className = `flex-1 inline-flex items-center justify-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition ${!isWb ? activeCls : idleCls}`;
    if (wbPanel) wbPanel.classList.toggle("hidden", !isWb);
    if (pmPanel) pmPanel.classList.toggle("hidden", isWb);
    if (wbDot) wbDot.classList.toggle("hidden", !currentWeBeepUrl);
    if (sub) {
      sub.textContent = isWb
        ? (currentWeBeepUrl
            ? "Sezione registrazioni WeBeep (aggiornata in tempo reale)"
            : "Collega una sezione WeBeep per vedere le registrazioni del corso")
        : "Archivio registrazioni didattica PoliMi (filtri memorizzati per questo corso)";
    }
    if (extLink && extLabel) {
      if (isWb && currentWeBeepUrl) {
        extLink.href = currentWeBeepUrl;
        extLabel.textContent = "WeBeep";
      } else {
        extLink.href = archiveUrl;
        extLabel.textContent = "PoliMi";
      }
    }
  };

  /* ---- WeBeep recordings logic ---- */

  const renderWeBeepResults = () => {
    const box = $("#rec-wb-results");
    const bar = $("#rec-wb-bar");
    const countEl = $("#rec-wb-count");
    if (!box) return;
    if (!currentWeBeepUrl) {
      bar?.classList.add("hidden");
      box.innerHTML = `<div class="rounded-xl border border-dashed border-slate-200 px-4 py-8 text-center">
        <p class="text-sm font-semibold text-slate-600">Nessuna sezione WeBeep collegata a questo corso.</p>
        <p class="text-xs text-slate-400 mt-1">Incolla qui sopra il link della sezione "Registrazioni" di WeBeep per vederle direttamente da MyBeep.</p>
      </div>`;
      return;
    }
    if (!lastWeBeepData) return;

    const allItems = lastWeBeepData.items || [];
    if (!allItems.length) {
      bar?.classList.remove("hidden");
      if (countEl) countEl.textContent = "0 registrazioni";
      box.innerHTML = `<div class="rounded-xl border border-dashed border-slate-200 px-4 py-8 text-center">
        <p class="text-sm font-semibold text-slate-600">Nessuna registrazione trovata in questa sezione WeBeep.</p>
        <p class="text-xs text-slate-400 mt-1">Verifica che il link punti alla sezione con gli URL delle registrazioni o apri la pagina su WeBeep.</p>
      </div>`;
      return;
    }

    bar?.classList.remove("hidden");
    const q = ($("#rec-wb-search")?.value || "").trim().toLowerCase();
    const kindFilter = $("#rec-wb-kind")?.value || "";
    const sortMode = $("#rec-wb-sort")?.value || "order_desc";

    const filtered = allItems
      .filter((it) => {
        if (kindFilter && (it.kind || "") !== kindFilter) return false;
        if (q) {
          const hay = `${it.topic || ""} ${it.date || ""} ${it.kind || ""} ${it.teacher || ""}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      })
      .sort((a, b) => {
        if (sortMode === "order_asc") return (a.order || 0) - (b.order || 0);
        if (sortMode === "date_desc") {
          const diff = parsePolimiDate(b.date) - parsePolimiDate(a.date);
          return diff !== 0 ? diff : (b.order || 0) - (a.order || 0);
        }
        if (sortMode === "date_asc") {
          const da = parsePolimiDate(a.date) || Number.MAX_SAFE_INTEGER;
          const db = parsePolimiDate(b.date) || Number.MAX_SAFE_INTEGER;
          const diff = da - db;
          return diff !== 0 ? diff : (a.order || 0) - (b.order || 0);
        }
        return (b.order || 0) - (a.order || 0);
      });

    if (countEl) {
      countEl.textContent =
        q || kindFilter
          ? `${filtered.length} di ${allItems.length} registrazioni`
          : `${allItems.length} registrazioni`;
    }

    if (!filtered.length) {
      box.innerHTML = `<div class="rounded-xl border border-dashed border-slate-200 px-4 py-6 text-center text-sm text-slate-500">
        Nessuna registrazione corrisponde ai filtri selezionati.
        <button type="button" id="rec-wb-clear-filter" class="ml-2 text-indigo-600 font-semibold hover:underline">Mostra tutte (${allItems.length})</button>
      </div>`;
      const clr = $("#rec-wb-clear-filter");
      if (clr) {
        clr.onclick = () => {
          $("#rec-wb-search").value = "";
          $("#rec-wb-kind").value = "";
          $("#rec-wb-kind")._customSelect?.refresh();
          persistCurrentFilters();
          renderWeBeepResults();
        };
      }
      return;
    }

    box.innerHTML = filtered
      .map((it) => {
        const playUrl = it.mod_id
          ? `/api/webeep/recordings/play?mod_id=${encodeURIComponent(it.mod_id)}`
          : (it.direct_url || it.webeep_url || "#");
        const title = it.topic || "Registrazione lezione";
        const actionHtml = IS_ANDROID
          ? `<div class="shrink-0 flex items-center gap-1">
              <button type="button" class="rec-android-play inline-flex items-center gap-1.5 rounded-lg bg-sky-600 hover:bg-sky-700 text-white text-xs font-semibold px-3 py-2 transition" ${
                it.mod_id
                  ? `data-play-url="${esc(playUrl)}"`
                  : `data-direct-url="${esc(it.direct_url || playUrl)}" data-provider="${esc(it.provider || "other")}"`
              } title="Apri nell'app Webex (o player video)">
                ${svgIcon("video", "w-3.5 h-3.5")}<span>Guarda</span>
              </button>
              <a href="${esc(playUrl)}" target="_blank" rel="noopener" class="rec-browser-play icon-btn border border-slate-200" title="Apri nel browser" aria-label="Apri nel browser">${svgIcon("external-link", "w-3.5 h-3.5")}</a>
            </div>`
          : `<a href="${esc(playUrl)}" target="_blank" rel="noopener" class="rec-browser-play shrink-0 inline-flex items-center gap-1.5 rounded-lg bg-sky-600 hover:bg-sky-700 text-white text-xs font-semibold px-3 py-2 transition">
              ${svgIcon("video", "w-3.5 h-3.5")}<span>Guarda</span>
            </a>`;
        return `<div class="flex items-start justify-between gap-3 rounded-xl border border-slate-200/80 bg-white px-3.5 py-2.5 hover:border-sky-200 hover:shadow-sm transition">
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-1.5 text-[11px]">
              ${it.date ? `<span class="font-semibold text-slate-600 tabular-nums">${esc(it.date)}</span>` : `<span class="font-semibold text-slate-400 tabular-nums">#${it.order}</span>`}
              ${it.academic_year ? `<span class="rounded-full bg-slate-100 px-2 py-0.5 font-medium text-slate-500">${esc(it.academic_year)}</span>` : ""}
              ${it.kind ? `<span class="rounded-full border px-2 py-0.5 font-semibold ${kindBadgeClass(it.kind)}">${esc(it.kind)}</span>` : ""}
              <span class="rounded-full border border-sky-200 bg-sky-50 px-2 py-0.5 font-medium text-sky-700">WeBeep</span>
            </div>
            <div class="mt-1 text-sm font-semibold text-slate-800 break-words leading-snug">${esc(title)}</div>
            ${it.course ? `<div class="mt-0.5 text-[11px] text-slate-400 truncate" title="${esc(it.course)}">${esc(it.course)}</div>` : ""}
          </div>
          ${actionHtml}
        </div>`;
      })
      .join("");

    box.querySelectorAll(".rec-browser-play").forEach((link) => {
      link.addEventListener("click", () => {
        activeRecordingsCourseKey = courseKey;
        persistCurrentFilters();
        saveDeviceViewState();
      });
    });

    bindAndroidPlayButtons(box, () => void loadWeBeepRecordings({ force: true }));
  };

  const loadWeBeepRecordings = async ({ force = false } = {}) => {
    if (!currentWeBeepUrl) {
      renderWeBeepResults();
      return;
    }
    if (webeepLoaded && !force && lastWeBeepData) {
      renderWeBeepResults();
      return;
    }
    const seq = ++wbRequestSeq;
    const box = $("#rec-wb-results");
    const refreshBtn = $("#rec-wb-refresh");
    if (refreshBtn) refreshBtn.disabled = true;
    if (box) {
      box.innerHTML = `<div class="rounded-xl border border-slate-200 bg-slate-50 px-4 py-8 text-center text-sm text-slate-500">
        Caricamento registrazioni da WeBeep in corso…
      </div>`;
    }
    try {
      const qs = new URLSearchParams({
        url: currentWeBeepUrl,
        academic_year: String(course.academic_year || ""),
      });
      const data = await api(`/api/webeep/recordings?${qs.toString()}`);
      if (seq !== wbRequestSeq) return;
      lastWeBeepData = data;
      webeepLoaded = true;
      renderWeBeepResults();
    } catch (err) {
      if (seq !== wbRequestSeq) return;
      if (box) {
        if (err.status === 401) {
          box.innerHTML = renderPolimiLoginFormHtml({
            prefix: "rec-wb-pl",
            title: "Sessione PoliMi / WeBeep scaduta — Accedi da qui",
            subtitle: "Inserisci le credenziali PoliMi (anche da tablet o telefono): la sessione verrà condivisa subito con WeBeep e Archivio PoliMi.",
          });
          bindPolimiLoginForm(box, {
            prefix: "rec-wb-pl",
            onSuccess: () => void loadWeBeepRecordings({ force: true }),
          });
          box.querySelector("#rec-wb-pl-user")?.focus();
        } else {
          box.innerHTML = `<div class="rounded-xl border border-rose-200 bg-rose-50 px-4 py-4 text-sm text-rose-700">
            <p class="font-semibold">Impossibile leggere le registrazioni da WeBeep</p>
            <p class="text-xs mt-1">${esc(err.message)}</p>
            <div class="flex flex-wrap gap-2 mt-3">
              <button type="button" id="rec-wb-err-retry" class="inline-flex items-center gap-1 rounded-lg bg-sky-600 hover:bg-sky-700 px-3 py-1.5 text-xs font-semibold text-white">Riprova</button>
              <button type="button" id="rec-wb-err-login" class="inline-flex items-center gap-1 rounded-lg bg-indigo-600 hover:bg-indigo-700 px-3 py-1.5 text-xs font-semibold text-white">Accedi a PoliMi</button>
              <a href="${esc(currentWeBeepUrl)}" target="_blank" rel="noopener" class="inline-flex items-center gap-1 rounded-lg bg-white border border-rose-200 px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100">Apri su WeBeep ${svgIcon("external-link", "w-3.5 h-3.5")}</a>
            </div>
          </div>`;
          const retryBtn = $("#rec-wb-err-retry");
          if (retryBtn) retryBtn.onclick = () => void loadWeBeepRecordings({ force: true });
          const errLoginBtn = $("#rec-wb-err-login");
          if (errLoginBtn) {
            errLoginBtn.onclick = () =>
              openPolimiLoginDialog({ onSuccess: () => void loadWeBeepRecordings({ force: true }) });
          }
        }
      }
    } finally {
      if (refreshBtn) refreshBtn.disabled = false;
    }
  };

  /* ---- PoliMi Archive recordings logic ---- */

  const renderResults = () => {
    const box = $("#rec-results");
    const localBar = $("#rec-local-bar");
    const chipsBox = $("#rec-teacher-chips");
    const truncBanner = $("#rec-trunc-banner");
    const countLabel = $("#rec-count-label");
    if (!box || !lastData) return;

    const allItems = lastData.items || [];
    const curAa = lastData.filters?.aa || "";
    const curContesto = lastData.filters?.contesto || "";

    if (!allItems.length) {
      localBar.classList.add("hidden");
      const prevYear = curAa && /^\d{4}$/.test(curAa) && Number(curAa) > 2020 ? String(Number(curAa) - 1) : "";
      box.innerHTML = `<div class="rounded-xl border border-dashed border-slate-200 px-4 py-8 text-center">
        <p class="text-sm font-semibold text-slate-600">Nessuna registrazione trovata su PoliMi per questi filtri.</p>
        <p class="text-xs text-slate-400 mt-1">Prova a cambiare anno accademico, ad accorciare il nome del corso o controlla la scheda <strong>WeBeep</strong>.</p>
        <div class="mt-3 flex flex-wrap items-center justify-center gap-2">
          ${prevYear ? `<button type="button" id="rec-try-prev" class="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 hover:bg-sky-700 text-white text-xs font-semibold px-3 py-2 transition">Cerca nell'A.A. ${formatAyLabel(prevYear)}</button>` : ""}
          <button type="button" id="rec-switch-webeep" class="inline-flex items-center gap-1.5 rounded-lg border border-sky-200 bg-sky-50 hover:bg-sky-100 text-sky-700 text-xs font-semibold px-3 py-2 transition">${currentWeBeepUrl ? "Vai alle registrazioni WeBeep" : "Collega sezione WeBeep"}</button>
        </div>
      </div>`;
      const prevBtn = $("#rec-try-prev");
      if (prevBtn) {
        prevBtn.onclick = () => {
          $("#rec-aa").value = prevYear;
          $("#rec-aa")._customSelect?.refresh();
          persistCurrentFilters();
          void runSearch({ applyInitialProf: true });
        };
      }
      const swBtn = $("#rec-switch-webeep");
      if (swBtn) {
        swBtn.onclick = () => switchSource("webeep");
      }
      return;
    }

    localBar.classList.remove("hidden");
    const q = ($("#rec-prof-filter")?.value || "").trim().toLowerCase();
    const sortMode = $("#rec-sort")?.value || "date_desc";
    const filtered = (q
      ? allItems.filter((it) =>
          `${it.teacher || ""} ${it.course || ""} ${it.topic || ""} ${it.kind || ""} ${it.date || ""}`
            .toLowerCase()
            .includes(q)
        )
      : allItems.slice()
    ).sort((a, b) => {
      if (sortMode === "date_asc") return parsePolimiDate(a.date) - parsePolimiDate(b.date);
      if (sortMode === "dur_desc") return parsePolimiDuration(b.duration) - parsePolimiDuration(a.duration);
      if (sortMode === "dur_asc") return parsePolimiDuration(a.duration) - parsePolimiDuration(b.duration);
      return parsePolimiDate(b.date) - parsePolimiDate(a.date);
    });

    countLabel.textContent = q
      ? `${filtered.length} di ${allItems.length} registrazioni`
      : `${allItems.length} registrazioni`;

    // Professor chips
    const teachers = lastData.teachers || [];
    if (teachers.length > 1 || (teachers.length === 1 && q)) {
      const chipBtns = [
        `<button type="button" class="rec-prof-chip rounded-full border px-2.5 py-0.5 text-[11px] font-semibold transition ${
          !q ? "border-indigo-300 bg-indigo-50 text-indigo-700" : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
        }" data-prof="">Tutti (${allItems.length})</button>`,
        ...teachers.slice(0, 12).map((t) => {
          const active = q && t.name.toLowerCase().includes(q);
          return `<button type="button" class="rec-prof-chip rounded-full border px-2.5 py-0.5 text-[11px] font-semibold transition ${
            active ? "border-indigo-300 bg-indigo-50 text-indigo-700" : "border-slate-200 bg-white text-slate-600 hover:bg-slate-50"
          }" data-prof="${esc(t.name)}">${esc(t.name)} (${t.count})</button>`;
        }),
      ];
      chipsBox.innerHTML = chipBtns.join("");
      chipsBox.querySelectorAll(".rec-prof-chip").forEach((chip) => {
        chip.onclick = () => {
          $("#rec-prof-filter").value = chip.dataset.prof || "";
          persistCurrentFilters();
          renderResults();
        };
      });
    } else {
      chipsBox.innerHTML = "";
    }

    // Truncation banner with 1-click PoliMi server-side narrow by prof
    if (lastData.truncated) {
      const narrowTarget = ($("#rec-prof-filter")?.value || "").trim() || profHint;
      const surname = narrowTarget.split(/\s+/).filter((p) => p.length >= 3)[0] || narrowTarget;
      const canNarrow = surname && !curContesto.toLowerCase().includes(surname.toLowerCase());
      truncBanner.classList.remove("hidden");
      truncBanner.innerHTML = `
        <span>PoliMi mostra al massimo 100 risultati per ricerca: alcuni video potrebbero essere esclusi.</span>
        ${canNarrow ? `<button type="button" id="rec-narrow-prof" class="shrink-0 rounded-lg bg-amber-600 hover:bg-amber-700 text-white font-semibold px-2.5 py-1 transition">Restringi su PoliMi a "${esc(surname)}"</button>` : ""}
      `;
      const narrowBtn = $("#rec-narrow-prof");
      if (narrowBtn) {
        narrowBtn.onclick = () => {
          const base = curContesto.replace(/\s*\([^)]*$/, "").trim();
          $("#rec-contesto").value = base ? `${base} (${surname.toUpperCase()}` : surname.toUpperCase();
          $("#rec-prof-filter").value = "";
          persistCurrentFilters();
          void runSearch({ applyInitialProf: false });
        };
      }
    } else {
      truncBanner.classList.add("hidden");
      truncBanner.innerHTML = "";
    }

    if (!filtered.length) {
      box.innerHTML = `<div class="rounded-xl border border-dashed border-slate-200 px-4 py-6 text-center text-sm text-slate-500">
        Nessuna registrazione corrisponde a "<strong>${esc(q)}</strong>".
        <button type="button" id="rec-clear-local" class="ml-2 text-indigo-600 font-semibold hover:underline">Mostra tutte (${allItems.length})</button>
      </div>`;
      const clr = $("#rec-clear-local");
      if (clr) {
        clr.onclick = () => {
          $("#rec-prof-filter").value = "";
          persistCurrentFilters();
          renderResults();
        };
      }
      return;
    }

    box.innerHTML = filtered
      .map((it) => {
        const playUrl = `/api/polimi/recordings/play?transfer_id=${encodeURIComponent(it.transfer_id)}&aa=${encodeURIComponent(curAa)}&contesto=${encodeURIComponent(curContesto)}`;
        const title = it.topic || it.course || "Registrazione lezione";
        const actionHtml = IS_ANDROID
          ? `<div class="shrink-0 flex items-center gap-1">
              <button type="button" class="rec-android-play inline-flex items-center gap-1.5 rounded-lg bg-sky-600 hover:bg-sky-700 text-white text-xs font-semibold px-3 py-2 transition" data-play-url="${esc(playUrl)}" title="Apri nell'app Webex (o player video)">
                ${svgIcon("video", "w-3.5 h-3.5")}<span>Guarda</span>
              </button>
              <a href="${playUrl}" target="_blank" rel="noopener" class="rec-browser-play icon-btn border border-slate-200" title="Apri nel browser" aria-label="Apri nel browser">${svgIcon("external-link", "w-3.5 h-3.5")}</a>
            </div>`
          : `<a href="${playUrl}" target="_blank" rel="noopener" class="rec-browser-play shrink-0 inline-flex items-center gap-1.5 rounded-lg bg-sky-600 hover:bg-sky-700 text-white text-xs font-semibold px-3 py-2 transition">
              ${svgIcon("video", "w-3.5 h-3.5")}<span>Guarda</span>
            </a>`;
        return `<div class="flex items-start justify-between gap-3 rounded-xl border border-slate-200/80 bg-white px-3.5 py-2.5 hover:border-sky-200 hover:shadow-sm transition">
          <div class="min-w-0 flex-1">
            <div class="flex flex-wrap items-center gap-1.5 text-[11px]">
              ${it.date ? `<span class="font-semibold text-slate-600 tabular-nums">${esc(it.date)}</span>` : ""}
              ${it.academic_year ? `<span class="rounded-full bg-slate-100 px-2 py-0.5 font-medium text-slate-500">${esc(it.academic_year)}</span>` : ""}
              ${it.kind ? `<span class="rounded-full border px-2 py-0.5 font-semibold ${kindBadgeClass(it.kind)}">${esc(it.kind)}</span>` : ""}
              ${it.duration ? `<span class="text-slate-400">· ${esc(it.duration)}</span>` : ""}
            </div>
            <div class="mt-1 text-sm font-semibold text-slate-800 break-words leading-snug">${esc(title)}</div>
            <div class="mt-0.5 text-[11px] text-slate-400 truncate" title="${esc(it.course || "")}">${esc(it.course || "")}</div>
          </div>
          ${actionHtml}
        </div>`;
      })
      .join("");

    box.querySelectorAll(".rec-browser-play").forEach((link) => {
      link.addEventListener("click", () => {
        activeRecordingsCourseKey = courseKey;
        persistCurrentFilters();
        saveDeviceViewState();
      });
    });

    bindAndroidPlayButtons(box, () => void runSearch({ applyInitialProf: false }));
  };

  const runSearch = async ({ applyInitialProf = false } = {}) => {
    const seq = ++requestSeq;
    const contesto = ($("#rec-contesto")?.value || "").trim();
    const aa = $("#rec-aa")?.value || "";
    const tipologia = $("#rec-tipologia")?.value || "";
    const box = $("#rec-results");
    const submitBtn = $("#rec-submit");
    if (submitBtn) submitBtn.disabled = true;
    if (box) {
      box.innerHTML = `<div class="rounded-xl border border-slate-200 bg-slate-50 px-4 py-8 text-center text-sm text-slate-500">
        Ricerca nell'Archivio registrazioni PoliMi in corso…
      </div>`;
    }
    try {
      const qs = new URLSearchParams({ contesto, aa, tipologia });
      let data = await api(`/api/polimi/recordings/search?${qs.toString()}`);
      if (seq !== requestSeq) return;

      // Se PoliMi ha troncato a 100 risultati e conosciamo il docente del corso,
      // proviamo a restringere lato server con il cognome del docente se non è già nel filtro.
      if (applyInitialProf && data.truncated && profHint && !contesto.toLowerCase().includes(profHint.toLowerCase())) {
        const base = contesto.replace(/\s*\([^)]*$/, "").trim();
        const narrowed = base ? `${base} (${profHint.toUpperCase()}` : profHint.toUpperCase();
        try {
          const qsNarrow = new URLSearchParams({ contesto: narrowed, aa, tipologia });
          const narrowData = await api(`/api/polimi/recordings/search?${qsNarrow.toString()}`);
          if (seq !== requestSeq) return;
          if ((narrowData.items || []).length > 0) {
            data = narrowData;
            const inp = $("#rec-contesto");
            if (inp) inp.value = narrowed;
          }
        } catch (err) {
          /* mantieni i risultati originali */
        }
      }

      lastData = data;
      polimiLoaded = true;
      if (applyInitialProf) {
        const matchedTeacher = matchTeacherInData(course, data);
        const pf = $("#rec-prof-filter");
        if (pf) pf.value = matchedTeacher;
      }
      persistCurrentFilters();
      renderResults();
    } catch (err) {
      if (seq !== requestSeq) return;
      $("#rec-local-bar")?.classList.add("hidden");
      if (box) {
        if (err.status === 401) {
          box.innerHTML = renderPolimiLoginFormHtml({
            prefix: "rec-pl",
            title: "Sessione PoliMi scaduta — Accedi da qui",
            subtitle: "Inserisci le credenziali PoliMi (anche da tablet o telefono): la nuova sessione verrà condivisa subito con PC e tablet.",
          });
          bindPolimiLoginForm(box, {
            prefix: "rec-pl",
            onSuccess: () => void runSearch({ applyInitialProf }),
          });
          box.querySelector("#rec-pl-user")?.focus();
        } else {
          box.innerHTML = `<div class="rounded-xl border border-rose-200 bg-rose-50 px-4 py-4 text-sm text-rose-700">
            <p class="font-semibold">Impossibile leggere l'Archivio registrazioni PoliMi</p>
            <p class="text-xs mt-1">${esc(err.message)}</p>
            <div class="flex flex-wrap gap-2 mt-3">
              <button type="button" id="rec-err-login" class="inline-flex items-center gap-1 rounded-lg bg-indigo-600 hover:bg-indigo-700 px-3 py-1.5 text-xs font-semibold text-white">Accedi a PoliMi</button>
              <a href="${esc(archiveUrl)}" target="_blank" rel="noopener" class="inline-flex items-center gap-1 rounded-lg bg-white border border-rose-200 px-3 py-1.5 text-xs font-semibold text-rose-700 hover:bg-rose-100">Apri su PoliMi ${svgIcon("external-link", "w-3.5 h-3.5")}</a>
            </div>
          </div>`;
          const errLoginBtn = $("#rec-err-login");
          if (errLoginBtn) {
            errLoginBtn.onclick = () =>
              openPolimiLoginDialog({ onSuccess: () => void runSearch({ applyInitialProf }) });
          }
        }
      }
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  };

  const switchSource = (nextSource) => {
    activeSource = nextSource === "webeep" ? "webeep" : "polimi";
    persistCurrentFilters();
    updateTabUi();
    if (activeSource === "webeep") {
      void loadWeBeepRecordings({ force: false });
    } else if (!polimiLoaded) {
      void runSearch({ applyInitialProf: !hasSavedPolimiFilters });
    }
  };

  $("#rec-tab-webeep").onclick = () => switchSource("webeep");
  $("#rec-tab-polimi").onclick = () => switchSource("polimi");

  $("#rec-login-btn").onclick = () => {
    openPolimiLoginDialog({
      onSuccess: () => {
        if (activeSource === "webeep") {
          void loadWeBeepRecordings({ force: true });
        } else {
          void runSearch({ applyInitialProf: false });
        }
      },
    });
  };

  // WeBeep URL form handlers
  $("#rec-wb-edit-url").onclick = () => {
    const form = $("#rec-wb-url-form");
    if (!form) return;
    const isHidden = form.classList.contains("hidden");
    form.classList.toggle("hidden", !isHidden);
    if (isHidden) {
      $("#rec-wb-url-input").value = currentWeBeepUrl;
      $("#rec-wb-url-cancel")?.classList.toggle("hidden", !currentWeBeepUrl);
      $("#rec-wb-url-clear")?.classList.toggle("hidden", !currentWeBeepUrl);
      $("#rec-wb-url-input")?.focus();
    }
  };
  $("#rec-wb-url-cancel").onclick = () => {
    $("#rec-wb-url-form")?.classList.add("hidden");
  };
  const persistWeBeepUrl = async (newUrl) => {
    const saveBtn = $("#rec-wb-url-save");
    if (saveBtn) saveBtn.disabled = true;
    try {
      await api(`/api/courses/${encPath(course.year_folder)}/${encPath(course.folder_name)}/update`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ webeep_recordings_url: newUrl }),
      });
      currentWeBeepUrl = newUrl;
      course.webeep_recordings_url = newUrl;
      const inState = state.courses.find(
        (c) => c.year_folder === course.year_folder && c.folder_name === course.folder_name
      );
      if (inState) inState.webeep_recordings_url = newUrl;
      webeepLoaded = false;
      lastWeBeepData = null;
      $("#rec-wb-url-form")?.classList.toggle("hidden", !!newUrl);
      $("#rec-wb-url-cancel")?.classList.toggle("hidden", !newUrl);
      $("#rec-wb-url-clear")?.classList.toggle("hidden", !newUrl);
      updateTabUi();
      toast(newUrl ? "Sezione WeBeep salvata per questo corso." : "Link WeBeep rimosso.");
      void loadWeBeepRecordings({ force: true });
    } catch (err) {
      toast(err.message || "Impossibile salvare il link WeBeep.", "error");
    } finally {
      if (saveBtn) saveBtn.disabled = false;
    }
  };
  $("#rec-wb-url-form").onsubmit = (ev) => {
    ev.preventDefault();
    const val = ($("#rec-wb-url-input")?.value || "").trim();
    if (!val) {
      toast("Inserisci l'URL della sezione WeBeep.", "error");
      $("#rec-wb-url-input")?.focus();
      return;
    }
    void persistWeBeepUrl(val);
  };
  $("#rec-wb-url-clear").onclick = () => {
    void persistWeBeepUrl("");
  };
  $("#rec-wb-refresh").onclick = () => {
    void loadWeBeepRecordings({ force: true });
  };
  $("#rec-wb-search").oninput = () => {
    persistCurrentFilters();
    renderWeBeepResults();
  };
  $("#rec-wb-kind").onchange = () => {
    persistCurrentFilters();
    renderWeBeepResults();
  };
  $("#rec-wb-sort").onchange = () => {
    persistCurrentFilters();
    renderWeBeepResults();
  };

  // PoliMi Archive handlers
  $("#rec-search-form").onsubmit = (ev) => {
    ev.preventDefault();
    persistCurrentFilters();
    void runSearch({ applyInitialProf: false });
  };
  $("#rec-aa").onchange = () => {
    persistCurrentFilters();
    void runSearch({ applyInitialProf: true });
  };
  $("#rec-tipologia").onchange = () => {
    persistCurrentFilters();
    void runSearch({ applyInitialProf: false });
  };
  $("#rec-prof-filter").oninput = () => {
    persistCurrentFilters();
    renderResults();
  };
  $("#rec-sort").onchange = () => {
    persistCurrentFilters();
    renderResults();
  };
  $("#rec-reset-filters").onclick = () => {
    clearCourseRecordingFilters(courseKey);
    $("#rec-contesto").value = defaultQuery;
    $("#rec-aa").value = siteYear;
    $("#rec-aa")._customSelect?.refresh();
    $("#rec-tipologia").value = "";
    $("#rec-tipologia")._customSelect?.refresh();
    $("#rec-prof-filter").value = "";
    $("#rec-sort").value = "date_desc";
    $("#rec-sort")._customSelect?.refresh();
    void runSearch({ applyInitialProf: true });
  };

  ["#rec-aa", "#rec-tipologia", "#rec-sort", "#rec-wb-kind", "#rec-wb-sort"].forEach((id) => enhanceSelect($(id)));
  updateTabUi();
  if (activeSource === "webeep") {
    void loadWeBeepRecordings({ force: false });
  } else {
    void runSearch({ applyInitialProf: !hasSavedPolimiFilters });
  }
}

function renderDetail() {
  const course = state.courses.find(
    (c) => c.year_folder + "/" + c.folder_name === state.selected
  );
  const content = $("#content");
  if (!course) {
    state.selected = null;
    renderGrid();
    return;
  }

  let html = `
    <button id="back-btn" class="inline-flex items-center gap-1.5 text-sm font-semibold text-indigo-600 hover:text-indigo-800 mb-4">← Tutti i corsi</button>
    <div class="flex items-start justify-between gap-4 flex-wrap">
      <div>
        <h2 class="text-2xl font-bold text-slate-800">${esc(course.title)}</h2>
        <div class="mt-2 flex flex-wrap items-center gap-2 text-sm">
          <button id="exam-status-btn" type="button" title="Clicca per impostare stato esame e voto" class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-semibold border transition cursor-pointer ${
            course.exam_status === "superato"
              ? "bg-emerald-100 text-emerald-700 border-emerald-200 hover:bg-emerald-200/70"
              : "bg-amber-50 text-amber-700 border-amber-200 hover:bg-amber-100"
          }">
            <span>${course.exam_status === "superato" ? `✓ Superato${course.exam_grade ? ` · ${esc(examGradeLabel(course.exam_grade))}` : ""}` : "In corso"}</span>
            ${svgIcon("pencil", "w-3 h-3 opacity-70")}
          </button>
          <span class="px-2.5 py-1 rounded-full bg-slate-200 text-slate-600 text-xs font-semibold">${course.year_index}° Anno</span>
          <span class="px-2.5 py-1 rounded-full bg-emerald-50 text-emerald-700 text-xs font-semibold border border-emerald-200">A.A. ${esc(course.academic_year || "n/d")}</span>
          <span class="px-2.5 py-1 rounded-full bg-indigo-50 text-indigo-700 text-xs font-semibold border border-indigo-200" title="Scelto in base ai dati didattici">👨‍🏫 ${esc(course.teacher || "n/d")}</span>
          <span class="px-2.5 py-1 rounded-full bg-violet-50 text-violet-700 text-xs font-semibold border border-violet-200">🎓 ${esc(course.degree)}</span>
          ${course.custom ? '<span class="px-2.5 py-1 rounded-full bg-fuchsia-50 text-fuchsia-600 text-xs border border-fuchsia-200">custom</span>' : ""}
          ${course.demo ? '<span class="px-2.5 py-1 rounded-full bg-orange-50 text-orange-600 text-xs border border-orange-200">demo</span>' : ""}
        </div>
        ${course.notes ? `<p class="text-xs text-slate-400 mt-2 max-w-2xl">${esc(course.notes)}</p>` : ""}
      </div>
      <div class="flex items-center gap-2 flex-wrap">
        <button id="open-recordings-btn" type="button" class="inline-flex items-center gap-1.5 text-sm font-semibold text-sky-700 border border-sky-200 bg-sky-50 rounded-xl px-3 py-2 hover:bg-sky-100 transition" title="Cerca e guarda le registrazioni PoliMi di questo corso">${svgIcon("video", "w-4 h-4")} Registrazioni</button>
        <button id="zip-course-btn" type="button" class="inline-flex items-center gap-1.5 text-sm font-semibold text-indigo-700 border border-indigo-200 bg-indigo-50 rounded-xl px-3 py-2 hover:bg-indigo-100 transition" title="Crea ZIP del corso per Notewise">${svgIcon("archive", "w-4 h-4")} Crea ZIP</button>
        <button id="gdrive-course-sync" class="inline-flex items-center gap-1.5 text-sm font-semibold text-emerald-700 border border-emerald-200 bg-emerald-50 rounded-xl px-3 py-2 hover:bg-emerald-100 transition">${svgIcon("cloud", "w-4 h-4")} Sync Drive</button>
        <button id="edit-course" class="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-600 border border-slate-300 rounded-xl px-3 py-2 hover:bg-slate-50 transition">✏️ Modifica</button>
        <button id="open-folder" class="inline-flex items-center gap-1.5 text-sm font-semibold text-slate-600 border border-slate-300 rounded-xl px-3 py-2 hover:bg-slate-50 transition">📂 Apri cartella</button>
        <button id="delete-course" class="inline-flex items-center gap-1.5 text-sm font-semibold text-rose-600 border border-rose-200 rounded-xl px-3 py-2 hover:bg-rose-50 transition">🗑 Elimina</button>
      </div>
    </div>`;

  html += booksSectionHtml(course);
  html += filesAccordion(course);
  content.innerHTML = html;
  bindGroupToggles(content);
  bindBookActions(course, content);

  content.querySelector("#back-btn").onclick = () => {
    state.selected = null;
    history.replaceState(null, "", location.pathname);
    render();
  };
  const openRecBtn = content.querySelector("#open-recordings-btn");
  if (openRecBtn) {
    openRecBtn.onclick = () => openRecordingsModal(course);
  }
  content.querySelector("#zip-course-btn").onclick = () => {
    void openZipExportModal({
      scope: "course",
      yearFolder: course.year_folder,
      folderName: course.folder_name,
      title: course.title,
    });
  };
  content.querySelector("#gdrive-course-sync").onclick = () => {
    void triggerGdriveSync({
      year_folder: course.year_folder,
      folder_name: course.folder_name,
    });
  };
  content.querySelector("#exam-status-btn").onclick = () => openExamStatusModal(course);
  content.querySelector("#edit-course").onclick = () => openCourseModal(course);
  content.querySelector("#open-folder").onclick = async () => {
    try {
      const res = await api(
        `/api/open-folder/${encPath(course.year_folder)}/${encPath(course.folder_name)}`,
        { method: "POST" }
      );
      if (!res.opened) toast("Impossibile aprire la cartella: " + (res.error || "errore"), "error");
    } catch (err) {
      toast(err.message, "error");
    }
  };
  content.querySelector("#delete-course").onclick = async () => {
    const ok = await confirmModal({
      title: "Elimina corso",
      message: `"${course.title}" e tutti i suoi file verranno eliminati definitivamente.`,
      confirmLabel: "Elimina corso",
    });
    if (!ok) return;
    try {
      await api(`/api/courses/${encPath(course.year_folder)}/${encPath(course.folder_name)}`, {
        method: "DELETE",
      });
      state.selected = null;
      await loadCourses();
      toast("Corso eliminato.");
    } catch (err) {
      toast(err.message, "error");
    }
  };

  // Gestione file: upload / sposta / rinomina / elimina / sottocartelle / drag & drop
  const courseApi = `/api/courses/${encPath(course.year_folder)}/${encPath(course.folder_name)}`;
  bindDragAndDrop(course, content, courseApi);

  content.querySelectorAll(".add-file").forEach((trigger) => {
    const section = trigger.dataset.section;
    const subdir = trigger.dataset.subdir || "";
    const input = trigger.querySelector("input[type='file']");
    if (!input) return;
    input.addEventListener("change", async () => {
      const files = Array.from(input.files || []);
      if (!files.length) return;
      const form = new FormData();
      for (const file of files) form.append("files", file);
      const subQuery = subdir ? `&subdir=${encodeURIComponent(subdir)}` : "";
      try {
        const res = await api(
          `${courseApi}/files/upload?section=${encodeURIComponent(section)}${subQuery}`,
          { method: "POST", body: form }
        );
        const dest = subdir ? `${sectionLabel(section)} › ${subdir}` : sectionLabel(section);
        toast(`Caricati ${res.uploaded.length} file in "${dest}".`);
        await loadCourses();
      } catch (err) {
        toast(err.message, "error");
      } finally {
        input.value = "";
      }
    });
  });
  content.querySelectorAll(".move-file").forEach((btn) => {
    btn.onclick = (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const section = btn.dataset.section;
      const subdir = btn.dataset.subdir || "";
      const file = (course.files?.[section] || []).find(
        (f) => f.name === btn.dataset.file && (f.subdir || "") === subdir
      );
      if (!file) {
        toast("File non trovato.", "error");
        return;
      }
      openMoveModal(course, section, file, courseApi);
    };
  });
  content.querySelectorAll(".rename-file").forEach((btn) => {
    btn.onclick = async (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const newName = await promptModal({
        title: "Rinomina file",
        message: btn.dataset.file,
        value: btn.dataset.file,
        confirmLabel: "Rinomina",
        iconName: "pencil",
      });
      if (!newName || newName === btn.dataset.file) return;
      try {
        await api(`${courseApi}/files/rename`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            section: btn.dataset.section,
            subdir: btn.dataset.subdir || "",
            filename: btn.dataset.file,
            new_name: newName,
          }),
        });
        toast("File rinominato.");
        await loadCourses();
      } catch (err) {
        toast(err.message, "error");
      }
    };
  });
  content.querySelectorAll(".del-file").forEach((btn) => {
    btn.onclick = async (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const ok = await confirmModal({
        title: "Elimina file",
        message: `"${btn.dataset.file}" verrà rimosso definitivamente.`,
        confirmLabel: "Elimina file",
      });
      if (!ok) return;
      try {
        await api(`${courseApi}/files/delete`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            section: btn.dataset.section,
            subdir: btn.dataset.subdir || "",
            filename: btn.dataset.file,
          }),
        });
        toast("File eliminato.");
        await loadCourses();
      } catch (err) {
        toast(err.message, "error");
      }
    };
  });
  content.querySelectorAll(".add-subfolder").forEach((btn) => {
    btn.onclick = async (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const name = await promptModal({
        title: "Nuova sottocartella",
        message: `Dentro "${sectionLabel(btn.dataset.section)}"`,
        placeholder: "Es. Lezione 1",
        confirmLabel: "Crea sottocartella",
        iconName: "folder-plus",
      });
      if (!name) return;
      try {
        await api(`${courseApi}/subfolders`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ section: btn.dataset.section, name }),
        });
        toast(`Sottocartella "${name}" creata.`);
        await loadCourses();
      } catch (err) {
        toast(err.message, "error");
      }
    };
  });
  content.querySelectorAll(".move-subfolder").forEach((btn) => {
    btn.onclick = (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const section = btn.dataset.section;
      const subdir = btn.dataset.subdir || "";
      if (!section || !subdir) return;
      openMoveSubfolderModal(course, section, subdir, courseApi);
    };
  });
  content.querySelectorAll(".del-subfolder").forEach((btn) => {
    btn.onclick = async (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const sub = btn.dataset.subdir;
      const n = (course.files[btn.dataset.section] || []).filter(
        (f) => f.subdir === sub || (f.subdir || "").startsWith(sub + "/")
      ).length;
      const ok = await confirmModal({
        title: "Elimina sottocartella",
        message: n
          ? `"${sub}" contiene ${n} file. Verranno eliminati definitivamente.`
          : `"${sub}" è vuota e verrà eliminata.`,
        confirmLabel: "Elimina sottocartella",
      });
      if (!ok) return;
      try {
        await api(`${courseApi}/subfolders/delete`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ section: btn.dataset.section, name: sub, force: true }),
        });
        toast("Sottocartella eliminata.");
        await loadCourses();
      } catch (err) {
        toast(err.message, "error");
      }
    };
  });
  content.querySelectorAll(".del-section").forEach((btn) => {
    btn.onclick = async (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const section = btn.dataset.section;
      const n = (course.files[section] || []).length;
      const ok = await confirmModal({
        title: "Elimina sezione",
        message: n
          ? `"${sectionLabel(section)}" contiene ${n} file. Verranno eliminati definitivamente.`
          : `"${sectionLabel(section)}" è vuota e verrà eliminata.`,
        confirmLabel: "Elimina sezione",
      });
      if (!ok) return;
      try {
        await api(
          `${courseApi}/sections/${encodeURIComponent(section)}/delete`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ force: true }),
          }
        );
        toast("Sezione eliminata.");
        await loadCourses();
      } catch (err) {
        toast(err.message, "error");
      }
    };
  });
  const addSectionBtn = content.querySelector(".add-section");
  if (addSectionBtn) {
    addSectionBtn.onclick = async () => {
      const name = await promptModal({
        title: "Nuova sezione",
        message: "Crea una sezione personalizzata per organizzare i materiali.",
        placeholder: "Es. Prove d'esame",
        confirmLabel: "Crea sezione",
        iconName: "folder-plus",
      });
      if (!name) return;
      try {
        await api(`${courseApi}/sections`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name }),
        });
        toast(`Sezione "${name}" creata.`);
        await loadCourses();
      } catch (err) {
        toast(err.message, "error");
      }
    };
  }
}

/* ---------------- Tema ---------------- */

function updateThemeButton() {
  const btn = $("#theme-toggle");
  if (!btn) return;
  const dark = document.documentElement.classList.contains("dark");
  const label = dark ? "Passa alla modalità chiara" : "Attiva modalità scura";
  btn.title = label;
  btn.setAttribute("aria-label", label);
}

function initTheme() {
  updateThemeButton();
  const btn = $("#theme-toggle");
  if (!btn) return;
  btn.addEventListener("click", () => {
    const dark = !document.documentElement.classList.contains("dark");
    document.documentElement.classList.toggle("dark", dark);
    try {
      localStorage.setItem("mybeep-theme", dark ? "dark" : "light");
    } catch (err) {
      /* localStorage non disponibile */
    }
    updateThemeButton();
  });
}

/* ---------------- WeBeep Sync ---------------- */

const SYNC_STATE_LABELS = {
  idle: "Pronto",
  fetchingCourses: "Recupero corsi…",
  fetchingFiles: "Recupero file…",
  downloading: "Download in corso…",
};

const SYNC_RESULT_LABELS = {
  success: "Completato",
  alreadySyncing: "Già in corso",
  stopped: "Interrotto",
  networkError: "Errore di rete",
  fsError: "Errore del file system",
  unknownError: "Errore sconosciuto",
};

let syncPollTimer = null;
let syncModalOpen = false;
let syncRequestBusy = false;
let syncChosenIds = null;
let syncSelectionSignature = "";
let syncCoursesCache = [];

function stopSyncPolling() {
  if (syncPollTimer) {
    clearTimeout(syncPollTimer);
    syncPollTimer = null;
  }
}

function fmtDateTime(value) {
  if (!value) return "—";
  const date = typeof value === "number" ? new Date(value) : new Date(String(value));
  if (Number.isNaN(date.getTime())) return "—";
  return date.toLocaleString("it-IT", {
    day: "2-digit",
    month: "2-digit",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function syncStatusHint(status) {
  if (!status || !status.connected) return "WeBeep Sync non attivo";
  const newCourses = (status.groups || []).filter((g) => !g.known).length;
  if (status.total_files && newCourses) {
    const cLabel = newCourses === 1 ? "1 nuovo corso" : `${newCourses} nuovi corsi`;
    return `${status.total_files} file · ${cLabel}`;
  }
  if (status.total_files) return `${status.total_files} file da importare`;
  if (newCourses) {
    return newCourses === 1 ? "1 nuovo corso da creare" : `${newCourses} nuovi corsi da creare`;
  }
  const last = status.bridge?.last_synced || status.last_import?.imported_at;
  return last ? `Ultimo sync: ${fmtDateTime(last)}` : "Mai sincronizzato";
}

function setSyncHint(status) {
  const el = $("#sync-hint");
  if (el) el.textContent = syncStatusHint(status);
}

async function refreshSyncHint() {
  try {
    setSyncHint(await api("/api/webeepsync/status"));
  } catch (err) {
    setSyncHint(null);
  }
}

function syncHeaderHtml() {
  return `<div class="flex items-start gap-3">
    <span class="shrink-0 w-10 h-10 rounded-xl bg-indigo-50 text-indigo-600 flex items-center justify-center">${svgIcon("refresh", "w-5 h-5")}</span>
    <div class="min-w-0 flex-1">
      <h3 class="text-lg font-bold text-slate-800">Sync WeBeep</h3>
      <p class="text-sm text-slate-500 mt-0.5">Scarica i nuovi materiali e importali nei corsi giusti.</p>
    </div>
    <button class="sync-close-btn icon-btn shrink-0" title="Chiudi" aria-label="Chiudi">${svgIcon("x", "w-4 h-4")}</button>
  </div>`;
}

function syncMetaHtml(status) {
  const selected = status.selected_count || 0;
  const pending = status.total_files || 0;
  const newCourses = (status.groups || []).filter((g) => !g.known).length;
  const selectedLabel = selected === 1 ? "1 corso da WeBeep Sync" : `${selected} corsi da WeBeep Sync`;
  const newLabel = newCourses === 1 ? "1 nuovo corso" : `${newCourses} nuovi corsi`;
  const folder = String(status.download_path || "").split("/").filter(Boolean).pop() || status.download_path || "—";
  return `<div class="mt-4 flex flex-wrap items-center gap-1.5 text-[11px]">
    <span class="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-slate-600">${selectedLabel}</span>
    <span class="inline-flex items-center gap-1 rounded-full border ${pending ? "border-indigo-200 bg-indigo-50 text-indigo-700" : "border-slate-200 bg-slate-50 text-slate-600"} px-2.5 py-1">${pending} file in attesa</span>
    ${newCourses ? `<span class="inline-flex items-center gap-1 rounded-full border border-indigo-200 bg-indigo-50 text-indigo-700 px-2.5 py-1">${newLabel}</span>` : ""}
    <span title="${esc(status.download_path || "")}" class="inline-flex min-w-0 items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-slate-600"><span class="truncate max-w-[16rem]">📁 ${esc(folder)}</span></span>
  </div>`;
}

function prepareSyncSelection(status) {
  const bridge = status.bridge || {};
  if (!bridge.supports_course_selection) {
    syncChosenIds = null;
    syncSelectionSignature = "";
    syncCoursesCache = [];
    return;
  }
  const courses = (bridge.courses || []).filter(
    (course) => course && course.id != null
  );
  const signature = courses.map((course) => String(course.id)).join(",");
  if (syncChosenIds === null || signature !== syncSelectionSignature) {
    syncChosenIds = new Set(courses.map((course) => Number(course.id)));
    syncSelectionSignature = signature;
  } else {
    const valid = new Set(courses.map((course) => Number(course.id)));
    for (const id of Array.from(syncChosenIds)) {
      if (!valid.has(id)) syncChosenIds.delete(id);
    }
  }
  syncCoursesCache = courses;
}

function syncCoursePickerHtml(status) {
  const bridge = status.bridge || {};
  if (!bridge.supports_course_selection || !syncCoursesCache.length) return "";
  const chosen = syncChosenIds ? syncChosenIds.size : 0;
  const total = syncCoursesCache.length;
  const hasPending = Boolean(status.total_files) || (status.groups || []).length > 0;
  const open = !hasPending ? "open" : "";
  const rows = syncCoursesCache
    .map((course) => {
      const id = Number(course.id);
      const checked = syncChosenIds && syncChosenIds.has(id);
      const title = course.name || "";
      return `<label class="flex items-center gap-2.5 px-3.5 py-2 text-sm hover:bg-slate-50 cursor-pointer">
        <input type="checkbox" class="sync-course-check accent-indigo-600 w-4 h-4 shrink-0" data-course-id="${id}" ${checked ? "checked" : ""}>
        <span class="min-w-0 flex-1">
          <span class="block truncate text-slate-700" title="${esc(title)}">${esc(title)}</span>
          <span class="text-[11px] ${course.known ? "text-emerald-600" : "text-indigo-500"}">${course.known ? "già in MyBeep" : "nuovo corso"}</span>
        </span>
      </label>`;
    })
    .join("");
  return `<details class="mt-3 rounded-xl border border-slate-200 bg-white overflow-hidden" ${open}>
    <summary class="flex items-center justify-between gap-3 px-3.5 py-2.5 bg-slate-50 cursor-pointer select-none hover:bg-slate-100 transition">
      <span class="flex items-center gap-2 text-sm font-semibold text-slate-700">
        ${svgIcon("folder", "w-4 h-4 text-indigo-500")}Corsi da sincronizzare
      </span>
      <span class="flex items-center gap-2">
        <span id="sync-selection-count" class="text-[11px] text-slate-500">${chosen} di ${total}</span>
        <button type="button" id="sync-toggle-all" class="text-[11px] font-semibold text-indigo-600 hover:underline">${chosen === total ? "Nessuno" : "Tutti"}</button>
      </span>
    </summary>
    <div class="border-b border-slate-100 bg-white px-3.5 py-2 text-[11px] leading-relaxed text-slate-400">La scelta vale solo per questa sincronizzazione manuale.</div>
    <div class="max-h-52 overflow-y-auto divide-y divide-slate-100">${rows}</div>
  </details>`;
}

function updateSyncSelectionUi() {
  const total = syncCoursesCache.length;
  const chosen = syncChosenIds ? syncChosenIds.size : 0;
  const count = $("#sync-selection-count");
  if (count) count.textContent = `${chosen} di ${total}`;
  const toggle = $("#sync-toggle-all");
  if (toggle) toggle.textContent = chosen === total ? "Nessuno" : "Tutti";
  const start = $("#sync-start");
  if (!start) return;
  const baseBlocked = start.dataset.baseDisabled === "1";
  const blocked = baseBlocked || (total > 0 && chosen === 0);
  start.disabled = blocked;
  start.classList.toggle("opacity-50", blocked);
  start.classList.toggle("cursor-not-allowed", blocked);
  start.title = blocked
    ? baseBlocked
      ? start.dataset.baseTitle || ""
      : "Seleziona almeno un corso da sincronizzare"
    : start.dataset.baseTitle || "";
}

function syncSampleHtml(group) {
  const sample = (group.sample || []).filter(Boolean).slice(0, 4);
  if (!sample.length) return "";
  return `<ul class="mt-2 space-y-0.5 text-[11px] text-slate-500">${sample
    .map((name) => `<li class="truncate">${svgIcon("download", "w-3 h-3 inline-block mr-1 text-slate-400")}${esc(name)}</li>`)
    .join("")}</ul>`;
}

function syncDegreeOptions(degrees, selected) {
  const list = degrees || [];
  if (!list.length) return `<option value="">Nessun percorso disponibile</option>`;
  const placeholder = selected
    ? ""
    : `<option value="" selected>Scegli percorso…</option>`;
  return (
    placeholder +
    list
      .map(
        (d) =>
          `<option value="${esc(d.name)}" ${selected === d.name ? "selected" : ""}>${esc(d.name)}</option>`
      )
      .join("")
  );
}

function syncAcademicYears(suggested) {
  const values = new Set();
  if (suggested) values.add(suggested);
  const now = new Date();
  const start = now.getMonth() >= 8 ? now.getFullYear() : now.getFullYear() - 1;
  for (let offset = -2; offset <= 1; offset += 1) {
    const first = start + offset;
    values.add(`${first}/${first + 1}`);
  }
  return [...values];
}

function syncUnknownGroupHtml(group, degrees) {
  const suggested = group.suggested || {};
  const degree = suggested.degree || state.degree || "";
  const yearIndex = suggested.year_index || state.year || 1;
  const years = syncAcademicYears(suggested.academic_year);
  const badgeText = group.file_count ? `Nuovo • ${group.file_count} file` : "Nuovo • vuoto";
  return `<div class="sync-course rounded-xl border border-indigo-200 bg-white p-3.5" data-sync-course="${encodeURIComponent(group.source_name)}">
    <div class="flex items-start justify-between gap-3">
      <div class="min-w-0">
        <p class="text-sm font-semibold text-slate-700 break-words">${esc(suggested.title || group.source_name)}</p>
        <p class="text-[11px] text-slate-400 mt-0.5 break-all">${esc(group.source_name)}</p>
      </div>
      <span class="shrink-0 rounded-full bg-indigo-50 border border-indigo-200 px-2 py-0.5 text-[10px] font-semibold text-indigo-700">${badgeText}</span>
    </div>
    ${group.file_count ? syncSampleHtml(group) : `<p class="mt-2 text-[11px] text-slate-400">Nessun file ancora su WeBeep: verranno create comunque la cartella del corso e le sezioni.</p>`}
    <div class="mt-3 grid grid-cols-1 sm:grid-cols-2 gap-2.5">
      <label class="block sm:col-span-2">
        <span class="text-[10px] font-semibold uppercase tracking-wide text-slate-400">Titolo del corso</span>
        <input data-field="title" class="mt-1 w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs" value="${esc(suggested.title || "")}">
      </label>
      <label class="block">
        <span class="text-[10px] font-semibold uppercase tracking-wide text-slate-400">Percorso di studi</span>
        <select data-field="degree" class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs">${syncDegreeOptions(degrees, degree)}</select>
      </label>
      <label class="block">
        <span class="text-[10px] font-semibold uppercase tracking-wide text-slate-400">Anno di corso</span>
        <select data-field="year_index" class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs">${[1, 2, 3, 4, 5, 6]
        .map((year) => `<option value="${year}" ${Number(yearIndex) === year ? "selected" : ""}>${year}° Anno</option>`)
        .join("")}</select>
      </label>
      <label class="block">
        <span class="text-[10px] font-semibold uppercase tracking-wide text-slate-400">Tipo</span>
        <select data-field="type" class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs">
          <option value="obbligatorio" ${suggested.type !== "a scelta" ? "selected" : ""}>Obbligatorio</option>
          <option value="a scelta" ${suggested.type === "a scelta" ? "selected" : ""}>A scelta</option>
        </select>
      </label>
      <label class="block">
        <span class="text-[10px] font-semibold uppercase tracking-wide text-slate-400">Docente</span>
        <input data-field="teacher" class="mt-1 w-full rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs" value="${esc(suggested.teacher || "")}" placeholder="Nome e cognome">
      </label>
      <label class="block sm:col-span-2">
        <span class="text-[10px] font-semibold uppercase tracking-wide text-slate-400">Anno accademico</span>
        <select data-field="academic_year" class="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs">${years
        .map((year) => `<option value="${esc(year)}" ${year === suggested.academic_year ? "selected" : ""}>${esc(year)}</option>`)
        .join("")}</select>
      </label>
    </div>
    ${degrees.length ? "" : `<p class="mt-2 rounded-lg border border-amber-200 bg-amber-50 px-2.5 py-2 text-[11px] text-amber-800">Crea prima un percorso di studi dalla barra laterale.</p>`}
  </div>`;
}

function syncKnownGroupHtml(group) {
  const course = group.course || {};
  const meta = [course.year_folder, course.degree].filter(Boolean).join(" • ");
  return `<div class="rounded-xl border border-slate-200 bg-white px-3.5 py-2.5">
    <div class="flex items-start justify-between gap-3">
      <div class="min-w-0">
        <p class="text-sm font-semibold text-slate-700 break-words">${esc(course.title || group.source_name)}</p>
        <p class="text-[11px] text-slate-400 mt-0.5">${esc(meta)}${group.baseline ? " • già presente" : ""}</p>
      </div>
      <span class="shrink-0 rounded-full border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">${group.file_count} file</span>
    </div>
    ${syncSampleHtml(group)}
  </div>`;
}

function syncPathHtml(status) {
  const bridge = status.bridge || {};
  const pathValid = !!bridge.download_path_valid;
  const candidates = status.candidates || [];
  const selected = status.selected_count || 0;
  const selectedLabel = selected === 1 ? "l'unico corso selezionato" : `i ${selected} corsi selezionati`;
  return `<div class="mt-4 rounded-xl border border-amber-200 bg-amber-50 p-3.5">
    <div class="flex items-start gap-2.5 text-amber-800">
      ${svgIcon("alert", "w-5 h-5 shrink-0 mt-0.5")}
      <div class="min-w-0 text-sm leading-relaxed">
        <p class="font-semibold">${pathValid ? "Cartella di download da verificare" : "Cartella di download non trovata"}</p>
        <p class="mt-0.5 text-xs">${pathValid ? `La cartella configurata non contiene ${selectedLabel}.` : "WeBeep Sync punta a una cartella che non esiste."}</p>
        <code class="mt-1.5 inline-block max-w-full break-all rounded bg-white/60 px-1.5 py-0.5 text-[11px]">${esc(status.download_path || "")}</code>
      </div>
    </div>
    ${candidates.length
      ? `<div class="mt-3 space-y-1.5">
          <p class="text-[10px] font-semibold uppercase tracking-wide text-amber-700">Cartelle trovate</p>
          ${candidates
            .map(
              (candidate) => `<button class="sync-path-choice w-full flex items-center justify-between gap-2 rounded-lg border border-amber-300 bg-white px-3 py-2 text-left transition hover:border-amber-400" data-path="${encodeURIComponent(candidate.path)}">
                <span class="min-w-0">
                  <span class="block text-xs font-semibold text-slate-700 break-all">${esc(candidate.path)}</span>
                  <span class="block text-[10px] text-slate-400">${candidate.matches} corsi trovati</span>
                </span>
                <span class="shrink-0 text-xs font-semibold text-amber-700">Usa</span>
              </button>`
            )
            .join("")}
        </div>`
      : ""}
    <div class="mt-3 flex gap-2">
      <input id="sync-path-input" class="min-w-0 flex-1 rounded-lg border border-amber-300 bg-white px-3 py-2 text-xs" placeholder="Percorso assoluto, es. /home/andrea/Info">
      <button id="sync-path-apply" class="shrink-0 rounded-lg bg-amber-600 px-3 py-2 text-xs font-semibold text-white transition hover:bg-amber-700">Usa</button>
    </div>
  </div>`;
}

function syncProgressHtml(bridge) {
  const progress = bridge.progress || {};
  const total = Number(progress.total || 0);
  const downloaded = Number(progress.downloaded || 0);
  const pct = total ? Math.min(100, Math.round((downloaded / total) * 100)) : 0;
  const files = Array.isArray(progress.files) ? progress.files : [];
  return `<div class="mt-4 rounded-xl border border-indigo-200 bg-indigo-50/60 p-4">
    <div class="flex items-center justify-between gap-3">
      <p class="flex min-w-0 items-center gap-2 text-sm font-semibold text-indigo-700">${svgIcon("refresh", "w-4 h-4 shrink-0 animate-spin")}<span class="truncate">${esc(SYNC_STATE_LABELS[bridge.state] || "Sincronizzazione…")}</span></p>
      ${total ? `<span class="shrink-0 text-xs font-bold tabular-nums text-indigo-700">${pct}%</span>` : ""}
    </div>
    <div class="mt-2.5 h-2 overflow-hidden rounded-full bg-indigo-100">
      <div class="h-full rounded-full bg-indigo-600 transition-all duration-300" style="width:${pct}%"></div>
    </div>
    <p class="mt-1.5 text-[11px] text-slate-500">${total ? `${fmtSize(downloaded)} di ${fmtSize(total)}` : "Recupero informazioni da WeBeep…"}</p>
    ${files.length
      ? `<div class="mt-3 max-h-36 space-y-1.5 overflow-y-auto pr-1">${files
          .slice(0, 12)
          .map((file) => {
            const fileTotal = Number(file.total || 0);
            const fileDone = Number(file.downloaded || 0);
            const filePct = fileTotal ? Math.min(100, Math.round((fileDone / fileTotal) * 100)) : 0;
            return `<div class="rounded-lg bg-white/70 px-2.5 py-1.5">
              <div class="flex items-center justify-between gap-2 text-[11px] text-slate-600">
                <span class="truncate">${esc(file.filename || "")}</span><span class="shrink-0 tabular-nums">${filePct}%</span>
              </div>
              <div class="mt-1 h-1 overflow-hidden rounded-full bg-slate-200"><div class="h-full rounded-full bg-indigo-500" style="width:${filePct}%"></div></div>
            </div>`;
          })
          .join("")}</div>`
      : ""}
  </div>`;
}

function syncResultsHtml(status) {
  const groups = status.groups || [];
  if (!groups.length) {
    const lastImport = status.last_import || {};
    const lastSynced = status.bridge?.last_synced;
    const lastResult = status.bridge?.last_result;
    const alreadyChecked = lastSynced && (!lastResult || lastResult === "success");
    const hint = alreadyChecked
      ? `Ultimo controllo: ${esc(fmtDateTime(lastSynced))}. Nessun nuovo materiale disponibile.`
      : "Avvia una sincronizzazione: i nuovi materiali compariranno qui, pronti per l'import.";
    return `<div class="mt-4 rounded-xl border border-slate-200 bg-slate-50 p-4 text-center">
      <p class="text-sm font-semibold text-slate-600">Nessun nuovo file da importare</p>
      <p class="mt-1 text-xs leading-relaxed text-slate-400">${hint}</p>
      ${lastImport.imported_at ? `<p class="mt-2 text-[11px] text-slate-400">Ultimo import: ${esc(fmtDateTime(lastImport.imported_at))}</p>` : ""}
    </div>`;
  }
  const known = groups.filter((group) => group.known);
  const unknown = groups.filter((group) => !group.known);
  const totalFiles = status.total_files || 0;
  const knownLabel = known.length === 1 ? "1 corso esistente" : `${known.length} corsi esistenti`;
  const unknownLabel = unknown.length === 1 ? "1 nuovo corso" : `${unknown.length} nuovi corsi`;
  const heading = totalFiles ? "File pronti per l'import" : "Nuovi corsi pronti da creare";
  const rightBadge = totalFiles ? `${totalFiles} file` : unknownLabel;
  return `<div class="mt-4">
    <div class="flex items-start justify-between gap-3">
      <div class="min-w-0">
        <p class="text-sm font-bold text-slate-700">${heading}</p>
        <p class="mt-0.5 text-xs text-slate-400">${knownLabel} • ${unknownLabel}</p>
      </div>
      <span class="shrink-0 rounded-full border border-indigo-200 bg-indigo-50 px-2.5 py-1 text-[11px] font-bold text-indigo-700">${rightBadge}</span>
    </div>
    ${unknown.length ? `<p class="mt-3 text-xs leading-relaxed text-slate-500">Per i nuovi corsi indica percorso di studi, anno, tipo, docente e anno accademico.</p>` : ""}
    <div class="mt-2.5 space-y-2.5">
      ${unknown.map((group) => syncUnknownGroupHtml(group, status.degrees || [])).join("")}
      ${known.map((group) => syncKnownGroupHtml(group)).join("")}
    </div>
  </div>`;
}

function syncResultWarning(status) {
  const result = status.bridge?.last_result;
  if (!result || result === "success" || result === "stopped") return "";
  return `<div class="mt-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs leading-relaxed text-rose-700">Ultima sincronizzazione: ${esc(SYNC_RESULT_LABELS[result] || result)}. Controlla WeBeep Sync e riprova.</div>`;
}

function syncFooterHtml(status) {
  const bridge = status.bridge || {};
  const selected = status.selected_count || 0;
  const matches = bridge.download_path_matches || 0;
  const pending = status.total_files || 0;
  const groups = status.groups || [];
  const newCourses = groups.filter((group) => !group.known).length;
  const hasCandidates = (status.candidates || []).length > 0;
  const pathMismatch = selected > 0 && !matches && hasCandidates;
  const baseReason = !bridge.logged_in
    ? "Accedi prima a WeBeep Sync"
    : !bridge.download_path_valid
      ? "Scegli una cartella di download valida"
      : !selected
        ? "Seleziona almeno un corso in WeBeep Sync"
        : pathMismatch
          ? "La cartella non contiene i corsi selezionati"
          : "";
  const noSelection =
    Boolean(bridge.supports_course_selection) &&
    syncChosenIds !== null &&
    syncChosenIds.size === 0;
  const disabledReason =
    baseReason ||
    (noSelection ? "Seleziona almeno un corso da sincronizzare" : "");
  const syncDisabled = Boolean(disabledReason);
  const importDisabled = !pending && !groups.length;
  const importLabel = pending
    ? `Importa ${pending} file`
    : newCourses === 1
      ? "Crea 1 corso"
      : newCourses > 1
        ? `Crea ${newCourses} corsi`
        : "Importa 0 file";
  const actions = bridge.syncing
    ? `<button id="sync-stop" class="w-full rounded-xl border border-rose-300 px-4 py-2 text-sm font-semibold text-rose-600 transition hover:bg-rose-50">Interrompi</button>`
    : `<button id="sync-import" ${importDisabled ? "disabled" : ""} title="${importDisabled ? "Nessun nuovo file o corso da importare" : ""}" class="flex-1 rounded-xl bg-emerald-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-emerald-700 ${importDisabled ? "cursor-not-allowed opacity-50" : ""}">${importLabel}</button>
       <button id="sync-start" ${syncDisabled ? "disabled" : ""} title="${esc(disabledReason)}" data-base-disabled="${baseReason ? "1" : "0"}" data-base-title="${esc(baseReason)}" class="flex flex-1 items-center justify-center gap-2 rounded-xl bg-indigo-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-indigo-700 ${syncDisabled ? "cursor-not-allowed opacity-50" : ""}">${svgIcon("refresh", "w-4 h-4")}Sincronizza ora</button>`;
  return `<div class="mt-5 space-y-2 border-t border-slate-100 pt-4">
    <div class="flex gap-2">${actions}</div>
    <div class="flex items-center justify-between gap-2">
      <button class="sync-close-btn rounded-xl border border-slate-300 px-4 py-2 text-sm text-slate-600 transition hover:bg-slate-50">Chiudi</button>
      <button id="sync-reload" class="rounded-xl border border-slate-300 px-3 py-2 text-sm text-slate-600 transition hover:bg-slate-50">Aggiorna</button>
    </div>
  </div>`;
}

function bindSyncModal() {
  const box = $("#modal-box");
  box.querySelectorAll(".sync-close-btn").forEach((btn) => {
    btn.onclick = closeSyncModal;
  });
  const retry = $("#sync-retry");
  if (retry) retry.onclick = () => loadSyncStatus();
  const reload = $("#sync-reload");
  if (reload) reload.onclick = () => loadSyncStatus();
  const start = $("#sync-start");
  if (start) start.onclick = startSync;
  const stop = $("#sync-stop");
  if (stop) stop.onclick = stopSync;
  const importBtn = $("#sync-import");
  if (importBtn) importBtn.onclick = importSynced;
  const pathApply = $("#sync-path-apply");
  if (pathApply) {
    pathApply.onclick = () => {
      const input = $("#sync-path-input");
      const path = input ? input.value.trim() : "";
      if (!path) {
        toast("Inserisci il percorso della cartella.", "error");
        input?.focus();
        return;
      }
      chooseDownloadPath(path);
    };
  }
  box.querySelectorAll(".sync-path-choice").forEach((btn) => {
    btn.onclick = () => chooseDownloadPath(decodeURIComponent(btn.dataset.path || ""));
  });
  box.querySelectorAll(".sync-course-check").forEach((cb) => {
    cb.onchange = () => {
      if (!syncChosenIds) return;
      const id = Number(cb.dataset.courseId);
      if (cb.checked) syncChosenIds.add(id);
      else syncChosenIds.delete(id);
      updateSyncSelectionUi();
    };
  });
  const toggleAll = $("#sync-toggle-all");
  if (toggleAll) {
    toggleAll.onclick = (ev) => {
      ev.preventDefault();
      ev.stopPropagation();
      const total = syncCoursesCache.length;
      const allSelected = syncChosenIds && syncChosenIds.size === total;
      syncChosenIds = new Set(
        allSelected ? [] : syncCoursesCache.map((course) => Number(course.id))
      );
      box.querySelectorAll(".sync-course-check").forEach((cb) => {
        cb.checked = !allSelected;
      });
      updateSyncSelectionUi();
    };
  }
  updateSyncSelectionUi();
  box.querySelectorAll("select").forEach((sel) => enhanceSelect(sel));
}

function renderSyncContent(html) {
  const box = $("#modal-box");
  box.querySelectorAll("select").forEach((sel) => sel._customSelect?.destroy());
  box.innerHTML = html;
}

function renderSyncOffline(message) {
  renderSyncContent(`${syncHeaderHtml()}
    <div class="mt-5 rounded-xl border border-rose-200 bg-rose-50 p-4">
      <div class="flex items-start gap-2.5 text-rose-700">
        ${svgIcon("alert", "w-5 h-5 shrink-0 mt-0.5")}
        <div class="min-w-0 text-sm leading-relaxed">
          <p class="font-semibold">WeBeep Sync non raggiungibile</p>
          <p class="mt-1 break-words">${esc(message || "Impossibile contattare l'applicazione.")}</p>
        </div>
      </div>
    </div>
    <p class="mt-3 text-xs leading-relaxed text-slate-500">Apri l'app WeBeep Sync, accedi al tuo account e lasciala in esecuzione. Poi riprova.</p>
    <div class="flex justify-end gap-2 pt-5">
      <button class="sync-close-btn rounded-xl border border-slate-300 px-4 py-2 text-sm text-slate-600 transition hover:bg-slate-50">Chiudi</button>
      <button id="sync-retry" class="flex items-center gap-2 rounded-xl bg-indigo-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-indigo-700">${svgIcon("refresh", "w-4 h-4")}Riprova</button>
    </div>`);
  bindSyncModal();
}

function renderSyncStatus(status) {
  if (!status || !status.connected) {
    renderSyncOffline(status?.message || "Impossibile contattare WeBeep Sync.");
    return;
  }
  const bridge = status.bridge || {};
  const syncing = !!bridge.syncing;
  prepareSyncSelection(status);
  const pathProblem =
    !bridge.download_path_valid ||
    ((status.selected_count || 0) > 0 &&
      !bridge.download_path_matches &&
      (status.candidates || []).length > 0);
  const body = syncing
    ? syncProgressHtml(bridge)
    : `${pathProblem ? syncPathHtml(status) : ""}
       ${!bridge.logged_in ? `<div class="mt-3 rounded-xl border border-amber-200 bg-amber-50 px-3 py-2.5 text-xs leading-relaxed text-amber-800">Accedi a WeBeep Sync per poter sincronizzare.</div>` : ""}
       ${syncResultWarning(status)}
       ${syncCoursePickerHtml(status)}
       ${syncResultsHtml(status)}`;
  renderSyncContent(`${syncHeaderHtml()}${syncMetaHtml(status)}${body}${syncFooterHtml(status)}`);
  bindSyncModal();
}

async function loadSyncStatus() {
  stopSyncPolling();
  let status;
  try {
    status = await api("/api/webeepsync/status");
  } catch (err) {
    if (syncModalOpen) renderSyncOffline(err.message);
    return;
  }
  if (!syncModalOpen) return;
  state.syncStatus = status;
  setSyncHint(status);
  renderSyncStatus(status);
  if (status.connected && status.bridge?.syncing) {
    syncPollTimer = setTimeout(() => {
      void loadSyncStatus();
    }, 1500);
  }
}

function openSyncModal() {
  syncModalOpen = true;
  syncChosenIds = null;
  syncSelectionSignature = "";
  syncCoursesCache = [];
  stopSyncPolling();
  openModal(`<div class="flex flex-col items-center gap-3 py-12 text-slate-500">
    ${svgIcon("refresh", "w-6 h-6 animate-spin text-indigo-500")}
    <p class="text-sm">Controllo WeBeep Sync…</p>
  </div>`);
  void loadSyncStatus();
}

function closeSyncModal() {
  syncModalOpen = false;
  closeModal();
}

async function startSync() {
  if (syncRequestBusy) return;
  const supportsSelection = Boolean(
    state.syncStatus?.bridge?.supports_course_selection
  );
  if (supportsSelection && (!syncChosenIds || !syncChosenIds.size)) {
    toast("Seleziona almeno un corso da sincronizzare.", "error");
    return;
  }
  syncRequestBusy = true;
  const btn = $("#sync-start");
  if (btn) {
    btn.disabled = true;
    btn.classList.add("cursor-not-allowed", "opacity-50");
    btn.innerHTML = `${svgIcon("refresh", "w-4 h-4 animate-spin")}Avvio…`;
  }
  try {
    const payload = supportsSelection
      ? { course_ids: Array.from(syncChosenIds) }
      : null;
    await api("/api/webeepsync/sync", {
      method: "POST",
      headers: payload ? { "Content-Type": "application/json" } : {},
      body: payload ? JSON.stringify(payload) : undefined,
    });
    toast("Sincronizzazione avviata.");
  } catch (err) {
    toast(err.message, "error");
  } finally {
    syncRequestBusy = false;
    await loadSyncStatus();
  }
}

async function stopSync() {
  try {
    await api("/api/webeepsync/stop", { method: "POST" });
    toast("Interruzione richiesta.");
  } catch (err) {
    toast(err.message, "error");
  }
  await loadSyncStatus();
}

async function chooseDownloadPath(path) {
  if (!path) return;
  const ok = await confirmModal({
    title: "Cambia cartella di WeBeep Sync",
    message: `WeBeep Sync userà "${path}" per i prossimi download. I file già presenti non vengono spostati.`,
    confirmLabel: "Usa questa cartella",
    iconName: "folder",
    danger: false,
  });
  if (!ok) return;
  try {
    await api("/api/webeepsync/download-path", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    toast("Cartella di download aggiornata.");
  } catch (err) {
    toast(err.message, "error");
  }
  await loadSyncStatus();
}

async function importSynced() {
  const status = state.syncStatus;
  if (!status?.connected) return;
  const box = $("#modal-box");
  const cards = [...box.querySelectorAll(".sync-course[data-sync-course]")];
  const assignments = {};
  for (const card of cards) {
    const sourceName = decodeURIComponent(card.dataset.syncCourse || "");
    const field = (name) => card.querySelector(`[data-field="${name}"]`);
    const degree = field("degree")?.value || "";
    if (!degree) {
      toast("Scegli un percorso di studi per i nuovi corsi.", "error");
      field("degree")?.focus();
      return;
    }
    const title = field("title")?.value.trim() || "";
    const yearIndex = parseInt(field("year_index")?.value || "1", 10);
    if (!yearIndex || yearIndex < 1 || yearIndex > 6) {
      toast("Anno di corso non valido.", "error");
      return;
    }
    assignments[sourceName] = {
      title,
      degree,
      year_index: yearIndex,
      type: field("type")?.value || "obbligatorio",
      teacher: field("teacher")?.value.trim() || "",
      academic_year: field("academic_year")?.value.trim() || "",
    };
  }

  const btn = $("#sync-import");
  if (btn) {
    btn.disabled = true;
    btn.classList.add("cursor-not-allowed", "opacity-50");
    btn.textContent = "Importazione…";
  }
  try {
    const res = await fetch("/api/webeepsync/import", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        assignments,
        sync_id: status.bridge?.pending_version,
      }),
    });
    let body = {};
    try {
      body = await res.json();
    } catch (err) {
      /* risposta non JSON */
    }
    if (!res.ok) {
      if (res.status === 409) {
        toast(body.detail || "I risultati sono cambiati. Riprova.", "error");
        await loadSyncStatus();
        return;
      }
      throw new Error(body.detail || `Errore ${res.status}`);
    }
    const totals = body.totals || {};
    const createdCount = Array.isArray(body.created_courses) ? body.created_courses.length : 0;
    const parts = [];
    if (createdCount) {
      parts.push(createdCount === 1 ? "1 corso creato" : `${createdCount} corsi creati`);
    }
    if (totals.new) parts.push(`${totals.new} nuovi file`);
    if (totals.updated) parts.push(`${totals.updated} aggiornati`);
    if (totals.duplicates) parts.push(`${totals.duplicates} già presenti`);
    if (totals.archives) parts.push(`${totals.archives} archivi estratti`);
    toast(parts.length ? `Import completato: ${parts.join(", ")}.` : "Nessun nuovo file da importare.");
    if (Array.isArray(totals.errors) && totals.errors.length) {
      console.warn("Errori import WeBeep Sync:", totals.errors);
      toast(`${totals.errors.length} file non importati: ${totals.errors[0]}`, "error");
    }
    closeSyncModal();
    await loadDegrees();
    await loadCourses();
    void refreshSyncHint();
  void refreshGdriveHint();
  } catch (err) {
    toast(err.message, "error");
  }
}

/* ---------------- Google Drive Sync (rclone) ---------------- */

let gdrivePollTimer = null;
let gdriveModalOpen = false;
let gdriveRequestBusy = false;

function stopGdrivePolling() {
  if (gdrivePollTimer) {
    clearTimeout(gdrivePollTimer);
    gdrivePollTimer = null;
  }
}

function gdriveHintText(status) {
  if (!status) return "Drive: non disponibile";
  if (!status.available) return "Drive: rclone non trovato";
  if (status.running) {
    return status.external ? "Drive: upload/sync in corso…" : "Drive: sincronizzazione…";
  }
  if (status.finished_at) return `Drive: ${fmtDateTime(status.finished_at)}`;
  return "Drive: pronto";
}

let gdriveBgTimer = null;
let gdriveWasRunning = null;
let gdriveLastModalPct = 0;

/* "1h2m3s" (formato rclone) -> "1 h 2 min" */
function fmtGdriveEta(raw) {
  if (!raw) return null;
  const h = Number((/(\d+)h/.exec(raw) || [])[1] || 0);
  const m = Number((/(\d+)m(?!s)/.exec(raw) || [])[1] || 0);
  const s = Math.round(Number((/([\d.]+)s/.exec(raw) || [])[1] || 0));
  if (h) return `${h} h ${m} min`;
  if (m) return m >= 5 || !s ? `${m} min` : `${m} min ${s} s`;
  if (s) return s < 10 ? "pochi secondi" : `${s} s`;
  return null;
}

function fmtGdriveElapsed(startIso) {
  if (!startIso) return null;
  const start = new Date(startIso).getTime();
  if (!Number.isFinite(start)) return null;
  const sec = Math.max(0, Math.round((Date.now() - start) / 1000));
  if (sec < 60) return "pochi secondi";
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min} min`;
  return `${Math.floor(min / 60)} h ${min % 60} min`;
}

function fmtGdriveAgo(iso) {
  if (!iso) return null;
  const ts = new Date(iso).getTime();
  if (!Number.isFinite(ts)) return null;
  const sec = Math.max(0, Math.round((Date.now() - ts) / 1000));
  if (sec < 5) return "adesso";
  if (sec < 60) return `${sec} s fa`;
  const min = Math.floor(sec / 60);
  if (min < 60) return `${min} min fa`;
  return `${Math.floor(min / 60)} h fa`;
}

/* Fallback client-side sui log grezzi se il backend non espone status.progress. */
function parseGdriveLogFallback(logText) {
  if (!logText) return {};
  const lines = String(logText).split(/\r?\n/);
  const reStats = /([\d.]+\s*[KMGTPE]?i?B)\s*\/\s*([\d.]+\s*[KMGTPE]?i?B)\s*,\s*(\d+)%\s*,\s*([\d.]+\s*[KMGTPE]?i?B\/s)\s*,\s*ETA\s*([^\s(]+)(?:\s*\(xfr#(\d+)\/(\d+)\))?/;
  const reCourseExt = /^\[[^\]]+\]\s+\((\d+)\)\s+(.+)$/;
  const reCourseInt = /^\[[^\]]+\]\s+\((\d+)\/(\d+)\)\s+sync\s+(.+)$/;
  const reAct = /INFO\s*:\s*(.+?):\s*(Copied \(new\)|Copied \(replaced existing\)|Moved \(server-side\)|Deleted|Made directory)/;
  const labels = {
    "Copied (new)": "caricato",
    "Copied (replaced existing)": "aggiornato",
    "Moved (server-side)": "spostato su Drive",
    Deleted: "rimosso da Drive",
    "Made directory": "cartella creata",
  };
  let courseIndex = 0;
  let courseTotal = 0;
  let currentCourse = null;
  let coursePct = 0;
  let transferred = null;
  let speed = null;
  let eta = null;
  let filesDone = null;
  let filesTotal = null;
  let lastFile = null;
  let lastAction = null;
  const recent = [];

  for (const raw of lines) {
    const s = raw.trim();
    if (!s) continue;
    const mi = reCourseInt.exec(s);
    if (mi) {
      courseIndex = Number(mi[1]);
      courseTotal = Math.max(courseTotal, Number(mi[2]));
      currentCourse = mi[3].split("/").pop().replace(/_/g, " ").trim();
      coursePct = 0;
      continue;
    }
    const me = reCourseExt.exec(s);
    if (me) {
      courseIndex = Number(me[1]);
      courseTotal = Math.max(courseTotal, courseIndex);
      currentCourse = me[2].split("/").pop().replace(/_/g, " ").trim();
      coursePct = 0;
      continue;
    }
    const ms = reStats.exec(s);
    if (ms) {
      transferred = `${ms[1]} / ${ms[2]}`;
      coursePct = Math.max(0, Math.min(100, Number(ms[3])));
      speed = ms[4].startsWith("0 ") ? null : ms[4].trim();
      const rawEta = ms[5].trim();
      eta = !rawEta || rawEta === "-" || rawEta === "0s" || /[ywd]/.test(rawEta) ? null : rawEta;
      if (ms[6] != null && ms[7] != null) {
        filesDone = Number(ms[6]);
        filesTotal = Number(ms[7]);
      }
      continue;
    }
    const ma = reAct.exec(s);
    if (ma) {
      const name = ma[1].trim().split("/").pop() || ma[1].trim();
      const action = labels[ma[2]] || ma[2];
      lastFile = name;
      lastAction = action;
      recent.push({ name, action });
    }
  }
  const percent =
    courseTotal > 1 && courseIndex > 0
      ? Math.min(99, Math.round(((courseIndex - 1 + coursePct / 100) / courseTotal) * 100))
      : coursePct;
  return {
    percent,
    course_index: courseIndex,
    course_total: courseTotal,
    current_course: currentCourse,
    course_percent: coursePct,
    transferred,
    speed,
    eta,
    files_done: filesDone,
    files_total: filesTotal,
    last_file: lastFile,
    last_action: lastAction,
    recent_actions: recent.slice(-4).reverse(),
  };
}

/* Riassume lo stato in valori pronti per la UI (barra, etichette). */
function gdriveProgressInfo(status) {
  const p = status?.progress ? status.progress : parseGdriveLogFallback(status?.log);
  const running = !!status?.running;
  const total = Number(p.course_total || status?.total || 0);
  const index = Number(p.course_index || 0);
  const coursePct = Math.max(0, Math.min(100, Number(p.course_percent || 0)));
  let pct = Number.isFinite(Number(p.percent)) ? Number(p.percent) : 0;
  if (!running && status?.status === "done") pct = 100;
  if (!running && status?.status === "error" && total) {
    pct = Math.round((Number(status.done || 0) / total) * 100);
  }
  pct = Math.max(0, Math.min(100, Math.round(pct)));
  const hasStats = !!(p.transferred || p.files_total || coursePct > 0);
  const determinate = !running || pct > 0 || (index > 0 && total > 0) || hasStats;
  const barPct = running && determinate ? Math.max(pct, 3) : pct;
  const course = p.current_course || status?.current || null;
  const phase =
    p.phase ||
    (coursePct >= 100
      ? "Finalizzazione corso su Google Drive…"
      : p.transferred
        ? "Trasferimento file su Google Drive…"
        : p.last_file
          ? "Elaborazione file su Google Drive…"
          : "Confronto file locali con Google Drive…");
  const recentActions = Array.isArray(p.recent_actions) ? p.recent_actions : [];
  return {
    running,
    pct,
    barPct,
    determinate,
    total,
    index,
    course,
    coursePct,
    transferred: p.transferred || null,
    speed: p.speed || null,
    eta: fmtGdriveEta(p.eta),
    filesDone: p.files_done,
    filesTotal: p.files_total,
    lastFile: p.last_file || null,
    lastAction: p.last_action || null,
    recentActions,
    phase,
    elapsed: running ? fmtGdriveElapsed(status?.started_at || p.started_at) : null,
    lastActivityAgo: running ? fmtGdriveAgo(p.last_activity_at) : null,
  };
}

function updateGdriveMini(status) {
  const box = $("#gdrive-mini");
  if (!box) return;
  const info = gdriveProgressInfo(status);
  if (!status || !info.running) {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");
  const bar = $("#gdrive-mini-bar");
  const track = $("#gdrive-mini-track");
  bar.classList.toggle("indeterminate", !info.determinate);
  bar.classList.toggle("striped", info.determinate);
  bar.style.width = `${info.barPct}%`;
  if (info.determinate) track.setAttribute("aria-valuenow", String(info.pct));
  else track.removeAttribute("aria-valuenow");

  const badgeEl = $("#gdrive-mini-badge");
  if (badgeEl) {
    badgeEl.textContent =
      info.total > 1 && info.index
        ? `Sync Drive · Corso ${info.index}/${info.total}`
        : status.external
          ? "Sync automatica Drive"
          : "Sync Drive in corso";
  }
  $("#gdrive-mini-pct").textContent = info.determinate ? `${info.pct}%` : "…";
  $("#gdrive-mini-label").textContent = info.course
    ? info.course
    : info.phase;

  const sub = [];
  if (info.coursePct >= 100 && info.transferred) {
    sub.push(`${info.transferred} · Finalizzazione…`);
  } else {
    if (info.transferred) sub.push(info.transferred);
    if (info.eta) sub.push(`~${info.eta}`);
    else if (info.speed) sub.push(info.speed);
  }
  if (!sub.length && info.lastFile) {
    sub.push(`${info.lastAction ? `${info.lastAction}: ` : ""}${info.lastFile}`);
  }
  if (!sub.length) sub.push(info.phase);
  $("#gdrive-mini-sub").textContent = sub.join(" · ");
}

function setGdriveHint(status) {
  const el = $("#gdrive-sync-hint");
  if (el) {
    el.textContent = gdriveHintText(status);
    el.classList.toggle("hidden", !!status?.running);
  }
  updateGdriveMini(status);
  if (status) {
    const running = !!status.running;
    if (gdriveWasRunning && !running && !gdriveModalOpen) {
      if (status.status === "error") toast(status.message || "Sync Google Drive terminata con errori.", "error");
      else if (status.status === "done") toast(status.message || "Sync Google Drive completata.");
      else toast("Sync Google Drive terminata.");
    }
    gdriveWasRunning = running;
  }
}

/* Aggiorna la barra in sidebar anche a modal chiuso (sync esterne/systemd incluse). */
function startGdriveBackgroundPoll() {
  if (gdriveBgTimer) clearTimeout(gdriveBgTimer);
  const tick = async () => {
    if (!gdriveModalOpen && !document.hidden) await refreshGdriveHint();
    const fast = gdriveWasRunning && !document.hidden;
    gdriveBgTimer = setTimeout(tick, fast ? 3000 : 15000);
  };
  gdriveBgTimer = setTimeout(tick, 3000);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && !gdriveModalOpen) void refreshGdriveHint();
  });
}

async function refreshGdriveHint() {
  try {
    setGdriveHint(await api("/api/gdrive/status"));
  } catch (err) {
    setGdriveHint(null);
  }
}

function gdriveHeaderHtml() {
  return `<div class="flex items-start gap-3">
    <span class="shrink-0 w-10 h-10 rounded-xl bg-emerald-50 text-emerald-700 flex items-center justify-center">${svgIcon("cloud", "w-5 h-5")}</span>
    <div class="min-w-0 flex-1">
      <h3 class="text-lg font-bold text-slate-800">Sync Google Drive</h3>
      <p class="text-sm text-slate-500 mt-0.5">Sincronizza la gerarchia locale su Drive tramite <code>rclone sync --track-renames</code>.</p>
    </div>
    <button class="gdrive-close-btn icon-btn shrink-0" title="Chiudi" aria-label="Chiudi">${svgIcon("x", "w-4 h-4")}</button>
  </div>`;
}

function gdriveStatChip(label, value) {
  if (value === null || value === undefined || value === "") return "";
  return `<div class="rounded-lg border border-emerald-200 bg-white/70 px-2.5 py-1.5">
    <div class="text-[10px] uppercase tracking-wide text-slate-400">${esc(label)}</div>
    <div class="text-xs font-semibold text-slate-700 tabular-nums truncate">${esc(String(value))}</div>
  </div>`;
}

function gdriveRunningCard(status) {
  const info = gdriveProgressInfo(status);
  const external = !!status?.external;
  const startPct = Math.min(gdriveLastModalPct, info.barPct);
  const headline = info.determinate ? `${info.pct}%` : "…";
  const courseLine = info.course
    ? `${info.total > 1 && info.index ? `Corso ${info.index} di ${info.total} · ` : ""}<span class="font-semibold text-slate-800">${esc(info.course)}</span>`
    : `<span class="font-medium">${esc(info.phase)}</span>`;
  const files =
    info.filesTotal ? `${info.filesDone ?? 0} / ${info.filesTotal}` : null;
  const coursesChip =
    info.total > 1 && info.index ? `${info.index} / ${info.total}` : null;
  const etaValue = info.eta
    ? `~${info.eta}`
    : info.coursePct >= 100
      ? "finalizzazione…"
      : info.running
        ? "calcolo…"
        : null;
  const stats = [
    gdriveStatChip("Corsi", coursesChip),
    gdriveStatChip("Tempo rimasto (corso)", etaValue),
    gdriveStatChip("Dati (corso)", info.transferred),
    gdriveStatChip("Velocità", info.speed),
    gdriveStatChip("File (corso)", files),
  ].join("");
  const showCourseBar = info.total > 1 && info.index > 0;

  const recentItems = info.recentActions.length
    ? info.recentActions
    : info.lastFile
      ? [{ name: info.lastFile, action: info.lastAction || "" }]
      : [];
  const recentHtml = recentItems.length
    ? `<div class="rounded-lg border border-emerald-200 bg-white/70 px-3 py-2 space-y-1">
        <div class="text-[10px] font-semibold uppercase tracking-wide text-slate-400">Attività recente</div>
        <ul class="space-y-1">
          ${recentItems
            .map(
              (item) => `<li class="flex items-center justify-between gap-2 text-[11px] text-slate-700">
                <span class="flex items-center gap-1.5 min-w-0">
                  <span class="w-1.5 h-1.5 rounded-full bg-emerald-500 shrink-0"></span>
                  <span class="truncate" title="${esc(item.name)}">${esc(item.name)}</span>
                </span>
                ${item.action ? `<span class="shrink-0 text-[10px] text-emerald-700 font-medium">${esc(item.action)}</span>` : ""}
              </li>`
            )
            .join("")}
        </ul>
      </div>`
    : "";

  const metaParts = [];
  if (info.elapsed) metaParts.push(`In corso da ${info.elapsed}`);
  if (info.lastActivityAgo) metaParts.push(`Aggiornato ${info.lastActivityAgo}`);

  return `<div class="mt-3 rounded-xl border border-emerald-200 bg-emerald-50/70 px-4 py-3.5 text-emerald-800 space-y-3">
    <div class="flex items-center justify-between gap-3">
      <div class="min-w-0">
        <div class="flex items-center gap-2 text-sm font-semibold">
          <svg class="w-4 h-4 animate-spin shrink-0" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" aria-hidden="true"><path d="M21 12a9 9 0 1 1-6.2-8.56"/></svg>
          <span class="truncate">${external ? "Sincronizzazione automatica in corso" : "Sincronizzazione in corso"}</span>
        </div>
        <div class="text-[11px] text-emerald-700 mt-0.5 truncate">${esc(info.phase)}</div>
      </div>
      <span class="text-2xl font-bold tabular-nums shrink-0">${headline}</span>
    </div>
    <div class="h-3 rounded-full bg-emerald-100 overflow-hidden" role="progressbar" aria-valuemin="0" aria-valuemax="100" ${info.determinate ? `aria-valuenow="${info.pct}"` : ""}>
      <div id="gdrive-modal-bar" data-target="${info.barPct}" class="gdrive-bar h-full rounded-full bg-emerald-600 ${info.determinate ? "striped" : "indeterminate"}" style="width:${startPct}%"></div>
    </div>
    <div class="text-xs text-emerald-800 truncate">${courseLine}</div>
    ${
      showCourseBar
        ? `<div class="flex items-center gap-2 text-[11px] text-emerald-700">
            <span class="shrink-0">Corso attuale</span>
            <div class="flex-1 h-2 rounded-full bg-emerald-100 overflow-hidden"><div class="gdrive-bar h-full rounded-full bg-emerald-500" style="width:${info.coursePct}%"></div></div>
            <span class="shrink-0 font-semibold tabular-nums">${info.coursePct}%</span>
          </div>`
        : ""
    }
    ${stats ? `<div class="grid grid-cols-2 gap-2">${stats}</div>` : ""}
    ${recentHtml}
    <div class="flex flex-wrap items-center justify-between gap-2 text-[11px] text-emerald-700">
      <span>${esc(metaParts.join(" · "))}</span>
      ${external ? `<span>Avviata dal sistema</span>` : ""}
    </div>
  </div>`;
}

function gdriveFinishedCard(status) {
  const info = gdriveProgressInfo(status);
  const isError = status?.status === "error";
  const tone = isError
    ? { box: "border-rose-200 bg-rose-50 text-rose-700", track: "bg-rose-50", bar: "bg-rose-500" }
    : { box: "border-emerald-200 bg-emerald-50 text-emerald-700", track: "bg-emerald-100", bar: "bg-emerald-600" };
  const title = isError ? "Sincronizzazione terminata con errori" : "Sincronizzazione completata";
  return `<div class="mt-3 rounded-xl border ${tone.box} px-4 py-3 space-y-2">
    <div class="flex items-center justify-between gap-2 text-sm font-semibold">
      <span class="flex items-center gap-2">${svgIcon(isError ? "x" : "check", "w-4 h-4")}${title}</span>
      <span class="tabular-nums">${info.pct}%</span>
    </div>
    <div class="h-2 rounded-full ${tone.track} overflow-hidden"><div class="h-full rounded-full ${tone.bar}" style="width:${info.pct}%"></div></div>
    <div class="text-xs">${esc(status.message || "")}</div>
  </div>`;
}

function renderGdriveModal(status) {
  const running = !!status?.running;
  const available = status?.available !== false;
  const logText = String(status?.log || "").trim();
  const logWasOpen = !!$("#gdrive-log-details")?.open;

  let stateBanner = "";
  if (!available) {
    stateBanner = `<div class="mt-3 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2.5 text-xs text-rose-700">Binario <code>rclone</code> non trovato sul sistema.</div>`;
  } else if (running) {
    stateBanner = gdriveRunningCard(status);
  } else if (status?.status === "error" || status?.status === "done") {
    stateBanner = gdriveFinishedCard(status);
  } else if (status?.message) {
    stateBanner = `<div class="mt-3 rounded-xl border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs text-slate-600">${esc(status.message)}</div>`;
  }

  const meta = `<div class="mt-3 flex flex-wrap items-center gap-1.5 text-[11px]">
    <span class="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-slate-600">Remote: <code>${esc(status?.remote || "gdrive:MyBeep")}</code></span>
    ${status?.finished_at ? `<span class="inline-flex items-center gap-1 rounded-full border border-slate-200 bg-slate-50 px-2.5 py-1 text-slate-600">Ultimo completato: ${esc(fmtDateTime(status.finished_at))}</span>` : ""}
  </div>`;

  const logBox = logText
    ? `<details id="gdrive-log-details" class="mt-3" ${logWasOpen ? "open" : ""}>
        <summary class="cursor-pointer select-none inline-flex items-center gap-1 text-xs font-medium text-slate-500 hover:text-slate-700"><span class="chev">${svgIcon("chevron", "w-3.5 h-3.5")}</span>Dettagli tecnici (log rclone)</summary>
        <pre id="gdrive-log" class="mt-2 max-h-52 overflow-y-auto rounded-xl border border-slate-200 bg-slate-50 p-3 text-[11px] leading-relaxed text-slate-600 whitespace-pre-wrap break-all">${esc(logText)}</pre>
      </details>`
    : `<p class="mt-3 text-xs text-slate-400">Nessun log disponibile al momento.</p>`;

  const footer = `<div class="flex justify-end gap-2 pt-4">
    <button class="gdrive-close-btn rounded-xl border border-slate-300 px-4 py-2 text-sm text-slate-600 hover:bg-slate-50 transition">Chiudi</button>
    ${
      running && status?.can_stop
        ? `<button id="gdrive-stop" class="rounded-xl bg-rose-600 hover:bg-rose-700 px-4 py-2 text-sm font-semibold text-white transition">Interrompi</button>`
        : `<button id="gdrive-start" ${!available || running ? "disabled" : ""} class="flex items-center gap-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 px-4 py-2 text-sm font-semibold text-white transition ${!available || running ? "opacity-50 cursor-not-allowed" : ""}">${svgIcon("cloud", "w-4 h-4")}Sincronizza tutto</button>`
    }
  </div>`;

  openModal(`${gdriveHeaderHtml()}${meta}${stateBanner}${logBox}${footer}`);
  const logEl = $("#gdrive-log");
  if (logEl) logEl.scrollTop = logEl.scrollHeight;
  const modalBar = $("#gdrive-modal-bar");
  if (modalBar) {
    const target = Number(modalBar.dataset.target || 0);
    void modalBar.offsetWidth; // forza il reflow per animare dalla larghezza precedente
    modalBar.style.width = `${target}%`;
    gdriveLastModalPct = target;
  } else {
    gdriveLastModalPct = 0;
  }

  $("#modal-overlay").onclick = (ev) => {
    if (ev.target === $("#modal-overlay")) closeModal();
  };
  $("#modal-box").querySelectorAll(".gdrive-close-btn").forEach((btn) => {
    btn.onclick = () => closeModal();
  });
  const startBtn = $("#gdrive-start");
  if (startBtn) {
    startBtn.onclick = () => void triggerGdriveSync({});
  }
  const stopBtn = $("#gdrive-stop");
  if (stopBtn) {
    stopBtn.onclick = async () => {
      try {
        await api("/api/gdrive/stop", { method: "POST" });
        toast("Richiesta di interruzione inviata.");
      } catch (err) {
        toast(err.message, "error");
      }
      await loadGdriveStatus();
    };
  }
}

async function loadGdriveStatus() {
  stopGdrivePolling();
  let status = null;
  try {
    status = await api("/api/gdrive/status");
  } catch (err) {
    if (gdriveModalOpen) toast(err.message, "error");
    return;
  }
  setGdriveHint(status);
  if (!gdriveModalOpen) return;
  renderGdriveModal(status);
  if (status.running) {
    gdrivePollTimer = setTimeout(() => {
      void loadGdriveStatus();
    }, 2000);
  }
}

function openGdriveModal() {
  gdriveModalOpen = true;
  stopGdrivePolling();
  openModal(`${gdriveHeaderHtml()}<div class="py-8 text-center text-sm text-slate-400">Controllo Google Drive…</div>`);
  $("#modal-overlay").onclick = (ev) => {
    if (ev.target === $("#modal-overlay")) closeModal();
  };
  $("#modal-box").querySelectorAll(".gdrive-close-btn").forEach((btn) => {
    btn.onclick = () => closeModal();
  });
  void loadGdriveStatus();
}

async function triggerGdriveSync(payload = {}) {
  if (gdriveRequestBusy) return;
  gdriveRequestBusy = true;
  if (!gdriveModalOpen) {
    openGdriveModal();
  }
  try {
    await api("/api/gdrive/sync", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload || {}),
    });
    toast(
      payload?.folder_name
        ? "Sincronizzazione Google Drive avviata per il corso."
        : "Sincronizzazione Google Drive avviata."
    );
  } catch (err) {
    toast(err.message, "error");
  } finally {
    gdriveRequestBusy = false;
    await loadGdriveStatus();
  }
}

/* ---------------- Bootstrap ---------------- */

async function loadCourses(trackRevision = true) {
  state.courses = await api("/api/courses");
  renderDegreeSelect();
  renderSidebar();
  render();
  if (trackRevision) {
    try {
      dataRevision = (await api("/api/revision")).revision || dataRevision;
    } catch (err) {
      /* il polling aggiornerà la revisione al prossimo giro */
    }
  }
}

function autoRefreshAllowed() {
  if (document.hidden) return false;
  if (activeDrag) return false;
  if (openCustomSelect) return false;
  if (!$("#modal-overlay").classList.contains("hidden")) return false;
  if (!$("#dialog-overlay").classList.contains("hidden")) return false;
  return true;
}

async function refreshFromServer(revision) {
  const main = document.querySelector("main");
  const scrollY = window.scrollY;
  const mainScroll = main ? main.scrollTop : 0;
  await loadDegrees();
  await loadCourses(false);
  dataRevision = revision;
  if (main) main.scrollTop = mainScroll;
  window.scrollTo(0, scrollY);
}

async function checkForUpdates() {
  if (revisionBusy || !autoRefreshAllowed()) return;
  revisionBusy = true;
  try {
    const revision = (await api("/api/revision")).revision || null;
    if (!revision) return;
    if (dataRevision === null) {
      dataRevision = revision;
      return;
    }
    if (revision === dataRevision) return;
    if (!autoRefreshAllowed()) return;
    await refreshFromServer(revision);
  } catch (err) {
    /* server momentaneamente irraggiungibile: riprovo al prossimo giro */
  } finally {
    revisionBusy = false;
  }
}

function startAutoRefresh() {
  if (revisionTimer) return;
  revisionTimer = setInterval(() => {
    void checkForUpdates();
  }, REVISION_POLL_MS);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) void checkForUpdates();
  });
  window.addEventListener("focus", () => {
    void checkForUpdates();
  });
}

let _lastRenderedViewKey = null;

function render() {
  const viewKey = state.selected ? `detail:${state.selected}` : `grid:${state.degree || ""}:${state.year ?? ""}:${state.examFilter}`;
  const changed = viewKey !== _lastRenderedViewKey;
  _lastRenderedViewKey = viewKey;
  if (state.selected) renderDetail();
  else renderGrid();
  if (changed) {
    const content = $("#content");
    if (content) {
      content.classList.remove("view-enter");
      void content.offsetWidth;
      content.classList.add("view-enter");
    }
  }
  saveDeviceViewState();
  if (typeof window.updateOnboardingBanner === "function") {
    window.updateOnboardingBanner(state.courses.length);
  }
}

async function loadDegrees() {
  try {
    state.degrees = await api("/api/degrees");
  } catch (err) {
    state.degrees = [];
  }
  if (state.degree && !state.degrees.some((d) => d.name === state.degree)) {
    state.degree = null;
  }
  renderDegreeSelect();
}

function selectedDegree() {
  return state.degrees.find((d) => d.name === state.degree) || null;
}

async function addDegree() {
  const name = await promptModal({
    title: "Nuovo percorso di studi",
    message: "Crea un nuovo percorso per organizzare corsi e materiali. Potrai assegnargli i corsi dal form \"Nuovo corso\".",
    placeholder: "Es. Ingegneria Informatica",
    confirmLabel: "Crea percorso",
    iconName: "folder-plus",
  });
  if (!name) return;
  if (state.degrees.some((d) => d.name.toLowerCase() === name.toLowerCase())) {
    toast(`Il percorso "${name}" esiste già.`, "error");
    return;
  }
  try {
    state.degrees = await api("/api/degrees", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    state.degree = name;
    state.year = null;
    state.selected = null;
    history.replaceState(null, "", location.pathname);
    await loadDegrees();
    await loadCourses();
    toast(`Percorso di studi "${name}" creato.`);
  } catch (err) {
    toast(err.message, "error");
  }
}

async function renameDegree() {
  const current = selectedDegree();
  if (!current) {
    toast("Seleziona prima un percorso di studi dal menu.", "error");
    return;
  }
  const name = await promptModal({
    title: "Rinomina percorso di studi",
    message: "Tutti i corsi del percorso verranno aggiornati automaticamente.",
    value: current.name,
    confirmLabel: "Rinomina percorso",
    iconName: "pencil",
  });
  if (!name || name === current.name) return;
  try {
    const res = await api(`/api/degrees/${encodeURIComponent(current.id)}/rename`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name }),
    });
    state.degree = res.name;
    await loadDegrees();
    await loadCourses();
    toast(`Percorso rinominato in "${res.name}". Corsi aggiornati: ${res.courses_updated}.`);
  } catch (err) {
    toast(err.message, "error");
  }
}

async function deleteDegree() {
  const current = selectedDegree();
  if (!current) {
    toast("Seleziona prima un percorso di studi dal menu.", "error");
    return;
  }
  const ok = await confirmModal({
    title: "Elimina percorso di studi",
    message: `"${current.name}" verrà rimosso dall'elenco. Puoi eliminarlo solo se non contiene corsi.`,
    confirmLabel: "Elimina percorso",
  });
  if (!ok) return;
  try {
    await api(`/api/degrees/${encodeURIComponent(current.id)}/delete`, { method: "POST" });
    state.degree = null;
    await loadDegrees();
    await loadCourses();
    toast("Percorso di studi eliminato.");
  } catch (err) {
    toast(err.message, "error");
  }
}

async function init() {
  initTheme();
  enhanceSelect($("#degree-select"));
  // Lancia tutte le fetch iniziali in parallelo per avvio istantaneo
  const revPromise = api("/api/revision").catch(() => ({ revision: null }));
  const coursesPromise = api("/api/courses");
  await loadDegrees();
  $("#search-input").addEventListener("input", (ev) => {
    state.query = ev.target.value.trim();
    state.selected = null;
    render();
  });
  $("#add-course-btn").addEventListener("click", () => openCourseModal(null));
  $("#sync-btn").addEventListener("click", openSyncModal);
  $("#gdrive-sync-btn").addEventListener("click", openGdriveModal);
  $("#add-degree-btn").addEventListener("click", addDegree);
  $("#rename-degree-btn").addEventListener("click", renameDegree);
  $("#delete-degree-btn").addEventListener("click", deleteDegree);
  window.addEventListener("blur", resetDragState);
  window.addEventListener("dragover", (ev) => {
    if (isExternalFileDrag(ev)) ev.preventDefault();
  });
  window.addEventListener("drop", (ev) => {
    if (isExternalFileDrag(ev)) {
      ev.preventDefault();
      resetDragState();
    }
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key !== "Escape") return;
    if (!$("#dialog-overlay").classList.contains("hidden")) {
      closeDialog(null);
    } else if (!$("#modal-overlay").classList.contains("hidden")) {
      closeModal();
    }
  });
  const savedView = loadDeviceViewState();
  if (savedView) {
    if (savedView.degree && state.degrees.some((d) => d.name === savedView.degree)) {
      state.degree = savedView.degree;
    }
    if (savedView.year != null && Number.isFinite(Number(savedView.year))) {
      state.year = Number(savedView.year);
    }
    if (["all", "in_corso", "superato"].includes(savedView.examFilter)) {
      state.examFilter = savedView.examFilter;
    }
    renderDegreeSelect();
  }

  try {
    const [revRes, coursesRes] = await Promise.all([revPromise, coursesPromise]);
    dataRevision = revRes?.revision || null;
    state.courses = Array.isArray(coursesRes) ? coursesRes : [];
    renderSidebar();
    render();
  } catch (err) {
    $("#content").innerHTML = `<div class="text-center py-24 text-red-500">Errore di caricamento: ${esc(err.message)}</div>`;
  }
  void refreshSyncHint();
  void refreshGdriveHint();
  startGdriveBackgroundPoll();
  $("#gdrive-mini")?.addEventListener("click", openGdriveModal);

  const hashKey = decodeURIComponent(location.hash.replace(/^#\/?/, ""));
  const courseExists = (k) => k && state.courses.some((c) => `${c.year_folder}/${c.folder_name}` === k);
  let initialSelected = null;
  if (courseExists(hashKey)) {
    initialSelected = hashKey;
  } else if (savedView && courseExists(savedView.selected)) {
    initialSelected = savedView.selected;
  }

  deviceStateHydrated = true;
  if (initialSelected) {
    state.selected = initialSelected;
    history.replaceState(null, "", `#${initialSelected}`);
    render();
    if (savedView && savedView.recordingsModalCourse === initialSelected) {
      const targetCourse = state.courses.find((c) => `${c.year_folder}/${c.folder_name}` === initialSelected);
      if (targetCourse) openRecordingsModal(targetCourse);
    }
  } else {
    saveDeviceViewState();
  }

  // Se l'utente torna indietro da un video su tablet e il modal delle registrazioni
  // era aperto ma è stato chiuso/ricaricato dal browser, lo riapriamo automaticamente.
  window.addEventListener("pageshow", () => {
    const view = loadDeviceViewState();
    if (
      view &&
      view.recordingsModalCourse &&
      view.recordingsModalCourse === state.selected &&
      $("#modal-overlay").classList.contains("hidden")
    ) {
      const c = state.courses.find((x) => `${x.year_folder}/${x.folder_name}` === state.selected);
      if (c) openRecordingsModal(c);
    }
  });

  startAutoRefresh();
}

init();

/* MyBeep — Pannello Impostazioni (Aspetto, Google Drive, PoliMi / WeSync, Nuovo Utente) */
(() => {
  "use strict";

  const STYLES = [
    {
      id: "noctalia",
      name: "Noctalia",
      desc: "Ossidiana, grafite e bordi sottili stile CachyOS / Niri",
      preview: "linear-gradient(135deg, #0d0c0c 0%, #1c1e22 65%, #343842 100%)",
      dot: "#e4e6eb",
    },
    {
      id: "glass",
      name: "Glass",
      desc: "Vetro satinato, sfocatura morbida e riflessi luminosi",
      preview: "radial-gradient(circle at 20% 20%, rgba(200,210,226,.35), #14171c 70%)",
      dot: "#cfd6e4",
    },
    {
      id: "soft-ios",
      name: "Soft iOS",
      desc: "Angoli arrotondati, pillole e ombre morbide stile Apple",
      preview: "linear-gradient(135deg, #0a0a0c 0%, #1c1c1e 60%, #2c2c2e 100%)",
      dot: "#f5f5f7",
    },
    {
      id: "classic",
      name: "Classic",
      desc: "Tema indaco/slate classico originale di MyBeep",
      preview: "linear-gradient(135deg, #0b1220 0%, #1e2a4a 65%, #4f46e5 100%)",
      dot: "#818cf8",
    },
  ];

  const PALETTES = [
    { id: "auto", name: "Auto Noctalia", swatch: "#a8aeb8" },
    { id: "obsidian", name: "Obsidian Silver", swatch: "#e4e6eb" },
    { id: "midnight", name: "Midnight Blue", swatch: "#8eb4e6" },
    { id: "warm", name: "Warm Graphite", swatch: "#cbb9a1" },
  ];

  let activeTab = "appearance";
  let accountsData = null;
  let backupInspect = null;
  let oauthPollTimer = null;
  let restorePollTimer = null;
  let pendingPolimiOtpToken = null;
  let modalOpen = false;

  const esc = (s) =>
    String(s ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");

  function notify(msg, type = "success") {
    if (typeof window.toast === "function") {
      window.toast(msg, type);
    } else {
      console.log(`[${type}] ${msg}`);
    }
  }

  async function reqJson(url, opts = {}) {
    const res = await fetch(url, {
      headers: { "Content-Type": "application/json", ...(opts.headers || {}) },
      ...opts,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.detail || data.message || `Errore HTTP ${res.status}`);
    }
    return data;
  }

  function getUiStyle() {
    return document.documentElement.dataset.uiStyle || localStorage.getItem("mybeep-ui-style") || "noctalia";
  }

  function setUiStyle(styleId) {
    document.documentElement.dataset.uiStyle = styleId;
    try { localStorage.setItem("mybeep-ui-style", styleId); } catch (_) {}
  }

  function getUiPalette() {
    return document.documentElement.dataset.uiPalette || localStorage.getItem("mybeep-ui-palette") || "auto";
  }

  function setUiPalette(paletteId) {
    document.documentElement.dataset.uiPalette = paletteId;
    try { localStorage.setItem("mybeep-ui-palette", paletteId); } catch (_) {}
  }

  function isDark() {
    return document.documentElement.classList.contains("dark");
  }

  function setDark(dark) {
    document.documentElement.classList.toggle("dark", dark);
    try { localStorage.setItem("mybeep-theme", dark ? "dark" : "light"); } catch (_) {}
    const btn = document.getElementById("theme-toggle");
    if (btn) {
      const label = dark ? "Attiva modalità chiara" : "Attiva modalità scura";
      btn.title = label;
      btn.setAttribute("aria-label", label);
    }
  }

  function stopPolls() {
    if (oauthPollTimer) { clearInterval(oauthPollTimer); oauthPollTimer = null; }
    if (restorePollTimer) { clearInterval(restorePollTimer); restorePollTimer = null; }
  }

  // Osserva la chiusura del modal per fermare eventuali polling attivi
  function watchModalClose() {
    const overlay = document.getElementById("modal-overlay");
    if (!overlay || overlay.dataset.settingsObserver) return;
    overlay.dataset.settingsObserver = "1";
    const obs = new MutationObserver(() => {
      if (overlay.classList.contains("hidden") && modalOpen) {
        modalOpen = false;
        stopPolls();
      }
    });
    obs.observe(overlay, { attributes: true, attributeFilter: ["class"] });
  }

  async function fetchAccounts() {
    try {
      accountsData = await reqJson("/api/settings/accounts");
    } catch (err) {
      notify(err.message, "error");
    }
    return accountsData;
  }

  function renderAppearanceTab() {
    const curStyle = getUiStyle();
    const curPalette = getUiPalette();
    const dark = isDark();
    const hasNoctalia = accountsData?.local?.has_noctalia_palette;

    return `
      <div class="space-y-5">
        <div>
          <label class="block text-xs font-semibold uppercase tracking-wide text-slate-400 mb-2">Modalità</label>
          <div class="grid grid-cols-2 gap-2">
            <button type="button" data-set-mode="dark"
              class="style-option-card flex items-center justify-center gap-2 py-2.5 text-sm font-semibold ${dark ? "selected" : ""}">
              🌙 Scuro
            </button>
            <button type="button" data-set-mode="light"
              class="style-option-card flex items-center justify-center gap-2 py-2.5 text-sm font-semibold ${!dark ? "selected" : ""}">
              ☀️ Chiaro
            </button>
          </div>
        </div>

        <div>
          <label class="block text-xs font-semibold uppercase tracking-wide text-slate-400 mb-2">Stile interfaccia</label>
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
            ${STYLES.map((st) => `
              <button type="button" data-set-style="${st.id}"
                class="style-option-card ${curStyle === st.id ? "selected" : ""}">
                <div class="flex items-center justify-between gap-2 mb-2">
                  <span class="text-sm font-bold text-slate-800">${esc(st.name)}</span>
                  <span class="w-3 h-3 rounded-full shrink-0" style="background:${st.dot}; box-shadow: 0 0 0 2px rgba(255,255,255,.15);"></span>
                </div>
                <div class="h-8 rounded-lg mb-2 border border-slate-200" style="background:${st.preview};"></div>
                <p class="text-[11px] text-slate-500 leading-snug">${esc(st.desc)}</p>
              </button>
            `).join("")}
          </div>
        </div>

        <div>
          <div class="flex items-center justify-between gap-2 mb-2">
            <label class="block text-xs font-semibold uppercase tracking-wide text-slate-400">Palette colori (modalità scura)</label>
            ${hasNoctalia ? `<span class="text-[10px] font-semibold px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">Noctalia rilevato</span>` : ""}
          </div>
          <div class="flex flex-wrap gap-2">
            ${PALETTES.map((pal) => `
              <button type="button" data-set-palette="${pal.id}"
                class="palette-chip ${curPalette === pal.id ? "selected" : ""}">
                <span class="w-3 h-3 rounded-full shrink-0" style="background:${pal.swatch};"></span>
                ${esc(pal.name)}
              </button>
            `).join("")}
          </div>
        </div>
      </div>
    `;
  }

  function renderBackupBox() {
    const gd = accountsData?.gdrive;
    const restore = gd?.restore || {};
    const auth = gd?.auth || {};
    const backup = backupInspect || auth.backup;

    if (restore.status === "running") {
      const pct = restore.total > 0 ? Math.round((restore.done / restore.total) * 100) : 0;
      return `
        <div class="mt-3 p-3.5 rounded-xl border border-emerald-200 bg-emerald-50/70 space-y-2">
          <div class="flex items-center justify-between gap-2 text-xs font-semibold text-emerald-800">
            <span>Ripristino da Google Drive in corso…</span>
            <span class="tabular-nums">${restore.done}/${restore.total || "?"} (${pct}%)</span>
          </div>
          <div class="h-2 rounded-full bg-emerald-100 overflow-hidden">
            <div class="gdrive-bar striped h-full rounded-full bg-emerald-600" style="width:${restore.total > 0 ? pct : 35}%"></div>
          </div>
          <div class="flex items-center justify-between gap-2">
            <span class="text-[11px] text-slate-500 truncate">${esc(restore.current || restore.message || "")}</span>
            <button type="button" id="st-restore-stop" class="text-[11px] font-semibold text-rose-500 hover:underline shrink-0">Ferma</button>
          </div>
        </div>
      `;
    }

    if (restore.status === "done" && restore.message) {
      return `
        <div class="mt-3 p-3 rounded-xl border border-emerald-200 bg-emerald-50 text-xs text-emerald-800 flex items-center justify-between gap-2">
          <span>✅ ${esc(restore.message)}</span>
          <button type="button" id="st-reload-now" class="shrink-0 rounded-lg bg-emerald-600 text-white px-2.5 py-1 text-[11px] font-semibold">Ricarica</button>
        </div>
      `;
    }

    if (backup && backup.configured) {
      if (backup.has_backup) {
        const degList = (backup.degrees || []).join(", ");
        return `
          <div class="mt-3 p-3.5 rounded-xl border border-indigo-200 bg-indigo-50/60 space-y-2.5">
            <div class="text-xs font-bold text-indigo-800">
              ☁️ Trovato backup su Drive: ${backup.course_count} corsi
            </div>
            ${degList ? `<p class="text-[11px] text-slate-500">Percorsi trovati: <strong class="text-slate-700">${esc(degList)}</strong></p>` : ""}
            <p class="text-[11px] text-slate-500 leading-relaxed">
              Puoi ripristinare automaticamente tutti i corsi, le sottocartelle, i libri, le note e i voti degli esami da questo account Google, oppure ignorare e iniziare da zero.
            </p>
            <div class="flex flex-wrap gap-2">
              <button type="button" id="st-restore-start"
                class="rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold px-3 py-2 transition">
                ⬇ Ripristina tutto da Drive
              </button>
              <button type="button" id="st-backup-dismiss"
                class="rounded-lg border border-slate-300 hover:bg-slate-50 text-slate-600 text-xs font-semibold px-3 py-2 transition">
                Inizia da zero
              </button>
            </div>
          </div>
        `;
      }
      return `
        <div class="mt-3 p-3 rounded-xl border border-slate-200 bg-slate-50 text-xs text-slate-600">
          ✨ Nessun backup trovato su <code>${esc(backup.remote || "gdrive:MyBeep")}</code> — questo account è pronto per iniziare da zero!
        </div>
      `;
    }

    return "";
  }

  function renderAccountsTab() {
    const gd = accountsData?.gdrive || {};
    const auth = gd.auth || {};
    const polimi = accountsData?.polimi || {};
    const ws = accountsData?.webeepsync || {};

    const driveBadge = gd.configured
      ? `<span class="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">Collegato (${esc(gd.remote || "gdrive:MyBeep")})</span>`
      : `<span class="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-amber-50 text-amber-700 border border-amber-200">Non collegato</span>`;

    const polimiBadge = polimi.logged_in
      ? `<span class="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">Connesso</span>`
      : `<span class="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-amber-50 text-amber-700 border border-amber-200">Non connesso</span>`;

    const wsBadge = ws.available && ws.logged_in
      ? `<span class="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">Online & connesso</span>`
      : ws.available
      ? `<span class="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-amber-50 text-amber-700 border border-amber-200">Online (login richiesto)</span>`
      : `<span class="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-slate-100 text-slate-500 border border-slate-200">Offline</span>`;

    return `
      <div class="space-y-4">
        <!-- Google Drive Card -->
        <div class="p-4 rounded-xl border border-slate-200 bg-slate-50/70 space-y-2.5">
          <div class="flex items-center justify-between gap-2 flex-wrap">
            <div>
              <h4 class="text-sm font-bold text-slate-800">Google Drive (Backup & Ripristino)</h4>
              <p class="text-[11px] text-slate-500">Collega il tuo account Google: se esiste già un backup su Drive puoi ripristinarlo in 1 clic.</p>
            </div>
            ${driveBadge}
          </div>

          ${auth.status === "pending" || auth.status === "checking" ? `
            <div class="p-3 rounded-xl border border-indigo-200 bg-indigo-50/60 space-y-2">
              <p class="text-xs text-indigo-800 font-medium">${esc(auth.message || "In attesa del login Google…")}</p>
              <div class="flex flex-wrap items-center gap-2">
                ${auth.auth_url ? `<a href="${esc(auth.auth_url)}" target="_blank" rel="noopener"
                  class="rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold px-3 py-1.5 transition">
                  Apri login Google ↗
                </a>` : ""}
                <button type="button" id="st-gdrive-cancel"
                  class="rounded-lg border border-slate-300 text-slate-600 text-xs font-semibold px-3 py-1.5 hover:bg-slate-50">
                  Annulla
                </button>
              </div>
            </div>
          ` : `
            ${auth.status === "error" && auth.message ? `<p class="text-xs text-rose-600">${esc(auth.message)}</p>` : ""}
            <div class="flex flex-wrap gap-2">
              <button type="button" id="st-gdrive-login"
                class="rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold px-3 py-2 transition">
                ${gd.configured ? "🔄 Cambia account Google" : "🔗 Collega account Google"}
              </button>
              ${gd.configured ? `
                <button type="button" id="st-gdrive-inspect"
                  class="rounded-lg border border-slate-300 hover:bg-slate-50 text-slate-700 text-xs font-semibold px-3 py-2 transition">
                  🔍 Controlla backup su Drive
                </button>
                <button type="button" id="st-gdrive-disconnect"
                  class="rounded-lg border border-rose-200 hover:bg-rose-50 text-rose-600 text-xs font-semibold px-3 py-2 transition">
                  Disconnetti
                </button>
              ` : ""}
            </div>
            <details class="mt-2 rounded-lg border border-slate-200 px-3 py-2 text-xs">
              <summary class="cursor-pointer font-semibold text-slate-500 select-none">
                ⚙️ Client ID / Secret Google personale (consigliato se Google mostra Errore 403 rate_limit_exceeded)
              </summary>
              <div class="mt-2.5 space-y-2">
                <p class="text-[11px] text-slate-500 leading-relaxed">
                  Google limita spesso il Client ID condiviso di rclone (<code>403 rate_limit_exceeded</code>). Inserendo il tuo Client ID OAuth gratuito da Google Cloud Console non avrai più limiti.
                </p>
                <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
                  <input id="st-gdrive-client-id" type="text" placeholder="Client ID (xxx.apps.googleusercontent.com)"
                    class="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs">
                  <input id="st-gdrive-client-secret" type="password" placeholder="Client Secret (GOCSPX-...)"
                    class="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs">
                </div>
              </div>
            </details>
          `}
          ${renderBackupBox()}
        </div>

        <!-- PoliMi Card -->
        <div class="p-4 rounded-xl border border-slate-200 bg-slate-50/70 space-y-3">
          <div class="flex items-center justify-between gap-2 flex-wrap">
            <div>
              <h4 class="text-sm font-bold text-slate-800">Account PoliMi (WeBeep & Registrazioni)</h4>
              <p class="text-[11px] text-slate-500">Accedi con Codice Persona e password (mai salvati su disco) oppure importa la sessione da Firefox.</p>
            </div>
            ${polimiBadge}
          </div>

          ${pendingPolimiOtpToken ? `
            <form id="st-polimi-otp-form" class="flex flex-wrap gap-2 items-center">
              <input id="st-polimi-otp" type="text" inputmode="numeric" placeholder="Codice OTP PoliMi…" required
                class="flex-1 min-w-[160px] rounded-lg border border-slate-300 px-3 py-1.5 text-xs">
              <button type="submit" class="rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold px-3 py-1.5">
                Verifica OTP
              </button>
            </form>
          ` : `
            <form id="st-polimi-login-form" class="grid grid-cols-1 sm:grid-cols-2 gap-2">
              <input id="st-polimi-user" type="text" autocomplete="username" placeholder="Codice Persona (es. 10123456)"
                class="rounded-lg border border-slate-300 px-3 py-1.5 text-xs">
              <input id="st-polimi-pass" type="password" autocomplete="current-password" placeholder="Password PoliMi"
                class="rounded-lg border border-slate-300 px-3 py-1.5 text-xs">
              <div class="sm:col-span-2 flex flex-wrap gap-2">
                <button type="submit" class="rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold px-3 py-1.5 transition">
                  Accedi con PoliMi
                </button>
                <button type="button" id="st-polimi-firefox"
                  class="rounded-lg border border-slate-300 hover:bg-slate-50 text-slate-700 text-xs font-semibold px-3 py-1.5 transition">
                  🦊 Importa da Firefox
                </button>
                ${polimi.logged_in ? `
                  <button type="button" id="st-polimi-logout"
                    class="rounded-lg border border-rose-200 hover:bg-rose-50 text-rose-600 text-xs font-semibold px-3 py-1.5 transition">
                    Disconnetti
                  </button>
                ` : ""}
              </div>
            </form>
          `}
        </div>

        <!-- WeBeep Sync Card -->
        <div class="p-4 rounded-xl border border-slate-200 bg-slate-50/70 space-y-2.5">
          <div class="flex items-center justify-between gap-2 flex-wrap">
            <div>
              <h4 class="text-sm font-bold text-slate-800">WeBeep Sync (Bridge locale / CieID)</h4>
              <p class="text-[11px] text-slate-500">App desktop per scaricare automaticamente nuovi file da WeBeep con login CieID.</p>
            </div>
            ${wsBadge}
          </div>
          <div class="flex flex-wrap gap-2">
            ${ws.launcher_exists ? `
              <button type="button" id="st-ws-launch"
                class="rounded-lg border border-indigo-300 text-indigo-700 hover:bg-indigo-50 text-xs font-semibold px-3 py-1.5 transition">
                🚀 Avvia WeBeep Sync (CieID)
              </button>
            ` : `<span class="text-[11px] text-slate-400">Avvia l'app WeBeep Sync sul tuo PC per collegare il bridge locale.</span>`}
            <button type="button" id="st-refresh-accounts"
              class="rounded-lg border border-slate-300 hover:bg-slate-50 text-slate-700 text-xs font-semibold px-3 py-1.5 transition">
              ↻ Aggiorna stato
            </button>
          </div>
        </div>
      </div>
    `;
  }

  function renderDataTab() {
    const count = accountsData?.local?.course_count ?? 0;
    return `
      <div class="space-y-4">
        <div class="p-4 rounded-xl border border-slate-200 bg-slate-50/70 space-y-2">
          <h4 class="text-sm font-bold text-slate-800">Come cambiare utente o ripartire da zero</h4>
          <p class="text-xs text-slate-500 leading-relaxed">
            MyBeep salva tutti i file localmente in <code>~/MyBeep/data</code> (attualmente <strong>${count}</strong> corsi).
            Se vuoi passare MyBeep a un altro account o fare una configurazione pulita:
          </p>
          <ol class="text-xs text-slate-500 list-decimal list-inside space-y-1">
            <li>Nella scheda <strong>Account & Sync</strong>, disconnetti Google Drive e PoliMi.</li>
            <li>Usa il pulsante qui sotto per svuotare i corsi locali (<strong>non tocca nulla su Google Drive</strong>).</li>
            <li>Collega il nuovo account Google Drive: se ha già un backup, MyBeep ti proporrà di ripristinarlo subito; altrimenti partirai da zero!</li>
          </ol>
        </div>

        <div class="p-4 rounded-xl border border-rose-200 bg-rose-50 space-y-3">
          <div>
            <h4 class="text-sm font-bold text-rose-700">Svuota dati locali (Ricomincia da zero)</h4>
            <p class="text-xs text-slate-500 mt-0.5">
              Elimina le cartelle <code>data/Anno_*</code> su questo computer. Il backup sul tuo Google Drive rimane intatto.
            </p>
          </div>
          <div class="flex flex-wrap items-center gap-2">
            <input id="st-reset-confirm" type="text" placeholder='Scrivi RESET per confermare'
              class="flex-1 min-w-[180px] rounded-lg border border-rose-300 px-3 py-1.5 text-xs">
            <button type="button" id="st-reset-btn"
              class="rounded-lg bg-rose-600 hover:bg-rose-700 text-white text-xs font-semibold px-3 py-1.5 transition">
              Svuota dati locali
            </button>
          </div>
        </div>
      </div>
    `;
  }

  function renderSettingsModal() {
    const html = `
      <div class="space-y-4">
        <div class="flex items-center justify-between gap-3 border-b border-slate-200 pb-3">
          <div>
            <h3 class="text-lg font-bold text-slate-800">Impostazioni</h3>
            <p class="text-xs text-slate-500">Tema, stile interfaccia, Google Drive e account PoliMi</p>
          </div>
          <button type="button" id="st-close" class="icon-btn" aria-label="Chiudi">✕</button>
        </div>

        <div class="flex items-center gap-1.5 border-b border-slate-200 pb-2.5">
          <button type="button" data-st-tab="appearance" class="settings-tab ${activeTab === "appearance" ? "active" : ""}">🎨 Aspetto</button>
          <button type="button" data-st-tab="accounts" class="settings-tab ${activeTab === "accounts" ? "active" : ""}">🔐 Account & Sync</button>
          <button type="button" data-st-tab="data" class="settings-tab ${activeTab === "data" ? "active" : ""}">🧹 Nuovo Utente</button>
        </div>

        <div id="st-tab-body">
          ${activeTab === "appearance" ? renderAppearanceTab() : activeTab === "accounts" ? renderAccountsTab() : renderDataTab()}
        </div>
      </div>
    `;
    modalOpen = true;
    window.openModal(html, { wide: true });
    bindSettingsHandlers();
  }

  function startOAuthPolling() {
    if (oauthPollTimer) clearInterval(oauthPollTimer);
    let lastKey = "";
    oauthPollTimer = setInterval(async () => {
      if (!modalOpen) { stopPolls(); return; }
      try {
        const st = await reqJson("/api/gdrive/account/login");
        if (accountsData?.gdrive) accountsData.gdrive.auth = st;
        const key = `${st.status}|${st.auth_url || ""}|${st.message || ""}`;
        if (st.status === "done") {
          clearInterval(oauthPollTimer);
          oauthPollTimer = null;
          backupInspect = st.backup || null;
          await fetchAccounts();
          notify(st.message || "Google Drive collegato!", "success");
          renderSettingsModal();
        } else if (st.status === "error" || st.status === "idle") {
          clearInterval(oauthPollTimer);
          oauthPollTimer = null;
          if (st.message && st.status === "error") notify(st.message, "error");
          renderSettingsModal();
        } else if (key !== lastKey) {
          lastKey = key;
          renderSettingsModal();
        }
      } catch (_) {}
    }, 1500);
  }

  function startRestorePolling() {
    if (restorePollTimer) clearInterval(restorePollTimer);
    restorePollTimer = setInterval(async () => {
      if (!modalOpen) { stopPolls(); return; }
      try {
        const st = await reqJson("/api/gdrive/restore/status");
        if (accountsData?.gdrive) accountsData.gdrive.restore = st;
        if (st.status === "done") {
          clearInterval(restorePollTimer);
          restorePollTimer = null;
          notify(st.message || "Ripristino completato!", "success");
          renderSettingsModal();
          setTimeout(() => location.reload(), 1200);
        } else if (st.status === "error" || st.status === "idle") {
          clearInterval(restorePollTimer);
          restorePollTimer = null;
          if (st.message) notify(st.message, st.status === "error" ? "error" : "info");
          renderSettingsModal();
        } else {
          renderSettingsModal();
        }
      } catch (_) {}
    }, 1400);
  }

  function bindSettingsHandlers() {
    const box = document.getElementById("modal-box");
    if (!box) return;

    box.querySelector("#st-close")?.addEventListener("click", () => {
      modalOpen = false;
      stopPolls();
      window.closeModal();
    });

    box.querySelectorAll("[data-st-tab]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        activeTab = btn.dataset.stTab;
        if (activeTab === "accounts" || activeTab === "data") {
          await fetchAccounts();
        }
        renderSettingsModal();
      });
    });

    // Appearance controls
    box.querySelectorAll("[data-set-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        setDark(btn.dataset.setMode === "dark");
        renderSettingsModal();
      });
    });

    box.querySelectorAll("[data-set-style]").forEach((btn) => {
      btn.addEventListener("click", () => {
        setUiStyle(btn.dataset.setStyle);
        renderSettingsModal();
      });
    });

    box.querySelectorAll("[data-set-palette]").forEach((btn) => {
      btn.addEventListener("click", () => {
        setUiPalette(btn.dataset.setPalette);
        renderSettingsModal();
      });
    });

    // Google Drive handlers
    box.querySelector("#st-gdrive-login")?.addEventListener("click", async () => {
      const popup = window.open("", "_blank");
      try {
        backupInspect = null;
        const client_id = box.querySelector("#st-gdrive-client-id")?.value?.trim() || "";
        const client_secret = box.querySelector("#st-gdrive-client-secret")?.value?.trim() || "";
        const st = await reqJson("/api/gdrive/account/login", {
          method: "POST",
          body: JSON.stringify({ client_id, client_secret }),
        });
        if (accountsData?.gdrive) accountsData.gdrive.auth = st;
        renderSettingsModal();
        if (st.auth_url) {
          if (popup && !popup.closed) {
            popup.location.href = st.auth_url;
          } else {
            window.open(st.auth_url, "_blank");
          }
        } else if (popup && !popup.closed) {
          popup.close();
        }
        startOAuthPolling();
      } catch (err) {
        if (popup && !popup.closed) popup.close();
        notify(err.message, "error");
      }
    });

    box.querySelector("#st-gdrive-cancel")?.addEventListener("click", async () => {
      try {
        await reqJson("/api/gdrive/account/login/cancel", { method: "POST" });
        stopPolls();
        await fetchAccounts();
        renderSettingsModal();
      } catch (err) {
        notify(err.message, "error");
      }
    });

    box.querySelector("#st-gdrive-inspect")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      btn.textContent = "Controllo in corso…";
      try {
        backupInspect = await reqJson("/api/gdrive/backup/inspect");
        renderSettingsModal();
      } catch (err) {
        notify(err.message, "error");
        btn.disabled = false;
      }
    });

    box.querySelector("#st-gdrive-disconnect")?.addEventListener("click", async () => {
      if (!confirm("Disconnettere l'account Google Drive attuale?")) return;
      try {
        await reqJson("/api/gdrive/account/disconnect", { method: "POST" });
        backupInspect = null;
        await fetchAccounts();
        notify("Account Google Drive disconnesso.", "info");
        renderSettingsModal();
      } catch (err) {
        notify(err.message, "error");
      }
    });

    box.querySelector("#st-restore-start")?.addEventListener("click", async () => {
      try {
        const st = await reqJson("/api/gdrive/restore", { method: "POST" });
        if (accountsData?.gdrive) accountsData.gdrive.restore = st;
        renderSettingsModal();
        startRestorePolling();
      } catch (err) {
        notify(err.message, "error");
      }
    });

    box.querySelector("#st-restore-stop")?.addEventListener("click", async () => {
      try {
        await reqJson("/api/gdrive/restore/stop", { method: "POST" });
        notify("Richiesta di interruzione inviata.", "info");
      } catch (err) {
        notify(err.message, "error");
      }
    });

    box.querySelector("#st-backup-dismiss")?.addEventListener("click", () => {
      backupInspect = null;
      if (accountsData?.gdrive?.auth) accountsData.gdrive.auth.backup = null;
      notify("Ok! Puoi partire da zero sincronizzando da PoliMi / WeBeep Sync.", "info");
      renderSettingsModal();
    });

    box.querySelector("#st-reload-now")?.addEventListener("click", () => location.reload());

    // PoliMi handlers
    box.querySelector("#st-polimi-login-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const username = box.querySelector("#st-polimi-user")?.value?.trim() || "";
      const password = box.querySelector("#st-polimi-pass")?.value || "";
      if (!username || !password) {
        notify("Inserisci Codice Persona e Password.", "error");
        return;
      }
      const btn = e.currentTarget.querySelector('button[type="submit"]');
      if (btn) { btn.disabled = true; btn.textContent = "Accesso…"; }
      try {
        const res = await reqJson("/api/polimi/login", {
          method: "POST",
          body: JSON.stringify({ username, password, remember: true }),
        });
        if (res.status === "otp_required" && res.login_token) {
          pendingPolimiOtpToken = res.login_token;
          notify(res.message || "Inserisci il codice OTP PoliMi.", "info");
        } else {
          pendingPolimiOtpToken = null;
          notify(res.message || "Accesso PoliMi completato!", "success");
          await fetchAccounts();
        }
        renderSettingsModal();
      } catch (err) {
        notify(err.message, "error");
        if (btn) { btn.disabled = false; btn.textContent = "Accedi con PoliMi"; }
      }
    });

    box.querySelector("#st-polimi-otp-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const otp = box.querySelector("#st-polimi-otp")?.value?.trim() || "";
      try {
        const res = await reqJson("/api/polimi/login/otp", {
          method: "POST",
          body: JSON.stringify({ login_token: pendingPolimiOtpToken, otp }),
        });
        pendingPolimiOtpToken = null;
        notify(res.message || "Accesso PoliMi completato!", "success");
        await fetchAccounts();
        renderSettingsModal();
      } catch (err) {
        notify(err.message, "error");
      }
    });

    box.querySelector("#st-polimi-firefox")?.addEventListener("click", async () => {
      try {
        const res = await reqJson("/api/polimi/login/firefox", { method: "POST" });
        notify(res.message || "Sessione PoliMi importata da Firefox!", "success");
        await fetchAccounts();
        renderSettingsModal();
      } catch (err) {
        notify(err.message, "error");
      }
    });

    box.querySelector("#st-polimi-logout")?.addEventListener("click", async () => {
      try {
        await reqJson("/api/polimi/logout", { method: "POST" });
        notify("Sessione PoliMi disconnessa.", "info");
        await fetchAccounts();
        renderSettingsModal();
      } catch (err) {
        notify(err.message, "error");
      }
    });

    // WeBeep Sync launcher
    box.querySelector("#st-ws-launch")?.addEventListener("click", async () => {
      try {
        const res = await reqJson("/api/webeepsync/launch", { method: "POST" });
        notify(res.message || "WeBeep Sync avviato!", "success");
        setTimeout(async () => {
          if (modalOpen && activeTab === "accounts") {
            await fetchAccounts();
            renderSettingsModal();
          }
        }, 3500);
      } catch (err) {
        notify(err.message, "error");
      }
    });

    box.querySelector("#st-refresh-accounts")?.addEventListener("click", async () => {
      await fetchAccounts();
      renderSettingsModal();
    });

    // Local reset
    box.querySelector("#st-reset-btn")?.addEventListener("click", async () => {
      const val = (box.querySelector("#st-reset-confirm")?.value || "").trim();
      if (val !== "RESET") {
        notify("Scrivi esattamente RESET per confermare.", "error");
        return;
      }
      try {
        await reqJson("/api/local/reset", {
          method: "POST",
          body: JSON.stringify({ confirm: "RESET" }),
        });
        notify("Dati locali svuotati! Ricarico MyBeep…", "success");
        setTimeout(() => location.reload(), 900);
      } catch (err) {
        notify(err.message, "error");
      }
    });

    // Riattiva polling se un'operazione era già in corso
    if (accountsData?.gdrive?.auth?.status === "pending" || accountsData?.gdrive?.auth?.status === "checking") {
      startOAuthPolling();
    }
    if (accountsData?.gdrive?.restore?.status === "running") {
      startRestorePolling();
    }
  }

  async function openSettings(tab = "appearance") {
    activeTab = tab;
    await fetchAccounts();
    renderSettingsModal();
  }

  function updateOnboardingBanner(courseCount) {
    const banner = document.getElementById("onboarding-banner");
    if (!banner) return;
    if (courseCount > 0) {
      banner.classList.add("hidden");
      return;
    }
    if (!banner.classList.contains("hidden") && banner.innerHTML.trim()) return;
    banner.classList.remove("hidden");
    banner.innerHTML = `
      <div class="bg-white border border-slate-200 rounded-2xl p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4 view-enter">
        <div class="space-y-1">
          <h2 class="text-base font-bold text-slate-800">Benvenuto in MyBeep</h2>
          <p class="text-xs text-slate-500 leading-relaxed">
            Nessun corso locale trovato. Collega il tuo <strong>Google Drive</strong> per ripristinare automaticamente un backup esistente, oppure accedi al tuo account <strong>PoliMi</strong> per iniziare da zero.
          </p>
        </div>
        <div class="flex flex-wrap gap-2 shrink-0">
          <button type="button" id="onboard-drive"
            class="rounded-lg bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-semibold px-3.5 py-2 transition">
            ☁️ Collega Google Drive
          </button>
          <button type="button" id="onboard-polimi"
            class="rounded-lg border border-slate-300 hover:bg-slate-50 text-slate-700 text-xs font-semibold px-3.5 py-2 transition">
            🎓 Accedi a PoliMi / WeSync
          </button>
        </div>
      </div>
    `;
    banner.querySelector("#onboard-drive")?.addEventListener("click", () => openSettings("accounts"));
    banner.querySelector("#onboard-polimi")?.addEventListener("click", () => openSettings("accounts"));
  }

  function initSettings() {
    watchModalClose();
    document.getElementById("settings-btn")?.addEventListener("click", () => openSettings("appearance"));
  }

  window.openSettingsModal = openSettings;
  window.updateOnboardingBanner = updateOnboardingBanner;

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initSettings);
  } else {
    initSettings();
  }
})();

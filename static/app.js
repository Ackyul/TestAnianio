// ==================== ESTADO GLOBAL ====================
let autoRefreshTimer = null;
let currentDetailSignal = null;
let currentChartData = null;
let cloudMode = false;
let latestFng = null;
const LOCAL_JOURNAL_KEY = "binance_signal_lab_journal_v1";

function readLocalJournal() {
  try {
    const raw = localStorage.getItem(LOCAL_JOURNAL_KEY);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
}

function writeLocalJournal(trades) {
  localStorage.setItem(LOCAL_JOURNAL_KEY, JSON.stringify(trades));
}

// ==================== UTILIDADES ====================
function showToast(msg) {
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(el._t);
  el._t = setTimeout(() => el.classList.add("hidden"), 2600);
}

function fmtUsd(val) {
  if (val >= 1e9) return `$${(val / 1e9).toFixed(2)}B`;
  if (val >= 1e6) return `$${(val / 1e6).toFixed(1)}M`;
  return `$${Number(val).toFixed(2)}`;
}

function fmtTime(ms) {
  const d = new Date(ms);
  return d.toLocaleString("es-ES", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function setSourceBadge(mode) {
  const badge = document.getElementById("sourceBadge");
  if (mode === "futures") {
    badge.textContent = "Binance Futuros USDT-M";
    badge.className = "badge badge-long";
  } else if (mode === "futures-global") {
    badge.textContent = "Futuros Global (Respaldo)";
    badge.className = "badge badge-long";
  } else {
    badge.textContent = "Binance Vision (Fallback)";
    badge.className = "badge badge-yellow";
  }
  document.getElementById("lastUpdate").textContent = new Date().toLocaleTimeString("es-ES");
}

let newsLoaded = false;

async function loadSymbolsAutocomplete() {
  try {
    const dl = document.getElementById("futuresSymbolsList");
    if (!dl) return;
    // Caché local de 24h para ahorrar invocaciones en Vercel
    const cachedRaw = localStorage.getItem("bsl_symbols_cache_v1");
    if (cachedRaw) {
      const parsed = JSON.parse(cachedRaw);
      if (parsed && Array.isArray(parsed.symbols) && Date.now() - (parsed.ts || 0) < 86400000) {
        dl.innerHTML = parsed.symbols.map((s) => `<option value="${s}"></option>`).join("");
        return;
      }
    }
    const resp = await fetch("/api/symbols");
    if (!resp.ok) return;
    const data = await resp.json();
    if (!Array.isArray(data.symbols)) return;
    dl.innerHTML = data.symbols.map((s) => `<option value="${s}"></option>`).join("");
    localStorage.setItem("bsl_symbols_cache_v1", JSON.stringify({ ts: Date.now(), symbols: data.symbols }));
  } catch {
    // silencioso
  }
}

function setBtcRegimeBadge(btc) {
  if (!btc || !btc.regime) return;
  const el = document.getElementById("btcRegimeBadge");
  if (!el) return;
  el.textContent = `₿ BTC: ${btc.label_es}`;
  if (btc.regime === "BULLISH") el.className = "badge badge-long";
  else if (btc.regime === "BEARISH") el.className = "badge badge-short";
  else el.className = "badge badge-yellow";
}

function setFngBadge(fng) {
  if (!fng || fng.value === null || fng.value === undefined) return;
  latestFng = fng;
  const el = document.getElementById("fngBadge");
  if (!el) return;
  const v = fng.value;
  el.textContent = `Sentimiento: ${v}/100 (${fng.label_es})`;
  if (v <= 24) el.className = "badge badge-short";
  else if (v <= 45) el.className = "badge badge-yellow";
  else if (v >= 75) el.className = "badge badge-long";
  else el.className = "badge badge-neutral";
}

function buildIntelHtml(sig, intel) {
  let html = "";
  if (intel && (intel.top_ls_ratio !== null || intel.funding_rate_pct !== null)) {
    const parts = [];
    if (intel.top_long_pct !== null) {
      parts.push(`🐋 Ballenas: <strong>${intel.top_long_pct}% LONG</strong> (${intel.top_ls_ratio}x)`);
    }
    if (intel.funding_rate_pct !== null) {
      parts.push(`Funding: <strong>${intel.funding_rate_pct}%</strong>`);
    }
    html += `<div class="intel-strip">${parts.join(" · ")}</div>`;
  }

  // Advertencia automática de Squeeze o Pánico/Euforia extrema
  const warns = [];
  if (intel && intel.squeeze_alert === "SHORT_SQUEEZE_RISK" && sig.direction === "SHORT") {
    warns.push("Riesgo de Short Squeeze (funding negativo / saturación de shorts)");
  }
  if (intel && intel.squeeze_alert === "LONG_SQUEEZE_RISK" && sig.direction === "LONG") {
    warns.push("Riesgo de Long Squeeze (funding muy alto / saturación de longs)");
  }
  if (latestFng && latestFng.value <= 15 && sig.direction === "SHORT") {
    warns.push(`Miedo Extremo (${latestFng.value}/100): alta probabilidad de rebotes bruscos`);
  }
  if (latestFng && latestFng.value >= 85 && sig.direction === "LONG") {
    warns.push(`Codicia Extrema (${latestFng.value}/100): cuidado con toma de ganancias`);
  }
  if (warns.length) {
    html += `<div class="squeeze-warn">⚠️ ${warns.join(" · ")}</div>`;
  }
  return html;
}

function switchTab(tabName) {
  document.querySelectorAll(".tab-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.tab === tabName);
  });
  document.querySelectorAll(".tab-panel").forEach((p) => {
    p.classList.toggle("active", p.id === `tab-${tabName}`);
  });
  if (tabName === "news" && !newsLoaded) {
    newsLoaded = true;
    loadNews();
  }
  if (tabName === "explosions") {
    loadExplosions();
  }
}

function formatSignalForCopy(sig) {
  const emoji = sig.direction === "LONG" ? "🟢" : "🔴";
  return [
    `${emoji} SEÑAL ${sig.direction} — ${sig.symbol} (${sig.timeframe})`,
    `⭐ Score de Confluencia: ${sig.score}/100 | Tendencia ${sig.htf_timeframe}: ${sig.htf_trend}`,
    `🎯 Zona de Entrada: ${sig.entry_low} - ${sig.entry_high}`,
    `🛑 Stop Loss: ${sig.stop_loss} (-${sig.risk_pct}%)`,
    `✅ TP1 (${sig.rr_tp1}R - cerrar 40% y SL a BE): ${sig.tp1}`,
    `✅ TP2 (${sig.rr_tp2}R - cerrar 35%): ${sig.tp2}`,
    `🚀 TP3 (${sig.rr_tp3}R - cerrar 25%): ${sig.tp3}`,
    `⚙️ Apalancamiento sugerido: ${sig.suggested_leverage}x (arriesgar máx 1-2% del capital)`,
  ].join("\n");
}

function copySignal(sig) {
  const text = formatSignalForCopy(sig);
  navigator.clipboard.writeText(text).then(
    () => showToast(`Señal ${sig.symbol} copiada al portapapeles`),
    () => showToast("No se pudo copiar automáticamente")
  );
}

// ==================== TAB 0: MEJORES SEÑALES (100% EN LOCAL / AHORRO EN VERCEL) ====================
let bestScanRunId = 0;
let isBestScanning = false;
let lastBestScanFinishedAt = 0;
let cloudScanState = null; // Guarda lotes pendientes en Vercel para "+25 Más" bajo demanda

function stopBestSignalsScan() {
  bestScanRunId += 1;
  isBestScanning = false;
  lastBestScanFinishedAt = Date.now();
  const btn = document.getElementById("btnScanBest");
  const stopBtn = document.getElementById("btnStopBestScan");
  const progText = document.getElementById("scanProgressText");
  if (btn) {
    btn.disabled = false;
    btn.textContent = cloudMode ? "Escanear Top 25" : "Escanear Todo";
  }
  if (stopBtn) stopBtn.classList.add("hidden");
  if (progText) progText.textContent = "⏹️ Escaneo detenido por el usuario (mostrando señales encontradas hasta ahora).";
}

function sortBestList(arr) {
  const maxSpeed = Boolean(document.getElementById("bestMaxSpeed")?.checked);
  const onlyFast = Boolean(document.getElementById("bestOnlyFast")?.checked);
  let filtered = arr;
  if (onlyFast) {
    filtered = arr.filter((s) => {
      const h = s.probabilities?.eta_tp1_hours;
      return h === undefined || h <= 2.5;
    });
  }
  return filtered.sort((a, b) => {
    if (maxSpeed) {
      const ra = a.probabilities?.roi_per_hour ?? 0;
      const rb = b.probabilities?.roi_per_hour ?? 0;
      if (rb !== ra) return rb - ra;
    }
    const fa = a.is_fresh ? 0 : 1;
    const fb = b.is_fresh ? 0 : 1;
    if (fa !== fb) return fa - fb;
    const aa = a.age_minutes ?? 9999;
    const ab = b.age_minutes ?? 9999;
    if (aa !== ab) return aa - ab;
    return (b.score || 0) - (a.score || 0);
  });
}

async function runSingleBatchIntoState(job, state) {
  const bResp = await fetch(
    `/api/scan-batch?symbols=${encodeURIComponent(job.syms.join(","))}&timeframe=${job.tf}`
  );
  const bData = await bResp.json().catch(() => ({}));
  if (!bResp.ok) {
    throw new Error(bData.detail || `Error HTTP ${bResp.status} (si usas PC local, cierra y vuelve a abrir start.bat)`);
  }
  state.blockedTotal += (bData.blocked_btc_count || 0) + (bData.blocked_squeeze_count || 0);
  const incoming = [...(bData.elite || []), ...(bData.high_quality || [])];
  incoming.forEach((sig) => {
    const existing = state.signalsBySymbol.get(sig.symbol);
    if (!existing) {
      state.signalsBySymbol.set(sig.symbol, sig);
    } else {
      const mergedTfs = Array.from(
        new Set([
          ...(existing.confirmed_timeframes || [existing.timeframe]),
          ...(sig.confirmed_timeframes || [sig.timeframe]),
        ])
      );
      const best = (sig.score || 0) > (existing.score || 0) ? sig : existing;
      best.confirmed_timeframes = mergedTfs;
      state.signalsBySymbol.set(sig.symbol, best);
    }
  });
  state.scannedItems += job.syms.length;
}

function renderBestStateUI(state, tfLabel, isFinished) {
  const progText = document.getElementById("scanProgressText");
  const progPct = document.getElementById("scanProgressPct");
  const progBar = document.getElementById("scanProgressBar");
  const moreBtn = document.getElementById("btnScanMoreCloud");
  const pct = Math.min(100, Math.round((state.scannedItems / state.totalItems) * 100));
  const allFound = Array.from(state.signalsBySymbol.values());
  const eliteList = sortBestList(allFound.filter((s) => (s.score || 0) >= 85));
  const highList = sortBestList(allFound.filter((s) => (s.score || 0) < 85));

  const blkEl = document.getElementById("blockedSqueezeStat");
  if (blkEl) blkEl.textContent = state.blockedTotal;
  if (progPct) progPct.textContent = `${pct}%`;
  if (progBar) progBar.style.width = `${pct}%`;

  if (progText) {
    if (cloudMode && isFinished) {
      const remaining = state.jobs.length - state.nextJobIdx;
      progText.textContent =
        remaining > 0
          ? `☁️ Modo Ahorro Vercel: ${state.scannedItems} monedas analizadas (${tfLabel}) · ⭐ ${eliteList.length} Élite · ✅ ${highList.length} Alta (pulsa "+25 Más" si quieres seguir o usa tu PC para barrer los 470+ sin límite)`
          : `✅ Mercado completo analizado: ${state.allSymbolsCount} monedas · ⭐ ${eliteList.length} Élite · ✅ ${highList.length} Alta`;
    } else if (!isFinished) {
      progText.textContent = `📡 Escaneando TODO Binance Futuros (${tfLabel}): ${state.scannedItems} / ${state.totalItems} análisis · ⭐ ${eliteList.length} Élite · ✅ ${highList.length} Alta Calidad`;
    } else {
      progText.textContent = `✅ Escaneo completo terminado: ${state.allSymbolsCount} monedas activas analizadas · ⭐ ${eliteList.length} Élite · ✅ ${highList.length} Alta Calidad`;
    }
  }

  if (moreBtn) {
    const hasMoreInCloud = cloudMode && isFinished && state.nextJobIdx < state.jobs.length;
    moreBtn.classList.toggle("hidden", !hasMoreInCloud);
  }

  renderTierGrid("eliteSignalsGrid", "eliteCountPill", eliteList, true, !isFinished);
  renderTierGrid("highSignalsGrid", "highCountPill", highList, false, !isFinished);
}

async function scanNextCloudBatch() {
  if (!cloudScanState || cloudScanState.nextJobIdx >= cloudScanState.jobs.length) return;
  const runId = bestScanRunId;
  const moreBtn = document.getElementById("btnScanMoreCloud");
  const btn = document.getElementById("btnScanBest");
  if (moreBtn) {
    moreBtn.disabled = true;
    moreBtn.textContent = "Cargando...";
  }
  if (btn) btn.disabled = true;
  try {
    const job = cloudScanState.jobs[cloudScanState.nextJobIdx++];
    await runSingleBatchIntoState(job, cloudScanState);
    if (runId !== bestScanRunId) return;
    renderBestStateUI(cloudScanState, job.tf, true);
  } catch (_err) {
    // silencioso
  } finally {
    if (moreBtn) {
      moreBtn.disabled = false;
      moreBtn.textContent = "+25 Más";
    }
    if (btn) btn.disabled = false;
  }
}

async function runBestSignals() {
  const runId = ++bestScanRunId;
  cloudScanState = null;
  const btn = document.getElementById("btnScanBest");
  const stopBtn = document.getElementById("btnStopBestScan");
  const moreBtn = document.getElementById("btnScanMoreCloud");
  const errEl = document.getElementById("bestError");
  const progBox = document.getElementById("fullScanProgress");
  const progText = document.getElementById("scanProgressText");
  const progPct = document.getElementById("scanProgressPct");
  const progBar = document.getElementById("scanProgressBar");
  const mode = document.getElementById("bestMode")?.value || "combined";
  const tfChoice = document.getElementById("bestTf")?.value || "15m";

  btn.disabled = true;
  btn.textContent = "Escaneando...";
  isBestScanning = true;
  moreBtn?.classList.add("hidden");
  if (!cloudMode) stopBtn?.classList.remove("hidden");
  errEl.classList.add("hidden");
  progBox?.classList.remove("hidden");
  if (progText) {
    progText.textContent = cloudMode
      ? "☁️ Modo Ahorro Vercel: buscando en los Top 25 pares prioritarios (1 sola llamada)..."
      : "📡 Cargando lista completa de Binance Futuros USDT-M...";
  }
  if (progPct) progPct.textContent = "0%";
  if (progBar) progBar.style.width = "3%";

  try {
    const uniResp = await fetch(`/api/market-universe?mode=${mode}`);
    const uni = await uniResp.json();
    if (!uniResp.ok) throw new Error(uni.detail || "Error obteniendo universo de mercado");
    if (runId !== bestScanRunId) return;

    setSourceBadge(uni.source_mode);
    setFngBadge(uni.fear_and_greed);
    setBtcRegimeBadge(uni.btc_regime);
    const uniEl = document.getElementById("universeStat");
    if (uniEl && uni.universe_size) uniEl.textContent = uni.universe_size;

    const allSymbols = uni.symbols || [];
    const bsMap = {
      "15m": uni.batch_size_15m || 25,
      "1h": uni.batch_size_1h || 25,
      "5m": uni.batch_size_5m || 14,
      "30m": uni.batch_size_30m || 14,
    };

    const jobs = [];
    const pushAllForTf = (tf, list) => {
      const bs = bsMap[tf] || 25;
      for (let i = 0; i < list.length; i += bs) {
        jobs.push({ tf, syms: list.slice(i, i + bs) });
      }
    };

    if (tfChoice === "5m" || tfChoice === "15m" || tfChoice === "30m" || tfChoice === "1h") {
      pushAllForTf(tfChoice, allSymbols);
    } else if (tfChoice === "fast") {
      pushAllForTf("15m", allSymbols);
      pushAllForTf("5m", allSymbols.slice(0, cloudMode ? 60 : 160));
    } else if (tfChoice === "both") {
      pushAllForTf("15m", allSymbols);
      pushAllForTf("1h", allSymbols);
    }

    const state = {
      jobs,
      nextJobIdx: 0,
      allSymbolsCount: allSymbols.length,
      totalItems: jobs.reduce((acc, j) => acc + j.syms.length, 0) || 1,
      scannedItems: 0,
      blockedTotal: 0,
      signalsBySymbol: new Map(),
    };
    cloudScanState = state;

    renderTierGrid("eliteSignalsGrid", "eliteCountPill", [], true, true);
    renderTierGrid("highSignalsGrid", "highCountPill", [], false, true);

    // En Vercel (cloudMode) solo corre 1 lote automático para proteger la cuota gratuita; en PC corre TODOS
    const maxAutoBatches = cloudMode ? 1 : jobs.length;
    for (let b = 0; b < maxAutoBatches && state.nextJobIdx < jobs.length; b++) {
      if (runId !== bestScanRunId) return;
      const job = jobs[state.nextJobIdx++];
      try {
        await runSingleBatchIntoState(job, state);
      } catch (batchErr) {
        if (b === 0) throw batchErr;
        state.scannedItems += job.syms.length;
      }
      if (runId !== bestScanRunId) return;
      const isLastAuto = b === maxAutoBatches - 1 || state.nextJobIdx >= jobs.length;
      renderBestStateUI(state, job.tf, isLastAuto);
    }
  } catch (err) {
    if (runId !== bestScanRunId) return;
    errEl.textContent = `Error: ${err.message}`;
    errEl.classList.remove("hidden");
  } finally {
    if (runId === bestScanRunId) {
      isBestScanning = false;
      lastBestScanFinishedAt = Date.now();
      btn.disabled = false;
      btn.textContent = cloudMode ? "Escanear Top 25" : "Escanear Todo";
      stopBtn?.classList.add("hidden");
    }
  }
}

function renderTierGrid(gridId, pillId, signals, isElite, isScanning = false) {
  const grid = document.getElementById(gridId);
  document.getElementById(pillId).textContent = signals.length;

  if (!signals.length) {
    if (isScanning) {
      grid.innerHTML = `<div class="empty-state">🔍 Buscando en todos los pares de Binance Futuros... las señales irán apareciendo aquí al instante.</div>`;
      return;
    }
    grid.innerHTML = isElite
      ? `<div class="empty-state">No hay señales Élite (Score 85–100) en todo el mercado en este momento.<br/><span class="muted">El sistema solo muestra entradas con ventaja estadística probada y sin trampas.</span></div>`
      : `<div class="empty-state">No hay señales de Alta Calidad (Score 75–84) en este momento.</div>`;
    return;
  }

  grid.innerHTML = "";
  signals.forEach((sig) => {
    const isLong = sig.direction === "LONG";
    const card = document.createElement("div");
    card.className = `signal-card ${isLong ? "long" : "short"} ${isElite ? "elite-card" : ""}`;

    const tfs = sig.confirmed_timeframes || [sig.timeframe];
    const probs = sig.probabilities || {};
    const p1 = probs.tp1_pct ?? 58;
    const p2 = probs.tp2_pct ?? 42;
    const p3 = probs.tp3_pct ?? 25;
    const e1 = probs.eta_tp1 || "~5h";
    const e2 = probs.eta_tp2 || "~12h";
    const e3 = probs.eta_tp3 || "~1d";
    const pSrc = probs.source ? `${probs.source} · PF ${probs.profit_factor}` : "Base estadística";
    const rph = probs.roi_per_hour;
    const speedTag =
      rph !== undefined && rph > 0
        ? `<span class="tf-tag" style="color:#f0b90b; border-color:rgba(240,185,11,0.4);">⚡ +${rph}%/h</span>`
        : "";
    const maxSafe = sig.max_safe_leverage || Math.max(2, Math.min(50, Math.floor(55 / Math.max(sig.risk_pct || 1.5, 0.5))));
    const mins = sig.age_minutes || 1;
    const ageFmt = mins < 60 ? `hace ${mins}m` : `hace ${(mins / 60).toFixed(1)}h`;
    const statusLabel = sig.is_fresh
      ? `⚡ <strong>RECIÉN SALIDA</strong> (${ageFmt})`
      : `🟢 <strong>EN ZONA</strong> (${ageFmt})`;

    card.innerHTML = `
      <div class="sig-top">
        <div>
          <span class="sig-symbol">${sig.symbol}</span>
          <span class="tf-tag">${tfs.join("+")}</span>
          ${speedTag}
          <span class="badge ${isLong ? "badge-long" : "badge-short"}" style="margin-left:6px;">
            ${sig.direction}
          </span>
        </div>
        <span class="score-ring">${isElite ? "⭐ " : ""}${sig.score}/100</span>
      </div>

      <div class="live-strip">
        <span>${statusLabel}</span>
        <span class="mono">Actual: <strong>${sig.current_price || sig.price}</strong></span>
      </div>
      ${probs.verdict_label ? `<div class="live-strip" style="background:rgba(14,203,129,0.08); border-color:rgba(14,203,129,0.3); color:#0ecb81; font-size:12px;"><strong>${probs.verdict_label}</strong></div>` : ""}

      <div class="levels-grid">
        <div class="level-item">
          <span>Zona de Entrada</span>
          <strong>${sig.entry_low} - ${sig.entry_high}</strong>
        </div>
        <div class="level-item">
          <span>Stop Loss (-${sig.risk_pct}%)</span>
          <strong class="text-red">${sig.stop_loss}</strong>
        </div>
        <div class="level-item">
          <span>TP1 (40% + SL a BE)</span>
          <strong class="text-green">${sig.tp1}</strong>
        </div>
        <div class="level-item">
          <span>TP2 (35%)</span>
          <strong class="text-green">${sig.tp2}</strong>
        </div>
        <div class="level-item">
          <span>TP3 (25%)</span>
          <strong class="text-yellow">${sig.tp3}</strong>
        </div>
        <div class="level-item">
          <span>Apalanc. Seguro</span>
          <strong>${sig.suggested_leverage}x (Máx ${maxSafe}x)</strong>
        </div>
      </div>

      <div class="prob-bar-grid">
        <div class="prob-cell"><span>Prob. TP1</span><strong class="text-green">${p1}%</strong><span class="muted">⏱️ ${e1}</span></div>
        <div class="prob-cell"><span>Prob. TP2</span><strong class="text-green">${p2}%</strong><span class="muted">⏱️ ${e2}</span></div>
        <div class="prob-cell"><span>Prob. TP3</span><strong class="text-yellow">${p3}%</strong><span class="muted">⏱️ ${e3}</span></div>
      </div>
      <div class="prob-source">${probs.action_plan ? `<strong style="color:#f0b90b;">${probs.action_plan}</strong> · ` : ""}${pSrc}</div>

      <div class="sig-actions">
        <a class="btn btn-primary btn-sm" href="https://www.binance.com/es/futures/${sig.symbol}" target="_blank" rel="noopener noreferrer">Binance ↗</a>
        <button class="btn btn-secondary btn-sm btn-chart-open">Gráfico</button>
        <button class="btn btn-success btn-sm btn-save-sig">📌 Guardar</button>
        <button class="btn btn-secondary btn-sm btn-copy-sig">Copiar</button>
      </div>
    `;

    card.querySelector(".btn-chart-open").addEventListener("click", () => {
      openSymbolInChart(sig.symbol, sig.timeframe);
    });
    card.querySelector(".btn-save-sig").addEventListener("click", () => {
      openSaveModal(sig);
    });
    card.querySelector(".btn-copy-sig").addEventListener("click", () => {
      copySignal(sig);
    });
    grid.appendChild(card);
  });
}

// ==================== TAB 1: ESCÁNER EN VIVO ====================
async function runScan() {
  const tf = document.getElementById("scanTimeframe").value;
  const minScore = document.getElementById("scanMinScore").value;
  const limit = document.getElementById("scanLimit").value;
  const mode = document.getElementById("scanMode")?.value || "combined";
  const btn = document.getElementById("btnScanNow");
  const errEl = document.getElementById("scannerError");

  btn.disabled = true;
  btn.textContent = "Escaneando...";
  isBestScanning = true;
  errEl.classList.add("hidden");

  try {
    const resp = await fetch(`/api/scan?timeframe=${tf}&min_score=${minScore}&limit=${limit}&mode=${mode}`);
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || "Error al escanear mercado");

    setSourceBadge(data.source_mode);
    renderActiveSignals(data.active_signals || []);
    renderRadarTable(data.radar || []);
  } catch (err) {
    errEl.textContent = `Error: ${err.message}`;
    errEl.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = "Escanear Ahora";
  }
}

function renderActiveSignals(signals) {
  const grid = document.getElementById("activeSignalsGrid");
  document.getElementById("activeCountPill").textContent = signals.length;

  if (!signals.length) {
    grid.innerHTML = `
      <div class="empty-state">
        No hay señales con confluencia suficiente en este momento.<br/>
        <span class="muted">Eso es bueno: el motor evita operar mercados laterales. Puedes revisar el Radar abajo o probar el Backtester.</span>
      </div>`;
    return;
  }

  grid.innerHTML = "";
  signals.forEach((sig) => {
    const isLong = sig.direction === "LONG";
    const card = document.createElement("div");
    card.className = `signal-card ${isLong ? "long" : "short"}`;

    const reasonsHtml = (sig.confluences || [])
      .map((c) => `<li>${c}</li>`)
      .join("");
    const probs = sig.probabilities || {};
    const p1 = probs.tp1_pct ?? 55;
    const p2 = probs.tp2_pct ?? 38;
    const p3 = probs.tp3_pct ?? 20;
    const e1 = probs.eta_tp1 || "~4h";
    const e2 = probs.eta_tp2 || "~10h";
    const e3 = probs.eta_tp3 || "~20h";
    const pSrc = probs.source ? `${probs.source} · PF ${probs.profit_factor}` : "Base estadística";
    const maxSafe = sig.max_safe_leverage || Math.max(2, Math.min(50, Math.floor(55 / Math.max(sig.risk_pct || 1.5, 0.5))));

    card.innerHTML = `
      <div class="sig-top">
        <div>
          <span class="sig-symbol">${sig.symbol}</span>
          <span class="tf-tag">${sig.timeframe}</span>
          <span class="badge ${isLong ? "badge-long" : "badge-short"}" style="margin-left:6px;">
            ${sig.direction}
          </span>
        </div>
        <span class="score-ring">Score ${sig.score}/100</span>
      </div>

      <div class="levels-grid">
        <div class="level-item">
          <span>Entrada (${sig.timeframe})</span>
          <strong>${sig.entry_low} - ${sig.entry_high}</strong>
        </div>
        <div class="level-item">
          <span>Stop Loss (-${sig.risk_pct}%)</span>
          <strong class="text-red">${sig.stop_loss}</strong>
        </div>
        <div class="level-item">
          <span>TP1 (${sig.rr_tp1}R · 40% + BE)</span>
          <strong class="text-green">${sig.tp1}</strong>
        </div>
        <div class="level-item">
          <span>TP2 (${sig.rr_tp2}R · 35%)</span>
          <strong class="text-green">${sig.tp2}</strong>
        </div>
        <div class="level-item">
          <span>TP3 (${sig.rr_tp3}R · 25%)</span>
          <strong class="text-yellow">${sig.tp3}</strong>
        </div>
        <div class="level-item">
          <span>Apalanc. Seguro</span>
          <strong>${sig.suggested_leverage}x (Máx ${maxSafe}x)</strong>
        </div>
      </div>

      <div class="prob-bar-grid">
        <div class="prob-cell"><span>Prob. TP1</span><strong class="text-green">${p1}%</strong><span class="muted">⏱️ ${e1}</span></div>
        <div class="prob-cell"><span>Prob. TP2</span><strong class="text-green">${p2}%</strong><span class="muted">⏱️ ${e2}</span></div>
        <div class="prob-cell"><span>Prob. TP3</span><strong class="text-yellow">${p3}%</strong><span class="muted">⏱️ ${e3}</span></div>
      </div>
      <div class="prob-source">${probs.action_plan ? `<strong style="color:#f0b90b;">${probs.action_plan}</strong> · ` : ""}${pSrc}</div>

      <ul class="confluences">${reasonsHtml}</ul>
      ${buildIntelHtml(sig, sig.intel)}

      <div class="sig-actions">
        <a class="btn btn-primary btn-sm" href="https://www.binance.com/es/futures/${sig.symbol}" target="_blank" rel="noopener noreferrer">Binance ↗</a>
        <button class="btn btn-secondary btn-sm btn-chart-open">Gráfico</button>
        <button class="btn btn-success btn-sm btn-save-sig">📌 Guardar</button>
        <button class="btn btn-secondary btn-sm btn-copy-sig">Copiar</button>
      </div>
    `;

    card.querySelector(".btn-chart-open").addEventListener("click", () => {
      openSymbolInChart(sig.symbol, sig.timeframe);
    });
    card.querySelector(".btn-save-sig").addEventListener("click", () => {
      openSaveModal(sig);
    });
    card.querySelector(".btn-copy-sig").addEventListener("click", () => {
      copySignal(sig);
    });
    grid.appendChild(card);
  });
}

function renderRadarTable(radar) {
  const tbody = document.getElementById("radarTableBody");
  if (!radar.length) {
    tbody.innerHTML = `<tr><td colspan="10" class="center muted">Sin datos disponibles</td></tr>`;
    return;
  }

  tbody.innerHTML = "";
  radar.forEach((item) => {
    const tr = document.createElement("tr");
    const chgClass = item.change_24h >= 0 ? "text-green" : "text-red";
    const htfBadge =
      item.htf_trend === "BULLISH"
        ? '<span class="badge badge-long">ALCISTA</span>'
        : item.htf_trend === "BEARISH"
        ? '<span class="badge badge-short">BAJISTA</span>'
        : '<span class="badge badge-neutral">LATERAL</span>';

    const stateBadge =
      item.direction === "LONG"
        ? '<span class="badge badge-long">LONG ACTIVO</span>'
        : item.direction === "SHORT"
        ? '<span class="badge badge-short">SHORT ACTIVO</span>'
        : '<span class="badge badge-neutral">ESPERANDO</span>';

    const m = item.metrics || {};
    tr.innerHTML = `
      <td><strong>${item.symbol}</strong></td>
      <td class="mono">${item.price}</td>
      <td class="mono ${chgClass}">${item.change_24h >= 0 ? "+" : ""}${item.change_24h}%</td>
      <td>${htfBadge}</td>
      <td class="mono">${m.rsi ?? "-"}</td>
      <td class="mono">${m.adx ?? "-"}</td>
      <td class="mono">${m.vol_ratio ? m.vol_ratio + "x" : "-"}</td>
      <td><strong class="${item.score >= 70 ? "text-yellow" : ""}">${item.score}/100</strong></td>
      <td>${stateBadge}</td>
      <td><button class="btn btn-secondary btn-sm">Analizar</button></td>
    `;
    tr.querySelector("button").addEventListener("click", () => {
      openSymbolInChart(item.symbol, item.timeframe);
    });
    tbody.appendChild(tr);
  });
}

function setupAutoRefresh() {
  clearInterval(autoRefreshTimer);
  const enabled = document.getElementById("autoRefreshToggle").checked;
  if (enabled) {
    autoRefreshTimer = setInterval(() => {
      const bestVisible = document.getElementById("tab-best").classList.contains("active");
      const explosionsVisible = document.getElementById("tab-explosions")?.classList.contains("active");
      const scannerVisible = document.getElementById("tab-scanner").classList.contains("active");
      const journalVisible = document.getElementById("tab-journal").classList.contains("active");
      if (bestVisible) {
        // No re-escanear 471 monedas en bucle automático para proteger el límite de IP de Binance
        // (el usuario pulsa "Escanear Todo" cuando quiera actualizar el mercado completo)
      } else if (explosionsVisible) {
        loadExplosions();
      } else if (scannerVisible) {
        runScan();
      } else if (journalVisible) {
        loadJournal();
      }
    }, 30000);
  }
}

// ==================== TAB 4: MIS ENTRADAS (DIARIO) ====================
function openSaveModal(sig = null) {
  const modal = document.getElementById("saveModal");
  if (sig) {
    document.getElementById("mSymbol").value = sig.symbol || "";
    document.getElementById("mDirection").value = sig.direction === "SHORT" ? "SHORT" : "LONG";
    document.getElementById("mTimeframe").value = sig.timeframe || "1h";
    document.getElementById("mScore").value = sig.score || 0;
    document.getElementById("mEntry").value = sig.price || sig.entry_low || "";
    document.getElementById("mSL").value = sig.stop_loss || "";
    document.getElementById("mTP1").value = sig.tp1 || "";
    document.getElementById("mTP2").value = sig.tp2 || "";
    document.getElementById("mTP3").value = sig.tp3 || "";
    document.getElementById("mLev").value = sig.suggested_leverage || 5;
    document.getElementById("mNotes").value = "";
  } else {
    document.getElementById("saveTradeForm").reset();
    document.getElementById("mTimeframe").value = "1h";
    document.getElementById("mLev").value = 5;
    document.getElementById("mMargin").value = 50;
  }
  modal.classList.remove("hidden");
}

function closeSaveModal() {
  document.getElementById("saveModal").classList.add("hidden");
}

async function submitSaveTrade(e) {
  e.preventDefault();
  const payload = {
    symbol: document.getElementById("mSymbol").value.trim().toUpperCase(),
    direction: document.getElementById("mDirection").value,
    timeframe: document.getElementById("mTimeframe").value,
    score: parseInt(document.getElementById("mScore").value, 10) || 0,
    entry_price: parseFloat(document.getElementById("mEntry").value),
    stop_loss: parseFloat(document.getElementById("mSL").value),
    tp1: parseFloat(document.getElementById("mTP1").value),
    tp2: parseFloat(document.getElementById("mTP2").value),
    tp3: parseFloat(document.getElementById("mTP3").value),
    leverage: parseInt(document.getElementById("mLev").value, 10) || 5,
    margin_usdt: parseFloat(document.getElementById("mMargin").value) || 0,
    notes: document.getElementById("mNotes").value.trim(),
  };

  try {
    if (cloudMode) {
      const trades = readLocalJournal();
      trades.unshift({
        id: Math.random().toString(36).slice(2, 12),
        created_at: Date.now(),
        closed_at: null,
        ...payload,
        status: "OPEN",
        exit_price: null,
        pnl_pct: null,
        pnl_usdt: null,
      });
      writeLocalJournal(trades);
    } else {
      const resp = await fetch("/api/journal", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) throw new Error("No se pudo guardar la entrada");
    }
    closeSaveModal();
    showToast(`Entrada ${payload.symbol} (${payload.direction}) guardada`);
    await loadJournal();
  } catch (err) {
    showToast(`Error: ${err.message}`);
  }
}

async function loadJournal() {
  try {
    if (cloudMode) {
      const trades = readLocalJournal();
      const openSyms = [...new Set(trades.filter((t) => t.status === "OPEN").map((t) => t.symbol))];
      let prices = {};
      if (openSyms.length) {
        const pr = await fetch(`/api/prices?symbols=${encodeURIComponent(openSyms.join(","))}`);
        if (pr.ok) {
          const pd = await pr.json();
          prices = pd.prices || {};
        }
      }
      let wins = 0, losses = 0, be = 0, totalPnl = 0, tp1c = 0, tp2c = 0, tp3c = 0;
      const enriched = trades.map((t) => {
        const item = { ...t, live_price: null, live_roe_pct: null, live_pnl_usdt: null, live_alert: null };
        if (item.status === "OPEN" && prices[item.symbol]) {
          const cur = prices[item.symbol];
          const isLong = item.direction === "LONG";
          const rawPct = isLong
            ? ((cur - item.entry_price) / item.entry_price) * 100
            : ((item.entry_price - cur) / item.entry_price) * 100;
          const roe = rawPct * (item.leverage || 1);
          item.live_price = cur;
          item.live_roe_pct = Number(roe.toFixed(2));
          item.live_pnl_usdt = item.margin_usdt > 0 ? Number((item.margin_usdt * (roe / 100)).toFixed(2)) : 0;
          if (isLong) {
            if (cur <= item.stop_loss) item.live_alert = "SL_HIT";
            else if (cur >= item.tp3) item.live_alert = "TP3_HIT";
            else if (cur >= item.tp2) item.live_alert = "TP2_HIT";
            else if (cur >= item.tp1) item.live_alert = "TP1_HIT";
          } else {
            if (cur >= item.stop_loss) item.live_alert = "SL_HIT";
            else if (cur <= item.tp3) item.live_alert = "TP3_HIT";
            else if (cur <= item.tp2) item.live_alert = "TP2_HIT";
            else if (cur <= item.tp1) item.live_alert = "TP1_HIT";
          }
        } else if (item.status !== "OPEN") {
          totalPnl += Number(item.pnl_usdt || 0);
          if (item.status === "TP1") { tp1c++; wins++; }
          else if (item.status === "TP2") { tp1c++; tp2c++; wins++; }
          else if (item.status === "TP3") { tp1c++; tp2c++; tp3c++; wins++; }
          else if (item.status === "BE") be++;
          else if (item.status === "SL") losses++;
          else if ((item.pnl_pct || 0) > 0) wins++;
          else if ((item.pnl_pct || 0) < 0) losses++;
          else be++;
        }
        return item;
      });
      const decided = wins + losses;
      renderJournal({
        summary: {
          total: enriched.length,
          open_count: enriched.filter((x) => x.status === "OPEN").length,
          closed_count: enriched.filter((x) => x.status !== "OPEN").length,
          wins,
          losses,
          breakeven: be,
          win_rate_pct: decided > 0 ? Number(((wins / decided) * 100).toFixed(1)) : 0,
          tp1_count: tp1c,
          tp2_count: tp2c,
          tp3_count: tp3c,
          total_pnl_usdt: Number(totalPnl.toFixed(2)),
        },
        trades: enriched,
      });
      return;
    }

    const resp = await fetch("/api/journal");
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || "Error cargando entradas");
    renderJournal(data);
  } catch (err) {
    showToast(`Error: ${err.message}`);
  }
}

function renderJournal(data) {
  const s = data.summary || {};
  const badge = document.getElementById("journalOpenBadge");
  if (s.open_count > 0) {
    badge.textContent = s.open_count;
    badge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
  }

  document.getElementById("jKpiOpen").textContent = `${s.open_count || 0} / ${s.total || 0}`;
  document.getElementById("jKpiClosed").textContent = `${s.closed_count || 0} cerradas`;
  document.getElementById("jKpiWR").textContent = `${s.win_rate_pct || 0}%`;
  document.getElementById("jKpiWL").textContent = `${s.wins || 0}W / ${s.losses || 0}L / ${s.breakeven || 0}BE`;
  document.getElementById("jKpiTPs").textContent = `${s.tp1_count || 0} · ${s.tp2_count || 0} · ${s.tp3_count || 0}`;

  const pnlEl = document.getElementById("jKpiPnl");
  const totalPnl = s.total_pnl_usdt || 0;
  pnlEl.textContent = `${totalPnl >= 0 ? "+" : ""}$${totalPnl.toFixed(2)}`;
  pnlEl.className = totalPnl >= 0 ? "text-green" : "text-red";

  const list = document.getElementById("journalList");
  const trades = data.trades || [];
  if (!trades.length) {
    list.innerHTML = `<div class="empty-state">Aún no has guardado ninguna entrada. Haz clic en <strong>📌 Guardar</strong> en cualquier señal o usa <strong>+ Nueva Entrada Manual</strong>.</div>`;
    return;
  }

  list.innerHTML = "";
  trades.forEach((t) => {
    const isLong = t.direction === "LONG";
    const isOpen = t.status === "OPEN";
    const card = document.createElement("div");
    card.className = `journal-card ${isLong ? "long" : "short"} ${isOpen ? "" : "closed-card"}`;

    let statusBadge = `<span class="badge badge-yellow">ABIERTA</span>`;
    if (t.status === "TP3") statusBadge = `<span class="badge badge-yellow">🚀 TP3</span>`;
    else if (t.status === "TP2") statusBadge = `<span class="badge badge-long">✅ TP2</span>`;
    else if (t.status === "TP1") statusBadge = `<span class="badge badge-long">✅ TP1</span>`;
    else if (t.status === "BE") statusBadge = `<span class="badge badge-neutral">⚖️ BREAKEVEN</span>`;
    else if (t.status === "SL") statusBadge = `<span class="badge badge-short">🛑 STOP LOSS</span>`;
    else if (t.status === "CLOSED") statusBadge = `<span class="badge badge-neutral">CERRADA</span>`;

    let liveStripHtml = "";
    if (isOpen && t.live_price !== null) {
      const roeClass = t.live_roe_pct >= 0 ? "text-green" : "text-red";
      const alertText =
        t.live_alert === "TP3_HIT"
          ? " 🚀 ¡TOCÓ TP3!"
          : t.live_alert === "TP2_HIT"
          ? " ✅ ¡TOCÓ TP2!"
          : t.live_alert === "TP1_HIT"
          ? " ✅ ¡TOCÓ TP1 (mueve SL a BE)!"
          : t.live_alert === "SL_HIT"
          ? " 🛑 ¡TOCÓ SL!"
          : "";
      const usdtTxt = t.margin_usdt > 0 ? ` (${t.live_pnl_usdt >= 0 ? "+" : ""}$${t.live_pnl_usdt})` : "";
      liveStripHtml = `
        <div class="live-strip">
          <span>Precio actual: <strong class="mono">${t.live_price}</strong>${alertText}</span>
          <strong class="mono ${roeClass}">ROE: ${t.live_roe_pct >= 0 ? "+" : ""}${t.live_roe_pct}%${usdtTxt}</strong>
        </div>`;
    } else if (!isOpen && t.pnl_pct !== null) {
      const pClass = t.pnl_pct >= 0 ? "text-green" : "text-red";
      const usdtTxt = t.margin_usdt > 0 ? ` (${t.pnl_usdt >= 0 ? "+" : ""}$${t.pnl_usdt})` : "";
      liveStripHtml = `
        <div class="live-strip">
          <span>Precio cierre: <strong class="mono">${t.exit_price}</strong></span>
          <strong class="mono ${pClass}">Resultado: ${t.pnl_pct >= 0 ? "+" : ""}${t.pnl_pct}%${usdtTxt}</strong>
        </div>`;
    }

    const actionsHtml = isOpen
      ? `
        <div class="quick-close-bar">
          <button class="btn btn-success btn-close-at" data-st="TP1" data-price="${t.tp1}">Cerrar TP1</button>
          <button class="btn btn-success btn-close-at" data-st="TP2" data-price="${t.tp2}">Cerrar TP2</button>
          <button class="btn btn-primary btn-close-at" data-st="TP3" data-price="${t.tp3}">Cerrar TP3</button>
          <button class="btn btn-secondary btn-close-at" data-st="BE" data-price="${t.entry_price}">BE</button>
          <button class="btn btn-danger btn-close-at" data-st="SL" data-price="${t.stop_loss}">SL</button>
          <button class="btn btn-secondary btn-del-trade" title="Eliminar">🗑️</button>
        </div>`
      : `
        <div class="quick-close-bar">
          <button class="btn btn-secondary btn-reopen-trade">Reabrir</button>
          <button class="btn btn-secondary btn-chart-j">Ver Gráfico</button>
          <button class="btn btn-danger btn-del-trade">Eliminar</button>
        </div>`;

    card.innerHTML = `
      <div class="sig-top">
        <div>
          <span class="sig-symbol">${t.symbol}</span>
          <span class="tf-tag">${t.timeframe}</span>
          <span class="badge ${isLong ? "badge-long" : "badge-short"}" style="margin-left:6px;">
            ${t.direction} ${t.leverage}x
          </span>
        </div>
        ${statusBadge}
      </div>

      ${liveStripHtml}

      <div class="levels-grid">
        <div class="level-item"><span>Entrada (${fmtTime(t.created_at)})</span><strong>${t.entry_price}</strong></div>
        <div class="level-item"><span>Stop Loss</span><strong class="text-red">${t.stop_loss}</strong></div>
        <div class="level-item"><span>TP1</span><strong class="text-green">${t.tp1}</strong></div>
        <div class="level-item"><span>TP2</span><strong class="text-green">${t.tp2}</strong></div>
        <div class="level-item"><span>TP3</span><strong class="text-yellow">${t.tp3}</strong></div>
        <div class="level-item"><span>Margen / Score</span><strong>$${t.margin_usdt || 0} · ${t.score || "-"}/100</strong></div>
      </div>

      ${t.notes ? `<div class="muted">📝 ${t.notes}</div>` : ""}

      ${actionsHtml}
    `;

    card.querySelectorAll(".btn-close-at").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const st = btn.dataset.st;
        const exitPrice = parseFloat(btn.dataset.price);
        await updateJournalTrade(t.id, { status: st, exit_price: exitPrice });
      });
    });

    const reopenBtn = card.querySelector(".btn-reopen-trade");
    if (reopenBtn) {
      reopenBtn.addEventListener("click", () => updateJournalTrade(t.id, { status: "OPEN" }));
    }

    const chartBtn = card.querySelector(".btn-chart-j");
    if (chartBtn) {
      chartBtn.addEventListener("click", () => openSymbolInChart(t.symbol, t.timeframe));
    }

    card.querySelector(".btn-del-trade").addEventListener("click", async () => {
      if (cloudMode) {
        writeLocalJournal(readLocalJournal().filter((x) => x.id !== t.id));
      } else {
        await fetch(`/api/journal/${t.id}`, { method: "DELETE" });
      }
      showToast(`Entrada ${t.symbol} eliminada`);
      loadJournal();
    });

    list.appendChild(card);
  });
}

async function updateJournalTrade(id, payload) {
  try {
    if (cloudMode) {
      const trades = readLocalJournal();
      const target = trades.find((x) => x.id === id);
      if (target) {
        if (payload.status) {
          target.status = payload.status;
          target.closed_at = payload.status === "OPEN" ? null : Date.now();
          if (payload.status === "OPEN") {
            target.exit_price = null;
            target.pnl_pct = null;
            target.pnl_usdt = null;
          }
        }
        if (payload.exit_price !== undefined && payload.exit_price !== null) {
          target.exit_price = payload.exit_price;
          const isLong = target.direction === "LONG";
          const rawPct = isLong
            ? ((target.exit_price - target.entry_price) / target.entry_price) * 100
            : ((target.entry_price - target.exit_price) / target.entry_price) * 100;
          const roe = rawPct * (target.leverage || 1);
          target.pnl_pct = Number(roe.toFixed(2));
          target.pnl_usdt = target.margin_usdt > 0 ? Number((target.margin_usdt * (roe / 100)).toFixed(2)) : 0;
        }
        writeLocalJournal(trades);
      }
      showToast(`Entrada actualizada (${payload.status})`);
      await loadJournal();
      return;
    }

    const resp = await fetch(`/api/journal/${id}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) throw new Error("No se pudo actualizar");
    showToast(`Entrada actualizada (${payload.status})`);
    await loadJournal();
  } catch (err) {
    showToast(`Error: ${err.message}`);
  }
}

// ==================== TAB 2: GRÁFICO Y CALCULADORA ====================
function openSymbolInChart(symbol, timeframe) {
  document.getElementById("chartSymbol").value = symbol;
  if (timeframe) document.getElementById("chartTimeframe").value = timeframe;
  switchTab("chart");
  loadSymbolDetail();
}

async function loadSymbolDetail() {
  const sym = document.getElementById("chartSymbol").value.trim().toUpperCase() || "BTCUSDT";
  const tf = document.getElementById("chartTimeframe").value;
  const minScore = document.getElementById("chartMinScore").value || 70;
  const errEl = document.getElementById("chartError");
  const btn = document.getElementById("btnLoadChart");

  btn.disabled = true;
  btn.textContent = "Cargando...";
  errEl.classList.add("hidden");

  try {
    const resp = await fetch(`/api/signal/${sym}?timeframe=${tf}&min_score=${minScore}`);
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || "No se pudo cargar el par");

    setSourceBadge(data.source_mode);
    setFngBadge(data.fear_and_greed);
    currentDetailSignal = data.signal;
    currentDetailSignal.intel = data.intel;
    currentDetailSignal.pro_smc = data.pro_smc;
    currentChartData = data;

    document.getElementById("chartTitle").textContent = `${data.signal.symbol} · ${data.signal.timeframe} (HTF ${data.signal.htf_timeframe})`;
    document.getElementById("fundingInfo").textContent =
      data.funding_rate_pct !== null ? `Funding: ${data.funding_rate_pct}%` : "";

    const badge = document.getElementById("chartSignalBadge");
    if (data.signal.direction === "LONG") {
      badge.textContent = `LONG · Score ${data.signal.score}`;
      badge.className = "badge badge-long";
    } else if (data.signal.direction === "SHORT") {
      badge.textContent = `SHORT · Score ${data.signal.score}`;
      badge.className = "badge badge-short";
    } else {
      badge.textContent = `NEUTRAL · Score ${data.signal.score}`;
      badge.className = "badge badge-neutral";
    }

    if (data.signal.suggested_leverage > 1) {
      document.getElementById("calcLeverage").value = data.signal.suggested_leverage;
    }

    renderDetailSignalCard(data.signal);
    updateRiskCalculator();
    drawCandleChart(data.candles, data.signal, data.sr_zones, data.pro_smc, data.forecast);
  } catch (err) {
    errEl.textContent = `Error: ${err.message}`;
    errEl.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = "Analizar Par";
  }
}

function renderDetailSignalCard(sig) {
  const box = document.getElementById("detailSignalBody");
  const probs = sig.probabilities || {};
  const probBlock = probs.tp1_pct !== undefined
    ? `
      <div class="prob-bar-grid" style="margin-bottom:8px;">
        <div class="prob-cell"><span>Prob. TP1</span><strong class="text-green">${probs.tp1_pct}%</strong><span class="muted">⏱️ ${probs.eta_tp1 || "~5h"}</span></div>
        <div class="prob-cell"><span>Prob. TP2</span><strong class="text-green">${probs.tp2_pct}%</strong><span class="muted">⏱️ ${probs.eta_tp2 || "~12h"}</span></div>
        <div class="prob-cell"><span>Prob. TP3</span><strong class="text-yellow">${probs.tp3_pct}%</strong><span class="muted">⏱️ ${probs.eta_tp3 || "~1d"}</span></div>
      </div>
      <div class="prob-source" style="margin-bottom:10px;">${probs.source || "Histórico"} · PF ${probs.profit_factor ?? "-"}</div>`
    : "";

  const smcNotes = (sig.pro_smc && sig.pro_smc.notes && sig.pro_smc.notes.length)
    ? `<div class="intel-strip" style="margin-bottom:10px; flex-direction:column; gap:4px;"><strong>🏛️ Lectura SMC + Fibonacci:</strong>${sig.pro_smc.notes.map((n) => `<span>• ${n}</span>`).join("")}</div>`
    : "";

  if (sig.direction === "NEUTRAL") {
    const reasons = (sig.confluences || []).map((c) => `<li>${c}</li>`).join("");
    box.innerHTML = `
      <p style="margin-bottom:10px;">No hay señal confirmada en este momento (Score <strong>${sig.score}/100</strong>).</p>
      <p class="muted" style="margin-bottom:8px;">Precio actual: <strong class="mono">${sig.price}</strong> · Tendencia ${sig.htf_timeframe}: <strong>${sig.htf_trend}</strong></p>
      ${probBlock}
      ${smcNotes}
      ${reasons ? `<ul class="confluences">${reasons}</ul>` : ""}
    `;
    return;
  }

  const reasons = (sig.confluences || []).map((c) => `<li>${c}</li>`).join("");
  const maxSafe = sig.max_safe_leverage || Math.max(2, Math.min(50, Math.floor(55 / Math.max(sig.risk_pct || 1.5, 0.5))));
  box.innerHTML = `
    <div class="levels-grid" style="margin-bottom:10px;">
      <div class="level-item"><span>Entrada</span><strong>${sig.entry_low} - ${sig.entry_high}</strong></div>
      <div class="level-item"><span>Stop Loss (-${sig.risk_pct}%)</span><strong class="text-red">${sig.stop_loss}</strong></div>
      <div class="level-item"><span>TP1 (${sig.rr_tp1}R · 40%)</span><strong class="text-green">${sig.tp1}</strong></div>
      <div class="level-item"><span>TP2 (${sig.rr_tp2}R · 35%)</span><strong class="text-green">${sig.tp2}</strong></div>
      <div class="level-item"><span>TP3 (${sig.rr_tp3}R · 25%)</span><strong class="text-yellow">${sig.tp3}</strong></div>
      <div class="level-item"><span>Apalanc. Seguro</span><strong>${sig.suggested_leverage}x (Máx ${maxSafe}x)</strong></div>
    </div>
    ${probBlock}
    ${smcNotes}
    <ul class="confluences" style="margin-bottom:10px;">${reasons}</ul>
    <div style="margin-bottom:12px; display:flex; flex-direction:column; gap:6px;">${buildIntelHtml(sig, sig.intel)}</div>
    <div style="display:flex; gap:8px;">
      <button id="btnSaveDetailSig" class="btn btn-success btn-sm" style="flex:1;">📌 Guardar Entrada</button>
      <button id="btnCopyDetailSig" class="btn btn-primary btn-sm" style="flex:1;">Copiar Señal</button>
    </div>
  `;
  document.getElementById("btnSaveDetailSig").addEventListener("click", () => openSaveModal(sig));
  document.getElementById("btnCopyDetailSig").addEventListener("click", () => copySignal(sig));
}

function updateRiskCalculator() {
  const capital = parseFloat(document.getElementById("calcCapital").value) || 0;
  const riskPct = parseFloat(document.getElementById("calcRiskPct").value) || 0;
  const lev = Math.max(1, parseFloat(document.getElementById("calcLeverage").value) || 1);

  const riskUsd = capital * (riskPct / 100);
  const sig = currentDetailSignal;
  const slPct = sig && sig.risk_pct > 0 ? sig.risk_pct : 1.5;

  const posSize = riskUsd / (slPct / 100);
  const margin = posSize / lev;

  // Apalancamiento máximo seguro en aislado para que el SL salte ANTES de la liquidación (con colchón por MMR/comisiones)
  const maxSafeLev = Math.max(2, Math.min(50, Math.floor(55 / Math.max(slPct, 0.5))));

  // Ganancia ponderada si se alcanzan TP1 (40%), TP2 (35%) y TP3 (25%)
  const weightedR = sig && sig.rr_tp3 > 0
    ? 0.4 * sig.rr_tp1 + 0.35 * sig.rr_tp2 + 0.25 * sig.rr_tp3
    : 0.4 * 1.2 + 0.35 * 2.2 + 0.25 * 3.5;
  const estProfit = riskUsd * weightedR;

  document.getElementById("outRiskUsd").textContent = `$${riskUsd.toFixed(2)}`;
  document.getElementById("outPosSize").textContent = `$${posSize.toFixed(2)}`;
  document.getElementById("outMargin").textContent = `$${margin.toFixed(2)}`;
  document.getElementById("outMaxSafeLev").textContent = `hasta ${maxSafeLev}x (SL ${slPct.toFixed(2)}%)`;
  document.getElementById("outEstProfit").textContent = `+$${estProfit.toFixed(2)} (${weightedR.toFixed(2)}R)`;

  const warnEl = document.getElementById("outLevWarning");
  if (lev > maxSafeLev) {
    warnEl.textContent = `⚠️ Peligro: con ${lev}x en aislado te liquidan ANTES de llegar al Stop Loss (${slPct.toFixed(2)}%). Baja a máximo ${maxSafeLev}x.`;
    warnEl.classList.remove("hidden");
  } else {
    warnEl.classList.add("hidden");
  }
}

function drawCandleChart(candles, signal, srZones = null, proSmc = null, forecast = null) {
  const canvas = document.getElementById("candleCanvas");
  const ctx = canvas.getContext("2d");
  const W = canvas.width;
  const H = canvas.height;
  ctx.clearRect(0, 0, W, H);

  if (!candles || !candles.length) return;

  const padL = 14;
  const padR = 92;
  const padT = 18;
  const padB = 26;
  const totalPlotW = W - padL - padR;
  const futureW = Math.round(totalPlotW * 0.24); // 24% espacio futuro a la derecha para proyección
  const plotW = totalPlotW - futureW;
  const plotH = H - padT - padB;
  const futureStartX = padL + plotW;

  let minP = Infinity;
  let maxP = -Infinity;
  candles.forEach((c) => {
    if (c.low < minP) minP = c.low;
    if (c.high > maxP) maxP = c.high;
  });

  if (signal && signal.direction !== "NEUTRAL") {
    [signal.stop_loss, signal.tp1, signal.tp2, signal.tp3].forEach((lvl) => {
      if (lvl < minP) minP = lvl;
      if (lvl > maxP) maxP = lvl;
    });
  }
  if (forecast && forecast.p25_path && forecast.p75_path) {
    forecast.p25_path.forEach((v) => { if (v < minP) minP = v; });
    forecast.p75_path.forEach((v) => { if (v > maxP) maxP = v; });
  }

  const range = maxP - minP || 1;
  minP -= range * 0.06;
  maxP += range * 0.06;

  const yOf = (p) => padT + ((maxP - p) / (maxP - minP)) * plotH;
  const stepX = plotW / candles.length;
  const xOf = (idx) => padL + idx * stepX + stepX / 2;

  // Fondo sutil para la zona de proyección futura
  ctx.fillStyle = "rgba(34, 211, 238, 0.03)";
  ctx.fillRect(futureStartX, padT, futureW, plotH);
  ctx.save();
  ctx.setLineDash([3, 3]);
  ctx.strokeStyle = "rgba(148, 163, 184, 0.28)";
  ctx.beginPath();
  ctx.moveTo(futureStartX, padT);
  ctx.lineTo(futureStartX, H - padB);
  ctx.stroke();
  ctx.restore();

  // Grid horizontal
  ctx.strokeStyle = "#1e2530";
  ctx.lineWidth = 1;
  ctx.fillStyle = "#848e9c";
  ctx.font = "11px ui-monospace, monospace";
  for (let g = 0; g <= 5; g++) {
    const p = minP + ((maxP - minP) * g) / 5;
    const y = yOf(p);
    ctx.beginPath();
    ctx.moveTo(padL, y);
    ctx.lineTo(W - padR, y);
    ctx.stroke();
    ctx.fillText(p.toPrecision(6), W - padR + 6, y + 4);
  }

  // Zonas sombreadas estilo TradingView (Profit verde / Riesgo rojo) en la zona futura
  if (signal && signal.direction !== "NEUTRAL") {
    const yEnt = yOf(signal.price);
    const ySl = yOf(signal.stop_loss);
    const yTp3 = yOf(signal.tp3);

    ctx.fillStyle = "rgba(14, 203, 129, 0.09)";
    ctx.fillRect(futureStartX, Math.min(yEnt, yTp3), futureW, Math.abs(yTp3 - yEnt));

    ctx.fillStyle = "rgba(246, 70, 93, 0.10)";
    ctx.fillRect(futureStartX, Math.min(yEnt, ySl), futureW, Math.abs(ySl - yEnt));
  }

  const showSR = document.getElementById("chkSR")?.checked ?? true;
  const showFVG = document.getElementById("chkFVG")?.checked ?? true;
  const showOB = document.getElementById("chkOB")?.checked ?? true;
  const showFib = document.getElementById("chkFib")?.checked ?? true;

  // Dibujar Zona Dorada de Fibonacci (0.618 - 0.65)
  if (showFib && proSmc && proSmc.fib) {
    const fib = proSmc.fib;
    const y618 = yOf(fib.f618);
    const y65 = yOf(fib.f65);
    const topY = Math.min(y618, y65);
    const hBox = Math.max(3, Math.abs(y65 - y618));
    if (fib.f618 >= minP && fib.f618 <= maxP) {
      ctx.fillStyle = "rgba(252, 213, 53, 0.13)";
      ctx.fillRect(padL, topY, totalPlotW, hBox);
      ctx.fillStyle = "rgba(252, 213, 53, 0.9)";
      ctx.font = "bold 9px sans-serif";
      ctx.fillText(`FIB 0.618 (${fib.f618.toPrecision(5)})`, padL + 6, topY - 3);
    }
  }

  // Dibujar Fair Value Gaps (FVG sin rellenar)
  if (showFVG && proSmc && proSmc.fvgs) {
    proSmc.fvgs.forEach((fvg) => {
      if (fvg.high < minP || fvg.low > maxP) return;
      const xStart = xOf(Math.max(0, Math.min(candles.length - 1, fvg.idx)));
      const yTop = yOf(fvg.high);
      const yBot = yOf(fvg.low);
      ctx.fillStyle =
        fvg.type === "BULLISH" ? "rgba(56, 189, 248, 0.14)" : "rgba(245, 158, 11, 0.14)";
      ctx.fillRect(xStart, yTop, futureStartX - xStart, Math.max(2, yBot - yTop));
      ctx.fillStyle = fvg.type === "BULLISH" ? "#38bdf8" : "#f59e0b";
      ctx.font = "bold 8.5px sans-serif";
      ctx.fillText("FVG", xStart + 4, yTop + 9);
    });
  }

  // Dibujar Order Blocks institucionales (OB)
  if (showOB && proSmc && proSmc.order_blocks) {
    proSmc.order_blocks.forEach((ob) => {
      if (ob.high < minP || ob.low > maxP) return;
      const xStart = xOf(Math.max(0, Math.min(candles.length - 1, ob.idx)));
      const yTop = yOf(ob.high);
      const yBot = yOf(ob.low);
      ctx.fillStyle =
        ob.type === "BULLISH" ? "rgba(14, 203, 129, 0.18)" : "rgba(246, 70, 93, 0.18)";
      ctx.fillRect(xStart, yTop, W - padR - xStart, Math.max(3, yBot - yTop));
      ctx.strokeStyle = ob.type === "BULLISH" ? "rgba(14, 203, 129, 0.65)" : "rgba(246, 70, 93, 0.65)";
      ctx.lineWidth = 1;
      ctx.strokeRect(xStart, yTop, W - padR - xStart, Math.max(3, yBot - yTop));
      ctx.fillStyle = ob.type === "BULLISH" ? "#0ecb81" : "#f6465d";
      ctx.font = "bold 9px sans-serif";
      ctx.fillText(ob.type === "BULLISH" ? "OB ALCISTA" : "OB BAJISTA", xStart + 4, yTop - 3);
    });
  }

  // Dibujar Techos (Resistencias) y Pisos (Soportes) automáticos de puntos altos/bajos anteriores
  if (showSR && srZones) {
    (srZones.resistances || []).forEach((rVal) => {
      if (rVal < minP || rVal > maxP) return;
      const y = yOf(rVal);
      ctx.save();
      ctx.strokeStyle = "rgba(246, 70, 93, 0.45)";
      ctx.lineWidth = 1.2;
      ctx.setLineDash([2, 3]);
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(W - padR, y);
      ctx.stroke();
      ctx.restore();
      ctx.fillStyle = "rgba(246, 70, 93, 0.85)";
      ctx.font = "bold 9px sans-serif";
      ctx.fillText(`TECHO ${rVal.toPrecision(5)}`, padL + 6, y - 4);
    });
    (srZones.supports || []).forEach((sVal) => {
      if (sVal < minP || sVal > maxP) return;
      const y = yOf(sVal);
      ctx.save();
      ctx.strokeStyle = "rgba(14, 203, 129, 0.45)";
      ctx.lineWidth = 1.2;
      ctx.setLineDash([2, 3]);
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(W - padR, y);
      ctx.stroke();
      ctx.restore();
      ctx.fillStyle = "rgba(14, 203, 129, 0.85)";
      ctx.font = "bold 9px sans-serif";
      ctx.fillText(`PISO ${sVal.toPrecision(5)}`, padL + 6, y + 11);
    });
  }

  // Velas
  const barW = Math.max(2, stepX * 0.65);
  candles.forEach((c, idx) => {
    const x = xOf(idx);
    const up = c.close >= c.open;
    const color = up ? "#0ecb81" : "#f6465d";

    ctx.strokeStyle = color;
    ctx.lineWidth = 1.2;
    ctx.beginPath();
    ctx.moveTo(x, yOf(c.high));
    ctx.lineTo(x, yOf(c.low));
    ctx.stroke();

    const yOpen = yOf(c.open);
    const yClose = yOf(c.close);
    const bodyTop = Math.min(yOpen, yClose);
    const bodyH = Math.max(1.5, Math.abs(yClose - yOpen));
    ctx.fillStyle = color;
    ctx.fillRect(x - barW / 2, bodyTop, barW, bodyH);
  });

  // Líneas EMA21, EMA50, VWAP
  const drawLine = (key, color) => {
    ctx.strokeStyle = color;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    let started = false;
    candles.forEach((c, idx) => {
      if (c[key] !== null && c[key] !== undefined) {
        const x = xOf(idx);
        const y = yOf(c[key]);
        if (!started) {
          ctx.moveTo(x, y);
          started = true;
        } else {
          ctx.lineTo(x, y);
        }
      }
    });
    ctx.stroke();
  };

  drawLine("ema21", "#fcd535");
  drawLine("ema50", "#a855f7");
  drawLine("vwap", "#38bdf8");

  // Niveles de señal (SL, Entry, TP1, TP2, TP3) + Línea de Proyección Esperada
  const lastCandle = candles[candles.length - 1];
  const lastX = xOf(candles.length - 1);
  const lastY = yOf(lastCandle.close);

  if (signal && signal.direction !== "NEUTRAL") {
    const levels = [
      { label: "TP3", price: signal.tp3, color: "#fcd535" },
      { label: "TP2", price: signal.tp2, color: "#0ecb81" },
      { label: "TP1", price: signal.tp1, color: "#0ecb81" },
      { label: "ENT", price: signal.price, color: "#e2e8f0" },
      { label: "SL", price: signal.stop_loss, color: "#f6465d" },
    ];
    levels.forEach((lvl) => {
      const y = yOf(lvl.price);
      ctx.save();
      ctx.setLineDash([5, 4]);
      ctx.strokeStyle = lvl.color;
      ctx.lineWidth = 1.25;
      ctx.beginPath();
      ctx.moveTo(padL, y);
      ctx.lineTo(W - padR, y);
      ctx.stroke();
      ctx.restore();

      ctx.fillStyle = lvl.color;
      ctx.fillRect(W - padR + 2, y - 9, padR - 6, 17);
      ctx.fillStyle = "#0b0e11";
      ctx.font = "bold 10px ui-monospace, monospace";
      ctx.fillText(`${lvl.label} ${lvl.price}`, W - padR + 5, y + 3);
    });
  }

  // Dibujar CURVA ESTADÍSTICA REAL (+12 velas desde 15 patrones históricos similares + cono p25-p75)
  if (forecast && forecast.mean_path && forecast.mean_path.length) {
    const hLen = forecast.mean_path.length;
    const fx = (k) => futureStartX + ((k + 1) / hLen) * (futureW * 0.94);

    // Cono de confianza (percentil 25 a 75)
    ctx.save();
    ctx.beginPath();
    ctx.moveTo(lastX, lastY);
    for (let k = 0; k < hLen; k++) {
      ctx.lineTo(fx(k), yOf(forecast.p75_path[k]));
    }
    for (let k = hLen - 1; k >= 0; k--) {
      ctx.lineTo(fx(k), yOf(forecast.p25_path[k]));
    }
    ctx.closePath();
    ctx.fillStyle = "rgba(34, 211, 238, 0.14)";
    ctx.fill();
    ctx.restore();

    // Línea central real proyectada (vela a vela)
    const dirColor = forecast.direction === "UP" ? "#0ecb81" : "#f6465d";
    ctx.save();
    ctx.strokeStyle = "#22d3ee";
    ctx.lineWidth = 2.4;
    ctx.beginPath();
    ctx.moveTo(lastX, lastY);
    for (let k = 0; k < hLen; k++) {
      ctx.lineTo(fx(k), yOf(forecast.mean_path[k]));
    }
    ctx.stroke();
    ctx.restore();

    // Punto final con precio estimado real
    const endX = fx(hLen - 1);
    const endP = forecast.mean_path[hLen - 1];
    const endY = yOf(endP);
    ctx.beginPath();
    ctx.arc(endX, endY, 4, 0, Math.PI * 2);
    ctx.fillStyle = dirColor;
    ctx.fill();

    const dirTxt = forecast.direction === "UP" ? "ALCISTA" : "BAJISTA";
    ctx.fillStyle = "#22d3ee";
    ctx.font = "bold 9.5px sans-serif";
    ctx.fillText(`CURVA REAL (+${hLen}v)`, futureStartX + 6, padT + 12);
    ctx.fillStyle = dirColor;
    ctx.font = "bold 9.5px sans-serif";
    ctx.fillText(
      `${forecast.consensus_pct}% ${dirTxt} (${forecast.expected_move_pct >= 0 ? "+" : ""}${forecast.expected_move_pct}%)`,
      futureStartX + 6,
      padT + 25
    );
  }
}

// ==================== TAB 3: BACKTESTER HISTÓRICO ====================
async function runBacktestUI() {
  const btn = document.getElementById("btnRunBacktest");
  const errEl = document.getElementById("btError");
  const resEl = document.getElementById("btResults");

  btn.disabled = true;
  btn.textContent = "Simulando...";
  errEl.classList.add("hidden");

  const payload = {
    symbol: document.getElementById("btSymbol").value.trim().toUpperCase() || "BTCUSDT",
    timeframe: document.getElementById("btTimeframe").value,
    candles: parseInt(document.getElementById("btCandles").value, 10),
    min_score: parseInt(document.getElementById("btMinScore").value, 10),
    risk_per_trade_pct: parseFloat(document.getElementById("btRiskPct").value),
    move_be_after_tp1: document.getElementById("btMoveBe").checked,
  };

  try {
    const resp = await fetch("/api/backtest", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || "Error ejecutando backtest");
    if (data.error) throw new Error(data.error);

    setSourceBadge(data.source_mode);
    renderBacktestResults(data);
    resEl.classList.remove("hidden");
  } catch (err) {
    errEl.textContent = `Error: ${err.message}`;
    errEl.classList.remove("hidden");
  } finally {
    btn.disabled = false;
    btn.textContent = "Ejecutar Backtest";
  }
}

function renderBacktestResults(data) {
  const s = data.summary;
  document.getElementById("kpiTrades").textContent = s.total_trades;
  document.getElementById("kpiWL").textContent = `${s.wins}W / ${s.losses}L`;
  document.getElementById("kpiWinRate").textContent = `${s.win_rate_pct}%`;
  document.getElementById("kpiTp1").textContent = `${s.tp1_rate_pct}%`;
  document.getElementById("kpiTp1Count").textContent = `${s.tp1_hits} de ${s.total_trades}`;
  document.getElementById("kpiTp2").textContent = `${s.tp2_rate_pct}%`;
  document.getElementById("kpiTp2Count").textContent = `${s.tp2_hits} de ${s.total_trades}`;
  document.getElementById("kpiTp3").textContent = `${s.tp3_rate_pct}%`;
  document.getElementById("kpiTp3Count").textContent = `${s.tp3_hits} de ${s.total_trades}`;
  document.getElementById("kpiPF").textContent = s.profit_factor.toFixed(2);
  document.getElementById("kpiExp").textContent = `Esperanza: ${s.expectancy_r >= 0 ? "+" : ""}${s.expectancy_r}R`;

  const retEl = document.getElementById("kpiReturn");
  retEl.textContent = `${s.net_return_pct >= 0 ? "+" : ""}${s.net_return_pct}%`;
  retEl.className = s.net_return_pct >= 0 ? "text-green" : "text-red";
  document.getElementById("kpiDD").textContent = `Max DD: -${s.max_drawdown_pct}%`;

  document.getElementById("btPeriod").textContent =
    `${data.symbol} (${data.timeframe} / HTF ${data.htf_timeframe}) · ${fmtTime(s.start_time)} → ${fmtTime(s.end_time)}`;

  drawEquityCurve(data.equity_curve || []);

  const tbody = document.getElementById("btTradesBody");
  if (!data.trades || !data.trades.length) {
    tbody.innerHTML = `<tr><td colspan="12" class="center muted">No hubo señales con ese Score mínimo en este periodo. Prueba bajar el Score mínimo a 65.</td></tr>`;
    return;
  }

  tbody.innerHTML = "";
  data.trades.forEach((t) => {
    const tr = document.createElement("tr");
    const pnlClass = t.pnl_r >= 0 ? "text-green" : "text-red";
    const dirBadge =
      t.direction === "LONG"
        ? '<span class="badge badge-long">LONG</span>'
        : '<span class="badge badge-short">SHORT</span>';

    tr.innerHTML = `
      <td>${t.id}</td>
      <td class="mono">${fmtTime(t.entry_time)}</td>
      <td>${dirBadge}</td>
      <td>${t.score}</td>
      <td class="mono">${t.entry_price}</td>
      <td class="mono text-red">${t.stop_loss}</td>
      <td class="mono ${t.hit_tp1 ? "text-green" : "muted"}">${t.hit_tp1 ? "✓ " : ""}${t.tp1}</td>
      <td class="mono ${t.hit_tp2 ? "text-green" : "muted"}">${t.hit_tp2 ? "✓ " : ""}${t.tp2}</td>
      <td class="mono ${t.hit_tp3 ? "text-yellow" : "muted"}">${t.hit_tp3 ? "🚀 " : ""}${t.tp3}</td>
      <td><strong>${t.outcome}</strong></td>
      <td class="mono ${pnlClass}">${t.pnl_r >= 0 ? "+" : ""}${t.pnl_r}R</td>
      <td class="mono ${pnlClass}">${t.pnl_account_pct >= 0 ? "+" : ""}${t.pnl_account_pct}%</td>
    `;
    tbody.appendChild(tr);
  });
}

function drawEquityCurve(points) {
  const canvas = document.getElementById("equityCanvas");
  const ctx = canvas.getContext("2d");
  const W = canvas.width;
  const H = canvas.height;
  ctx.clearRect(0, 0, W, H);

  if (!points || points.length < 2) {
    ctx.fillStyle = "#848e9c";
    ctx.font = "13px sans-serif";
    ctx.fillText("Sin suficientes operaciones para graficar curva de capital.", 20, 40);
    return;
  }

  const padL = 55;
  const padR = 20;
  const padT = 18;
  const padB = 22;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const vals = points.map((p) => p.equity);
  let minV = Math.min(...vals, 100);
  let maxV = Math.max(...vals, 100);
  const span = maxV - minV || 1;
  minV -= span * 0.08;
  maxV += span * 0.08;

  const xOf = (i) => padL + (i / (points.length - 1)) * plotW;
  const yOf = (v) => padT + ((maxV - v) / (maxV - minV)) * plotH;

  // Línea base 100
  const y100 = yOf(100);
  ctx.save();
  ctx.setLineDash([4, 4]);
  ctx.strokeStyle = "#475569";
  ctx.beginPath();
  ctx.moveTo(padL, y100);
  ctx.lineTo(W - padR, y100);
  ctx.stroke();
  ctx.restore();

  // Etiquetas eje Y
  ctx.fillStyle = "#848e9c";
  ctx.font = "11px ui-monospace, monospace";
  for (let g = 0; g <= 4; g++) {
    const v = minV + ((maxV - minV) * g) / 4;
    ctx.fillText(v.toFixed(1), 8, yOf(v) + 4);
  }

  // Curva
  const lastVal = vals[vals.length - 1];
  const lineColor = lastVal >= 100 ? "#0ecb81" : "#f6465d";

  ctx.strokeStyle = lineColor;
  ctx.lineWidth = 2.2;
  ctx.beginPath();
  points.forEach((p, idx) => {
    const x = xOf(idx);
    const y = yOf(p.equity);
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();

  // Área sombreada
  ctx.lineTo(xOf(points.length - 1), H - padB);
  ctx.lineTo(xOf(0), H - padB);
  ctx.closePath();
  ctx.fillStyle = lastVal >= 100 ? "rgba(14, 203, 129, 0.12)" : "rgba(246, 70, 93, 0.12)";
  ctx.fill();
}

// ==================== TAB: NOTICIAS CRIPTO ====================
async function loadNews() {
  const box = document.getElementById("newsList");
  const btn = document.getElementById("btnRefreshNews");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Actualizando...";
  }
  try {
    const resp = await fetch("/api/news?limit=14");
    const data = await resp.json();
    if (!resp.ok) throw new Error("No se pudieron cargar noticias");
    setFngBadge(data.fear_and_greed);
    const items = data.news || [];
    if (!items.length) {
      box.innerHTML = `<div class="empty-state">No hay noticias disponibles en este momento.</div>`;
      return;
    }
    box.innerHTML = "";
    items.forEach((n) => {
      const a = document.createElement("a");
      a.className = "news-card";
      a.href = n.url || "#";
      a.target = "_blank";
      a.rel = "noopener noreferrer";

      let impBadge = `<span class="badge badge-neutral">NEUTRAL</span>`;
      if (n.impact === "BAJISTA") impBadge = `<span class="badge badge-short">🔴 BAJISTA</span>`;
      else if (n.impact === "ALCISTA") impBadge = `<span class="badge badge-long">🟢 ALCISTA</span>`;
      else if (n.impact === "MACRO") impBadge = `<span class="badge badge-yellow">🟡 MACRO / VOLATILIDAD</span>`;

      a.innerHTML = `
        <div class="news-meta">
          ${impBadge}
          <span>${n.source || "Cripto"} · ${n.published_on ? fmtTime(n.published_on) : ""}</span>
        </div>
        <div class="news-title">${n.title}</div>
      `;
      box.appendChild(a);
    });
  } catch (err) {
    box.innerHTML = `<div class="empty-state">Error cargando noticias: ${err.message}</div>`;
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Actualizar Noticias";
    }
  }
}

// ==================== TAB: EXPLOSIONES + ALERTAS CELULAR (ntfy) ====================
let alertsConfigHydrated = false;

async function loadExplosions() {
  const grid = document.getElementById("explosionsGrid");
  const pill = document.getElementById("explosionsCountPill");
  const badge = document.getElementById("explosionsBadge");
  const warmupEl = document.getElementById("explosionsWarmupInfo");
  if (!grid) return;

  try {
    const resp = await fetch("/api/explosions");
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || "Error cargando radar de explosiones");

    if (!alertsConfigHydrated && data.config) {
      alertsConfigHydrated = true;
      const en = document.getElementById("alertEnabled");
      const top = document.getElementById("alertTopic");
      const mv = document.getElementById("alertMinMove");
      const vl = document.getElementById("alertMinVol");
      if (en) en.checked = Boolean(data.config.enabled);
      if (top && data.config.ntfy_topic) top.value = data.config.ntfy_topic;
      if (mv && data.config.min_move_pct) mv.value = String(data.config.min_move_pct);
      if (vl && data.config.min_vol_ratio) vl.value = String(data.config.min_vol_ratio);
    }

    const events = data.events || [];
    if (pill) pill.textContent = events.length;
    if (badge) {
      badge.textContent = events.length;
      badge.classList.toggle("hidden", events.length === 0);
    }
    if (warmupEl) {
      const ws = data.warmup_sec || 0;
      warmupEl.textContent =
        ws < 30
          ? `Vigilando ${data.tracked_pairs || 522} pares · Calentando ventana de 5m (${ws}s)...`
          : `Vigilando ${data.tracked_pairs || 522} pares en vivo · Ventana activa: ${Math.min(5, Math.max(1, Math.round(ws / 60)))}m`;
    }

    if (!events.length) {
      const pauseMsg = data.paused_reason
        ? `🛡️ ${data.paused_reason}`
        : `Sin dumps ni pumps válidos a favor de BTC en los últimos 5 minutos.`;
      grid.innerHTML = `
        <div class="empty-state">
          ${pauseMsg}<br/>
          <span class="muted">${data.cloud_mode ? "En modo nube Vercel las alertas 24/7 corren desde GitHub Actions para no gastar tu cuota gratis." : "El monitor sigue vigilando en vivo (vía MEXC, 0% límite de IP de Binance) y solo mostrará entradas seguras a favor de BTC."}</span>
        </div>`;
      return;
    }

    grid.innerHTML = "";
    events.forEach((ev) => {
      const isLong = ev.direction === "LONG";
      const card = document.createElement("div");
      card.className = `signal-card ${isLong ? "long" : "short"}`;
      const minsTxt = ev.window_sec < 60 ? `${ev.window_sec}s` : `${(ev.window_sec / 60).toFixed(1)}m`;
      const expScore = ev.score ?? (ev.vol_ratio >= 5 ? 85 : 75);
      const sigForActions = {
        ...ev,
        direction: isLong ? "LONG" : "SHORT",
        timeframe: "5m",
        htf_timeframe: "30m",
        htf_trend: isLong ? "PUMP 5m" : "DUMP 5m",
        score: expScore,
      };
      const probs = ev.probabilities || {};
      const p1 = probs.tp1_pct ?? 58;
      const p2 = probs.tp2_pct ?? 34;
      const p3 = probs.tp3_pct ?? 18;
      const e1 = probs.eta_tp1 || "~20m";
      const e2 = probs.eta_tp2 || "~45m";
      const e3 = probs.eta_tp3 || "~1.5h";
      const pSrc = probs.source || "Base estadística explosiones 5m";

      card.innerHTML = `
        <div class="sig-top">
          <div>
            <span class="sig-symbol">${ev.symbol}</span>
            <span class="tf-tag">5m Rebote</span>
            <span class="tf-tag">Vol ${ev.vol_ratio}x</span>
            <span class="badge ${isLong ? "badge-long" : "badge-short"}" style="margin-left:6px;">
              ${isLong ? "LONG" : "SHORT"} (${ev.explosion_type || "SPIKE"} ${ev.pct_move >= 0 ? "+" : ""}${ev.pct_move}%)
            </span>
          </div>
          <span class="score-ring">${expScore >= 80 ? "⭐ " : ""}${expScore}/100</span>
        </div>

        <div class="live-strip">
          <span><strong>${ev.live_status_label || ev.stage_label}</strong>${ev.age_sec ? ` (hace ${Math.max(1, Math.round(ev.age_sec / 60))}m)` : ""}</span>
          <span class="mono">Actual: <strong>${ev.current_price || ev.price}</strong></span>
        </div>

        <div class="levels-grid">
          <div class="level-item">
            <span>Zona de Entrada</span>
            <strong>${ev.entry_low} - ${ev.entry_high}</strong>
          </div>
          <div class="level-item">
            <span>Stop Loss (-${ev.risk_pct}%)</span>
            <strong class="text-red">${ev.stop_loss}</strong>
          </div>
          <div class="level-item">
            <span>TP1 (40% + SL a BE)</span>
            <strong class="text-green">${ev.tp1}</strong>
          </div>
          <div class="level-item">
            <span>TP2 (35%)</span>
            <strong class="text-green">${ev.tp2}</strong>
          </div>
          <div class="level-item">
            <span>TP3 (25%)</span>
            <strong class="text-yellow">${ev.tp3}</strong>
          </div>
          <div class="level-item">
            <span>Apalanc. Seguro</span>
            <strong>${ev.suggested_leverage}x (Máx ${ev.max_safe_leverage}x)</strong>
          </div>
        </div>

        <div class="prob-bar-grid">
          <div class="prob-cell"><span>Prob. TP1</span><strong class="text-green">${p1}%</strong><span class="muted">⏱️ ${e1}</span></div>
          <div class="prob-cell"><span>Prob. TP2</span><strong class="text-green">${p2}%</strong><span class="muted">⏱️ ${e2}</span></div>
          <div class="prob-cell"><span>Prob. TP3</span><strong class="text-yellow">${p3}%</strong><span class="muted">⏱️ ${e3}</span></div>
        </div>
        <div class="prob-source">${pSrc}</div>

        <div class="sig-actions">
          <a class="btn btn-primary btn-sm" href="https://www.binance.com/es/futures/${ev.symbol}" target="_blank" rel="noopener noreferrer">Binance ↗</a>
          <button class="btn btn-secondary btn-sm btn-open-5m">Gráfico 5m</button>
          <button class="btn btn-success btn-sm btn-save-exp">📌 Guardar</button>
          <button class="btn btn-secondary btn-sm btn-copy-exp">Copiar</button>
        </div>
      `;
      card.querySelector(".btn-open-5m").addEventListener("click", () => openSymbolInChart(ev.symbol, "5m"));
      card.querySelector(".btn-save-exp").addEventListener("click", () => openSaveModal(sigForActions));
      card.querySelector(".btn-copy-exp").addEventListener("click", () => copySignal(sigForActions));
      grid.appendChild(card);
    });
  } catch (err) {
    grid.innerHTML = `<div class="empty-state">Error cargando explosiones: ${err.message}</div>`;
  }
}

async function saveAlertsConfig() {
  const statusEl = document.getElementById("alertStatusMsg");
  const topic = (document.getElementById("alertTopic")?.value || "").trim();
  const payload = {
    enabled: Boolean(document.getElementById("alertEnabled")?.checked),
    ntfy_topic: topic,
    min_move_pct: parseFloat(document.getElementById("alertMinMove")?.value || "2.2"),
    min_vol_ratio: parseFloat(document.getElementById("alertMinVol")?.value || "3.0"),
    cooldown_minutes: 15,
  };
  try {
    const resp = await fetch("/api/alerts/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || "No se pudo guardar");
    showToast("Configuración de alertas al celular guardada");
    if (statusEl) {
      statusEl.className = "text-green";
      statusEl.textContent = payload.enabled
        ? `✅ Alertas ACTIVAS en ntfy.sh/${topic}`
        : "⏸️ Configuración guardada (alertas pausadas).";
    }
  } catch (err) {
    if (statusEl) {
      statusEl.className = "text-red";
      statusEl.textContent = `❌ ${err.message}`;
    }
  }
}

async function testAlertPush() {
  const statusEl = document.getElementById("alertStatusMsg");
  const topic = (document.getElementById("alertTopic")?.value || "").trim();
  if (!topic) {
    if (statusEl) {
      statusEl.className = "text-red";
      statusEl.textContent = "❌ Primero escribe un Tema privado arriba (ej: binance-ackyul-8492).";
    }
    return;
  }
  await saveAlertsConfig();
  try {
    const resp = await fetch("/api/alerts/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ntfy_topic: topic }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.detail || "No se pudo enviar la prueba");
    showToast("🔔 Alerta de prueba enviada a tu celular");
    if (statusEl) {
      statusEl.className = "text-green";
      statusEl.textContent = `🔔 ¡Enviada! Revisa la app ntfy en tu celular (${topic}).`;
    }
  } catch (err) {
    if (statusEl) {
      statusEl.className = "text-red";
      statusEl.textContent = `❌ ${err.message}`;
    }
  }
}

// ==================== EVENT LISTENERS ====================
document.addEventListener("DOMContentLoaded", () => {
  document.querySelectorAll(".tab-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchTab(btn.dataset.tab));
  });

  document.getElementById("btnScanBest").addEventListener("click", runBestSignals);
  document.getElementById("btnScanMoreCloud")?.addEventListener("click", scanNextCloudBatch);
  document.getElementById("btnStopBestScan")?.addEventListener("click", stopBestSignalsScan);
  document.getElementById("bestMode")?.addEventListener("change", runBestSignals);
  document.getElementById("bestTf")?.addEventListener("change", runBestSignals);
  ["bestMaxSpeed", "bestOnlyFast"].forEach((id) => {
    document.getElementById(id)?.addEventListener("change", () => {
      if (cloudScanState) renderBestStateUI(cloudScanState, document.getElementById("bestTf")?.value || "15m", !isBestScanning);
    });
  });
  document.getElementById("btnScanNow").addEventListener("click", runScan);
  document.getElementById("autoRefreshToggle").addEventListener("change", setupAutoRefresh);

  document.getElementById("btnLoadChart").addEventListener("click", loadSymbolDetail);
  document.getElementById("btnSendToBacktest").addEventListener("click", () => {
    document.getElementById("btSymbol").value = document.getElementById("chartSymbol").value;
    document.getElementById("btTimeframe").value = document.getElementById("chartTimeframe").value;
    switchTab("backtest");
    runBacktestUI();
  });

  ["calcCapital", "calcRiskPct", "calcLeverage"].forEach((id) => {
    document.getElementById(id).addEventListener("input", updateRiskCalculator);
  });

  ["chkSR", "chkFVG", "chkOB", "chkFib"].forEach((id) => {
    document.getElementById(id)?.addEventListener("change", () => {
      if (currentChartData) {
        drawCandleChart(
          currentChartData.candles,
          currentChartData.signal,
          currentChartData.sr_zones,
          currentChartData.pro_smc,
          currentChartData.forecast
        );
      }
    });
  });

  document.getElementById("btnRunBacktest").addEventListener("click", runBacktestUI);

  document.getElementById("btnRefreshJournal").addEventListener("click", loadJournal);
  document.getElementById("btnRefreshNews").addEventListener("click", loadNews);
  document.getElementById("btnSaveAlerts")?.addEventListener("click", saveAlertsConfig);
  document.getElementById("btnTestAlert")?.addEventListener("click", testAlertPush);
  document.getElementById("btnRefreshExplosions")?.addEventListener("click", loadExplosions);
  document.getElementById("btnNewManualTrade").addEventListener("click", () => openSaveModal(null));
  document.getElementById("btnCloseModal").addEventListener("click", closeSaveModal);
  document.getElementById("btnCancelModal").addEventListener("click", closeSaveModal);
  document.getElementById("saveTradeForm").addEventListener("submit", submitSaveTrade);
  document.getElementById("saveModal").addEventListener("click", (e) => {
    if (e.target.id === "saveModal") closeSaveModal();
  });

  // Detectar si corre en Vercel (modo nube: usa localStorage y pausa auto-refresco para ahorrar CPU gratis)
  fetch("/api/health")
    .then((r) => r.json())
    .then((h) => {
      cloudMode = Boolean(h.cloud_mode);
      setFngBadge(h.fear_and_greed);
      setBtcRegimeBadge(h.btc_regime);
      if (cloudMode) {
        document.getElementById("autoRefreshToggle").checked = false;
      }
    })
    .catch(() => {})
    .finally(() => {
      loadSymbolsAutocomplete();
      runBestSignals();
      if (!cloudMode) {
        runScan();
        newsLoaded = true;
        loadNews();
      }
      loadJournal();
      setupAutoRefresh();
    });
});

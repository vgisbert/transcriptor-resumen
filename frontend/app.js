(() => {
  let API_BASE = 'http://127.0.0.1:8005';
  let WS_BASE = 'ws://127.0.0.1:8005';

  const state = {
    config: {},
    session: {},
    aiCatalog: {},
    aiDrafts: {},
    aiFetchedModels: {},
    aiEditingProvider: 'gemini',
    devices: [],
    activePage: 'capture',
    isRecording: false,
    recStartMs: 0,
    recTimerId: null,
    isTranscribing: false,
    isSummarizing: false,
    activeMedia: null, // { file_path, filename, duration, has_video, tracks }
    // Subtítulos y onda (Página 2)
    cues: [], // [{ id, start, end, text }]
    undoStack: [],
    redoStack: [],
    selectedCueIdx: -1,
    activePlaybackCueIdx: -1,
    subtitlesAutoModifiedAfterExport: false,
    reverseSyncTimer: null,
    reverseSyncUndoBurstMs: 0,
    // Waveform
    wavePeaks: [],
    waveDuration: 0,
    cursorSec: 0,
    lastExplicitSeekMs: 0,
    viewStart: 0, // [0..1]
    viewEnd: 1,   // [0..1]
    isPanningWave: false,
    isScrubbingWave: false,
    panOriginX: 0,
    panOriginStart: 0,
    panOriginEnd: 1,
    rafId: null,
    // Buscar / sustituir (Página 2)
    findMatches: [], // cue indices
    findMatchCursor: -1,
    // Edición, Undo/Redo y Buscar/Sustituir (Página 3: Texto Completo)
    fulltextUndoStack: [],
    fulltextRedoStack: [],
    fulltextLastCommittedText: '',
    fulltextUndoBurstMs: 0,
    fulltextFindMatches: [], // [{ start, end }]
    fulltextFindCursor: -1,
    // Modales y timers
    promptModalMode: 'new',
    ws: null,
    wsReconnectTimer: null,
    persistTimer: null,
    whisperPollTimer: null,
  };

  const $ = (id) => document.getElementById(id);

  // --- Utilidades ---
  function toast(msg, type = 'info', duration = 3500) {
    const container = $('toastContainer');
    const el = document.createElement('div');
    el.className = `toast ${type}`;
    el.textContent = msg;
    container.appendChild(el);
    setTimeout(() => {
      el.style.opacity = '0';
      el.style.transition = 'opacity 0.25s';
      setTimeout(() => el.remove(), 260);
    }, duration);
  }

  async function apiFetch(path, options = {}) {
    const res = await fetch(`${API_BASE}${path}`, {
      headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
      ...options,
    });
    let data = null;
    try { data = await res.json(); } catch {}
    if (!res.ok) {
      const detail = (data && (data.detail || data.message)) || `Error HTTP ${res.status}`;
      const err = new Error(detail);
      err.status = res.status;
      throw err;
    }
    return data;
  }

  function basename(p) {
    if (!p) return '';
    return p.split(/[\\/]/).pop() || p;
  }

  function dirname(p) {
    if (!p) return '';
    const idx = Math.max(p.lastIndexOf('\\'), p.lastIndexOf('/'));
    return idx > 0 ? p.slice(0, idx) : '';
  }

  function joinPath(dir, fileName) {
    if (!dir) return fileName;
    const sep = dir.includes('\\') ? '\\' : '/';
    return dir.replace(/[\\/]+$/, '') + sep + fileName;
  }

  function getOriginOutputDir() {
    if (state.activeMedia && state.activeMedia.file_path) {
      const d = dirname(state.activeMedia.file_path);
      if (d) return d;
    }
    if (state.session && state.session.source_dir) {
      return state.session.source_dir;
    }
    return state.config.work_dir || '';
  }

  function getActiveDisplayDir() {
    if (state.activePage === 'capture') {
      return state.config.work_dir || 'salidas';
    }
    return getOriginOutputDir() || state.config.work_dir || 'salidas';
  }

  function updateWorkDirChipUI() {
    const dir = getActiveDisplayDir();
    const isOriginMode = state.activePage !== 'capture' && !!getOriginOutputDir();
    $('workDirLabel').textContent = dir;
    $('workDirChip').title = isOriginMode
      ? `Carpeta de trabajo (origen del archivo): ${dir}\n(Las pestañas 2–4 guardan siempre en la carpeta de origen)`
      : `Carpeta de grabaciones / salida por defecto: ${dir}\n(Clic para cambiar)`;
  }

  function countWords(text) {
    const trimmed = (text || '').trim();
    return trimmed ? trimmed.split(/\s+/).length : 0;
  }

  function dbToPercent(db) {
    const clamped = Math.max(-60, Math.min(0, Number(db) || -60));
    return ((clamped + 60) / 60) * 100;
  }

  function formatDuration(sec) {
    if (!sec || !Number.isFinite(sec)) return '--:--';
    const total = Math.max(0, Math.floor(sec));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    const pad = (n) => String(n).padStart(2, '0');
    return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}` : `${pad(m)}:${pad(s)}`;
  }

  function formatTimeShort(sec) {
    const val = Math.max(0, Number(sec) || 0);
    const h = Math.floor(val / 3600);
    const m = Math.floor((val % 3600) / 60);
    const s = Math.floor(val % 60);
    const d = Math.floor((val - Math.floor(val)) * 10);
    const pad = (n) => String(n).padStart(2, '0');
    return h > 0 ? `${pad(h)}:${pad(m)}:${pad(s)}.${d}` : `${pad(m)}:${pad(s)}.${d}`;
  }

  function formatCueTimestamp(sec) {
    const msTotal = Math.max(0, Math.round((Number(sec) || 0) * 1000));
    const ms = msTotal % 1000;
    const sTotal = Math.floor(msTotal / 1000);
    const s = sTotal % 60;
    const m = Math.floor(sTotal / 60) % 60;
    const h = Math.floor(sTotal / 3600);
    const pad2 = (n) => String(n).padStart(2, '0');
    const pad3 = (n) => String(n).padStart(3, '0');
    return h > 0 ? `${pad2(h)}:${pad2(m)}:${pad2(s)}.${pad3(ms)}` : `${pad2(m)}:${pad2(s)}.${pad3(ms)}`;
  }

  function parseCueTimestamp(str) {
    const clean = String(str || '').trim().replace(',', '.');
    const parts = clean.split(':');
    if (parts.length === 3) {
      const val = Number(parts[0]) * 3600 + Number(parts[1]) * 60 + Number(parts[2]);
      return Number.isFinite(val) ? Math.max(0, val) : null;
    }
    if (parts.length === 2) {
      const val = Number(parts[0]) * 60 + Number(parts[1]);
      return Number.isFinite(val) ? Math.max(0, val) : null;
    }
    const val = Number(clean);
    return Number.isFinite(val) ? Math.max(0, val) : null;
  }

  function renderFileFooter(el, prefix, filePath) {
    el.innerHTML = '';
    if (!filePath) {
      el.textContent = `${prefix}: sin guardar`;
      return;
    }
    const link = document.createElement('span');
    link.className = 'file-link';
    link.title = `Mostrar en carpeta: ${filePath}`;
    link.textContent = `${prefix}: ${basename(filePath)}`;
    link.addEventListener('click', () => {
      if (window.api) window.api.showItemInFolder(filePath);
    });
    el.appendChild(link);
  }

  function cuesToParagraphsLocal(cues, includeTs = false) {
    if (!cues || !cues.length) return '';
    if (includeTs) {
      return cues
        .map((c) => {
          const txt = String(c.text || '').replace(/\s+/g, ' ').trim();
          return txt ? `[${formatDuration(c.start)}] ${txt}` : '';
        })
        .filter(Boolean)
        .join('\n');
    }
    const joined = cues
      .map((c) => String(c.text || '').replace(/\s+/g, ' ').trim())
      .filter(Boolean)
      .join(' ')
      .replace(/\s+/g, ' ')
      .trim();
    if (!joined) return '';
    const sentences = joined.split(/(?<=[.!?…])\s+/);
    const paras = [];
    let buf = [];
    let chars = 0;
    for (const s of sentences) {
      if (!s) continue;
      buf.push(s);
      chars += s.length;
      if (buf.length >= 4 || chars >= 420) {
        paras.push(buf.join(' '));
        buf = [];
        chars = 0;
      }
    }
    if (buf.length) paras.push(buf.join(' '));
    return paras.join('\n\n');
  }

  function updateAllCounters() {
    const tWords = countWords($('transcriptEditor').value);
    const sWords = countWords($('summaryEditor').value);
    $('transcriptStats').textContent = `${tWords} palabras`;
    $('summaryStats').textContent = `${sWords} palabras`;
    $('navSubtitlesPill').textContent = `${state.cues.length} bloques`;
    $('navFulltextPill').textContent = `${tWords} pal.`;
    $('navAiPill').textContent = `${sWords} pal.`;
    $('subtitlesSummaryFooter').textContent = `${state.cues.length} subtítulos`;
    $('aiInputStatsFooter').textContent = `Entrada disponible: ${tWords} palabras (${state.cues.length} subtítulos)`;

    const hasCues = state.cues.length > 0;
    $('btnExportSrt').disabled = !hasCues;
    $('btnExportVtt').disabled = !hasCues;

    const showModMark = !!state.subtitlesAutoModifiedAfterExport;
    const modBadge = $('subtitlesAutoModBadge');
    const navModBadge = $('navSubtitlesModBadge');
    if (modBadge) modBadge.style.display = showModMark ? 'inline-flex' : 'none';
    if (navModBadge) navModBadge.style.display = showModMark ? 'inline-flex' : 'none';

    if (showModMark) {
      $('fulltextSyncBadge').textContent = 'Sincronizado (subtítulos modificados · re-exportar)';
      $('fulltextSyncBadge').className = 'badge badge-warning';
    } else {
      $('fulltextSyncBadge').textContent = 'Sincronizado automáticamente con subtítulos';
      $('fulltextSyncBadge').className = 'badge badge-success';
    }

    $('btnUndoCues').disabled = state.undoStack.length === 0;
    $('btnRedoCues').disabled = state.redoStack.length === 0;
    if ($('btnUndoFulltext')) $('btnUndoFulltext').disabled = state.fulltextUndoStack.length === 0;
    if ($('btnRedoFulltext')) $('btnRedoFulltext').disabled = state.fulltextRedoStack.length === 0;
  }

  // --- Sincronización automática inversa: Texto Completo (Pestaña 3) -> Subtítulos (Pestaña 2) ---
  function tokenizeWords(text) {
    return String(text || '').trim().split(/\s+/).filter(Boolean);
  }

  function computeWordDiffOps(oldArr, newArr) {
    const n = oldArr.length;
    const m = newArr.length;
    if (n === 0 && m === 0) return [];
    if (n === 0) return newArr.map((_, j) => ({ type: 'insert', newIdx: j }));
    if (m === 0) return oldArr.map((_, i) => ({ type: 'delete', oldIdx: i }));

    // Guardia de rendimiento para ediciones masivas: sustituir bloque completo proporcionalmente
    if (n * m > 250000) {
      const ops = [];
      for (let i = 0; i < n; i++) ops.push({ type: 'delete', oldIdx: i });
      for (let j = 0; j < m; j++) ops.push({ type: 'insert', newIdx: j });
      return ops;
    }

    const stride = m + 1;
    const dp = new Int32Array((n + 1) * stride);
    for (let i = n - 1; i >= 0; i--) {
      const rowOff = i * stride;
      const nextOff = (i + 1) * stride;
      for (let j = m - 1; j >= 0; j--) {
        if (oldArr[i] === newArr[j]) {
          dp[rowOff + j] = dp[nextOff + j + 1] + 1;
        } else {
          const a = dp[nextOff + j];
          const b = dp[rowOff + j + 1];
          dp[rowOff + j] = a >= b ? a : b;
        }
      }
    }

    const ops = [];
    let i = 0;
    let j = 0;
    while (i < n && j < m) {
      if (oldArr[i] === newArr[j]) {
        ops.push({ type: 'equal', oldIdx: i, newIdx: j });
        i++;
        j++;
      } else if (dp[(i + 1) * stride + j] >= dp[i * stride + (j + 1)]) {
        ops.push({ type: 'delete', oldIdx: i });
        i++;
      } else {
        ops.push({ type: 'insert', newIdx: j });
        j++;
      }
    }
    while (i < n) ops.push({ type: 'delete', oldIdx: i++ });
    while (j < m) ops.push({ type: 'insert', newIdx: j++ });
    return ops;
  }

  function projectFullTextToCues(cues, newFullText) {
    if (!cues || !cues.length) return { changedCount: 0, updatedTexts: [] };
    const trimmed = String(newFullText || '').trim();
    if (!trimmed) return { changedCount: 0, updatedTexts: [] };

    // Modo 1: Líneas con marcas de tiempo [mm:ss] o [hh:mm:ss]
    const nonEmptyLines = trimmed.split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
    const tsLineRe = /^\[\d{1,2}:\d{2}(?::\d{2})?\]\s*(.*)$/;
    if (nonEmptyLines.length === cues.length && nonEmptyLines.every((l) => tsLineRe.test(l))) {
      const updatedTexts = cues.map((c) => c.text || '');
      let changedCount = 0;
      for (let i = 0; i < cues.length; i++) {
        const lineBody = nonEmptyLines[i].match(tsLineRe)[1].trim();
        const oldNorm = tokenizeWords(cues[i].text).join(' ');
        const newNorm = tokenizeWords(lineBody).join(' ');
        if (oldNorm !== newNorm) {
          updatedTexts[i] = lineBody;
          changedCount++;
        }
      }
      return { changedCount, updatedTexts };
    }

    // Modo 2: Texto corrido -> proyección word-diff preservando tiempos de cada subtítulo
    const oldWords = [];
    const wordCueMap = [];
    for (let ci = 0; ci < cues.length; ci++) {
      const ws = tokenizeWords(cues[ci].text);
      for (const w of ws) {
        oldWords.push(w);
        wordCueMap.push(ci);
      }
    }
    const newWords = tokenizeWords(trimmed);
    if (!oldWords.length || !newWords.length) return { changedCount: 0, updatedTexts: [] };

    // Recorte rápido de prefijo y sufijo idénticos
    let pref = 0;
    const minLen = Math.min(oldWords.length, newWords.length);
    while (pref < minLen && oldWords[pref] === newWords[pref]) pref++;

    let suff = 0;
    while (
      suff < (oldWords.length - pref) &&
      suff < (newWords.length - pref) &&
      oldWords[oldWords.length - 1 - suff] === newWords[newWords.length - 1 - suff]
    ) {
      suff++;
    }

    if (pref === oldWords.length && pref === newWords.length) {
      return { changedCount: 0, updatedTexts: [] };
    }

    const oldMid = oldWords.slice(pref, oldWords.length - suff);
    const newMid = newWords.slice(pref, newWords.length - suff);
    const ops = computeWordDiffOps(oldMid, newMid);

    const cueNewWords = cues.map(() => []);
    for (let k = 0; k < pref; k++) {
      cueNewWords[wordCueMap[k]].push(oldWords[k]);
    }

    // Agrupar operaciones del tramo editado en bloques contiguos equal vs change
    let p = 0;
    while (p < ops.length) {
      if (ops[p].type === 'equal') {
        const globalOld = pref + ops[p].oldIdx;
        cueNewWords[wordCueMap[globalOld]].push(oldWords[globalOld]);
        p++;
        continue;
      }
      const delOldGlobals = [];
      const insWords = [];
      while (p < ops.length && ops[p].type !== 'equal') {
        if (ops[p].type === 'delete') delOldGlobals.push(pref + ops[p].oldIdx);
        else if (ops[p].type === 'insert') insWords.push(newMid[ops[p].newIdx]);
        p++;
      }

      if (delOldGlobals.length === 0) {
        // Inserción pura: anexar al subtítulo inmediatamente anterior al punto de inserción
        const nextEqualGlobal = (p < ops.length && ops[p].type === 'equal')
          ? (pref + ops[p].oldIdx)
          : (oldWords.length - suff);
        const targetCue = nextEqualGlobal > 0 ? wordCueMap[nextEqualGlobal - 1] : 0;
        cueNewWords[targetCue].push(...insWords);
      } else {
        // Sustitución o borrado: identificar subtítulos tocados en orden
        const touched = [];
        for (const gIdx of delOldGlobals) {
          const ci = wordCueMap[gIdx];
          if (!touched.length || touched[touched.length - 1].cueIdx !== ci) {
            touched.push({ cueIdx: ci, count: 1 });
          } else {
            touched[touched.length - 1].count++;
          }
        }
        if (touched.length === 1) {
          cueNewWords[touched[0].cueIdx].push(...insWords);
        } else if (insWords.length > 0) {
          const totalDel = delOldGlobals.length;
          let assigned = 0;
          for (let t = 0; t < touched.length; t++) {
            const share = (t === touched.length - 1)
              ? (insWords.length - assigned)
              : Math.round((touched[t].count / totalDel) * insWords.length);
            const slice = insWords.slice(assigned, assigned + Math.max(0, share));
            cueNewWords[touched[t].cueIdx].push(...slice);
            assigned += slice.length;
          }
        }
      }
    }

    for (let k = oldWords.length - suff; k < oldWords.length; k++) {
      cueNewWords[wordCueMap[k]].push(oldWords[k]);
    }

    const updatedTexts = cues.map((c) => c.text || '');
    let changedCount = 0;
    for (let ci = 0; ci < cues.length; ci++) {
      const oldNorm = tokenizeWords(cues[ci].text).join(' ');
      const newNorm = cueNewWords[ci].join(' ');
      if (oldNorm !== newNorm) {
        updatedTexts[ci] = newNorm;
        changedCount++;
      }
    }
    return { changedCount, updatedTexts };
  }

  function syncSubtitlesFromFullText() {
    if (!state.cues.length) return;
    const text = $('transcriptEditor').value;
    if (!text.trim()) return;

    const { changedCount, updatedTexts } = projectFullTextToCues(state.cues, text);
    if (changedCount > 0) {
      const now = Date.now();
      if (now - state.reverseSyncUndoBurstMs > 2500) {
        pushUndoSnapshot();
        state.reverseSyncUndoBurstMs = now;
      }
      for (let i = 0; i < state.cues.length; i++) {
        state.cues[i].text = updatedTexts[i];
      }

      // Si ya se habían exportado subtítulos (.srt o .vtt), activar la marca de modificación automática
      const wereExported = !!(
        (state.session && state.session.exported_srt_path) ||
        (state.session && state.session.exported_vtt_path)
      );
      if (wereExported && !state.subtitlesAutoModifiedAfterExport) {
        state.subtitlesAutoModifiedAfterExport = true;
        toast('Subtítulos actualizados automáticamente (ya exportados: recuerda re-exportar .srt/.vtt).', 'warning', 4200);
      }

      renderSubtitleTable();
      updateAllCounters();
      schedulePersistSession();
    }
  }

  function scheduleReverseSyncFromFullText() {
    if (!state.cues.length) return;
    if (state.reverseSyncTimer) clearTimeout(state.reverseSyncTimer);
    state.reverseSyncTimer = setTimeout(() => {
      state.reverseSyncTimer = null;
      syncSubtitlesFromFullText();
    }, 350);
  }

  function flushPendingReverseSync() {
    if (state.reverseSyncTimer) {
      clearTimeout(state.reverseSyncTimer);
      state.reverseSyncTimer = null;
      syncSubtitlesFromFullText();
    }
  }

  // --- Navegación entre las 4 páginas ---
  function switchPage(pageId, persist = true) {
    flushPendingReverseSync();
    const valid = ['capture', 'subtitles', 'fulltext', 'ai'];
    if (!valid.includes(pageId)) pageId = 'capture';
    state.activePage = pageId;

    document.querySelectorAll('.page-tab').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.page === pageId);
    });
    document.querySelectorAll('.page-view').forEach((view) => {
      view.classList.toggle('active', view.id === `page-${pageId}`);
    });

    // Pausar vista previa de página 1 si vamos a subtítulos para evitar doble audio
    if (pageId === 'subtitles') {
      $('captureVideoPlayer').pause();
      $('captureAudioPlayer').pause();
      requestAnimationFrame(() => {
        resizeWaveformCanvas();
        drawWaveform();
        autoResizeAllCueTextareas();
      });
    } else {
      const syncP = getSyncMediaPlayer();
      if (syncP && !syncP.paused) syncP.pause();
    }

    if (persist) schedulePersistSession({ active_page: pageId });
    updateWorkDirChipUI();
  }

  // --- Persistencia automática ---
  function schedulePersistSession(extra = {}) {
    $('persistStatusLabel').textContent = 'Guardando...';
    $('persistStatusLabel').className = 'badge';
    if (state.persistTimer) clearTimeout(state.persistTimer);
    state.persistTimer = setTimeout(async () => {
      try {
        const payload = {
          base_name: $('baseNameInput').value.trim(),
          subtitles: state.cues,
          playback_position: Number((getCurrentCursorSec() || 0).toFixed(2)),
          active_page: state.activePage,
          subtitles_auto_modified_after_export: state.subtitlesAutoModifiedAfterExport,
          transcription_text: $('transcriptEditor').value,
          summary_text: $('summaryEditor').value,
          current_prompt_text: $('promptEditor').value,
          ...extra,
        };
        const res = await apiFetch('/state/update', {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        state.session = res.session || state.session;
        $('persistStatusLabel').textContent = 'Guardado';
        $('persistStatusLabel').className = 'badge badge-success';
      } catch {
        $('persistStatusLabel').textContent = 'Error al guardar';
        $('persistStatusLabel').className = 'badge badge-danger';
      }
    }, 450);
  }

  // --- WebSocket VU y progreso ---
  function connectWebSocket() {
    if (state.ws && (state.ws.readyState === WebSocket.OPEN || state.ws.readyState === WebSocket.CONNECTING)) return;
    try {
      const ws = new WebSocket(`${WS_BASE}/ws/vu`);
      state.ws = ws;
      ws.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data);
          if (msg.type === 'transcription_progress') {
            const pct = Math.max(0, Math.min(100, Number(msg.progress) || 0));
            $('transcribeProgressFill').style.width = `${pct.toFixed(1)}%`;
            $('transcribeProgressPct').textContent = `${Math.round(pct)}%`;
          } else {
            const masterDb = Number(msg.db ?? -60);
            $('masterVuFill').style.width = `${dbToPercent(masterDb)}%`;
            $('masterDbLabel').textContent = `${Math.round(masterDb)} dB`;
            if (msg.devices && typeof msg.devices === 'object') {
              for (const [idx, dDb] of Object.entries(msg.devices)) {
                const bar = document.querySelector(`[data-dev-vu="${idx}"]`);
                if (bar) bar.style.width = `${dbToPercent(dDb)}%`;
              }
            }
          }
        } catch {}
      };
      ws.onclose = () => {
        state.ws = null;
        if (state.wsReconnectTimer) clearTimeout(state.wsReconnectTimer);
        state.wsReconnectTimer = setTimeout(connectWebSocket, 1800);
      };
      ws.onerror = () => { try { ws.close(); } catch {} };
    } catch {}
  }

  // =========================================================================
  // PÁGINA 1: CAPTURA STREAMING / PC Y CARGA DE VÍDEO / AUDIO
  // =========================================================================
  async function loadDevices() {
    try {
      const devices = await apiFetch('/devices');
      state.devices = Array.isArray(devices) ? devices : [];
      renderDevices();
    } catch (err) {
      $('deviceList').innerHTML = `<div class="hint-text">Error cargando dispositivos: ${err.message}</div>`;
    }
  }

  function renderDevices() {
    const list = $('deviceList');
    list.innerHTML = '';
    if (!state.devices.length) {
      list.innerHTML = '<div class="hint-text">No se detectaron entradas de audio.</div>';
      return;
    }
    state.devices.forEach((dev) => {
      const item = document.createElement('div');
      item.className = `device-item${dev.active ? ' active' : ''}`;

      const top = document.createElement('div');
      top.className = 'device-top';
      const chk = document.createElement('input');
      chk.type = 'checkbox';
      chk.checked = !!dev.active;
      const name = document.createElement('span');
      name.className = 'device-name';
      name.textContent = dev.name;
      name.title = dev.name;
      const tag = document.createElement('span');
      tag.className = `device-type${dev.type === 'input' ? ' mic' : ''}`;
      tag.textContent = dev.type === 'loopback' ? 'PC' : 'Mic';
      if (dev.is_default) {
        const defTag = document.createElement('span');
        defTag.className = 'device-type default-win';
        defTag.textContent = 'Predet.';
        defTag.title = 'Dispositivo de audio predeterminado en Windows';
        top.append(chk, name, defTag, tag);
      } else {
        top.append(chk, name, tag);
      }

      const ctrlRow = document.createElement('div');
      ctrlRow.className = 'row-gap';
      const slider = document.createElement('input');
      slider.type = 'range';
      slider.min = '0';
      slider.max = '2';
      slider.step = '0.05';
      slider.value = String(dev.volume ?? 1.0);
      slider.style.flex = '1';
      const pct = document.createElement('span');
      pct.className = 'hint-text';
      pct.style.minWidth = '36px';
      pct.style.textAlign = 'right';
      pct.textContent = `${Math.round((dev.volume ?? 1.0) * 100)}%`;
      ctrlRow.append(slider, pct);

      const vuBg = document.createElement('div');
      vuBg.className = 'vu-bar-bg vu-mini';
      const vuFill = document.createElement('div');
      vuFill.className = 'vu-bar-fill';
      vuFill.setAttribute('data-dev-vu', String(dev.index));
      vuBg.appendChild(vuFill);

      const pushUpdate = async () => {
        dev.active = chk.checked;
        dev.volume = parseFloat(slider.value);
        pct.textContent = `${Math.round(dev.volume * 100)}%`;
        item.classList.toggle('active', dev.active);
        try {
          await apiFetch('/mixer/update', {
            method: 'POST',
            body: JSON.stringify({ index: dev.index, active: dev.active, volume: dev.volume }),
          });
        } catch (err) {
          toast(`Error actualizando dispositivo: ${err.message}`, 'error');
        }
      };

      chk.addEventListener('change', pushUpdate);
      slider.addEventListener('input', () => { pct.textContent = `${Math.round(parseFloat(slider.value) * 100)}%`; });
      slider.addEventListener('change', pushUpdate);

      item.append(top, ctrlRow, vuBg);
      list.appendChild(item);
    });
  }

  function setRecordingUI(active) {
    state.isRecording = active;
    $('btnRecordToggle').classList.toggle('recording', active);
    $('recBtnLabel').textContent = active ? 'Detener y Guardar MP3' : 'Grabar Streaming / PC';
    if (active) {
      state.recStartMs = Date.now();
      if (state.recTimerId) clearInterval(state.recTimerId);
      state.recTimerId = setInterval(() => {
        $('recTimer').textContent = formatDuration((Date.now() - state.recStartMs) / 1000);
      }, 250);
    } else {
      if (state.recTimerId) { clearInterval(state.recTimerId); state.recTimerId = null; }
      $('recTimer').textContent = '00:00';
    }
  }

  async function toggleRecording() {
    if (!state.isRecording) {
      if (!state.devices.some((d) => d.active)) {
        toast('Activa al menos una entrada del PC (ej. [Sistema] Loopback o micrófono) antes de grabar.', 'warning', 4500);
        return;
      }
      try {
        const res = await apiFetch('/recording/start', {
          method: 'POST',
          body: JSON.stringify({
            devices: state.devices.map((d) => ({ index: d.index, active: !!d.active, volume: Number(d.volume ?? 1) })),
            buffer_enabled: $('preRecCheck').checked,
            buffer_seconds: parseInt($('preRecSeconds').value, 10) || 15,
            work_dir: state.config.work_dir || '',
            base_name: $('baseNameInput').value.trim() || null,
          }),
        });
        setRecordingUI(true);
        toast(`Grabando hacia ${basename(res.file)}...`, 'info');
      } catch (err) {
        toast(`No se pudo iniciar la grabación: ${err.message}`, 'error');
      }
    } else {
      try {
        $('btnRecordToggle').disabled = true;
        $('recBtnLabel').textContent = 'Convirtiendo a MP3...';
        const res = await apiFetch('/recording/stop', { method: 'POST' });
        setRecordingUI(false);
        if (res.file) {
          toast(`Audio guardado en MP3: ${basename(res.file)}`, 'success');
          if (!$('baseNameInput').value.trim() && res.base_name) $('baseNameInput').value = res.base_name;
          renderFileFooter($('lastMp3Footer'), 'MP3', res.file);
          await loadMediaFile(res.file, true);
        }
      } catch (err) {
        setRecordingUI(false);
        toast(`Error al detener grabación: ${err.message}`, 'error');
      } finally {
        $('btnRecordToggle').disabled = false;
      }
    }
  }

  function getSelectedTrackIndex() {
    if (state.activeMedia && state.activeMedia.tracks && state.activeMedia.tracks.length > 1) {
      const val = parseInt($('trackSelect').value, 10);
      return Number.isNaN(val) ? 0 : val;
    }
    return null;
  }

  function getSyncMediaPlayer() {
    if (state.activeMedia && state.activeMedia.has_video) return $('syncVideoEl');
    return $('syncAudioEl');
  }

  async function loadMediaFile(filePath, silent = false, restoreTime = 0) {
    if (!filePath) return;
    try {
      $('mediaFileName').textContent = `Analizando ${basename(filePath)}...`;
      const info = await apiFetch('/media/probe', {
        method: 'POST',
        body: JSON.stringify({ file_path: filePath }),
      });

      state.activeMedia = info;
      state.session.source_dir = dirname(info.file_path) || state.session.source_dir || '';
      $('mediaFileName').textContent = info.file_path;
      $('mediaDurationBadge').textContent = formatDuration(info.duration);
      $('navCapturePill').textContent = formatDuration(info.duration);
      $('btnTranscribe').disabled = false;
      $('btnExportMp3').disabled = false;
      $('btnExportMp3As').disabled = false;

      if (!silent || !$('baseNameInput').value.trim()) {
        $('baseNameInput').value = info.filename.replace(/\.[^/.]+$/, '');
      }
      updateWorkDirChipUI();

      // Pistas multipista
      const trackWrap = $('trackSelectWrap');
      const trackSel = $('trackSelect');
      trackSel.innerHTML = '';
      if (info.tracks && info.tracks.length > 1) {
        info.tracks.forEach((tr) => {
          const opt = document.createElement('option');
          opt.value = String(tr.index);
          opt.textContent = tr.label;
          trackSel.appendChild(opt);
        });
        trackWrap.style.display = 'block';
      } else {
        trackWrap.style.display = 'none';
      }

      // Reproductor vista previa (Página 1) y reproductor sincronizado (Página 2)
      const mediaUrl = `${API_BASE}/media/file?path=${encodeURIComponent(info.file_path)}`;
      const capWrap = $('capturePreviewWrap');
      const capV = $('captureVideoPlayer');
      const capA = $('captureAudioPlayer');
      const syncV = $('syncVideoEl');
      const syncA = $('syncAudioEl');

      [capV, capA, syncV, syncA].forEach((el) => { el.pause(); el.removeAttribute('src'); });
      capWrap.classList.add('visible');

      if (info.has_video) {
        capA.style.display = 'none';
        capV.style.display = 'block';
        capV.src = mediaUrl;

        syncV.src = mediaUrl;
        $('btnToggleMiniVideo').style.display = 'inline-flex';
      } else {
        capV.style.display = 'none';
        capA.style.display = 'block';
        capA.src = mediaUrl;

        syncA.src = mediaUrl;
        $('btnToggleMiniVideo').style.display = 'none';
        $('miniVideoWrap').classList.remove('visible');
      }

      const activePlayer = getSyncMediaPlayer();
      activePlayer.playbackRate = parseFloat($('playbackRateSelect').value) || 1.0;
      state.cursorSec = Math.max(0, Number(restoreTime) || 0);
      if (restoreTime > 0) {
        activePlayer.addEventListener('loadedmetadata', () => {
          const target = Math.min(restoreTime, activePlayer.duration || restoreTime);
          state.cursorSec = target;
          try { activePlayer.currentTime = target; } catch {}
          updateTimeReadout();
          syncActiveCueToTime(target, { scrollTable: false, nearestOnGap: true });
          drawWaveform();
        }, { once: true });
      }

      await loadWaveform(info.file_path, getSelectedTrackIndex());

      await apiFetch('/state/update', {
        method: 'POST',
        body: JSON.stringify({
          media_path: info.file_path,
          base_name: $('baseNameInput').value.trim(),
          track_index: getSelectedTrackIndex(),
          clear_track_index: getSelectedTrackIndex() === null,
        }),
      });

      if (!silent) toast(`Cargado: ${info.filename}`, 'success');
    } catch (err) {
      $('mediaFileName').textContent = 'No se pudo cargar el archivo.';
      if (!silent) toast(`Error cargando multimedia: ${err.message}`, 'error');
    }
  }

  // =========================================================================
  // PÁGINA 2: ONDA INTERACTIVA + EDITOR DE SUBTÍTULOS SINCRONIZADO
  // =========================================================================
  async function loadWaveform(filePath, trackIndex = null) {
    $('waveformOverlayMsg').style.display = 'flex';
    $('waveformOverlayMsg').textContent = 'Generando forma de onda del audio...';
    state.wavePeaks = [];
    state.waveDuration = state.activeMedia ? state.activeMedia.duration || 0 : 0;
    state.viewStart = 0;
    state.viewEnd = 1;
    updateZoomButtonsUI(1);
    try {
      const wf = await apiFetch('/media/waveform', {
        method: 'POST',
        body: JSON.stringify({ file_path: filePath, track_index: trackIndex, bins: 2400 }),
      });
      state.wavePeaks = wf.peaks || [];
      state.waveDuration = wf.duration || state.waveDuration;
      $('waveformOverlayMsg').style.display = 'none';
      resizeWaveformCanvas();
      drawWaveform();
      updateTimeReadout();
    } catch {
      $('waveformOverlayMsg').textContent = 'No se pudo mostrar la onda (el audio sigue siendo reproducible).';
    }
  }

  function resizeWaveformCanvas() {
    const wrap = $('waveformWrap');
    const canvas = $('waveformCanvas');
    if (!wrap || !canvas) return;
    const rect = wrap.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
  }

  function getCSSVar(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function getCurrentCursorSec() {
    const player = getSyncMediaPlayer();
    if (player && !player.paused && !state.isScrubbingWave) {
      return Number(player.currentTime) || 0;
    }
    return Number(state.cursorSec) || 0;
  }

  function drawWaveform() {
    const canvas = $('waveformCanvas');
    if (!canvas || canvas.width === 0 || canvas.height === 0) return;
    const ctx = canvas.getContext('2d');
    const dpr = window.devicePixelRatio || 1;
    const W = canvas.width / dpr;
    const H = canvas.height / dpr;
    ctx.save();
    ctx.scale(dpr, dpr);

    // Fondo
    ctx.fillStyle = getCSSVar('--wave-bg') || '#0c0e14';
    ctx.fillRect(0, 0, W, H);

    const dur = Math.max(0.01, state.waveDuration || (getSyncMediaPlayer().duration || 0));
    const tStart = state.viewStart * dur;
    const tEnd = state.viewEnd * dur;
    const span = Math.max(0.01, tEnd - tStart);

    const rulerH = 18;
    const waveTop = rulerH;
    const waveH = H - rulerH;
    const midY = waveTop + waveH / 2;

    // Resaltar rango temporal del subtítulo activo/seleccionado
    const highlightIdx = state.activePlaybackCueIdx >= 0 ? state.activePlaybackCueIdx : state.selectedCueIdx;
    if (highlightIdx >= 0 && highlightIdx < state.cues.length) {
      const cue = state.cues[highlightIdx];
      const x1 = ((cue.start - tStart) / span) * W;
      const x2 = ((cue.end - tStart) / span) * W;
      if (x2 >= 0 && x1 <= W) {
        ctx.fillStyle = getCSSVar('--wave-cue-region') || 'rgba(91,140,255,0.2)';
        ctx.fillRect(Math.max(0, x1), waveTop, Math.min(W, x2) - Math.max(0, x1), waveH);
      }
    }

    // Regla de tiempo superior + líneas guía
    const steps = [0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600];
    let step = steps[steps.length - 1];
    for (const s of steps) {
      if (span / s <= 12) { step = s; break; }
    }
    ctx.strokeStyle = getCSSVar('--wave-grid') || 'rgba(255,255,255,0.08)';
    ctx.fillStyle = getCSSVar('--text-muted') || '#98a2b8';
    ctx.font = '10px "Cascadia Code", Consolas, monospace';
    ctx.lineWidth = 1;

    const firstTick = Math.ceil(tStart / step) * step;
    for (let t = firstTick; t <= tEnd; t += step) {
      const x = ((t - tStart) / span) * W;
      ctx.beginPath();
      ctx.moveTo(x, rulerH);
      ctx.lineTo(x, H);
      ctx.stroke();
      ctx.fillText(formatDuration(t), x + 3, 12);
    }

    // Línea central
    ctx.beginPath();
    ctx.moveTo(0, midY);
    ctx.lineTo(W, midY);
    ctx.stroke();

    // Dibujar barras de envolvente
    const peaks = state.wavePeaks;
    const curTime = getCurrentCursorSec();
    const barColor = getCSSVar('--wave-bar') || '#5b8cff';
    const barActive = getCSSVar('--wave-bar-active') || '#a78bfa';

    if (peaks && peaks.length > 0) {
      const totalBins = peaks.length;
      const startBin = Math.max(0, Math.floor(state.viewStart * totalBins));
      const endBin = Math.min(totalBins, Math.ceil(state.viewEnd * totalBins));
      const visBins = Math.max(1, endBin - startBin);
      const pxPerBin = W / visBins;
      const maxAmp = (waveH / 2) - 4;

      if (pxPerBin >= 1.5) {
        for (let b = startBin; b < endBin; b++) {
          const amp = peaks[b] * maxAmp;
          const x = (b - startBin) * pxPerBin;
          const binTime = (b / totalBins) * dur;
          ctx.fillStyle = binTime <= curTime ? barActive : barColor;
          ctx.fillRect(x, midY - amp, Math.max(1, pxPerBin - 0.5), Math.max(1.5, amp * 2));
        }
      } else {
        for (let x = 0; x < W; x++) {
          const b0 = startBin + Math.floor((x / W) * visBins);
          const b1 = Math.min(endBin, Math.max(b0 + 1, startBin + Math.floor(((x + 1) / W) * visBins)));
          let maxP = 0;
          for (let b = b0; b < b1; b++) {
            if (peaks[b] > maxP) maxP = peaks[b];
          }
          const amp = maxP * maxAmp;
          const pxTime = tStart + (x / W) * span;
          ctx.fillStyle = pxTime <= curTime ? barActive : barColor;
          ctx.fillRect(x, midY - amp, 1, Math.max(1.5, amp * 2));
        }
      }
    }

    // Aguja roja del cursor (Playhead)
    const playX = ((curTime - tStart) / span) * W;
    if (playX >= -2 && playX <= W + 2) {
      ctx.strokeStyle = '#ef4444';
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(playX, 0);
      ctx.lineTo(playX, H);
      ctx.stroke();

      ctx.fillStyle = '#ef4444';
      ctx.beginPath();
      ctx.moveTo(playX - 5, 0);
      ctx.lineTo(playX + 5, 0);
      ctx.lineTo(playX, 8);
      ctx.closePath();
      ctx.fill();
    }

    ctx.restore();
  }

  function updateZoomButtonsUI(spanFraction) {
    document.querySelectorAll('.zoom-btn').forEach((btn) => {
      const z = parseFloat(btn.dataset.zoom);
      btn.classList.toggle('btn-active', Math.abs(z - spanFraction) < 0.02);
    });
  }

  function setWaveZoom(spanFraction, centerFrac = null) {
    const span = Math.max(0.015, Math.min(1, spanFraction));
    const player = getSyncMediaPlayer();
    const dur = Math.max(0.01, state.waveDuration || (player && player.duration) || 1);
    const curFrac = centerFrac !== null ? centerFrac : Math.max(0, Math.min(1, getCurrentCursorSec() / dur));
    let ns = curFrac - span / 2;
    let ne = curFrac + span / 2;
    if (ns < 0) { ne -= ns; ns = 0; }
    if (ne > 1) { ns -= (ne - 1); ne = 1; }
    state.viewStart = Math.max(0, ns);
    state.viewEnd = Math.min(1, ne);
    updateZoomButtonsUI(span);
    drawWaveform();
  }

  function seekToSeconds(sec, opts = {}) {
    // Retrocompatibilidad por si se pasa booleano como 2º argumento
    const options = typeof opts === 'boolean' ? { autoCenterWave: opts } : (opts || {});
    const {
      autoCenterWave = false,
      scrollTable = true,
      instantScroll = false,
      nearestOnGap = true,
      preserveCueIdx = null,
    } = options;

    const player = getSyncMediaPlayer();
    const dur = Math.max(0.01, state.waveDuration || (player && player.duration) || (state.cues.length ? state.cues[state.cues.length - 1].end : 0));
    const clamped = Math.max(0, Math.min(dur, Number(sec) || 0));
    state.cursorSec = clamped;
    state.lastExplicitSeekMs = Date.now();

    if (player && state.activeMedia) {
      try {
        if (Math.abs((player.currentTime || 0) - clamped) > 0.01) {
          player.currentTime = clamped;
        }
      } catch {}
    }

    // Si estamos con zoom y el cursor queda fuera de la ventana visible, centrar vista en la aguja
    const frac = clamped / dur;
    const span = state.viewEnd - state.viewStart;
    if (span < 0.999 && (autoCenterWave || frac < state.viewStart || frac > state.viewEnd)) {
      setWaveZoom(span, frac);
    }

    updateTimeReadout();
    if (preserveCueIdx !== null && preserveCueIdx >= 0 && preserveCueIdx < state.cues.length) {
      state.selectedCueIdx = preserveCueIdx;
      setHighlightedCueRow(preserveCueIdx, { scroll: scrollTable, instant: instantScroll });
    } else {
      syncActiveCueToTime(clamped, { scrollTable, instantScroll, nearestOnGap });
    }
    drawWaveform();
  }

  function togglePlayPause() {
    const player = getSyncMediaPlayer();
    if (!player || !state.activeMedia) {
      toast('Primero carga o graba un audio en la pestaña 1.', 'warning');
      return;
    }
    if (player.paused) {
      // Salir del modo edición de cualquier celda de subtítulo para que el seguimiento automático avance al siguiente
      if (document.activeElement && document.activeElement.closest && document.activeElement.closest('#subtitleTableWrap')) {
        document.activeElement.blur();
      }
      player.playbackRate = parseFloat($('playbackRateSelect').value) || 1.0;
      if (Math.abs((player.currentTime || 0) - state.cursorSec) > 0.08) {
        try { player.currentTime = state.cursorSec; } catch {}
      }
      player.play().catch((err) => toast(`No se pudo reproducir: ${err.message}`, 'error'));
    } else {
      state.cursorSec = Number(player.currentTime) || state.cursorSec;
      player.pause();
    }
  }

  function updatePlayButtonUI() {
    const player = getSyncMediaPlayer();
    const playing = player && !player.paused;
    $('btnPlayPause').textContent = playing ? '⏸ Pausa (ESC)' : '▶ Play (ESC)';
  }

  function updateTimeReadout() {
    const player = getSyncMediaPlayer();
    const cur = getCurrentCursorSec();
    const dur = state.waveDuration || (player && player.duration) || 0;
    $('timeReadout').textContent = `${formatTimeShort(cur)} / ${formatTimeShort(dur)}`;
  }

  function startPlaybackAnimationLoop() {
    if (state.rafId) return;
    const tick = () => {
      const player = getSyncMediaPlayer();
      if (!player || player.paused) {
        state.rafId = null;
        drawWaveform();
        updateTimeReadout();
        return;
      }
      const cur = player.currentTime || 0;
      if (!state.isScrubbingWave) {
        state.cursorSec = cur;
      }
      const dur = Math.max(0.01, state.waveDuration || player.duration || 1);
      const frac = cur / dur;
      const span = state.viewEnd - state.viewStart;
      // Auto-pan suave si la aguja llega al 90% del borde derecho en modo zoom
      if (span < 0.999 && frac > state.viewStart + span * 0.9) {
        let ns = frac - span * 0.15;
        let ne = ns + span;
        if (ne > 1) { ne = 1; ns = Math.max(0, 1 - span); }
        state.viewStart = ns;
        state.viewEnd = ne;
      }
      updateTimeReadout();
      syncActiveCueToTime(cur, { scrollTable: false, nearestOnGap: false, fromPlayback: true });
      drawWaveform();
      state.rafId = requestAnimationFrame(tick);
    };
    state.rafId = requestAnimationFrame(tick);
  }

  // --- Gestión de Subtítulos (Undo/Redo, Render, Sync, Edición) ---
  function pushUndoSnapshot() {
    state.undoStack.push(JSON.parse(JSON.stringify(state.cues)));
    if (state.undoStack.length > 50) state.undoStack.shift();
    state.redoStack = [];
    updateAllCounters();
  }

  function undoCues() {
    if (!state.undoStack.length) return;
    state.redoStack.push(JSON.parse(JSON.stringify(state.cues)));
    state.cues = state.undoStack.pop();
    renderSubtitleTable();
    syncFullTextFromCuesIfAllowed();
    schedulePersistSession();
    updateAllCounters();
    toast('Cambio deshecho.', 'info', 1800);
  }

  function redoCues() {
    if (!state.redoStack.length) return;
    state.undoStack.push(JSON.parse(JSON.stringify(state.cues)));
    state.cues = state.redoStack.pop();
    renderSubtitleTable();
    syncFullTextFromCuesIfAllowed();
    schedulePersistSession();
    updateAllCounters();
    toast('Cambio rehecho.', 'info', 1800);
  }

  function syncFullTextFromCuesIfAllowed() {
    const includeTs = $('includeTimestampsCheck').checked;
    const text = cuesToParagraphsLocal(state.cues, includeTs);
    $('transcriptEditor').value = text;
    state.fulltextLastCommittedText = text;
    state.fulltextUndoBurstMs = 0;
    if ($('findBarFulltext') && $('findBarFulltext').classList.contains('open')) {
      runFindInFulltext({ keepCursor: true, focusEditor: false });
    }
    updateAllCounters();
  }

  // --- Gestión de Texto Completo (Pestaña 3: Undo/Redo y Buscar/Sustituir) ---
  function pushFulltextUndoSnapshot(force = false) {
    const ta = $('transcriptEditor');
    if (!ta) return;
    const prevText = state.fulltextLastCommittedText;
    const now = Date.now();
    if (!force && (now - state.fulltextUndoBurstMs) <= 900 && state.fulltextUndoStack.length > 0) {
      return;
    }
    const last = state.fulltextUndoStack[state.fulltextUndoStack.length - 1];
    if (!last || last.text !== prevText) {
      state.fulltextUndoStack.push({
        text: prevText,
        selectionStart: ta.selectionStart || 0,
        selectionEnd: ta.selectionEnd || 0,
      });
      if (state.fulltextUndoStack.length > 50) state.fulltextUndoStack.shift();
      state.fulltextRedoStack = [];
    }
  }

  function applyFulltextValue(newText, { selStart = null, selEnd = null, syncNow = true } = {}) {
    const ta = $('transcriptEditor');
    if (!ta) return;
    ta.value = newText;
    state.fulltextLastCommittedText = newText;
    state.fulltextUndoBurstMs = 0;
    if (selStart !== null && selEnd !== null) {
      const clampedStart = Math.max(0, Math.min(newText.length, selStart));
      const clampedEnd = Math.max(clampedStart, Math.min(newText.length, selEnd));
      try { ta.setSelectionRange(clampedStart, clampedEnd); } catch {}
    }
    if (state.cues.length > 0) {
      if (syncNow) {
        if (state.reverseSyncTimer) {
          clearTimeout(state.reverseSyncTimer);
          state.reverseSyncTimer = null;
        }
        syncSubtitlesFromFullText();
      } else {
        scheduleReverseSyncFromFullText();
      }
    }
    if ($('findBarFulltext') && $('findBarFulltext').classList.contains('open')) {
      runFindInFulltext({ keepCursor: true, focusEditor: false });
    }
    updateAllCounters();
    schedulePersistSession();
  }

  function undoFulltext() {
    if (!state.fulltextUndoStack.length) return;
    const ta = $('transcriptEditor');
    state.fulltextRedoStack.push({
      text: ta.value,
      selectionStart: ta.selectionStart || 0,
      selectionEnd: ta.selectionEnd || 0,
    });
    const snap = state.fulltextUndoStack.pop();
    applyFulltextValue(snap.text, {
      selStart: snap.selectionStart,
      selEnd: snap.selectionEnd,
      syncNow: true,
    });
    toast('Cambio deshecho.', 'info', 1800);
  }

  function redoFulltext() {
    if (!state.fulltextRedoStack.length) return;
    const ta = $('transcriptEditor');
    state.fulltextUndoStack.push({
      text: ta.value,
      selectionStart: ta.selectionStart || 0,
      selectionEnd: ta.selectionEnd || 0,
    });
    const snap = state.fulltextRedoStack.pop();
    applyFulltextValue(snap.text, {
      selStart: snap.selectionStart,
      selEnd: snap.selectionEnd,
      syncNow: true,
    });
    toast('Cambio rehecho.', 'info', 1800);
  }

  function scrollTextareaToRange(ta, start, end, focusEditor = false) {
    if (!ta) return;
    const prevActive = document.activeElement;
    // Medir altura real del texto previo mediante un espejo ligero para centrar la coincidencia
    try {
      const style = window.getComputedStyle(ta);
      const mirror = document.createElement('div');
      mirror.style.position = 'fixed';
      mirror.style.visibility = 'hidden';
      mirror.style.pointerEvents = 'none';
      mirror.style.top = '-9999px';
      mirror.style.left = '-9999px';
      mirror.style.whiteSpace = 'pre-wrap';
      mirror.style.wordWrap = 'break-word';
      mirror.style.overflowWrap = 'break-word';
      mirror.style.boxSizing = style.boxSizing;
      mirror.style.width = `${ta.clientWidth}px`;
      mirror.style.padding = style.padding;
      mirror.style.fontFamily = style.fontFamily;
      mirror.style.fontSize = style.fontSize;
      mirror.style.fontWeight = style.fontWeight;
      mirror.style.lineHeight = style.lineHeight;
      mirror.style.letterSpacing = style.letterSpacing;
      mirror.textContent = ta.value.slice(0, start);
      const marker = document.createElement('span');
      marker.textContent = ta.value.slice(start, end) || '\u200b';
      mirror.appendChild(marker);
      document.body.appendChild(mirror);
      const targetTop = Math.max(0, marker.offsetTop - Math.max(40, ta.clientHeight * 0.35));
      mirror.remove();
      ta.scrollTop = targetTop;
    } catch {}

    if (focusEditor) {
      ta.focus({ preventScroll: true });
      ta.setSelectionRange(start, end);
    } else {
      try { ta.setSelectionRange(start, end); } catch {}
      if (prevActive && prevActive !== ta && typeof prevActive.focus === 'function') {
        prevActive.focus({ preventScroll: true });
      }
    }
  }

  function updateFulltextFindUI() {
    const total = state.fulltextFindMatches.length;
    const pos = total > 0 && state.fulltextFindCursor >= 0 ? state.fulltextFindCursor + 1 : 0;
    $('findCountLabelFulltext').textContent = `${pos} / ${total}`;
  }

  function highlightCurrentFulltextMatch(focusEditor = false) {
    if (!state.fulltextFindMatches.length || state.fulltextFindCursor < 0) return;
    const m = state.fulltextFindMatches[state.fulltextFindCursor];
    if (!m) return;
    scrollTextareaToRange($('transcriptEditor'), m.start, m.end, focusEditor);
  }

  function runFindInFulltext({ keepCursor = false, startFromPos = null, focusEditor = false } = {}) {
    const query = $('findInputFulltext').value;
    const text = $('transcriptEditor').value || '';
    state.fulltextFindMatches = [];
    if (query) {
      const hay = text.toLowerCase();
      const needle = query.toLowerCase();
      let idx = 0;
      while ((idx = hay.indexOf(needle, idx)) !== -1) {
        state.fulltextFindMatches.push({ start: idx, end: idx + needle.length });
        idx += needle.length;
      }
    }
    if (!state.fulltextFindMatches.length) {
      state.fulltextFindCursor = -1;
    } else if (startFromPos !== null) {
      const found = state.fulltextFindMatches.findIndex((m) => m.start >= startFromPos);
      state.fulltextFindCursor = found >= 0 ? found : 0;
    } else if (keepCursor && state.fulltextFindCursor >= 0) {
      state.fulltextFindCursor = Math.min(state.fulltextFindCursor, state.fulltextFindMatches.length - 1);
    } else {
      state.fulltextFindCursor = 0;
    }
    updateFulltextFindUI();
    if (state.fulltextFindCursor >= 0) {
      highlightCurrentFulltextMatch(focusEditor);
    }
  }

  function stepFulltextFindMatch(delta, focusEditor = false) {
    if (!state.fulltextFindMatches.length) {
      runFindInFulltext({ focusEditor });
      return;
    }
    state.fulltextFindCursor = (state.fulltextFindCursor + delta + state.fulltextFindMatches.length) % state.fulltextFindMatches.length;
    updateFulltextFindUI();
    highlightCurrentFulltextMatch(focusEditor);
  }

  function replaceCurrentFulltextMatch() {
    const query = $('findInputFulltext').value;
    const repl = $('replaceInputFulltext').value;
    if (!query || !state.fulltextFindMatches.length || state.fulltextFindCursor < 0) return;
    const m = state.fulltextFindMatches[state.fulltextFindCursor];
    const ta = $('transcriptEditor');
    if (!m || !ta) return;

    state.fulltextLastCommittedText = ta.value;
    pushFulltextUndoSnapshot(true);

    const before = ta.value.slice(0, m.start);
    const after = ta.value.slice(m.end);
    const updated = before + repl + after;
    const nextSearchPos = m.start + repl.length;

    applyFulltextValue(updated, { selStart: m.start, selEnd: nextSearchPos, syncNow: true });
    runFindInFulltext({ startFromPos: nextSearchPos, focusEditor: true });
  }

  function replaceAllFulltextMatches() {
    const query = $('findInputFulltext').value;
    const repl = $('replaceInputFulltext').value;
    if (!query || !state.fulltextFindMatches.length) return;
    const ta = $('transcriptEditor');
    if (!ta) return;

    const count = state.fulltextFindMatches.length;
    state.fulltextLastCommittedText = ta.value;
    pushFulltextUndoSnapshot(true);

    const esc = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const re = new RegExp(esc, 'gi');
    const updated = ta.value.replace(re, () => repl);

    applyFulltextValue(updated, { syncNow: true });
    runFindInFulltext({ focusEditor: false });
    toast(`Se sustituyeron ${count} coincidencias.`, 'success');
  }

  function autoResizeTextarea(ta) {
    if (!ta) return;
    ta.style.height = 'auto';
    ta.style.height = `${Math.max(30, ta.scrollHeight)}px`;
  }

  function autoResizeAllCueTextareas() {
    document.querySelectorAll('.cue-text-input').forEach(autoResizeTextarea);
  }

  function scrollCueRowIntoView(row, instant = false) {
    const wrap = $('subtitleTableWrap');
    if (!wrap || !row) return;
    const wrapRect = wrap.getBoundingClientRect();
    const rowRect = row.getBoundingClientRect();
    if (wrapRect.height <= 0) return;
    const thead = wrap.querySelector('thead');
    const headH = thead ? thead.getBoundingClientRect().height : 0;
    const visibleH = Math.max(40, wrapRect.height - headH);
    const rowOffsetFromWrapTop = (rowRect.top - wrapRect.top) + wrap.scrollTop;
    const targetTop = Math.max(0, rowOffsetFromWrapTop - headH - (visibleH - rowRect.height) / 2);
    if (instant) {
      wrap.scrollTop = targetTop;
    } else {
      wrap.scrollTo({ top: targetTop, behavior: 'smooth' });
    }
  }

  function setHighlightedCueRow(idx, { scroll = false, instant = false } = {}) {
    document.querySelectorAll('#subtitleTbody tr.cue-active').forEach((r) => {
      if (Number(r.dataset.cueIdx) !== idx) r.classList.remove('cue-active');
    });
    state.activePlaybackCueIdx = idx;
    if (idx >= 0) {
      const row = document.querySelector(`#subtitleTbody tr[data-cue-idx="${idx}"]`);
      if (row) {
        row.classList.add('cue-active');
        if (scroll) {
          scrollCueRowIntoView(row, instant);
        }
      }
    }
  }

  function findCueIndexForTime(sec, nearestOnGap = false) {
    if (!state.cues.length) return -1;
    // 1. Coincidencia directa dentro del rango [start, end]
    for (let i = 0; i < state.cues.length; i++) {
      const c = state.cues[i];
      if (sec >= c.start - 0.04 && sec <= c.end + 0.04) return i;
    }
    if (!nearestOnGap) return -1;

    // 2. Si el cursor cae en un silencio entre subtítulos, localizar el subtítulo más cercano
    if (sec < state.cues[0].start) return 0;
    const lastIdx = state.cues.length - 1;
    if (sec > state.cues[lastIdx].end) return lastIdx;

    let bestIdx = 0;
    let bestDist = Infinity;
    for (let i = 0; i < state.cues.length; i++) {
      const c = state.cues[i];
      const dist = sec < c.start ? (c.start - sec) : (sec - c.end);
      if (dist < bestDist) {
        bestDist = dist;
        bestIdx = i;
      }
    }
    return bestIdx;
  }

  function syncActiveCueToTime(sec, opts = {}) {
    const options = typeof opts === 'boolean' ? { scrollTable: opts } : (opts || {});
    const {
      scrollTable = false,
      instantScroll = false,
      nearestOnGap = false,
      fromPlayback = false,
    } = options;

    const idx = findCueIndexForTime(sec, nearestOnGap);
    if (idx === state.activePlaybackCueIdx && !scrollTable) return;

    let shouldScroll = scrollTable;
    if (fromPlayback && idx >= 0 && $('autoScrollCheck').checked) {
      const userTypingElsewhere =
        document.activeElement &&
        document.activeElement.classList &&
        document.activeElement.classList.contains('cue-text-input') &&
        Number(document.activeElement.dataset.cueIdx) !== idx;
      shouldScroll = !userTypingElsewhere;
    }

    if (idx >= 0) {
      if (!fromPlayback) state.selectedCueIdx = idx;
      setHighlightedCueRow(idx, { scroll: shouldScroll, instant: instantScroll });
    } else if (!nearestOnGap) {
      setHighlightedCueRow(-1, { scroll: false });
    }
  }

  function selectCueAndMoveWave(idx, { scrollTable = false, instantScroll = false, autoPlay = false, pauseIfPlaying = false } = {}) {
    if (idx < 0 || idx >= state.cues.length) return;
    const p = getSyncMediaPlayer();
    if (pauseIfPlaying && p && !p.paused) {
      p.pause();
    }
    const cue = state.cues[idx];
    state.selectedCueIdx = idx;
    seekToSeconds(cue.start, {
      scrollTable,
      instantScroll,
      preserveCueIdx: idx,
    });
    if (autoPlay && p && p.paused) {
      togglePlayPause();
    }
  }

  function renderSubtitleTable() {
    const tbody = $('subtitleTbody');
    tbody.innerHTML = '';

    if (!state.cues.length) {
      $('emptySubtitlesMsg').style.display = 'flex';
      updateAllCounters();
      return;
    }
    $('emptySubtitlesMsg').style.display = 'none';

    const matchSet = new Set(state.findMatches);
    const frag = document.createDocumentFragment();

    state.cues.forEach((cue, idx) => {
      const tr = document.createElement('tr');
      tr.dataset.cueIdx = String(idx);
      if (idx === state.activePlaybackCueIdx) tr.classList.add('cue-active');
      if (matchSet.has(idx)) tr.classList.add('cue-match');

      // #
      const tdIdx = document.createElement('td');
      tdIdx.className = 'col-idx';
      tdIdx.textContent = String(idx + 1);
      tdIdx.title = 'Clic para posicionar el audio aquí';
      tdIdx.addEventListener('click', () => {
        selectCueAndMoveWave(idx, { scrollTable: false });
      });

      // Inicio
      const tdStart = document.createElement('td');
      tdStart.className = 'col-time';
      const inStart = document.createElement('input');
      inStart.className = 'cue-time-input';
      inStart.value = formatCueTimestamp(cue.start);
      inStart.addEventListener('focus', () => {
        selectCueAndMoveWave(idx, { scrollTable: false, pauseIfPlaying: true });
      });
      inStart.addEventListener('change', () => {
        const parsed = parseCueTimestamp(inStart.value);
        if (parsed === null) {
          inStart.value = formatCueTimestamp(cue.start);
          return;
        }
        pushUndoSnapshot();
        cue.start = Math.round(parsed * 1000) / 1000;
        if (cue.end <= cue.start) cue.end = Math.round((cue.start + 0.5) * 1000) / 1000;
        renderSubtitleTable();
        drawWaveform();
        schedulePersistSession();
      });
      tdStart.appendChild(inStart);

      // Fin
      const tdEnd = document.createElement('td');
      tdEnd.className = 'col-time';
      const inEnd = document.createElement('input');
      inEnd.className = 'cue-time-input';
      inEnd.value = formatCueTimestamp(cue.end);
      inEnd.addEventListener('focus', () => {
        selectCueAndMoveWave(idx, { scrollTable: false, pauseIfPlaying: true });
      });
      inEnd.addEventListener('change', () => {
        const parsed = parseCueTimestamp(inEnd.value);
        if (parsed === null) {
          inEnd.value = formatCueTimestamp(cue.end);
          return;
        }
        pushUndoSnapshot();
        cue.end = Math.max(cue.start + 0.1, Math.round(parsed * 1000) / 1000);
        renderSubtitleTable();
        drawWaveform();
        schedulePersistSession();
      });
      tdEnd.appendChild(inEnd);

      // Duración
      const tdDur = document.createElement('td');
      tdDur.className = 'col-dur';
      tdDur.textContent = `${Math.max(0, (cue.end - cue.start)).toFixed(1)}s`;

      // Texto editable
      const tdText = document.createElement('td');
      const ta = document.createElement('textarea');
      ta.className = 'cue-text-input';
      ta.rows = 1;
      ta.dataset.cueIdx = String(idx);
      ta.value = cue.text || '';

      let snapshotTakenForFocus = false;
      ta.addEventListener('focus', () => {
        snapshotTakenForFocus = false;
        selectCueAndMoveWave(idx, { scrollTable: false, pauseIfPlaying: true });
      });
      ta.addEventListener('mousedown', () => {
        // Si estaba reproduciendo o ya tenía el foco, pausar y sincronizar la onda inmediatamente
        const p = getSyncMediaPlayer();
        if ((p && !p.paused) || document.activeElement === ta) {
          selectCueAndMoveWave(idx, { scrollTable: false, pauseIfPlaying: true });
        }
      });
      ta.addEventListener('input', () => {
        if (!snapshotTakenForFocus) {
          pushUndoSnapshot();
          snapshotTakenForFocus = true;
        }
        cue.text = ta.value;
        autoResizeTextarea(ta);
        syncFullTextFromCuesIfAllowed();
        schedulePersistSession();
      });
      ta.addEventListener('keydown', (e) => {
        if (e.altKey && e.key === 'ArrowDown') {
          e.preventDefault();
          focusAndSeekCue(idx + 1);
        } else if (e.altKey && e.key === 'ArrowUp') {
          e.preventDefault();
          focusAndSeekCue(idx - 1);
        }
      });
      tdText.appendChild(ta);

      // Acciones rápidas
      const tdAct = document.createElement('td');
      tdAct.className = 'col-actions';

      const bPlay = document.createElement('button');
      bPlay.className = 'btn btn-xs btn-ghost';
      bPlay.textContent = '▶';
      bPlay.title = 'Reproducir desde este subtítulo';
      bPlay.addEventListener('click', () => {
        selectCueAndMoveWave(idx, { scrollTable: false, autoPlay: true });
      });

      const bIns = document.createElement('button');
      bIns.className = 'btn btn-xs btn-ghost';
      bIns.textContent = '+';
      bIns.title = 'Insertar subtítulo después';
      bIns.addEventListener('click', () => insertCueAfter(idx));

      const bMerge = document.createElement('button');
      bMerge.className = 'btn btn-xs btn-ghost';
      bMerge.textContent = '⛓';
      bMerge.title = 'Unir con el subtítulo siguiente';
      bMerge.disabled = idx >= state.cues.length - 1;
      bMerge.addEventListener('click', () => mergeCueWithNext(idx));

      const bDel = document.createElement('button');
      bDel.className = 'btn btn-xs btn-ghost';
      bDel.style.color = 'var(--danger)';
      bDel.textContent = '✕';
      bDel.title = 'Eliminar este subtítulo';
      bDel.addEventListener('click', () => deleteCueAt(idx));

      tdAct.append(bPlay, bIns, bMerge, bDel);

      tr.append(tdIdx, tdStart, tdEnd, tdDur, tdText, tdAct);
      frag.appendChild(tr);
    });

    tbody.appendChild(frag);
    if (state.activePage === 'subtitles') {
      autoResizeAllCueTextareas();
    } else {
      requestAnimationFrame(autoResizeAllCueTextareas);
    }
    updateAllCounters();
  }

  function focusAndSeekCue(idx) {
    if (idx < 0 || idx >= state.cues.length) return;
    selectCueAndMoveWave(idx, { scrollTable: true });
    const ta = document.querySelector(`.cue-text-input[data-cue-idx="${idx}"]`);
    if (ta) {
      ta.focus({ preventScroll: true });
    }
  }

  function insertCueAfter(idx) {
    pushUndoSnapshot();
    let start = 0;
    let end = 2.0;
    if (idx >= 0 && idx < state.cues.length) {
      const cur = state.cues[idx];
      const nxt = state.cues[idx + 1];
      start = cur.end;
      end = nxt ? Math.max(start + 0.3, Math.min(start + 2.5, nxt.start)) : start + 2.5;
    } else if (state.cues.length) {
      start = state.cues[state.cues.length - 1].end;
      end = start + 2.5;
    }
    const newCue = {
      id: `cue-${Date.now()}`,
      start: Math.round(start * 1000) / 1000,
      end: Math.round(end * 1000) / 1000,
      text: '',
    };
    const insertPos = idx >= 0 ? idx + 1 : state.cues.length;
    state.cues.splice(insertPos, 0, newCue);
    renderSubtitleTable();
    syncFullTextFromCuesIfAllowed();
    schedulePersistSession();
    focusAndSeekCue(insertPos);
  }

  function mergeCueWithNext(idx) {
    if (idx < 0 || idx >= state.cues.length - 1) return;
    pushUndoSnapshot();
    const cur = state.cues[idx];
    const nxt = state.cues[idx + 1];
    cur.end = Math.max(cur.end, nxt.end);
    cur.text = `${(cur.text || '').trim()} ${(nxt.text || '').trim()}`.trim();
    state.cues.splice(idx + 1, 1);
    renderSubtitleTable();
    syncFullTextFromCuesIfAllowed();
    schedulePersistSession();
    toast('Subtítulos unidos.', 'info', 1800);
  }

  function deleteCueAt(idx) {
    if (idx < 0 || idx >= state.cues.length) return;
    pushUndoSnapshot();
    state.cues.splice(idx, 1);
    renderSubtitleTable();
    syncFullTextFromCuesIfAllowed();
    schedulePersistSession();
  }

  function updateFindMatchRowClasses() {
    const matchSet = new Set(state.findMatches);
    document.querySelectorAll('#subtitleTbody tr[data-cue-idx]').forEach((tr) => {
      const idx = Number(tr.dataset.cueIdx);
      tr.classList.toggle('cue-match', matchSet.has(idx));
    });
  }

  // --- Buscar / Sustituir en subtítulos ---
  function runFindInSubtitles(rebuildTable = false) {
    const query = $('findInput').value.trim().toLowerCase();
    state.findMatches = [];
    state.findMatchCursor = -1;
    if (query) {
      state.cues.forEach((c, idx) => {
        if ((c.text || '').toLowerCase().includes(query)) state.findMatches.push(idx);
      });
    }
    if (state.findMatches.length) state.findMatchCursor = 0;
    updateFindUI();
    if (rebuildTable) {
      renderSubtitleTable();
    } else {
      updateFindMatchRowClasses();
    }
    if (state.findMatchCursor >= 0) {
      selectCueAndMoveWave(state.findMatches[state.findMatchCursor], {
        scrollTable: true,
        instantScroll: true,
      });
    }
  }

  function updateFindUI() {
    const total = state.findMatches.length;
    const pos = total > 0 && state.findMatchCursor >= 0 ? state.findMatchCursor + 1 : 0;
    $('findCountLabel').textContent = `${pos} / ${total}`;
  }

  function stepFindMatch(delta) {
    if (!state.findMatches.length) return;
    state.findMatchCursor = (state.findMatchCursor + delta + state.findMatches.length) % state.findMatches.length;
    updateFindUI();
    selectCueAndMoveWave(state.findMatches[state.findMatchCursor], {
      scrollTable: true,
      instantScroll: true,
    });
  }

  function replaceCurrentMatch() {
    const query = $('findInput').value;
    const repl = $('replaceInput').value;
    if (!query || !state.findMatches.length || state.findMatchCursor < 0) return;
    const idx = state.findMatches[state.findMatchCursor];
    const cue = state.cues[idx];
    if (!cue) return;
    pushUndoSnapshot();
    const esc = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    cue.text = (cue.text || '').replace(new RegExp(esc, 'i'), repl);
    syncFullTextFromCuesIfAllowed();
    schedulePersistSession();
    runFindInSubtitles(true);
  }

  function replaceAllMatches() {
    const query = $('findInput').value;
    const repl = $('replaceInput').value;
    if (!query || !state.findMatches.length) return;
    pushUndoSnapshot();
    const esc = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const re = new RegExp(esc, 'gi');
    let count = 0;
    state.cues.forEach((c) => {
      const m = (c.text || '').match(re);
      if (m) {
        count += m.length;
        c.text = (c.text || '').replace(re, repl);
      }
    });
    syncFullTextFromCuesIfAllowed();
    schedulePersistSession();
    runFindInSubtitles(true);
    toast(`Se sustituyeron ${count} coincidencias.`, 'success');
  }

  // --- Transcripción Whisper ---
  async function startTranscription() {
    if (!state.activeMedia || !state.activeMedia.file_path) {
      toast('Primero graba un streaming o carga un vídeo/audio en la pestaña 1.', 'warning');
      return;
    }
    if (state.isTranscribing) return;

    state.isTranscribing = true;
    $('btnTranscribe').disabled = true;
    $('btnCancelTranscribe').style.display = 'inline-flex';
    $('transcribeProgressWrap').classList.add('visible');
    $('transcribeProgressFill').style.width = '0%';
    $('transcribeProgressPct').textContent = '0%';

    try {
      const res = await apiFetch('/transcribe', {
        method: 'POST',
        body: JSON.stringify({
          file_path: state.activeMedia.file_path,
          language: $('langSelect').value,
          channel: $('channelSelect').value || 'stereo',
          track_index: getSelectedTrackIndex(),
          include_timestamps: $('includeTimestampsCheck').checked,
        }),
      });
      if (res.status === 'cancelled') {
        toast('Transcripción cancelada.', 'warning');
      } else {
        pushUndoSnapshot();
        state.cues = Array.isArray(res.cues) ? res.cues : [];
        state.subtitlesAutoModifiedAfterExport = false;
        $('transcriptEditor').value = res.text || cuesToParagraphsLocal(state.cues, $('includeTimestampsCheck').checked);
        state.fulltextLastCommittedText = $('transcriptEditor').value;
        state.fulltextUndoStack = [];
        state.fulltextRedoStack = [];
        state.fulltextUndoBurstMs = 0;
        renderSubtitleTable();
        drawWaveform();
        toast(`Transcripción lista: ${state.cues.length} subtítulos (${res.model_used} · ${res.device_used}).`, 'success');
      }
    } catch (err) {
      toast(`Error al transcribir: ${err.message}`, 'error', 5000);
    } finally {
      state.isTranscribing = false;
      $('btnTranscribe').disabled = false;
      $('btnCancelTranscribe').style.display = 'none';
      $('transcribeProgressWrap').classList.remove('visible');
    }
  }

  async function importSubtitlesFile() {
    if (!window.api) return;
    const fp = await window.api.selectOpenFile({
      filters: [{ name: 'Subtítulos (SRT / VTT)', extensions: ['srt', 'vtt'] }],
    });
    if (!fp) return;
    try {
      const res = await apiFetch('/subtitles/import', {
        method: 'POST',
        body: JSON.stringify({ file_path: fp }),
      });
      pushUndoSnapshot();
      state.cues = res.cues || [];
      state.subtitlesAutoModifiedAfterExport = false;
      if (res.source_dir) state.session.source_dir = res.source_dir;
      $('transcriptEditor').value = res.text || cuesToParagraphsLocal(state.cues, $('includeTimestampsCheck').checked);
      state.fulltextLastCommittedText = $('transcriptEditor').value;
      state.fulltextUndoStack = [];
      state.fulltextRedoStack = [];
      state.fulltextUndoBurstMs = 0;
      renderSubtitleTable();
      drawWaveform();
      updateWorkDirChipUI();
      toast(`Importados ${state.cues.length} subtítulos desde ${res.filename}.`, 'success');
    } catch (err) {
      toast(`Error importando subtítulos: ${err.message}`, 'error');
    }
  }

  async function exportSubtitles(format, askPath = false) {
    flushPendingReverseSync();
    if (!state.cues.length) {
      toast('No hay subtítulos para exportar.', 'warning');
      return;
    }
    let targetPath = null;
    if (askPath && window.api) {
      const bn = $('baseNameInput').value.trim() || 'subtitulos';
      const defaultPath = joinPath(getOriginOutputDir(), `${bn}.${format}`);
      targetPath = await window.api.selectSaveFile({
        defaultPath,
        filters: [{ name: `Subtítulos ${format.toUpperCase()}`, extensions: [format] }],
      });
      if (!targetPath) return;
    }
    try {
      const res = await apiFetch('/subtitles/export', {
        method: 'POST',
        body: JSON.stringify({
          format,
          cues: state.cues,
          target_path: targetPath,
          base_name: $('baseNameInput').value.trim() || null,
        }),
      });
      if (!state.session) state.session = {};
      if (format === 'srt') state.session.exported_srt_path = res.file_path;
      else state.session.exported_vtt_path = res.file_path;
      state.subtitlesAutoModifiedAfterExport = false;
      updateAllCounters();
      renderFileFooter($('lastSubFileFooter'), format.toUpperCase(), res.file_path);
      toast(`Subtítulos guardados en origen: ${res.file_path}`, 'success', 4000);
    } catch (err) {
      toast(`Error exportando .${format}: ${err.message}`, 'error');
    }
  }

  // =========================================================================
  // PÁGINA 4: PROMPTS EDITABLES PERSISTENTES Y RESUMEN IA
  // =========================================================================
  function renderPromptsDropdown() {
    const sel = $('promptSelect');
    const prompts = state.config.prompts || [];
    const activeId = state.config.active_prompt_id;
    sel.innerHTML = '';
    prompts.forEach((p) => {
      const opt = document.createElement('option');
      opt.value = p.id;
      opt.textContent = p.name;
      if (p.id === activeId) opt.selected = true;
      sel.appendChild(opt);
    });
  }

  async function onSelectPromptChange() {
    const id = $('promptSelect').value;
    if (!id) return;
    try {
      const res = await apiFetch('/prompts/select', { method: 'POST', body: JSON.stringify({ id }) });
      state.config.active_prompt_id = res.active_prompt_id;
      $('promptEditor').value = (res.prompt && res.prompt.content) || '';
      toast(`Prompt activo: ${res.prompt.name}`, 'info', 2200);
    } catch (err) {
      toast(`Error cambiando prompt: ${err.message}`, 'error');
    }
  }

  async function saveCurrentPromptInPlace() {
    const id = $('promptSelect').value;
    const prompts = state.config.prompts || [];
    const current = prompts.find((p) => p.id === id);
    const content = $('promptEditor').value.trim();
    if (!content) { toast('El prompt no puede estar vacío.', 'warning'); return; }
    const name = current ? current.name : 'Prompt personalizado';
    try {
      const res = await apiFetch('/prompts', {
        method: 'POST',
        body: JSON.stringify({ id: current ? current.id : null, name, content, activate: true }),
      });
      state.config.prompts = res.prompts;
      state.config.active_prompt_id = res.active_prompt_id;
      renderPromptsDropdown();
      toast(`Prompt "${name}" guardado.`, 'success');
    } catch (err) {
      toast(`Error guardando prompt: ${err.message}`, 'error');
    }
  }

  function openPromptNameModal(mode) {
    state.promptModalMode = mode;
    const prompts = state.config.prompts || [];
    const current = prompts.find((p) => p.id === $('promptSelect').value);
    $('promptNameModalTitle').textContent = mode === 'rename' ? 'Renombrar Prompt' : 'Guardar como nuevo Prompt';
    $('promptNameInput').value = mode === 'rename' && current ? current.name : '';
    $('promptNameModal').classList.add('open');
    setTimeout(() => $('promptNameInput').focus(), 40);
  }

  async function confirmPromptNameModal() {
    const name = $('promptNameInput').value.trim();
    const content = $('promptEditor').value.trim();
    if (!name || !content) { toast('Indica un nombre y unas instrucciones válidas.', 'warning'); return; }
    const id = state.promptModalMode === 'rename' ? $('promptSelect').value : null;
    try {
      const res = await apiFetch('/prompts', {
        method: 'POST',
        body: JSON.stringify({ id, name, content, activate: true }),
      });
      state.config.prompts = res.prompts;
      state.config.active_prompt_id = res.active_prompt_id;
      renderPromptsDropdown();
      $('promptNameModal').classList.remove('open');
      toast(state.promptModalMode === 'rename' ? `Renombrado a "${name}".` : `Nuevo prompt "${name}" guardado.`, 'success');
    } catch (err) {
      toast(`Error: ${err.message}`, 'error');
    }
  }

  async function deleteSelectedPrompt() {
    const id = $('promptSelect').value;
    const prompts = state.config.prompts || [];
    if (prompts.length <= 1) { toast('Debe quedar al menos un prompt guardado.', 'warning'); return; }
    const current = prompts.find((p) => p.id === id);
    if (!confirm(`¿Eliminar el prompt "${current ? current.name : id}"?`)) return;
    try {
      const res = await apiFetch(`/prompts/${encodeURIComponent(id)}`, { method: 'DELETE' });
      state.config.prompts = res.prompts;
      state.config.active_prompt_id = res.active_prompt_id;
      renderPromptsDropdown();
      $('promptEditor').value = res.current_prompt_text || '';
      toast('Prompt eliminado.', 'info');
    } catch (err) {
      toast(`Error eliminando prompt: ${err.message}`, 'error');
    }
  }

  async function generateSummary(overrideProvider = null, appendMode = false) {
    flushPendingReverseSync();
    const sourceMode = $('aiSourceSelect').value;
    const textToSend = sourceMode === 'subtitles_ts' && state.cues.length
      ? cuesToParagraphsLocal(state.cues, true)
      : $('transcriptEditor').value.trim();
    const instructions = $('promptEditor').value.trim();

    if (!textToSend) {
      toast('No hay texto de transcripción disponible. Transcribe un audio o importa subtítulos (.srt/.vtt) en la pestaña 2.', 'warning');
      return;
    }
    if (!instructions) {
      toast('Escribe las instrucciones del prompt antes de enviar a la IA.', 'warning');
      return;
    }
    if (state.isSummarizing) return;

    state.isSummarizing = true;
    $('btnSummarize').disabled = true;
    $('btnSummarizeAppend').disabled = true;
    $('btnSummarize').textContent = 'Enviando a la IA...';

    try {
      const res = await apiFetch('/ai/summarize', {
        method: 'POST',
        body: JSON.stringify({
          text: textToSend,
          prompt_instructions: instructions,
          provider: overrideProvider,
          temperature: parseFloat($('tempSlider').value),
        }),
      });
      const outText = res.text || '';
      if (appendMode && $('summaryEditor').value.trim()) {
        $('summaryEditor').value = `${$('summaryEditor').value.trim()}\n\n---\n\n${outText}`;
        schedulePersistSession({ summary_text: $('summaryEditor').value });
      } else {
        $('summaryEditor').value = outText;
      }
      updateAllCounters();
      const provLabel = res.provider_label || (state.aiCatalog[res.provider] && state.aiCatalog[res.provider].short_label) || res.provider || 'IA';
      $('summaryMetaFooter').textContent = `${provLabel} · ${res.model || ''}${res.tokens ? ` · ${res.tokens} tokens` : ''}`;
      toast(appendMode ? 'Respuesta añadida al resumen.' : 'Resumen generado con éxito.', 'success');
    } catch (err) {
      const activeProv = overrideProvider || state.config.ai_provider || 'gemini';
      const geminiKey = (state.config.ai_providers && state.config.ai_providers.gemini && state.config.ai_providers.gemini.api_key) || state.config.api_key;
      if (activeProv !== 'gemini' && err.status === 502 && geminiKey) {
        if (confirm(`El proveedor actual falló (${err.message}).\n\n¿Quieres reintentar usando Google Gemini?`)) {
          state.isSummarizing = false;
          $('btnSummarize').disabled = false;
          $('btnSummarizeAppend').disabled = false;
          $('btnSummarize').textContent = '✨ Enviar instrucciones a la IA (Generar Resumen)';
          return generateSummary('gemini', appendMode);
        }
      }
      toast(`Error generando resumen: ${err.message}`, 'error', 5500);
    } finally {
      state.isSummarizing = false;
      $('btnSummarize').disabled = false;
      $('btnSummarizeAppend').disabled = false;
      $('btnSummarize').textContent = '✨ Enviar instrucciones a la IA (Generar Resumen)';
    }
  }

  // --- Exportaciones MP3 / TXT / Todo ---
  async function exportMp3(askPath = false) {
    if (!state.activeMedia || !state.activeMedia.file_path) {
      toast('No hay ningún audio o vídeo cargado.', 'warning');
      return;
    }
    let targetPath = null;
    if (askPath && window.api) {
      const bn = $('baseNameInput').value.trim() || 'audio';
      targetPath = await window.api.selectSaveFile({
        defaultPath: joinPath(getOriginOutputDir(), `${bn}.mp3`),
        filters: [{ name: 'Audio MP3', extensions: ['mp3'] }],
      });
      if (!targetPath) return;
    }
    try {
      $('btnExportMp3').disabled = true;
      $('btnExportMp3').textContent = 'Exportando MP3...';
      const res = await apiFetch('/export/mp3', {
        method: 'POST',
        body: JSON.stringify({
          source_path: state.activeMedia.file_path,
          track_index: getSelectedTrackIndex(),
          target_path: targetPath,
          base_name: $('baseNameInput').value.trim() || null,
        }),
      });
      renderFileFooter($('lastMp3Footer'), 'MP3', res.file_path);
      toast(`MP3 guardado: ${basename(res.file_path)}`, 'success');
    } catch (err) {
      toast(`Error exportando MP3: ${err.message}`, 'error');
    } finally {
      $('btnExportMp3').disabled = false;
      $('btnExportMp3').textContent = 'Guardar Audio (.mp3)';
    }
  }

  async function exportTxt(kind, askPath = false) {
    flushPendingReverseSync();
    const text = kind === 'transcription' ? $('transcriptEditor').value : $('summaryEditor').value;
    if (!text.trim()) {
      toast(kind === 'transcription' ? 'El texto completo está vacío.' : 'El resumen está vacío.', 'warning');
      return;
    }
    let targetPath = null;
    if (askPath && window.api) {
      const bn = $('baseNameInput').value.trim() || 'salida';
      const suffix = kind === 'transcription' ? 'transcripcion' : 'resumen';
      targetPath = await window.api.selectSaveFile({
        defaultPath: joinPath(getOriginOutputDir(), `${bn}_${suffix}.txt`),
        filters: [{ name: 'Archivo de texto (TXT)', extensions: ['txt'] }],
      });
      if (!targetPath) return;
    }
    try {
      const res = await apiFetch('/export/txt', {
        method: 'POST',
        body: JSON.stringify({
          kind,
          text,
          target_path: targetPath,
          base_name: $('baseNameInput').value.trim() || null,
        }),
      });
      if (kind === 'transcription') renderFileFooter($('lastTranscriptFooter'), 'TXT', res.file_path);
      else renderFileFooter($('lastSummaryFooter'), 'TXT', res.file_path);
      toast(`Guardado: ${basename(res.file_path)}`, 'success');
    } catch (err) {
      toast(`Error guardando TXT: ${err.message}`, 'error');
    }
  }

  async function exportAll() {
    flushPendingReverseSync();
    const hasMedia = !!(state.activeMedia && state.activeMedia.file_path);
    const tText = $('transcriptEditor').value;
    const sText = $('summaryEditor').value;
    if (!hasMedia && !tText.trim() && !sText.trim()) {
      toast('No hay audio, transcripción ni resumen para guardar.', 'warning');
      return;
    }
    try {
      $('btnExportAll').disabled = true;
      const res = await apiFetch('/export/all', {
        method: 'POST',
        body: JSON.stringify({
          base_name: $('baseNameInput').value.trim() || null,
          media_path: hasMedia ? state.activeMedia.file_path : null,
          track_index: getSelectedTrackIndex(),
          transcription_text: tText,
          summary_text: sText,
        }),
      });
      if (res.base_name && !$('baseNameInput').value.trim()) $('baseNameInput').value = res.base_name;
      const saved = [];
      if (res.exported.mp3) { renderFileFooter($('lastMp3Footer'), 'MP3', res.exported.mp3); saved.push('MP3'); }
      if (res.exported.transcription) { renderFileFooter($('lastTranscriptFooter'), 'TXT', res.exported.transcription); saved.push('Transcripción TXT'); }
      if (res.exported.summary) { renderFileFooter($('lastSummaryFooter'), 'TXT', res.exported.summary); saved.push('Resumen TXT'); }
      toast(`Guardados (${saved.join(' + ')}) en ${res.work_dir}`, 'success', 4200);
    } catch (err) {
      toast(`Error en guardado conjunto: ${err.message}`, 'error');
    } finally {
      $('btnExportAll').disabled = false;
    }
  }

  // --- Ajustes (Multi-proveedor IA + Whisper) ---
  function renderAiProviderOptions() {
    const sel = $('cfgAiProvider');
    sel.innerHTML = '';
    Object.values(state.aiCatalog || {}).forEach((meta) => {
      const opt = document.createElement('option');
      opt.value = meta.id;
      opt.textContent = meta.label;
      sel.appendChild(opt);
    });
  }

  function updateAiBadge() {
    const pid = (state.config.ai_provider || 'gemini').toLowerCase();
    const meta = state.aiCatalog[pid] || { short_label: pid, default_model: '' };
    const saved = (state.config.ai_providers && state.config.ai_providers[pid]) || {};
    const m = saved.model || meta.default_model || 'sin modelo';
    $('activeAiBadge').textContent = `IA: ${meta.short_label} (${m})`;
  }

  function captureCurrentAiDraft() {
    const pid = state.aiEditingProvider;
    if (!pid || !state.aiDrafts[pid]) return;
    state.aiDrafts[pid] = {
      endpoint: $('cfgAiEndpoint').value.trim(),
      api_key: $('cfgAiKey').value.trim(),
      model: $('cfgAiModel').value.trim(),
      api_version: $('cfgAiApiVersion').value.trim(),
    };
  }

  function populateAiModelsSelect(modelsList, currentValue = '') {
    const sel = $('cfgAiModelSelect');
    if (!sel) return;
    const unique = Array.from(new Set((modelsList || []).map((m) => String(m || '').trim()).filter(Boolean)));
    const cur = String(currentValue || '').trim();
    sel.innerHTML = '';

    if (cur && !unique.includes(cur)) {
      const customOpt = document.createElement('option');
      customOpt.value = cur;
      customOpt.textContent = `${cur} (actual)`;
      sel.appendChild(customOpt);
    }

    if (!unique.length) {
      const emptyOpt = document.createElement('option');
      emptyOpt.value = '';
      emptyOpt.textContent = 'Pulsa "Probar conexión" para listar modelos...';
      sel.appendChild(emptyOpt);
      sel.value = cur || '';
      return;
    }

    unique.forEach((m) => {
      const opt = document.createElement('option');
      opt.value = m;
      opt.textContent = m;
      sel.appendChild(opt);
    });
    sel.value = cur && Array.from(sel.options).some((o) => o.value === cur) ? cur : unique[0];
  }

  function renderSelectedAiProviderFields(pid) {
    const meta = state.aiCatalog[pid] || Object.values(state.aiCatalog)[0];
    if (!meta) return;
    state.aiEditingProvider = meta.id;
    if (!state.aiDrafts[meta.id]) {
      const saved = (state.config.ai_providers && state.config.ai_providers[meta.id]) || {};
      state.aiDrafts[meta.id] = {
        endpoint: saved.endpoint ?? meta.default_endpoint ?? '',
        api_key: saved.api_key ?? '',
        model: saved.model ?? meta.default_model ?? '',
        api_version: saved.api_version ?? meta.default_api_version ?? '',
      };
    }
    const draft = state.aiDrafts[meta.id];
    const fetched = state.aiFetchedModels[meta.id] || [];
    const modelOptions = fetched.length
      ? [...fetched, ...(meta.suggested_models || [])]
      : (meta.suggested_models || []);
    $('cfgAiHint').textContent = meta.hint || '';
    $('cfgAiEndpointGroup').style.display = meta.show_endpoint ? 'flex' : 'none';
    $('cfgAiEndpoint').placeholder = meta.endpoint_placeholder || 'https://...';
    $('cfgAiEndpoint').value = draft.endpoint || '';
    $('cfgAiKeyLabel').textContent = meta.requires_key ? 'API Key / Token' : 'API Key (opcional)';
    $('cfgAiKey').placeholder = meta.key_placeholder || 'Introduce tu API Key';
    $('cfgAiKey').type = 'password';
    $('btnToggleAiKey').textContent = 'Ver';
    $('cfgAiKey').value = draft.api_key || '';
    $('cfgAiModelLabel').textContent = fetched.length
      ? `${meta.model_label || 'Modelo'} (${fetched.length} disponibles)`
      : (meta.model_label || 'Modelo');
    $('cfgAiModel').placeholder = meta.model_placeholder || '';
    $('cfgAiModel').value = draft.model || '';
    populateAiModelsSelect(modelOptions, draft.model || '');
    $('cfgAiApiVersionGroup').style.display = meta.show_api_version ? 'flex' : 'none';
    $('cfgAiModelGroup').className = meta.show_api_version ? 'form-group' : 'form-group full';
    $('cfgAiApiVersion').value = draft.api_version || meta.default_api_version || '';
    $('aiTestResult').textContent = '';
  }

  async function refreshWhisperStatus() {
    try {
      const ws = await apiFetch('/whisper/status');
      $('whisperHwBadge').textContent = `${ws.active_model} · ${ws.active_device.toUpperCase()}`;
      $('whisperHwBadge').className = `badge ${ws.cuda_available ? 'badge-success' : 'badge-primary'}`;
      $('cfgWhisperHw').textContent = ws.hardware_summary;
      const installed = (ws.models || []).filter((m) => m.installed).map((m) => m.id || m.model_size);
      $('whisperModelsSummary').textContent = installed.length
        ? `Modelos locales listos: ${installed.join(', ')}`
        : 'Ningún modelo local descargado todavía (se descargará automáticamente al transcribir).';
    } catch {}
  }

  async function openSettingsModal() {
    renderAiProviderOptions();
    state.aiDrafts = {};
    Object.keys(state.aiCatalog || {}).forEach((pid) => {
      const meta = state.aiCatalog[pid];
      const saved = (state.config.ai_providers && state.config.ai_providers[pid]) || {};
      state.aiDrafts[pid] = {
        endpoint: saved.endpoint ?? meta.default_endpoint ?? '',
        api_key: saved.api_key ?? '',
        model: saved.model ?? meta.default_model ?? '',
        api_version: saved.api_version ?? meta.default_api_version ?? '',
      };
    });
    const activePid = state.config.ai_provider || 'gemini';
    $('cfgAiProvider').value = activePid;
    renderSelectedAiProviderFields(activePid);
    $('cfgWhisperModel').value = state.config.whisper_model || 'auto';
    $('cfgWhisperDevice').value = state.config.whisper_device || 'auto';
    $('cfgWhisperHotwords').value = state.config.whisper_hotwords || '';
    $('cfgWhisperHighpass').checked = state.config.whisper_highpass !== false;
    $('settingsModal').classList.add('open');
    await refreshWhisperStatus();
  }

  async function saveSettingsModal() {
    captureCurrentAiDraft();
    try {
      const res = await apiFetch('/config/update', {
        method: 'POST',
        body: JSON.stringify({
          ai_provider: $('cfgAiProvider').value,
          ai_providers: state.aiDrafts,
          whisper_model: $('cfgWhisperModel').value,
          whisper_device: $('cfgWhisperDevice').value,
          whisper_hotwords: $('cfgWhisperHotwords').value,
          whisper_highpass: $('cfgWhisperHighpass').checked,
        }),
      });
      state.config = res.config;
      updateAiBadge();
      await refreshWhisperStatus();
      $('settingsModal').classList.remove('open');
      toast('Ajustes guardados.', 'success');
    } catch (err) {
      toast(`Error guardando ajustes: ${err.message}`, 'error');
    }
  }

  async function testSelectedAiProvider() {
    captureCurrentAiDraft();
    const pid = $('cfgAiProvider').value;
    const draft = state.aiDrafts[pid] || {};
    $('aiTestResult').textContent = 'Probando conexión...';
    try {
      const res = await apiFetch('/api/ai/test', {
        method: 'POST',
        body: JSON.stringify({
          provider: pid,
          endpoint: draft.endpoint || '',
          api_key: draft.api_key || '',
          model: draft.model || '',
          api_version: draft.api_version || '',
        }),
      });
      $('aiTestResult').textContent = res.message;
      const meta = state.aiCatalog[pid] || {};
      const returnedModels = Array.isArray(res.models) ? res.models.filter(Boolean) : [];
      if (returnedModels.length) {
        state.aiFetchedModels[pid] = returnedModels;
        $('cfgAiModelLabel').textContent = `${meta.model_label || 'Modelo'} (${returnedModels.length} disponibles)`;
      }
      if (res.connected && !$('cfgAiModel').value && returnedModels.length) {
        $('cfgAiModel').value = returnedModels[0];
        captureCurrentAiDraft();
      }
      populateAiModelsSelect([...returnedModels, ...(meta.suggested_models || [])], $('cfgAiModel').value);
      toast(res.message, res.connected ? 'success' : 'error', 4200);
    } catch (err) {
      $('aiTestResult').textContent = err.message;
      toast(err.message, 'error');
    }
  }

  async function downloadSelectedWhisperModel() {
    let model = $('cfgWhisperModel').value;
    if (model === 'auto') {
      const ws = await apiFetch('/whisper/status');
      model = ws.recommended_model || 'large-v3-turbo';
    }
    try {
      await apiFetch('/whisper/download', { method: 'POST', body: JSON.stringify({ model_size: model }) });
      toast(`Descargando modelo Whisper '${model}'...`, 'info');
      if (state.whisperPollTimer) clearInterval(state.whisperPollTimer);
      state.whisperPollTimer = setInterval(async () => {
        try {
          const st = await apiFetch('/whisper/download/status');
          $('whisperModelsSummary').textContent = st.message || 'Descargando...';
          if (st.status === 'completed' || st.status === 'error') {
            clearInterval(state.whisperPollTimer);
            state.whisperPollTimer = null;
            toast(st.message, st.status === 'completed' ? 'success' : 'error');
            refreshWhisperStatus();
          }
        } catch {}
      }, 1500);
    } catch (err) {
      toast(`Error iniciando descarga: ${err.message}`, 'error');
    }
  }

  // --- Inicialización ---
  async function waitForBackend(retries = 25) {
    for (let i = 0; i < retries; i++) {
      try { return await apiFetch('/status'); } catch { await new Promise((r) => setTimeout(r, 350)); }
    }
    throw new Error('No se pudo conectar con el servidor backend local.');
  }

  async function init() {
    if (window.api && window.api.getBackendPort) {
      const port = await window.api.getBackendPort();
      API_BASE = `http://127.0.0.1:${port}`;
      WS_BASE = `ws://127.0.0.1:${port}`;
    }

    bindEvents();

    try {
      const st = await waitForBackend();
      $('backendDot').classList.remove('offline');
      $('backendStatusText').textContent = 'Conectado · Persistencia activa';

      state.config = st.config || {};
      state.session = st.session || {};
      state.aiCatalog = st.ai_provider_catalog || {};

      if (st.notas_tags_config_exists) $('importNotasTagsBox').style.display = 'flex';

      if (state.config.theme === 'light') {
        document.documentElement.classList.remove('dark');
        localStorage.setItem('tr_theme', 'light');
      } else {
        document.documentElement.classList.add('dark');
        localStorage.setItem('tr_theme', 'dark');
      }

      updateWorkDirChipUI();
      $('preRecCheck').checked = state.config.pre_record_enabled !== false;
      $('preRecSeconds').value = String(state.config.pre_record_seconds || 15);
      $('channelSelect').value = state.config.channel_selection || 'stereo';
      const mv = Number(state.config.master_volume ?? 1.0);
      $('masterVolSlider').value = String(mv);
      $('masterVolPct').textContent = `${Math.round(mv * 100)}%`;
      $('langSelect').value = state.config.whisper_language || 'es';
      $('includeTimestampsCheck').checked = !!state.config.whisper_include_timestamps;
      const temp = Number(state.config.ai_temperature ?? 0.2);
      $('tempSlider').value = String(temp);
      $('tempValue').textContent = temp.toFixed(1);

      renderPromptsDropdown();
      updateAiBadge();

      // Restaurar sesión persistida
      $('baseNameInput').value = state.session.base_name || '';
      state.cues = Array.isArray(state.session.subtitles) ? state.session.subtitles : [];
      state.subtitlesAutoModifiedAfterExport = !!state.session.subtitles_auto_modified_after_export;
      $('transcriptEditor').value = state.session.transcription_text || cuesToParagraphsLocal(state.cues, $('includeTimestampsCheck').checked);
      state.fulltextLastCommittedText = $('transcriptEditor').value;
      state.fulltextUndoStack = [];
      state.fulltextRedoStack = [];
      state.fulltextUndoBurstMs = 0;
      $('summaryEditor').value = state.session.summary_text || '';
      $('promptEditor').value = state.session.current_prompt_text || '';

      renderFileFooter($('lastMp3Footer'), 'MP3', state.session.exported_mp3_path);
      renderFileFooter($('lastTranscriptFooter'), 'TXT', state.session.exported_transcript_path);
      renderFileFooter($('lastSummaryFooter'), 'TXT', state.session.exported_summary_path);
      if (state.session.exported_srt_path) renderFileFooter($('lastSubFileFooter'), 'SRT', state.session.exported_srt_path);
      else if (state.session.exported_vtt_path) renderFileFooter($('lastSubFileFooter'), 'VTT', state.session.exported_vtt_path);

      renderSubtitleTable();
      updateAllCounters();

      if (state.session.media_path) {
        await loadMediaFile(state.session.media_path, true, Number(state.session.playback_position || 0));
      }

      switchPage(state.session.active_page || 'capture', false);

      await Promise.all([loadDevices(), refreshWhisperStatus()]);
      connectWebSocket();
    } catch (err) {
      $('backendStatusText').textContent = 'Backend desconectado';
      toast(err.message, 'error', 6000);
    }
  }

  function initFloatingTooltips() {
    const tip = $('floatingTooltip');
    if (!tip) return;

    let activeEl = null;
    let showTimer = null;

    function getHintText(el) {
      if (!el || el.nodeType !== 1) return '';
      const rawTitle = el.getAttribute('title');
      if (rawTitle && rawTitle.trim()) {
        el.setAttribute('data-hint', rawTitle.trim());
        el.removeAttribute('title');
      }
      return (el.getAttribute('data-hint') || '').trim();
    }

    function findHintTarget(clientX, clientY) {
      const stack = document.elementsFromPoint(clientX, clientY);
      for (const el of stack) {
        if (el === tip) continue;
        // Buscar directamente en el elemento o su botón/control ancestro inmediato
        const hint = getHintText(el);
        if (hint) return { el, hint };
      }
      return null;
    }

    function positionTooltip(targetEl) {
      const rect = targetEl.getBoundingClientRect();
      tip.style.left = '0px';
      tip.style.top = '0px';
      const tipRect = tip.getBoundingClientRect();
      const margin = 8;

      let left = rect.left + (rect.width - tipRect.width) / 2;
      left = Math.max(margin, Math.min(window.innerWidth - tipRect.width - margin, left));

      let top = rect.bottom + 8;
      if (top + tipRect.height + margin > window.innerHeight) {
        top = rect.top - tipRect.height - 8;
      }
      top = Math.max(margin, Math.min(window.innerHeight - tipRect.height - margin, top));

      tip.style.left = `${Math.round(left)}px`;
      tip.style.top = `${Math.round(top)}px`;
    }

    function hideTooltip() {
      if (showTimer) {
        clearTimeout(showTimer);
        showTimer = null;
      }
      activeEl = null;
      tip.classList.remove('visible');
      tip.setAttribute('aria-hidden', 'true');
    }

    document.addEventListener('pointermove', (e) => {
      if (state.isScrubbingWave || state.isPanningWave) {
        hideTooltip();
        return;
      }
      const found = findHintTarget(e.clientX, e.clientY);
      if (!found) {
        if (activeEl) hideTooltip();
        return;
      }
      if (found.el === activeEl) {
        // Actualizar texto dinámicamente si cambió (ej. workDirChip)
        if (tip.textContent !== found.hint) {
          tip.textContent = found.hint;
          if (tip.classList.contains('visible')) positionTooltip(found.el);
        }
        return;
      }
      hideTooltip();
      activeEl = found.el;
      showTimer = setTimeout(() => {
        if (activeEl !== found.el) return;
        const latest = getHintText(found.el);
        if (!latest) return;
        tip.textContent = latest;
        positionTooltip(found.el);
        tip.classList.add('visible');
        tip.setAttribute('aria-hidden', 'false');
      }, 280);
    }, { passive: true });

    document.addEventListener('pointerdown', hideTooltip);
    document.addEventListener('keydown', hideTooltip);
    document.addEventListener('wheel', hideTooltip, { passive: true });
    document.addEventListener('mouseleave', hideTooltip);
    window.addEventListener('blur', hideTooltip);
  }

  function bindEvents() {
    initFloatingTooltips();
    // Navegación principal 4 páginas
    document.querySelectorAll('.page-tab').forEach((btn) => {
      btn.addEventListener('click', () => switchPage(btn.dataset.page));
    });
    $('btnGoToSubtitles').addEventListener('click', () => switchPage('subtitles'));
    $('btnGoToFulltext').addEventListener('click', () => switchPage('fulltext'));
    $('btnGoToAi').addEventListener('click', () => switchPage('ai'));
    $('activeAiBadge').addEventListener('click', openSettingsModal);
    $('btnOpenSettingsFromAi').addEventListener('click', openSettingsModal);

    // Atajos de teclado globales (ESC = Play/Pause en página 2 incluso editando)
    document.addEventListener('keydown', (e) => {
      const anyModalOpen = document.querySelector('.modal-backdrop.open');
      if (anyModalOpen) {
        if (e.key === 'Escape') {
          anyModalOpen.classList.remove('open');
        }
        return;
      }
      if (state.activePage === 'subtitles') {
        if (e.key === 'Escape') {
          e.preventDefault();
          togglePlayPause();
        } else if ((e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === 'f' || e.key.toLowerCase() === 'h')) {
          e.preventDefault();
          $('findBar').classList.add('open');
          $('findInput').focus();
          $('findInput').select();
        } else if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !e.shiftKey && !document.activeElement.classList.contains('cue-text-input')) {
          e.preventDefault();
          undoCues();
        } else if ((e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === 'y' || (e.shiftKey && e.key.toLowerCase() === 'z')) && !document.activeElement.classList.contains('cue-text-input')) {
          e.preventDefault();
          redoCues();
        }
      } else if (state.activePage === 'fulltext') {
        const inFindInputs = document.activeElement === $('findInputFulltext') || document.activeElement === $('replaceInputFulltext');
        if ((e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === 'f' || e.key.toLowerCase() === 'h')) {
          e.preventDefault();
          const bar = $('findBarFulltext');
          bar.classList.add('open');
          const ta = $('transcriptEditor');
          if (ta && ta.selectionEnd > ta.selectionStart) {
            const sel = ta.value.slice(ta.selectionStart, ta.selectionEnd);
            if (sel.length <= 80 && !sel.includes('\n')) {
              $('findInputFulltext').value = sel;
            }
          }
          $('findInputFulltext').focus();
          $('findInputFulltext').select();
          if ($('findInputFulltext').value) runFindInFulltext({ focusEditor: false });
        } else if (e.key === 'Escape' && $('findBarFulltext').classList.contains('open')) {
          e.preventDefault();
          $('findBarFulltext').classList.remove('open');
          state.fulltextFindMatches = [];
          state.fulltextFindCursor = -1;
          updateFulltextFindUI();
          $('transcriptEditor').focus();
        } else if (!inFindInputs && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z' && !e.shiftKey) {
          e.preventDefault();
          undoFulltext();
        } else if (!inFindInputs && (e.ctrlKey || e.metaKey) && (e.key.toLowerCase() === 'y' || (e.shiftKey && e.key.toLowerCase() === 'z'))) {
          e.preventDefault();
          redoFulltext();
        }
      }
    });

    window.addEventListener('resize', () => {
      if (state.activePage === 'subtitles') {
        resizeWaveformCanvas();
        drawWaveform();
      }
    });

    // Carpeta de salida & Tema
    $('workDirChip').addEventListener('click', async () => {
      if (!window.api) return;
      if (state.activePage !== 'capture' && state.activeMedia && state.activeMedia.file_path) {
        const originDir = getOriginOutputDir();
        if (originDir) {
          window.api.openPath(originDir);
          toast(`En las pestañas 2–4 se usa siempre la carpeta de origen: ${originDir}`, 'info', 3500);
        }
        return;
      }
      const dir = await window.api.selectDirectory(state.config.work_dir);
      if (!dir) return;
      try {
        const res = await apiFetch('/config/update', { method: 'POST', body: JSON.stringify({ work_dir: dir }) });
        state.config = res.config;
        updateWorkDirChipUI();
        toast(`Carpeta de grabaciones: ${dir}`, 'success');
      } catch (err) {
        toast(`Error cambiando carpeta: ${err.message}`, 'error');
      }
    });
    $('btnOpenWorkDir').addEventListener('click', () => {
      const target = getActiveDisplayDir();
      if (window.api && target) window.api.openPath(target);
    });
    $('btnTheme').addEventListener('click', async () => {
      const isDark = document.documentElement.classList.toggle('dark');
      const theme = isDark ? 'dark' : 'light';
      localStorage.setItem('tr_theme', theme);
      drawWaveform();
      try { await apiFetch('/config/update', { method: 'POST', body: JSON.stringify({ theme }) }); } catch {}
    });

    // Guardar Todo y Nueva sesión
    $('btnExportAll').addEventListener('click', exportAll);
    $('btnNewSession').addEventListener('click', async () => {
      if (!confirm('¿Limpiar el archivo cargado, los subtítulos, el texto completo y el resumen actual?\n(Tus prompts y ajustes se mantendrán intactos.)')) return;
      try {
        const res = await apiFetch('/state/reset', { method: 'POST' });
        state.session = res.session;
        if (res.config) {
          state.config = res.config;
          $('preRecCheck').checked = state.config.pre_record_enabled !== false;
          $('preRecSeconds').value = String(state.config.pre_record_seconds || 15);
        }
        if (Array.isArray(res.devices)) {
          state.devices = res.devices;
          renderDevices();
        }
        state.activeMedia = null;
        state.cues = [];
        state.undoStack = [];
        state.redoStack = [];
        state.fulltextUndoStack = [];
        state.fulltextRedoStack = [];
        state.fulltextLastCommittedText = '';
        state.fulltextUndoBurstMs = 0;
        state.fulltextFindMatches = [];
        state.fulltextFindCursor = -1;
        if ($('findBarFulltext')) $('findBarFulltext').classList.remove('open');
        if ($('findInputFulltext')) $('findInputFulltext').value = '';
        if ($('replaceInputFulltext')) $('replaceInputFulltext').value = '';
        updateFulltextFindUI();
        state.wavePeaks = [];
        state.waveDuration = 0;
        state.cursorSec = 0;
        state.subtitlesAutoModifiedAfterExport = false;
        state.activePlaybackCueIdx = -1;
        state.selectedCueIdx = -1;

        $('baseNameInput').value = '';
        $('transcriptEditor').value = '';
        $('summaryEditor').value = '';
        $('mediaFileName').textContent = 'Ningún archivo cargado todavía.';
        $('mediaDurationBadge').textContent = '--:--';
        $('navCapturePill').textContent = 'Sin audio';
        $('trackSelectWrap').style.display = 'none';
        $('capturePreviewWrap').classList.remove('visible');
        $('miniVideoWrap').classList.remove('visible');
        $('btnToggleMiniVideo').style.display = 'none';
        [$('captureVideoPlayer'), $('captureAudioPlayer'), $('syncVideoEl'), $('syncAudioEl')].forEach((el) => {
          el.pause(); el.removeAttribute('src');
        });
        $('btnTranscribe').disabled = true;
        $('btnExportMp3').disabled = true;
        $('btnExportMp3As').disabled = true;
        $('waveformOverlayMsg').style.display = 'flex';
        $('waveformOverlayMsg').textContent = 'Carga o graba un audio en la pestaña 1 para ver la onda sincronizada.';
        renderFileFooter($('lastMp3Footer'), 'MP3', '');
        renderFileFooter($('lastTranscriptFooter'), 'TXT', '');
        renderFileFooter($('lastSummaryFooter'), 'TXT', '');
        $('lastSubFileFooter').textContent = '';
        $('summaryMetaFooter').textContent = '';
        renderSubtitleTable();
        drawWaveform();
        updateTimeReadout();
        updateAllCounters();
        switchPage('capture', false);
        updateWorkDirChipUI();
        toast('Nueva sesión iniciada (pregrabación 15 seg y audio predeterminado de Windows activos).', 'info');
      } catch (err) {
        toast(`Error reiniciando sesión: ${err.message}`, 'error');
      }
    });

    // Página 1: Grabador + Mezclador + Dropzone
    $('btnRecordToggle').addEventListener('click', toggleRecording);
    $('btnRefreshDevices').addEventListener('click', loadDevices);
    $('masterVolSlider').addEventListener('input', () => {
      $('masterVolPct').textContent = `${Math.round(parseFloat($('masterVolSlider').value) * 100)}%`;
    });
    $('masterVolSlider').addEventListener('change', async () => {
      try { await apiFetch('/mixer/master-volume', { method: 'POST', body: JSON.stringify({ volume: parseFloat($('masterVolSlider').value) }) }); } catch {}
    });
    $('channelSelect').addEventListener('change', async () => {
      try { await apiFetch('/mixer/channels', { method: 'POST', body: JSON.stringify({ selection: $('channelSelect').value }) }); } catch {}
    });
    const savePreRec = async () => {
      try {
        await apiFetch('/config/pre-record', {
          method: 'POST',
          body: JSON.stringify({ enabled: $('preRecCheck').checked, seconds: parseInt($('preRecSeconds').value, 10) || 15 }),
        });
      } catch {}
    };
    $('preRecCheck').addEventListener('change', savePreRec);
    $('preRecSeconds').addEventListener('change', savePreRec);

    const dz = $('dropzone');
    dz.addEventListener('click', async () => {
      if (!window.api) return;
      const fp = await window.api.selectOpenFile();
      if (fp) await loadMediaFile(fp);
    });
    dz.addEventListener('dragover', (e) => { e.preventDefault(); dz.classList.add('dragover'); });
    dz.addEventListener('dragleave', () => dz.classList.remove('dragover'));
    dz.addEventListener('drop', async (e) => {
      e.preventDefault();
      dz.classList.remove('dragover');
      const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (!file) return;
      const fp = window.api ? window.api.getPathForFile(file) : file.path;
      if (fp) await loadMediaFile(fp);
      else toast('No se pudo obtener la ruta local del archivo soltado.', 'error');
    });

    $('trackSelect').addEventListener('change', async () => {
      const idx = getSelectedTrackIndex();
      schedulePersistSession({ track_index: idx });
      if (state.activeMedia && state.activeMedia.file_path) {
        await loadWaveform(state.activeMedia.file_path, idx);
      }
    });
    $('btnExportMp3').addEventListener('click', () => exportMp3(false));
    $('btnExportMp3As').addEventListener('click', () => exportMp3(true));

    // Página 2: Transcripción, SRT/VTT, Reproductor y Onda
    $('langSelect').addEventListener('change', async () => {
      try { await apiFetch('/config/update', { method: 'POST', body: JSON.stringify({ whisper_language: $('langSelect').value }) }); } catch {}
    });
    $('btnTranscribe').addEventListener('click', startTranscription);
    $('btnCancelTranscribe').addEventListener('click', async () => { try { await apiFetch('/transcribe/cancel', { method: 'POST' }); } catch {} });
    $('btnUndoCues').addEventListener('click', undoCues);
    $('btnRedoCues').addEventListener('click', redoCues);
    $('btnImportSub').addEventListener('click', importSubtitlesFile);
    $('btnExportSrt').addEventListener('click', (e) => exportSubtitles('srt', e.shiftKey));
    $('btnExportVtt').addEventListener('click', (e) => exportSubtitles('vtt', e.shiftKey));
    $('btnAddCueEnd').addEventListener('click', () => insertCueAfter(state.cues.length - 1));

    // Transporte
    $('btnPlayPause').addEventListener('click', togglePlayPause);
    $('btnSkipBack').addEventListener('click', () => {
      seekToSeconds(getCurrentCursorSec() - 3, { scrollTable: true, nearestOnGap: true });
    });
    $('btnSkipFwd').addEventListener('click', () => {
      seekToSeconds(getCurrentCursorSec() + 3, { scrollTable: true, nearestOnGap: true });
    });
    $('btnPlayActiveCue').addEventListener('click', () => {
      const idx = state.selectedCueIdx >= 0 ? state.selectedCueIdx : (state.activePlaybackCueIdx >= 0 ? state.activePlaybackCueIdx : 0);
      if (idx >= 0 && idx < state.cues.length) {
        selectCueAndMoveWave(idx, { scrollTable: true, autoPlay: true });
      }
    });
    $('playbackRateSelect').addEventListener('change', () => {
      const rate = parseFloat($('playbackRateSelect').value) || 1.0;
      $('syncAudioEl').playbackRate = rate;
      $('syncVideoEl').playbackRate = rate;
    });
    $('btnToggleMiniVideo').addEventListener('click', () => {
      const vis = $('miniVideoWrap').classList.toggle('visible');
      $('btnToggleMiniVideo').classList.toggle('btn-active', vis);
      requestAnimationFrame(() => { resizeWaveformCanvas(); drawWaveform(); });
    });

    document.querySelectorAll('.zoom-btn').forEach((btn) => {
      btn.addEventListener('click', () => setWaveZoom(parseFloat(btn.dataset.zoom)));
    });

    // Eventos del reproductor sincronizado
    [$('syncAudioEl'), $('syncVideoEl')].forEach((el) => {
      el.addEventListener('play', () => { updatePlayButtonUI(); startPlaybackAnimationLoop(); });
      el.addEventListener('pause', () => {
        if (!state.isScrubbingWave && !el.seeking && (Date.now() - state.lastExplicitSeekMs) > 300) {
          state.cursorSec = Number(el.currentTime) || state.cursorSec;
        }
        updatePlayButtonUI();
        updateTimeReadout();
        drawWaveform();
        schedulePersistSession();
      });
      el.addEventListener('ended', () => { updatePlayButtonUI(); drawWaveform(); });
      el.addEventListener('loadedmetadata', () => {
        if (!state.waveDuration && el.duration) state.waveDuration = el.duration;
        updateTimeReadout();
        drawWaveform();
      });
    });

    // Interacciones del ratón sobre la onda (clic=seek, arrastre=scrub/pan, rueda=zoom)
    const waveWrap = $('waveformWrap');
    const getEventTimeFrac = (clientX) => {
      const rect = waveWrap.getBoundingClientRect();
      const rel = Math.max(0, Math.min(1, (clientX - rect.left) / Math.max(1, rect.width)));
      return state.viewStart + rel * (state.viewEnd - state.viewStart);
    };

    waveWrap.addEventListener('contextmenu', (e) => e.preventDefault());
    waveWrap.addEventListener('mousedown', (e) => {
      if (!state.activeMedia && !state.cues.length) return;
      if (e.button === 2 || e.shiftKey) {
        state.isPanningWave = true;
        state.panOriginX = e.clientX;
        state.panOriginStart = state.viewStart;
        state.panOriginEnd = state.viewEnd;
      } else if (e.button === 0) {
        // Quitar foco de la celda de subtítulo previa para evitar que el navegador bloquee el scroll de la tabla
        if (document.activeElement && document.activeElement.closest && document.activeElement.closest('#subtitleTableWrap')) {
          document.activeElement.blur();
        }
        state.isScrubbingWave = true;
        const dur = state.waveDuration || getSyncMediaPlayer().duration || (state.cues.length ? state.cues[state.cues.length - 1].end : 0);
        seekToSeconds(getEventTimeFrac(e.clientX) * dur, {
          scrollTable: true,
          instantScroll: true,
          nearestOnGap: true,
        });
      }
    });
    window.addEventListener('mousemove', (e) => {
      if (state.isPanningWave) {
        const rect = waveWrap.getBoundingClientRect();
        const dx = (e.clientX - state.panOriginX) / Math.max(1, rect.width);
        const span = state.panOriginEnd - state.panOriginStart;
        let ns = state.panOriginStart - dx * span;
        let ne = ns + span;
        if (ns < 0) { ns = 0; ne = span; }
        if (ne > 1) { ne = 1; ns = 1 - span; }
        state.viewStart = ns;
        state.viewEnd = ne;
        drawWaveform();
      } else if (state.isScrubbingWave) {
        const dur = state.waveDuration || getSyncMediaPlayer().duration || (state.cues.length ? state.cues[state.cues.length - 1].end : 0);
        seekToSeconds(getEventTimeFrac(e.clientX) * dur, {
          scrollTable: true,
          instantScroll: true,
          nearestOnGap: true,
        });
      }
    });
    window.addEventListener('mouseup', () => {
      if (state.isScrubbingWave) schedulePersistSession();
      state.isPanningWave = false;
      state.isScrubbingWave = false;
    });
    waveWrap.addEventListener('wheel', (e) => {
      if (!state.activeMedia) return;
      e.preventDefault();
      const span = state.viewEnd - state.viewStart;
      const factor = e.deltaY < 0 ? 0.72 : 1.38;
      const center = getEventTimeFrac(e.clientX);
      setWaveZoom(span * factor, center);
    }, { passive: false });

    // Barra Buscar / Sustituir
    $('btnToggleFind').addEventListener('click', () => {
      const open = $('findBar').classList.toggle('open');
      if (open) { $('findInput').focus(); $('findInput').select(); }
    });
    $('btnCloseFind').addEventListener('click', () => {
      $('findBar').classList.remove('open');
      state.findMatches = [];
      state.findMatchCursor = -1;
      updateFindMatchRowClasses();
    });
    $('findInput').addEventListener('input', () => runFindInSubtitles(false));
    $('findInput').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); stepFindMatch(e.shiftKey ? -1 : 1); }
    });
    $('btnFindPrev').addEventListener('click', () => stepFindMatch(-1));
    $('btnFindNext').addEventListener('click', () => stepFindMatch(1));
    $('btnReplaceOne').addEventListener('click', replaceCurrentMatch);
    $('btnReplaceAll').addEventListener('click', replaceAllMatches);

    // Página 3: Texto Completo (edición con Undo/Redo, Buscar/Sustituir y sincronización inversa hacia Pestaña 2)
    $('baseNameInput').addEventListener('input', () => schedulePersistSession());
    $('transcriptEditor').addEventListener('input', () => {
      pushFulltextUndoSnapshot(false);
      state.fulltextLastCommittedText = $('transcriptEditor').value;
      state.fulltextUndoBurstMs = Date.now();
      if ($('findBarFulltext').classList.contains('open')) {
        runFindInFulltext({ keepCursor: true, focusEditor: false });
      }
      if (state.cues.length > 0) {
        scheduleReverseSyncFromFullText();
      }
      updateAllCounters();
      schedulePersistSession();
    });
    $('btnUndoFulltext').addEventListener('click', undoFulltext);
    $('btnRedoFulltext').addEventListener('click', redoFulltext);
    $('btnToggleFindFulltext').addEventListener('click', () => {
      const open = $('findBarFulltext').classList.toggle('open');
      if (open) {
        const ta = $('transcriptEditor');
        if (ta && ta.selectionEnd > ta.selectionStart) {
          const sel = ta.value.slice(ta.selectionStart, ta.selectionEnd);
          if (sel.length <= 80 && !sel.includes('\n')) {
            $('findInputFulltext').value = sel;
          }
        }
        $('findInputFulltext').focus();
        $('findInputFulltext').select();
        if ($('findInputFulltext').value) runFindInFulltext({ focusEditor: false });
      } else {
        state.fulltextFindMatches = [];
        state.fulltextFindCursor = -1;
        updateFulltextFindUI();
      }
    });
    $('btnCloseFindFulltext').addEventListener('click', () => {
      $('findBarFulltext').classList.remove('open');
      state.fulltextFindMatches = [];
      state.fulltextFindCursor = -1;
      updateFulltextFindUI();
    });
    $('findInputFulltext').addEventListener('input', () => runFindInFulltext({ focusEditor: false }));
    $('findInputFulltext').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        stepFulltextFindMatch(e.shiftKey ? -1 : 1, false);
      }
    });
    $('replaceInputFulltext').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        replaceCurrentFulltextMatch();
      }
    });
    $('btnFindPrevFulltext').addEventListener('click', () => stepFulltextFindMatch(-1, true));
    $('btnFindNextFulltext').addEventListener('click', () => stepFulltextFindMatch(1, true));
    $('btnReplaceOneFulltext').addEventListener('click', replaceCurrentFulltextMatch);
    $('btnReplaceAllFulltext').addEventListener('click', replaceAllFulltextMatches);
    $('includeTimestampsCheck').addEventListener('change', async () => {
      flushPendingReverseSync();
      try { await apiFetch('/config/update', { method: 'POST', body: JSON.stringify({ whisper_include_timestamps: $('includeTimestampsCheck').checked }) }); } catch {}
      if (state.cues.length > 0) {
        syncFullTextFromCuesIfAllowed();
        schedulePersistSession();
      }
    });
    $('btnCopyTranscript').addEventListener('click', async () => {
      await navigator.clipboard.writeText($('transcriptEditor').value || '');
      toast('Texto completo copiado.', 'info', 2000);
    });
    $('btnSaveTranscript').addEventListener('click', () => exportTxt('transcription', false));
    $('btnSaveTranscriptAs').addEventListener('click', () => exportTxt('transcription', true));

    // Página 4: Prompts & Resumen IA
    $('promptSelect').addEventListener('change', onSelectPromptChange);
    $('promptEditor').addEventListener('input', () => schedulePersistSession());
    $('btnSavePrompt').addEventListener('click', saveCurrentPromptInPlace);
    $('btnNewPrompt').addEventListener('click', () => openPromptNameModal('new'));
    $('btnRenamePrompt').addEventListener('click', () => openPromptNameModal('rename'));
    $('btnDeletePrompt').addEventListener('click', deleteSelectedPrompt);
    $('btnClosePromptName').addEventListener('click', () => $('promptNameModal').classList.remove('open'));
    $('btnCancelPromptName').addEventListener('click', () => $('promptNameModal').classList.remove('open'));
    $('btnConfirmPromptName').addEventListener('click', confirmPromptNameModal);
    $('promptNameInput').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') confirmPromptNameModal();
      if (e.key === 'Escape') $('promptNameModal').classList.remove('open');
    });

    $('tempSlider').addEventListener('input', () => { $('tempValue').textContent = parseFloat($('tempSlider').value).toFixed(1); });
    $('tempSlider').addEventListener('change', async () => {
      try { await apiFetch('/config/update', { method: 'POST', body: JSON.stringify({ ai_temperature: parseFloat($('tempSlider').value) }) }); } catch {}
    });

    $('btnSummarize').addEventListener('click', () => generateSummary(null, false));
    $('btnSummarizeAppend').addEventListener('click', () => generateSummary(null, true));

    $('summaryEditor').addEventListener('input', () => {
      updateAllCounters();
      schedulePersistSession();
    });
    $('btnCopySummary').addEventListener('click', async () => {
      await navigator.clipboard.writeText($('summaryEditor').value || '');
      toast('Resumen copiado.', 'info', 2000);
    });
    $('btnSaveSummary').addEventListener('click', () => exportTxt('summary', false));
    $('btnSaveSummaryAs').addEventListener('click', () => exportTxt('summary', true));
    $('btnClearSummary').addEventListener('click', () => {
      if (!$('summaryEditor').value.trim()) return;
      $('summaryEditor').value = '';
      $('summaryMetaFooter').textContent = '';
      updateAllCounters();
      schedulePersistSession();
    });

    // Modal Ajustes
    $('btnOpenSettings').addEventListener('click', openSettingsModal);
    $('btnCloseSettings').addEventListener('click', () => $('settingsModal').classList.remove('open'));
    $('btnCancelSettings').addEventListener('click', () => $('settingsModal').classList.remove('open'));
    $('btnSaveSettings').addEventListener('click', saveSettingsModal);
    $('cfgAiProvider').addEventListener('change', () => {
      captureCurrentAiDraft();
      renderSelectedAiProviderFields($('cfgAiProvider').value);
    });
    $('cfgAiModelSelect').addEventListener('change', () => {
      const val = $('cfgAiModelSelect').value;
      if (val) {
        $('cfgAiModel').value = val;
        captureCurrentAiDraft();
      }
    });
    $('cfgAiModel').addEventListener('input', () => {
      const val = $('cfgAiModel').value.trim();
      const sel = $('cfgAiModelSelect');
      if (sel && Array.from(sel.options).some((o) => o.value === val)) {
        sel.value = val;
      }
      captureCurrentAiDraft();
    });
    $('btnTestAiProvider').addEventListener('click', testSelectedAiProvider);
    $('btnToggleAiKey').addEventListener('click', () => {
      const inp = $('cfgAiKey');
      const show = inp.type === 'password';
      inp.type = show ? 'text' : 'password';
      $('btnToggleAiKey').textContent = show ? 'Ocultar' : 'Ver';
    });
    $('btnDownloadWhisper').addEventListener('click', downloadSelectedWhisperModel);
    $('btnImportNotasTags').addEventListener('click', async () => {
      try {
        const res = await apiFetch('/config/import-notas-tags', { method: 'POST' });
        state.config = res.config;
        await openSettingsModal();
        updateAiBadge();
        toast(`Importados ${res.imported.length} ajustes desde Notas_Tags.`, 'success');
      } catch (err) {
        toast(`No se pudo importar: ${err.message}`, 'error');
      }
    });
  }

  document.addEventListener('DOMContentLoaded', init);
})();

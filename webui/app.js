// Live Interpreter web UI.
//
// Talks only to the supervisor: it never spawns a process and never decides a
// backend flag. Everything here is state rendering plus commands, which is the
// whole point of moving the session behind an API.

const state = {
  schema: null,
  settings: {},
  flags: {},
  warnings: [],
  audioSources: null,
  capabilities: {},
  logCursor: 0,
  running: false,
  token: "",
};

const $ = (id) => document.getElementById(id);

async function api(method, path, body) {
  const headers = { "Content-Type": "application/json" };
  if (state.token) headers["X-Live-Interpreter-Token"] = state.token;
  const response = await fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let payload = {};
  try {
    payload = await response.json();
  } catch (error) {
    payload = {};
  }
  if (!response.ok) {
    throw new Error(payload.error || `HTTP ${response.status}`);
  }
  return payload;
}

// -- settings ---------------------------------------------------------------
function labelled(engine) {
  return (state.schema && state.schema.engines.labels[engine]) || engine;
}

// The pairing rule lives in session_config and is published through the schema,
// so this frontend does not keep its own copy of it.
function backupOptions(main) {
  const published = state.schema.engines.backup_options || {};
  return published[main] || [];
}

function featureSupported(feature) {
  const entry = (state.schema.features || {})[feature];
  if (!entry) return true;
  return (entry.engines || []).includes(state.settings.asr_engine);
}

function featureHelp(feature) {
  const entry = (state.schema.features || {})[feature];
  if (!entry) return "";
  if (featureSupported(feature)) return "";
  return `当前引擎不支持该功能（仅 ${(entry.engines || []).join("、")} 支持）`;
}

function fillSelect(element, values, selected, label) {
  element.innerHTML = "";
  for (const value of values) {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = label ? label(value) : value;
    if (value === selected) option.selected = true;
    element.appendChild(option);
  }
  element.disabled = values.length === 0;
}

function renderSettings() {
  const s = state.settings;
  fillSelect($("asrEngine"), state.schema.engines.main, s.asr_engine, labelled);

  const backup = backupOptions(s.asr_engine);
  const withNone = ["", ...backup];
  fillSelect($("backupEngine"), withNone, s.asr_backup ? s.asr_backup_engine : "",
    (value) => (value === "" ? "无" : labelled(value)));

  fillSelect($("sourceLanguage"),
    state.schema.settings.find((item) => item.name === "source_language").choices,
    s.source_language);
  fillSelect($("region"), ["beijing", "singapore"], s.aliyun_region);

  $("mtModel").value = s.mt_model || "";
  $("targetLanguage").value = s.target_language || "";
  $("endSilence").value = s.gummy_max_end_silence || "500";
  $("port").value = s.port || "8765";

  const localAvailable = Boolean(state.capabilities.local_engine);
  const wantsLocal = s.asr_engine === "local-asr";
  $("localNotice").classList.toggle("hidden", localAvailable);
  $("localNotice").textContent = localAvailable
    ? "" : (state.capabilities.local_engine_reason || "本地识别运行环境未安装");
  $("installLocal").classList.toggle("hidden", localAvailable || !wantsLocal);

  $("hotwordNote").textContent = wantsLocal
    ? "本地识别不支持 ASR 热词注入（仅影响翻译术语表）"
    : (state.flags.asr_hotwords ? "热词进 ASR 词表 + 术语表" : "热词只进翻译术语表");

  $("translateEnabled").checked = Boolean(s.translate_enabled);
  $("decisionEnabled").checked = Boolean(s.core_name_decision);
  $("chunkEnabled").checked = Boolean(s.chunk_commit);
  $("precisionEnabled").checked = Boolean(s.precision_hotwords);
  $("visualEnabled").checked = Boolean(s.visual_enabled);
  $("backupEnabled").checked = Boolean(s.asr_backup);
  $("backupEnabled").disabled = backup.length === 0;

  for (const [id, feature] of [["decisionEnabled", "decision"],
                               ["chunkEnabled", "chunk_commit"],
                               ["precisionEnabled", "precision_hotwords"],
                               ["visualEnabled", "visual"]]) {
    const box = $(id);
    box.disabled = !featureSupported(feature);
    box.parentElement.title = featureHelp(feature);
  }

  const modes = state.schema.labels.overlay_modes || [];
  fillSelect($("overlayMode"), modes.map((mode) => mode.value), s.overlay_mode,
    (value) => (modes.find((mode) => mode.value === value) || { label: value }).label);
  $("overlayFontSize").value = s.overlay_font_size || 32;
  $("overlayHold").value = s.overlay_hold_seconds || 8;
  $("overlayGeometry").value = s.overlay_geometry || "";
  $("overlayEnabled").checked = Boolean(s.overlay_enabled);

  renderWarnings();
  renderAudioSources();

  $("engineSummary").textContent =
    `${labelled(s.asr_engine)} · ${s.mt_model || "—"}`;
}

function renderWarnings() {
  const list = $("featureWarnings");
  list.innerHTML = "";
  for (const warning of state.warnings || []) {
    const item = document.createElement("li");
    item.textContent = warning;
    list.appendChild(item);
  }
  list.classList.toggle("hidden", (state.warnings || []).length === 0);
}

function renderAudioSources() {
  const select = $("audioDevice");
  const sources = state.audioSources;
  if (!sources) return;
  const entries = [
    { label: sources.loopback.label, value: sources.loopback.value },
    { label: sources.browser.label, value: sources.browser.value },
    ...(sources.apps || []).map((app) => ({
      label: app.playing ? `${app.label} · 播放中` : app.label,
      value: app.value,
    })),
  ];
  const current = state.settings.audio_device || "";
  select.innerHTML = "";
  let matched = false;
  for (const entry of entries) {
    const option = document.createElement("option");
    option.value = entry.value;
    option.textContent = entry.label;
    if (entry.value === current || entry.label === current) {
      option.selected = true;
      matched = true;
    }
    select.appendChild(option);
  }
  if (!matched) {
    // Keep an unknown device visible instead of silently switching the session
    // to whatever happens to be first in the list.
    const option = document.createElement("option");
    option.value = current;
    option.textContent = `${current}（当前设置）`;
    option.selected = true;
    select.appendChild(option);
  }
  const playing = (sources.apps || []).filter((app) => app.playing);
  $("audioNote").textContent = playing.length
    ? `正在播放：${playing.map((app) => app.name).join("、")}`
    : "没有检测到正在播放的应用；可选择系统音频或先让视频出声。";
}

function collectPatch() {
  const backup = $("backupEngine").value;
  return {
    asr_engine: $("asrEngine").value,
    asr_backup_engine: backup,
    asr_backup: Boolean(backup),
    source_language: $("sourceLanguage").value,
    target_language: $("targetLanguage").value,
    mt_model: $("mtModel").value,
    aliyun_region: $("region").value,
    gummy_max_end_silence: $("endSilence").value,
    port: $("port").value,
    audio_device: $("audioDevice").value,
    translate_enabled: $("translateEnabled").checked,
    asr_backup: $("backupEnabled").checked,
    core_name_decision: $("decisionEnabled").checked,
    chunk_commit: $("chunkEnabled").checked,
    precision_hotwords: $("precisionEnabled").checked,
    visual_enabled: $("visualEnabled").checked,
    overlay_mode: $("overlayMode").value,
    overlay_font_size: $("overlayFontSize").value,
    overlay_hold_seconds: $("overlayHold").value,
    overlay_geometry: $("overlayGeometry").value,
    overlay_enabled: $("overlayEnabled").checked,
  };
}

async function saveSettings() {
  try {
    const result = await api("PUT", "/api/settings", collectPatch());
    state.settings = result.settings;
    state.flags = result.flags || {};
    state.warnings = result.warnings || [];
    renderSettings();
    if (result.notes && result.notes.length) {
      appendLog(`[配置] ${result.notes.join("；")}`);
    }
  } catch (error) {
    appendLog(`[配置] 保存失败：${error.message}`);
  }
}

// -- lifecycle --------------------------------------------------------------
async function refreshStatus() {
  try {
    const status = await api("GET", "/api/status");
    state.running = status.state === "running";
    const pill = $("statusPill");
    pill.textContent = state.running
      ? `运行中 · ${status.port || ""}`.trim()
      : "未启动";
    pill.className = `pill ${state.running ? "running" : "idle"}`;
    $("startBtn").disabled = state.running;
    $("stopBtn").disabled = !state.running;
    if (status.last_error) appendLog(`[后端] ${status.last_error}`);
  } catch (error) {
    appendLog(`[状态] ${error.message}`);
  }
}

async function startSession() {
  $("startBtn").disabled = true;
  try {
    await api("POST", "/api/start", collectPatch());
    appendLog("[会话] 已启动");
  } catch (error) {
    appendLog(`[会话] 启动失败：${error.message}`);
  }
  await refreshStatus();
}

async function stopSession() {
  try {
    await api("POST", "/api/stop", {});
    appendLog("[会话] 已停止");
  } catch (error) {
    appendLog(`[会话] 停止失败：${error.message}`);
  }
  await refreshStatus();
}

// -- logs -------------------------------------------------------------------
function appendLog(line) {
  const element = $("logs");
  element.textContent += `${line}\n`;
  element.scrollTop = element.scrollHeight;
}

async function pollLogs() {
  try {
    const payload = await api("GET", `/api/logs?since=${state.logCursor}`);
    for (const line of payload.lines || []) appendLog(line);
    state.logCursor = payload.next ?? state.logCursor;
  } catch (error) {
    /* transient; the next tick retries */
  }
}

// -- subtitles --------------------------------------------------------------
const sessions = new Map();

function renderSubtitles(events) {
  const container = $("subtitles");
  if (!events || !events.length) {
    container.innerHTML = '<p class="muted empty">启动同传后，这里会出现实时字幕。</p>';
    return;
  }
  container.innerHTML = "";
  for (const event of events.slice(-6)) {
    const row = document.createElement("div");
    row.className = "line";
    const source = document.createElement("div");
    source.className = "src";
    source.textContent = event.source || "";
    const translated = document.createElement("div");
    translated.textContent = event.translated || event.translation || "";
    row.append(source, translated);
    container.appendChild(row);
  }
}

async function pollSubtitles() {
  try {
    const payload = await api("GET", "/api/events");
    renderSubtitles(payload.events || []);
  } catch (error) {
    renderSubtitles([]);
  }
}

// -- local engine install ---------------------------------------------------
async function installLocalEngine() {
  $("installLocal").disabled = true;
  $("installProgress").classList.remove("hidden");
  try {
    const response = await fetch("/api/prepare-local-engine", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "X-Live-Interpreter-Token": state.token },
      body: "{}",
    });
    if (!response.ok || !response.body) throw new Error(`HTTP ${response.status}`);
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";
      for (const line of lines) {
        if (!line.trim()) continue;
        let message = {};
        try { message = JSON.parse(line); } catch (error) { continue; }
        if (message.event === "progress") {
          const percent = message.total ? Math.min(100, (100 * message.done) / message.total) : 0;
          $("installBar").style.width = `${percent}%`;
          $("installText").textContent = message.total
            ? `${(message.done / 1e6).toFixed(0)} / ${(message.total / 1e6).toFixed(0)} MB（${percent.toFixed(0)}%）`
            : (message.stage || "准备中…");
        } else if (message.event === "error") {
          $("installText").textContent = `安装失败：${message.message}`;
        } else if (message.event === "done") {
          $("installBar").style.width = "100%";
          $("installText").textContent = "本地识别引擎已就绪。";
          await loadSchema();
        }
      }
    }
  } catch (error) {
    $("installText").textContent = `安装失败：${error.message}`;
  } finally {
    $("installLocal").disabled = false;
  }
}

// -- boot -------------------------------------------------------------------
async function loadSchema() {
  const schema = await api("GET", "/api/schema");
  state.schema = schema;
  state.capabilities = schema.capabilities || {};
  const settings = await api("GET", "/api/settings");
  state.settings = settings.settings;
  state.flags = settings.flags || {};
  state.warnings = settings.warnings || [];
  renderSettings();
}

async function loadAudioSources() {
  try {
    state.audioSources = await api("GET", "/api/audio-sources");
    renderAudioSources();
  } catch (error) {
    appendLog(`[音频] 设备列表加载失败：${error.message}`);
  }
}

async function boot() {
  // The token is injected by the page that the supervisor served; a page from
  // another origin cannot read it.
  const meta = document.querySelector('meta[name="supervisor-token"]');
  state.token = meta ? meta.content : "";

  $("startBtn").addEventListener("click", startSession);
  $("stopBtn").addEventListener("click", stopSession);
  $("installLocal").addEventListener("click", installLocalEngine);
  for (const id of ["asrEngine", "backupEngine", "sourceLanguage", "region"]) {
    $(id).addEventListener("change", async () => {
      if (id === "asrEngine") {
        // Main and backup are exclusive: rebuild the backup list first.
        const backup = backupOptions($("asrEngine").value);
        fillSelect($("backupEngine"), ["", ...backup],
          backup.includes(state.settings.asr_backup_engine) ? state.settings.asr_backup_engine : (backup[0] || ""),
          (value) => (value === "" ? "无" : labelled(value)));
      }
      await saveSettings();
    });
  }
  for (const id of ["mtModel", "targetLanguage", "endSilence", "port",
                    "overlayMode", "overlayFontSize", "overlayHold",
                    "overlayGeometry"]) {
    $(id).addEventListener("change", saveSettings);
  }
  for (const id of ["translateEnabled", "backupEnabled", "decisionEnabled",
                    "chunkEnabled", "precisionEnabled", "visualEnabled",
                    "overlayEnabled"]) {
    $(id).addEventListener("change", saveSettings);
  }
  $("audioDevice").addEventListener("change", saveSettings);
  $("refreshSources").addEventListener("click", () => loadAudioSources());

  try {
    await loadSchema();
    await loadAudioSources();
  } catch (error) {
    appendLog(`[初始化] ${error.message}`);
  }
  await refreshStatus();
  pollLogs();
  pollSubtitles();
  setInterval(pollLogs, 1000);
  setInterval(pollSubtitles, 700);
  setInterval(refreshStatus, 2000);
}

document.addEventListener("DOMContentLoaded", boot);
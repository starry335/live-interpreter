(() => {
  if (window.__liveInterpreterOverlay) {
    window.__liveInterpreterOverlay.destroy();
  }
  document.getElementById("live-interpreter-edge-overlay")?.remove();

  const host = document.createElement("div");
  host.id = "live-interpreter-edge-overlay";
  const shadow = host.attachShadow({ mode: "closed" });
  shadow.innerHTML = `
    <style>
      :host { all: initial; }
      .panel {
        --li-font-size: 16px; --li-source-size: 14px;
        position: fixed; left: 50%; bottom: 7%; z-index: 2147483647;
        width: min(1225px, 94vw); min-width: min(360px, 95vw); min-height: 120px;
        transform: translateX(-50%); box-sizing: border-box;
        color: #f7f8fa; font-family: "Microsoft YaHei UI", "Noto Sans JP", sans-serif;
        letter-spacing: 0; pointer-events: auto; user-select: none;
      }
      .toolbar {
        position: absolute; top: 0; left: 0; right: 0; height: 40px;
        display: flex; align-items: center; gap: 6px; padding: 0 8px;
        box-sizing: border-box; border: 1px solid rgba(255,255,255,.14);
        border-radius: 7px; background: rgba(20,22,25,.92);
        opacity: 0; pointer-events: none; transition: opacity 150ms ease;
      }
      .panel.editing .toolbar { opacity: 1; pointer-events: auto; }
      .drag { flex: 1; height: 100%; display: flex; align-items: center; gap: 7px;
        color: #d8dce2; font-size: 13px; cursor: move; }
      .status { color: #8f97a2; font-size: 11px; }
      button { width: 30px; height: 30px; padding: 0; border: 0; border-radius: 5px;
        color: #d8dce2; background: transparent; font: 14px "Segoe UI"; cursor: pointer; }
      button:hover { background: rgba(255,255,255,.10); }
      button.active { color: #63b58a; }
      button.close:hover { background: rgba(148,61,66,.36); }
      .subtitles { position: absolute; left: 20px; right: 20px; bottom: 0;
        text-align: var(--li-align, center); pointer-events: auto; box-sizing: border-box;
        padding: 10px 18px; border-radius: 12px;
      }
      .subtitles.has-text {
        background-color: var(--li-bg, rgba(26,26,30,.78));
        box-shadow: inset 0 0 0 .5px var(--li-edge, #ffffff1a);
      }
      .subtitles.by-line.has-text { background: none; box-shadow: none; }
      .subtitles.by-line .ink { background: var(--li-bg); border-radius: 5px;
        padding: 0 4px; -webkit-box-decoration-break: clone; box-decoration-break: clone; }
      .subtitles.square, .subtitles.square .ink { border-radius: 0; }
      .source { margin-bottom: 14px; color: var(--li-source, #d0d0d0); font-size: var(--li-source-size); line-height: 1.55;
        white-space: pre-wrap; overflow-wrap: anywhere; text-shadow: 0 1px 3px rgba(0,0,0,.9); }
      .translations { display: flex; flex-direction: column; gap: 9px; }
      .caption-content { font-family: var(--li-font, inherit);
        width: var(--li-layout-width, 100%); margin-left: var(--li-layout-left, 0%);
        transform: scaleX(var(--li-scale, 1)); letter-spacing: var(--li-spacing, 0px); }
      .line { display: grid; color: var(--li-history, #9e9e9e); font-size: var(--li-font-size); font-weight: 400;
        line-height: 1.45; white-space: pre-wrap; overflow-wrap: anywhere; }
      .line.current { color: var(--li-color, #fff); font-weight: 700; }
      .line-bg, .line-stack { grid-area: 1 / 1; min-width: 0; }
      .line-stack { display: grid; }
      .line:not(.current) .line-stack { opacity: var(--li-history-opacity, 1); }
      .paint-layer { grid-area: 1 / 1; min-width: 0; }
      .subtitles.by-line .line-bg .ink { background: var(--li-bg); color: transparent; border-radius: 5px;
        padding: 0 4px; -webkit-box-decoration-break: clone; box-decoration-break: clone; }
      .subtitles.by-line.square .line-bg .ink { border-radius: 0; }
      .underpaint .ink { color: transparent; -webkit-text-stroke: var(--li-rim); text-shadow: 2px 3px 0 #0005; }
      .accent .ink { color: transparent; -webkit-text-stroke: var(--li-stroke); }
      .subtitles.by-line .underpaint .ink,
      .subtitles.by-line .accent .ink,
      .subtitles.by-line .foreground .ink { background: transparent; }
      .glyph { -webkit-text-stroke: 0 transparent; }
      .line.current.use-gradient .glyph { background: linear-gradient(to bottom, #ff7788 0%, #ff7788 30%, #bb7da3 50%, #0aaaf0 100%);
        background-clip: text; -webkit-background-clip: text; color: transparent;
        box-decoration-break: clone; -webkit-box-decoration-break: clone; }
      .line:not(.current).use-gradient .glyph { background: linear-gradient(to bottom, #9e4a54 0%, #9e4a54 30%, #744d65 50%, #066995 100%);
        background-clip: text; -webkit-background-clip: text; color: transparent;
        box-decoration-break: clone; -webkit-box-decoration-break: clone; }
      .empty { color: rgba(220,224,230,.62); font-size: 14px; text-shadow: 0 1px 3px #000; }
      .hidden { display: none !important; }
    </style>
    <section class="panel hidden" aria-live="polite">
      <div class="toolbar">
        <div class="drag"><span>◎</span><span>翻译为：中文</span><span class="status"></span></div>
        <button class="source-toggle" title="显示或隐藏原文">CC</button>
        <button class="lock" title="锁定位置">◇</button>
        <button class="close" title="关闭字幕">×</button>
      </div>
      <div class="subtitles">
        <div class="caption-content">
          <div class="source hidden"></div>
          <div class="translations"><div class="empty">等待声音</div></div>
        </div>
      </div>
    </section>`;

  const panel = shadow.querySelector(".panel");
  const toolbar = shadow.querySelector(".toolbar");
  const dragArea = shadow.querySelector(".drag");
  const status = shadow.querySelector(".status");
  const sourceBox = shadow.querySelector(".source");
  const translations = shadow.querySelector(".translations");
  const sourceToggle = shadow.querySelector(".source-toggle");
  const lockButton = shadow.querySelector(".lock");
  let visible = false;
  let showSource = false;
  let fontSize = 16;
  let holdSeconds = 8;
  let preferences = { followApp: true, fontSize: 16, holdSeconds: 8, showSource: false };
  let appearance = {};
  let locked = false;
  let hideTimer = 0;
  let pollTimer = 0;
  let destroyed = false;

  function applyFontSize(value) {
    fontSize = Math.max(14, Math.min(256, Number(value) || 16));
    panel.style.setProperty("--li-font-size", `${fontSize}px`);
    panel.style.setProperty("--li-source-size", `${Math.max(12, fontSize - 2)}px`);
  }

  function mount() {
    if (destroyed) return;
    const parent = document.fullscreenElement || document.documentElement;
    if (host.parentNode !== parent) parent.appendChild(host);
  }

  function revealControls() {
    panel.classList.add("editing");
    clearTimeout(hideTimer);
    hideTimer = setTimeout(() => panel.classList.remove("editing"), 4000);
  }

  function render(snapshot) {
    appearance = snapshot.appearance || {};
    applyPreferences();
    const color = /^#[0-9a-f]{6}$/i.test(appearance.caption_background) ? appearance.caption_background : "#1a1a1e";
    const opacity = Math.max(0, Math.min(100, appearance.caption_opacity ?? 78));
    panel.style.setProperty("--li-bg", color + Math.round(opacity * 2.55).toString(16).padStart(2, "0"));
    panel.style.setProperty("--li-edge", opacity >= 20 ? "#ffffff1a" : "transparent");
    panel.style.setProperty("--li-align", appearance.caption_align || "center");
    const subtitles = shadow.querySelector(".subtitles");
    subtitles.classList.toggle("square", appearance.caption_corners === "square");
    subtitles.classList.toggle("by-line", appearance.caption_presentation === "lines");
    const gradientCurrent = Boolean(appearance.gradient) && !appearance.caption_ink;
    const gradientHistory = typeof appearance.history_gradient === "boolean"
      ? appearance.history_gradient
      : (Boolean(appearance.gradient) && !appearance.history_ink);
    subtitles.classList.toggle("gradient", gradientCurrent);
    // The backend resolves the face and the accent independently for each preset.
    const ink = appearance.caption_ink || appearance.color || "#ffffff";
    panel.style.setProperty("--li-color", ink);
    const dim = ink.slice(1).match(/../g).map(hex => Math.floor(parseInt(hex, 16) * 0.62));
    const secondary = appearance.caption_ink?.toUpperCase() === "#22212A" ? "#646070" : "#D3D3E2";
    const historyColor = appearance.history_ink || appearance.history_color || (appearance.caption_ink ? secondary : `rgb(${dim.join(",")})`);
    panel.style.setProperty("--li-history", historyColor);
    const historyOpacity = Math.max(0, Math.min(1, 1 - Number(appearance.history_transparency ?? 0) / 100));
    panel.style.setProperty("--li-history-opacity", historyOpacity.toFixed(3));
    panel.style.setProperty("--li-source", appearance.caption_ink ? secondary : "#D0D0D0");
    panel.style.setProperty("--li-font", JSON.stringify(appearance.font || "Microsoft YaHei UI") + ", sans-serif");
    const scale = Math.max(0.5, Math.min(1.8, (appearance.caption_width || 100) / 100));
    panel.style.setProperty("--li-layout-width", (100 / scale) + "%");
    panel.style.setProperty("--li-layout-left", ((100 - 100 / scale) / 2) + "%");
    panel.style.setProperty("--li-scale", scale);
    panel.style.setProperty("--li-spacing", ((appearance.caption_spacing || 0) / scale) + "px");
    const factor = Math.max(0, Math.min(2.5, (appearance.outline_percent ?? 100) / 100));
    const theme = Math.max(1, fontSize * 0.0526);
    const rim = Math.max(0.5, fontSize * 0.0263);
    const hasAccent = typeof appearance.has_accent === "boolean"
      ? appearance.has_accent
      : (appearance.style === "normal" && !appearance.gradient && !appearance.custom_outline);
    const outer = appearance.outer_rim || (appearance.custom_outline ? appearance.stroke : "#08080C");
    const outerStrokePx = 2 * (theme + rim) * factor;
    const accentStrokePx = hasAccent ? 2 * theme * factor : 0;
    const useAccent = hasAccent && accentStrokePx > 0;
    panel.style.setProperty("--li-rim", outerStrokePx > 0 ? `${outerStrokePx.toFixed(2)}px ${outer}` : "0px transparent");
    panel.style.setProperty("--li-stroke", useAccent ? `${accentStrokePx.toFixed(2)}px ${appearance.stroke || outer}` : "0px transparent");
    status.textContent = snapshot.status || "";
    if (snapshot.reconnecting) return;
    const now = Number(snapshot.monotonic_now);
    const maximumLines = fontSize >= 32 ? 3 : 6;
    const events = (Number.isFinite(now) ? snapshot.events || [] : []).filter((item) => {
      if (!item.source && !item.translated) return false;
      const updatedAge = now - Number(item.updated_at || now);
      if (!item.final) return updatedAge < Math.max(20, holdSeconds * 2);
      // A Qwen sentence can keep receiving text after its first final result.
      const finalizedAge = now - Math.max(Number(item.finalized_at || 0), Number(item.updated_at || 0));
      return finalizedAge < holdSeconds;
    }).slice(-maximumLines);
    const translated = events.filter((item) => item.translated && item.translated !== "翻译中...");
    translations.replaceChildren();
    if (!translated.length) {
      const empty = document.createElement("div");
      empty.className = "empty";
      empty.textContent = events.length ? "正在翻译" : "等待声音";
      translations.appendChild(empty);
    } else {
      const separateBg = appearance.caption_presentation === "lines";
      translated.forEach((item, index) => {
        const isCurrent = index === translated.length - 1;
        const useGrad = isCurrent ? gradientCurrent : gradientHistory;
        const line = document.createElement("div");
        line.className = `line${isCurrent ? " current" : ""}${useGrad ? " use-gradient" : ""}`;
        if (separateBg) {
          const bg = document.createElement("div");
          bg.className = "line-bg";
          bg.setAttribute("aria-hidden", "true");
          const bgInk = document.createElement("span");
          bgInk.className = "ink";
          bgInk.textContent = item.translated;
          bg.appendChild(bgInk);
          line.appendChild(bg);
        }
        const stack = document.createElement("div");
        stack.className = "line-stack";
        const glyph = document.createElement("span");
        glyph.className = "glyph";
        glyph.textContent = item.translated;
        // Separate paint layers keep outer rim, member accent, and crisp fill aligned across engines.
        const roles = useAccent ? ["underpaint", "accent", "foreground"] : ["underpaint", "foreground"];
        for (const role of roles) {
          const layer = document.createElement("div");
          layer.className = "paint-layer " + role;
          const ink = document.createElement("span");
          ink.className = "ink";
          if (role !== "foreground") {
            layer.setAttribute("aria-hidden", "true");
            ink.textContent = item.translated;
          } else {
            ink.appendChild(glyph);
          }
          layer.appendChild(ink);
          stack.appendChild(layer);
        }
        line.appendChild(stack);
        translations.appendChild(line);
      });
    }
    const originals = events.filter((item) => item.source).slice(-2).map((item) => item.source);
    const sourceInk = document.createElement("span");
    sourceInk.className = "ink";
    sourceInk.textContent = originals.join("\n");
    sourceBox.replaceChildren(sourceInk);
    subtitles.classList.toggle("has-text", translated.length > 0 || (showSource && originals.length > 0));
    sourceBox.classList.toggle("hidden", !showSource || !originals.length);
  }

  async function poll() {
    if (!visible || destroyed) return;
    try {
      const result = await chrome.runtime.sendMessage({ type: "get-subtitles" });
      if (result?.ok) render(result.data);
      else status.textContent = "本地服务未连接";
    } catch (_error) {
      status.textContent = "本地服务未连接";
    }
    if (visible && !destroyed) pollTimer = setTimeout(poll, 300);
  }

  function applyPreferences() {
    const app = preferences.followApp ? appearance : {};
    showSource = app.show_source ?? preferences.showSource;
    holdSeconds = app.hold_seconds ?? preferences.holdSeconds;
    applyFontSize(app.font_size ?? preferences.fontSize);
    sourceToggle.classList.toggle("active", showSource);
    sourceToggle.disabled = preferences.followApp && app.show_source !== undefined;
    sourceToggle.title = sourceToggle.disabled ? "原文显示跟随主程序" : "显示或隐藏原文";
  }

  async function loadPreferences() {
    const values = await chrome.storage.local.get({ ...preferences, overlayPosition: null });
    for (const key of Object.keys(preferences)) preferences[key] = values[key];
    applyPreferences();
    if (values.overlayPosition) {
      panel.style.left = `${values.overlayPosition.left}px`;
      panel.style.top = `${values.overlayPosition.top}px`;
      panel.style.bottom = "auto";
      panel.style.transform = "none";
    }
  }

  function show() {
    if (destroyed) return;
    visible = true;
    mount();
    panel.classList.remove("hidden");
    clearTimeout(pollTimer);
    loadPreferences();
    poll();
  }

  function hide() {
    visible = false;
    clearTimeout(pollTimer);
    panel.classList.add("hidden");
  }

  function destroy() {
    destroyed = true;
    hide();
    clearTimeout(hideTimer);
    chrome.runtime.onMessage.removeListener(onMessage);
    chrome.storage.onChanged.removeListener(onPreferenceChange);
    document.removeEventListener("fullscreenchange", mount);
    host.remove();
  }

  panel.addEventListener("click", revealControls);
  toolbar.addEventListener("mouseenter", () => clearTimeout(hideTimer));
  toolbar.addEventListener("mouseleave", revealControls);
  sourceToggle.addEventListener("click", async (event) => {
    event.stopPropagation();
    showSource = !showSource;
    sourceToggle.classList.toggle("active", showSource);
    await chrome.storage.local.set({ showSource });
  });
  lockButton.addEventListener("click", (event) => {
    event.stopPropagation();
    locked = !locked;
    lockButton.classList.toggle("active", locked);
    lockButton.textContent = locked ? "◆" : "◇";
  });
  shadow.querySelector(".close").addEventListener("click", (event) => {
    event.stopPropagation();
    chrome.runtime.sendMessage({ type: "stop-current-tab" });
    destroy();
  });

  dragArea.addEventListener("pointerdown", (event) => {
    if (locked) return;
    event.preventDefault();
    dragArea.setPointerCapture(event.pointerId);
    const rect = panel.getBoundingClientRect();
    const offsetX = event.clientX - rect.left;
    const offsetY = event.clientY - rect.top;
    const move = (next) => {
      panel.style.left = `${Math.max(0, next.clientX - offsetX)}px`;
      panel.style.top = `${Math.max(0, next.clientY - offsetY)}px`;
      panel.style.bottom = "auto";
      panel.style.transform = "none";
    };
    const up = async () => {
      dragArea.removeEventListener("pointermove", move);
      const position = { left: panel.offsetLeft, top: panel.offsetTop };
      await chrome.storage.local.set({ overlayPosition: position });
      revealControls();
    };
    dragArea.addEventListener("pointermove", move);
    dragArea.addEventListener("pointerup", up, { once: true });
  });

  function onMessage(message) {
    if (message.type === "li-show") show();
    if (message.type === "li-hide") destroy();
  }
  function onPreferenceChange(changes) {
    for (const key of Object.keys(preferences)) {
      if (changes[key]) preferences[key] = changes[key].newValue;
    }
    applyPreferences();
  }
  chrome.runtime.onMessage.addListener(onMessage);
  chrome.storage.onChanged.addListener(onPreferenceChange);
  document.addEventListener("fullscreenchange", mount);

  window.__liveInterpreterOverlay = { show, hide, destroy };
  show();
})();

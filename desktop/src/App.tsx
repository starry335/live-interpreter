import { useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, CheckCircle2, Loader2 } from "lucide-react";
import { nativeBridge, supervisorApi } from "./api";
import { AppearanceView } from "./components/AppearanceView";
import { AppPickerModal } from "./components/AppPickerModal";
import { AudioEngineView } from "./components/AudioEngineView";
import { HotwordsView } from "./components/HotwordsView";
import { LiveDashboardView } from "./components/LiveDashboardView";
import { LocalInstallModal } from "./components/LocalInstallModal";
import { LogsView } from "./components/LogsView";
import { PricingModal } from "./components/PricingModal";
import { Sidebar } from "./components/Sidebar";
import { TopStatusBar } from "./components/TopStatusBar";
import { TranscriptExportModal } from "./components/TranscriptExportModal";
import type {
  AnalyzedHotwordItem,
  ApiKeyStatus,
  AppMeta,
  AppSettings,
  AudioSources,
  AudioTestResult,
  HotwordEntry,
  HotwordSections,
  HotwordTaxonomyOption,
  LiveSubtitleEvent,
  LocalInstallState,
  LogEntry,
  NavTab,
  RunningAudioApp,
  SessionSchema,
  SubtitleAppearance,
  SupervisorStatus,
  ThemePreference,
} from "./types";

interface ToastMessage {
  id: number;
  text: string;
  kind: "info" | "error";
}

export default function App() {
  const [selectedTab, setSelectedTab] = useState<NavTab>("live");
  const [theme, setTheme] = useState<ThemePreference>(() => {
    const saved = localStorage.getItem("li-theme");
    return saved === "light" || saved === "dark" ? saved : "system";
  });

  const [bootError, setBootError] = useState<string>("");
  const [meta, setMeta] = useState<AppMeta | null>(null);
  const [schema, setSchema] = useState<SessionSchema | null>(null);
  const [settings, setSettings] = useState<AppSettings | null>(null);
  const [appearance, setAppearance] = useState<SubtitleAppearance | null>(null);
  const [apiKeyStatus, setApiKeyStatus] = useState<ApiKeyStatus>({
    configured: false,
    storage: "none",
  });
  const [audioSources, setAudioSources] = useState<AudioSources>({
    loopback: { label: "默认电脑声音", value: "__wasapi_loopback__" },
    devices: [],
    apps: [],
  });
  const [status, setStatus] = useState<SupervisorStatus>({
    service: "live-interpreter-supervisor",
    api_version: 1,
    state: "idle",
    pid: null,
    port: "",
    uptime_s: 0,
    last_error: "",
    engine: "",
    backup_engine: "",
    preview_running: false,
    api_key_configured: false,
  });

  const [backendStatusText, setBackendStatusText] = useState("未启动");
  const [liveEvents, setLiveEvents] = useState<LiveSubtitleEvent[]>([]);
  const [logs, setLogs] = useState<LogEntry[]>([]);
  const logCursorRef = useRef<number>(0);

  const [hotwordSource, setHotwordSource] = useState("");
  const [hotwordSections, setHotwordSections] = useState<HotwordSections>({
    hotwords: "",
    aliases: "",
    candidates: "",
    asr: "",
    "asr-warm": "",
    forbidden: "",
  });
  const [hotwordEntries, setHotwordEntries] = useState<HotwordEntry[]>([]);
  const [hotwordKinds, setHotwordKinds] = useState<HotwordTaxonomyOption[]>([]);
  const [hotwordTiers, setHotwordTiers] = useState<HotwordTaxonomyOption[]>([]);

  const [isBusy, setIsBusy] = useState(false);
  const [isTestingAudio, setIsTestingAudio] = useState(false);
  const [audioTestResult, setAudioTestResult] = useState<AudioTestResult | null>(
    null
  );
  const [localInstall, setLocalInstall] = useState<LocalInstallState>({
    isDownloading: false,
    progress: 0,
    message: "",
    isReady: false,
    error: false,
  });

  const [showAppPicker, setShowAppPicker] = useState(false);
  const [showPricing, setShowPricing] = useState(false);
  const [showExportTranscript, setShowExportTranscript] = useState(false);
  const [localModalMode, setLocalModalMode] = useState<"notice" | "install" | null>(
    null
  );
  const [toast, setToast] = useState<ToastMessage | null>(null);

  const settingsTimerRef = useRef<number | null>(null);
  const appearanceTimerRef = useRef<number | null>(null);
  const pendingSettingsRef = useRef<Partial<AppSettings>>({});
  const pendingAppearanceRef = useRef<Partial<SubtitleAppearance>>({});
  const settingsSeqRef = useRef<number>(0);
  const appearanceSeqRef = useRef<number>(0);

  const showToast = useCallback((text: string, kind: "info" | "error" = "info") => {
    const id = Date.now();
    setToast({ id, text, kind });
    window.setTimeout(() => {
      setToast((prev) => (prev && prev.id === id ? null : prev));
    }, 3600);
  }, []);

  // Theme application
  useEffect(() => {
    localStorage.setItem("li-theme", theme);
    const apply = () => {
      const dark =
        theme === "dark" ||
        (theme === "system" &&
          window.matchMedia("(prefers-color-scheme: dark)").matches);
      document.documentElement.dataset.theme = dark ? "dark" : "light";
    };
    apply();
    if (theme === "system") {
      const mq = window.matchMedia("(prefers-color-scheme: dark)");
      mq.addEventListener("change", apply);
      return () => mq.removeEventListener("change", apply);
    }
  }, [theme]);

  const refreshAudioSources = useCallback(async () => {
    try {
      const src = await supervisorApi.audioSources();
      setAudioSources(src);
    } catch (err) {
      showToast(String((err as Error).message || err), "error");
    }
  }, [showToast]);

  const applyHotwordsPayload = useCallback(
    (hw: {
      source: string;
      sections: HotwordSections;
      entries?: HotwordEntry[];
      taxonomy_kinds?: HotwordTaxonomyOption[];
      taxonomy_tiers?: HotwordTaxonomyOption[];
    }) => {
      setHotwordSource(hw.source);
      setHotwordSections({
        hotwords: hw.sections.hotwords ?? "",
        aliases: hw.sections.aliases ?? "",
        candidates: hw.sections.candidates ?? "",
        asr: hw.sections.asr ?? "",
        "asr-warm": hw.sections["asr-warm"] ?? "",
        forbidden: hw.sections.forbidden ?? "",
      });
      setHotwordEntries(hw.entries ?? []);
      if (hw.taxonomy_kinds) setHotwordKinds(hw.taxonomy_kinds);
      if (hw.taxonomy_tiers) setHotwordTiers(hw.taxonomy_tiers);
    },
    []
  );

  const refreshHotwords = useCallback(async () => {
    try {
      const hw = await supervisorApi.hotwords();
      applyHotwordsPayload(hw);
    } catch (err) {
      showToast(String((err as Error).message || err), "error");
    }
  }, [applyHotwordsPayload, showToast]);

  const refreshCapabilities = useCallback(async () => {
    try {
      const [m, sc] = await Promise.all([
        supervisorApi.meta(),
        supervisorApi.schema(),
      ]);
      setMeta(m);
      setSchema(sc);
      if (sc.capabilities.local_engine) {
        setLocalInstall((prev) => ({ ...prev, isReady: true }));
      }
    } catch {
      // ignore transient error
    }
  }, []);

  // Initial bootstrap with retry while sidecar finishes binding
  useEffect(() => {
    let cancelled = false;
    async function bootstrap() {
      let lastErr = "";
      for (let attempt = 0; attempt < 25; attempt++) {
        if (cancelled) return;
        try {
          const [m, sc, st, app, keySt, supSt, hw] = await Promise.all([
            supervisorApi.meta(),
            supervisorApi.schema(),
            supervisorApi.settings(),
            supervisorApi.appearance(),
            supervisorApi.apiKeyStatus(),
            supervisorApi.status(),
            supervisorApi.hotwords(),
          ]);
          if (cancelled) return;
          setMeta(m);
          setSchema(sc);
          setSettings(st.settings);
          setAppearance(app);
          setApiKeyStatus(keySt);
          setStatus(supSt);
          applyHotwordsPayload(hw);
          if (sc.capabilities.local_engine) {
            setLocalInstall((prev) => ({ ...prev, isReady: true }));
          }
          setBootError("");
          // Load audio devices/icons asynchronously so slow drivers never stall first paint.
          void supervisorApi
            .audioSources()
            .then((src) => {
              if (!cancelled) setAudioSources(src);
            })
            .catch(() => {
              // ignore transient startup probe error
            });
          return;
        } catch (err) {
          lastErr = String((err as Error).message || err);
          await new Promise((r) => setTimeout(r, 350));
        }
      }
      if (!cancelled) {
        setBootError(`无法连接本地同传后台服务：${lastErr}`);
      }
    }
    bootstrap();
    return () => {
      cancelled = true;
    };
  }, []);

  // Poll status & logs
  useEffect(() => {
    if (!meta) return;
    let active = true;
    const poll = async () => {
      try {
        const [st, logRes] = await Promise.all([
          supervisorApi.status(),
          supervisorApi.logs(logCursorRef.current),
        ]);
        if (!active) return;
        setStatus(st);
        if (st.state === "idle") {
          setBackendStatusText(st.last_error || "未启动");
        }
        if (logRes.entries && logRes.entries.length > 0) {
          logCursorRef.current = logRes.next;
          setLogs((prev) => {
            const merged = [...prev, ...logRes.entries];
            return merged.length > 1500 ? merged.slice(-1500) : merged;
          });
        }
      } catch {
        // ignore transient poll error
      }
    };
    poll();
    const timer = window.setInterval(poll, 1000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [meta]);

  // Poll live subtitle /events while running
  useEffect(() => {
    if (status.state !== "running") return;
    let active = true;
    const pollEvents = async () => {
      try {
        const payload = await supervisorApi.events();
        if (!active) return;
        if (payload.status) {
          setBackendStatusText(payload.status);
        }
        if (Array.isArray(payload.events)) {
          setLiveEvents(payload.events.slice(-30));
        }
      } catch {
        // ignore transient error
      }
    };
    pollEvents();
    const timer = window.setInterval(pollEvents, 380);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [status.state]);

  const flushPendingSettings = useCallback(async () => {
    if (settingsTimerRef.current !== null) {
      window.clearTimeout(settingsTimerRef.current);
      settingsTimerRef.current = null;
    }
    const toSend = pendingSettingsRef.current;
    pendingSettingsRef.current = {};
    if (Object.keys(toSend).length === 0) return;
    const reqSeq = ++settingsSeqRef.current;
    try {
      const res = await supervisorApi.updateSettings(toSend);
      if (
        reqSeq === settingsSeqRef.current &&
        Object.keys(pendingSettingsRef.current).length === 0
      ) {
        setSettings(res.settings);
      }
      if (
        res.appearance &&
        Object.keys(pendingAppearanceRef.current).length === 0 &&
        appearanceTimerRef.current === null
      ) {
        setAppearance(res.appearance);
      }
      if (res.notes && res.notes.length > 0) {
        showToast(res.notes[0], "info");
      }
      // Show concise notice when switching main engine to local-asr,
      // or offer install if local runtime/weights are missing.
      const switchedMainToLocal =
        "asr_engine" in toSend && res.settings.asr_engine === "local-asr";
      const wantsLocal =
        res.settings.asr_engine === "local-asr" ||
        (res.settings.asr_backup &&
          res.settings.asr_backup_engine === "local-asr");
      if (switchedMainToLocal && schema) {
        if (!schema.capabilities.local_engine && !localInstall.isDownloading) {
          setLocalModalMode("install");
        } else {
          setLocalModalMode("notice");
        }
      } else if (
        wantsLocal &&
        schema &&
        !schema.capabilities.local_engine &&
        !localInstall.isDownloading &&
        ("asr_backup_engine" in toSend || "asr_backup" in toSend)
      ) {
        setLocalModalMode("install");
      }
    } catch (err) {
      showToast(String((err as Error).message || err), "error");
      try {
        const fresh = await supervisorApi.settings();
        if (reqSeq === settingsSeqRef.current) {
          setSettings(fresh.settings);
        }
      } catch {
        // ignore
      }
    }
  }, [schema, localInstall.isDownloading, showToast]);

  const flushPendingAppearance = useCallback(async () => {
    if (appearanceTimerRef.current !== null) {
      window.clearTimeout(appearanceTimerRef.current);
      appearanceTimerRef.current = null;
    }
    const toSend = pendingAppearanceRef.current;
    pendingAppearanceRef.current = {};
    if (Object.keys(toSend).length === 0) return;
    const reqSeq = ++appearanceSeqRef.current;
    try {
      const res = await supervisorApi.updateAppearance(toSend);
      if (
        reqSeq === appearanceSeqRef.current &&
        Object.keys(pendingAppearanceRef.current).length === 0
      ) {
        setAppearance(res.appearance);
      }
      if (
        Object.keys(pendingSettingsRef.current).length === 0 &&
        settingsTimerRef.current === null
      ) {
        setSettings(res.settings);
      }
    } catch (err) {
      showToast(String((err as Error).message || err), "error");
    }
  }, [showToast]);

  // Debounced settings save
  const patchSettings = useCallback(
    (patch: Partial<AppSettings>, immediate = false) => {
      setSettings((prev) => (prev ? { ...prev, ...patch } : prev));
      pendingSettingsRef.current = { ...pendingSettingsRef.current, ...patch };
      if (settingsTimerRef.current !== null) {
        window.clearTimeout(settingsTimerRef.current);
        settingsTimerRef.current = null;
      }
      if (immediate) {
        return flushPendingSettings();
      }
      settingsTimerRef.current = window.setTimeout(() => {
        settingsTimerRef.current = null;
        void flushPendingSettings();
      }, 160);
      return Promise.resolve();
    },
    [flushPendingSettings]
  );

  // Debounced appearance live update
  const patchAppearance = useCallback(
    (patch: Partial<SubtitleAppearance>) => {
      setAppearance((prev) => (prev ? { ...prev, ...patch } : prev));
      pendingAppearanceRef.current = { ...pendingAppearanceRef.current, ...patch };
      if (appearanceTimerRef.current !== null) {
        window.clearTimeout(appearanceTimerRef.current);
      }
      appearanceTimerRef.current = window.setTimeout(() => {
        appearanceTimerRef.current = null;
        void flushPendingAppearance();
      }, 110);
    },
    [flushPendingAppearance]
  );

  const handleResetAppearance = async () => {
    if (appearanceTimerRef.current !== null) {
      window.clearTimeout(appearanceTimerRef.current);
      appearanceTimerRef.current = null;
    }
    if (settingsTimerRef.current !== null) {
      window.clearTimeout(settingsTimerRef.current);
      settingsTimerRef.current = null;
    }
    pendingAppearanceRef.current = {};
    pendingSettingsRef.current = {};
    const appSeq = ++appearanceSeqRef.current;
    const setSeq = ++settingsSeqRef.current;
    try {
      const res = await supervisorApi.resetAppearance();
      if (appSeq === appearanceSeqRef.current) setAppearance(res.appearance);
      if (setSeq === settingsSeqRef.current) setSettings(res.settings);
      showToast("已恢复默认字幕外观");
    } catch (err) {
      showToast(String((err as Error).message || err), "error");
    }
  };

  const handleSaveApiKey = async (key: string) => {
    try {
      const next = await supervisorApi.saveApiKey(key);
      setApiKeyStatus(next);
      showToast(key.trim() ? "API Key 已加密保存" : "已清除已保存的 API Key");
    } catch (err) {
      showToast(String((err as Error).message || err), "error");
    }
  };

  const handleToggleSession = async () => {
    if (!settings || !schema) return;
    setIsBusy(true);
    try {
      if (status.state === "running") {
        const st = await supervisorApi.stop();
        setStatus(st);
        setBackendStatusText("已停止");
        showToast("同传已停止");
      } else {
        await Promise.all([flushPendingSettings(), flushPendingAppearance()]);
        const wantsLocal =
          settings.asr_engine === "local-asr" ||
          (settings.asr_backup && settings.asr_backup_engine === "local-asr");
        if (wantsLocal && !schema.capabilities.local_engine) {
          setLocalModalMode("install");
          return;
        }
        setLiveEvents([]);
        setBackendStatusText("启动中…");
        const st = await supervisorApi.start();
        setStatus(st);
        showToast(`已启动同传（${st.engine || settings.asr_engine} / ${st.mt_model || settings.mt_model}）`);
      }
    } catch (err) {
      showToast(String((err as Error).message || err), "error");
      setBackendStatusText("启动失败");
    } finally {
      setIsBusy(false);
    }
  };

  const handleTogglePreview = async () => {
    try {
      await Promise.all([flushPendingSettings(), flushPendingAppearance()]);
      const res = await supervisorApi.previewOverlay("toggle");
      setStatus((prev) => ({ ...prev, preview_running: res.running }));
      showToast(res.running ? "已打开透明字幕预览窗" : "已关闭字幕预览窗");
    } catch (err) {
      showToast(String((err as Error).message || err), "error");
    }
  };

  const handleCopyObsUrl = async () => {
    if (!settings) return;
    const port = Number(settings.port) || 8765;
    const url = `http://127.0.0.1:${port}/overlay`;
    await nativeBridge.copyText(url);
    showToast(`已复制 OBS 透明浏览器源：${url}`);
  };

  const handleTestAudio = async () => {
    if (!settings || isTestingAudio) return;
    setIsTestingAudio(true);
    setAudioTestResult({
      ok: false,
      active: null,
      summary: "正在采样 3 秒音频…",
    });
    try {
      await flushPendingSettings();
      const res = await supervisorApi.testAudio(settings.audio_device);
      setAudioTestResult(res);
    } catch (err) {
      setAudioTestResult({
        ok: false,
        active: false,
        summary: String((err as Error).message || err),
      });
    } finally {
      setIsTestingAudio(false);
    }
  };

  const handleStartLocalInstall = async () => {
    setLocalModalMode(null);
    if (localInstall.isDownloading) return;
    setLocalInstall({
      isDownloading: true,
      progress: 0,
      message: "正在准备安装…",
      isReady: false,
      error: false,
    });
    let sawError = false;
    let sawDone = false;
    try {
      await supervisorApi.streamPrepareLocalEngine((ev) => {
        const type = String(ev.event || "");
        if (type === "progress") {
          const done = Number(ev.done || 0);
          const total = Number(ev.total || 1);
          const ratio = Math.min(1, done / Math.max(1, total));
          const msg =
            total <= 1
              ? String(ev.stage || "正在解析依赖…")
              : `${(done / 1_000_000).toFixed(0)} / ${(total / 1_000_000).toFixed(0)} MB（${Math.round(ratio * 100)}%）`;
          setLocalInstall({
            isDownloading: true,
            progress: ratio,
            message: msg,
            isReady: false,
            error: false,
          });
        } else if (type === "error") {
          sawError = true;
          setLocalInstall({
            isDownloading: false,
            progress: 0,
            message: String(ev.message || "安装失败，可重试续传。"),
            isReady: false,
            error: true,
          });
        } else if (type === "done") {
          sawDone = true;
          setLocalInstall({
            isDownloading: false,
            progress: 1,
            message: "本地识别引擎已就绪。",
            isReady: true,
            error: false,
          });
        }
      });
      await refreshCapabilities();
      if (sawDone && !sawError) {
        setLocalInstall((prev) => ({
          ...prev,
          isDownloading: false,
          progress: 1,
          isReady: true,
          message: "本地识别引擎已就绪。",
        }));
        showToast("本地识别引擎已安装完成");
      } else if (!sawError) {
        setLocalInstall({
          isDownloading: false,
          progress: 0,
          message: "安装流提前中断，请重试（支持断点续传）。",
          isReady: false,
          error: true,
        });
      }
    } catch (err) {
      setLocalInstall({
        isDownloading: false,
        progress: 0,
        message: String((err as Error).message || err),
        isReady: false,
        error: true,
      });
    }
  };

  const handleSelectApp = (app: RunningAudioApp) => {
    void patchSettings({ audio_device: app.label }, true);
    showToast(`已选择单应用音频：${app.name} (PID ${app.pid})`);
  };

  const handleChooseExternalHotwords = async () => {
    const picked = await nativeBridge.pickHotwordsFile(meta?.app_data_dir);
    if (picked) {
      await patchSettings({ hotwords: picked }, true);
      await refreshHotwords();
      showToast(`已选择外部热词表`);
    }
  };

  const handleClearExternalHotwords = async () => {
    try {
      const hw = await supervisorApi.clearHotwords();
      applyHotwordsPayload(hw);
      setSettings((prev) => (prev ? { ...prev, hotwords: "" } : prev));
      showToast(
        hw.reloaded
          ? "已恢复内置热词分组并实时重载"
          : "已恢复使用内置热词分组"
      );
    } catch (err) {
      showToast(String((err as Error).message || err), "error");
    }
  };

  const handleSaveCustomHotwords = async (
    sectionsOverride?: HotwordSections,
    taxonomyUpdates?: Array<Record<string, unknown>>
  ) => {
    try {
      const hw = await supervisorApi.saveHotwords(
        sectionsOverride ?? hotwordSections,
        taxonomyUpdates
      );
      applyHotwordsPayload(hw);
      setSettings((prev) => (prev ? { ...prev, hotwords: hw.source } : prev));
      showToast(
        hw.reloaded ? "热词与词性已保存并实时生效" : "个人热词表与词性已保存"
      );
    } catch (err) {
      showToast(String((err as Error).message || err), "error");
    }
  };

  const handleAnalyzeHotwords = async (
    terms: string,
    contextHint?: string
  ): Promise<AnalyzedHotwordItem[]> => {
    const res = await supervisorApi.analyzeHotwords(terms, contextHint);
    return res.items || [];
  };

  const handleCommitHotwords = async (items: AnalyzedHotwordItem[]) => {
    const hw = await supervisorApi.commitHotwords(items);
    applyHotwordsPayload(hw);
    setSettings((prev) => (prev ? { ...prev, hotwords: hw.source } : prev));
    const summary = `已入库（新增 ${hw.added ?? 0}、更新 ${hw.updated ?? 0}）`;
    showToast(hw.reloaded ? `${summary}，已实时重载生效` : summary);
  };

  const handleChooseWorkDir = async () => {
    const picked = await nativeBridge.pickDirectory(meta?.work_dir);
    if (picked) {
      patchSettings({ work_dir: picked }, true);
      setMeta((prev) => (prev ? { ...prev, work_dir: picked } : prev));
      showToast("已更新运行工作目录");
    }
  };

  const handleCopyAllLogs = async () => {
    const text = logs
      .map((entry) => `[${entry.timestamp}] ${entry.message}`)
      .join("\n");
    await nativeBridge.copyText(text);
    showToast(`已复制 ${logs.length} 条运行日志`);
  };

  const handleClearLogs = async () => {
    try {
      await supervisorApi.clearLogs();
      setLogs([]);
    } catch {
      setLogs([]);
    }
  };

  // Loading / Error Shell
  if (!meta || !schema || !settings || !appearance) {
    return (
      <div className="flex h-full w-full flex-col items-center justify-center gap-3 p-6">
        {bootError ? (
          <>
            <AlertCircle className="h-9 w-9 text-red-500" />
            <div className="text-[14px] font-semibold">无法启动同传服务</div>
            <div
              className="max-w-[480px] text-center text-[12.5px]"
              style={{ color: "var(--text-secondary)" }}
            >
              {bootError}
            </div>
          </>
        ) : (
          <>
            <div className="mewtype-brand-badge flex h-12 w-12 items-center justify-center rounded-2xl shadow-md">
              <Loader2 className="h-6 w-6 animate-spin text-white" />
            </div>
            <div className="text-[14px] font-semibold">Live Interpreter</div>
            <div className="text-[12px]" style={{ color: "var(--text-secondary)" }}>
              正在连接本地同传控制服务…
            </div>
          </>
        )}
      </div>
    );
  }

  const isRunning = status.state === "running";
  const activeEngine = (isRunning && status.engine) || settings.asr_engine;
  const activeMtModel = (isRunning && status.mt_model) || settings.mt_model;
  const activeAudioDevice = (isRunning && status.audio_device) || settings.audio_device;
  const currentEngineLabel = schema.engines.labels[activeEngine] || activeEngine;

  return (
    <div className="flex h-full w-full overflow-hidden">
      <Sidebar
        selectedTab={selectedTab}
        onSelectTab={setSelectedTab}
        platform={meta.platform}
        appVersion={meta.app_version}
        isRunning={isRunning}
        engineLabel={currentEngineLabel}
        logCount={logs.length}
        theme={theme}
        onChangeTheme={setTheme}
      />

      <main className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <TopStatusBar
          selectedTab={selectedTab}
          audioDevice={activeAudioDevice}
          asrEngine={activeEngine}
          mtModel={activeMtModel}
          isRunning={isRunning}
          isBusy={isBusy}
          isPreviewRunning={status.preview_running}
          onTogglePreview={handleTogglePreview}
          onCopyObsUrl={handleCopyObsUrl}
          onToggleSession={handleToggleSession}
        />

        <div className="min-h-0 flex-1 overflow-hidden">
          {selectedTab === "live" && (
            <LiveDashboardView
              settings={settings}
              platform={meta.platform}
              isRunning={isRunning}
              backendStatus={backendStatusText}
              events={liveEvents}
              apiKeyConfigured={apiKeyStatus.configured}
              onOpenAppPicker={() => {
                void refreshAudioSources();
                setShowAppPicker(true);
              }}
              onOpenWebSubtitles={() => {
                const port = Number(settings.port) || 8765;
                void nativeBridge.openUrl(`http://127.0.0.1:${port}`);
              }}
              onOpenExportTranscript={() => setShowExportTranscript(true)}
              onGoToAudioTab={() => setSelectedTab("audio")}
              onToggleShowSource={(enabled) => {
                void patchSettings({ overlay_show_source: enabled }, true);
                showToast(
                  enabled ? "已开启同时显示日文原文" : "已关闭日文显示（仅显示中文）"
                );
              }}
            />
          )}

          {selectedTab === "audio" && (
            <AudioEngineView
              meta={meta}
              schema={schema}
              settings={settings}
              audioSources={audioSources}
              apiKeyStatus={apiKeyStatus}
              isTestingAudio={isTestingAudio}
              audioTestResult={audioTestResult}
              localInstall={localInstall}
              onPatchSettings={(p) => patchSettings(p)}
              onSaveApiKey={handleSaveApiKey}
              onOpenAppPicker={() => {
                void refreshAudioSources();
                setShowAppPicker(true);
              }}
              onRefreshAudio={() => void refreshAudioSources()}
              onTestAudio={() => void handleTestAudio()}
              onOpenPricing={() => setShowPricing(true)}
              onTriggerLocalInstall={() => setLocalModalMode("install")}
            />
          )}

          {selectedTab === "appearance" && (
            <AppearanceView
              meta={meta}
              settings={settings}
              appearance={appearance}
              onPatchSettings={(p) =>
                patchSettings(p, "overlay_show_source" in p)
              }
              onPatchAppearance={patchAppearance}
              onResetAppearance={() => void handleResetAppearance()}
            />
          )}

          {selectedTab === "hotwords" && (
            <HotwordsView
              settings={settings}
              isRunning={isRunning}
              apiKeyConfigured={apiKeyStatus.configured}
              source={hotwordSource}
              sections={hotwordSections}
              entries={hotwordEntries}
              taxonomyKinds={hotwordKinds}
              taxonomyTiers={hotwordTiers}
              onPatchSettings={(p) => patchSettings(p)}
              onChangeSection={(sec, val) =>
                setHotwordSections((prev) => ({ ...prev, [sec]: val }))
              }
              onChooseFile={() => void handleChooseExternalHotwords()}
              onClearExternal={() => void handleClearExternalHotwords()}
              onReload={() => void refreshHotwords()}
              onSaveCustom={(secOverride, taxUpdates) =>
                handleSaveCustomHotwords(secOverride, taxUpdates)
              }
              onAnalyzeHotwords={handleAnalyzeHotwords}
              onCommitHotwords={handleCommitHotwords}
            />
          )}

          {selectedTab === "logs" && (
            <LogsView
              logs={logs}
              workDir={settings.work_dir || meta.work_dir}
              onChooseWorkDir={() => void handleChooseWorkDir()}
              onOpenWorkDir={() =>
                void nativeBridge.openPath(settings.work_dir || meta.work_dir)
              }
              onExportTranscript={() => setShowExportTranscript(true)}
              onCopyAll={() => void handleCopyAllLogs()}
              onClearLogs={() => void handleClearLogs()}
            />
          )}
        </div>
      </main>

      {/* Modals */}
      <AppPickerModal
        open={showAppPicker}
        platform={meta.platform}
        apps={audioSources.apps}
        error={audioSources.error}
        onRefresh={() => void refreshAudioSources()}
        onSelect={handleSelectApp}
        onClose={() => setShowAppPicker(false)}
      />

      <PricingModal
        open={showPricing}
        rows={meta.mt_prices}
        asrRows={meta.asr_prices ?? []}
        currentModel={settings.mt_model}
        pricingUrl={meta.pricing_url}
        isRunning={isRunning}
        onOpenOfficial={() => void nativeBridge.openUrl(meta.pricing_url)}
        onSelectModel={(model) => {
          patchSettings({ mt_model: model }, true);
          showToast(`已切换翻译模型为：${model}`);
        }}
        onClose={() => setShowPricing(false)}
      />

      <LocalInstallModal
        open={localModalMode !== null}
        mode={localModalMode ?? "notice"}
        onConfirmInstall={() => void handleStartLocalInstall()}
        onClose={() => setLocalModalMode(null)}
      />

      <TranscriptExportModal
        open={showExportTranscript}
        platform={meta.platform}
        onClose={() => setShowExportTranscript(false)}
        onNotify={(msg, kind) => showToast(msg, kind)}
      />

      {/* Toast Notification */}
      {toast && (
        <div
          className="fixed right-5 bottom-5 z-50 flex max-w-[420px] items-center gap-2 rounded-xl border px-3.5 py-2.5 text-[12.5px] font-medium shadow-lg backdrop-blur-md"
          style={{
            backgroundColor: "var(--bg-card)",
            borderColor:
              toast.kind === "error"
                ? "rgba(239, 68, 68, 0.45)"
                : "var(--border-strong)",
            color:
              toast.kind === "error" ? "var(--danger)" : "var(--text-primary)",
          }}
        >
          {toast.kind === "error" ? (
            <AlertCircle className="h-4 w-4 shrink-0 text-red-500" />
          ) : (
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
          )}
          <span className="truncate">{toast.text}</span>
        </div>
      )}
    </div>
  );
}

import { useEffect, useState } from "react";
import {
  AlertTriangle,
  AudioWaveform,
  CheckCircle2,
  Cpu,
  KeyRound,
  Loader2,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import type {
  ApiKeyStatus,
  AppMeta,
  AppSettings,
  AudioSources,
  AudioTestResult,
  LocalInstallState,
  SessionSchema,
} from "../types";

interface AudioEngineViewProps {
  meta: AppMeta;
  schema: SessionSchema;
  settings: AppSettings;
  audioSources: AudioSources;
  apiKeyStatus: ApiKeyStatus;
  isTestingAudio: boolean;
  audioTestResult: AudioTestResult | null;
  localInstall: LocalInstallState;
  onPatchSettings: (patch: Partial<AppSettings>) => void;
  onSaveApiKey: (key: string) => Promise<void>;
  onOpenAppPicker: () => void;
  onRefreshAudio: () => void;
  onTestAudio: () => void;
  onOpenPricing: () => void;
  onTriggerLocalInstall: () => void;
}

const SOURCE_LANGS = ["ja", "auto", "en", "zh", "ko", "yue"];
const REGIONS = ["beijing", "singapore"];

export function AudioEngineView({
  meta,
  schema,
  settings,
  audioSources,
  apiKeyStatus,
  isTestingAudio,
  audioTestResult,
  localInstall,
  onPatchSettings,
  onSaveApiKey,
  onOpenAppPicker,
  onRefreshAudio,
  onTestAudio,
  onOpenPricing,
  onTriggerLocalInstall,
}: AudioEngineViewProps) {
  const [apiKeyDraft, setApiKeyDraft] = useState("");
  const [savingKey, setSavingKey] = useState(false);
  const [silenceDraft, setSilenceDraft] = useState(settings.gummy_max_end_silence);
  useEffect(() => {
    setSilenceDraft(settings.gummy_max_end_silence);
  }, [settings.gummy_max_end_silence]);
  const commitSilence = () => {
    const parsed = Number.parseInt(silenceDraft.trim(), 10);
    const clamped = Number.isFinite(parsed) ? Math.min(6000, Math.max(200, parsed)) : 500;
    const next = String(clamped);
    setSilenceDraft(next);
    if (next !== settings.gummy_max_end_silence) {
      onPatchSettings({ gummy_max_end_silence: next });
    }
  };

  const isMac = meta.platform === "darwin";
  const engines = schema.engines.main;
  const backupOptions = schema.engines.backup_options[settings.asr_engine] ?? [];
  const engineLabel = (id: string) =>
    !id ? "无" : schema.engines.labels[id] || id;

  const featureSupported = (feature: string): boolean => {
    const entry = schema.features[feature];
    if (!entry) return true;
    return entry.engines.includes(settings.asr_engine);
  };

  const featureHelp = (feature: string): string => {
    const entry = schema.features[feature];
    if (!entry || entry.engines.includes(settings.asr_engine)) return "";
    return `当前引擎不支持该功能（仅 ${entry.engines.join("、")} 支持）`;
  };

  const hotwordNote =
    settings.asr_engine === "local-asr"
      ? "延迟会高一些，热词识别效果会差一些"
      : featureSupported("asr_hotwords")
        ? "热词进 ASR 词表 + 术语表"
        : "热词只进翻译术语表";

  const deviceOptions: string[] = [];
  const addUnique = (v: string) => {
    if (v && !deviceOptions.includes(v)) deviceOptions.push(v);
  };
  addUnique(audioSources.loopback.label);
  for (const d of audioSources.devices || []) addUnique(d);
  addUnique(settings.audio_device);

  const storageName = isMac ? "macOS 钥匙串" : "Windows DPAPI";
  const wantsLocal =
    settings.asr_engine === "local-asr" ||
    (settings.asr_backup && settings.asr_backup_engine === "local-asr");

  const handleSaveKey = async () => {
    setSavingKey(true);
    try {
      await onSaveApiKey(apiKeyDraft);
      setApiKeyDraft("");
    } finally {
      setSavingKey(false);
    }
  };

  const handleClearKey = async () => {
    setSavingKey(true);
    try {
      await onSaveApiKey("");
      setApiKeyDraft("");
    } finally {
      setSavingKey(false);
    }
  };

  return (
    <div className="h-full overflow-y-auto p-5">
      <div className="mx-auto max-w-[940px] space-y-4">
        {/* Audio Source Section */}
        <section
          className="rounded-xl border p-4"
          style={{
            backgroundColor: "var(--bg-card)",
            borderColor: "var(--border-subtle)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="mb-3 flex items-center gap-2 text-[14px] font-semibold">
            <AudioWaveform className="h-4 w-4" style={{ color: "var(--accent)" }} />
            {isMac
              ? "音频采集（macOS CoreAudio 系统音频 / 单应用直采）"
              : "音频采集（Windows WASAPI Loopback / 单应用直采）"}
          </div>

          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <label
                className="text-[12.5px]"
                style={{ color: "var(--text-secondary)" }}
              >
                音频设备
              </label>
              <select
                value={settings.audio_device}
                onChange={(e) => onPatchSettings({ audio_device: e.target.value })}
                className="min-w-[260px] flex-1 rounded-lg border px-2.5 py-1.5 text-[12.5px] outline-none focus:border-blue-500"
                style={{
                  backgroundColor: "var(--bg-input)",
                  borderColor: "var(--border-strong)",
                  color: "var(--text-primary)",
                }}
              >
                {deviceOptions.map((dev) => (
                  <option key={dev} value={dev}>
                    {dev}
                  </option>
                ))}
              </select>

              <button
                type="button"
                onClick={onOpenAppPicker}
                className="cursor-pointer rounded-lg border px-3 py-1.5 text-[12.5px] font-medium transition-colors hover:opacity-90"
                style={{
                  backgroundColor: "var(--bg-subtle)",
                  borderColor: "var(--border-strong)",
                }}
              >
                选择应用…
              </button>
              <button
                type="button"
                onClick={onRefreshAudio}
                className="inline-flex cursor-pointer items-center gap-1 rounded-lg border px-2.5 py-1.5 text-[12.5px] font-medium transition-colors hover:opacity-90"
                style={{
                  backgroundColor: "var(--bg-subtle)",
                  borderColor: "var(--border-strong)",
                }}
              >
                <RefreshCw className="h-3.5 w-3.5" />
                刷新
              </button>
              <button
                type="button"
                onClick={onTestAudio}
                disabled={isTestingAudio}
                className="inline-flex min-w-[78px] cursor-pointer items-center justify-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12.5px] font-medium transition-colors hover:opacity-90 disabled:opacity-60"
                style={{
                  backgroundColor: "var(--bg-subtle)",
                  borderColor: "var(--border-strong)",
                }}
              >
                {isTestingAudio ? (
                  <>
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    探测中
                  </>
                ) : (
                  "测试音量"
                )}
              </button>
            </div>

            {audioTestResult && (
              <div className="flex items-center gap-2 text-[12px]">
                {audioTestResult.active ? (
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
                ) : (
                  <AlertTriangle className="h-4 w-4 shrink-0 text-amber-500" />
                )}
                <span style={{ color: "var(--text-secondary)" }}>
                  {audioTestResult.summary}
                </span>
              </div>
            )}

            <p className="text-[11.5px]" style={{ color: "var(--text-secondary)" }}>
              {isMac
                ? "提示：选择「默认电脑声音 (macOS 系统音频)」或「选择应用…」会使用 macOS 原生 CoreAudio Process Tap，无需 BlackHole 即可采集；首次使用请在系统弹出的「仅系统音频录音」提示中点允许。"
                : "提示：选择「默认电脑声音 (WASAPI Loopback)」可直接采集系统声音，或点「选择应用…」用 Windows 原生进程环回单独采集浏览器/直播窗口，免装虚拟声卡。"}
            </p>
          </div>
        </section>

        {/* Engine & Model Section */}
        <section
          className="rounded-xl border p-4"
          style={{
            backgroundColor: "var(--bg-card)",
            borderColor: "var(--border-subtle)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="mb-3 flex items-center gap-2 text-[14px] font-semibold">
            <Cpu className="h-4 w-4" style={{ color: "var(--accent)" }} />
            识别与翻译引擎
          </div>

          <div className="space-y-3.5">
            <div className="grid grid-cols-2 gap-x-6 gap-y-3">
              {/* Row 1 */}
              <div className="flex items-center gap-3">
                <span
                  className="w-[88px] shrink-0 text-[12.5px]"
                  style={{ color: "var(--text-secondary)" }}
                >
                  识别引擎
                </span>
                <select
                  value={settings.asr_engine}
                  onChange={(e) => onPatchSettings({ asr_engine: e.target.value })}
                  className="flex-1 rounded-lg border px-2.5 py-1.5 text-[12.5px] outline-none focus:border-blue-500"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                >
                  {engines.map((id) => (
                    <option key={id} value={id}>
                      {engineLabel(id)}
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex items-center gap-2">
                <span
                  className="w-[74px] shrink-0 text-[12.5px]"
                  style={{ color: "var(--text-secondary)" }}
                >
                  翻译模型
                </span>
                <select
                  value={settings.mt_model}
                  onChange={(e) => onPatchSettings({ mt_model: e.target.value })}
                  className="flex-1 rounded-lg border px-2.5 py-1.5 text-[12.5px] outline-none focus:border-blue-500"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                >
                  {meta.mt_models.map((model) => (
                    <option key={model} value={model}>
                      {model}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  onClick={onOpenPricing}
                  className="shrink-0 cursor-pointer rounded-lg border px-2.5 py-1.5 text-[12px] font-medium transition-colors hover:opacity-90"
                  style={{
                    backgroundColor: "var(--bg-subtle)",
                    borderColor: "var(--border-strong)",
                  }}
                >
                  收费对比…
                </button>
              </div>

              {/* Row 2 */}
              <div className="flex items-center gap-3">
                <span
                  className="w-[88px] shrink-0 text-[12.5px]"
                  style={{ color: "var(--text-secondary)" }}
                >
                  源语言
                </span>
                <select
                  value={settings.source_language}
                  onChange={(e) => onPatchSettings({ source_language: e.target.value })}
                  className="flex-1 rounded-lg border px-2.5 py-1.5 text-[12.5px] outline-none focus:border-blue-500"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                >
                  {SOURCE_LANGS.map((lang) => (
                    <option key={lang} value={lang}>
                      {lang}
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex items-center gap-2">
                <span
                  className="w-[74px] shrink-0 text-[12.5px]"
                  style={{ color: "var(--text-secondary)" }}
                >
                  目标语言
                </span>
                <input
                  type="text"
                  value={settings.target_language}
                  onChange={(e) => onPatchSettings({ target_language: e.target.value })}
                  placeholder="Chinese"
                  className="flex-1 rounded-lg border px-2.5 py-1.5 text-[12.5px] outline-none focus:border-blue-500"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                />
              </div>

              {/* Row 3 */}
              <div className="flex items-center gap-3">
                <span
                  className="w-[88px] shrink-0 text-[12.5px]"
                  style={{ color: "var(--text-secondary)" }}
                >
                  断句静音 (ms)
                </span>
                <input
                  type="text"
                  value={silenceDraft}
                  onChange={(e) => setSilenceDraft(e.target.value)}
                  onBlur={commitSilence}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") commitSilence();
                  }}
                  placeholder="500"
                  className="w-[130px] rounded-lg border px-2.5 py-1.5 text-[12.5px] tabular-nums outline-none focus:border-blue-500"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                />
              </div>

              <div className="flex items-center gap-2">
                <span
                  className="w-[74px] shrink-0 text-[12.5px]"
                  style={{ color: "var(--text-secondary)" }}
                >
                  服务地域
                </span>
                <select
                  value={settings.aliyun_region}
                  onChange={(e) => onPatchSettings({ aliyun_region: e.target.value })}
                  className="w-[150px] rounded-lg border px-2.5 py-1.5 text-[12.5px] outline-none focus:border-blue-500"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                >
                  {REGIONS.map((reg) => (
                    <option key={reg} value={reg}>
                      {reg}
                    </option>
                  ))}
                </select>
              </div>

              {/* Row 4 */}
              <div className="flex items-center gap-3">
                <span
                  className="w-[88px] shrink-0 text-[12.5px]"
                  style={{ color: "var(--text-secondary)" }}
                >
                  备用识别
                </span>
                <select
                  value={settings.asr_backup ? settings.asr_backup_engine : ""}
                  disabled={backupOptions.length === 0}
                  onChange={(e) => {
                    const val = e.target.value;
                    if (!val) {
                      onPatchSettings({ asr_backup: false });
                    } else {
                      onPatchSettings({ asr_backup: true, asr_backup_engine: val });
                    }
                  }}
                  className="flex-1 rounded-lg border px-2.5 py-1.5 text-[12.5px] outline-none focus:border-blue-500 disabled:opacity-45"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                >
                  <option value="">无</option>
                  {backupOptions.map((id) => (
                    <option key={id} value={id}>
                      {engineLabel(id)}
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex items-center">
                <span className="text-[11.5px]" style={{ color: "var(--text-secondary)" }}>
                  {hotwordNote}
                </span>
              </div>
            </div>

            {/* Local engine availability / download progress */}
            {!schema.capabilities.local_engine && !localInstall.isDownloading && (
              <div className="flex items-center justify-between gap-2 rounded-lg bg-amber-500/10 px-3 py-2 text-[12px]">
                <div className="flex items-center gap-2">
                  <AlertTriangle className="h-4 w-4 shrink-0 text-amber-500" />
                  <span style={{ color: "var(--text-secondary)" }}>
                    {schema.capabilities.local_engine_reason}
                  </span>
                </div>
                {wantsLocal && (
                  <button
                    type="button"
                    onClick={onTriggerLocalInstall}
                    className="shrink-0 cursor-pointer rounded-md px-2.5 py-1 text-[11.5px] font-medium text-white"
                    style={{ backgroundColor: "var(--accent)" }}
                  >
                    立即安装 (~330 MB)
                  </button>
                )}
              </div>
            )}

            {(localInstall.isDownloading || localInstall.message) && (
              <div
                className="flex items-center gap-3 rounded-lg border px-3 py-2 text-[12px]"
                style={{
                  backgroundColor: "var(--bg-subtle)",
                  borderColor: "var(--border-subtle)",
                }}
              >
                {localInstall.isDownloading ? (
                  <div className="h-2 w-[200px] overflow-hidden rounded-full bg-black/15 dark:bg-white/15">
                    <div
                      className="h-full rounded-full transition-all duration-200"
                      style={{
                        width: `${Math.round(localInstall.progress * 100)}%`,
                        backgroundColor: "var(--accent)",
                      }}
                    />
                  </div>
                ) : localInstall.isReady ? (
                  <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-500" />
                ) : (
                  <AlertTriangle className="h-4 w-4 shrink-0 text-amber-500" />
                )}
                <span className="flex-1" style={{ color: "var(--text-secondary)" }}>
                  {localInstall.message}
                </span>
                {!localInstall.isDownloading && !localInstall.isReady && wantsLocal && (
                  <button
                    type="button"
                    onClick={onTriggerLocalInstall}
                    className="cursor-pointer rounded-md border px-2 py-0.5 text-[11.5px] font-medium"
                    style={{
                      backgroundColor: "var(--bg-card)",
                      borderColor: "var(--border-strong)",
                    }}
                  >
                    重试下载
                  </button>
                )}
              </div>
            )}

            <hr style={{ borderColor: "var(--border-subtle)" }} />

            {/* 6 Capability-Aware Switches */}
            <div className="grid grid-cols-3 gap-2.5">
              {(
                [
                  {
                    key: "translate_enabled" as const,
                    label: "启用翻译",
                    disabled: false,
                    help: "",
                  },
                  {
                    key: "asr_backup" as const,
                    label: "ASR 自动热备",
                    disabled:
                      backupOptions.length === 0 &&
                      settings.asr_engine !== "paraformer-mt",
                    help:
                      backupOptions.length === 0 &&
                      settings.asr_engine !== "paraformer-mt"
                        ? "当前主引擎没有可用的备用引擎"
                        : "",
                  },
                  {
                    key: "core_name_decision" as const,
                    label: "专名判定层（低虚警）",
                    disabled: !featureSupported("decision"),
                    help: featureHelp("decision"),
                  },
                  {
                    key: "chunk_commit" as const,
                    label: "分块即时上屏",
                    disabled: !featureSupported("chunk_commit"),
                    help: featureHelp("chunk_commit"),
                  },
                  {
                    key: "precision_hotwords" as const,
                    label: "精确热词模式",
                    disabled: !featureSupported("precision_hotwords"),
                    help: featureHelp("precision_hotwords"),
                  },
                  {
                    key: "visual_enabled" as const,
                    label: "扩展画面辅助",
                    disabled: !featureSupported("visual"),
                    help: featureHelp("visual"),
                  },
                ] as const
              ).map((sw) => (
                <label
                  key={sw.key}
                  title={sw.help}
                  className={`flex items-center gap-2 rounded-lg px-2 py-1 text-[12.5px] ${
                    sw.disabled
                      ? "cursor-not-allowed opacity-45"
                      : "cursor-pointer hover:bg-black/[0.03] dark:hover:bg-white/[0.03]"
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={Boolean(settings[sw.key])}
                    disabled={sw.disabled}
                    onChange={(e) =>
                      onPatchSettings({ [sw.key]: e.target.checked })
                    }
                    className="h-4 w-4 rounded accent-blue-500"
                  />
                  <span>{sw.label}</span>
                </label>
              ))}
            </div>
          </div>
        </section>

        {/* Credentials Section */}
        <section
          className="rounded-xl border p-4"
          style={{
            backgroundColor: "var(--bg-card)",
            borderColor: "var(--border-subtle)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="mb-3 flex items-center justify-between">
            <div className="flex items-center gap-2 text-[14px] font-semibold">
              <KeyRound className="h-4 w-4" style={{ color: "var(--accent)" }} />
              阿里云百炼凭证（安全保存至 {storageName}）
            </div>
            {apiKeyStatus.configured && (
              <span className="inline-flex items-center gap-1 rounded-full bg-emerald-500/12 px-2.5 py-0.5 text-[11.5px] font-medium text-emerald-600 dark:text-emerald-400">
                <ShieldCheck className="h-3.5 w-3.5" />
                已加密保存（{apiKeyStatus.storage === "env" ? "环境变量" : storageName}）
              </span>
            )}
          </div>

          <div className="space-y-3">
            <div className="flex items-center gap-3">
              <span
                className="w-[100px] shrink-0 text-[12.5px]"
                style={{ color: "var(--text-secondary)" }}
              >
                API Key
              </span>
              <input
                type="password"
                value={apiKeyDraft}
                onChange={(e) => setApiKeyDraft(e.target.value)}
                placeholder={
                  apiKeyStatus.configured
                    ? "已安全保存（输入新 sk-... 密钥并点保存可更新）"
                    : "sk-..."
                }
                className="flex-1 rounded-lg border px-2.5 py-1.5 text-[12.5px] outline-none focus:border-blue-500"
                style={{
                  backgroundColor: "var(--bg-input)",
                  borderColor: "var(--border-strong)",
                  color: "var(--text-primary)",
                }}
              />
              <button
                type="button"
                disabled={savingKey || !apiKeyDraft.trim()}
                onClick={handleSaveKey}
                className="cursor-pointer rounded-lg px-3 py-1.5 text-[12px] font-medium text-white transition-opacity disabled:cursor-not-allowed disabled:opacity-45"
                style={{ backgroundColor: "var(--accent)" }}
              >
                {savingKey ? "保存中…" : "保存密钥"}
              </button>
              {apiKeyStatus.configured && apiKeyStatus.storage !== "env" && (
                <button
                  type="button"
                  disabled={savingKey}
                  onClick={handleClearKey}
                  className="cursor-pointer rounded-lg border px-2.5 py-1.5 text-[12px] font-medium transition-colors hover:opacity-90 disabled:opacity-45"
                  style={{
                    backgroundColor: "var(--bg-subtle)",
                    borderColor: "var(--border-strong)",
                  }}
                >
                  清除
                </button>
              )}
            </div>

            <div className="flex items-center gap-3">
              <span
                className="w-[100px] shrink-0 text-[12.5px]"
                style={{ color: "var(--text-secondary)" }}
              >
                Workspace ID
              </span>
              <input
                type="text"
                value={settings.aliyun_workspace_id}
                onChange={(e) =>
                  onPatchSettings({ aliyun_workspace_id: e.target.value })
                }
                placeholder="ws-...（可选，工作空间级 Key 请填写）"
                className="flex-1 rounded-lg border px-2.5 py-1.5 text-[12.5px] outline-none focus:border-blue-500"
                style={{
                  backgroundColor: "var(--bg-input)",
                  borderColor: "var(--border-strong)",
                  color: "var(--text-primary)",
                }}
              />
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}

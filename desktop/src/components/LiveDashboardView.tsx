import { useEffect, useRef } from "react";
import {
  AudioLines,
  Captions,
  Download,
  ExternalLink,
  KeyRound,
  MessageSquareText,
  PauseCircle,
  Radio,
  Tv,
} from "lucide-react";
import type { AppSettings, LiveSubtitleEvent } from "../types";

interface LiveDashboardViewProps {
  settings: AppSettings;
  platform: string;
  isRunning: boolean;
  backendStatus: string;
  events: LiveSubtitleEvent[];
  apiKeyConfigured: boolean;
  onOpenAppPicker: () => void;
  onOpenWebSubtitles: () => void;
  onOpenExportTranscript: () => void;
  onGoToAudioTab: () => void;
  onToggleShowSource: (enabled: boolean) => void;
}

export function LiveDashboardView({
  settings,
  platform,
  isRunning,
  backendStatus,
  events,
  apiKeyConfigured,
  onOpenAppPicker,
  onOpenWebSubtitles,
  onOpenExportTranscript,
  onGoToAudioTab,
  onToggleShowSource,
}: LiveDashboardViewProps) {
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const isMac = platform === "darwin";
  const showSource = settings.overlay_show_source || !settings.translate_enabled;
  const visibleEvents = showSource
    ? events
    : events.filter((ev) => Boolean((ev.translated || ev.text || "").trim()));

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [visibleEvents.length, visibleEvents[visibleEvents.length - 1]?.translated]);

  const storageHint = isMac ? "macOS 钥匙串" : "Windows DPAPI 加密存储";
  const captureHint = isMac
    ? "支持 macOS 系统声音直采（免虚拟声卡）与单应用音频（Chrome/Safari 等），直播透明字幕窗随同传启动。"
    : "支持 Windows 系统声音直采（WASAPI Loopback，免虚拟声卡）与单应用音频（Chrome/Edge/B站等），直播透明字幕窗随同传启动。";

  return (
    <div className="flex h-full flex-col gap-4 overflow-hidden p-5">
      {/* Quick Info Cards Strip */}
      <div className="grid grid-cols-3 gap-3">
        <button
          type="button"
          onClick={onOpenAppPicker}
          className="flex cursor-pointer items-center gap-3 rounded-xl border p-3 text-left transition-all hover:border-blue-400/50"
          style={{
            backgroundColor: "var(--bg-card)",
            borderColor: "var(--border-subtle)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-blue-500/12 text-blue-500">
            <AudioLines className="h-[19px] w-[19px]" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="text-[11px]" style={{ color: "var(--text-secondary)" }}>
              音频来源
            </div>
            <div
              className="truncate text-[13px] font-medium"
              title={settings.audio_device}
            >
              {settings.audio_device}
            </div>
          </div>
        </button>

        <div
          className="flex items-center gap-3 rounded-xl border p-3"
          style={{
            backgroundColor: "var(--bg-card)",
            borderColor: "var(--border-subtle)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div
            className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full"
            style={{
              backgroundColor: isRunning
                ? "rgba(34, 160, 85, 0.14)"
                : "var(--bg-subtle)",
              color: isRunning ? "var(--success)" : "var(--text-secondary)",
            }}
          >
            {isRunning ? (
              <Radio className="h-[19px] w-[19px]" />
            ) : (
              <PauseCircle className="h-[19px] w-[19px]" />
            )}
          </div>
          <div className="min-w-0 flex-1">
            <div className="text-[11px]" style={{ color: "var(--text-secondary)" }}>
              状态
            </div>
            <div className="truncate text-[13px] font-medium">
              {backendStatus || (isRunning ? "运行中" : "未启动")}
            </div>
          </div>
        </div>

        <button
          type="button"
          onClick={onOpenWebSubtitles}
          className="flex cursor-pointer items-center gap-3 rounded-xl border p-3 text-left transition-all hover:border-pink-400/50"
          style={{
            backgroundColor: "var(--bg-card)",
            borderColor: "var(--border-subtle)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-pink-500/12 text-pink-500">
            <Captions className="h-[19px] w-[19px]" />
          </div>
          <div className="min-w-0 flex-1">
            <div className="text-[11px]" style={{ color: "var(--text-secondary)" }}>
              字幕输出
            </div>
            <div className="truncate text-[13px] font-medium">
              {settings.overlay_mode} · :{settings.port}
            </div>
          </div>
        </button>
      </div>

      {/* Live Subtitle Monitor */}
      <div className="flex min-h-0 flex-1 flex-col gap-2.5">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 text-[14px] font-semibold">
            <MessageSquareText className="h-4 w-4" style={{ color: "var(--accent)" }} />
            实时字幕监视器
          </div>
          <div className="flex items-center gap-3 text-[12px]">
            <button
              type="button"
              role="switch"
              aria-checked={settings.overlay_show_source}
              aria-label="同时显示日文"
              title="默认开启，同时显示日文原文和中文译文；关闭后仅显示中文译文（浮窗、OBS 源与监视器实时生效）"
              onClick={() => onToggleShowSource(!settings.overlay_show_source)}
              className="inline-flex cursor-pointer items-center gap-2 rounded-lg border px-2.5 py-1 text-[12px] font-medium transition-colors hover:opacity-90"
              style={{
                backgroundColor: settings.overlay_show_source
                  ? "var(--accent-soft)"
                  : "var(--bg-card)",
                borderColor: settings.overlay_show_source
                  ? "var(--accent)"
                  : "var(--border-strong)",
                color: "var(--text-primary)",
              }}
            >
              <span>同时显示日文</span>
              <span
                className="relative inline-flex h-[18px] w-[32px] shrink-0 items-center rounded-full transition-colors"
                style={{
                  backgroundColor: settings.overlay_show_source
                    ? "var(--accent)"
                    : "var(--border-strong)",
                }}
              >
                <span
                  className="inline-block h-[14px] w-[14px] rounded-full bg-white shadow-sm transition-transform"
                  style={{
                    transform: settings.overlay_show_source
                      ? "translateX(16px)"
                      : "translateX(2px)",
                  }}
                />
              </span>
            </button>

            <button
              type="button"
              onClick={onOpenExportTranscript}
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg border px-2.5 py-1 text-[12px] font-medium transition-colors hover:opacity-90"
              style={{
                backgroundColor: "var(--bg-card)",
                borderColor: "var(--border-strong)",
                color: "var(--text-primary)",
              }}
              title="将转写日志（UTC、日文、中文、Decision）导出为 .md/.txt 并在记事本中检查隐私"
            >
              <Download className="h-3.5 w-3.5" style={{ color: "var(--accent)" }} />
              导出转写日志
            </button>

            <button
              type="button"
              onClick={onOpenWebSubtitles}
              className="inline-flex cursor-pointer items-center gap-1 hover:underline"
              style={{ color: "var(--accent)" }}
            >
              <ExternalLink className="h-3.5 w-3.5" />
              打开网页字幕
            </button>
          </div>
        </div>

        <div
          className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl border"
          style={{
            backgroundColor: "var(--bg-card)",
            borderColor: "var(--border-subtle)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          {visibleEvents.length === 0 ? (
            <div className="flex flex-1 flex-col items-center justify-center gap-2.5 p-8 text-center">
              <div
                className="flex h-12 w-12 items-center justify-center rounded-2xl"
                style={{
                  backgroundColor: "var(--bg-subtle)",
                  color: "var(--text-secondary)",
                }}
              >
                {isRunning ? (
                  <AudioLines className="h-6 w-6 animate-pulse" />
                ) : (
                  <Tv className="h-6 w-6" />
                )}
              </div>
              <div className="text-[13.5px] font-medium" style={{ color: "var(--text-secondary)" }}>
                {isRunning
                  ? events.length > 0 && !showSource
                    ? "已识别到语音，正在等待中文译文…"
                    : "正在监听音频，等待语音识别结果…"
                  : "点击右上角「启动同传」即可开始实时识别与翻译"}
              </div>
              <div
                className="max-w-[520px] text-[12px]"
                style={{ color: "var(--text-tertiary)" }}
              >
                {captureHint}
              </div>
            </div>
          ) : (
            <div className="flex-1 space-y-2.5 overflow-y-auto p-3.5 select-text">
              {visibleEvents.map((ev, idx) => {
                const key = ev.id || ev.key || String(idx);
                const source = (ev.source || "").trim();
                const translated = (ev.translated || ev.text || "").trim();
                const isFinal = Boolean(ev.final);
                return (
                  <div
                    key={key}
                    className="rounded-xl px-3.5 py-2.5 transition-colors"
                    style={{
                      backgroundColor: isFinal
                        ? "var(--accent-soft)"
                        : "var(--bg-subtle)",
                    }}
                  >
                    {showSource && source && (
                      <div
                        className="text-[12.5px] leading-snug"
                        style={{ color: "var(--text-secondary)" }}
                      >
                        {source}
                      </div>
                    )}
                    {translated && (
                      <div
                        className={`${showSource && source ? "mt-1 " : ""}text-[16.5px] leading-snug ${
                          isFinal ? "font-semibold" : "font-normal"
                        }`}
                        style={{
                          color: isFinal
                            ? "var(--text-primary)"
                            : "var(--text-secondary)",
                        }}
                      >
                        {translated}
                      </div>
                    )}
                  </div>
                );
              })}
              <div ref={bottomRef} />
            </div>
          )}
        </div>
      </div>

      {/* Credential Reminder Banner */}
      {!apiKeyConfigured && (
        <div
          className="flex items-center justify-between gap-3 rounded-xl border px-3.5 py-2.5"
          style={{
            backgroundColor: "rgba(217, 119, 6, 0.10)",
            borderColor: "rgba(217, 119, 6, 0.28)",
          }}
        >
          <div className="flex items-center gap-2.5 text-[12px]">
            <KeyRound className="h-4 w-4 shrink-0 text-amber-500" />
            <span>
              尚未填写阿里云百炼 API Key，请前往「音频与引擎」填写（密钥仅加密存于本机{" "}
              {storageHint}）。
            </span>
          </div>
          <button
            type="button"
            onClick={onGoToAudioTab}
            className="shrink-0 cursor-pointer rounded-md px-2.5 py-1 text-[12px] font-medium text-amber-600 hover:bg-amber-500/15 dark:text-amber-400"
          >
            去填写 →
          </button>
        </div>
      )}
    </div>
  );
}

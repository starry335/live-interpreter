import { useState } from "react";
import { AppWindow, RefreshCw, Volume2, X } from "lucide-react";
import type { RunningAudioApp } from "../types";

interface AppPickerModalProps {
  open: boolean;
  platform: string;
  apps: RunningAudioApp[];
  error?: string;
  onRefresh: () => void;
  onSelect: (app: RunningAudioApp) => void;
  onClose: () => void;
}

export function AppPickerModal({
  open,
  platform,
  apps,
  error,
  onRefresh,
  onSelect,
  onClose,
}: AppPickerModalProps) {
  const [selectedValue, setSelectedValue] = useState<string | null>(null);

  if (!open) return null;

  const isMac = platform === "darwin";
  const selectedApp = apps.find((a) => a.value === selectedValue) || null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        className="flex h-[460px] w-[580px] max-w-full flex-col rounded-2xl border p-5 shadow-2xl"
        style={{
          backgroundColor: "var(--bg-card)",
          borderColor: "var(--border-strong)",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-[15px] font-semibold">选择要单独采集音频的应用</h2>
            <p className="mt-0.5 text-[12px]" style={{ color: "var(--text-secondary)" }}>
              {isMac
                ? "基于 macOS CoreAudio Process Tap，正在播放音频的应用优先排在顶部。"
                : "基于 Windows 原生进程音频环回（ProcessAudio），正在播放音频的应用优先排在顶部。"}
            </p>
          </div>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={onRefresh}
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg border px-2.5 py-1 text-[12px] font-medium"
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
              onClick={onClose}
              className="cursor-pointer rounded-lg p-1 hover:bg-black/10 dark:hover:bg-white/10"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div
          className="mt-3 min-h-0 flex-1 overflow-y-auto rounded-xl border"
          style={{
            backgroundColor: "var(--bg-window)",
            borderColor: "var(--border-subtle)",
          }}
        >
          {error ? (
            <div className="p-4 text-[12.5px] text-amber-500">{error}</div>
          ) : apps.length === 0 ? (
            <div
              className="flex h-full items-center justify-center text-[12.5px]"
              style={{ color: "var(--text-tertiary)" }}
            >
              未检测到可采集的应用，请先打开浏览器或播放音频后点「刷新」
            </div>
          ) : (
            <div className="divide-y" style={{ borderColor: "var(--border-subtle)" }}>
              {apps.map((app) => {
                const active = selectedValue === app.value;
                return (
                  <button
                    key={app.value}
                    type="button"
                    onClick={() => setSelectedValue(app.value)}
                    onDoubleClick={() => {
                      onSelect(app);
                      onClose();
                    }}
                    className="flex w-full cursor-pointer items-center gap-3 px-3.5 py-2.5 text-left transition-colors"
                    style={{
                      backgroundColor: active ? "var(--accent-soft)" : "transparent",
                    }}
                  >
                    {app.icon ? (
                      <img
                        src={app.icon}
                        alt=""
                        draggable={false}
                        width={28}
                        height={28}
                        className="h-7 w-7 shrink-0 rounded-md object-contain"
                      />
                    ) : (
                      <span
                        className="flex h-7 w-7 shrink-0 items-center justify-center rounded-lg"
                        style={{
                          backgroundColor: "var(--bg-subtle)",
                          color: "var(--text-secondary)",
                        }}
                      >
                        <AppWindow className="h-4 w-4" />
                      </span>
                    )}
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[13px] font-medium">
                        {app.name}
                      </div>
                      <div
                        className="truncate text-[11.5px]"
                        style={{ color: "var(--text-secondary)" }}
                      >
                        {app.title ? `${app.title} · PID ${app.pid}` : `PID ${app.pid}`}
                      </div>
                    </div>
                    {app.playing && (
                      <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-emerald-500/15 px-2 py-0.5 text-[11px] font-semibold text-emerald-600 dark:text-emerald-400">
                        <Volume2 className="h-3.5 w-3.5" />
                        播放中
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className="mt-4 flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={onClose}
            className="cursor-pointer rounded-lg border px-3.5 py-1.5 text-[12.5px] font-medium"
            style={{
              backgroundColor: "var(--bg-subtle)",
              borderColor: "var(--border-strong)",
            }}
          >
            取消
          </button>
          <button
            type="button"
            disabled={!selectedApp}
            onClick={() => {
              if (selectedApp) {
                onSelect(selectedApp);
                onClose();
              }
            }}
            className="cursor-pointer rounded-lg px-4 py-1.5 text-[12.5px] font-semibold text-white disabled:cursor-not-allowed disabled:opacity-45"
            style={{ backgroundColor: "var(--accent)" }}
          >
            选择该应用
          </button>
        </div>
      </div>
    </div>
  );
}

import { Copy, Eye, EyeOff, Play, Square, Volume2 } from "lucide-react";
import type { NavTab } from "../types";

const TAB_TITLES: Record<NavTab, string> = {
  live: "直播控制",
  audio: "音频与引擎",
  appearance: "字幕外观",
  hotwords: "热词词库",
  logs: "运行日志",
};

interface TopStatusBarProps {
  selectedTab: NavTab;
  audioDevice: string;
  asrEngine: string;
  mtModel: string;
  isRunning: boolean;
  isBusy: boolean;
  isPreviewRunning: boolean;
  onTogglePreview: () => void;
  onCopyObsUrl: () => void;
  onToggleSession: () => void;
}

export function TopStatusBar({
  selectedTab,
  audioDevice,
  asrEngine,
  mtModel,
  isRunning,
  isBusy,
  isPreviewRunning,
  onTogglePreview,
  onCopyObsUrl,
  onToggleSession,
}: TopStatusBarProps) {
  return (
    <header
      className="flex shrink-0 items-center justify-between gap-4 border-b px-5 py-3 backdrop-blur-md"
      style={{
        backgroundColor: "var(--bg-topbar)",
        borderColor: "var(--border-subtle)",
      }}
    >
      <div className="min-w-0">
        <h1 className="text-[17px] font-semibold tracking-[-0.01em]">
          {TAB_TITLES[selectedTab]}
        </h1>
        <div
          className="mt-0.5 flex items-center gap-1.5 text-[11.5px]"
          style={{ color: "var(--text-secondary)" }}
        >
          <Volume2 className="h-3.5 w-3.5 shrink-0" />
          <span className="max-w-[280px] truncate" title={audioDevice}>
            {audioDevice || "未选择音频来源"}
          </span>
          <span style={{ color: "var(--text-tertiary)" }}>·</span>
          <span className="truncate font-medium">
            {asrEngine} / {mtModel}
          </span>
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-2">
        <button
          type="button"
          onClick={onTogglePreview}
          disabled={isRunning}
          className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12.5px] font-medium transition-colors hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-45"
          style={{
            backgroundColor: "var(--bg-card)",
            borderColor: "var(--border-strong)",
            color: "var(--text-primary)",
          }}
        >
          {isPreviewRunning ? (
            <>
              <EyeOff className="h-3.5 w-3.5" />
              关闭预览窗
            </>
          ) : (
            <>
              <Eye className="h-3.5 w-3.5" />
              预览字幕窗
            </>
          )}
        </button>

        <button
          type="button"
          onClick={onCopyObsUrl}
          className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12.5px] font-medium transition-colors hover:opacity-90"
          style={{
            backgroundColor: "var(--bg-card)",
            borderColor: "var(--border-strong)",
            color: "var(--text-primary)",
          }}
        >
          <Copy className="h-3.5 w-3.5" />
          复制 OBS 源
        </button>

        <button
          type="button"
          onClick={onToggleSession}
          disabled={isBusy}
          className="inline-flex min-w-[104px] cursor-pointer items-center justify-center gap-1.5 rounded-lg px-3.5 py-1.5 text-[12.5px] font-semibold text-white shadow-sm transition-all active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60"
          style={{
            backgroundColor: isRunning ? "var(--danger)" : "var(--accent)",
          }}
        >
          {isRunning ? (
            <>
              <Square className="h-3.5 w-3.5 fill-current" />
              停止同传
            </>
          ) : (
            <>
              <Play className="h-3.5 w-3.5 fill-current" />
              启动同传
            </>
          )}
        </button>
      </div>
    </header>
  );
}

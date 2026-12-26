import {
  AudioWaveform,
  BookOpen,
  Captions,
  Monitor,
  Moon,
  Radio,
  SlidersHorizontal,
  Sun,
  Terminal,
} from "lucide-react";
import type { NavTab, ThemePreference } from "../types";

interface SidebarProps {
  selectedTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  platform: string;
  appVersion: string;
  isRunning: boolean;
  engineLabel: string;
  logCount: number;
  theme: ThemePreference;
  onChangeTheme: (theme: ThemePreference) => void;
}

const NAV_ITEMS: { id: NavTab; label: string; icon: typeof Radio }[] = [
  { id: "live", label: "直播控制", icon: Radio },
  { id: "audio", label: "音频与引擎", icon: SlidersHorizontal },
  { id: "appearance", label: "字幕外观", icon: Captions },
  { id: "hotwords", label: "热词词库", icon: BookOpen },
  { id: "logs", label: "运行日志", icon: Terminal },
];

export function Sidebar({
  selectedTab,
  onSelectTab,
  platform,
  appVersion,
  isRunning,
  engineLabel,
  logCount,
  theme,
  onChangeTheme,
}: SidebarProps) {
  const platformName = platform === "darwin" ? "macOS" : "Windows";

  return (
    <aside
      className="flex h-full w-[220px] shrink-0 flex-col border-r"
      style={{
        backgroundColor: "var(--bg-sidebar)",
        borderColor: "var(--border-subtle)",
      }}
    >
      {/* Brand Header */}
      <div className="flex items-center gap-2.5 px-3.5 pt-4 pb-3">
        <div className="mewtype-brand-badge flex h-9 w-9 shrink-0 items-center justify-center rounded-[10px] shadow-sm">
          <AudioWaveform className="h-[18px] w-[18px] text-white" strokeWidth={2.4} />
        </div>
        <div className="min-w-0">
          <div className="truncate text-[14px] font-semibold tracking-[-0.01em]">
            Live Interpreter
          </div>
          <div className="text-[11px]" style={{ color: "var(--text-secondary)" }}>
            {platformName} v{appVersion}
          </div>
        </div>
      </div>

      {/* Navigation List */}
      <nav className="flex-1 space-y-0.5 overflow-y-auto px-2.5 py-1">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          const active = selectedTab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              onClick={() => onSelectTab(item.id)}
              className="flex w-full cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-[13px] transition-colors"
              style={{
                backgroundColor: active ? "var(--accent-soft)" : "transparent",
                color: active ? "var(--accent)" : "var(--text-primary)",
                fontWeight: active ? 600 : 450,
              }}
            >
              <Icon className="h-4 w-4 shrink-0" strokeWidth={active ? 2.2 : 1.8} />
              <span className="truncate">{item.label}</span>
              {item.id === "logs" && logCount > 0 && (
                <span
                  className="ml-auto rounded-full px-1.5 py-0.5 text-[10px] font-medium tabular-nums"
                  style={{
                    backgroundColor: active
                      ? "rgba(0, 122, 255, 0.14)"
                      : "var(--bg-subtle)",
                    color: active ? "var(--accent)" : "var(--text-secondary)",
                  }}
                >
                  {logCount}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      {/* Theme Switch + Status Footer */}
      <div
        className="space-y-2.5 border-t px-3 py-3"
        style={{ borderColor: "var(--border-subtle)" }}
      >
        {/* Subtle 3-way Theme Toggle */}
        <div
          className="grid grid-cols-3 rounded-lg p-0.5"
          style={{ backgroundColor: "var(--bg-subtle)" }}
        >
          {(
            [
              { id: "system", icon: Monitor, title: "跟随系统" },
              { id: "light", icon: Sun, title: "浅色模式" },
              { id: "dark", icon: Moon, title: "深色模式" },
            ] as const
          ).map(({ id, icon: Icon, title }) => {
            const active = theme === id;
            return (
              <button
                key={id}
                type="button"
                title={title}
                onClick={() => onChangeTheme(id)}
                className="flex cursor-pointer items-center justify-center rounded-md py-1 transition-all"
                style={{
                  backgroundColor: active ? "var(--bg-card)" : "transparent",
                  color: active ? "var(--text-primary)" : "var(--text-secondary)",
                  boxShadow: active ? "0 1px 2px rgba(0,0,0,0.08)" : "none",
                }}
              >
                <Icon className="h-3.5 w-3.5" />
              </button>
            );
          })}
        </div>

        {/* Live Session Status */}
        <div className="space-y-1 px-0.5">
          <div className="flex items-center gap-2">
            <span className="relative flex h-2.5 w-2.5">
              {isRunning && (
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-emerald-400 opacity-75" />
              )}
              <span
                className="relative inline-flex h-2.5 w-2.5 rounded-full"
                style={{
                  backgroundColor: isRunning
                    ? "var(--success)"
                    : "var(--text-tertiary)",
                }}
              />
            </span>
            <span className="text-[12px] font-medium">
              {isRunning ? "同传运行中" : "待机中"}
            </span>
          </div>
          <div
            className="truncate text-[11px]"
            style={{ color: "var(--text-secondary)" }}
            title={engineLabel}
          >
            {engineLabel}
          </div>
        </div>
      </div>
    </aside>
  );
}

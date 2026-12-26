import { Palette, RotateCcw, Type } from "lucide-react";
import type { AppMeta, AppSettings, SubtitleAppearance } from "../types";

interface AppearanceViewProps {
  meta: AppMeta;
  settings: AppSettings;
  appearance: SubtitleAppearance;
  onPatchSettings: (patch: Partial<AppSettings>) => void;
  onPatchAppearance: (patch: Partial<SubtitleAppearance>) => void;
  onResetAppearance: () => void;
}

export function AppearanceView({
  meta,
  settings,
  appearance,
  onPatchSettings,
  onPatchAppearance,
  onResetAppearance,
}: AppearanceViewProps) {
  const presets = meta.color_presets;
  const selectedPreset =
    presets.find((p) => p.label === settings.overlay_color) || presets[0];

  const previewFontSize = Math.min(
    30,
    Math.max(15, Math.round(appearance.overlay_font_size * 0.78))
  );
  const bgOpacity = Math.max(0, Math.min(100, appearance.caption_opacity)) / 100;
  const radius = appearance.caption_corners === "square" ? 0 : 12;
  const widthScale = Math.max(0.5, Math.min(1.8, (appearance.caption_width || 100) / 100));

  const alignClass =
    appearance.caption_align === "left"
      ? "items-start text-left"
      : appearance.caption_align === "right"
        ? "items-end text-right"
        : "items-center text-center";

  const isLightPreset =
    selectedPreset &&
    (selectedPreset.hex === "#FFEE55" || selectedPreset.hex === "#FFBBCC");

  const hexToRgba = (hex: string, alpha: number): string => {
    const clean = (hex || "#1A1A1E").replace("#", "");
    if (clean.length !== 6) return `rgba(26, 26, 30, ${alpha})`;
    const r = parseInt(clean.slice(0, 2), 16);
    const g = parseInt(clean.slice(2, 4), 16);
    const b = parseInt(clean.slice(4, 6), 16);
    return `rgba(${r}, ${g}, ${b}, ${alpha})`;
  };

  const outlineStrength = appearance.outline_percent > 0 ? 1 : 0;
  const strokeShadow = outlineStrength
    ? selectedPreset?.gradient || selectedPreset?.hex === "#FFFFFF"
      ? "0 1px 3px rgba(0,0,0,0.92), 0 0 2px #08080C"
      : `0 1px 3px ${selectedPreset?.hex || "#000"}, 0 0 2px #08080C`
    : "none";

  const selectedFontLabel =
    settings.overlay_font || meta.font_options[0]?.label || "";

  return (
    <div className="h-full overflow-y-auto p-5">
      <div className="mx-auto max-w-[940px] space-y-4">
        {/* Live Studio Preview Stage */}
        <div
          className="relative flex min-h-[172px] items-center justify-center overflow-hidden rounded-2xl p-5"
          style={{
            background:
              "linear-gradient(135deg, #1E2230 0%, #121520 100%)",
            boxShadow: "inset 0 0 0 1px rgba(255,255,255,0.08)",
          }}
        >
          <div className="absolute top-2.5 left-3.5 text-[11px] text-white/60">
            实时外观预览（Alpha 背景不透明度 {appearance.caption_opacity}% · 宽度 {settings.overlay_geometry.split("x")[0] || "1350"}px）
          </div>

          <div
            className={`mt-3 flex max-w-full flex-col gap-1.5 px-5 py-3 transition-all ${alignClass}`}
            style={{
              backgroundColor:
                bgOpacity > 0
                  ? hexToRgba(appearance.caption_background, bgOpacity)
                  : "transparent",
              borderRadius: `${radius}px`,
              fontFamily: appearance.overlay_font || undefined,
              letterSpacing: `${appearance.caption_spacing || 0}px`,
              transform: `scaleX(${widthScale})`,
            }}
          >
            {settings.overlay_show_source && (
              <div
                className="leading-snug text-white/80"
                style={{
                  fontSize: `${Math.round(previewFontSize * 0.62)}px`,
                  textShadow: "0 1px 2px rgba(0,0,0,0.88)",
                }}
              >
                仲町あられ「みんな、今日もゆめみたの配信ありがとう！」
              </div>
            )}

            <div
              className="leading-snug text-white/60"
              style={{
                fontSize: `${Math.round(previewFontSize * 0.9)}px`,
                textShadow: "0 1px 2px rgba(0,0,0,0.9)",
              }}
            >
              上一句历史字幕会柔和压暗，方便区分最新内容
            </div>

            {selectedPreset?.gradient ? (
              <div
                className="mewtype-gradient-text font-bold leading-snug"
                style={{
                  fontSize: `${previewFontSize}px`,
                  filter: outlineStrength
                    ? "drop-shadow(0 1px 2px rgba(0,0,0,0.92))"
                    : "none",
                }}
              >
                仲町阿拉蕾「大家今天也谢谢来看梦限大的直播！」
              </div>
            ) : (
              <div
                className="font-bold leading-snug"
                style={{
                  fontSize: `${previewFontSize}px`,
                  color: isLightPreset ? selectedPreset?.hex : "#FFFFFF",
                  textShadow: strokeShadow,
                }}
              >
                仲町阿拉蕾「大家今天也谢谢来看梦限大的直播！」
              </div>
            )}
          </div>
        </div>

        {/* Member Color Swatches */}
        <section
          className="rounded-xl border p-4"
          style={{
            backgroundColor: "var(--bg-card)",
            borderColor: "var(--border-subtle)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="mb-3 flex items-center gap-2 text-[14px] font-semibold">
            <Palette className="h-4 w-4" style={{ color: "var(--accent)" }} />
            主题配色（梦限大成员色 &amp; 团色渐变）
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            {presets.map((preset) => {
              const selected =
                (settings.overlay_color || presets[0]?.label) === preset.label;
              return (
                <button
                  key={preset.id}
                  type="button"
                  title={`${preset.label} · ${preset.role}`}
                  onClick={() => onPatchSettings({ overlay_color: preset.label })}
                  className="flex cursor-pointer flex-col items-center gap-1.5 rounded-xl px-3 py-2 transition-all"
                  style={{
                    backgroundColor: selected ? "var(--accent-soft)" : "transparent",
                  }}
                >
                  <span
                    className="h-7 w-7 rounded-full transition-transform"
                    style={{
                      background: preset.gradient
                        ? "linear-gradient(180deg, #FF7788 0%, #0AAAF0 100%)"
                        : preset.hex,
                      boxShadow: selected
                        ? "0 0 0 2.5px var(--accent), inset 0 0 0 1px rgba(0,0,0,0.18)"
                        : "inset 0 0 0 1px rgba(128,128,128,0.35)",
                      transform: selected ? "scale(1.06)" : "scale(1)",
                    }}
                  />
                  <span
                    className="text-[11.5px]"
                    style={{
                      color: selected
                        ? "var(--text-primary)"
                        : "var(--text-secondary)",
                      fontWeight: selected ? 600 : 400,
                    }}
                  >
                    {preset.short_label}
                  </span>
                </button>
              );
            })}
          </div>
        </section>

        {/* Typography & Layout */}
        <section
          className="rounded-xl border p-4"
          style={{
            backgroundColor: "var(--bg-card)",
            borderColor: "var(--border-subtle)",
            boxShadow: "var(--shadow-card)",
          }}
        >
          <div className="mb-3 flex items-center gap-2 text-[14px] font-semibold">
            <Type className="h-4 w-4" style={{ color: "var(--accent)" }} />
            窗口与排版（实时生效，无需重启同传）
          </div>

          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-x-8 gap-y-3.5">
              {/* Overlay mode & Font */}
              <div className="flex items-center justify-between gap-3">
                <span className="text-[12.5px]" style={{ color: "var(--text-secondary)" }}>
                  字幕模式
                </span>
                <select
                  value={settings.overlay_mode}
                  onChange={(e) => onPatchSettings({ overlay_mode: e.target.value })}
                  className="w-[220px] rounded-lg border px-2.5 py-1.5 text-[12.5px] outline-none focus:border-blue-500"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                >
                  {meta.overlay_modes.map((m) => (
                    <option key={m.value} value={m.label}>
                      {m.label}
                    </option>
                  ))}
                </select>
              </div>

              <div className="flex items-center justify-between gap-3">
                <span className="text-[12.5px]" style={{ color: "var(--text-secondary)" }}>
                  字体
                </span>
                <select
                  value={selectedFontLabel}
                  onChange={(e) => onPatchSettings({ overlay_font: e.target.value })}
                  className="w-[200px] rounded-lg border px-2.5 py-1.5 text-[12.5px] outline-none focus:border-blue-500"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                >
                  {meta.font_options.map((f) => (
                    <option key={f.label} value={f.label}>
                      {f.label}
                    </option>
                  ))}
                </select>
              </div>

              {/* Font size & Hold seconds */}
              <div className="flex items-center justify-between gap-3">
                <span className="text-[12.5px] tabular-nums" style={{ color: "var(--text-secondary)" }}>
                  字号 ({appearance.overlay_font_size} pt)
                </span>
                <input
                  type="range"
                  min={15}
                  max={72}
                  step={1}
                  value={appearance.overlay_font_size}
                  onChange={(e) =>
                    onPatchAppearance({ overlay_font_size: Number(e.target.value) })
                  }
                  className="native-slider w-[220px]"
                />
              </div>

              <div className="flex items-center justify-between gap-3">
                <span className="text-[12.5px] tabular-nums" style={{ color: "var(--text-secondary)" }}>
                  停留时间 ({appearance.overlay_hold_seconds}s)
                </span>
                <input
                  type="range"
                  min={2}
                  max={30}
                  step={1}
                  value={appearance.overlay_hold_seconds}
                  onChange={(e) =>
                    onPatchAppearance({
                      overlay_hold_seconds: Number(e.target.value),
                    })
                  }
                  className="native-slider w-[200px]"
                />
              </div>

              {/* Opacity & Outline */}
              <div className="flex items-center justify-between gap-3">
                <span className="text-[12.5px] tabular-nums" style={{ color: "var(--text-secondary)" }}>
                  背景不透明度 ({appearance.caption_opacity}%)
                </span>
                <input
                  type="range"
                  min={0}
                  max={100}
                  step={2}
                  value={appearance.caption_opacity}
                  onChange={(e) =>
                    onPatchAppearance({ caption_opacity: Number(e.target.value) })
                  }
                  className="native-slider w-[220px]"
                />
              </div>

              <div className="flex items-center justify-between gap-3">
                <span className="text-[12.5px] tabular-nums" style={{ color: "var(--text-secondary)" }}>
                  描边粗细 ({appearance.outline_percent}%)
                </span>
                <input
                  type="range"
                  min={0}
                  max={250}
                  step={5}
                  value={appearance.outline_percent}
                  onChange={(e) =>
                    onPatchAppearance({ outline_percent: Number(e.target.value) })
                  }
                  className="native-slider w-[200px]"
                />
              </div>

              {/* Align & Presentation */}
              <div className="flex items-center justify-between gap-3">
                <span className="text-[12.5px]" style={{ color: "var(--text-secondary)" }}>
                  对齐与背景样式
                </span>
                <div className="flex items-center gap-2">
                  <div
                    className="inline-flex rounded-lg p-0.5"
                    style={{ backgroundColor: "var(--bg-subtle)" }}
                  >
                    {(
                      [
                        { v: "left", l: "左" },
                        { v: "center", l: "中" },
                        { v: "right", l: "右" },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.v}
                        type="button"
                        onClick={() => onPatchAppearance({ caption_align: opt.v })}
                        className="cursor-pointer rounded-md px-2.5 py-1 text-[12px] transition-all"
                        style={{
                          backgroundColor:
                            appearance.caption_align === opt.v
                              ? "var(--bg-card)"
                              : "transparent",
                          fontWeight: appearance.caption_align === opt.v ? 600 : 400,
                          boxShadow:
                            appearance.caption_align === opt.v
                              ? "0 1px 2px rgba(0,0,0,0.08)"
                              : "none",
                        }}
                      >
                        {opt.l}
                      </button>
                    ))}
                  </div>

                  <div
                    className="inline-flex rounded-lg p-0.5"
                    style={{ backgroundColor: "var(--bg-subtle)" }}
                  >
                    {(
                      [
                        { v: "card", l: "卡片" },
                        { v: "lines", l: "逐行" },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.v}
                        type="button"
                        onClick={() =>
                          onPatchAppearance({ caption_presentation: opt.v })
                        }
                        className="cursor-pointer rounded-md px-2.5 py-1 text-[12px] transition-all"
                        style={{
                          backgroundColor:
                            appearance.caption_presentation === opt.v
                              ? "var(--bg-card)"
                              : "transparent",
                          fontWeight:
                            appearance.caption_presentation === opt.v ? 600 : 400,
                          boxShadow:
                            appearance.caption_presentation === opt.v
                              ? "0 1px 2px rgba(0,0,0,0.08)"
                              : "none",
                        }}
                      >
                        {opt.l}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              {/* Corners & Background color */}
              <div className="flex items-center justify-between gap-3">
                <span className="text-[12.5px]" style={{ color: "var(--text-secondary)" }}>
                  边角 / 背景色
                </span>
                <div className="flex items-center gap-2.5">
                  <div
                    className="inline-flex rounded-lg p-0.5"
                    style={{ backgroundColor: "var(--bg-subtle)" }}
                  >
                    {(
                      [
                        { v: "round", l: "圆角" },
                        { v: "square", l: "直角" },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.v}
                        type="button"
                        onClick={() => onPatchAppearance({ caption_corners: opt.v })}
                        className="cursor-pointer rounded-md px-2.5 py-1 text-[12px] transition-all"
                        style={{
                          backgroundColor:
                            appearance.caption_corners === opt.v
                              ? "var(--bg-card)"
                              : "transparent",
                          fontWeight:
                            appearance.caption_corners === opt.v ? 600 : 400,
                          boxShadow:
                            appearance.caption_corners === opt.v
                              ? "0 1px 2px rgba(0,0,0,0.08)"
                              : "none",
                        }}
                      >
                        {opt.l}
                      </button>
                    ))}
                  </div>

                  <input
                    type="color"
                    value={appearance.caption_background || "#1A1A1E"}
                    onChange={(e) =>
                      onPatchAppearance({
                        caption_background: e.target.value.toUpperCase(),
                      })
                    }
                    className="h-7 w-9 cursor-pointer rounded-md border bg-transparent p-0.5"
                    style={{ borderColor: "var(--border-strong)" }}
                    title="字幕背景色"
                  />
                </div>
              </div>

              {/* Geometry & Port */}
              <div className="flex items-center justify-between gap-3">
                <span className="text-[12.5px]" style={{ color: "var(--text-secondary)" }}>
                  窗口位置 (WxH+X+Y)
                </span>
                <input
                  type="text"
                  value={settings.overlay_geometry}
                  onChange={(e) =>
                    onPatchSettings({ overlay_geometry: e.target.value })
                  }
                  placeholder="1350x260+45+620"
                  className="font-mono-code w-[220px] rounded-lg border px-2.5 py-1.5 text-[12px] outline-none focus:border-blue-500"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                />
              </div>

              <div className="flex items-center justify-between gap-3">
                <span className="text-[12.5px]" style={{ color: "var(--text-secondary)" }}>
                  本地服务端口
                </span>
                <input
                  type="text"
                  value={settings.port}
                  onChange={(e) => onPatchSettings({ port: e.target.value })}
                  placeholder="8765"
                  className="font-mono-code w-[120px] rounded-lg border px-2.5 py-1.5 text-[12px] outline-none focus:border-blue-500"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                />
              </div>
            </div>

            <hr style={{ borderColor: "var(--border-subtle)" }} />

            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="flex items-center gap-5">
                <label className="flex cursor-pointer items-center gap-2 text-[12.5px]">
                  <input
                    type="checkbox"
                    checked={settings.overlay_enabled}
                    onChange={(e) =>
                      onPatchSettings({ overlay_enabled: e.target.checked })
                    }
                    className="h-4 w-4 rounded accent-blue-500"
                  />
                  启用桌面透明字幕窗
                </label>

                <label className="flex cursor-pointer items-center gap-2 text-[12.5px]">
                  <input
                    type="checkbox"
                    checked={settings.overlay_show_source}
                    onChange={(e) =>
                      onPatchSettings({ overlay_show_source: e.target.checked })
                    }
                    className="h-4 w-4 rounded accent-blue-500"
                  />
                  同时显示日文原文（桌面模式）
                </label>
              </div>

              <button
                type="button"
                onClick={onResetAppearance}
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12px] font-medium transition-colors hover:opacity-90"
                style={{
                  backgroundColor: "var(--bg-subtle)",
                  borderColor: "var(--border-strong)",
                }}
              >
                <RotateCcw className="h-3.5 w-3.5" />
                恢复默认样式
              </button>
            </div>
          </div>
        </section>
      </div>
    </div>
  );
}

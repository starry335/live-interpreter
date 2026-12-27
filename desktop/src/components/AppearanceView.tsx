import { useEffect, useState, type CSSProperties } from "react";
import { Palette, RotateCcw, Type } from "lucide-react";
import type { AppMeta, AppSettings, PresetColorBank, SubtitleAppearance } from "../types";

const DEFAULT_COLOR_BANK: PresetColorBank = {
  caption_ink: "",
  history_ink: "",
  outline_color: "",
  caption_background: "#1A1A1E",
};

interface AppearanceViewProps {
  meta: AppMeta;
  settings: AppSettings;
  appearance: SubtitleAppearance;
  onPatchSettings: (patch: Partial<AppSettings>) => void;
  onPatchAppearance: (patch: Partial<SubtitleAppearance>) => void;
  onResetAppearance: () => void;
}

function hexToRgba(hex: string, alpha: number): string {
  const clean = (hex || "#1A1A1E").replace("#", "");
  if (clean.length !== 6) return `rgba(26, 26, 30, ${alpha})`;
  const r = parseInt(clean.slice(0, 2), 16);
  const g = parseInt(clean.slice(2, 4), 16);
  const b = parseInt(clean.slice(4, 6), 16);
  return `rgba(${r}, ${g}, ${b}, ${alpha})`;
}

function dimHex(hex: string, factor = 0.62): string {
  const clean = (hex || "#FFFFFF").replace("#", "");
  if (clean.length !== 6) return "#9E9E9E";
  const r = Math.floor(parseInt(clean.slice(0, 2), 16) * factor);
  const g = Math.floor(parseInt(clean.slice(2, 4), 16) * factor);
  const b = Math.floor(parseInt(clean.slice(4, 6), 16) * factor);
  return `#${[r, g, b].map((v) => v.toString(16).padStart(2, "0")).join("").toUpperCase()}`;
}

interface OutlinedPreviewLineProps {
  text: string;
  fontSize: number;
  isCurrent: boolean;
  fillColor: string;
  outerRimColor: string;
  accentColor: string;
  hasAccent: boolean;
  isGradient: boolean;
  outlineFactor: number;
  lineBgColor: string;
  lineRadius: number;
  inkOpacity?: number;
}

function OutlinedPreviewLine({
  text,
  fontSize,
  isCurrent,
  fillColor,
  outerRimColor,
  accentColor,
  hasAccent,
  isGradient,
  outlineFactor,
  lineBgColor,
  lineRadius,
  inkOpacity = 1,
}: OutlinedPreviewLineProps) {
  const themeW = Math.max(1.0, fontSize * 0.0526);
  const rimW = Math.max(0.5, fontSize * 0.0263);
  const outerStrokePx = 2 * (themeW + rimW) * outlineFactor;
  const accentStrokePx = hasAccent ? 2 * themeW * outlineFactor : 0;
  const showAccent = hasAccent && accentStrokePx > 0;
  const hasLineBg = lineBgColor !== "transparent";

  const sharedInkStyle: CSSProperties = hasLineBg
    ? {
        borderRadius: `${lineRadius}px`,
        padding: "2px 10px",
        WebkitBoxDecorationBreak: "clone",
        boxDecorationBreak: "clone",
      }
    : {};

  return (
    <div
      className={`grid leading-snug ${isCurrent ? "font-bold" : "font-normal"}`}
      style={{ fontSize: `${fontSize}px` }}
    >
      {/* Independent per-line background plate (unaffected by history text opacity) */}
      {hasLineBg && (
        <div aria-hidden="true" style={{ gridArea: "1 / 1", minWidth: 0 }}>
          <span
            style={{
              ...sharedInkStyle,
              backgroundColor: lineBgColor,
              color: "transparent",
            }}
          >
            {text}
          </span>
        </div>
      )}

      {/* 3-layer ink stack (outer dark rim -> optional member outline -> crisp fill) */}
      <div
        style={{
          gridArea: "1 / 1",
          display: "grid",
          minWidth: 0,
          opacity: inkOpacity,
        }}
      >
        <div aria-hidden="true" style={{ gridArea: "1 / 1", minWidth: 0 }}>
          <span
            style={{
              ...sharedInkStyle,
              backgroundColor: "transparent",
              color: "transparent",
              WebkitTextStroke:
                outerStrokePx > 0
                  ? `${outerStrokePx.toFixed(2)}px ${outerRimColor}`
                  : "0px transparent",
              textShadow: "2px 3px 0 rgba(0, 0, 0, 0.33)",
            }}
          >
            {text}
          </span>
        </div>

        {showAccent && (
          <div aria-hidden="true" style={{ gridArea: "1 / 1", minWidth: 0 }}>
            <span
              style={{
                ...sharedInkStyle,
                backgroundColor: "transparent",
                color: "transparent",
                WebkitTextStroke: `${accentStrokePx.toFixed(2)}px ${accentColor}`,
              }}
            >
              {text}
            </span>
          </div>
        )}

        <div style={{ gridArea: "1 / 1", minWidth: 0 }}>
          <span style={{ ...sharedInkStyle, backgroundColor: "transparent" }}>
            <span
              className={
                isGradient
                  ? isCurrent
                    ? "mewtype-gradient-text"
                    : "mewtype-gradient-text-history"
                  : undefined
              }
              style={{
                WebkitTextStroke: "0px transparent",
                color: isGradient ? "transparent" : fillColor,
              }}
            >
              {text}
            </span>
          </span>
        </div>
      </div>
    </div>
  );
}

function HexColorInput({
  ariaLabel,
  value,
  placeholder,
  onCommit,
}: {
  ariaLabel: string;
  value: string;
  placeholder: string;
  onCommit: (hex: string) => void;
}) {
  const [draft, setDraft] = useState(value);
  useEffect(() => {
    setDraft(value);
  }, [value]);
  return (
    <input
      aria-label={ariaLabel}
      value={draft}
      placeholder={placeholder}
      maxLength={7}
      spellCheck={false}
      onChange={(e) => {
        const next = e.target.value;
        setDraft(next);
        const hex = next.replace(/^#/, "");
        if (/^[0-9a-f]{6}$/i.test(hex)) {
          onCommit(`#${hex.toUpperCase()}`);
        }
      }}
      onBlur={() => setDraft(value)}
      className="font-mono-code w-[76px] rounded-md border px-1.5 py-1 text-[11.5px] outline-none focus:border-blue-500"
      style={{
        backgroundColor: "var(--bg-input)",
        borderColor: "var(--border-strong)",
        color: "var(--text-primary)",
      }}
    />
  );
}

export function AppearanceView({
  meta,
  settings,
  appearance,
  onPatchSettings,
  onPatchAppearance,
  onResetAppearance,
}: AppearanceViewProps) {
  const [portDraft, setPortDraft] = useState(settings.port);
  useEffect(() => {
    setPortDraft(settings.port);
  }, [settings.port]);
  const commitPort = () => {
    const parsed = Number.parseInt(portDraft.trim(), 10);
    const valid = Number.isFinite(parsed) && parsed >= 1024 && parsed <= 65535 ? String(parsed) : "8765";
    setPortDraft(valid);
    if (valid !== settings.port) {
      onPatchSettings({ port: valid });
    }
  };
  const presets = meta.color_presets;
  const selectedPreset =
    presets.find((p) => p.id === appearance.active_preset) ||
    presets.find((p) => p.label === settings.overlay_color) ||
    presets[0];

  const presetColors = appearance.preset_colors || {};

  const applyPresetBank = (presetId: string, bank: PresetColorBank) => {
    onPatchAppearance({
      ...bank,
      active_preset: presetId,
      preset_colors: { ...presetColors, [presetId]: bank },
    });
  };

  const patchPresetColor = (field: keyof PresetColorBank, value: string) => {
    const currentBank: PresetColorBank = {
      caption_ink: appearance.caption_ink || "",
      history_ink: appearance.history_ink || "",
      outline_color: appearance.outline_color || "",
      caption_background: appearance.caption_background || "#1A1A1E",
      [field]: value,
    };
    applyPresetBank(selectedPreset.id, currentBank);
  };

  const previewFontSize = Math.min(
    30,
    Math.max(15, Math.round(appearance.overlay_font_size * 0.78))
  );
  const bgOpacity = Math.max(0, Math.min(100, appearance.caption_opacity)) / 100;
  const radius = appearance.caption_corners === "square" ? 0 : 12;
  const lineRadius = appearance.caption_corners === "square" ? 0 : 8;
  const widthScale = Math.max(0.5, Math.min(1.8, (appearance.caption_width || 100) / 100));

  const alignClass =
    appearance.caption_align === "left"
      ? "items-start text-left"
      : appearance.caption_align === "right"
        ? "items-end text-right"
        : "items-center text-center";

  const presetHex = (selectedPreset?.hex || "#FFFFFF").toUpperCase();
  const presetStyle =
    presetHex === "#FFFFFF"
      ? "default"
      : presetHex === "#FFEE55" || presetHex === "#FFBBCC"
        ? "light"
        : "normal";
  const rawInk = appearance.caption_ink || "";
  const rawHistoryInk = appearance.history_ink || "";
  const rawOutline = appearance.outline_color || "";
  const customInk = /^#[0-9A-F]{6}$/i.test(rawInk) ? rawInk.toUpperCase() : "";
  const customHistoryInk = /^#[0-9A-F]{6}$/i.test(rawHistoryInk)
    ? rawHistoryInk.toUpperCase()
    : "";
  const customOutline = /^#[0-9A-F]{6}$/i.test(rawOutline)
    ? rawOutline.toUpperCase()
    : "";
  const isGradientCurrent = Boolean(selectedPreset?.gradient) && !customInk;
  const isGradientHistory = Boolean(selectedPreset?.gradient) && !customHistoryInk;
  const hasAccent = presetStyle === "normal" && !selectedPreset?.gradient && !customOutline;
  const outerRimColor = customOutline || "#08080C";
  const displayOutlineColor = customOutline || (hasAccent ? presetHex : "#08080C");
  const outlineFactor = Math.max(
    0,
    Math.min(2.5, (appearance.outline_percent ?? 100) / 100)
  );
  const historyTransparency = Math.max(
    0,
    Math.min(100, Number(appearance.history_transparency ?? 0))
  );
  const historyOpacity = 1 - historyTransparency / 100;

  const currentFill =
    customInk || (presetStyle === "light" && !selectedPreset?.gradient ? presetHex : "#FFFFFF");
  const historyFill = customHistoryInk
    ? customHistoryInk
    : customInk
      ? customInk === "#22212A"
        ? "#646070"
        : dimHex(customInk, 0.62)
      : selectedPreset?.id === "arale"
        ? "#B8AA2E"
        : dimHex(currentFill, presetStyle === "light" ? 0.82 : 0.62);

  const byLine = appearance.caption_presentation === "lines";
  const bgColor =
    bgOpacity > 0
      ? hexToRgba(appearance.caption_background, bgOpacity)
      : "transparent";
  const cardBgColor = byLine ? "transparent" : bgColor;
  const lineBgColor = byLine ? bgColor : "transparent";
  const previewFontFamily = appearance.overlay_font
    ? `${JSON.stringify(appearance.overlay_font)}, "PingFang SC", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif`
    : undefined;

  const selectedFontLabel =
    settings.overlay_font || meta.font_options[0]?.label || "";

  const colorRows: Array<{
    field: "caption_ink" | "history_ink" | "outline_color";
    label: string;
    resolved: string;
    isCustom: boolean;
    isGradientPlaceholder: boolean;
  }> = [
    {
      field: "caption_ink",
      label: "当前句",
      resolved: currentFill,
      isCustom: Boolean(customInk),
      isGradientPlaceholder: isGradientCurrent,
    },
    {
      field: "history_ink",
      label: "上一句及更早字幕",
      resolved: historyFill,
      isCustom: Boolean(customHistoryInk),
      isGradientPlaceholder: isGradientHistory,
    },
    {
      field: "outline_color",
      label: "描边",
      resolved: displayOutlineColor,
      isCustom: Boolean(customOutline),
      isGradientPlaceholder: false,
    },
  ];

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
              backgroundColor: cardBgColor,
              borderRadius: `${radius}px`,
              fontFamily: previewFontFamily,
              letterSpacing: `${appearance.caption_spacing || 0}px`,
              transform: `scaleX(${widthScale})`,
            }}
          >
            {settings.overlay_show_source && (
              <div
                className="leading-snug text-white/80"
                style={{
                  fontSize: `${Math.round(previewFontSize * 0.62)}px`,
                  textShadow:
                    "-1px -1px 1px #08080C, 1px -1px 1px #08080C, -1px 1px 1px #08080C, 1px 1px 1px #08080C",
                }}
              >
                仲町あられ「みんな、今日もゆめみたの配信ありがとう！」
              </div>
            )}

            <OutlinedPreviewLine
              text="上一句历史字幕会柔和压暗，方便区分最新内容"
              fontSize={Math.max(14, Math.round(previewFontSize * 0.9))}
              isCurrent={false}
              fillColor={historyFill}
              outerRimColor={outerRimColor}
              accentColor={presetHex}
              hasAccent={hasAccent}
              isGradient={isGradientHistory}
              outlineFactor={outlineFactor}
              lineBgColor={lineBgColor}
              lineRadius={lineRadius}
              inkOpacity={historyOpacity}
            />

            <OutlinedPreviewLine
              text="仲町阿拉蕾「大家今天也谢谢来看梦限大的直播！」"
              fontSize={previewFontSize}
              isCurrent={true}
              fillColor={currentFill}
              outerRimColor={outerRimColor}
              accentColor={presetHex}
              hasAccent={hasAccent}
              isGradient={isGradientCurrent}
              outlineFactor={outlineFactor}
              lineBgColor={lineBgColor}
              lineRadius={lineRadius}
              inkOpacity={1}
            />
          </div>
        </div>

        {/* Member Color Swatches + Per-Preset Color Overrides */}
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
            <span className="text-[11.5px] font-normal" style={{ color: "var(--text-secondary)" }}>
              每个预设独立保存文字、描边和背景色
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            {presets.map((preset) => {
              const selected = preset.id === selectedPreset.id;
              const savedBank = presetColors[preset.id];
              const customized =
                Boolean(savedBank) &&
                (Boolean(savedBank.caption_ink) ||
                  Boolean(savedBank.history_ink) ||
                  Boolean(savedBank.outline_color) ||
                  savedBank.caption_background !== "#1A1A1E");
              return (
                <button
                  key={preset.id}
                  type="button"
                  title={`${preset.label} · ${preset.role}`}
                  aria-pressed={selected}
                  onClick={() => applyPresetBank(preset.id, savedBank || DEFAULT_COLOR_BANK)}
                  className="relative flex cursor-pointer flex-col items-center gap-1.5 rounded-xl px-3 py-2 transition-all"
                  style={{
                    backgroundColor: selected ? "var(--accent-soft)" : "transparent",
                  }}
                >
                  <span
                    className="relative h-7 w-7 rounded-full transition-transform"
                    style={{
                      background: preset.gradient
                        ? "linear-gradient(180deg, #FF7788 0%, #0AAAF0 100%)"
                        : preset.hex,
                      boxShadow: selected
                        ? "0 0 0 2.5px var(--accent), inset 0 0 0 1px rgba(0,0,0,0.18)"
                        : "inset 0 0 0 1px rgba(128,128,128,0.35)",
                      transform: selected ? "scale(1.06)" : "scale(1)",
                    }}
                  >
                    {customized && (
                      <span
                        title="此预设已自定义颜色"
                        className="absolute -top-0.5 -right-0.5 h-2.5 w-2.5 rounded-full border border-white"
                        style={{ backgroundColor: "var(--accent)" }}
                      />
                    )}
                  </span>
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

          <div
            className="mt-4 grid grid-cols-2 gap-x-8 gap-y-3 border-t pt-3.5"
            style={{ borderColor: "var(--border-subtle)" }}
          >
            {colorRows.map((row) => (
              <div key={row.field} className="flex items-center gap-2.5 text-[12px]">
                <label className="flex cursor-pointer items-center gap-2 whitespace-nowrap">
                  <input
                    type="color"
                    aria-label={`${row.label}颜色`}
                    value={row.resolved}
                    onChange={(e) =>
                      patchPresetColor(row.field, e.target.value.toUpperCase())
                    }
                    className="h-7 w-9 cursor-pointer rounded-md border bg-transparent p-0.5"
                    style={{ borderColor: "var(--border-strong)" }}
                  />
                  <span style={{ color: "var(--text-secondary)" }}>{row.label}</span>
                </label>
                <HexColorInput
                  ariaLabel={`${row.label}色值`}
                  value={row.isGradientPlaceholder ? "" : row.resolved}
                  placeholder={row.isGradientPlaceholder ? "渐变" : row.resolved}
                  onCommit={(hex) => patchPresetColor(row.field, hex)}
                />
                <button
                  type="button"
                  title={`${row.label}恢复当前预设默认色`}
                  disabled={!row.isCustom}
                  onClick={() => patchPresetColor(row.field, "")}
                  className="ml-auto inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-lg border px-2.5 py-1 text-[11.5px] font-medium transition-opacity enabled:hover:opacity-90 disabled:cursor-default disabled:opacity-40"
                  style={{
                    backgroundColor: "var(--bg-subtle)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                >
                  <RotateCcw className="h-3 w-3" />
                  重置颜色
                </button>
              </div>
            ))}

            <label className="flex items-center justify-between gap-3 text-[12px] tabular-nums">
              <span className="whitespace-nowrap" style={{ color: "var(--text-secondary)" }}>
                上一句透明度 ({historyTransparency}%)
              </span>
              <input
                aria-label="上一句透明度"
                type="range"
                min={0}
                max={100}
                step={1}
                value={historyTransparency}
                onChange={(e) =>
                  onPatchAppearance({
                    history_transparency: Number(e.target.value),
                  })
                }
                className="native-slider w-[180px]"
              />
            </label>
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
              {/* Font & Port */}
              <div className="flex items-center justify-between gap-3">
                <span className="text-[12.5px]" style={{ color: "var(--text-secondary)" }}>
                  字体
                </span>
                <select
                  value={selectedFontLabel}
                  onChange={(e) => onPatchSettings({ overlay_font: e.target.value })}
                  className="w-[220px] rounded-lg border px-2.5 py-1.5 text-[12.5px] outline-none focus:border-blue-500"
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

              <div className="flex items-center justify-between gap-3">
                <span className="text-[12.5px]" style={{ color: "var(--text-secondary)" }}>
                  窗口位置 (WxH±X±Y)
                </span>
                <input
                  key={settings.overlay_geometry}
                  type="text"
                  title="宽×高±X±Y，左屏可用负数（回车或失焦后生效）"
                  defaultValue={settings.overlay_geometry}
                  onBlur={(e) => {
                    const trimmed = e.target.value.trim();
                    const match = /^(\d+)x(\d+)([+-]\d+)([+-]\d+)$/.exec(trimmed);
                    if (
                      match &&
                      Number(match[1]) >= 480 &&
                      Number(match[2]) >= 180 &&
                      match.slice(1).every((part) => Math.abs(Number(part)) < 100000)
                    ) {
                      if (trimmed !== settings.overlay_geometry) {
                        onPatchSettings({ overlay_geometry: trimmed });
                      }
                    } else {
                      e.target.value = settings.overlay_geometry;
                    }
                  }}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") e.currentTarget.blur();
                  }}
                  placeholder="1350x260+45+620"
                  className="font-mono-code w-[200px] rounded-lg border px-2.5 py-1.5 text-[12px] outline-none focus:border-blue-500"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                />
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
                <span className="whitespace-nowrap text-[12.5px] tabular-nums" style={{ color: "var(--text-secondary)" }}>
                  背景不透明度 ({appearance.caption_opacity}%)
                  {bgOpacity === 0 && <span className="ml-1 text-[11px] opacity-75">· 调高可见</span>}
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
                  className="native-slider w-[190px]"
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
                      patchPresetColor("caption_background", e.target.value.toUpperCase())
                    }
                    className="h-7 w-9 cursor-pointer rounded-md border bg-transparent p-0.5"
                    style={{ borderColor: "var(--border-strong)" }}
                    title="字幕背景色（按预设保存）"
                  />
                  <button
                    type="button"
                    title="恢复此预设默认背景色"
                    disabled={(appearance.caption_background || "#1A1A1E").toUpperCase() === "#1A1A1E"}
                    onClick={() => patchPresetColor("caption_background", "#1A1A1E")}
                    className="inline-flex cursor-pointer items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium transition-opacity enabled:hover:opacity-90 disabled:cursor-default disabled:opacity-40"
                    style={{
                      backgroundColor: "var(--bg-subtle)",
                      borderColor: "var(--border-strong)",
                    }}
                  >
                    <RotateCcw className="h-3 w-3" />
                    重置颜色
                  </button>
                </div>
              </div>

              {/* Port */}
              <div className="flex items-center justify-between gap-3">
                <span className="text-[12.5px]" style={{ color: "var(--text-secondary)" }}>
                  本地服务端口（OBS 浏览器源）
                </span>
                <input
                  type="text"
                  value={portDraft}
                  onChange={(e) => setPortDraft(e.target.value)}
                  onBlur={commitPort}
                  onKeyDown={(e) => {
                    if (e.key === "Enter") commitPort();
                  }}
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
                <button
                  type="button"
                  role="switch"
                  aria-checked={settings.overlay_show_source}
                  aria-label="同时显示日文原文"
                  onClick={() =>
                    onPatchSettings({ overlay_show_source: !settings.overlay_show_source })
                  }
                  className="inline-flex cursor-pointer items-center gap-2.5 text-[12.5px] font-medium"
                  style={{ color: "var(--text-primary)" }}
                >
                  <span
                    className="relative inline-flex h-[20px] w-[36px] shrink-0 items-center rounded-full transition-colors"
                    style={{
                      backgroundColor: settings.overlay_show_source
                        ? "var(--accent)"
                        : "var(--border-strong)",
                    }}
                  >
                    <span
                      className="inline-block h-[16px] w-[16px] rounded-full bg-white shadow-sm transition-transform"
                      style={{
                        transform: settings.overlay_show_source
                          ? "translateX(18px)"
                          : "translateX(2px)",
                      }}
                    />
                  </span>
                  同时显示日文原文
                </button>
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

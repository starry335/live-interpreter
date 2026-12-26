import { useState } from "react";
import { CheckCircle2, FileText, RefreshCw, Save, Trash2 } from "lucide-react";
import type { AppSettings, HotwordSections } from "../types";

interface HotwordsViewProps {
  settings: AppSettings;
  isRunning: boolean;
  source: string;
  sections: HotwordSections;
  onPatchSettings: (patch: Partial<AppSettings>) => void;
  onChangeSection: (section: keyof HotwordSections, value: string) => void;
  onChooseFile: () => void;
  onClearExternal: () => void;
  onReload: () => void;
  onSaveCustom: () => void;
}

const SECTIONS: {
  id: keyof HotwordSections;
  label: string;
  description: string;
}[] = [
  {
    id: "hotwords",
    label: "热词（识别+翻译）",
    description: "同时进入 ASR 词表和翻译术语表；格式：原文 => 译文",
  },
  {
    id: "aliases",
    label: "别名（只改译文）",
    description:
      "仅翻译阶段替换，不送 ASR；适合 ASR 常见误写。格式：原文 => 译文",
  },
  {
    id: "asr",
    label: "仅识别",
    description: "只进 ASR 词表，不强制翻译；每行一个原文",
  },
  {
    id: "asr-warm",
    label: "弱提示",
    description: "低权重识别提示；每行一个原文",
  },
  {
    id: "forbidden",
    label: "禁转改写",
    description: "译文出现左边写法就改成右边；格式：错写 => 正确写法",
  },
];

export function HotwordsView({
  settings,
  isRunning,
  source,
  sections,
  onPatchSettings,
  onChangeSection,
  onChooseFile,
  onClearExternal,
  onReload,
  onSaveCustom,
}: HotwordsViewProps) {
  const [activeTab, setActiveTab] = useState<keyof HotwordSections>("hotwords");
  const currentMeta = SECTIONS.find((s) => s.id === activeTab)!;

  return (
    <div className="flex h-full flex-col gap-3.5 overflow-hidden p-5">
      {/* Built-in Hotword Groups */}
      <section
        className="shrink-0 rounded-xl border p-4"
        style={{
          backgroundColor: "var(--bg-card)",
          borderColor: "var(--border-subtle)",
          boxShadow: "var(--shadow-card)",
        }}
      >
        <div className="mb-3 flex items-center gap-2 text-[14px] font-semibold">
          <CheckCircle2 className="h-4 w-4" style={{ color: "var(--accent)" }} />
          内置热词分组（梦限大 / BanG Dream!）
        </div>

        <div className="space-y-3">
          <div className="flex flex-wrap items-center gap-5">
            <label className="flex cursor-pointer items-center gap-2 text-[12.5px]">
              <input
                type="checkbox"
                checked={settings.hotword_mewtype}
                onChange={(e) =>
                  onPatchSettings({ hotword_mewtype: e.target.checked })
                }
                className="h-4 w-4 rounded accent-blue-500"
              />
              梦限大通用（本团成员/团名/高频词）
            </label>
            <label className="flex cursor-pointer items-center gap-2 text-[12.5px]">
              <input
                type="checkbox"
                checked={settings.hotword_bangdream}
                onChange={(e) =>
                  onPatchSettings({ hotword_bangdream: e.target.checked })
                }
                className="h-4 w-4 rounded accent-blue-500"
              />
              邦多利其他（MyGO/Mujica/关联团）
            </label>
            <label className="flex cursor-pointer items-center gap-2 text-[12.5px]">
              <input
                type="checkbox"
                checked={settings.hotword_family}
                onChange={(e) =>
                  onPatchSettings({ hotword_family: e.target.checked })
                }
                className="h-4 w-4 rounded accent-blue-500"
              />
              更远关系（家人/梗）
            </label>
          </div>

          <div className="flex items-center gap-2">
            <span
              className="shrink-0 text-[12.5px]"
              style={{ color: "var(--text-secondary)" }}
            >
              外部词表
            </span>
            <input
              type="text"
              value={settings.hotwords}
              onChange={(e) => onPatchSettings({ hotwords: e.target.value })}
              placeholder="留空则使用上方内置分组"
              className="flex-1 rounded-lg border px-2.5 py-1.5 text-[12.5px] outline-none focus:border-blue-500"
              style={{
                backgroundColor: "var(--bg-input)",
                borderColor: "var(--border-strong)",
                color: "var(--text-primary)",
              }}
            />
            <button
              type="button"
              onClick={onChooseFile}
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg border px-3 py-1.5 text-[12px] font-medium transition-colors hover:opacity-90"
              style={{
                backgroundColor: "var(--bg-subtle)",
                borderColor: "var(--border-strong)",
              }}
            >
              <FileText className="h-3.5 w-3.5" />
              选择文件…
            </button>
            <button
              type="button"
              onClick={onClearExternal}
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg border px-2.5 py-1.5 text-[12px] font-medium transition-colors hover:opacity-90"
              style={{
                backgroundColor: "var(--bg-subtle)",
                borderColor: "var(--border-strong)",
              }}
            >
              <Trash2 className="h-3.5 w-3.5" />
              清除
            </button>
          </div>
        </div>
      </section>

      {/* 5-Tab Segmented Editor */}
      <div className="flex min-h-0 flex-1 flex-col gap-2">
        <div
          className="grid grid-cols-5 rounded-xl p-1"
          style={{ backgroundColor: "var(--bg-subtle)" }}
        >
          {SECTIONS.map((sec) => {
            const active = activeTab === sec.id;
            return (
              <button
                key={sec.id}
                type="button"
                onClick={() => setActiveTab(sec.id)}
                className="cursor-pointer rounded-lg px-2 py-1.5 text-[12px] transition-all"
                style={{
                  backgroundColor: active ? "var(--bg-card)" : "transparent",
                  color: active ? "var(--text-primary)" : "var(--text-secondary)",
                  fontWeight: active ? 600 : 450,
                  boxShadow: active ? "0 1px 2px rgba(0,0,0,0.08)" : "none",
                }}
              >
                {sec.label}
              </button>
            );
          })}
        </div>

        <div className="text-[11.5px]" style={{ color: "var(--text-secondary)" }}>
          {currentMeta.description}
        </div>

        <textarea
          value={sections[activeTab] ?? ""}
          onChange={(e) => onChangeSection(activeTab, e.target.value)}
          spellCheck={false}
          className="font-mono-code min-h-0 flex-1 resize-none rounded-xl border p-3 text-[12.5px] leading-relaxed outline-none select-text focus:border-blue-500"
          style={{
            backgroundColor: "var(--bg-card)",
            borderColor: "var(--border-strong)",
            color: "var(--text-primary)",
          }}
        />

        <div className="flex items-center justify-between gap-3 pt-0.5">
          <div
            className="min-w-0 flex-1 truncate text-[11.5px]"
            style={{ color: "var(--text-secondary)" }}
            title={source}
          >
            当前来源：{source || "未找到词表文件"}
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button
              type="button"
              onClick={onReload}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12px] font-medium transition-colors hover:opacity-90"
              style={{
                backgroundColor: "var(--bg-subtle)",
                borderColor: "var(--border-strong)",
              }}
            >
              <RefreshCw className="h-3.5 w-3.5" />
              重新加载
            </button>
            <button
              type="button"
              disabled={isRunning}
              onClick={onSaveCustom}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-[12px] font-semibold text-white transition-opacity disabled:cursor-not-allowed disabled:opacity-45"
              style={{ backgroundColor: "var(--accent)" }}
            >
              <Save className="h-3.5 w-3.5" />
              保存为个人词表
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

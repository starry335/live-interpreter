import { useMemo, useState } from "react";
import {
  AlertTriangle,
  Check,
  CheckCircle2,
  Code2,
  FileText,
  Loader2,
  RefreshCw,
  Save,
  Search,
  Sparkles,
  Tag,
  Trash2,
  X,
} from "lucide-react";
import type {
  AnalyzedHotwordItem,
  AppSettings,
  HotwordEntry,
  HotwordSections,
  HotwordTaxonomyOption,
} from "../types";

interface HotwordsViewProps {
  settings: AppSettings;
  isRunning: boolean;
  apiKeyConfigured: boolean;
  source: string;
  sections: HotwordSections;
  entries: HotwordEntry[];
  taxonomyKinds: HotwordTaxonomyOption[];
  taxonomyTiers: HotwordTaxonomyOption[];
  onPatchSettings: (patch: Partial<AppSettings>) => void;
  onChangeSection: (section: keyof HotwordSections, value: string) => void;
  onChooseFile: () => void;
  onClearExternal: () => void;
  onReload: () => void;
  onSaveCustom: (
    sectionsOverride?: HotwordSections,
    taxonomyUpdates?: Array<Record<string, unknown>>
  ) => Promise<void> | void;
  onAnalyzeHotwords: (
    terms: string,
    contextHint?: string
  ) => Promise<AnalyzedHotwordItem[]>;
  onCommitHotwords: (items: AnalyzedHotwordItem[]) => Promise<void>;
}

const SECTIONS: {
  id: keyof HotwordSections;
  label: string;
  shortLabel: string;
  description: string;
}[] = [
  {
    id: "hotwords",
    label: "热词（识别+翻译）",
    shortLabel: "热词",
    description: "同时进入 ASR 词表和翻译术语表，并由 Decision 按词性判定；格式：原文 => 译文",
  },
  {
    id: "candidates",
    label: "候选（防误触判定）",
    shortLabel: "候选",
    description: "不进 ASR，命中时交 Decision 判定是否为普通词/口水词；适合短假名与同音词",
  },
  {
    id: "aliases",
    label: "别名（只改译文）",
    shortLabel: "别名",
    description: "仅翻译阶段替换，不送 ASR；适合 ASR 常见误写。格式：原文 => 译文",
  },
  {
    id: "asr",
    label: "仅识别",
    shortLabel: "仅识别",
    description: "只进 ASR 词表，不强制翻译；每行一个原文",
  },
  {
    id: "asr-warm",
    label: "弱提示",
    shortLabel: "弱提示",
    description: "低权重识别提示；每行一个原文",
  },
  {
    id: "forbidden",
    label: "禁转改写",
    shortLabel: "禁转",
    description: "译文出现左边写法就改成右边；格式：错写 => 正确写法",
  },
];

const KIND_BADGE_STYLES: Record<
  string,
  { short: string; bg: string; color: string; border: string }
> = {
  person: {
    short: "人物",
    bg: "rgba(59, 130, 246, 0.13)",
    color: "#3B82F6",
    border: "rgba(59, 130, 246, 0.32)",
  },
  band: {
    short: "乐队",
    bg: "rgba(236, 72, 153, 0.13)",
    color: "#EC4899",
    border: "rgba(236, 72, 153, 0.32)",
  },
  work: {
    short: "作品",
    bg: "rgba(139, 92, 246, 0.13)",
    color: "#8B5CF6",
    border: "rgba(139, 92, 246, 0.32)",
  },
  game: {
    short: "游戏",
    bg: "rgba(16, 185, 129, 0.13)",
    color: "#10B981",
    border: "rgba(16, 185, 129, 0.32)",
  },
  song: {
    short: "歌曲",
    bg: "rgba(245, 158, 11, 0.14)",
    color: "#D97706",
    border: "rgba(245, 158, 11, 0.34)",
  },
  mascot: {
    short: "吉祥物",
    bg: "rgba(249, 115, 22, 0.13)",
    color: "#EA580C",
    border: "rgba(249, 115, 22, 0.32)",
  },
  company: {
    short: "公司",
    bg: "rgba(100, 116, 139, 0.15)",
    color: "#64748B",
    border: "rgba(100, 116, 139, 0.35)",
  },
  gag: {
    short: "梗/称呼",
    bg: "rgba(244, 63, 94, 0.13)",
    color: "#E11D48",
    border: "rgba(244, 63, 94, 0.32)",
  },
  unknown: {
    short: "未标注",
    bg: "rgba(148, 163, 184, 0.14)",
    color: "#94A3B8",
    border: "rgba(148, 163, 184, 0.30)",
  },
};

const TIER_SHORT: Record<number, string> = {
  1: "T1 本团",
  2: "T2 关联",
  3: "T3 联动",
};

const DEFAULT_KINDS: HotwordTaxonomyOption[] = [
  { id: "person", label: "人物（成员/角色/人名昵称）" },
  { id: "band", label: "乐队/组合" },
  { id: "work", label: "作品/企划" },
  { id: "game", label: "游戏" },
  { id: "song", label: "歌曲" },
  { id: "mascot", label: "吉祥物/玩偶/宠物" },
  { id: "company", label: "公司/企业" },
  { id: "gag", label: "梗/固定玩笑称呼" },
];

export function HotwordsView({
  settings,
  isRunning,
  apiKeyConfigured,
  source,
  sections,
  entries,
  taxonomyKinds,
  onPatchSettings,
  onChangeSection,
  onChooseFile,
  onClearExternal,
  onReload,
  onSaveCustom,
  onAnalyzeHotwords,
  onCommitHotwords,
}: HotwordsViewProps) {
  const [activeTab, setActiveTab] = useState<keyof HotwordSections>("hotwords");
  const [viewMode, setViewMode] = useState<"visual" | "raw">("visual");
  const [searchQuery, setSearchQuery] = useState("");

  // Lightweight background onboarding state (no terminal: input -> spinner -> tag review -> confirm)
  const [rawInput, setRawInput] = useState("");
  const [isAnalyzing, setIsAnalyzing] = useState(false);
  const [isCommitting, setIsCommitting] = useState(false);
  const [pendingItems, setPendingItems] = useState<AnalyzedHotwordItem[]>([]);
  const [analyzeError, setAnalyzeError] = useState("");

  const kindOptions = taxonomyKinds.length > 0 ? taxonomyKinds : DEFAULT_KINDS;
  const currentMeta = SECTIONS.find((s) => s.id === activeTab) ?? SECTIONS[0];

  const countBySection = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const sec of SECTIONS) counts[sec.id] = 0;
    for (const item of entries) {
      counts[item.section] = (counts[item.section] || 0) + 1;
    }
    return counts;
  }, [entries]);

  const filteredEntries = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return entries.filter((item) => {
      if (!q && item.section !== activeTab) return false;
      if (!q) return true;
      const badge = KIND_BADGE_STYLES[item.kind]?.short || item.kind;
      return (
        item.source.toLowerCase().includes(q) ||
        item.target.toLowerCase().includes(q) ||
        item.note.toLowerCase().includes(q) ||
        badge.toLowerCase().includes(q) ||
        item.kind.toLowerCase().includes(q)
      );
    });
  }, [entries, activeTab, searchQuery]);

  const selectedPendingCount = pendingItems.filter((item) => item.selected !== false).length;

  const handleAnalyze = async () => {
    const trimmed = rawInput.trim();
    if (!trimmed || isAnalyzing) return;
    setAnalyzeError("");
    setIsAnalyzing(true);
    try {
      const analyzed = await onAnalyzeHotwords(trimmed);
      setPendingItems(
        analyzed.map((item) => ({
          ...item,
          selected: true,
          include_extra_surfaces: (item.extra_surfaces || []).length > 0,
        }))
      );
    } catch (err) {
      setAnalyzeError(String((err as Error).message || err));
    } finally {
      setIsAnalyzing(false);
    }
  };

  const handleConfirmPending = async () => {
    const chosen = pendingItems.filter((item) => item.selected !== false);
    if (chosen.length === 0 || isCommitting) return;
    setIsCommitting(true);
    setAnalyzeError("");
    try {
      await onCommitHotwords(chosen);
      setPendingItems([]);
      setRawInput("");
    } catch (err) {
      setAnalyzeError(String((err as Error).message || err));
    } finally {
      setIsCommitting(false);
    }
  };

  const updatePendingItem = (
    idx: number,
    patch: Partial<AnalyzedHotwordItem>
  ) => {
    setPendingItems((prev) =>
      prev.map((item, i) => (i === idx ? { ...item, ...patch } : item))
    );
  };

  const handleUpdateEntryKind = async (entry: HotwordEntry, nextKind: string) => {
    await onSaveCustom(sections, [
      {
        source: entry.source,
        target: entry.target,
        kind: nextKind,
        tier: entry.tier,
        group: entry.group,
        entity: entry.entity || entry.target || entry.source,
        note: entry.note,
      },
    ]);
  };

  const handleDeleteEntry = async (entry: HotwordEntry) => {
    const secLines = (sections[entry.section] || "")
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);
    const nextLines = secLines.filter((line) => {
      const left =
        entry.section === "asr" || entry.section === "asr-warm"
          ? line
          : (line.split("=>")[0] || "").trim().replace(/^[~!]+/, "");
      return left.toLowerCase() !== entry.source.toLowerCase();
    });
    const nextSections: HotwordSections = {
      ...sections,
      [entry.section]: nextLines.join("\n"),
    };
    onChangeSection(entry.section, nextSections[entry.section]);
    await onSaveCustom(nextSections);
  };

  return (
    <div className="flex h-full flex-col gap-3 overflow-hidden p-5">
      {/* Lightweight Smart Hotword Onboarding Bar (No Terminal) */}
      <section
        className="shrink-0 rounded-xl border p-3.5"
        style={{
          backgroundColor: "var(--bg-card)",
          borderColor: "var(--border-subtle)",
          boxShadow: "var(--shadow-card)",
        }}
      >
        <div className="mb-2 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-[13.5px] font-semibold">
            <Sparkles className="h-4 w-4" style={{ color: "var(--accent)" }} />
            智能添加热词（Qwen3.8-Max 联网标词性 → 接入 Decision）
          </div>
          {isRunning && (
            <span
              className="rounded-full px-2 py-0.5 text-[11px] font-medium"
              style={{
                backgroundColor: "rgba(34, 160, 85, 0.13)",
                color: "var(--success)",
              }}
            >
              支持同传运行中实时热重载
            </span>
          )}
        </div>

        <div className="flex items-start gap-2">
          <textarea
            rows={2}
            value={rawInput}
            onChange={(e) => setRawInput(e.target.value)}
            onKeyDown={(e) => {
              if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                e.preventDefault();
                void handleAnalyze();
              }
            }}
            placeholder="输入 1 个或多个热词（每行或逗号分隔），支持纯原文或「原文 => 译文」，如：あめち => 阿拉蕾、エルデンリング"
            disabled={isAnalyzing || isCommitting}
            className="min-h-[52px] flex-1 resize-none rounded-lg border px-2.5 py-1.5 text-[12.5px] leading-snug outline-none focus:border-blue-500 disabled:opacity-60"
            style={{
              backgroundColor: "var(--bg-input)",
              borderColor: "var(--border-strong)",
              color: "var(--text-primary)",
            }}
          />
          <button
            type="button"
            disabled={!rawInput.trim() || isAnalyzing || isCommitting || !apiKeyConfigured}
            onClick={() => void handleAnalyze()}
            title={
              apiKeyConfigured
                ? "后台并行联网调研每个热词的背景与词性，确认后统一写入"
                : "请先在「音频与引擎」填写阿里云百炼 API Key"
            }
            className="inline-flex h-[52px] shrink-0 cursor-pointer items-center gap-1.5 rounded-lg px-3.5 text-[12.5px] font-semibold text-white transition-opacity disabled:cursor-not-allowed disabled:opacity-45"
            style={{ backgroundColor: "var(--accent)" }}
          >
            {isAnalyzing ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                正在标注词性…
              </>
            ) : (
              <>
                <Sparkles className="h-3.5 w-3.5" />
                添加并标词性
              </>
            )}
          </button>
        </div>

        {isAnalyzing && (
          <div
            className="mt-2 flex items-center gap-2 rounded-lg px-2.5 py-1.5 text-[12px]"
            style={{
              backgroundColor: "var(--accent-soft)",
              color: "var(--text-primary)",
            }}
          >
            <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" style={{ color: "var(--accent)" }} />
            正在通过 Qwen3.8-Max 联网调研热词背景、判断词性（人物/游戏/乐队/歌曲/梗）并校验防误触规则，请稍候…
          </div>
        )}

        {analyzeError && (
          <div className="mt-2 flex items-center gap-1.5 rounded-lg bg-red-500/10 px-2.5 py-1.5 text-[12px] text-red-500">
            <AlertTriangle className="h-3.5 w-3.5 shrink-0" />
            <span>{analyzeError}</span>
          </div>
        )}

        {/* Pending Tag Review & Confirmation Strip */}
        {pendingItems.length > 0 && (
          <div
            className="mt-2.5 rounded-xl border p-2.5"
            style={{
              backgroundColor: "var(--bg-subtle)",
              borderColor: "var(--border-strong)",
            }}
          >
            <div className="mb-2 flex items-center justify-between gap-2">
              <div className="flex items-center gap-1.5 text-[12px] font-semibold">
                <Tag className="h-3.5 w-3.5" style={{ color: "var(--accent)" }} />
                词性标注完成（可微调标签，点「确定添加」写入词库与 Decision 层）
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setPendingItems([])}
                  disabled={isCommitting}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-md border px-2 py-1 text-[11.5px] font-medium hover:opacity-90"
                  style={{
                    backgroundColor: "var(--bg-card)",
                    borderColor: "var(--border-strong)",
                  }}
                >
                  <X className="h-3 w-3" />
                  取消
                </button>
                <button
                  type="button"
                  disabled={selectedPendingCount === 0 || isCommitting}
                  onClick={() => void handleConfirmPending()}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-md px-3 py-1 text-[11.5px] font-semibold text-white transition-opacity disabled:opacity-45"
                  style={{ backgroundColor: "var(--accent)" }}
                >
                  {isCommitting ? (
                    <Loader2 className="h-3 w-3 animate-spin" />
                  ) : (
                    <Check className="h-3 w-3" />
                  )}
                  确定添加（{selectedPendingCount}）
                </button>
              </div>
            </div>

            <div className="max-h-[185px] space-y-1.5 overflow-y-auto pr-0.5">
              {pendingItems.map((item, idx) => {
                const badge = KIND_BADGE_STYLES[item.kind] || KIND_BADGE_STYLES.unknown;
                return (
                  <div
                    key={`${item.input}-${idx}`}
                    className="rounded-lg border px-2.5 py-2"
                    style={{
                      backgroundColor: "var(--bg-card)",
                      borderColor: "var(--border-subtle)",
                      opacity: item.selected === false ? 0.5 : 1,
                    }}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <input
                        type="checkbox"
                        checked={item.selected !== false}
                        onChange={(e) =>
                          updatePendingItem(idx, { selected: e.target.checked })
                        }
                        className="h-3.5 w-3.5 rounded accent-blue-500"
                      />
                      <input
                        type="text"
                        value={item.source}
                        onChange={(e) =>
                          updatePendingItem(idx, { source: e.target.value })
                        }
                        className="font-mono-code w-[128px] rounded border px-1.5 py-0.5 text-[12px] outline-none focus:border-blue-500"
                        style={{
                          backgroundColor: "var(--bg-input)",
                          borderColor: "var(--border-strong)",
                        }}
                      />
                      <span className="text-[11.5px]" style={{ color: "var(--text-tertiary)" }}>
                        =&gt;
                      </span>
                      <input
                        type="text"
                        value={item.target}
                        onChange={(e) =>
                          updatePendingItem(idx, { target: e.target.value })
                        }
                        className="w-[128px] rounded border px-1.5 py-0.5 text-[12px] font-medium outline-none focus:border-blue-500"
                        style={{
                          backgroundColor: "var(--bg-input)",
                          borderColor: "var(--border-strong)",
                        }}
                      />

                      {/* Colored Kind Tag selector */}
                      <select
                        aria-label="词性"
                        value={item.kind}
                        onChange={(e) =>
                          updatePendingItem(idx, { kind: e.target.value })
                        }
                        className="cursor-pointer rounded-full border px-2 py-0.5 text-[11px] font-semibold outline-none"
                        style={{
                          backgroundColor: badge.bg,
                          color: badge.color,
                          borderColor: badge.border,
                        }}
                      >
                        {kindOptions.map((opt) => (
                          <option key={String(opt.id)} value={String(opt.id)}>
                            {KIND_BADGE_STYLES[String(opt.id)]?.short || opt.label}
                          </option>
                        ))}
                      </select>

                      {/* Tier Tag selector */}
                      <select
                        aria-label="关系层级"
                        value={item.tier}
                        onChange={(e) =>
                          updatePendingItem(idx, { tier: Number(e.target.value) })
                        }
                        className="cursor-pointer rounded-full border px-2 py-0.5 text-[11px] font-medium outline-none"
                        style={{
                          backgroundColor: "var(--bg-subtle)",
                          borderColor: "var(--border-strong)",
                          color: "var(--text-secondary)",
                        }}
                      >
                        <option value={1}>T1 本团</option>
                        <option value={2}>T2 关联</option>
                        <option value={3}>T3 联动</option>
                      </select>

                      {/* Section Tag selector */}
                      <select
                        aria-label="分区"
                        value={item.section}
                        onChange={(e) =>
                          updatePendingItem(idx, {
                            section: e.target.value as keyof HotwordSections,
                          })
                        }
                        className="cursor-pointer rounded-full border px-2 py-0.5 text-[11px] font-medium outline-none"
                        style={{
                          backgroundColor: "var(--bg-subtle)",
                          borderColor: "var(--border-strong)",
                          color: "var(--text-secondary)",
                        }}
                      >
                        {SECTIONS.map((s) => (
                          <option key={s.id} value={s.id}>
                            [{s.shortLabel}]
                          </option>
                        ))}
                      </select>

                      {item.extra_surfaces && item.extra_surfaces.length > 0 && (
                        <label
                          className="ml-auto flex cursor-pointer items-center gap-1 rounded-full border px-2 py-0.5 text-[10.5px]"
                          style={{
                            backgroundColor: "var(--bg-subtle)",
                            borderColor: "var(--border-subtle)",
                            color: "var(--text-secondary)",
                          }}
                          title="同时加入建议的常见异体/片假名写法"
                        >
                          <input
                            type="checkbox"
                            checked={Boolean(item.include_extra_surfaces)}
                            onChange={(e) =>
                              updatePendingItem(idx, {
                                include_extra_surfaces: e.target.checked,
                              })
                            }
                            className="h-3 w-3 accent-blue-500"
                          />
                          +{item.extra_surfaces.join("/")}
                        </label>
                      )}
                    </div>

                    <div
                      className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 pl-5 text-[11px]"
                      style={{ color: "var(--text-secondary)" }}
                    >
                      {item.note && <span>背景：{item.note}</span>}
                      {item.decision_preview && (
                        <span style={{ color: "var(--text-tertiary)" }}>
                          判定：{item.decision_preview}
                        </span>
                      )}
                      {item.warnings?.map((w, wi) => (
                        <span key={wi} className="font-medium text-amber-500">
                          ⚠ {w}
                        </span>
                      ))}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </section>

      {/* Built-in Hotword Groups & External File */}
      <section
        className="shrink-0 rounded-xl border px-3.5 py-2.5"
        style={{
          backgroundColor: "var(--bg-card)",
          borderColor: "var(--border-subtle)",
          boxShadow: "var(--shadow-card)",
        }}
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-4">
            <span className="inline-flex items-center gap-1.5 text-[12.5px] font-semibold">
              <CheckCircle2 className="h-3.5 w-3.5" style={{ color: "var(--accent)" }} />
              内置分组
            </span>
            <label className="flex cursor-pointer items-center gap-1.5 text-[12px]">
              <input
                type="checkbox"
                checked={settings.hotword_mewtype}
                onChange={(e) =>
                  onPatchSettings({ hotword_mewtype: e.target.checked })
                }
                className="h-3.5 w-3.5 rounded accent-blue-500"
              />
              梦限大通用
            </label>
            <label className="flex cursor-pointer items-center gap-1.5 text-[12px]">
              <input
                type="checkbox"
                checked={settings.hotword_bangdream}
                onChange={(e) =>
                  onPatchSettings({ hotword_bangdream: e.target.checked })
                }
                className="h-3.5 w-3.5 rounded accent-blue-500"
              />
              邦多利其他
            </label>
            <label className="flex cursor-pointer items-center gap-1.5 text-[12px]">
              <input
                type="checkbox"
                checked={settings.hotword_family}
                onChange={(e) =>
                  onPatchSettings({ hotword_family: e.target.checked })
                }
                className="h-3.5 w-3.5 rounded accent-blue-500"
              />
              更远关系（家人/梗）
            </label>
          </div>

          <div className="flex items-center gap-1.5">
            <input
              type="text"
              value={settings.hotwords}
              onChange={(e) => onPatchSettings({ hotwords: e.target.value })}
              placeholder="外部词表（留空用内置分组）"
              className="w-[210px] rounded-lg border px-2 py-1 text-[11.5px] outline-none focus:border-blue-500"
              style={{
                backgroundColor: "var(--bg-input)",
                borderColor: "var(--border-strong)",
                color: "var(--text-primary)",
              }}
            />
            <button
              type="button"
              onClick={onChooseFile}
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg border px-2 py-1 text-[11.5px] font-medium hover:opacity-90"
              style={{
                backgroundColor: "var(--bg-subtle)",
                borderColor: "var(--border-strong)",
              }}
            >
              <FileText className="h-3 w-3" />
              选择…
            </button>
            <button
              type="button"
              onClick={onClearExternal}
              title="恢复使用内置热词分组"
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg border px-2 py-1 text-[11.5px] font-medium hover:opacity-90"
              style={{
                backgroundColor: "var(--bg-subtle)",
                borderColor: "var(--border-strong)",
              }}
            >
              <Trash2 className="h-3 w-3" />
              恢复内置
            </button>
          </div>
        </div>
      </section>

      {/* Main Hotword Browser: Visual Tag View (default) + Plain-Text Advanced Editor */}
      <div className="flex min-h-0 flex-1 flex-col gap-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div
            className="inline-flex flex-wrap rounded-xl p-0.5"
            style={{ backgroundColor: "var(--bg-subtle)" }}
          >
            {SECTIONS.map((sec) => {
              const active = activeTab === sec.id;
              const cnt = countBySection[sec.id] || 0;
              return (
                <button
                  key={sec.id}
                  type="button"
                  onClick={() => setActiveTab(sec.id)}
                  className="cursor-pointer rounded-lg px-2.5 py-1 text-[11.5px] transition-all"
                  style={{
                    backgroundColor: active ? "var(--bg-card)" : "transparent",
                    color: active ? "var(--text-primary)" : "var(--text-secondary)",
                    fontWeight: active ? 600 : 450,
                    boxShadow: active ? "0 1px 2px rgba(0,0,0,0.08)" : "none",
                  }}
                >
                  {sec.shortLabel}
                  <span className="ml-1 opacity-60 tabular-nums">{cnt}</span>
                </button>
              );
            })}
          </div>

          <div className="flex items-center gap-2">
            {viewMode === "visual" && (
              <div className="relative">
                <Search
                  className="pointer-events-none absolute top-1/2 left-2 h-3.5 w-3.5 -translate-y-1/2"
                  style={{ color: "var(--text-tertiary)" }}
                />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  placeholder="搜索词条/词性…"
                  className="w-[156px] rounded-lg border py-1 pr-2 pl-7 text-[11.5px] outline-none focus:border-blue-500"
                  style={{
                    backgroundColor: "var(--bg-input)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                />
              </div>
            )}

            <div
              className="inline-flex rounded-lg p-0.5"
              style={{ backgroundColor: "var(--bg-subtle)" }}
            >
              <button
                type="button"
                onClick={() => setViewMode("visual")}
                className="inline-flex cursor-pointer items-center gap-1 rounded-md px-2 py-1 text-[11.5px] transition-all"
                style={{
                  backgroundColor:
                    viewMode === "visual" ? "var(--bg-card)" : "transparent",
                  fontWeight: viewMode === "visual" ? 600 : 400,
                }}
              >
                <Tag className="h-3 w-3" />
                词性视图
              </button>
              <button
                type="button"
                onClick={() => setViewMode("raw")}
                className="inline-flex cursor-pointer items-center gap-1 rounded-md px-2 py-1 text-[11.5px] transition-all"
                style={{
                  backgroundColor:
                    viewMode === "raw" ? "var(--bg-card)" : "transparent",
                  fontWeight: viewMode === "raw" ? 600 : 400,
                }}
              >
                <Code2 className="h-3 w-3" />
                纯文本
              </button>
            </div>
          </div>
        </div>

        <div className="text-[11px]" style={{ color: "var(--text-secondary)" }}>
          {currentMeta.description}
        </div>

        {viewMode === "visual" ? (
          <div
            className="min-h-0 flex-1 overflow-y-auto rounded-xl border p-2"
            style={{
              backgroundColor: "var(--bg-card)",
              borderColor: "var(--border-subtle)",
            }}
          >
            {filteredEntries.length === 0 ? (
              <div
                className="flex h-full flex-col items-center justify-center gap-1 text-[12px]"
                style={{ color: "var(--text-tertiary)" }}
              >
                <span>{searchQuery ? "没有匹配的热词条目" : "当前分区暂无条目"}</span>
              </div>
            ) : (
              <div className="divide-y" style={{ borderColor: "var(--border-subtle)" }}>
                {filteredEntries.map((entry) => {
                  const badge =
                    KIND_BADGE_STYLES[entry.kind] || KIND_BADGE_STYLES.unknown;
                  return (
                    <div
                      key={entry.id}
                      className="flex items-center gap-2.5 px-2 py-1.5 text-[12px] transition-colors hover:bg-black/[0.02] dark:hover:bg-white/[0.03]"
                    >
                      <span className="font-mono-code min-w-[120px] shrink-0 font-medium">
                        {entry.source}
                      </span>
                      {entry.target && (
                        <>
                          <span style={{ color: "var(--text-tertiary)" }}>→</span>
                          <span className="min-w-[96px] shrink-0 font-semibold">
                            {entry.target}
                          </span>
                        </>
                      )}

                      {/* Interactive Kind Tag */}
                      <select
                        aria-label={`${entry.source} 词性`}
                        value={entry.kind}
                        onChange={(e) =>
                          void handleUpdateEntryKind(entry, e.target.value)
                        }
                        title="点击可调整该词条在 Decision 层的词性分类"
                        className="shrink-0 cursor-pointer rounded-full border px-2 py-0.5 text-[10.5px] font-semibold outline-none"
                        style={{
                          backgroundColor: badge.bg,
                          color: badge.color,
                          borderColor: badge.border,
                        }}
                      >
                        {entry.kind === "unknown" && (
                          <option value="unknown">未标注</option>
                        )}
                        {kindOptions.map((opt) => (
                          <option key={String(opt.id)} value={String(opt.id)}>
                            {KIND_BADGE_STYLES[String(opt.id)]?.short || opt.label}
                          </option>
                        ))}
                      </select>

                      <span
                        className="shrink-0 rounded-full border px-1.5 py-0.5 text-[10px]"
                        style={{
                          backgroundColor: "var(--bg-subtle)",
                          borderColor: "var(--border-subtle)",
                          color: "var(--text-secondary)",
                        }}
                      >
                        {TIER_SHORT[entry.tier] || `T${entry.tier}`}
                      </span>

                      {entry.custom_taxonomy && (
                        <span
                          className="shrink-0 rounded-full px-1.5 py-0.5 text-[10px] font-medium"
                          style={{
                            backgroundColor: "var(--accent-soft)",
                            color: "var(--accent)",
                          }}
                        >
                          自定义
                        </span>
                      )}

                      {searchQuery && (
                        <span
                          className="shrink-0 rounded px-1.5 py-0.5 text-[10px]"
                          style={{
                            backgroundColor: "var(--bg-subtle)",
                            color: "var(--text-tertiary)",
                          }}
                        >
                          [{SECTIONS.find((s) => s.id === entry.section)?.shortLabel}]
                        </span>
                      )}

                      <span
                        className="min-w-0 flex-1 truncate text-[11px]"
                        style={{ color: "var(--text-tertiary)" }}
                        title={entry.note}
                      >
                        {entry.note}
                      </span>

                      <button
                        type="button"
                        onClick={() => void handleDeleteEntry(entry)}
                        title="从词表移除此条"
                        className="shrink-0 cursor-pointer rounded p-1 opacity-55 transition-opacity hover:bg-red-500/10 hover:text-red-500 hover:opacity-100"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        ) : (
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
        )}

        <div className="flex items-center justify-between gap-3 pt-0.5">
          <div
            className="min-w-0 flex-1 truncate text-[11px]"
            style={{ color: "var(--text-secondary)" }}
            title={source}
          >
            当前来源：{source || "未找到词表文件"}（共 {entries.length} 条）
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <button
              type="button"
              onClick={onReload}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12px] font-medium hover:opacity-90"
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
              onClick={() => void onSaveCustom(sections)}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-[12px] font-semibold text-white transition-opacity hover:opacity-95"
              style={{ backgroundColor: "var(--accent)" }}
            >
              <Save className="h-3.5 w-3.5" />
              {isRunning ? "保存并实时生效" : "保存为个人词表"}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

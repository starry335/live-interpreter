import { useEffect, useState } from "react";
import {
  CheckCircle2,
  Download,
  FileText,
  FolderOpen,
  Loader2,
  ShieldCheck,
  X,
} from "lucide-react";
import { supervisorApi } from "../api";
import type { TranscriptDatesPayload, TranscriptExportResult } from "../types";

interface TranscriptExportModalProps {
  open: boolean;
  platform: string;
  onClose: () => void;
  onNotify: (message: string, kind?: "info" | "error") => void;
}

export function TranscriptExportModal({
  open,
  platform,
  onClose,
  onNotify,
}: TranscriptExportModalProps) {
  const [format, setFormat] = useState<"md" | "txt">("md");
  const [scope, setScope] = useState<"all" | "today" | "7d">("all");
  const [datesInfo, setDatesInfo] = useState<TranscriptDatesPayload | null>(null);
  const [exporting, setExporting] = useState(false);
  const [openingAction, setOpeningAction] = useState<"" | "editor" | "reveal">("");
  const [error, setError] = useState("");
  const [result, setResult] = useState<TranscriptExportResult | null>(null);

  const isMac = platform === "darwin";
  const editorLabel = isMac ? "文本编辑" : "记事本";
  const folderLabel = isMac ? "在访达中显示" : "打开文件位置";

  useEffect(() => {
    if (!open) return;
    setError("");
    void supervisorApi
      .transcriptDates()
      .then((info) => setDatesInfo(info))
      .catch(() => setDatesInfo(null));
  }, [open]);

  if (!open) return null;

  const handleExport = async () => {
    if (exporting) return;
    setExporting(true);
    setError("");
    try {
      const res = await supervisorApi.exportTranscriptLogs({ format, scope });
      setResult(res);
      onNotify(`已导出转写日志到桌面：${res.filename}`);
    } catch (err) {
      const msg = String((err as Error).message || err).replace(/^ValueError:\s*/i, "");
      setError(msg);
      onNotify(msg, "error");
    } finally {
      setExporting(false);
    }
  };

  const handleOpenFile = async (action: "editor" | "reveal") => {
    if (!result?.path || openingAction) return;
    setOpeningAction(action);
    try {
      await supervisorApi.openExportedFile(result.path, action);
    } catch (err) {
      onNotify(String((err as Error).message || err), "error");
    } finally {
      setOpeningAction("");
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        className="flex max-h-[86vh] w-full max-w-[660px] flex-col overflow-hidden rounded-2xl border shadow-2xl"
        style={{
          backgroundColor: "var(--bg-card)",
          borderColor: "var(--border-strong)",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        {/* Header */}
        <div
          className="flex items-center justify-between border-b px-5 py-3.5"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <div className="flex items-center gap-2 text-[15px] font-semibold">
            <FileText className="h-4 w-4" style={{ color: "var(--accent)" }} />
            导出转写日志（可打开自查隐私）
          </div>
          <button
            type="button"
            onClick={onClose}
            className="cursor-pointer rounded-lg p-1 transition-colors hover:bg-black/5 dark:hover:bg-white/10"
            aria-label="关闭"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex min-h-0 flex-1 flex-col gap-3.5 overflow-y-auto px-5 py-4 text-[12.5px]">
          <div
            className="flex items-start gap-2.5 rounded-xl border px-3.5 py-2.5 text-[12px]"
            style={{
              backgroundColor: "var(--accent-soft)",
              borderColor: "var(--border-subtle)",
              color: "var(--text-primary)",
            }}
          >
            <ShieldCheck
              className="mt-0.5 h-4 w-4 shrink-0"
              style={{ color: "var(--accent)" }}
            />
            <div className="space-y-1">
              <div>
                导出内容包含：<strong>UTC 时间</strong>、<strong>日文原文</strong>、
                <strong>中文译文</strong>、<strong>Decision 判定明细</strong>、热词命中与模型配置（自动剔除心跳与中间草稿）。
              </div>
              <div style={{ color: "var(--text-secondary)" }}>
                已自动脱敏本机用户名路径与 Workspace ID，<strong>绝不包含任何 API Key</strong>。导出后请先点击「用{editorLabel}打开检查隐私」，可删掉不想分享的片段并保存后再发给开发者。
              </div>
            </div>
          </div>

          {/* Controls */}
          <div className="grid grid-cols-2 gap-3">
            <div
              className="rounded-xl border p-3"
              style={{ borderColor: "var(--border-subtle)" }}
            >
              <div
                className="mb-2 text-[11.5px] font-medium"
                style={{ color: "var(--text-secondary)" }}
              >
                导出格式
              </div>
              <div className="flex gap-2">
                {(
                  [
                    { id: "md", label: "Markdown (.md 推荐)" },
                    { id: "txt", label: "纯文本 (.txt)" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setFormat(opt.id)}
                    className="flex-1 cursor-pointer rounded-lg border px-2.5 py-1.5 text-[12px] font-medium transition-colors"
                    style={{
                      backgroundColor:
                        format === opt.id ? "var(--accent)" : "var(--bg-input)",
                      borderColor:
                        format === opt.id ? "var(--accent)" : "var(--border-strong)",
                      color: format === opt.id ? "#ffffff" : "var(--text-primary)",
                    }}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            <div
              className="rounded-xl border p-3"
              style={{ borderColor: "var(--border-subtle)" }}
            >
              <div
                className="mb-2 flex items-center justify-between text-[11.5px] font-medium"
                style={{ color: "var(--text-secondary)" }}
              >
                <span>时间范围</span>
                {datesInfo && (
                  <span className="text-[11px]">
                    已记录 {datesInfo.dates.length} 天
                  </span>
                )}
              </div>
              <div className="flex gap-1.5">
                {(
                  [
                    { id: "all", label: "全部记录" },
                    { id: "today", label: "今天" },
                    { id: "7d", label: "最近 7 天" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setScope(opt.id)}
                    className="flex-1 cursor-pointer rounded-lg border px-2 py-1.5 text-[12px] font-medium transition-colors"
                    style={{
                      backgroundColor:
                        scope === opt.id ? "var(--accent)" : "var(--bg-input)",
                      borderColor:
                        scope === opt.id ? "var(--accent)" : "var(--border-strong)",
                      color: scope === opt.id ? "#ffffff" : "var(--text-primary)",
                    }}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Action button */}
          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={() => void handleExport()}
              disabled={exporting}
              className="inline-flex cursor-pointer items-center gap-2 rounded-lg px-4 py-2 text-[13px] font-medium text-white shadow-sm transition-opacity hover:opacity-95 disabled:cursor-not-allowed disabled:opacity-60"
              style={{ backgroundColor: "var(--accent)" }}
            >
              {exporting ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Download className="h-4 w-4" />
              )}
              {exporting ? "正在整理并脱敏导出…" : "一键导出到桌面"}
            </button>
            {datesInfo && !datesInfo.has_logs && (
              <span className="text-[12px]" style={{ color: "var(--warning)" }}>
                运行目录暂未检测到历史转写日志
              </span>
            )}
          </div>

          {error && (
            <div
              className="rounded-lg border px-3 py-2 text-[12px]"
              style={{
                borderColor: "var(--danger)",
                color: "var(--danger)",
                backgroundColor: "rgba(239, 68, 68, 0.08)",
              }}
            >
              {error}
            </div>
          )}

          {/* Export Result & Privacy Review */}
          {result && (
            <div
              className="flex shrink-0 flex-col gap-2.5 rounded-xl border p-3.5"
              style={{
                borderColor: "rgba(34, 160, 85, 0.45)",
                backgroundColor: "rgba(34, 160, 85, 0.06)",
              }}
            >
              <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-1.5 font-semibold text-emerald-600 dark:text-emerald-400">
                  <CheckCircle2 className="h-4 w-4" />
                  导出成功 · {result.sessions} 场会话 · {result.utterances} 条转写 ·{" "}
                  {result.decisions} 条 Decision
                </div>
                <span className="text-[11px]" style={{ color: "var(--text-secondary)" }}>
                  {(result.size_bytes / 1024).toFixed(1)} KB
                </span>
              </div>

              <div
                className="font-mono-code shrink-0 truncate rounded-md border px-2.5 py-1.5 text-[11.5px]"
                style={{
                  backgroundColor: "var(--bg-card)",
                  borderColor: "var(--border-subtle)",
                  color: "var(--text-secondary)",
                }}
                title={result.path}
              >
                {result.path}
              </div>

              <div className="flex shrink-0 flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => void handleOpenFile("editor")}
                  disabled={Boolean(openingAction)}
                  className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-[12.5px] font-medium text-white transition-opacity hover:opacity-95 disabled:opacity-60"
                  style={{ backgroundColor: "var(--success, #16a34a)" }}
                >
                  <FileText className="h-3.5 w-3.5" />
                  用{editorLabel}打开检查隐私
                </button>
                <button
                  type="button"
                  onClick={() => void handleOpenFile("reveal")}
                  disabled={Boolean(openingAction)}
                  className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12.5px] font-medium transition-colors hover:opacity-90 disabled:opacity-60"
                  style={{
                    backgroundColor: "var(--bg-card)",
                    borderColor: "var(--border-strong)",
                    color: "var(--text-primary)",
                  }}
                >
                  <FolderOpen className="h-3.5 w-3.5" />
                  {folderLabel}
                </button>
              </div>

              <div className="mt-1">
                <div
                  className="mb-1 text-[11px] font-medium"
                  style={{ color: "var(--text-secondary)" }}
                >
                  内容快速预览（如需删改敏感行，请点上方「用{editorLabel}打开检查隐私」直接编辑并保存）：
                </div>
                <pre
                  className="font-mono-code max-h-[210px] overflow-auto rounded-lg border p-2.5 text-[11px] leading-relaxed whitespace-pre-wrap select-text"
                  style={{
                    backgroundColor: "var(--bg-card)",
                    borderColor: "var(--border-subtle)",
                    color: "var(--text-primary)",
                  }}
                >
                  {result.preview}
                </pre>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}

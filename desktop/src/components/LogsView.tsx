import { useEffect, useMemo, useRef, useState } from "react";
import { Copy, Download, FolderCog, FolderOpen, Search, Trash2 } from "lucide-react";
import type { LogEntry } from "../types";

interface LogsViewProps {
  logs: LogEntry[];
  workDir: string;
  onChooseWorkDir: () => void;
  onOpenWorkDir: () => void;
  onExportTranscript: () => void;
  onCopyAll: () => void;
  onClearLogs: () => void;
}

export function LogsView({
  logs,
  workDir,
  onChooseWorkDir,
  onOpenWorkDir,
  onExportTranscript,
  onCopyAll,
  onClearLogs,
}: LogsViewProps) {
  const [filterText, setFilterText] = useState("");
  const endRef = useRef<HTMLDivElement | null>(null);

  const filteredLogs = useMemo(() => {
    const q = filterText.trim().toLowerCase();
    if (!q) return logs;
    return logs.filter((entry) => entry.message.toLowerCase().includes(q));
  }, [logs, filterText]);

  useEffect(() => {
    if (!filterText) {
      endRef.current?.scrollIntoView({ behavior: "auto", block: "end" });
    }
  }, [logs.length, filterText]);

  return (
    <div className="flex h-full flex-col gap-3 overflow-hidden p-5">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-[220px] max-w-[300px] flex-1">
          <Search
            className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2"
            style={{ color: "var(--text-tertiary)" }}
          />
          <input
            type="text"
            value={filterText}
            onChange={(e) => setFilterText(e.target.value)}
            placeholder="过滤日志关键字…"
            className="w-full rounded-lg border py-1.5 pr-3 pl-8 text-[12.5px] outline-none focus:border-blue-500"
            style={{
              backgroundColor: "var(--bg-input)",
              borderColor: "var(--border-strong)",
              color: "var(--text-primary)",
            }}
          />
        </div>

        <div className="ml-auto flex items-center gap-2">
          <button
            type="button"
            onClick={onExportTranscript}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-3 py-1.5 text-[12px] font-medium text-white shadow-sm transition-opacity hover:opacity-95"
            style={{ backgroundColor: "var(--accent)" }}
            title="将全部转写日志（含 UTC 时间、中日文、Decision 判定）脱敏导出为可读 .md / .txt 文件并可打开自查隐私"
          >
            <Download className="h-3.5 w-3.5" />
            导出转写日志
          </button>
          <button
            type="button"
            onClick={onChooseWorkDir}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[12px] font-medium transition-colors hover:opacity-90"
            style={{
              backgroundColor: "var(--bg-card)",
              borderColor: "var(--border-strong)",
            }}
          >
            <FolderCog className="h-3.5 w-3.5" />
            工作目录…
          </button>
          <button
            type="button"
            onClick={onOpenWorkDir}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[12px] font-medium transition-colors hover:opacity-90"
            style={{
              backgroundColor: "var(--bg-card)",
              borderColor: "var(--border-strong)",
            }}
          >
            <FolderOpen className="h-3.5 w-3.5" />
            打开运行目录
          </button>
          <button
            type="button"
            onClick={onCopyAll}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[12px] font-medium transition-colors hover:opacity-90"
            style={{
              backgroundColor: "var(--bg-card)",
              borderColor: "var(--border-strong)",
            }}
          >
            <Copy className="h-3.5 w-3.5" />
            复制全部
          </button>
          <button
            type="button"
            onClick={onClearLogs}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[12px] font-medium transition-colors hover:opacity-90"
            style={{
              backgroundColor: "var(--bg-card)",
              borderColor: "var(--border-strong)",
            }}
          >
            <Trash2 className="h-3.5 w-3.5" />
            清空
          </button>
        </div>
      </div>

      {/* Log Stream */}
      <div
        className="min-h-0 flex-1 overflow-y-auto rounded-xl border select-text"
        style={{
          backgroundColor: "var(--bg-card)",
          borderColor: "var(--border-subtle)",
          boxShadow: "var(--shadow-card)",
        }}
      >
        {filteredLogs.length === 0 ? (
          <div
            className="flex h-full items-center justify-center text-[12.5px]"
            style={{ color: "var(--text-tertiary)" }}
          >
            暂无运行日志
          </div>
        ) : (
          <div className="divide-y" style={{ borderColor: "var(--border-subtle)" }}>
            {filteredLogs.map((entry, idx) => (
              <div
                key={`${entry.seq}-${idx}`}
                className="flex items-start gap-2.5 px-3.5 py-1.5 text-[12px] even:bg-black/[0.015] dark:even:bg-white/[0.02]"
              >
                <span
                  className="font-mono-code shrink-0 text-[11px] tabular-nums"
                  style={{ color: "var(--text-tertiary)" }}
                >
                  {entry.timestamp}
                </span>
                <span
                  className="font-mono-code break-all whitespace-pre-wrap"
                  style={{
                    color:
                      entry.level === "error"
                        ? "var(--danger)"
                        : entry.level === "warning"
                          ? "var(--warning)"
                          : "var(--text-primary)",
                  }}
                >
                  {entry.message}
                </span>
              </div>
            ))}
            <div ref={endRef} />
          </div>
        )}
      </div>

      <div
        className="truncate text-[11.5px]"
        style={{ color: "var(--text-secondary)" }}
        title={workDir}
      >
        工作目录：{workDir}
      </div>
    </div>
  );
}

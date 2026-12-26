import { Download, X } from "lucide-react";

interface LocalInstallModalProps {
  open: boolean;
  appDataDir: string;
  onConfirm: () => void;
  onCancel: () => void;
}

export function LocalInstallModal({
  open,
  appDataDir,
  onConfirm,
  onCancel,
}: LocalInstallModalProps) {
  if (!open) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-[2px]"
      onClick={onCancel}
    >
      <div
        className="w-[460px] max-w-full rounded-2xl border p-5 shadow-2xl"
        style={{
          backgroundColor: "var(--bg-card)",
          borderColor: "var(--border-strong)",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-amber-500/15 text-amber-500">
              <Download className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-[15px] font-semibold">安装本地识别引擎</h2>
              <p className="text-[11.5px]" style={{ color: "var(--text-secondary)" }}>
                Haas-ja v1.5 · 一次性安装，支持断点续传
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onCancel}
            className="cursor-pointer rounded-lg p-1 hover:bg-black/10 dark:hover:bg-white/10"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div
          className="mt-3.5 space-y-2 text-[12.5px] leading-relaxed"
          style={{ color: "var(--text-secondary)" }}
        >
          <p>
            本地识别需要一次性下载独立运行环境与模型权重，总计约 <strong>330 MB</strong>
            （不会污染系统 Python）。
          </p>
          <p>
            需要能访问境外网络（Hugging Face 与 PyPI），下载完成后自动做 SHA-256
            校验，中断可断点续传。
          </p>
          <div
            className="font-mono-code rounded-lg px-2.5 py-1.5 text-[11px] break-all"
            style={{ backgroundColor: "var(--bg-subtle)" }}
          >
            安装位置：{appDataDir}
          </div>
        </div>

        <div className="mt-5 flex items-center justify-end gap-2">
          <button
            type="button"
            onClick={onCancel}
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
            onClick={onConfirm}
            className="cursor-pointer rounded-lg px-4 py-1.5 text-[12.5px] font-semibold text-white"
            style={{ backgroundColor: "var(--accent)" }}
          >
            开始安装
          </button>
        </div>
      </div>
    </div>
  );
}

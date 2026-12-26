import { AlertCircle, Download, X } from "lucide-react";

interface LocalInstallModalProps {
  open: boolean;
  mode: "notice" | "install";
  onConfirmInstall: () => void;
  onClose: () => void;
}

export function LocalInstallModal({
  open,
  mode,
  onConfirmInstall,
  onClose,
}: LocalInstallModalProps) {
  if (!open) return null;

  const isInstall = mode === "install";

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        className="w-[380px] max-w-full rounded-2xl border p-5 shadow-2xl"
        style={{
          backgroundColor: "var(--bg-card)",
          borderColor: "var(--border-strong)",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-amber-500/15 text-amber-500">
              {isInstall ? (
                <Download className="h-5 w-5" />
              ) : (
                <AlertCircle className="h-5 w-5" />
              )}
            </div>
            <h2 className="text-[15px] font-semibold">
              {isInstall ? "安装本地识别引擎" : "本地识别提示"}
            </h2>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="cursor-pointer rounded-lg p-1 hover:bg-black/10 dark:hover:bg-white/10"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-3.5 space-y-2 text-[13.5px] leading-relaxed">
          <p>延迟会高一些，热词识别效果会差一些</p>
          {isInstall && (
            <p className="text-[12px]" style={{ color: "var(--text-secondary)" }}>
              首次使用需下载运行环境与模型（约 330 MB）。
            </p>
          )}
        </div>

        <div className="mt-5 flex items-center justify-end gap-2">
          {isInstall ? (
            <>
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
                onClick={onConfirmInstall}
                className="cursor-pointer rounded-lg px-4 py-1.5 text-[12.5px] font-semibold text-white"
                style={{ backgroundColor: "var(--accent)" }}
              >
                开始安装
              </button>
            </>
          ) : (
            <button
              type="button"
              onClick={onClose}
              className="cursor-pointer rounded-lg px-4 py-1.5 text-[12.5px] font-semibold text-white"
              style={{ backgroundColor: "var(--accent)" }}
            >
              知道了
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

import { useState } from "react";
import { ExternalLink, X } from "lucide-react";
import type { MTPriceRow } from "../types";

interface PricingModalProps {
  open: boolean;
  rows: MTPriceRow[];
  currentModel: string;
  pricingUrl: string;
  isRunning: boolean;
  onOpenOfficial: () => void;
  onSelectModel: (model: string) => void;
  onClose: () => void;
}

export function PricingModal({
  open,
  rows,
  currentModel,
  isRunning,
  onOpenOfficial,
  onSelectModel,
  onClose,
}: PricingModalProps) {
  const initialId =
    rows.find((r) => r.model === currentModel)?.id || rows[0]?.id || "";
  const [selectedId, setSelectedId] = useState(initialId);

  if (!open) return null;

  const selectedRow = rows.find((r) => r.id === selectedId) || null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/45 p-4 backdrop-blur-[2px]"
      onClick={onClose}
    >
      <div
        className="flex w-[780px] max-w-full flex-col rounded-2xl border p-5 shadow-2xl"
        style={{
          backgroundColor: "var(--bg-card)",
          borderColor: "var(--border-strong)",
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-[15px] font-semibold">
              翻译模型收费对比 · 阿里云百炼北京
            </h2>
            <p className="mt-0.5 text-[12px]" style={{ color: "var(--text-secondary)" }}>
              按 887 秒统一参考样本（9,390 输入 / 2,008 输出 Token）估算每小时费用（元/小时）。
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="cursor-pointer rounded-lg p-1 hover:bg-black/10 dark:hover:bg-white/10"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div
          className="mt-3.5 overflow-hidden rounded-xl border"
          style={{ borderColor: "var(--border-subtle)" }}
        >
          <table className="w-full border-collapse text-left text-[12.5px]">
            <thead>
              <tr
                className="border-b text-[11.5px]"
                style={{
                  backgroundColor: "var(--bg-subtle)",
                  borderColor: "var(--border-subtle)",
                  color: "var(--text-secondary)",
                }}
              >
                <th className="px-3 py-2 font-medium">翻译模型</th>
                <th className="px-3 py-2 text-right font-medium">输入(元/M)</th>
                <th className="px-3 py-2 text-right font-medium">输出(元/M)</th>
                <th className="px-3 py-2 text-right font-medium">翻译/小时</th>
                <th className="px-3 py-2 text-right font-medium">Paraformer+翻译/h</th>
                <th className="px-3 py-2 text-right font-medium">Qwen3.1+翻译/h</th>
              </tr>
            </thead>
            <tbody className="divide-y" style={{ borderColor: "var(--border-subtle)" }}>
              {rows.map((row) => {
                const transHour =
                  ((row.input_tokens * row.input_price +
                    row.output_tokens * row.output_price) /
                    1_000_000) *
                  (3600 / 887);
                const totalPara = transHour + 0.864;
                const totalQwen31 = transHour + 0.273;
                const active = selectedId === row.id;
                return (
                  <tr
                    key={row.id}
                    onClick={() => setSelectedId(row.id)}
                    className="cursor-pointer transition-colors"
                    style={{
                      backgroundColor: active ? "var(--accent-soft)" : "transparent",
                    }}
                  >
                    <td className="px-3 py-2 font-medium">{row.label}</td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {row.input_price.toFixed(2)}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      {row.output_price.toFixed(2)}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      ¥{transHour.toFixed(3)}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums">
                      ¥{totalPara.toFixed(3)}
                    </td>
                    <td className="px-3 py-2 text-right tabular-nums font-medium">
                      ¥{totalQwen31.toFixed(3)}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>

        <div className="mt-4 flex items-center justify-between">
          <button
            type="button"
            onClick={onOpenOfficial}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-3 py-1.5 text-[12px] font-medium"
            style={{
              backgroundColor: "var(--bg-subtle)",
              borderColor: "var(--border-strong)",
            }}
          >
            <ExternalLink className="h-3.5 w-3.5" />
            打开阿里云官方价格页
          </button>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              className="cursor-pointer rounded-lg border px-3.5 py-1.5 text-[12.5px] font-medium"
              style={{
                backgroundColor: "var(--bg-subtle)",
                borderColor: "var(--border-strong)",
              }}
            >
              关闭
            </button>
            <button
              type="button"
              disabled={isRunning || !selectedRow}
              onClick={() => {
                if (selectedRow) {
                  onSelectModel(selectedRow.model);
                  onClose();
                }
              }}
              className="cursor-pointer rounded-lg px-4 py-1.5 text-[12.5px] font-semibold text-white disabled:cursor-not-allowed disabled:opacity-45"
              style={{ backgroundColor: "var(--accent)" }}
            >
              使用选中模型
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

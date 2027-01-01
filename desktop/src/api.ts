import { invoke } from "@tauri-apps/api/core";
import type {
  AnalyzeHotwordsPayload,
  AnalyzedHotwordItem,
  ApiKeyStatus,
  AppMeta,
  AppSettings,
  AudioSources,
  AudioTestResult,
  EventsPayload,
  HotwordSections,
  HotwordsPayload,
  LogEntry,
  SessionSchema,
  SubtitleAppearance,
  SupervisorConnection,
  SupervisorStatus,
  TranscriptDatesPayload,
  TranscriptExportResult,
} from "./types";

declare global {
  interface Window {
    __TAURI_INTERNALS__?: unknown;
  }
}

export function isTauriRuntime(): boolean {
  return typeof window !== "undefined" && Boolean(window.__TAURI_INTERNALS__);
}

let cachedConnection: SupervisorConnection | null = null;

export async function connectSupervisor(): Promise<SupervisorConnection> {
  if (cachedConnection) return cachedConnection;
  if (isTauriRuntime()) {
    cachedConnection = await invoke<SupervisorConnection>("get_supervisor_info");
    return cachedConnection;
  }
  // Browser dev fallback (vite dev against a manual --supervisor instance)
  const url =
    (import.meta.env.VITE_SUPERVISOR_URL as string | undefined) ||
    "http://127.0.0.1:8791";
  const token = (import.meta.env.VITE_SUPERVISOR_TOKEN as string | undefined) || "";
  cachedConnection = {
    url,
    token,
    platform: navigator.userAgent.toLowerCase().includes("mac") ? "darwin" : "win32",
    app_version: "0.9.2",
  };
  return cachedConnection;
}

export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

async function request<T>(
  method: "GET" | "POST" | "PUT",
  path: string,
  body?: unknown
): Promise<T> {
  const conn = await connectSupervisor();
  const headers: Record<string, string> = {};
  if (method !== "GET") {
    headers["Content-Type"] = "application/json";
    if (conn.token) {
      headers["X-Live-Interpreter-Token"] = conn.token;
    }
  }
  const res = await fetch(`${conn.url}${path}`, {
    method,
    headers,
    body: body !== undefined ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  const text = await res.text();
  let parsed: Record<string, unknown> = {};
  if (text) {
    try {
      parsed = JSON.parse(text) as Record<string, unknown>;
    } catch {
      parsed = { error: text };
    }
  }
  if (!res.ok) {
    throw new ApiError(
      res.status,
      String(parsed.error || `请求失败（HTTP ${res.status}）`)
    );
  }
  return parsed as T;
}

export const supervisorApi = {
  health: () => request<{ ok: boolean }>("GET", "/api/health"),
  meta: () => request<AppMeta>("GET", "/api/meta"),
  schema: () => request<SessionSchema>("GET", "/api/schema"),
  settings: () =>
    request<{
      settings: AppSettings;
      notes: string[];
      flags: Record<string, boolean>;
      warnings: string[];
    }>("GET", "/api/settings"),
  updateSettings: (patch: Partial<AppSettings>) =>
    request<{
      settings: AppSettings;
      notes: string[];
      flags: Record<string, boolean>;
      appearance?: SubtitleAppearance;
    }>("PUT", "/api/settings", patch),
  apiKeyStatus: () => request<ApiKeyStatus>("GET", "/api/api-key/status"),
  saveApiKey: (api_key: string) =>
    request<ApiKeyStatus>("POST", "/api/api-key", { api_key }),
  appearance: () => request<SubtitleAppearance>("GET", "/api/appearance"),
  updateAppearance: (patch: Partial<SubtitleAppearance>) =>
    request<{ appearance: SubtitleAppearance; settings: AppSettings }>(
      "PUT",
      "/api/appearance",
      patch
    ),
  resetAppearance: () =>
    request<{ appearance: SubtitleAppearance; settings: AppSettings }>(
      "POST",
      "/api/appearance/reset",
      {}
    ),
  audioSources: () => request<AudioSources>("GET", "/api/audio-sources"),
  testAudio: (audio_device?: string) =>
    request<AudioTestResult>(
      "POST",
      "/api/test-audio",
      audio_device ? { audio_device } : {}
    ),
  hotwords: () => request<HotwordsPayload>("GET", "/api/hotwords"),
  saveHotwords: (
    sections: HotwordSections,
    taxonomy_updates?: Array<Record<string, unknown>>
  ) =>
    request<HotwordsPayload>("PUT", "/api/hotwords", {
      sections,
      ...(taxonomy_updates ? { taxonomy_updates } : {}),
    }),
  analyzeHotwords: (terms: string | string[], context_hint?: string) =>
    request<AnalyzeHotwordsPayload>("POST", "/api/hotwords/analyze", {
      terms,
      context_hint: context_hint || "",
    }),
  commitHotwords: (items: AnalyzedHotwordItem[]) =>
    request<HotwordsPayload>("POST", "/api/hotwords/commit", { items }),
  clearHotwords: () => request<HotwordsPayload>("POST", "/api/hotwords/clear", {}),
  status: () => request<SupervisorStatus>("GET", "/api/status"),
  events: () => request<EventsPayload>("GET", "/api/events"),
  logs: (since: number) =>
    request<{ lines: string[]; entries: LogEntry[]; next: number }>(
      "GET",
      `/api/logs?since=${since}`
    ),
  clearLogs: () => request<{ ok: boolean; next: number }>("POST", "/api/logs/clear", {}),
  transcriptDates: () =>
    request<TranscriptDatesPayload>("GET", "/api/logs/transcript-dates"),
  exportTranscriptLogs: (payload: {
    format: "md" | "txt";
    scope: "all" | "today" | "7d";
  }) =>
    request<TranscriptExportResult>(
      "POST",
      "/api/logs/export-transcript",
      payload
    ),
  openExportedFile: (path: string, action: "editor" | "reveal") =>
    request<{ ok: boolean; path: string; action: string }>(
      "POST",
      "/api/logs/open-file",
      { path, action }
    ),
  start: (patch?: Partial<AppSettings>) =>
    request<SupervisorStatus>("POST", "/api/start", patch ?? {}),
  stop: () => request<SupervisorStatus>("POST", "/api/stop", {}),
  previewOverlay: (action: "start" | "stop" | "toggle" = "toggle") =>
    request<{ running: boolean }>("POST", "/api/preview-overlay", { action }),

  async streamPrepareLocalEngine(
    onEvent: (event: Record<string, unknown>) => void
  ): Promise<void> {
    const conn = await connectSupervisor();
    const res = await fetch(`${conn.url}/api/prepare-local-engine`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        ...(conn.token ? { "X-Live-Interpreter-Token": conn.token } : {}),
      },
      body: "{}",
    });
    if (!res.ok) {
      const errText = await res.text();
      throw new ApiError(res.status, errText || `安装请求失败 (${res.status})`);
    }
    const reader = res.body?.getReader();
    if (!reader) return;
    const decoder = new TextDecoder("utf-8");
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let newlineIdx = buffer.indexOf("\n");
      while (newlineIdx !== -1) {
        const line = buffer.slice(0, newlineIdx).trim();
        buffer = buffer.slice(newlineIdx + 1);
        if (line) {
          try {
            onEvent(JSON.parse(line) as Record<string, unknown>);
          } catch {
            // ignore non-JSON diagnostic lines
          }
        }
        newlineIdx = buffer.indexOf("\n");
      }
    }
    if (buffer.trim()) {
      try {
        onEvent(JSON.parse(buffer.trim()) as Record<string, unknown>);
      } catch {
        // ignore trailing fragment
      }
    }
  },
};

export const nativeBridge = {
  async openUrl(url: string): Promise<void> {
    if (isTauriRuntime()) {
      await invoke("open_url", { url });
    } else {
      window.open(url, "_blank", "noopener,noreferrer");
    }
  },
  async openPath(path: string): Promise<void> {
    if (!path) return;
    if (isTauriRuntime()) {
      await invoke("open_path", { path });
    }
  },
  async pickDirectory(defaultPath?: string): Promise<string | null> {
    if (!isTauriRuntime()) return null;
    return await invoke<string | null>("pick_directory", {
      defaultPath: defaultPath || null,
    });
  },
  async pickHotwordsFile(defaultPath?: string): Promise<string | null> {
    if (!isTauriRuntime()) return null;
    return await invoke<string | null>("pick_hotwords_file", {
      defaultPath: defaultPath || null,
    });
  },
  async copyText(text: string): Promise<void> {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      document.execCommand("copy");
      document.body.removeChild(ta);
    }
  },
};

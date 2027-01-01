export type NavTab = "live" | "audio" | "appearance" | "hotwords" | "logs";

export type ThemePreference = "system" | "light" | "dark";

export interface SupervisorConnection {
  url: string;
  token: string;
  platform: string;
  app_version: string;
}

export interface FontOption {
  label: string;
  family: string;
}

export interface ColorPreset {
  id: string;
  label: string;
  short_label: string;
  hex: string;
  gradient: boolean;
  role: string;
}

export interface MTPriceRow {
  id: string;
  model: string;
  label: string;
  input_price: number;
  output_price: number;
  input_tokens: number;
  output_tokens: number;
}

export interface ASRPriceRow {
  id: string;
  engine: string;
  label: string;
  cny_per_hour: number;
  note: string;
}

export interface OverlayModeOption {
  label: string;
  value: string;
}

export interface AppMeta {
  app_version: string;
  platform: string;
  app_data_dir: string;
  work_dir: string;
  extension_dir: string;
  local_model_path: string;
  local_engine_ready: boolean;
  local_engine_reason: string;
  font_options: FontOption[];
  color_presets: ColorPreset[];
  mt_models: string[];
  mt_prices: MTPriceRow[];
  asr_prices?: ASRPriceRow[];
  pricing_url: string;
  overlay_modes: OverlayModeOption[];
}

export interface SessionSchema {
  version: number;
  defaults: AppSettings;
  engines: {
    main: string[];
    main_all: string[];
    backup_options: Record<string, string[]>;
    default_backup: Record<string, string | null>;
    backup_capable: string[];
    hotword_capable: string[];
    labels: Record<string, string>;
  };
  features: Record<string, { engines: string[]; label: string }>;
  labels: {
    loopback: string;
    edge_tab?: string;
    overlay_modes: OverlayModeOption[];
  };
  capabilities: {
    local_engine: boolean;
    local_engine_reason: string;
  };
}

export interface AppSettings {
  audio_device: string;
  source_language: string;
  target_language: string;
  asr_engine: string;
  asr_backup_engine: string;
  mt_model: string;
  aliyun_workspace_id: string;
  aliyun_region: string;
  gummy_max_end_silence: string;
  chunk_seconds: string;
  overlay_geometry: string;
  overlay_font_size: string;
  overlay_hold_seconds: string;
  port: string;
  overlay_mode: string;
  overlay_font: string;
  overlay_color: string;
  work_dir: string;
  hotwords: string;
  overlay_enabled: boolean;
  overlay_show_source: boolean;
  record_screen: boolean;
  translate_enabled: boolean;
  visual_enabled: boolean;
  asr_backup: boolean;
  core_name_decision: boolean;
  chunk_commit: boolean;
  precision_hotwords: boolean;
  hotword_mewtype: boolean;
  hotword_bangdream: boolean;
  hotword_family: boolean;
}

export interface PresetColorBank {
  caption_ink: string;
  history_ink: string;
  outline_color: string;
  caption_background: string;
}

export interface SubtitleAppearance {
  active_preset?: string;
  preset_colors?: Record<string, PresetColorBank>;
  caption_background: string;
  caption_align: "left" | "center" | "right";
  caption_opacity: number;
  caption_spacing: number;
  caption_width: number;
  caption_corners: "round" | "square";
  caption_presentation: "card" | "lines";
  caption_ink: string;
  history_ink?: string;
  history_transparency?: number;
  outline_color: string;
  outline_percent: number;
  overlay_font_size: number;
  overlay_hold_seconds: number;
  overlay_show_source: boolean;
  overlay_color: string;
  overlay_style: "" | "solid" | "gradient";
  overlay_font: string;
  overlay_geometry?: string;
}

export interface ApiKeyStatus {
  configured: boolean;
  storage: "dpapi" | "keychain" | "env" | "stored" | "none";
}

export interface RunningAudioApp {
  label: string;
  value: string;
  pid: string;
  created: string;
  name: string;
  title: string;
  playing: boolean;
  icon?: string;
}

export interface AudioSources {
  loopback: { label: string; value: string };
  browser?: { label: string; value: string };
  devices: string[];
  apps: RunningAudioApp[];
  error?: string;
}

export interface SupervisorStatus {
  service: string;
  api_version: number;
  app_version?: string;
  state: "idle" | "running";
  pid: number | null;
  port: string;
  uptime_s: number;
  last_error: string;
  engine: string;
  backup_engine: string;
  mt_model?: string;
  audio_device?: string;
  preview_running: boolean;
  api_key_configured: boolean;
}

export interface LiveSubtitleEvent {
  id?: string;
  key?: string;
  source?: string;
  translated?: string;
  text?: string;
  final?: boolean;
}

export interface EventsPayload {
  status: string;
  events: LiveSubtitleEvent[];
  error?: string;
}

export interface LogEntry {
  seq: number;
  timestamp: string;
  message: string;
  level: "info" | "warning" | "error";
}

export interface TranscriptDatesPayload {
  dates: string[];
  daily_files: number;
  fallback_files: number;
  has_logs: boolean;
  work_dir: string;
}

export interface TranscriptExportResult {
  ok: boolean;
  path: string;
  filename: string;
  format: "md" | "txt";
  scope: string;
  sessions: number;
  utterances: number;
  decisions: number;
  dates: string[];
  size_bytes: number;
  preview: string;
}

export interface HotwordSections {
  hotwords: string;
  aliases: string;
  candidates: string;
  asr: string;
  "asr-warm": string;
  forbidden: string;
}

export interface HotwordTaxonomyOption {
  id: string | number;
  label: string;
}

export interface HotwordEntry {
  id: string;
  section: keyof HotwordSections;
  source: string;
  target: string;
  kind: string;
  kind_label: string;
  tier: number;
  tier_label: string;
  group: string;
  entity: string;
  note: string;
  custom_taxonomy: boolean;
}

export interface AnalyzedHotwordItem {
  input: string;
  source: string;
  target: string;
  extra_surfaces: string[];
  include_extra_surfaces?: boolean;
  kind: string;
  kind_label: string;
  tier: number;
  tier_label: string;
  group: string;
  entity: string;
  section: keyof HotwordSections;
  is_nickname: boolean;
  homophone_risk: "low" | "medium" | "high";
  note: string;
  warnings: string[];
  decision_preview: string;
  web_sources?: string[];
  selected?: boolean;
}

export interface AnalyzeHotwordsPayload {
  model: string;
  elapsed_ms: number;
  items: AnalyzedHotwordItem[];
}

export interface HotwordsPayload {
  source: string;
  custom_path: string;
  custom_taxonomy_path?: string;
  is_custom: boolean;
  sections: HotwordSections;
  entries?: HotwordEntry[];
  taxonomy_kinds?: HotwordTaxonomyOption[];
  taxonomy_tiers?: HotwordTaxonomyOption[];
  reloaded?: boolean;
  added?: number;
  updated?: number;
}

export interface LocalInstallState {
  isDownloading: boolean;
  progress: number;
  message: string;
  isReady: boolean;
  error: boolean;
}

export interface AudioTestResult {
  ok: boolean;
  active: boolean | null;
  summary: string;
  output?: string;
}

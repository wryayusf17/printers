export type SupplyStatus =
  | "ok"
  | "low"
  | "critical"
  | "unknown"
  | "ok_unknown_exact"
  | "unrestricted";

export type PrinterHealth =
  | "idle"
  | "printing"
  | "warmup"
  | "warning"
  | "error"
  | "offline"
  | "unknown";

export type PrinterVendor =
  | "epson"
  | "brother"
  | "canon"
  | "xerox"
  | "hp"
  | "ricoh"
  | "kyocera"
  | "other";

export type HeadCleanMode = "all" | "black" | "color";
export type HeadCleanStrength = "normal" | "strong" | "strongest";
export type RebootMode = "cold" | "warm";
export type ActionStatus = "success" | "error" | "cooldown";

export interface InkSupply {
  index: number;
  name: string;
  color_key: string;
  color_hex: string;
  level: number | null;
  raw_level: number | null;
  max_capacity: number | null;
  unit: string;
  status: SupplyStatus;
  is_waste_receptacle: boolean;
}

export interface CooldownStatus {
  action: "head_clean" | "nozzle_check" | "reboot";
  active: boolean;
  remaining_seconds: number;
  total_seconds: number;
  last_triggered_at: string | null;
}

export interface Printer {
  ip: string;
  name: string;
  model: string;
  vendor: PrinterVendor;
  supports_head_clean: boolean;
  port: number;
  online: boolean;
  health: PrinterHealth;
  status_message: string | null;
  serial_number: string | null;
  page_count: number | null;
  uptime_seconds: number | null;
  read_community: string;
  write_community: string;
  discovery_source: "mdns" | "subnet" | "manual" | "demo";
  is_demo: boolean;
  pinned: boolean;
  ink_levels: InkSupply[];
  has_low_ink: boolean;
  lowest_ink_percent: number | null;
  last_seen_at: string | null;
  last_polled_at: string | null;
  head_clean_count_24h: number;
  cooldowns: {
    head_clean: CooldownStatus;
    nozzle_check: CooldownStatus;
    reboot: CooldownStatus;
  };
}

export interface ActionResponse {
  status: ActionStatus;
  action: string;
  ip: string;
  message: string;
  cooldown_remaining_seconds: number;
  cooldown_total_seconds: number;
  printer: Printer | null;
}

export interface ActivityLogEntry {
  id: string;
  timestamp: string;
  action: string;
  status: ActionStatus;
  printer_ip: string | null;
  printer_name: string | null;
  message: string;
}

export interface RuntimeSettings {
  head_clean_cooldown_seconds: number;
  nozzle_check_cooldown_seconds: number;
  reboot_cooldown_seconds: number;
  low_ink_threshold: number;
  snmp_read_community: string;
  snmp_write_community: string;
  auto_refresh_seconds: number;
  saved_subnets: string[];
  auth_enabled: boolean;
}

export interface AuthStatus {
  auth_enabled: boolean;
  authenticated: boolean;
}

export interface PrinterCreatePayload {
  ip: string;
  name?: string;
  port?: number;
  read_community?: string;
  write_community?: string;
}

export interface PrinterUpdatePayload {
  name?: string;
  port?: number;
  read_community?: string;
  write_community?: string;
  pinned?: boolean;
}

export type FilterMode = "all" | "online" | "low_ink" | "cooldown" | "offline";
export type SortMode = "name" | "ip" | "lowest_ink" | "pages";

export type PaperSize = "a4" | "letter";
export type ColorMode = "color" | "monochrome";
export type DuplexMode = "one-sided" | "two-sided-long-edge" | "two-sided-short-edge";
export type FitMode = "fit" | "fill";

export interface PrinterCapabilities {
  ip: string;
  ipp_url: string | null;
  document_formats: string[];
  sides_supported: string[];
  color_supported: boolean;
  default_media: string;
  max_copies: number;
  supports_direct_pdf: boolean;
  supports_pwg_raster: boolean;
  supports_pcl: boolean;
}

export interface PrintFileOptions {
  copies: number;
  color_mode: ColorMode;
  paper_size: PaperSize;
  sides: DuplexMode;
  page_range?: string;
  fit_mode: FitMode;
}

export interface PrintTextPayload {
  text: string;
  title: string;
  copies: number;
  color_mode: ColorMode;
  paper_size: PaperSize;
  sides: DuplexMode;
}

export interface PrintJobResponse {
  status: "success" | "error";
  ip: string;
  filename: string;
  pages: number;
  copies: number;
  transport: string;
  document_format: string;
  job_id: number | null;
  message: string;
  printer: Printer | null;
}

export type AutomationRunStatus = "success" | "partial" | "error" | "skipped";

export interface DailyHeadCleanSchedule {
  enabled: boolean;
  time: string;
  times: string[];
  days_of_week: number[];
  utc_offset_minutes: number;
  mode: HeadCleanMode;
  strength: HeadCleanStrength;
  inkjet_only: boolean;
  target_ips: string[];
}

export interface DailyHeadCleanStatus {
  schedule: DailyHeadCleanSchedule;
  running: boolean;
  last_run_date: string | null;
  last_run_at: string | null;
  last_run_status: AutomationRunStatus | null;
  last_run_summary: string | null;
  last_run_total: number;
  last_run_succeeded: number;
  last_run_failed: number;
  last_run_skipped: number;
  next_run_at: string | null;
  next_run_local: string | null;
  server_time_local: string | null;
  eligible_printers: number;
}

export type PrintScheduleFrequency = "daily" | "weekly";

export interface ScheduledPrintFile {
  id: string;
  filename: string;
  stored_name: string;
  size_bytes: number;
  uploaded_at: string;
}

export interface ScheduledPrintJobPayload {
  name: string;
  enabled: boolean;
  frequency: PrintScheduleFrequency;
  times: string[];
  days_of_week: number[];
  utc_offset_minutes: number;
  target_ips: string[];
  copies: number;
  color_mode: ColorMode;
  paper_size: PaperSize;
  sides: DuplexMode;
  page_range?: string | null;
  fit_mode: FitMode;
}

export interface ScheduledPrintJob extends ScheduledPrintJobPayload {
  id: string;
  files: ScheduledPrintFile[];
  created_at: string;
  updated_at: string;
  running: boolean;
  last_run_at: string | null;
  last_run_status: AutomationRunStatus | null;
  last_run_summary: string | null;
  next_run_at: string | null;
  next_run_local: string | null;
  server_time_local: string | null;
}

import { useState } from "react";
import {
  Check,
  Copy,
  Droplet,
  ExternalLink,
  FileSpreadsheet,
  FileUp,
  Pencil,
  Power,
  RefreshCw,
  Sparkles,
  Trash2,
} from "lucide-react";
import type { Printer, PrinterHealth, PrinterVendor } from "../types/printer";
import {
  formatDurationMMSS,
  formatRelativeTime,
  formatUptime,
  liveRemainingSeconds,
} from "../utils/format";
import { CooldownTimer } from "./CooldownTimer";
import { InkLevelBars } from "./InkLevelBars";

interface PrinterCardProps {
  printer: Printer;
  syncedAtMs: number;
  nowMs: number;
  isBusy: boolean;
  onRefresh: (ip: string) => void;
  onRequestPrint: (printer: Printer) => void;
  onRequestHeadClean: (printer: Printer) => void;
  onRequestNozzleCheck: (printer: Printer) => void;
  onRequestReboot: (printer: Printer) => void;
  onEdit: (printer: Printer) => void;
  onDelete: (printer: Printer) => void;
}

const HEALTH_STYLE: Record<
  PrinterHealth,
  { label: string; dot: string; badge: string }
> = {
  idle: {
    label: "Online",
    dot: "bg-emerald-400",
    badge: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  },
  printing: {
    label: "Printing",
    dot: "bg-sky-400 animate-pulse",
    badge: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  },
  warmup: {
    label: "Warming Up",
    dot: "bg-amber-400 animate-pulse",
    badge: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  },
  warning: {
    label: "Warning",
    dot: "bg-amber-400",
    badge: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  },
  error: {
    label: "Error",
    dot: "bg-rose-500 animate-pulse",
    badge: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  },
  offline: {
    label: "Offline",
    dot: "bg-slate-500",
    badge: "bg-slate-700/40 text-slate-400 border-slate-700",
  },
  unknown: {
    label: "Reachable",
    dot: "bg-emerald-400",
    badge: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30",
  },
};

const SOURCE_LABELS: Record<Printer["discovery_source"], string> = {
  mdns: "Auto",
  subnet: "VLAN",
  manual: "Manual",
  demo: "Simulated",
};

const VENDOR_BADGE: Record<PrinterVendor, { label: string; style: string }> = {
  epson: { label: "Epson", style: "bg-blue-500/15 text-blue-300 border-blue-500/30" },
  brother: { label: "Brother", style: "bg-sky-500/15 text-sky-300 border-sky-500/30" },
  canon: { label: "Canon", style: "bg-rose-500/15 text-rose-300 border-rose-500/30" },
  xerox: { label: "Xerox", style: "bg-violet-500/15 text-violet-300 border-violet-500/30" },
  hp: { label: "HP", style: "bg-cyan-500/15 text-cyan-300 border-cyan-500/30" },
  ricoh: { label: "Ricoh", style: "bg-emerald-500/15 text-emerald-300 border-emerald-500/30" },
  kyocera: { label: "Kyocera", style: "bg-amber-500/15 text-amber-300 border-amber-500/30" },
  other: { label: "Network", style: "bg-slate-800 text-slate-400 border-slate-700" },
};

export function PrinterCard({
  printer,
  syncedAtMs,
  nowMs,
  isBusy,
  onRefresh,
  onRequestPrint,
  onRequestHeadClean,
  onRequestNozzleCheck,
  onRequestReboot,
  onEdit,
  onDelete,
}: PrinterCardProps) {
  const [copied, setCopied] = useState(false);

  const healthMeta = HEALTH_STYLE[printer.health] || HEALTH_STYLE.unknown;
  const headCleanRem = liveRemainingSeconds(printer.cooldowns.head_clean, syncedAtMs, nowMs);
  const nozzleRem = liveRemainingSeconds(printer.cooldowns.nozzle_check, syncedAtMs, nowMs);
  const rebootRem = liveRemainingSeconds(printer.cooldowns.reboot, syncedAtMs, nowMs);

  const copyIp = async () => {
    try {
      await navigator.clipboard.writeText(printer.ip);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard may be unavailable on non-HTTPS LAN origins
    }
  };

  const isLaserVendor = ["canon", "xerox", "hp", "ricoh", "kyocera"].includes(printer.vendor);

  const borderAccent = !printer.online
    ? "border-slate-800/80 opacity-85"
    : printer.health === "error"
    ? "border-rose-500/40"
    : printer.has_low_ink || printer.health === "warning"
    ? "border-amber-500/35"
    : "border-slate-800 hover:border-slate-700";

  return (
    <article
      className={`group flex flex-col justify-between rounded-xl border bg-slate-900/85 backdrop-blur-sm p-4 shadow-lg shadow-black/25 transition-colors ${borderAccent}`}
    >
      <div className="space-y-3.5">
        {/* Top Row: Identity & Status */}
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <h2 className="truncate text-base font-semibold text-slate-100" title={printer.name}>
                {printer.name}
              </h2>
              {printer.is_demo && (
                <span className="shrink-0 rounded bg-cyan-500/15 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-cyan-300 border border-cyan-500/30">
                  Demo
                </span>
              )}
            </div>
            <p className="mt-0.5 truncate text-xs text-slate-400" title={printer.model}>
              {printer.model}
            </p>
          </div>

          <div className="flex items-center gap-1 shrink-0">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium ${healthMeta.badge}`}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${healthMeta.dot}`} />
              {healthMeta.label}
            </span>
          </div>
        </div>

        {/* Network & Quick Controls Strip */}
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-950/70 border border-slate-800/80 px-2.5 py-1.5">
          <div className="flex items-center gap-2 min-w-0">
            <button
              type="button"
              onClick={copyIp}
              className="inline-flex items-center gap-1 font-mono text-xs text-slate-200 hover:text-cyan-300 transition-colors"
              title="Copy IP address"
            >
              <span>{printer.ip}</span>
              {copied ? (
                <Check className="h-3 w-3 text-emerald-400" />
              ) : (
                <Copy className="h-3 w-3 text-slate-500" />
              )}
            </button>
            <span
              className={`text-[10px] font-semibold uppercase tracking-wider rounded border px-1.5 py-0.5 ${
                (VENDOR_BADGE[printer.vendor] || VENDOR_BADGE.other).style
              }`}
            >
              {(VENDOR_BADGE[printer.vendor] || VENDOR_BADGE.other).label}
            </span>
            <span className="text-[10px] uppercase tracking-wider rounded bg-slate-800 px-1.5 py-0.5 text-slate-400">
              {SOURCE_LABELS[printer.discovery_source]}
            </span>
          </div>

          <div className="flex items-center gap-1">
            {!printer.is_demo && (
              <a
                href={`http://${printer.ip}`}
                target="_blank"
                rel="noreferrer"
                className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-cyan-300 transition-colors"
                title="Open Epson Web Config"
              >
                <ExternalLink className="h-3.5 w-3.5" />
              </a>
            )}
            <button
              type="button"
              onClick={() => onRefresh(printer.ip)}
              disabled={isBusy}
              className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-40 transition-colors"
              title="Refresh SNMP ink levels & status"
            >
              <RefreshCw className={`h-3.5 w-3.5 ${isBusy ? "animate-spin text-cyan-400" : ""}`} />
            </button>
            <button
              type="button"
              onClick={() => onEdit(printer)}
              className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100 transition-colors"
              title="Edit printer settings & SNMP communities"
            >
              <Pencil className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={() => onDelete(printer)}
              className="rounded p-1 text-slate-400 hover:bg-rose-500/15 hover:text-rose-300 transition-colors"
              title="Remove printer"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        {/* LCD Status Message & Telemetry Metadata */}
        {(printer.status_message || printer.page_count !== null || printer.serial_number) && (
          <div className="grid grid-cols-2 gap-2 text-[11px]">
            {printer.status_message && (
              <div className="col-span-2 flex items-center justify-between gap-2 rounded-md bg-slate-800/40 px-2.5 py-1.5 border border-slate-800/70">
                <span className="text-slate-400 shrink-0">Panel</span>
                <span
                  className="truncate font-mono text-slate-200"
                  title={printer.status_message}
                >
                  {printer.status_message}
                </span>
              </div>
            )}
            {printer.page_count !== null && (
              <div className="rounded-md bg-slate-800/30 px-2.5 py-1.5 border border-slate-800/60">
                <div className="text-slate-500">Total Pages</div>
                <div className="font-mono tabular-nums text-slate-200 font-medium">
                  {printer.page_count.toLocaleString()}
                </div>
              </div>
            )}
            <div className="rounded-md bg-slate-800/30 px-2.5 py-1.5 border border-slate-800/60">
              <div className="text-slate-500">
                {printer.uptime_seconds !== null ? "Uptime" : "Last Polled"}
              </div>
              <div className="font-mono tabular-nums text-slate-200 font-medium">
                {printer.uptime_seconds !== null
                  ? formatUptime(printer.uptime_seconds)
                  : formatRelativeTime(printer.last_polled_at, nowMs)}
              </div>
            </div>
          </div>
        )}

        {/* Live Ink Levels */}
        <InkLevelBars supplies={printer.ink_levels} online={printer.online} />

        {/* Active Cooldown Banner */}
        <CooldownTimer cooldowns={printer.cooldowns} syncedAtMs={syncedAtMs} nowMs={nowMs} />
      </div>

      {/* Footer: 24h Clean Counter & Maintenance Buttons */}
      <div className="mt-4 pt-3 border-t border-slate-800/80 space-y-2.5">
        <div className="flex items-center justify-between text-[11px] text-slate-500">
          <span>Polled {formatRelativeTime(printer.last_polled_at, nowMs)}</span>
          {printer.head_clean_count_24h > 0 && (
            <span
              className={
                printer.head_clean_count_24h >= 3
                  ? "text-amber-300 font-medium"
                  : "text-slate-400"
              }
            >
              {printer.head_clean_count_24h} clean{printer.head_clean_count_24h === 1 ? "" : "s"} / 24h
            </span>
          )}
        </div>

        <button
          type="button"
          disabled={isBusy || !printer.online}
          onClick={() => onRequestPrint(printer)}
          className="w-full inline-flex items-center justify-center gap-1.5 rounded-lg bg-cyan-600/90 px-3 py-2 text-xs font-semibold text-white shadow-sm hover:bg-cyan-500 disabled:bg-slate-800 disabled:text-slate-500 disabled:cursor-not-allowed transition-colors"
          title="Upload a PDF, image, Word doc, or text to print on this printer"
        >
          <FileUp className="h-3.5 w-3.5 shrink-0" />
          <span>Print PDF / File</span>
        </button>

        {printer.supports_head_clean ? (
          <div className="grid grid-cols-3 gap-2">
            <button
              type="button"
              disabled={isBusy || !printer.online || headCleanRem > 0}
              onClick={() => onRequestHeadClean(printer)}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-indigo-600 px-2.5 py-2 text-xs font-medium text-white shadow-sm hover:bg-indigo-500 disabled:bg-slate-800 disabled:text-slate-400 disabled:cursor-not-allowed transition-colors"
              title={
                headCleanRem > 0
                  ? `Cooldown active: ${formatDurationMMSS(headCleanRem)} remaining`
                  : isLaserVendor
                  ? "Print drum/fuser cleaning sheet or run PJL soft reset"
                  : printer.vendor === "brother"
                  ? "Run Brother PJL print head cleaning cycle"
                  : "Run Epson ESC/P2 print head cleaning cycle"
              }
            >
              {headCleanRem > 0 ? (
                <span className="font-mono tabular-nums">{formatDurationMMSS(headCleanRem)}</span>
              ) : (
                <>
                  <Sparkles className="h-3.5 w-3.5 shrink-0" />
                  <span>Clean</span>
                </>
              )}
            </button>

            <button
              type="button"
              disabled={isBusy || !printer.online || nozzleRem > 0}
              onClick={() => onRequestNozzleCheck(printer)}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-slate-800 border border-slate-700 px-2.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 hover:text-white disabled:opacity-45 disabled:cursor-not-allowed transition-colors"
              title={
                nozzleRem > 0
                  ? `Cooldown active: ${formatDurationMMSS(nozzleRem)} remaining`
                  : isLaserVendor
                  ? "Print PCL5c CMYK color diagnostic test page"
                  : printer.vendor === "brother"
                  ? "Print Brother Quality Check Sheet (PINCHKPRINT)"
                  : "Print Epson nozzle check test pattern"
              }
            >
              {nozzleRem > 0 ? (
                <span className="font-mono tabular-nums">{formatDurationMMSS(nozzleRem)}</span>
              ) : (
                <>
                  {printer.serial_number ? (
                    <FileSpreadsheet className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
                  ) : (
                    <Droplet className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
                  )}
                  <span>{isLaserVendor ? "Test Page" : "Nozzle"}</span>
                </>
              )}
            </button>

            <button
              type="button"
              disabled={isBusy || !printer.online || rebootRem > 0}
              onClick={() => onRequestReboot(printer)}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-amber-600/90 px-2.5 py-2 text-xs font-medium text-white hover:bg-amber-500 disabled:bg-slate-800 disabled:text-slate-400 disabled:cursor-not-allowed transition-colors"
              title={
                rebootRem > 0
                  ? `Cooldown active: ${formatDurationMMSS(rebootRem)} remaining`
                  : "Reboot printer via SNMP"
              }
            >
              {rebootRem > 0 ? (
                <span className="font-mono tabular-nums">{formatDurationMMSS(rebootRem)}</span>
              ) : (
                <>
                  <Power className="h-3.5 w-3.5 shrink-0" />
                  <span>Reboot</span>
                </>
              )}
            </button>
          </div>
        ) : (
          <div className="grid grid-cols-2 gap-2">
            <a
              href={`http://${printer.ip}`}
              target="_blank"
              rel="noreferrer"
              className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-slate-800 border border-slate-700 px-2.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 hover:text-white transition-colors"
              title="Open printer Web Management UI for vendor-specific maintenance"
            >
              <ExternalLink className="h-3.5 w-3.5 shrink-0 text-cyan-400" />
              <span>Web Config</span>
            </a>

            <button
              type="button"
              disabled={isBusy || !printer.online || rebootRem > 0}
              onClick={() => onRequestReboot(printer)}
              className="inline-flex items-center justify-center gap-1.5 rounded-lg bg-amber-600/90 px-2.5 py-2 text-xs font-medium text-white hover:bg-amber-500 disabled:bg-slate-800 disabled:text-slate-400 disabled:cursor-not-allowed transition-colors"
              title={
                rebootRem > 0
                  ? `Cooldown active: ${formatDurationMMSS(rebootRem)} remaining`
                  : "Reboot printer via SNMP"
              }
            >
              {rebootRem > 0 ? (
                <span className="font-mono tabular-nums">{formatDurationMMSS(rebootRem)}</span>
              ) : (
                <>
                  <Power className="h-3.5 w-3.5 shrink-0" />
                  <span>Reboot</span>
                </>
              )}
            </button>
          </div>
        )}
      </div>
    </article>
  );
}

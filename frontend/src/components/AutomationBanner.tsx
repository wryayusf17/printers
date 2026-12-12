import { useEffect, useState } from "react";
import {
  Check,
  Clock,
  Loader2,
  Play,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import type {
  DailyHeadCleanSchedule,
  DailyHeadCleanStatus,
  Printer,
} from "../types/printer";
import { formatRelativeTime } from "../utils/format";

const INKJET_VENDORS = new Set(["epson", "brother"]);
const DAY_LABELS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

interface AutomationBannerProps {
  automation: DailyHeadCleanStatus | null;
  printers: Printer[];
  nowMs: number;
  onToggle: (enabled: boolean) => Promise<void>;
  onSaveSchedule: (schedule: DailyHeadCleanSchedule) => Promise<void>;
  onOpenManage: () => void;
  onRunNow: () => Promise<void>;
}

function formatOffset(minutes: number): string {
  const sign = minutes >= 0 ? "+" : "-";
  const abs = Math.abs(minutes);
  const hh = String(Math.floor(abs / 60)).padStart(2, "0");
  const mm = String(abs % 60).padStart(2, "0");
  return `UTC${sign}${hh}:${mm}`;
}

function summarizeDays(days: number[] | undefined): string {
  const sorted = Array.from(new Set(days && days.length ? days : [0, 1, 2, 3, 4, 5, 6])).sort(
    (a, b) => a - b
  );
  if (sorted.length === 7) return "Every day";
  if (sorted.join(",") === "0,1,2,3,4") return "Mon–Fri";
  if (sorted.join(",") === "0,1,2,3,6") return "Sun–Thu";
  return sorted.map((d) => DAY_LABELS[d] ?? "").filter(Boolean).join(", ");
}

export function AutomationBanner({
  automation,
  printers,
  nowMs,
  onToggle,
  onSaveSchedule,
  onOpenManage,
  onRunNow,
}: AutomationBannerProps) {
  const [toggling, setToggling] = useState(false);
  const [savingQuickTime, setSavingQuickTime] = useState(false);
  const [quickTime, setQuickTime] = useState("08:00");
  const [runningManual, setRunningManual] = useState(false);
  const [confirmRun, setConfirmRun] = useState(false);

  const primaryTime =
    automation?.schedule.times?.[0] || automation?.schedule.time || "08:00";

  useEffect(() => {
    setQuickTime(primaryTime);
  }, [primaryTime]);

  useEffect(() => {
    if (!confirmRun) return;
    const t = window.setTimeout(() => setConfirmRun(false), 6000);
    return () => window.clearTimeout(t);
  }, [confirmRun]);

  if (!automation) return null;

  const { schedule } = automation;
  const enabled = schedule.enabled;
  const timesList = schedule.times && schedule.times.length > 0 ? schedule.times : [schedule.time];
  const isBusy = toggling || savingQuickTime || runningManual || automation.running;
  const offsetStr = formatOffset(schedule.utc_offset_minutes);
  const daysSummary = summarizeDays(schedule.days_of_week);
  const targetSet = new Set(schedule.target_ips || []);

  const eligibleCount = printers.filter((p) => {
    if (!p.online || !p.supports_head_clean) return false;
    if (targetSet.size > 0) return targetSet.has(p.ip);
    if (schedule.inkjet_only) return INKJET_VENDORS.has(p.vendor);
    return true;
  }).length;

  const timeDirty = timesList.length === 1 && quickTime !== primaryTime && Boolean(quickTime);

  const handleSwitch = async () => {
    setToggling(true);
    try {
      await onToggle(!enabled);
    } finally {
      setToggling(false);
    }
  };

  const handleQuickTimeSave = async () => {
    if (!quickTime || quickTime === primaryTime) return;
    setSavingQuickTime(true);
    try {
      await onSaveSchedule({
        ...schedule,
        time: quickTime,
        times: [quickTime],
      });
    } finally {
      setSavingQuickTime(false);
    }
  };

  const handleRunClick = async () => {
    if (!confirmRun) {
      setConfirmRun(true);
      return;
    }
    setConfirmRun(false);
    setRunningManual(true);
    try {
      await onRunNow();
    } finally {
      setRunningManual(false);
    }
  };

  return (
    <section
      className={`rounded-xl border transition-colors ${
        enabled
          ? "border-emerald-500/35 bg-gradient-to-r from-emerald-950/35 via-slate-900/90 to-slate-900/85"
          : "border-slate-800/90 bg-slate-900/70"
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
        {/* Left: Status, Direct Inline Time Picker & Summary */}
        <div className="flex items-start gap-3 min-w-0 flex-1">
          <div
            className={`mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border ${
              enabled
                ? "border-emerald-500/35 bg-emerald-500/15 text-emerald-300"
                : "border-slate-700/70 bg-slate-800/70 text-slate-400"
            }`}
          >
            {automation.running || runningManual ? (
              <Loader2 className="h-4 w-4 animate-spin text-cyan-300" />
            ) : (
              <Clock className="h-4 w-4" />
            )}
          </div>

          <div className="min-w-0 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-xs font-semibold text-slate-100 sm:text-sm">
                Scheduled Head Clean
              </h2>
              <span
                className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider ${
                  enabled
                    ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                    : "border-slate-700 bg-slate-800 text-slate-400"
                }`}
              >
                {enabled ? "Active" : "Off"}
              </span>

              {/* Directly editable time right on the bar (single time) or clickable chips (multi-time) */}
              {timesList.length === 1 ? (
                <div className="inline-flex items-center gap-1 rounded-md border border-slate-700/90 bg-slate-950/90 px-2 py-0.5 focus-within:border-cyan-500">
                  <input
                    type="time"
                    aria-label="Scheduled head clean time"
                    value={quickTime}
                    onChange={(e) => setQuickTime(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && timeDirty) {
                        e.preventDefault();
                        void handleQuickTimeSave();
                      }
                    }}
                    className="bg-transparent font-mono text-[11px] text-cyan-300 focus:outline-none cursor-pointer"
                  />
                  <span className="font-mono text-[10px] text-slate-500">{offsetStr}</span>
                  {timeDirty && (
                    <button
                      type="button"
                      disabled={savingQuickTime}
                      onClick={() => void handleQuickTimeSave()}
                      className="ml-1 inline-flex items-center gap-0.5 rounded bg-cyan-600 px-1.5 py-0.5 text-[10px] font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
                      title="Save new scheduled time"
                    >
                      {savingQuickTime ? (
                        <Loader2 className="h-2.5 w-2.5 animate-spin" />
                      ) : (
                        <Check className="h-2.5 w-2.5" />
                      )}
                      <span>Set</span>
                    </button>
                  )}
                </div>
              ) : (
                <button
                  type="button"
                  onClick={onOpenManage}
                  className="inline-flex flex-wrap items-center gap-1 rounded-md border border-slate-700/90 bg-slate-950/90 px-2 py-0.5 font-mono text-[11px] text-cyan-300 hover:border-cyan-500/60"
                  title="Click to edit scheduled times"
                >
                  <span>{timesList.join(", ")}</span>
                  <span className="text-[10px] text-slate-500">{offsetStr}</span>
                </button>
              )}

              <button
                type="button"
                onClick={onOpenManage}
                className="rounded-md bg-slate-800/80 border border-slate-700/70 px-1.5 py-0.5 text-[10px] font-medium text-slate-300 hover:border-cyan-500/50 hover:text-cyan-200"
                title="Click to manage days, mode, and target printers"
              >
                {daysSummary}
              </button>

              <span className="text-[11px] text-slate-400">
                {schedule.mode.toUpperCase()} &middot; {schedule.strength} &middot;{" "}
                <strong className="text-slate-200 font-medium">{eligibleCount}</strong>{" "}
                {targetSet.size > 0
                  ? "selected online"
                  : schedule.inkjet_only
                  ? `online inkjet${eligibleCount === 1 ? "" : "s"}`
                  : `online printer${eligibleCount === 1 ? "" : "s"}`}
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[11px] text-slate-400">
              {enabled && automation.next_run_local ? (
                <span className="text-emerald-300/90">
                  Next run: <strong className="font-medium">{automation.next_run_local}</strong>
                </span>
              ) : (
                <span>Automation paused &mdash; flip the switch to enable scheduled cleaning.</span>
              )}

              {automation.last_run_summary && (
                <span className="truncate text-slate-500" title={automation.last_run_summary}>
                  &bull; Last ({formatRelativeTime(automation.last_run_at, nowMs)}):{" "}
                  {automation.last_run_summary}
                </span>
              )}
            </div>
          </div>
        </div>

        {/* Right: Manage Schedule, Run Now & Master ON/OFF Switch */}
        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={onOpenManage}
            className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/10 px-2.5 py-1.5 text-xs font-medium text-cyan-200 hover:bg-cyan-500/20 transition-colors"
            title="Manage run times, active days, timezone, mode, and target printers"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            <span>Manage Schedule</span>
          </button>

          <button
            type="button"
            disabled={isBusy || eligibleCount === 0}
            onClick={() => void handleRunClick()}
            className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors disabled:opacity-45 disabled:cursor-not-allowed ${
              confirmRun
                ? "border-amber-500/60 bg-amber-500/20 text-amber-200 hover:bg-amber-500/30"
                : "border-slate-700/80 bg-slate-950/70 text-slate-300 hover:bg-slate-800"
            }`}
            title="Run head clean across all online eligible printers immediately"
          >
            {runningManual || automation.running ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : confirmRun ? (
              <Sparkles className="h-3.5 w-3.5 text-amber-300" />
            ) : (
              <Play className="h-3.5 w-3.5 text-indigo-400" />
            )}
            <span>
              {runningManual || automation.running
                ? "Cleaning..."
                : confirmRun
                ? `Confirm (${eligibleCount})`
                : "Run Now"}
            </span>
          </button>

          {/* Master ON/OFF Switch */}
          <div className="flex items-center gap-2 pl-2 ml-1 border-l border-slate-800">
            <span
              className={`text-[11px] font-semibold uppercase tracking-wide ${
                enabled ? "text-emerald-300" : "text-slate-500"
              }`}
            >
              {enabled ? "ON" : "OFF"}
            </span>
            <button
              type="button"
              role="switch"
              aria-checked={enabled}
              aria-label="Toggle scheduled head clean automation"
              disabled={toggling}
              onClick={() => void handleSwitch()}
              className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 focus:outline-none focus:ring-2 focus:ring-cyan-500/60 disabled:opacity-50 ${
                enabled ? "bg-emerald-500" : "bg-slate-700"
              }`}
            >
              <span
                className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-md transition duration-200 ${
                  enabled ? "translate-x-5" : "translate-x-0"
                }`}
              />
            </button>
          </div>
        </div>
      </div>
    </section>
  );
}

import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  CalendarClock,
  CalendarDays,
  Check,
  CheckCircle2,
  Clock,
  FileCode2,
  FileImage,
  FileText,
  FileUp,
  Globe,
  Loader2,
  Minus,
  Pencil,
  Play,
  Plus,
  Printer as PrinterIcon,
  Save,
  Search,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../api/client";
import type {
  ColorMode,
  DuplexMode,
  FitMode,
  PaperSize,
  Printer,
  PrintScheduleFrequency,
  ScheduledPrintFile,
  ScheduledPrintJob,
  ScheduledPrintJobPayload,
} from "../types/printer";
import { formatRelativeTime } from "../utils/format";

interface PrintSchedulesScreenProps {
  jobs: ScheduledPrintJob[];
  printers: Printer[];
  nowMs: number;
  onJobsChange: (next: ScheduledPrintJob[]) => void;
  onRefreshLogs: () => Promise<void>;
  onNotify: (message: string, kind?: "success" | "error" | "cooldown") => void;
}

const ACCEPTED_FILE_TYPES =
  ".pdf,.png,.jpg,.jpeg,.webp,.bmp,.gif,.tif,.tiff,.docx,.txt,.md,.csv,.log,.json,.xml,.yaml,.yml,.pcl,.ps,.prn";

const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "webp", "bmp", "gif", "tif", "tiff"]);
const RAW_EXTS = new Set(["pcl", "ps", "prn", "eps"]);

const DAY_BUTTONS = [
  { id: 0, label: "Mon" },
  { id: 1, label: "Tue" },
  { id: 2, label: "Wed" },
  { id: 3, label: "Thu" },
  { id: 4, label: "Fri" },
  { id: 5, label: "Sat" },
  { id: 6, label: "Sun" },
];

const TIME_PRESETS = ["07:00", "08:00", "09:00", "12:00", "17:00"];

const UTC_OFFSET_OPTIONS: { label: string; minutes: number }[] = [
  { label: "UTC-12:00", minutes: -720 },
  { label: "UTC-11:00", minutes: -660 },
  { label: "UTC-10:00", minutes: -600 },
  { label: "UTC-09:00", minutes: -540 },
  { label: "UTC-08:00 (PST)", minutes: -480 },
  { label: "UTC-07:00 (MST)", minutes: -420 },
  { label: "UTC-06:00 (CST)", minutes: -360 },
  { label: "UTC-05:00 (EST)", minutes: -300 },
  { label: "UTC-04:00", minutes: -240 },
  { label: "UTC-03:00", minutes: -180 },
  { label: "UTC-02:00", minutes: -120 },
  { label: "UTC-01:00", minutes: -60 },
  { label: "UTC+00:00 (UTC / GMT)", minutes: 0 },
  { label: "UTC+01:00 (CET)", minutes: 60 },
  { label: "UTC+02:00 (EET)", minutes: 120 },
  { label: "UTC+03:00 (Baghdad / Riyadh / Istanbul)", minutes: 180 },
  { label: "UTC+03:30 (Tehran)", minutes: 210 },
  { label: "UTC+04:00 (Dubai)", minutes: 240 },
  { label: "UTC+05:00", minutes: 300 },
  { label: "UTC+05:30 (India)", minutes: 330 },
  { label: "UTC+06:00", minutes: 360 },
  { label: "UTC+07:00", minutes: 420 },
  { label: "UTC+08:00 (Singapore / Beijing)", minutes: 480 },
  { label: "UTC+09:00 (Tokyo / Seoul)", minutes: 540 },
  { label: "UTC+10:00 (Sydney)", minutes: 600 },
  { label: "UTC+11:00", minutes: 660 },
  { label: "UTC+12:00 (Auckland)", minutes: 720 },
  { label: "UTC+13:00", minutes: 780 },
  { label: "UTC+14:00", minutes: 840 },
];

function formatOffset(minutes: number): string {
  const sign = minutes >= 0 ? "+" : "-";
  const abs = Math.abs(minutes);
  const hh = String(Math.floor(abs / 60)).padStart(2, "0");
  const mm = String(abs % 60).padStart(2, "0");
  return `UTC${sign}${hh}:${mm}`;
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function summarizeDays(frequency: PrintScheduleFrequency, days: number[]): string {
  if (frequency === "daily") return "Every day";
  const sorted = Array.from(new Set(days)).sort((a, b) => a - b);
  if (sorted.length === 7) return "Every day";
  if (sorted.join(",") === "0,1,2,3,4") return "Mon–Fri";
  if (sorted.join(",") === "0,1,2,3,6") return "Sun–Thu";
  return sorted.map((d) => DAY_BUTTONS[d]?.label ?? "").filter(Boolean).join(", ");
}

function FileIcon({ filename }: { filename: string }) {
  const ext = filename.includes(".") ? filename.split(".").pop()?.toLowerCase() ?? "" : "";
  if (IMAGE_EXTS.has(ext)) return <FileImage className="h-3.5 w-3.5 text-emerald-400 shrink-0" />;
  if (RAW_EXTS.has(ext)) return <FileCode2 className="h-3.5 w-3.5 text-violet-400 shrink-0" />;
  return <FileText className="h-3.5 w-3.5 text-cyan-400 shrink-0" />;
}

export function PrintSchedulesScreen({
  jobs,
  printers,
  nowMs,
  onJobsChange,
  onRefreshLogs,
  onNotify,
}: PrintSchedulesScreenProps) {
  const [editorOpen, setEditorOpen] = useState(false);
  const [editingJob, setEditingJob] = useState<ScheduledPrintJob | null>(null);

  const [busyJobIds, setBusyJobIds] = useState<Record<string, boolean>>({});
  const [confirmRunId, setConfirmRunId] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);

  // Auto-clear 2-click confirmations after 6s
  useEffect(() => {
    if (!confirmRunId && !confirmDeleteId) return;
    const t = window.setTimeout(() => {
      setConfirmRunId(null);
      setConfirmDeleteId(null);
    }, 6000);
    return () => window.clearTimeout(t);
  }, [confirmRunId, confirmDeleteId]);

  const printerMap = useMemo(() => {
    const map = new Map<string, Printer>();
    for (const p of printers) map.set(p.ip, p);
    return map;
  }, [printers]);

  const activeCount = useMemo(() => jobs.filter((j) => j.enabled).length, [jobs]);
  const totalFiles = useMemo(() => jobs.reduce((sum, j) => sum + j.files.length, 0), [jobs]);

  const setJobBusy = (id: string, busy: boolean) => {
    setBusyJobIds((prev) => ({ ...prev, [id]: busy }));
  };

  const upsertLocalJob = (updated: ScheduledPrintJob) => {
    const exists = jobs.some((j) => j.id === updated.id);
    if (exists) {
      onJobsChange(jobs.map((j) => (j.id === updated.id ? updated : j)));
    } else {
      onJobsChange([updated, ...jobs]);
    }
  };

  const handleToggle = async (job: ScheduledPrintJob) => {
    setJobBusy(job.id, true);
    try {
      const updated = await api.toggleScheduledPrintJob(job.id, !job.enabled);
      upsertLocalJob(updated);
      await onRefreshLogs();
      onNotify(
        updated.enabled
          ? `Print schedule '${updated.name}' turned ON${
              updated.next_run_local ? ` (${updated.next_run_local})` : ""
            }.`
          : `Print schedule '${updated.name}' turned OFF.`,
        "success"
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Failed to toggle schedule", "error");
    } finally {
      setJobBusy(job.id, false);
    }
  };

  const handleRunNow = async (job: ScheduledPrintJob) => {
    if (confirmRunId !== job.id) {
      setConfirmRunId(job.id);
      setConfirmDeleteId(null);
      return;
    }
    setConfirmRunId(null);
    setJobBusy(job.id, true);
    try {
      const updated = await api.runScheduledPrintJobNow(job.id);
      upsertLocalJob(updated);
      await onRefreshLogs();
      onNotify(
        updated.last_run_summary || `Printed '${job.name}'.`,
        updated.last_run_status === "error" || updated.last_run_status === "partial"
          ? "error"
          : "success"
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Failed to execute print job", "error");
    } finally {
      setJobBusy(job.id, false);
    }
  };

  const handleDelete = async (job: ScheduledPrintJob) => {
    if (confirmDeleteId !== job.id) {
      setConfirmDeleteId(job.id);
      setConfirmRunId(null);
      return;
    }
    setConfirmDeleteId(null);
    setJobBusy(job.id, true);
    try {
      await api.deleteScheduledPrintJob(job.id);
      onJobsChange(jobs.filter((j) => j.id !== job.id));
      await onRefreshLogs();
      onNotify(`Deleted print schedule '${job.name}'.`, "success");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Failed to delete schedule", "error");
    } finally {
      setJobBusy(job.id, false);
    }
  };

  const handleQuickAddFiles = async (job: ScheduledPrintJob, chosen: FileList | null) => {
    if (!chosen || chosen.length === 0) return;
    setJobBusy(job.id, true);
    try {
      const updated = await api.uploadScheduledPrintFiles(job.id, Array.from(chosen));
      upsertLocalJob(updated);
      await onRefreshLogs();
      onNotify(`Attached ${chosen.length} file(s) to '${job.name}'.`, "success");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Failed to attach file(s)", "error");
    } finally {
      setJobBusy(job.id, false);
    }
  };

  const handleRemoveFile = async (job: ScheduledPrintJob, fileId: string) => {
    setJobBusy(job.id, true);
    try {
      const updated = await api.removeScheduledPrintFile(job.id, fileId);
      upsertLocalJob(updated);
      onNotify(`Removed file from '${job.name}'.`, "success");
    } catch (err) {
      onNotify(err instanceof Error ? err.message : "Failed to remove file", "error");
    } finally {
      setJobBusy(job.id, false);
    }
  };

  return (
    <div className="space-y-5">
      {/* Top Banner & Action */}
      <section className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-800/90 bg-gradient-to-r from-cyan-950/35 via-slate-900/90 to-indigo-950/30 p-5">
        <div className="flex items-start gap-3.5">
          <div className="flex h-11 w-11 shrink-0 items-center justify-center rounded-xl border border-cyan-500/35 bg-cyan-500/15 text-cyan-300">
            <CalendarClock className="h-6 w-6" />
          </div>
          <div className="space-y-1">
            <h2 className="text-base font-bold text-slate-100 sm:text-lg">
              Scheduled File Printing Automation
            </h2>
            <p className="max-w-2xl text-xs text-slate-400 leading-relaxed">
              Attach one, two, or multiple files (PDF, images, Word .docx, text, or raw PCL/PS) and
              automatically print them to chosen network printers on a{" "}
              <strong className="text-slate-200">daily</strong> or{" "}
              <strong className="text-slate-200">weekly</strong> schedule.
            </p>
          </div>
        </div>

        <button
          type="button"
          onClick={() => {
            setEditingJob(null);
            setEditorOpen(true);
          }}
          className="inline-flex items-center gap-2 rounded-xl bg-cyan-600 px-4 py-2.5 text-xs font-semibold text-white shadow-lg shadow-cyan-950/50 hover:bg-cyan-500 transition-colors"
        >
          <Plus className="h-4 w-4" />
          <span>New Print Schedule</span>
        </button>
      </section>

      {/* Summary KPIs */}
      <section className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <div className="rounded-xl border border-slate-800/90 bg-slate-900/70 px-4 py-3 flex items-center justify-between">
          <div>
            <p className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
              Print Schedules
            </p>
            <p className="mt-1 font-mono text-xl font-bold text-slate-100">{jobs.length}</p>
          </div>
          <div className="rounded-lg border border-cyan-500/25 bg-cyan-500/10 p-2 text-cyan-300">
            <CalendarClock className="h-4 w-4" />
          </div>
        </div>

        <div className="rounded-xl border border-slate-800/90 bg-slate-900/70 px-4 py-3 flex items-center justify-between">
          <div>
            <p className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
              Active Rules
            </p>
            <p className="mt-1 font-mono text-xl font-bold text-emerald-300">{activeCount}</p>
          </div>
          <div className="rounded-lg border border-emerald-500/25 bg-emerald-500/10 p-2 text-emerald-300">
            <CheckCircle2 className="h-4 w-4" />
          </div>
        </div>

        <div className="col-span-2 sm:col-span-1 rounded-xl border border-slate-800/90 bg-slate-900/70 px-4 py-3 flex items-center justify-between">
          <div>
            <p className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
              Stored Files Ready
            </p>
            <p className="mt-1 font-mono text-xl font-bold text-indigo-300">{totalFiles}</p>
          </div>
          <div className="rounded-lg border border-indigo-500/25 bg-indigo-500/10 p-2 text-indigo-300">
            <FileText className="h-4 w-4" />
          </div>
        </div>
      </section>

      {/* Schedule Cards or Empty State */}
      {jobs.length === 0 ? (
        <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/45 px-6 py-14 text-center space-y-4">
          <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl bg-slate-800/80 text-cyan-300">
            <CalendarClock className="h-6 w-6" />
          </div>
          <div className="space-y-1">
            <h3 className="text-base font-semibold text-slate-100">
              No scheduled print jobs yet
            </h3>
            <p className="mx-auto max-w-md text-xs text-slate-400 leading-relaxed">
              Create your first print schedule to automatically print 1, 2, or more PDFs, forms,
              checklists, or images at any time every day or on specific days of the week.
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              setEditingJob(null);
              setEditorOpen(true);
            }}
            className="inline-flex items-center gap-2 rounded-lg bg-cyan-600 px-4 py-2.5 text-xs font-semibold text-white hover:bg-cyan-500"
          >
            <Plus className="h-4 w-4" />
            <span>Create First Print Schedule</span>
          </button>
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {jobs.map((job) => {
            const busy = Boolean(busyJobIds[job.id]) || job.running;
            const offsetStr = formatOffset(job.utc_offset_minutes);
            const daysText = summarizeDays(job.frequency, job.days_of_week);
            const isReady = job.files.length > 0 && job.target_ips.length > 0;

            return (
              <article
                key={job.id}
                className={`flex flex-col justify-between rounded-xl border p-4 shadow-lg shadow-black/20 transition-colors ${
                  job.enabled
                    ? "border-emerald-500/35 bg-slate-900/90"
                    : "border-slate-800 bg-slate-900/65 opacity-85"
                }`}
              >
                <div className="space-y-3.5">
                  {/* Top Row: Title + Frequency + Master Switch */}
                  <div className="flex items-start justify-between gap-3">
                    <div className="min-w-0 flex-1 space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="truncate text-sm font-semibold text-slate-100">
                          {job.name}
                        </h3>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase tracking-wider ${
                            job.frequency === "daily"
                              ? "border-cyan-500/35 bg-cyan-500/15 text-cyan-200"
                              : "border-indigo-500/35 bg-indigo-500/15 text-indigo-200"
                          }`}
                        >
                          {job.frequency === "daily" ? "Per Day" : "Per Week"}
                        </span>
                        <span
                          className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${
                            job.enabled
                              ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                              : "border-slate-700 bg-slate-800 text-slate-400"
                          }`}
                        >
                          {job.enabled ? "Active" : "Off"}
                        </span>
                      </div>

                      <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                        <span className="inline-flex items-center gap-1 rounded bg-slate-950/90 border border-slate-800 px-2 py-0.5 font-mono text-cyan-300">
                          <Clock className="h-3 w-3" />
                          {job.times.join(", ")} {offsetStr}
                        </span>
                        <span className="rounded bg-slate-800/80 border border-slate-700/70 px-1.5 py-0.5 text-[10px] text-slate-300">
                          {daysText}
                        </span>
                      </div>
                    </div>

                    {/* ON/OFF Switch */}
                    <div className="flex items-center gap-2 shrink-0">
                      <span
                        className={`text-[10px] font-semibold uppercase ${
                          job.enabled ? "text-emerald-300" : "text-slate-500"
                        }`}
                      >
                        {job.enabled ? "ON" : "OFF"}
                      </span>
                      <button
                        type="button"
                        role="switch"
                        aria-checked={job.enabled}
                        aria-label={`Toggle ${job.name}`}
                        disabled={busy}
                        onClick={() => void handleToggle(job)}
                        className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 focus:outline-none focus:ring-2 focus:ring-cyan-500/60 disabled:opacity-50 ${
                          job.enabled ? "bg-emerald-500" : "bg-slate-700"
                        }`}
                      >
                        <span
                          className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow-md transition duration-200 ${
                            job.enabled ? "translate-x-5" : "translate-x-0"
                          }`}
                        />
                      </button>
                    </div>
                  </div>

                  {/* Next Run & Print Options */}
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800/80 bg-slate-950/60 px-3 py-2 text-[11px]">
                    <div>
                      {job.enabled && job.next_run_local ? (
                        <span className="text-emerald-300/95">
                          Next run: <strong className="font-medium">{job.next_run_local}</strong>
                        </span>
                      ) : !isReady ? (
                        <span className="text-amber-300">
                          Needs {!job.files.length ? "at least 1 file" : "at least 1 printer"} to
                          run
                        </span>
                      ) : (
                        <span className="text-slate-400">Paused — flip switch to activate</span>
                      )}
                    </div>
                    <div className="text-slate-400 font-mono text-[10px]">
                      {job.copies}x &middot; {job.paper_size.toUpperCase()} &middot;{" "}
                      {job.color_mode === "color" ? "Color" : "B&W"} &middot;{" "}
                      {job.sides === "one-sided" ? "1-Sided" : "Duplex"}
                    </div>
                  </div>

                  {/* Attached Files (Ordered #1, #2, ...) */}
                  <div className="space-y-1.5">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                        Files to Print ({job.files.length})
                      </span>
                      <label className="inline-flex items-center gap-1 text-[11px] font-medium text-cyan-400 hover:text-cyan-300 cursor-pointer">
                        <FileUp className="h-3 w-3" />
                        <span>+ Add File</span>
                        <input
                          type="file"
                          multiple
                          accept={ACCEPTED_FILE_TYPES}
                          disabled={busy}
                          onChange={(e) => {
                            void handleQuickAddFiles(job, e.target.files);
                            e.target.value = "";
                          }}
                          className="hidden"
                        />
                      </label>
                    </div>

                    {job.files.length === 0 ? (
                      <div className="rounded-lg border border-dashed border-amber-500/40 bg-amber-950/20 px-3 py-2 text-xs text-amber-200/90">
                        No files attached yet. Click <strong>+ Add File</strong> or{" "}
                        <strong>Edit</strong> to attach 1 or more files.
                      </div>
                    ) : (
                      <div className="space-y-1.5">
                        {job.files.map((f, idx) => (
                          <div
                            key={f.id}
                            className="flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/70 px-2.5 py-1.5"
                          >
                            <div className="flex items-center gap-2 min-w-0">
                              <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400 shrink-0">
                                #{idx + 1}
                              </span>
                              <FileIcon filename={f.filename} />
                              <span
                                className="truncate text-xs font-medium text-slate-200"
                                title={f.filename}
                              >
                                {f.filename}
                              </span>
                              <span className="shrink-0 font-mono text-[10px] text-slate-500">
                                {formatBytes(f.size_bytes)}
                              </span>
                            </div>
                            <button
                              type="button"
                              disabled={busy}
                              onClick={() => void handleRemoveFile(job, f.id)}
                              className="rounded p-1 text-slate-500 hover:bg-rose-500/15 hover:text-rose-300 disabled:opacity-40"
                              title="Remove file from schedule"
                            >
                              <X className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>

                  {/* Target Printers */}
                  <div className="space-y-1.5">
                    <span className="block text-[11px] font-medium uppercase tracking-wider text-slate-400">
                      Target Printer{job.target_ips.length === 1 ? "" : "s"} (
                      {job.target_ips.length})
                    </span>
                    <div className="flex flex-wrap gap-1.5">
                      {job.target_ips.map((ip) => {
                        const p = printerMap.get(ip);
                        return (
                          <span
                            key={ip}
                            className="inline-flex items-center gap-1.5 rounded-md border border-slate-800 bg-slate-950/80 px-2 py-1 text-[11px] text-slate-200"
                          >
                            <span
                              className={`h-1.5 w-1.5 rounded-full ${
                                p?.online ? "bg-emerald-400" : "bg-slate-500"
                              }`}
                            />
                            <span className="max-w-[160px] truncate">{p?.name || ip}</span>
                            <span className="font-mono text-[10px] text-slate-500">({ip})</span>
                          </span>
                        );
                      })}
                    </div>
                  </div>

                  {/* Last Run Summary */}
                  {job.last_run_summary && (
                    <div className="rounded-lg border border-slate-800/70 bg-slate-950/40 px-2.5 py-1.5 text-[11px] text-slate-400">
                      <span className="text-slate-500">
                        Last ({formatRelativeTime(job.last_run_at, nowMs)}):{" "}
                      </span>
                      <span
                        className={
                          job.last_run_status === "success"
                            ? "text-emerald-300/90"
                            : job.last_run_status === "error" || job.last_run_status === "partial"
                            ? "text-rose-300"
                            : "text-amber-300"
                        }
                      >
                        {job.last_run_summary}
                      </span>
                    </div>
                  )}
                </div>

                {/* Footer Actions */}
                <div className="mt-4 pt-3 border-t border-slate-800/80 flex flex-wrap items-center justify-between gap-2">
                  <button
                    type="button"
                    disabled={busy || !isReady}
                    onClick={() => void handleRunNow(job)}
                    className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-medium transition-colors disabled:opacity-45 disabled:cursor-not-allowed ${
                      confirmRunId === job.id
                        ? "border-amber-500/60 bg-amber-500/20 text-amber-200 hover:bg-amber-500/30"
                        : "border-cyan-500/40 bg-cyan-500/10 text-cyan-200 hover:bg-cyan-500/20"
                    }`}
                  >
                    {busy ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Play className="h-3.5 w-3.5" />
                    )}
                    <span>
                      {busy
                        ? "Printing..."
                        : confirmRunId === job.id
                        ? `Confirm Print (${job.files.length} file${job.files.length === 1 ? "" : "s"})`
                        : "Run Now"}
                    </span>
                  </button>

                  <div className="flex items-center gap-1.5">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => {
                        setEditingJob(job);
                        setEditorOpen(true);
                      }}
                      className="inline-flex items-center gap-1 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-45"
                    >
                      <Pencil className="h-3.5 w-3.5" />
                      <span>Edit</span>
                    </button>

                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => void handleDelete(job)}
                      className={`inline-flex items-center gap-1 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition-colors disabled:opacity-45 ${
                        confirmDeleteId === job.id
                          ? "border-rose-500 bg-rose-600 text-white"
                          : "border-slate-700 bg-slate-800 text-slate-300 hover:border-rose-500/50 hover:text-rose-300"
                      }`}
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                      <span>{confirmDeleteId === job.id ? "Confirm Delete" : "Delete"}</span>
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {/* Create / Edit Print Schedule Modal */}
      <PrintScheduleEditorModal
        open={editorOpen}
        editingJob={editingJob}
        printers={printers}
        onClose={() => {
          setEditorOpen(false);
          setEditingJob(null);
        }}
        onSaved={async (savedJob, isNew) => {
          upsertLocalJob(savedJob);
          await onRefreshLogs();
          onNotify(
            isNew
              ? `Created print schedule '${savedJob.name}' with ${savedJob.files.length} file(s).`
              : `Saved changes to print schedule '${savedJob.name}'.`,
            "success"
          );
          setEditorOpen(false);
          setEditingJob(null);
        }}
      />
    </div>
  );
}

// ---------------------------------------------------------------------------
// Create / Edit Scheduled Print Job Modal
// ---------------------------------------------------------------------------

interface PrintScheduleEditorModalProps {
  open: boolean;
  editingJob: ScheduledPrintJob | null;
  printers: Printer[];
  onClose: () => void;
  onSaved: (job: ScheduledPrintJob, isNew: boolean) => Promise<void>;
}

function PrintScheduleEditorModal({
  open,
  editingJob,
  printers,
  onClose,
  onSaved,
}: PrintScheduleEditorModalProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const wasOpenRef = useRef(false);

  const [name, setName] = useState("");
  const [enabled, setEnabled] = useState(true);
  const [frequency, setFrequency] = useState<PrintScheduleFrequency>("daily");
  const [times, setTimes] = useState<string[]>(["08:00"]);
  const [days, setDays] = useState<number[]>([0, 1, 2, 3, 4, 5, 6]);
  const [utcOffset, setUtcOffset] = useState(() => -new Date().getTimezoneOffset());
  const [targetIps, setTargetIps] = useState<string[]>([]);
  const [printerSearch, setPrinterSearch] = useState("");

  const [copies, setCopies] = useState(1);
  const [paperSize, setPaperSize] = useState<PaperSize>("a4");
  const [colorMode, setColorMode] = useState<ColorMode>("color");
  const [sides, setSides] = useState<DuplexMode>("one-sided");
  const [pageRange, setPageRange] = useState("");
  const [fitMode, setFitMode] = useState<FitMode>("fit");

  // Files state: existing persisted files + queued new local files + removed existing file IDs
  const [existingFiles, setExistingFiles] = useState<ScheduledPrintFile[]>([]);
  const [removedFileIds, setRemovedFileIds] = useState<string[]>([]);
  const [queuedFiles, setQueuedFiles] = useState<File[]>([]);
  const [isDragging, setIsDragging] = useState(false);

  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) {
      wasOpenRef.current = false;
      return;
    }
    if (wasOpenRef.current) return;
    wasOpenRef.current = true;

    if (editingJob) {
      setName(editingJob.name);
      setEnabled(editingJob.enabled);
      setFrequency(editingJob.frequency);
      setTimes(editingJob.times.length ? [...editingJob.times] : ["08:00"]);
      setDays(editingJob.days_of_week.length ? [...editingJob.days_of_week] : [0, 1, 2, 3, 4, 5, 6]);
      setUtcOffset(editingJob.utc_offset_minutes);
      setTargetIps([...editingJob.target_ips]);
      setCopies(editingJob.copies);
      setPaperSize(editingJob.paper_size);
      setColorMode(editingJob.color_mode);
      setSides(editingJob.sides);
      setPageRange(editingJob.page_range || "");
      setFitMode(editingJob.fit_mode);
      setExistingFiles([...editingJob.files]);
    } else {
      setName("");
      setEnabled(true);
      setFrequency("daily");
      setTimes(["08:00"]);
      setDays([0, 1, 2, 3, 4, 5, 6]);
      setUtcOffset(-new Date().getTimezoneOffset());
      const firstOnline = printers.find((p) => p.online);
      setTargetIps(firstOnline ? [firstOnline.ip] : []);
      setCopies(1);
      setPaperSize("a4");
      setColorMode("color");
      setSides("one-sided");
      setPageRange("");
      setFitMode("fit");
      setExistingFiles([]);
    }
    setRemovedFileIds([]);
    setQueuedFiles([]);
    setPrinterSearch("");
    setError(null);
  }, [open, editingJob, printers]);

  const sortedPrinters = useMemo(
    () =>
      [...printers].sort((a, b) => {
        if (a.online !== b.online) return a.online ? -1 : 1;
        return a.name.localeCompare(b.name);
      }),
    [printers]
  );

  const filteredPrinters = useMemo(() => {
    const q = printerSearch.trim().toLowerCase();
    if (!q) return sortedPrinters;
    return sortedPrinters.filter((p) =>
      `${p.name} ${p.ip} ${p.model} ${p.vendor}`.toLowerCase().includes(q)
    );
  }, [sortedPrinters, printerSearch]);

  if (!open) return null;

  const visibleExistingFiles = existingFiles.filter((f) => !removedFileIds.includes(f.id));
  const totalSelectedFiles = visibleExistingFiles.length + queuedFiles.length;
  const hasCustomOffset = !UTC_OFFSET_OPTIONS.some((opt) => opt.minutes === utcOffset);

  const appendFiles = (list: FileList | File[]) => {
    const incoming = Array.from(list);
    if (!incoming.length) return;
    if (totalSelectedFiles + incoming.length > 10) {
      setError("At most 10 files can be attached to one print schedule.");
      return;
    }
    for (const f of incoming) {
      if (f.size === 0) {
        setError(`File '${f.name}' is empty.`);
        return;
      }
      if (f.size > 50 * 1024 * 1024) {
        setError(`File '${f.name}' exceeds the 50 MB limit.`);
        return;
      }
    }
    setQueuedFiles((prev) => [...prev, ...incoming]);
    setError(null);
  };

  const addTimeSlot = (preset?: string) => {
    if (times.length >= 12) return;
    if (preset) {
      if (!times.includes(preset)) setTimes((prev) => [...prev, preset].sort());
      return;
    }
    const candidates = ["08:00", "12:00", "14:00", "17:00", "20:00", "09:00", "10:00"];
    const next = candidates.find((c) => !times.includes(c)) || "12:00";
    setTimes((prev) => [...prev, next]);
  };

  const toggleDay = (dayId: number) => {
    setDays((prev) => {
      if (prev.includes(dayId)) {
        if (prev.length === 1) return prev;
        return prev.filter((d) => d !== dayId);
      }
      return [...prev, dayId].sort((a, b) => a - b);
    });
  };

  const togglePrinter = (ip: string) => {
    setTargetIps((prev) =>
      prev.includes(ip) ? prev.filter((item) => item !== ip) : [...prev, ip]
    );
    setError(null);
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const cleanName = name.trim();
    if (!cleanName) {
      setError("Please enter a name for this print schedule.");
      return;
    }
    if (totalSelectedFiles === 0) {
      setError("Please upload at least 1 file (PDF, image, Word doc, or text) to print.");
      return;
    }
    const cleanTimes = Array.from(new Set(times.map((t) => t.trim()).filter(Boolean))).sort();
    if (cleanTimes.length === 0) {
      setError("Add at least one run time.");
      return;
    }
    if (targetIps.length === 0) {
      setError("Select at least one target printer.");
      return;
    }

    const payload: ScheduledPrintJobPayload = {
      name: cleanName,
      enabled,
      frequency,
      times: cleanTimes,
      days_of_week: frequency === "daily" ? [0, 1, 2, 3, 4, 5, 6] : [...days].sort((a, b) => a - b),
      utc_offset_minutes: utcOffset,
      target_ips: targetIps,
      copies,
      color_mode: colorMode,
      paper_size: paperSize,
      sides,
      page_range: pageRange.trim() || null,
      fit_mode: fitMode,
    };

    setSaving(true);
    setError(null);
    let createdIdForCleanup: string | null = null;
    try {
      let currentJob: ScheduledPrintJob;
      if (editingJob) {
        currentJob = await api.updateScheduledPrintJob(editingJob.id, payload);
        for (const fid of removedFileIds) {
          currentJob = await api.removeScheduledPrintFile(editingJob.id, fid);
        }
      } else {
        currentJob = await api.createScheduledPrintJob(payload);
        createdIdForCleanup = currentJob.id;
      }

      if (queuedFiles.length > 0) {
        currentJob = await api.uploadScheduledPrintFiles(currentJob.id, queuedFiles);
      }
      createdIdForCleanup = null;
      await onSaved(currentJob, !editingJob);
    } catch (err) {
      if (createdIdForCleanup) {
        try {
          await api.deleteScheduledPrintJob(createdIdForCleanup);
        } catch {
          // Ignore rollback cleanup failure
        }
      }
      setError(err instanceof Error ? err.message : "Failed to save print schedule.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4 overflow-y-auto">
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-2xl rounded-2xl border border-slate-800 bg-slate-900 shadow-2xl overflow-hidden my-auto flex flex-col max-h-[92vh]"
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-cyan-500/15 border border-cyan-500/30 text-cyan-300">
              <CalendarClock className="h-4 w-4" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-slate-100">
                {editingJob ? "Edit Scheduled Print Job" : "New Scheduled Print Job"}
              </h3>
              <p className="text-[11px] text-slate-400">
                Attach 1, 2, or more files and choose when and where they print automatically
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={saving}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="p-5 space-y-5 overflow-y-auto">
          {/* Name & Enabled Switch */}
          <div className="flex flex-wrap items-end gap-3">
            <div className="flex-1 min-w-[200px] space-y-1">
              <label className="block text-xs font-medium text-slate-300">Schedule Name</label>
              <input
                type="text"
                required
                maxLength={120}
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder="e.g. Morning Lab Forms, Weekly Shift Checklist..."
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
              />
            </div>

            <div className="flex items-center gap-2 rounded-lg border border-slate-800 bg-slate-950/80 px-3 py-2">
              <span
                className={`text-xs font-semibold ${
                  enabled ? "text-emerald-300" : "text-slate-500"
                }`}
              >
                {enabled ? "Active" : "Paused"}
              </span>
              <button
                type="button"
                role="switch"
                aria-checked={enabled}
                onClick={() => setEnabled((v) => !v)}
                className={`relative inline-flex h-5 w-9 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors ${
                  enabled ? "bg-emerald-500" : "bg-slate-700"
                }`}
              >
                <span
                  className={`pointer-events-none inline-block h-4 w-4 transform rounded-full bg-white shadow transition ${
                    enabled ? "translate-x-4" : "translate-x-0"
                  }`}
                />
              </button>
            </div>
          </div>

          {/* Step 1: Files to Print (1, 2, or more) */}
          <div className="space-y-2.5">
            <div className="flex items-center justify-between">
              <label className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                1. Files to Print ({totalSelectedFiles} attached)
              </label>
              <span className="text-[10px] text-slate-500">
                Upload 1, 2, or up to 10 files (prints in order)
              </span>
            </div>

            <input
              ref={fileInputRef}
              type="file"
              multiple
              accept={ACCEPTED_FILE_TYPES}
              onChange={(e) => {
                if (e.target.files) appendFiles(e.target.files);
                e.target.value = "";
              }}
              className="hidden"
            />

            <div
              onDragOver={(e) => {
                e.preventDefault();
                setIsDragging(true);
              }}
              onDragLeave={() => setIsDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setIsDragging(false);
                if (e.dataTransfer.files?.length) appendFiles(e.dataTransfer.files);
              }}
              onClick={() => fileInputRef.current?.click()}
              className={`cursor-pointer rounded-xl border-2 border-dashed px-4 py-5 text-center transition-colors ${
                isDragging
                  ? "border-cyan-400 bg-cyan-500/10"
                  : "border-slate-700/80 bg-slate-950/50 hover:border-cyan-500/50"
              }`}
            >
              <FileUp className="mx-auto mb-1.5 h-5 w-5 text-cyan-300" />
              <p className="text-xs font-medium text-slate-200">
                Drop one or multiple files here, or click to add files
              </p>
              <p className="mt-0.5 text-[11px] text-slate-500">
                PDF, PNG/JPG/WebP/TIFF, Word (.docx), TXT/CSV/MD, Raw PCL/PS
              </p>
            </div>

            {totalSelectedFiles > 0 && (
              <div className="space-y-1.5">
                {visibleExistingFiles.map((f, idx) => (
                  <div
                    key={f.id}
                    className="flex items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/80 px-3 py-1.5"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                        #{idx + 1}
                      </span>
                      <FileIcon filename={f.filename} />
                      <span className="truncate text-xs text-slate-200">{f.filename}</span>
                      <span className="font-mono text-[10px] text-slate-500">
                        {formatBytes(f.size_bytes)}
                      </span>
                      <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[9px] uppercase text-emerald-300">
                        Saved
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={() => setRemovedFileIds((prev) => [...prev, f.id])}
                      className="rounded p-1 text-slate-400 hover:bg-rose-500/15 hover:text-rose-300"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}

                {queuedFiles.map((f, idx) => (
                  <div
                    key={`${f.name}-${idx}`}
                    className="flex items-center justify-between gap-2 rounded-lg border border-cyan-500/35 bg-cyan-950/20 px-3 py-1.5"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="rounded bg-cyan-500/20 px-1.5 py-0.5 font-mono text-[10px] text-cyan-200">
                        #{visibleExistingFiles.length + idx + 1}
                      </span>
                      <FileIcon filename={f.name} />
                      <span className="truncate text-xs text-slate-100">{f.name}</span>
                      <span className="font-mono text-[10px] text-slate-400">
                        {formatBytes(f.size)}
                      </span>
                      <span className="rounded bg-cyan-500/20 px-1.5 py-0.5 text-[9px] uppercase text-cyan-200">
                        New
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={() =>
                        setQueuedFiles((prev) => prev.filter((_, i) => i !== idx))
                      }
                      className="rounded p-1 text-slate-400 hover:bg-rose-500/15 hover:text-rose-300"
                    >
                      <X className="h-3.5 w-3.5" />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Step 2: Frequency (Per Day vs Per Week) + Times + Timezone */}
          <div className="space-y-3 pt-3 border-t border-slate-800/80">
            <label className="block text-xs font-semibold uppercase tracking-wider text-slate-400">
              2. Schedule Frequency &amp; Time
            </label>

            <div className="grid grid-cols-2 gap-2">
              <button
                type="button"
                onClick={() => setFrequency("daily")}
                className={`rounded-xl border p-3 text-left transition-colors ${
                  frequency === "daily"
                    ? "border-cyan-500/60 bg-cyan-500/15 text-slate-100"
                    : "border-slate-800 bg-slate-950/60 text-slate-400 hover:border-slate-700"
                }`}
              >
                <div className="text-xs font-semibold">Per Day (Daily)</div>
                <div className="mt-0.5 text-[10px] opacity-80">
                  Prints every day at the time(s) below
                </div>
              </button>

              <button
                type="button"
                onClick={() => {
                  setFrequency("weekly");
                  if (days.length === 7) setDays([6]); // default Sunday or let user pick
                }}
                className={`rounded-xl border p-3 text-left transition-colors ${
                  frequency === "weekly"
                    ? "border-indigo-500/60 bg-indigo-500/15 text-slate-100"
                    : "border-slate-800 bg-slate-950/60 text-slate-400 hover:border-slate-700"
                }`}
              >
                <div className="text-xs font-semibold">Per Week (Weekly)</div>
                <div className="mt-0.5 text-[10px] opacity-80">
                  Choose specific day(s) of the week
                </div>
              </button>
            </div>

            {frequency === "weekly" && (
              <div className="space-y-2 rounded-xl border border-slate-800 bg-slate-950/50 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 text-[11px] font-medium text-slate-300">
                    <CalendarDays className="h-3.5 w-3.5 text-indigo-400" />
                    Select Day(s) of Week
                  </span>
                  <div className="flex items-center gap-1 text-[10px]">
                    <button
                      type="button"
                      onClick={() => setDays([0, 1, 2, 3, 6])}
                      className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-slate-300 hover:border-cyan-500/50"
                    >
                      Sun–Thu
                    </button>
                    <button
                      type="button"
                      onClick={() => setDays([0, 1, 2, 3, 4])}
                      className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-slate-300 hover:border-cyan-500/50"
                    >
                      Mon–Fri
                    </button>
                    <button
                      type="button"
                      onClick={() => setDays([6])}
                      className="rounded border border-slate-700 bg-slate-900 px-2 py-0.5 text-slate-300 hover:border-cyan-500/50"
                    >
                      Every Sunday
                    </button>
                  </div>
                </div>
                <div className="grid grid-cols-7 gap-1.5">
                  {DAY_BUTTONS.map((d) => {
                    const active = days.includes(d.id);
                    return (
                      <button
                        key={d.id}
                        type="button"
                        onClick={() => toggleDay(d.id)}
                        className={`rounded-lg border py-1.5 text-xs font-semibold transition-colors ${
                          active
                            ? "border-indigo-500/70 bg-indigo-500/25 text-indigo-100"
                            : "border-slate-800 bg-slate-900 text-slate-500 hover:text-slate-300"
                        }`}
                      >
                        {d.label}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {/* Run Times */}
            <div className="space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[11px] font-medium text-slate-400">Run Time(s) (24h)</span>
                <div className="flex flex-wrap items-center gap-1">
                  {TIME_PRESETS.map((p) => (
                    <button
                      key={p}
                      type="button"
                      disabled={times.includes(p)}
                      onClick={() => addTimeSlot(p)}
                      className="rounded border border-slate-700 bg-slate-950 px-1.5 py-0.5 font-mono text-[10px] text-slate-300 hover:border-cyan-500/60 disabled:opacity-35"
                    >
                      +{p}
                    </button>
                  ))}
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                {times.map((t, idx) => (
                  <div
                    key={idx}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5"
                  >
                    <input
                      type="time"
                      required
                      value={t}
                      onChange={(e) =>
                        setTimes((prev) => prev.map((v, i) => (i === idx ? e.target.value : v)))
                      }
                      className="bg-transparent font-mono text-xs text-cyan-200 focus:outline-none"
                    />
                    {times.length > 1 && (
                      <button
                        type="button"
                        onClick={() => setTimes((prev) => prev.filter((_, i) => i !== idx))}
                        className="rounded p-0.5 text-slate-500 hover:text-rose-300"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                ))}
                {times.length < 12 && (
                  <button
                    type="button"
                    onClick={() => addTimeSlot()}
                    className="inline-flex items-center gap-1 rounded-lg border border-dashed border-slate-700 bg-slate-950/60 px-2.5 py-1.5 text-xs text-cyan-300 hover:border-cyan-500/60"
                  >
                    <Plus className="h-3.5 w-3.5" />
                    <span>Add Time</span>
                  </button>
                )}
              </div>
            </div>

            {/* Timezone */}
            <div className="space-y-1">
              <div className="flex items-center justify-between">
                <label className="text-[11px] font-medium text-slate-400">Timezone</label>
                <button
                  type="button"
                  onClick={() => setUtcOffset(-new Date().getTimezoneOffset())}
                  className="inline-flex items-center gap-1 text-[11px] font-medium text-cyan-400 hover:text-cyan-300"
                >
                  <Globe className="h-3 w-3" />
                  Use Browser Timezone
                </button>
              </div>
              <select
                value={utcOffset}
                onChange={(e) => setUtcOffset(Number(e.target.value))}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
              >
                {hasCustomOffset && (
                  <option value={utcOffset}>{formatOffset(utcOffset)} (Custom)</option>
                )}
                {UTC_OFFSET_OPTIONS.map((opt) => (
                  <option key={opt.minutes} value={opt.minutes}>
                    {opt.label}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* Step 3: Target Printer(s) */}
          <div className="space-y-2.5 pt-3 border-t border-slate-800/80">
            <div className="flex items-center justify-between">
              <label className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
                <PrinterIcon className="h-3.5 w-3.5 text-cyan-400" />
                3. Target Printer(s) ({targetIps.length} selected)
              </label>
              {targetIps.length > 0 && (
                <button
                  type="button"
                  onClick={() => setTargetIps([])}
                  className="text-[11px] text-slate-400 hover:text-slate-200"
                >
                  Clear selection
                </button>
              )}
            </div>

            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
              <input
                type="text"
                value={printerSearch}
                onChange={(e) => setPrinterSearch(e.target.value)}
                placeholder="Search printers by name, IP, model..."
                className="w-full rounded-lg border border-slate-800 bg-slate-950 pl-8 pr-3 py-1.5 text-xs text-slate-200 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
              />
            </div>

            <div className="max-h-36 overflow-y-auto grid grid-cols-1 sm:grid-cols-2 gap-1.5 pr-1">
              {filteredPrinters.map((p) => {
                const checked = targetIps.includes(p.ip);
                return (
                  <button
                    key={p.ip}
                    type="button"
                    onClick={() => togglePrinter(p.ip)}
                    className={`flex items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left transition-colors ${
                      checked
                        ? "border-cyan-500/60 bg-cyan-500/15 text-slate-100"
                        : "border-slate-800 bg-slate-950/70 text-slate-300 hover:border-slate-700"
                    }`}
                  >
                    <span
                      className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border ${
                        checked
                          ? "border-cyan-400 bg-cyan-500 text-slate-950"
                          : "border-slate-700 bg-slate-950"
                      }`}
                    >
                      {checked && <Check className="h-3 w-3 stroke-[3]" />}
                    </span>
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-xs font-medium">{p.name}</div>
                      <div className="truncate font-mono text-[10px] text-slate-400">
                        {p.ip} &middot; {p.vendor.toUpperCase()} &middot;{" "}
                        {p.online ? "Online" : "Offline"}
                      </div>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Step 4: Print Options */}
          <div className="space-y-3 pt-3 border-t border-slate-800/80">
            <label className="block text-xs font-semibold uppercase tracking-wider text-slate-400">
              4. Print Settings
            </label>
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Copies</label>
                <div className="flex items-center rounded-lg border border-slate-700 bg-slate-950 overflow-hidden">
                  <button
                    type="button"
                    onClick={() => setCopies((c) => Math.max(1, c - 1))}
                    className="px-2 py-1.5 text-slate-300 hover:bg-slate-800"
                  >
                    <Minus className="h-3 w-3" />
                  </button>
                  <input
                    type="number"
                    min={1}
                    max={50}
                    value={copies}
                    onChange={(e) =>
                      setCopies(Math.max(1, Math.min(50, Number(e.target.value) || 1)))
                    }
                    className="w-full bg-transparent text-center font-mono text-xs text-slate-100 focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => setCopies((c) => Math.min(50, c + 1))}
                    className="px-2 py-1.5 text-slate-300 hover:bg-slate-800"
                  >
                    <Plus className="h-3 w-3" />
                  </button>
                </div>
              </div>

              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Paper</label>
                <select
                  value={paperSize}
                  onChange={(e) => setPaperSize(e.target.value as PaperSize)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                >
                  <option value="a4">A4</option>
                  <option value="letter">Letter</option>
                </select>
              </div>

              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Color</label>
                <select
                  value={colorMode}
                  onChange={(e) => setColorMode(e.target.value as ColorMode)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                >
                  <option value="color">Color</option>
                  <option value="monochrome">Grayscale</option>
                </select>
              </div>

              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Sides</label>
                <select
                  value={sides}
                  onChange={(e) => setSides(e.target.value as DuplexMode)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                >
                  <option value="one-sided">One-Sided</option>
                  <option value="two-sided-long-edge">2-Sided (Long)</option>
                  <option value="two-sided-short-edge">2-Sided (Short)</option>
                </select>
              </div>
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">
                  PDF Page Range <span className="text-slate-500">(optional)</span>
                </label>
                <input
                  type="text"
                  value={pageRange}
                  onChange={(e) => setPageRange(e.target.value)}
                  placeholder="All pages (or e.g. 1-2)"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-[11px] text-slate-400 mb-1">Image Scaling</label>
                <select
                  value={fitMode}
                  onChange={(e) => setFitMode(e.target.value as FitMode)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                >
                  <option value="fit">Fit to Page (keep margins)</option>
                  <option value="fill">Fill Page (edge-to-edge)</option>
                </select>
              </div>
            </div>
          </div>

          {error && (
            <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/60 px-3 py-2.5 text-xs text-rose-200">
              <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex items-center justify-end gap-2 border-t border-slate-800 px-5 py-3.5 bg-slate-950/40">
          <button
            type="button"
            onClick={onClose}
            disabled={saving}
            className="rounded-lg border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={saving}
            className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-4 py-2 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
          >
            {saving ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Save className="h-3.5 w-3.5" />
            )}
            <span>{editingJob ? "Save Print Schedule" : "Create Print Schedule"}</span>
          </button>
        </div>
      </form>
    </div>
  );
}

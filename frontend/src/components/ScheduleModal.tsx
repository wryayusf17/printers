import { FormEvent, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  CalendarDays,
  Check,
  Clock,
  Globe,
  Loader2,
  Plus,
  Printer as PrinterIcon,
  Save,
  Search,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import type {
  DailyHeadCleanSchedule,
  DailyHeadCleanStatus,
  HeadCleanMode,
  HeadCleanStrength,
  Printer,
} from "../types/printer";

interface ScheduleModalProps {
  open: boolean;
  automation: DailyHeadCleanStatus | null;
  printers: Printer[];
  onClose: () => void;
  onSave: (schedule: DailyHeadCleanSchedule) => Promise<void>;
}

const INKJET_VENDORS = new Set(["epson", "brother"]);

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

type TargetScope = "inkjets" | "all" | "custom";

function formatOffset(minutes: number): string {
  const sign = minutes >= 0 ? "+" : "-";
  const abs = Math.abs(minutes);
  const hh = String(Math.floor(abs / 60)).padStart(2, "0");
  const mm = String(abs % 60).padStart(2, "0");
  return `UTC${sign}${hh}:${mm}`;
}

export function ScheduleModal({
  open,
  automation,
  printers,
  onClose,
  onSave,
}: ScheduleModalProps) {
  const [enabled, setEnabled] = useState(true);
  const [times, setTimes] = useState<string[]>(["08:00"]);
  const [days, setDays] = useState<number[]>([0, 1, 2, 3, 4, 5, 6]);
  const [utcOffset, setUtcOffset] = useState(180);
  const [mode, setMode] = useState<HeadCleanMode>("all");
  const [strength, setStrength] = useState<HeadCleanStrength>("normal");
  const [scope, setScope] = useState<TargetScope>("inkjets");
  const [targetIps, setTargetIps] = useState<string[]>([]);
  const [printerSearch, setPrinterSearch] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open || !automation) return;
    const s = automation.schedule;
    setEnabled(s.enabled);
    setTimes(s.times && s.times.length > 0 ? [...s.times] : [s.time || "08:00"]);
    setDays(s.days_of_week && s.days_of_week.length > 0 ? [...s.days_of_week] : [0, 1, 2, 3, 4, 5, 6]);
    setUtcOffset(s.utc_offset_minutes);
    setMode(s.mode);
    setStrength(s.strength);
    if (s.target_ips && s.target_ips.length > 0) {
      setScope("custom");
      setTargetIps([...s.target_ips]);
    } else if (s.inkjet_only) {
      setScope("inkjets");
      setTargetIps([]);
    } else {
      setScope("all");
      setTargetIps([]);
    }
    setPrinterSearch("");
    setError(null);
  }, [open, automation]);

  const supportedPrinters = useMemo(
    () =>
      [...printers]
        .filter((p) => p.supports_head_clean)
        .sort((a, b) => {
          if (a.online !== b.online) return a.online ? -1 : 1;
          return a.name.localeCompare(b.name);
        }),
    [printers]
  );

  const filteredPrinters = useMemo(() => {
    const q = printerSearch.trim().toLowerCase();
    if (!q) return supportedPrinters;
    return supportedPrinters.filter((p) =>
      `${p.name} ${p.ip} ${p.model} ${p.vendor}`.toLowerCase().includes(q)
    );
  }, [supportedPrinters, printerSearch]);

  const matchedOnlineCount = useMemo(() => {
    const selectedSet = new Set(targetIps);
    return printers.filter((p) => {
      if (!p.online || !p.supports_head_clean) return false;
      if (scope === "custom") return selectedSet.has(p.ip);
      if (scope === "inkjets") return INKJET_VENDORS.has(p.vendor);
      return true;
    }).length;
  }, [printers, scope, targetIps]);

  if (!open || !automation) return null;

  const updateTimeAt = (index: number, value: string) => {
    setTimes((prev) => prev.map((t, i) => (i === index ? value : t)));
    setError(null);
  };

  const addTimeSlot = (defaultValue?: string) => {
    if (times.length >= 12) return;
    if (defaultValue) {
      if (!times.includes(defaultValue)) {
        setTimes((prev) => [...prev, defaultValue].sort());
      }
      return;
    }
    const candidates = ["08:00", "12:00", "14:00", "17:00", "20:00", "06:00", "10:00", "16:00"];
    const next = candidates.find((c) => !times.includes(c)) || "12:00";
    setTimes((prev) => [...prev, next]);
    setError(null);
  };

  const removeTimeAt = (index: number) => {
    if (times.length <= 1) return;
    setTimes((prev) => prev.filter((_, i) => i !== index));
    setError(null);
  };

  const toggleDay = (dayId: number) => {
    setDays((prev) => {
      if (prev.includes(dayId)) {
        if (prev.length === 1) return prev; // keep at least 1 day selected
        return prev.filter((d) => d !== dayId);
      }
      return [...prev, dayId].sort((a, b) => a - b);
    });
    setError(null);
  };

  const togglePrinterIp = (ip: string) => {
    setTargetIps((prev) =>
      prev.includes(ip) ? prev.filter((item) => item !== ip) : [...prev, ip]
    );
    setError(null);
  };

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    const cleanedTimes = Array.from(new Set(times.map((t) => t.trim()).filter(Boolean))).sort();
    if (cleanedTimes.length === 0) {
      setError("Please add at least one valid run time.");
      return;
    }
    if (days.length === 0) {
      setError("Please select at least one day of the week.");
      return;
    }
    if (scope === "custom" && targetIps.length === 0) {
      setError("Select at least one printer, or choose Online Inkjets / All Online Printers.");
      return;
    }

    setSaving(true);
    setError(null);
    try {
      await onSave({
        enabled,
        time: cleanedTimes[0],
        times: cleanedTimes,
        days_of_week: [...days].sort((a, b) => a - b),
        utc_offset_minutes: utcOffset,
        mode,
        strength,
        inkjet_only: scope === "inkjets",
        target_ips: scope === "custom" ? targetIps : [],
      });
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save schedule.");
    } finally {
      setSaving(false);
    }
  };

  const hasCustomOffset = !UTC_OFFSET_OPTIONS.some((opt) => opt.minutes === utcOffset);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4 overflow-y-auto">
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-2xl rounded-2xl border border-slate-800 bg-slate-900 shadow-2xl overflow-hidden my-auto flex flex-col max-h-[90vh]"
      >
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-emerald-500/15 border border-emerald-500/30 text-emerald-300">
              <Clock className="h-4 w-4" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-slate-100">
                Manage Head Clean Schedule
              </h3>
              <p className="text-[11px] text-slate-400">
                Set exact run times, active days, cleaning strength, and target printers from the web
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
          {/* Master Enable Toggle + Server Clock */}
          <div
            className={`flex flex-wrap items-center justify-between gap-3 rounded-xl border p-3.5 ${
              enabled
                ? "border-emerald-500/35 bg-emerald-950/25"
                : "border-slate-800 bg-slate-950/60"
            }`}
          >
            <div className="space-y-0.5">
              <div className="flex items-center gap-2">
                <span className="text-xs font-semibold text-slate-100">
                  Scheduled Auto Head Clean
                </span>
                <span
                  className={`rounded-full border px-2 py-0.5 text-[10px] font-semibold uppercase ${
                    enabled
                      ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                      : "border-slate-700 bg-slate-800 text-slate-400"
                  }`}
                >
                  {enabled ? "ON" : "OFF"}
                </span>
              </div>
              {automation.server_time_local && (
                <p className="text-[11px] text-slate-400">
                  Scheduler clock:{" "}
                  <span className="font-mono text-slate-300">{automation.server_time_local}</span>
                </p>
              )}
            </div>

            <button
              type="button"
              role="switch"
              aria-checked={enabled}
              onClick={() => setEnabled((v) => !v)}
              className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 focus:outline-none focus:ring-2 focus:ring-cyan-500/60 ${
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

          {/* Run Times & Timezone */}
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                Run Times (24-Hour)
              </label>
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-[10px] text-slate-500">Quick add:</span>
                {TIME_PRESETS.map((preset) => (
                  <button
                    key={preset}
                    type="button"
                    onClick={() => addTimeSlot(preset)}
                    disabled={times.includes(preset) || times.length >= 12}
                    className="rounded border border-slate-700/80 bg-slate-950 px-2 py-0.5 font-mono text-[10px] text-slate-300 hover:border-cyan-500/60 hover:text-cyan-200 disabled:opacity-35 disabled:cursor-not-allowed"
                  >
                    +{preset}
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
                    onChange={(e) => updateTimeAt(idx, e.target.value)}
                    className="bg-transparent font-mono text-xs text-cyan-200 focus:outline-none"
                  />
                  {times.length > 1 && (
                    <button
                      type="button"
                      onClick={() => removeTimeAt(idx)}
                      className="rounded p-0.5 text-slate-500 hover:bg-rose-500/15 hover:text-rose-300"
                      title="Remove this scheduled time"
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
                  className="inline-flex items-center gap-1 rounded-lg border border-dashed border-slate-700 bg-slate-950/60 px-3 py-1.5 text-xs font-medium text-cyan-300 hover:border-cyan-500/60 hover:bg-cyan-500/10"
                >
                  <Plus className="h-3.5 w-3.5" />
                  <span>Add Time</span>
                </button>
              )}
            </div>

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

          {/* Active Days of Week */}
          <div className="space-y-2.5 pt-3 border-t border-slate-800/80">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
                <CalendarDays className="h-3.5 w-3.5 text-cyan-400" />
                Active Days
              </label>
              <div className="flex items-center gap-1.5 text-[10px]">
                <button
                  type="button"
                  onClick={() => setDays([0, 1, 2, 3, 4, 5, 6])}
                  className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-300 hover:border-cyan-500/50"
                >
                  Every day
                </button>
                <button
                  type="button"
                  onClick={() => setDays([0, 1, 2, 3, 6])}
                  className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-300 hover:border-cyan-500/50"
                >
                  Sun–Thu
                </button>
                <button
                  type="button"
                  onClick={() => setDays([0, 1, 2, 3, 4])}
                  className="rounded border border-slate-700 bg-slate-950 px-2 py-0.5 text-slate-300 hover:border-cyan-500/50"
                >
                  Mon–Fri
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
                    className={`rounded-lg border py-2 text-xs font-semibold transition-colors ${
                      active
                        ? "border-cyan-500/60 bg-cyan-500/20 text-cyan-100"
                        : "border-slate-800 bg-slate-950/60 text-slate-500 hover:border-slate-700 hover:text-slate-300"
                    }`}
                  >
                    {d.label}
                  </button>
                );
              })}
            </div>
          </div>

          {/* Clean Mode & Strength */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 pt-3 border-t border-slate-800/80">
            <div className="space-y-2">
              <label className="block text-xs font-semibold uppercase tracking-wider text-slate-400">
                Clean Mode
              </label>
              <div className="grid grid-cols-3 gap-1.5">
                {(
                  [
                    { id: "all", label: "All" },
                    { id: "black", label: "Black" },
                    { id: "color", label: "Color" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setMode(opt.id)}
                    className={`rounded-lg border py-2 text-xs font-medium transition-colors ${
                      mode === opt.id
                        ? "border-indigo-500 bg-indigo-500/20 text-indigo-100"
                        : "border-slate-800 bg-slate-950/60 text-slate-400 hover:border-slate-700"
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="space-y-2">
              <label className="block text-xs font-semibold uppercase tracking-wider text-slate-400">
                Strength
              </label>
              <div className="grid grid-cols-3 gap-1.5">
                {(
                  [
                    { id: "normal", label: "Normal" },
                    { id: "strong", label: "Strong" },
                    { id: "strongest", label: "Power" },
                  ] as const
                ).map((opt) => (
                  <button
                    key={opt.id}
                    type="button"
                    onClick={() => setStrength(opt.id)}
                    className={`rounded-lg border py-2 text-xs font-medium transition-colors ${
                      strength === opt.id
                        ? "border-indigo-500 bg-indigo-500/20 text-indigo-100"
                        : "border-slate-800 bg-slate-950/60 text-slate-400 hover:border-slate-700"
                    }`}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* Target Printers */}
          <div className="space-y-2.5 pt-3 border-t border-slate-800/80">
            <label className="inline-flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
              <PrinterIcon className="h-3.5 w-3.5 text-cyan-400" />
              Target Printers
            </label>

            <div className="grid grid-cols-1 sm:grid-cols-3 gap-2">
              {(
                [
                  {
                    id: "inkjets",
                    label: "Online Inkjets",
                    desc: "Epson & Brother (no paper used)",
                  },
                  {
                    id: "all",
                    label: "All Online Printers",
                    desc: "Includes Canon/Xerox cleaning sheets",
                  },
                  {
                    id: "custom",
                    label: "Selected Printers",
                    desc: "Hand-pick specific printers",
                  },
                ] as const
              ).map((opt) => (
                <button
                  key={opt.id}
                  type="button"
                  onClick={() => {
                    setScope(opt.id);
                    setError(null);
                  }}
                  className={`rounded-lg border p-2.5 text-left transition-colors ${
                    scope === opt.id
                      ? "border-cyan-500/60 bg-cyan-500/15 text-slate-100"
                      : "border-slate-800 bg-slate-950/60 text-slate-400 hover:border-slate-700"
                  }`}
                >
                  <div className="text-xs font-semibold">{opt.label}</div>
                  <div className="mt-0.5 text-[10px] opacity-75">{opt.desc}</div>
                </button>
              ))}
            </div>

            {scope === "custom" && (
              <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 space-y-2">
                <div className="flex items-center gap-2">
                  <div className="relative flex-1">
                    <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                    <input
                      type="text"
                      value={printerSearch}
                      onChange={(e) => setPrinterSearch(e.target.value)}
                      placeholder="Filter printers by name, IP, model..."
                      className="w-full rounded-lg border border-slate-800 bg-slate-900 pl-8 pr-3 py-1.5 text-xs text-slate-200 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
                    />
                  </div>
                  <button
                    type="button"
                    onClick={() =>
                      setTargetIps(
                        supportedPrinters.filter((p) => p.online).map((p) => p.ip)
                      )
                    }
                    className="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-[11px] text-slate-300 hover:bg-slate-800"
                  >
                    All Online
                  </button>
                  <button
                    type="button"
                    onClick={() => setTargetIps([])}
                    className="rounded-lg border border-slate-800 bg-slate-900 px-2 py-1.5 text-[11px] text-slate-400 hover:text-slate-200"
                  >
                    Clear
                  </button>
                </div>

                <div className="max-h-40 overflow-y-auto grid grid-cols-1 sm:grid-cols-2 gap-1.5 pr-1">
                  {filteredPrinters.map((p) => {
                    const checked = targetIps.includes(p.ip);
                    return (
                      <button
                        key={p.ip}
                        type="button"
                        onClick={() => togglePrinterIp(p.ip)}
                        className={`flex items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left transition-colors ${
                          checked
                            ? "border-cyan-500/60 bg-cyan-500/15 text-slate-100"
                            : "border-slate-800 bg-slate-900/80 text-slate-300 hover:border-slate-700"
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
            )}
          </div>

          {error && (
            <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/60 px-3 py-2.5 text-xs text-rose-200">
              <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}
        </div>

        {/* Footer */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 px-5 py-3.5 bg-slate-950/40">
          <div className="inline-flex items-center gap-1.5 text-xs text-slate-400">
            <Sparkles className="h-3.5 w-3.5 text-emerald-400" />
            <span>
              Matches <strong className="text-slate-100">{matchedOnlineCount}</strong> currently
              online printer{matchedOnlineCount === 1 ? "" : "s"}
            </span>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={onClose}
              disabled={saving}
              className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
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
              <span>Save Schedule</span>
            </button>
          </div>
        </div>
      </form>
    </div>
  );
}

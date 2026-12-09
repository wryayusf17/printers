import { FormEvent, useEffect, useState } from "react";
import { FlaskConical, Loader2, Save, ShieldCheck, Trash2, X } from "lucide-react";
import type { RuntimeSettings } from "../types/printer";

interface SettingsModalProps {
  open: boolean;
  settings: RuntimeSettings;
  hasDemoPrinters: boolean;
  onClose: () => void;
  onSave: (next: Omit<RuntimeSettings, "auth_enabled">) => Promise<void>;
  onLoadDemo: () => Promise<void>;
  onClearDemo: () => Promise<void>;
}

const HEAD_CLEAN_PRESETS = [
  { label: "5m", seconds: 300 },
  { label: "10m", seconds: 600 },
  { label: "15m", seconds: 900 },
  { label: "30m", seconds: 1800 },
];

export function SettingsModal({
  open,
  settings,
  hasDemoPrinters,
  onClose,
  onSave,
  onLoadDemo,
  onClearDemo,
}: SettingsModalProps) {
  const [form, setForm] = useState<Omit<RuntimeSettings, "auth_enabled">>({
    head_clean_cooldown_seconds: settings.head_clean_cooldown_seconds,
    nozzle_check_cooldown_seconds: settings.nozzle_check_cooldown_seconds,
    reboot_cooldown_seconds: settings.reboot_cooldown_seconds,
    low_ink_threshold: settings.low_ink_threshold,
    snmp_read_community: settings.snmp_read_community,
    snmp_write_community: settings.snmp_write_community,
    auto_refresh_seconds: settings.auto_refresh_seconds,
    saved_subnets: settings.saved_subnets,
  });
  const [subnetsInput, setSubnetsInput] = useState(settings.saved_subnets.join(", "));
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (open) {
      setForm({
        head_clean_cooldown_seconds: settings.head_clean_cooldown_seconds,
        nozzle_check_cooldown_seconds: settings.nozzle_check_cooldown_seconds,
        reboot_cooldown_seconds: settings.reboot_cooldown_seconds,
        low_ink_threshold: settings.low_ink_threshold,
        snmp_read_community: settings.snmp_read_community,
        snmp_write_community: settings.snmp_write_community,
        auto_refresh_seconds: settings.auto_refresh_seconds,
        saved_subnets: settings.saved_subnets,
      });
      setSubnetsInput(settings.saved_subnets.join(", "));
    }
  }, [open, settings]);

  if (!open) return null;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      const parsedSubnets = subnetsInput
        .split(/[,;\n]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      await onSave({ ...form, saved_subnets: parsedSubnets });
      onClose();
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm">
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-lg rounded-xl border border-slate-700/80 bg-slate-900 shadow-2xl max-h-[90vh] flex flex-col"
      >
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <h3 className="text-sm font-semibold text-slate-100">
            Cooldown, Telemetry &amp; SNMP Settings
          </h3>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="p-5 space-y-5 overflow-y-auto">
          {/* Cooldown Protection Section */}
          <div className="space-y-3">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Cooldown Protection
            </h4>

            <div className="space-y-1.5">
              <div className="flex items-center justify-between">
                <label className="text-xs font-medium text-slate-300">
                  Head Clean Cooldown (seconds)
                </label>
                <div className="flex gap-1">
                  {HEAD_CLEAN_PRESETS.map((p) => (
                    <button
                      key={p.label}
                      type="button"
                      onClick={() =>
                        setForm((prev) => ({
                          ...prev,
                          head_clean_cooldown_seconds: p.seconds,
                        }))
                      }
                      className={`rounded px-2 py-0.5 text-[10px] font-mono border transition-colors ${
                        form.head_clean_cooldown_seconds === p.seconds
                          ? "border-cyan-500 bg-cyan-500/20 text-cyan-200"
                          : "border-slate-700 bg-slate-950 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      {p.label}
                    </button>
                  ))}
                </div>
              </div>
              <input
                type="number"
                min={0}
                max={86400}
                value={form.head_clean_cooldown_seconds}
                onChange={(e) =>
                  setForm((prev) => ({
                    ...prev,
                    head_clean_cooldown_seconds: Math.max(0, Number(e.target.value) || 0),
                  }))
                }
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-300">
                  Nozzle Check Cooldown (s)
                </label>
                <input
                  type="number"
                  min={0}
                  max={3600}
                  value={form.nozzle_check_cooldown_seconds}
                  onChange={(e) =>
                    setForm((prev) => ({
                      ...prev,
                      nozzle_check_cooldown_seconds: Math.max(0, Number(e.target.value) || 0),
                    }))
                  }
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                />
              </div>

              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-300">
                  Reboot Cooldown (s)
                </label>
                <input
                  type="number"
                  min={0}
                  max={3600}
                  value={form.reboot_cooldown_seconds}
                  onChange={(e) =>
                    setForm((prev) => ({
                      ...prev,
                      reboot_cooldown_seconds: Math.max(0, Number(e.target.value) || 0),
                    }))
                  }
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                />
              </div>
            </div>
          </div>

          {/* Ink & SNMP Section */}
          <div className="space-y-3 pt-4 border-t border-slate-800">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              SNMP &amp; Polling Defaults
            </h4>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-300">
                  Low Ink Alert Threshold (%)
                </label>
                <input
                  type="number"
                  min={1}
                  max={90}
                  value={form.low_ink_threshold}
                  onChange={(e) =>
                    setForm((prev) => ({
                      ...prev,
                      low_ink_threshold: Math.min(90, Math.max(1, Number(e.target.value) || 20)),
                    }))
                  }
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                />
              </div>

              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-300">Auto-Refresh Interval</label>
                <select
                  value={form.auto_refresh_seconds}
                  onChange={(e) =>
                    setForm((prev) => ({
                      ...prev,
                      auto_refresh_seconds: Number(e.target.value),
                    }))
                  }
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                >
                  <option value={0}>Disabled (manual only)</option>
                  <option value={30}>Every 30 seconds</option>
                  <option value={60}>Every 60 seconds</option>
                  <option value={180}>Every 3 minutes</option>
                  <option value={300}>Every 5 minutes</option>
                </select>
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-300">
                  Default SNMP Read Community
                </label>
                <input
                  type="text"
                  value={form.snmp_read_community}
                  onChange={(e) =>
                    setForm((prev) => ({ ...prev, snmp_read_community: e.target.value }))
                  }
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                />
              </div>
              <div className="space-y-1">
                <label className="text-xs font-medium text-slate-300">
                  Default SNMP Write Community
                </label>
                <input
                  type="text"
                  value={form.snmp_write_community}
                  onChange={(e) =>
                    setForm((prev) => ({ ...prev, snmp_write_community: e.target.value }))
                  }
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                />
              </div>
            </div>

            <div className="space-y-1">
              <label className="text-xs font-medium text-slate-300">
                Saved Auto-Scan VLAN Subnets (comma-separated)
              </label>
              <input
                type="text"
                value={subnetsInput}
                onChange={(e) => setSubnetsInput(e.target.value)}
                placeholder="10.2.10.0/24, 10.2.100.0/24"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
              />
              <p className="text-[11px] text-slate-500">
                Automatically scanned alongside LAN discovery on startup and when clicking Auto-Discover All.
              </p>
            </div>
          </div>

          {/* Demo & Security Info */}
          <div className="space-y-3 pt-4 border-t border-slate-800">
            <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Sandbox &amp; Security
            </h4>
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3">
              <div className="text-xs text-slate-300">
                <div className="font-medium">Simulated Demo Fleet</div>
                <div className="text-[11px] text-slate-500">
                  Test ink bars &amp; cooldowns safely without touching hardware
                </div>
              </div>
              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={async () => {
                    await onLoadDemo();
                    onClose();
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/15 px-3 py-1.5 text-xs font-medium text-cyan-200 hover:bg-cyan-500/25"
                >
                  <FlaskConical className="h-3.5 w-3.5" />
                  Load Demo
                </button>
                {hasDemoPrinters && (
                  <button
                    type="button"
                    onClick={async () => {
                      await onClearDemo();
                      onClose();
                    }}
                    className="inline-flex items-center gap-1 rounded-lg border border-rose-500/35 bg-rose-500/10 px-2.5 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-500/20"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                    Clear
                  </button>
                )}
              </div>
            </div>

            <div className="flex items-start gap-2 rounded-lg border border-slate-800 bg-slate-950/50 p-3 text-xs text-slate-400">
              <ShieldCheck
                className={`h-4 w-4 shrink-0 mt-0.5 ${
                  settings.auth_enabled ? "text-emerald-400" : "text-slate-500"
                }`}
              />
              <p>
                {settings.auth_enabled
                  ? "Dashboard password authentication is enabled via DASHBOARD_PASSWORD."
                  : "Dashboard authentication is currently open. Set the DASHBOARD_PASSWORD environment variable (or use Nginx Basic Auth) before exposing to staff."}
              </p>
            </div>
          </div>
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-slate-800 px-5 py-3.5">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={saving}
            className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-4 py-2 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
          >
            {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
            <span>Save Settings</span>
          </button>
        </div>
      </form>
    </div>
  );
}

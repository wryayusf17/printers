import { useEffect, useState } from "react";
import { AlertTriangle, Power, ShieldAlert, Sparkles, X } from "lucide-react";
import type { HeadCleanMode, HeadCleanStrength, Printer, RebootMode } from "../types/printer";
import { formatDurationMMSS } from "../utils/format";

export type ConfirmDialogState =
  | { type: "head_clean"; printer: Printer }
  | { type: "reboot"; printer: Printer }
  | { type: "delete"; printer: Printer }
  | null;

interface ConfirmModalProps {
  dialog: ConfirmDialogState;
  headCleanCooldownSeconds: number;
  rebootCooldownSeconds: number;
  onClose: () => void;
  onConfirmHeadClean: (ip: string, mode: HeadCleanMode, strength: HeadCleanStrength) => void;
  onConfirmReboot: (ip: string, community: string, resetType: RebootMode) => void;
  onConfirmDelete: (ip: string) => void;
}

export function ConfirmModal({
  dialog,
  headCleanCooldownSeconds,
  rebootCooldownSeconds,
  onClose,
  onConfirmHeadClean,
  onConfirmReboot,
  onConfirmDelete,
}: ConfirmModalProps) {
  const [cleanMode, setCleanMode] = useState<HeadCleanMode>("all");
  const [cleanStrength, setCleanStrength] = useState<HeadCleanStrength>("normal");
  const [resetType, setResetType] = useState<RebootMode>("cold");
  const [community, setCommunity] = useState("private");

  useEffect(() => {
    if (dialog?.type === "head_clean") {
      setCleanMode("all");
      setCleanStrength("normal");
    } else if (dialog?.type === "reboot") {
      setResetType("cold");
      setCommunity(dialog.printer.write_community || "private");
    }
  }, [dialog]);

  if (!dialog) return null;

  const isLaserVendor = ["canon", "xerox", "hp", "ricoh", "kyocera"].includes(
    dialog.printer.vendor
  );

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm">
      <div className="w-full max-w-md rounded-xl border border-slate-700/80 bg-slate-900 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            {dialog.type === "head_clean" && (
              <span className="rounded-lg bg-indigo-500/15 p-1.5 text-indigo-300 border border-indigo-500/30">
                <Sparkles className="h-4 w-4" />
              </span>
            )}
            {dialog.type === "reboot" && (
              <span className="rounded-lg bg-amber-500/15 p-1.5 text-amber-300 border border-amber-500/30">
                <Power className="h-4 w-4" />
              </span>
            )}
            {dialog.type === "delete" && (
              <span className="rounded-lg bg-rose-500/15 p-1.5 text-rose-300 border border-rose-500/30">
                <AlertTriangle className="h-4 w-4" />
              </span>
            )}
            <div>
              <h3 className="text-sm font-semibold text-slate-100">
                {dialog.type === "head_clean" &&
                  (isLaserVendor ? "Run Laser Drum / Fuser Maintenance" : "Run Print Head Cleaning")}
                {dialog.type === "reboot" && "Reboot Network Printer"}
                {dialog.type === "delete" && "Remove Printer"}
              </h3>
              <p className="text-xs text-slate-400 font-mono">
                {dialog.printer.name} ({dialog.printer.ip})
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="p-5 space-y-4">
          {dialog.type === "head_clean" && (
            <>
              <div className="space-y-2">
                <label className="text-xs font-medium text-slate-300">
                  {isLaserVendor ? "Maintenance Action (PJL / PCL5c)" : "Cleaning Target"}
                </label>
                <div className="grid grid-cols-3 gap-2">
                  {(isLaserVendor
                    ? ([
                        { id: "all", label: "CMYK Clean", sub: "Drum & Fuser" },
                        { id: "black", label: "Black Fuser", sub: "Roller Sheet" },
                        { id: "color", label: "Soft Reset", sub: "@PJL RESET" },
                      ] as const)
                    : ([
                        { id: "all", label: "All Heads", sub: "CMYK" },
                        { id: "black", label: "Black Only", sub: "K" },
                        { id: "color", label: "Color Only", sub: "CMY" },
                      ] as const)
                  ).map((opt) => (
                    <button
                      key={opt.id}
                      type="button"
                      onClick={() => setCleanMode(opt.id)}
                      className={`rounded-lg border px-3 py-2 text-left transition-colors ${
                        cleanMode === opt.id
                          ? "border-indigo-500 bg-indigo-500/15 text-indigo-100"
                          : "border-slate-800 bg-slate-950/60 text-slate-300 hover:border-slate-700"
                      }`}
                    >
                      <div className="text-xs font-semibold">{opt.label}</div>
                      <div className="text-[10px] text-slate-400">{opt.sub}</div>
                    </button>
                  ))}
                </div>
              </div>

              {dialog.printer.vendor === "brother" && (
                <div className="space-y-2">
                  <label className="text-xs font-medium text-slate-300">
                    Brother Cleaning Strength (PJL Purge)
                  </label>
                  <div className="grid grid-cols-3 gap-2">
                    {(
                      [
                        { id: "normal", label: "Normal", sub: "Standard" },
                        { id: "strong", label: "Strong", sub: "Power Purge" },
                        { id: "strongest", label: "Strongest", sub: "Deep Purge" },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setCleanStrength(opt.id)}
                        className={`rounded-lg border px-3 py-2 text-left transition-colors ${
                          cleanStrength === opt.id
                            ? "border-sky-500 bg-sky-500/15 text-sky-100"
                            : "border-slate-800 bg-slate-950/60 text-slate-300 hover:border-slate-700"
                        }`}
                      >
                        <div className="text-xs font-semibold">{opt.label}</div>
                        <div className="text-[10px] text-slate-400">{opt.sub}</div>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {dialog.printer.head_clean_count_24h >= 2 && (
                <div className="flex items-start gap-2 rounded-lg border border-amber-500/35 bg-amber-500/10 p-3 text-xs text-amber-200">
                  <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5 text-amber-400" />
                  <p>
                    This printer has already run{" "}
                    <strong>{dialog.printer.head_clean_count_24h}</strong> head clean cycles in the
                    last 24 hours. Print a Nozzle Check first before cleaning again to avoid wasting
                    ink or filling the maintenance box.
                  </p>
                </div>
              )}

              <div className="flex items-start gap-2 rounded-lg border border-slate-800 bg-slate-950/60 p-3 text-xs text-slate-300">
                <ShieldAlert className="h-4 w-4 shrink-0 mt-0.5 text-cyan-400" />
                <p>
                  Cooldown protection will lock head cleaning on this printer for{" "}
                  <strong className="font-mono text-slate-100">
                    {formatDurationMMSS(headCleanCooldownSeconds)}
                  </strong>{" "}
                  after dispatch.
                </p>
              </div>
            </>
          )}

          {dialog.type === "reboot" && (
            <>
              <div className="space-y-2">
                <label className="text-xs font-medium text-slate-300">
                  SNMP Reset Mode (RFC 3805)
                </label>
                <div className="grid grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => setResetType("cold")}
                    className={`rounded-lg border px-3 py-2 text-left transition-colors ${
                      resetType === "cold"
                        ? "border-amber-500 bg-amber-500/15 text-amber-100"
                        : "border-slate-800 bg-slate-950/60 text-slate-300 hover:border-slate-700"
                    }`}
                  >
                    <div className="text-xs font-semibold">Cold Power-Cycle</div>
                    <div className="text-[10px] text-slate-400">powerCycleReset (4)</div>
                  </button>
                  <button
                    type="button"
                    onClick={() => setResetType("warm")}
                    className={`rounded-lg border px-3 py-2 text-left transition-colors ${
                      resetType === "warm"
                        ? "border-amber-500 bg-amber-500/15 text-amber-100"
                        : "border-slate-800 bg-slate-950/60 text-slate-300 hover:border-slate-700"
                    }`}
                  >
                    <div className="text-xs font-semibold">Warm Reset</div>
                    <div className="text-[10px] text-slate-400">resetToNVRAM (5)</div>
                  </button>
                </div>
              </div>

              <div className="space-y-1.5">
                <label className="text-xs font-medium text-slate-300">
                  SNMP Write Community
                </label>
                <input
                  type="text"
                  value={community}
                  onChange={(e) => setCommunity(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-amber-500 focus:outline-none"
                />
              </div>

              <p className="text-xs text-slate-400">
                Any active print jobs will be interrupted. Reboot cooldown (
                <span className="font-mono">{formatDurationMMSS(rebootCooldownSeconds)}</span>) will
                engage immediately after success.
              </p>
            </>
          )}

          {dialog.type === "delete" && (
            <p className="text-sm text-slate-300">
              Remove <strong>{dialog.printer.name}</strong> ({dialog.printer.ip}) from the dashboard?
              It can be re-added anytime via discovery or manual entry.
            </p>
          )}
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-slate-800 px-5 py-3.5">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            Cancel
          </button>

          {dialog.type === "head_clean" && (
            <button
              type="button"
              onClick={() => {
                onConfirmHeadClean(dialog.printer.ip, cleanMode, cleanStrength);
                onClose();
              }}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500"
            >
              Start Head Clean
            </button>
          )}

          {dialog.type === "reboot" && (
            <button
              type="button"
              onClick={() => {
                onConfirmReboot(dialog.printer.ip, community.trim() || "private", resetType);
                onClose();
              }}
              className="rounded-lg bg-amber-600 px-4 py-2 text-xs font-semibold text-white hover:bg-amber-500"
            >
              Confirm Reboot
            </button>
          )}

          {dialog.type === "delete" && (
            <button
              type="button"
              onClick={() => {
                onConfirmDelete(dialog.printer.ip);
                onClose();
              }}
              className="rounded-lg bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-500"
            >
              Remove Printer
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

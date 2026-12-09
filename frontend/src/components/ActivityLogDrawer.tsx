import { CheckCircle2, History, ShieldAlert, Trash2, X, XCircle } from "lucide-react";
import type { ActivityLogEntry } from "../types/printer";
import { formatRelativeTime } from "../utils/format";

interface ActivityLogDrawerProps {
  open: boolean;
  logs: ActivityLogEntry[];
  nowMs: number;
  onClose: () => void;
  onClear: () => void;
}

export function ActivityLogDrawer({
  open,
  logs,
  nowMs,
  onClose,
  onClear,
}: ActivityLogDrawerProps) {
  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex justify-end bg-black/60 backdrop-blur-sm">
      <div className="flex h-full w-full max-w-md flex-col border-l border-slate-800 bg-slate-950 shadow-2xl">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2">
            <History className="h-4 w-4 text-cyan-400" />
            <h3 className="text-sm font-semibold text-slate-100">Maintenance Activity Log</h3>
          </div>
          <div className="flex items-center gap-1.5">
            {logs.length > 0 && (
              <button
                type="button"
                onClick={onClear}
                className="inline-flex items-center gap-1 rounded-md border border-slate-800 bg-slate-900 px-2 py-1 text-[11px] text-slate-400 hover:text-rose-300 hover:border-rose-500/40"
              >
                <Trash2 className="h-3 w-3" />
                Clear
              </button>
            )}
            <button
              type="button"
              onClick={onClose}
              className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        <div className="flex-1 overflow-y-auto p-4 space-y-2.5">
          {logs.length === 0 ? (
            <div className="py-12 text-center text-xs text-slate-500">
              No maintenance or discovery events recorded yet.
            </div>
          ) : (
            logs.map((entry) => {
              const Icon =
                entry.status === "success"
                  ? CheckCircle2
                  : entry.status === "cooldown"
                  ? ShieldAlert
                  : XCircle;
              const tone =
                entry.status === "success"
                  ? "text-emerald-400"
                  : entry.status === "cooldown"
                  ? "text-amber-400"
                  : "text-rose-400";

              return (
                <div
                  key={entry.id}
                  className="rounded-lg border border-slate-800/90 bg-slate-900/70 p-3 space-y-1.5"
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <Icon className={`h-3.5 w-3.5 shrink-0 ${tone}`} />
                      <span className="truncate text-xs font-semibold uppercase tracking-wide text-slate-200">
                        {entry.action.replace(/_/g, " ")}
                      </span>
                    </div>
                    <span
                      className="shrink-0 text-[11px] text-slate-500"
                      title={new Date(entry.timestamp).toLocaleString()}
                    >
                      {formatRelativeTime(entry.timestamp, nowMs)}
                    </span>
                  </div>

                  {(entry.printer_name || entry.printer_ip) && (
                    <div className="font-mono text-[11px] text-cyan-300/90">
                      {entry.printer_name ? `${entry.printer_name} ` : ""}
                      {entry.printer_ip ? `(${entry.printer_ip})` : ""}
                    </div>
                  )}

                  <p className="text-xs text-slate-300 leading-relaxed">{entry.message}</p>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}

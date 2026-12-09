import { AlertTriangle, CheckCircle2, FileText, ShieldAlert } from "lucide-react";
import type { Printer } from "../types/printer";
import { liveRemainingSeconds } from "../utils/format";

interface StatsBarProps {
  printers: Printer[];
  syncedAtMs: number;
  nowMs: number;
}

export function StatsBar({ printers, syncedAtMs, nowMs }: StatsBarProps) {
  const total = printers.length;
  const onlineCount = printers.filter((p) => p.online).length;
  const lowInkCount = printers.filter((p) => p.has_low_ink).length;
  const cooldownCount = printers.filter(
    (p) =>
      liveRemainingSeconds(p.cooldowns.head_clean, syncedAtMs, nowMs) > 0 ||
      liveRemainingSeconds(p.cooldowns.nozzle_check, syncedAtMs, nowMs) > 0 ||
      liveRemainingSeconds(p.cooldowns.reboot, syncedAtMs, nowMs) > 0
  ).length;
  const totalPages = printers.reduce((sum, p) => sum + (p.page_count ?? 0), 0);

  const cards = [
    {
      label: "Online Printers",
      value: `${onlineCount} / ${total}`,
      icon: CheckCircle2,
      tone: "text-emerald-400 bg-emerald-500/10 border-emerald-500/20",
    },
    {
      label: "Low Ink Alerts",
      value: String(lowInkCount),
      icon: AlertTriangle,
      tone:
        lowInkCount > 0
          ? "text-amber-300 bg-amber-500/10 border-amber-500/25"
          : "text-slate-400 bg-slate-800/60 border-slate-700/50",
    },
    {
      label: "Active Cooldowns",
      value: String(cooldownCount),
      icon: ShieldAlert,
      tone:
        cooldownCount > 0
          ? "text-indigo-300 bg-indigo-500/10 border-indigo-500/25"
          : "text-slate-400 bg-slate-800/60 border-slate-700/50",
    },
    {
      label: "Fleet Lifetime Pages",
      value: totalPages > 0 ? totalPages.toLocaleString() : "—",
      icon: FileText,
      tone: "text-cyan-300 bg-cyan-500/10 border-cyan-500/20",
    },
  ];

  return (
    <section className="grid grid-cols-2 gap-3 lg:grid-cols-4">
      {cards.map((card) => {
        const Icon = card.icon;
        return (
          <div
            key={card.label}
            className="flex items-center justify-between rounded-xl border border-slate-800/90 bg-slate-900/70 px-4 py-3"
          >
            <div>
              <p className="text-[11px] font-medium uppercase tracking-wider text-slate-400">
                {card.label}
              </p>
              <p className="mt-1 font-mono text-xl font-bold tabular-nums text-slate-100">
                {card.value}
              </p>
            </div>
            <div className={`rounded-lg border p-2 ${card.tone}`}>
              <Icon className="h-4 w-4" />
            </div>
          </div>
        );
      })}
    </section>
  );
}

import { ShieldAlert, Timer } from "lucide-react";
import type { CooldownStatus } from "../types/printer";
import { formatDurationMMSS, liveRemainingSeconds } from "../utils/format";

interface CooldownTimerProps {
  cooldowns: {
    head_clean: CooldownStatus;
    nozzle_check: CooldownStatus;
    reboot: CooldownStatus;
  };
  syncedAtMs: number;
  nowMs: number;
}

const LABELS: Record<CooldownStatus["action"], string> = {
  head_clean: "Head Clean Cooldown",
  nozzle_check: "Nozzle Check Cooldown",
  reboot: "Reboot Cooldown",
};

export function CooldownTimer({ cooldowns, syncedAtMs, nowMs }: CooldownTimerProps) {
  const activeItems = (
    [cooldowns.head_clean, cooldowns.nozzle_check, cooldowns.reboot] as CooldownStatus[]
  )
    .map((cd) => ({
      cd,
      remaining: liveRemainingSeconds(cd, syncedAtMs, nowMs),
    }))
    .filter((item) => item.remaining > 0);

  if (activeItems.length === 0) {
    return null;
  }

  return (
    <div className="rounded-lg border border-amber-500/30 bg-amber-500/[0.07] px-3 py-2 space-y-2">
      <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wider text-amber-300">
        <ShieldAlert className="h-3.5 w-3.5 shrink-0" />
        Cooldown Protection Active
      </div>
      <div className="space-y-1.5">
        {activeItems.map(({ cd, remaining }) => {
          const pct = cd.total_seconds > 0 ? Math.min(100, (remaining / cd.total_seconds) * 100) : 0;
          return (
            <div key={cd.action} className="space-y-1">
              <div className="flex items-center justify-between text-xs">
                <span className="text-amber-100/90 flex items-center gap-1">
                  <Timer className="h-3 w-3 text-amber-400" />
                  {LABELS[cd.action]}
                </span>
                <span className="font-mono tabular-nums font-semibold text-amber-300">
                  {formatDurationMMSS(remaining)}
                </span>
              </div>
              <div className="h-1 w-full overflow-hidden rounded-full bg-amber-950/70">
                <div
                  className="h-full rounded-full bg-amber-400 transition-all duration-700"
                  style={{ width: `${pct}%` }}
                />
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}

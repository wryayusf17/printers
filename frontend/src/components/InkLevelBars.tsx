import { AlertTriangle, Droplets, Wrench } from "lucide-react";
import type { InkSupply } from "../types/printer";

interface InkLevelBarsProps {
  supplies: InkSupply[];
  online: boolean;
}

function SupplyRow({ supply }: { supply: InkSupply }) {
  const isKnownPercent = supply.level !== null;
  const pct = supply.level ?? 0;
  const isCritical = supply.status === "critical";
  const isLow = supply.status === "low";
  const isBlack = supply.color_key === "black";

  // Visually distinguish black ink against dark bar track with a metallic slate-obsidian sheen
  const barStyle = isKnownPercent
    ? {
        width: `${Math.max(pct, pct > 0 ? 4 : 0)}%`,
        background: isBlack
          ? "linear-gradient(90deg, #475569 0%, #94a3b8 100%)"
          : supply.color_hex,
      }
    : undefined;

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between gap-2 text-xs">
        <div className="flex items-center gap-2 min-w-0">
          <span
            className="h-2.5 w-2.5 shrink-0 rounded-full ring-1 ring-white/25"
            style={{
              backgroundColor: isBlack ? "#64748b" : supply.color_hex,
            }}
          />
          <span className="truncate text-slate-300 font-medium" title={supply.name}>
            {supply.name}
          </span>
          {supply.is_waste_receptacle && (
            <span className="inline-flex items-center gap-0.5 rounded bg-violet-500/15 px-1.5 py-0.5 text-[10px] font-medium text-violet-300 border border-violet-500/25">
              <Wrench className="h-2.5 w-2.5" />
              Box
            </span>
          )}
        </div>

        <div className="flex items-center gap-1.5 shrink-0 font-mono tabular-nums">
          {isCritical && (
            <span className="inline-flex items-center gap-0.5 rounded bg-rose-500/20 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-rose-300 border border-rose-500/30">
              <AlertTriangle className="h-2.5 w-2.5" />
              Crit
            </span>
          )}
          {isLow && !isCritical && (
            <span className="rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-amber-300 border border-amber-500/30">
              Low
            </span>
          )}

          {isKnownPercent ? (
            <span
              className={
                isCritical
                  ? "text-rose-300 font-semibold"
                  : isLow
                  ? "text-amber-300 font-semibold"
                  : "text-slate-200"
              }
            >
              {pct}%
            </span>
          ) : supply.status === "ok_unknown_exact" ? (
            <span className="text-emerald-400 text-[11px]">OK</span>
          ) : supply.status === "unrestricted" ? (
            <span className="text-slate-400 text-[11px]">Tank</span>
          ) : (
            <span className="text-slate-500 text-[11px]">N/A</span>
          )}
        </div>
      </div>

      <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800/90 ring-1 ring-inset ring-slate-700/60">
        {isKnownPercent ? (
          <div
            className="h-full rounded-full transition-all duration-500 ease-out"
            style={barStyle}
          />
        ) : supply.status === "ok_unknown_exact" || supply.status === "unrestricted" ? (
          <div className="h-full w-3/4 rounded-full ink-stripe-ok" />
        ) : (
          <div className="h-full w-full ink-stripe-unknown" />
        )}
      </div>
    </div>
  );
}

export function InkLevelBars({ supplies, online }: InkLevelBarsProps) {
  if (!supplies.length) {
    return (
      <div className="rounded-lg border border-dashed border-slate-800 bg-slate-950/50 px-3 py-4 text-center">
        <Droplets className="mx-auto mb-1.5 h-4 w-4 text-slate-600" />
        <p className="text-xs text-slate-400">
          {online
            ? "No SNMP supply data returned"
            : "Printer offline — ink levels unavailable"}
        </p>
        {online && (
          <p className="mt-0.5 text-[11px] text-slate-500">
            Verify SNMPv1/v2c read community in Web Config
          </p>
        )}
      </div>
    );
  }

  const inks = supplies.filter((s) => !s.is_waste_receptacle);
  const maintenance = supplies.filter((s) => s.is_waste_receptacle);

  return (
    <div className="space-y-2.5">
      <div className="flex items-center justify-between">
        <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
          Live Ink Levels (SNMP)
        </span>
        <span className="text-[11px] text-slate-500">
          {inks.length} {inks.length === 1 ? "supply" : "supplies"}
        </span>
      </div>

      <div className="space-y-2">
        {inks.map((supply) => (
          <SupplyRow key={`${supply.index}-${supply.name}`} supply={supply} />
        ))}
      </div>

      {maintenance.length > 0 && (
        <div className="pt-2 border-t border-slate-800/80 space-y-2">
          {maintenance.map((supply) => (
            <SupplyRow key={`${supply.index}-${supply.name}`} supply={supply} />
          ))}
        </div>
      )}
    </div>
  );
}

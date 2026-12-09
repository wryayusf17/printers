import { FormEvent } from "react";
import { Loader2, Network, Radar, Search, X } from "lucide-react";
import type { FilterMode, PrinterVendor, SortMode } from "../types/printer";

interface DiscoveryBarProps {
  subnet: string;
  onSubnetChange: (value: string) => void;
  isDiscovering: boolean;
  onScanMdns: () => void;
  onScanSubnet: () => void;
  search: string;
  onSearchChange: (value: string) => void;
  filter: FilterMode;
  onFilterChange: (mode: FilterMode) => void;
  vendorFilter: "all" | PrinterVendor;
  onVendorFilterChange: (vendor: "all" | PrinterVendor) => void;
  vendorCounts: Record<string, number>;
  sort: SortMode;
  onSortChange: (mode: SortMode) => void;
  counts: Record<FilterMode, number>;
}

const FILTERS: { id: FilterMode; label: string }[] = [
  { id: "all", label: "All" },
  { id: "online", label: "Online" },
  { id: "low_ink", label: "Low Ink" },
  { id: "cooldown", label: "Cooldown" },
  { id: "offline", label: "Offline" },
];

export function DiscoveryBar({
  subnet,
  onSubnetChange,
  isDiscovering,
  onScanMdns,
  onScanSubnet,
  search,
  onSearchChange,
  filter,
  onFilterChange,
  vendorFilter,
  onVendorFilterChange,
  vendorCounts,
  sort,
  onSortChange,
  counts,
}: DiscoveryBarProps) {
  const handleSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (subnet.trim()) {
      onScanSubnet();
    } else {
      onScanMdns();
    }
  };

  return (
    <section className="rounded-xl border border-slate-800/90 bg-slate-900/75 p-3.5 space-y-3">
      {/* Top Row: mDNS & Subnet Discovery */}
      <form
        onSubmit={handleSubmit}
        className="flex flex-col gap-2.5 lg:flex-row lg:items-center lg:justify-between"
      >
        <div className="flex flex-wrap items-center gap-2 flex-1">
          <button
            type="button"
            disabled={isDiscovering}
            onClick={onScanMdns}
            className="inline-flex items-center gap-2 rounded-lg bg-blue-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-blue-500 disabled:opacity-50 transition-colors"
          >
            {isDiscovering ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <Radar className="h-3.5 w-3.5" />
            )}
            <span>Auto-Discover All</span>
          </button>

          <div className="flex flex-1 min-w-[240px] max-w-md items-center gap-1.5">
            <div className="relative flex-1">
              <Network className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
              <input
                type="text"
                value={subnet}
                onChange={(e) => onSubnetChange(e.target.value)}
                placeholder="Subnets (e.g. 10.2.10.0/24, 10.2.100.0/24)"
                className="w-full rounded-lg border border-slate-700/80 bg-slate-950/90 pl-8 pr-3 py-2 font-mono text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none focus:ring-1 focus:ring-cyan-500/40"
              />
            </div>
            <button
              type="submit"
              disabled={isDiscovering || !subnet.trim()}
              className="shrink-0 rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-40 transition-colors"
            >
              Scan Subnet
            </button>
          </div>
        </div>

        {/* Search Input */}
        <div className="relative w-full lg:w-64">
          <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
          <input
            type="text"
            value={search}
            onChange={(e) => onSearchChange(e.target.value)}
            placeholder="Filter name, IP, model..."
            className="w-full rounded-lg border border-slate-700/80 bg-slate-950/90 pl-8 pr-7 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none focus:ring-1 focus:ring-cyan-500/40"
          />
          {search && (
            <button
              type="button"
              onClick={() => onSearchChange("")}
              className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-500 hover:text-slate-200"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
      </form>

      {/* Bottom Row: Filter Pills & Sort */}
      <div className="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-800/80">
        <div className="flex flex-wrap items-center gap-1.5">
          {FILTERS.map((f) => {
            const active = filter === f.id;
            return (
              <button
                key={f.id}
                type="button"
                onClick={() => onFilterChange(f.id)}
                className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-xs font-medium transition-colors ${
                  active
                    ? "bg-cyan-500/20 text-cyan-200 border border-cyan-500/40"
                    : "bg-slate-950/60 text-slate-400 border border-slate-800 hover:text-slate-200"
                }`}
              >
                <span>{f.label}</span>
                <span className="font-mono text-[10px] opacity-75">{counts[f.id]}</span>
              </button>
            );
          })}
        </div>

        <div className="flex flex-wrap items-center gap-3 text-xs text-slate-400">
          <div className="flex items-center gap-1.5">
            <span>Brand</span>
            <select
              value={vendorFilter}
              onChange={(e) => onVendorFilterChange(e.target.value as "all" | PrinterVendor)}
              className="rounded-lg border border-slate-700/80 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 focus:border-cyan-500 focus:outline-none"
            >
              <option value="all">All Brands ({counts.all})</option>
              {Object.entries(vendorCounts)
                .sort((a, b) => b[1] - a[1])
                .map(([vendor, count]) => (
                  <option key={vendor} value={vendor}>
                    {vendor.charAt(0).toUpperCase() + vendor.slice(1)} ({count})
                  </option>
                ))}
            </select>
          </div>

          <div className="flex items-center gap-1.5">
            <span>Sort</span>
            <select
              value={sort}
              onChange={(e) => onSortChange(e.target.value as SortMode)}
              className="rounded-lg border border-slate-700/80 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 focus:border-cyan-500 focus:outline-none"
            >
              <option value="name">Name</option>
              <option value="lowest_ink">Lowest Ink First</option>
              <option value="ip">IP Address</option>
              <option value="pages">Lifetime Pages</option>
            </select>
          </div>
        </div>
      </div>
    </section>
  );
}

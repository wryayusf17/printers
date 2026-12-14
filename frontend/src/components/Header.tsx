import {
  CalendarClock,
  Clock,
  FileUp,
  History,
  LogOut,
  Plus,
  Printer,
  RefreshCw,
  Settings,
} from "lucide-react";

export type AppScreen = "fleet" | "print_schedules";

interface HeaderProps {
  activeScreen: AppScreen;
  activePrintSchedulesCount: number;
  isRefreshingAll: boolean;
  autoRefreshSeconds: number;
  logCount: number;
  authEnabled: boolean;
  hasPrinters: boolean;
  scheduleActive: boolean;
  onSelectScreen: (screen: AppScreen) => void;
  onRefreshAll: () => void;
  onOpenSchedule: () => void;
  onOpenPrint: () => void;
  onOpenAdd: () => void;
  onOpenLogs: () => void;
  onOpenSettings: () => void;
  onLogout: () => void;
}

export function Header({
  activeScreen,
  activePrintSchedulesCount,
  isRefreshingAll,
  autoRefreshSeconds,
  logCount,
  authEnabled,
  hasPrinters,
  scheduleActive,
  onSelectScreen,
  onRefreshAll,
  onOpenSchedule,
  onOpenPrint,
  onOpenAdd,
  onOpenLogs,
  onOpenSettings,
  onLogout,
}: HeaderProps) {
  return (
    <header className="sticky top-0 z-30 border-b border-slate-800/90 bg-[#090d14]/90 backdrop-blur-md">
      <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-3 px-4 py-3.5 sm:px-6">
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-gradient-to-br from-cyan-500/20 to-indigo-600/30 border border-cyan-500/30 text-cyan-300 shadow-inner">
            <Printer className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-base font-bold tracking-tight text-slate-100 sm:text-lg">
              Printer Fleet Manager
            </h1>
            <p className="text-[11px] text-slate-400">
              Epson &middot; Brother &middot; Canon &middot; Xerox &mdash; Print PDFs, Live SNMP Ink &amp; Maintenance
            </p>
          </div>
        </div>

        {/* Screen Navigation Tabs */}
        <nav
          aria-label="Primary screens"
          className="inline-flex items-center rounded-xl border border-slate-800 bg-slate-950/90 p-1 gap-1"
        >
          <button
            type="button"
            onClick={() => onSelectScreen("fleet")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
              activeScreen === "fleet"
                ? "bg-slate-800 text-white shadow-sm"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <Printer className="h-3.5 w-3.5 text-cyan-400" />
            <span>Fleet</span>
          </button>
          <button
            type="button"
            onClick={() => onSelectScreen("print_schedules")}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition-colors ${
              activeScreen === "print_schedules"
                ? "bg-cyan-600 text-white shadow-sm"
                : "text-slate-400 hover:text-slate-200"
            }`}
          >
            <CalendarClock className="h-3.5 w-3.5" />
            <span>Print Schedules</span>
            {activePrintSchedulesCount > 0 && (
              <span
                className={`rounded-full px-1.5 py-0.2 font-mono text-[10px] ${
                  activeScreen === "print_schedules"
                    ? "bg-white/20 text-white"
                    : "bg-emerald-500/20 text-emerald-300 border border-emerald-500/30"
                }`}
              >
                {activePrintSchedulesCount}
              </span>
            )}
          </button>
        </nav>

        <div className="flex items-center gap-2">
          {autoRefreshSeconds > 0 && (
            <span className="hidden md:inline-flex items-center gap-1.5 rounded-full border border-slate-800 bg-slate-900/80 px-2.5 py-1 text-[11px] text-slate-400">
              <span className="h-1.5 w-1.5 rounded-full bg-emerald-400" />
              Auto-poll {autoRefreshSeconds}s
            </span>
          )}

          <button
            type="button"
            onClick={onRefreshAll}
            disabled={isRefreshingAll}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700/80 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-50 transition-colors"
            title="Re-poll SNMP status and ink levels for all printers"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${isRefreshingAll ? "animate-spin text-cyan-400" : ""}`} />
            <span className="hidden sm:inline">Refresh All</span>
          </button>

          <button
            type="button"
            onClick={onOpenSchedule}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700/80 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800 transition-colors"
            title="Manage scheduled head cleaning times, days & printers"
          >
            <span className="relative flex items-center">
              <Clock className="h-3.5 w-3.5 text-cyan-400" />
              {scheduleActive && (
                <span className="absolute -right-0.5 -top-0.5 h-1.5 w-1.5 rounded-full bg-emerald-400" />
              )}
            </span>
            <span className="hidden sm:inline">Schedule</span>
          </button>

          <button
            type="button"
            onClick={onOpenPrint}
            disabled={!hasPrinters}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:bg-slate-800 disabled:text-slate-500 disabled:cursor-not-allowed transition-colors"
            title="Upload a PDF, image, document, or note and print to one or more printers"
          >
            <FileUp className="h-3.5 w-3.5" />
            <span>Print File</span>
          </button>

          <button
            type="button"
            onClick={onOpenAdd}
            className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-cyan-500 transition-colors"
          >
            <Plus className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Add Printer</span>
          </button>

          <button
            type="button"
            onClick={onOpenLogs}
            className="relative inline-flex items-center gap-1.5 rounded-lg border border-slate-700/80 bg-slate-900 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800 transition-colors"
            title="View maintenance activity log"
          >
            <History className="h-3.5 w-3.5" />
            <span className="hidden sm:inline">Logs</span>
            {logCount > 0 && (
              <span className="rounded-full bg-slate-800 px-1.5 py-0.2 text-[10px] font-mono text-slate-300 border border-slate-700">
                {logCount > 99 ? "99+" : logCount}
              </span>
            )}
          </button>

          <button
            type="button"
            onClick={onOpenSettings}
            className="rounded-lg border border-slate-700/80 bg-slate-900 p-1.5 text-slate-300 hover:bg-slate-800 hover:text-white transition-colors"
            title="Cooldown & SNMP settings"
          >
            <Settings className="h-4 w-4" />
          </button>

          {authEnabled && (
            <button
              type="button"
              onClick={onLogout}
              className="rounded-lg border border-slate-700/80 bg-slate-900 p-1.5 text-slate-300 hover:bg-rose-500/15 hover:text-rose-300 transition-colors"
              title="Sign out"
            >
              <LogOut className="h-4 w-4" />
            </button>
          )}
        </div>
      </div>
    </header>
  );
}

import { useCallback, useEffect, useMemo, useState } from "react";
import {
  AlertCircle,
  CheckCircle2,
  FlaskConical,
  Plus,
  Printer as PrinterIcon,
  Radar,
  ShieldAlert,
  X,
} from "lucide-react";
import { ApiError, api } from "./api/client";
import { ActivityLogDrawer } from "./components/ActivityLogDrawer";
import { AddPrinterModal } from "./components/AddPrinterModal";
import { AutomationBanner } from "./components/AutomationBanner";
import { ConfirmModal, type ConfirmDialogState } from "./components/ConfirmModal";
import { DiscoveryBar } from "./components/DiscoveryBar";
import { Header, type AppScreen } from "./components/Header";
import { LoginScreen } from "./components/LoginScreen";
import { PrintModal } from "./components/PrintModal";
import { PrintSchedulesScreen } from "./components/PrintSchedulesScreen";
import { PrinterCard } from "./components/PrinterCard";
import { ScheduleModal } from "./components/ScheduleModal";
import { SettingsModal } from "./components/SettingsModal";
import { StatsBar } from "./components/StatsBar";
import type {
  ActivityLogEntry,
  DailyHeadCleanSchedule,
  DailyHeadCleanStatus,
  FilterMode,
  HeadCleanMode,
  HeadCleanStrength,
  Printer,
  PrinterCreatePayload,
  PrinterUpdatePayload,
  PrinterVendor,
  PrintJobResponse,
  RebootMode,
  RuntimeSettings,
  ScheduledPrintJob,
  SortMode,
} from "./types/printer";
import { liveRemainingSeconds } from "./utils/format";

interface Toast {
  id: number;
  kind: "success" | "error" | "cooldown";
  message: string;
}

const DEFAULT_SETTINGS: RuntimeSettings = {
  head_clean_cooldown_seconds: 600,
  nozzle_check_cooldown_seconds: 60,
  reboot_cooldown_seconds: 120,
  low_ink_threshold: 20,
  snmp_read_community: "public",
  snmp_write_community: "private",
  auto_refresh_seconds: 60,
  saved_subnets: [],
  auth_enabled: false,
};

function compareIp(a: string, b: string): number {
  const pa = a.split(".").map(Number);
  const pb = b.split(".").map(Number);
  for (let i = 0; i < 4; i++) {
    if ((pa[i] ?? 0) !== (pb[i] ?? 0)) return (pa[i] ?? 0) - (pb[i] ?? 0);
  }
  return 0;
}

export default function App() {
  const [authChecked, setAuthChecked] = useState(false);
  const [authenticated, setAuthenticated] = useState(true);
  const [authEnabled, setAuthEnabled] = useState(false);

  const [printers, setPrinters] = useState<Printer[]>([]);
  const [syncedAtMs, setSyncedAtMs] = useState<number>(() => Date.now());
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  const [logs, setLogs] = useState<ActivityLogEntry[]>([]);
  const [settings, setSettings] = useState<RuntimeSettings>(DEFAULT_SETTINGS);
  const [automation, setAutomation] = useState<DailyHeadCleanStatus | null>(null);
  const [scheduledPrintJobs, setScheduledPrintJobs] = useState<ScheduledPrintJob[]>([]);
  const [activeScreen, setActiveScreen] = useState<AppScreen>(() =>
    window.location.pathname.startsWith("/print-schedules") ? "print_schedules" : "fleet"
  );

  const [subnet, setSubnet] = useState("");
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<FilterMode>("all");
  const [vendorFilter, setVendorFilter] = useState<"all" | PrinterVendor>("all");
  const [sort, setSort] = useState<SortMode>("name");

  const [loading, setLoading] = useState(true);
  const [isDiscovering, setIsDiscovering] = useState(false);
  const [isRefreshingAll, setIsRefreshingAll] = useState(false);
  const [busyIps, setBusyIps] = useState<Record<string, boolean>>({});

  const [confirmDialog, setConfirmDialog] = useState<ConfirmDialogState>(null);
  const [addModalOpen, setAddModalOpen] = useState(false);
  const [editingPrinter, setEditingPrinter] = useState<Printer | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [scheduleOpen, setScheduleOpen] = useState(false);
  const [logsOpen, setLogsOpen] = useState(false);
  const [printModalOpen, setPrintModalOpen] = useState(false);
  const [printTargetPrinter, setPrintTargetPrinter] = useState<Printer | null>(null);

  const [toasts, setToasts] = useState<Toast[]>([]);

  const pushToast = useCallback((message: string, kind: Toast["kind"] = "success") => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [{ id, kind, message }, ...prev].slice(0, 4));
    const ttlMs = kind === "error" ? 11000 : 6000;
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, ttlMs);
  }, []);

  const handleApiError = useCallback(
    (err: unknown, fallback: string) => {
      if (err instanceof ApiError && err.status === 401) {
        setAuthenticated(false);
        return;
      }
      pushToast(err instanceof Error ? err.message : fallback, "error");
    },
    [pushToast]
  );

  const syncPrinters = useCallback((list: Printer[]) => {
    setPrinters(list);
    setSyncedAtMs(Date.now());
  }, []);

  const loadInitialData = useCallback(async () => {
    setLoading(true);
    try {
      const [printerList, logList, runtimeSettings, dailyClean, printJobsList] = await Promise.all([
        api.listPrinters(),
        api.getLogs(80),
        api.getSettings(),
        api.getDailyCleanAutomation(),
        api.listScheduledPrintJobs(),
      ]);
      syncPrinters(printerList);
      setLogs(logList);
      setSettings(runtimeSettings);
      setAutomation(dailyClean);
      setScheduledPrintJobs(printJobsList);
      setAuthEnabled(runtimeSettings.auth_enabled);
    } catch (err) {
      handleApiError(err, "Failed to load printers from backend");
    } finally {
      setLoading(false);
    }
  }, [handleApiError, syncPrinters]);

  const navigateScreen = useCallback((screen: AppScreen) => {
    setActiveScreen(screen);
    const targetPath = screen === "print_schedules" ? "/print-schedules" : "/";
    if (window.location.pathname !== targetPath) {
      window.history.pushState({}, "", targetPath);
    }
  }, []);

  useEffect(() => {
    const onPopState = () => {
      setActiveScreen(
        window.location.pathname.startsWith("/print-schedules") ? "print_schedules" : "fleet"
      );
    };
    window.addEventListener("popstate", onPopState);
    return () => window.removeEventListener("popstate", onPopState);
  }, []);

  const refreshLogs = useCallback(async () => {
    try {
      setLogs(await api.getLogs(80));
    } catch {
      // Ignore background log refresh errors
    }
  }, []);

  // Auth status check on boot
  useEffect(() => {
    api
      .getAuthStatus()
      .then((res) => {
        setAuthEnabled(res.auth_enabled);
        setAuthenticated(res.authenticated);
        setAuthChecked(true);
      })
      .catch(() => {
        setAuthChecked(true);
      });
  }, []);

  useEffect(() => {
    if (authChecked && authenticated) {
      void loadInitialData();
    }
  }, [authChecked, authenticated, loadInitialData]);

  // 1-second global tick for smooth live cooldown countdowns
  useEffect(() => {
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  // Optional auto-refresh polling for live SNMP ink levels
  useEffect(() => {
    if (!authenticated || settings.auto_refresh_seconds <= 0 || printers.length === 0) {
      return;
    }
    const timer = window.setInterval(async () => {
      try {
        const refreshed = await api.refreshAllPrinters();
        syncPrinters(refreshed);
      } catch {
        // Silent background refresh
      }
    }, settings.auto_refresh_seconds * 1000);
    return () => window.clearInterval(timer);
  }, [authenticated, settings.auto_refresh_seconds, printers.length, syncPrinters]);

  const setIpBusy = (ip: string, busy: boolean) => {
    setBusyIps((prev) => ({ ...prev, [ip]: busy }));
  };

  const replacePrinter = useCallback((updated: Printer) => {
    setPrinters((prev) => {
      const idx = prev.findIndex((p) => p.ip === updated.ip);
      if (idx === -1) return [...prev, updated];
      const next = [...prev];
      next[idx] = updated;
      return next;
    });
    setSyncedAtMs(Date.now());
  }, []);

  // ------------------------------------------------------------------
  // Handlers
  // ------------------------------------------------------------------

  const handleLogin = async (password: string) => {
    await api.login(password);
    setAuthenticated(true);
  };

  const handleLogout = () => {
    api.logout();
    setAuthenticated(false);
  };

  const handleDiscover = async (targetSubnet?: string) => {
    setIsDiscovering(true);
    try {
      const list = await api.discover(targetSubnet);
      syncPrinters(list);
      await refreshLogs();
      pushToast(
        targetSubnet
          ? `Subnet scan (${targetSubnet}) complete. ${list.length} printer(s) tracked.`
          : `mDNS LAN discovery complete. ${list.length} printer(s) tracked.`,
        "success"
      );
    } catch (err) {
      handleApiError(err, "Printer discovery failed");
    } finally {
      setIsDiscovering(false);
    }
  };

  const handleRefreshAll = async () => {
    setIsRefreshingAll(true);
    try {
      const [refreshedList, dailyClean] = await Promise.all([
        api.refreshAllPrinters(),
        api.getDailyCleanAutomation(),
      ]);
      syncPrinters(refreshedList);
      setAutomation(dailyClean);
      pushToast(`Refreshed telemetry for ${refreshedList.length} printer(s).`, "success");
    } catch (err) {
      handleApiError(err, "Failed to refresh printers");
    } finally {
      setIsRefreshingAll(false);
    }
  };

  const handleRefreshOne = async (ip: string) => {
    setIpBusy(ip, true);
    try {
      const updated = await api.refreshPrinter(ip);
      replacePrinter(updated);
      pushToast(`Updated SNMP status & ink levels for ${updated.name}.`, "success");
    } catch (err) {
      handleApiError(err, `Failed to refresh ${ip}`);
    } finally {
      setIpBusy(ip, false);
    }
  };

  const handleHeadClean = async (
    ip: string,
    mode: HeadCleanMode,
    strength: HeadCleanStrength = "normal"
  ) => {
    setIpBusy(ip, true);
    try {
      const res = await api.headClean(ip, mode, strength);
      if (res.printer) replacePrinter(res.printer);
      await refreshLogs();
      pushToast(res.message, res.status);
    } catch (err) {
      handleApiError(err, "Failed to run head cleaning");
    } finally {
      setIpBusy(ip, false);
    }
  };

  const handleNozzleCheck = async (printer: Printer) => {
    setIpBusy(printer.ip, true);
    try {
      const res = await api.nozzleCheck(printer.ip);
      if (res.printer) replacePrinter(res.printer);
      await refreshLogs();
      pushToast(res.message, res.status);
    } catch (err) {
      handleApiError(err, "Failed to send nozzle check");
    } finally {
      setIpBusy(printer.ip, false);
    }
  };

  const handleReboot = async (ip: string, community: string, resetType: RebootMode) => {
    setIpBusy(ip, true);
    try {
      const res = await api.reboot(ip, { community, reset_type: resetType });
      if (res.printer) replacePrinter(res.printer);
      await refreshLogs();
      pushToast(res.message, res.status);
    } catch (err) {
      handleApiError(err, "Failed to send SNMP reboot");
    } finally {
      setIpBusy(ip, false);
    }
  };

  const handleAddPrinter = async (payload: PrinterCreatePayload) => {
    const added = await api.addPrinter(payload);
    replacePrinter(added);
    await refreshLogs();
    pushToast(`Added ${added.name} (${added.ip}).`, "success");
  };

  const handleUpdatePrinter = async (ip: string, payload: PrinterUpdatePayload) => {
    const updated = await api.updatePrinter(ip, payload);
    replacePrinter(updated);
    await refreshLogs();
    pushToast(`Saved changes for ${updated.name}.`, "success");
  };

  const handleDeletePrinter = async (ip: string) => {
    try {
      await api.deletePrinter(ip);
      setPrinters((prev) => prev.filter((p) => p.ip !== ip));
      await refreshLogs();
      pushToast(`Removed printer ${ip}.`, "success");
    } catch (err) {
      handleApiError(err, "Failed to remove printer");
    }
  };

  const handleSaveSettings = async (next: Omit<RuntimeSettings, "auth_enabled">) => {
    try {
      const saved = await api.updateSettings(next);
      setSettings(saved);
      const refreshedList = await api.listPrinters();
      syncPrinters(refreshedList);
      await refreshLogs();
      pushToast("Settings saved.", "success");
    } catch (err) {
      handleApiError(err, "Failed to save settings");
    }
  };

  const handleLoadDemo = async () => {
    try {
      const list = await api.loadDemoFleet();
      syncPrinters(list);
      await refreshLogs();
      pushToast("Loaded 3 simulated Epson printers.", "success");
    } catch (err) {
      handleApiError(err, "Failed to load demo fleet");
    }
  };

  const handleClearDemo = async () => {
    try {
      const list = await api.clearDemoFleet();
      syncPrinters(list);
      await refreshLogs();
      pushToast("Cleared simulated demo printers.", "success");
    } catch (err) {
      handleApiError(err, "Failed to clear demo printers");
    }
  };

  const handlePrintCompleted = useCallback(
    async (results: PrintJobResponse[]) => {
      for (const res of results) {
        if (res.printer) replacePrinter(res.printer);
      }
      await refreshLogs();
      const okCount = results.filter((r) => r.status === "success").length;
      const errCount = results.length - okCount;
      if (results.length === 1) {
        pushToast(results[0].message, results[0].status);
      } else if (errCount === 0) {
        pushToast(`Print job sent to ${okCount} printer(s).`, "success");
      } else if (okCount === 0) {
        pushToast(`Print job failed on ${errCount} printer(s).`, "error");
      } else {
        pushToast(`Printed on ${okCount} printer(s); ${errCount} failed.`, "error");
      }
    },
    [pushToast, refreshLogs, replacePrinter]
  );

  const handleToggleAutomation = async (enabled: boolean) => {
    try {
      const updated = await api.toggleDailyCleanAutomation(enabled);
      setAutomation(updated);
      await refreshLogs();
      pushToast(
        enabled
          ? `Daily ${updated.schedule.time} head clean automation turned ON (${updated.next_run_local ?? "scheduled"}).`
          : "Daily head clean automation turned OFF.",
        "success"
      );
    } catch (err) {
      handleApiError(err, "Failed to toggle daily head clean automation");
    }
  };

  const handleSaveAutomationSchedule = async (schedule: DailyHeadCleanSchedule) => {
    try {
      const updated = await api.updateDailyCleanAutomation(schedule);
      setAutomation(updated);
      await refreshLogs();
      const timesText = updated.schedule.times?.join(", ") || updated.schedule.time;
      pushToast(
        updated.schedule.enabled
          ? `Schedule saved (${timesText}) — next run: ${updated.next_run_local ?? "scheduled"}.`
          : `Schedule saved (${timesText}, currently OFF).`,
        "success"
      );
    } catch (err) {
      handleApiError(err, "Failed to save automation schedule");
      throw err;
    }
  };

  const handleRunAutomationNow = async () => {
    try {
      const updated = await api.runDailyCleanNow(false);
      setAutomation(updated);
      const refreshedList = await api.listPrinters();
      syncPrinters(refreshedList);
      await refreshLogs();
      pushToast(
        updated.last_run_summary || "Fleet head clean completed.",
        updated.last_run_status === "error" || updated.last_run_status === "partial"
          ? "error"
          : "success"
      );
    } catch (err) {
      handleApiError(err, "Failed to run fleet head clean");
    }
  };

  const handleClearLogs = async () => {
    try {
      await api.clearLogs();
      setLogs([]);
    } catch (err) {
      handleApiError(err, "Failed to clear logs");
    }
  };

  // ------------------------------------------------------------------
  // Filtering & Sorting
  // ------------------------------------------------------------------

  const hasActiveCooldown = useCallback(
    (p: Printer) =>
      liveRemainingSeconds(p.cooldowns.head_clean, syncedAtMs, nowMs) > 0 ||
      liveRemainingSeconds(p.cooldowns.nozzle_check, syncedAtMs, nowMs) > 0 ||
      liveRemainingSeconds(p.cooldowns.reboot, syncedAtMs, nowMs) > 0,
    [syncedAtMs, nowMs]
  );

  const filterCounts = useMemo<Record<FilterMode, number>>(() => {
    return {
      all: printers.length,
      online: printers.filter((p) => p.online).length,
      low_ink: printers.filter((p) => p.has_low_ink).length,
      cooldown: printers.filter((p) => hasActiveCooldown(p)).length,
      offline: printers.filter((p) => !p.online).length,
    };
  }, [printers, hasActiveCooldown]);

  const vendorCounts = useMemo<Record<string, number>>(() => {
    const map: Record<string, number> = {};
    for (const p of printers) {
      const v = p.vendor || "other";
      map[v] = (map[v] || 0) + 1;
    }
    return map;
  }, [printers]);

  const visiblePrinters = useMemo(() => {
    const q = search.trim().toLowerCase();
    const filtered = printers.filter((p) => {
      if (filter === "online" && !p.online) return false;
      if (filter === "low_ink" && !p.has_low_ink) return false;
      if (filter === "cooldown" && !hasActiveCooldown(p)) return false;
      if (filter === "offline" && p.online) return false;
      if (vendorFilter !== "all" && p.vendor !== vendorFilter) return false;
      if (q) {
        const hay = `${p.name} ${p.ip} ${p.model} ${p.vendor} ${p.serial_number ?? ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    return [...filtered].sort((a, b) => {
      if (sort === "ip") return compareIp(a.ip, b.ip);
      if (sort === "lowest_ink") {
        const la = a.lowest_ink_percent ?? 999;
        const lb = b.lowest_ink_percent ?? 999;
        return la - lb || a.name.localeCompare(b.name);
      }
      if (sort === "pages") {
        return (b.page_count ?? -1) - (a.page_count ?? -1);
      }
      return a.name.localeCompare(b.name);
    });
  }, [printers, filter, vendorFilter, search, sort, hasActiveCooldown]);

  const hasDemoPrinters = useMemo(() => printers.some((p) => p.is_demo), [printers]);

  if (!authChecked) {
    return (
      <div className="flex min-h-screen items-center justify-center text-sm text-slate-400">
        Connecting to Epson Fleet Manager...
      </div>
    );
  }

  if (!authenticated) {
    return <LoginScreen onLogin={handleLogin} />;
  }

  return (
    <div className="min-h-screen flex flex-col">
      <Header
        activeScreen={activeScreen}
        activePrintSchedulesCount={scheduledPrintJobs.filter((j) => j.enabled).length}
        isRefreshingAll={isRefreshingAll}
        autoRefreshSeconds={settings.auto_refresh_seconds}
        logCount={logs.length}
        authEnabled={authEnabled}
        hasPrinters={printers.length > 0}
        scheduleActive={Boolean(automation?.schedule.enabled)}
        onSelectScreen={navigateScreen}
        onRefreshAll={handleRefreshAll}
        onOpenSchedule={() => setScheduleOpen(true)}
        onOpenPrint={() => {
          setPrintTargetPrinter(null);
          setPrintModalOpen(true);
        }}
        onOpenAdd={() => {
          setEditingPrinter(null);
          setAddModalOpen(true);
        }}
        onOpenLogs={() => setLogsOpen(true)}
        onOpenSettings={() => setSettingsOpen(true)}
        onLogout={handleLogout}
      />

      <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-6 sm:px-6 space-y-5">
        {/* Toast Stack */}
        {toasts.length > 0 && (
          <div className="fixed top-20 right-5 z-50 flex flex-col gap-2 max-w-md w-[calc(100%-2.5rem)]">
            {toasts.map((toast) => {
              const style =
                toast.kind === "success"
                  ? "border-emerald-500/40 bg-emerald-950/95 text-emerald-100"
                  : toast.kind === "cooldown"
                  ? "border-amber-500/45 bg-amber-950/95 text-amber-100"
                  : "border-rose-500/45 bg-rose-950/95 text-rose-100";
              const Icon =
                toast.kind === "success"
                  ? CheckCircle2
                  : toast.kind === "cooldown"
                  ? ShieldAlert
                  : AlertCircle;

              return (
                <div
                  key={toast.id}
                  className={`flex items-start gap-2.5 rounded-xl border px-3.5 py-3 text-xs shadow-xl backdrop-blur-md ${style}`}
                >
                  <Icon className="h-4 w-4 shrink-0 mt-0.5" />
                  <p className="flex-1 leading-relaxed">{toast.message}</p>
                  <button
                    type="button"
                    onClick={() => setToasts((prev) => prev.filter((t) => t.id !== toast.id))}
                    className="opacity-70 hover:opacity-100"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              );
            })}
          </div>
        )}

        {activeScreen === "print_schedules" ? (
          <PrintSchedulesScreen
            jobs={scheduledPrintJobs}
            printers={printers}
            nowMs={nowMs}
            onJobsChange={setScheduledPrintJobs}
            onRefreshLogs={refreshLogs}
            onNotify={pushToast}
          />
        ) : (
          <>
            <StatsBar printers={printers} syncedAtMs={syncedAtMs} nowMs={nowMs} />

            <AutomationBanner
              automation={automation}
              printers={printers}
              nowMs={nowMs}
              onToggle={handleToggleAutomation}
              onSaveSchedule={handleSaveAutomationSchedule}
              onOpenManage={() => setScheduleOpen(true)}
              onRunNow={handleRunAutomationNow}
            />

            <DiscoveryBar
              subnet={subnet}
              onSubnetChange={setSubnet}
              isDiscovering={isDiscovering}
              onScanMdns={() => void handleDiscover()}
              onScanSubnet={() => void handleDiscover(subnet)}
              search={search}
              onSearchChange={setSearch}
              filter={filter}
              onFilterChange={setFilter}
              vendorFilter={vendorFilter}
              onVendorFilterChange={setVendorFilter}
              vendorCounts={vendorCounts}
              sort={sort}
              onSortChange={setSort}
              counts={filterCounts}
            />

            {/* Fleet Grid */}
            {loading ? (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
                {[1, 2, 3].map((n) => (
                  <div
                    key={n}
                    className="h-80 animate-pulse rounded-xl border border-slate-800 bg-slate-900/60"
                  />
                ))}
              </div>
            ) : visiblePrinters.length === 0 ? (
              <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/45 px-6 py-14 text-center space-y-4">
                <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-xl bg-slate-800/80 text-slate-400">
                  <PrinterIcon className="h-6 w-6" />
                </div>
                {printers.length === 0 ? (
                  <>
                    <div className="space-y-1">
                      <h2 className="text-base font-semibold text-slate-100">
                        No Epson printers discovered yet
                      </h2>
                      <p className="mx-auto max-w-md text-xs text-slate-400 leading-relaxed">
                        Run mDNS auto-discovery on your local LAN, scan a remote VLAN subnet (Port
                        9100 + SNMP), add an IP manually, or load a simulated demo fleet to test
                        live ink bars and cooldown protection safely.
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center justify-center gap-2.5 pt-1">
                      <button
                        type="button"
                        onClick={() => void handleDiscover()}
                        disabled={isDiscovering}
                        className="inline-flex items-center gap-1.5 rounded-lg bg-blue-600 px-4 py-2 text-xs font-semibold text-white hover:bg-blue-500"
                      >
                        <Radar className="h-3.5 w-3.5" />
                        Auto-Discover LAN
                      </button>
                      <button
                        type="button"
                        onClick={() => {
                          setEditingPrinter(null);
                          setAddModalOpen(true);
                        }}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-semibold text-slate-200 hover:bg-slate-700"
                      >
                        <Plus className="h-3.5 w-3.5" />
                        Add by IP
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleLoadDemo()}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-cyan-500/40 bg-cyan-500/10 px-4 py-2 text-xs font-semibold text-cyan-200 hover:bg-cyan-500/20"
                      >
                        <FlaskConical className="h-3.5 w-3.5" />
                        Load Demo Fleet
                      </button>
                    </div>
                  </>
                ) : (
                  <div className="space-y-2">
                    <h2 className="text-sm font-semibold text-slate-200">
                      No printers match your current filter
                    </h2>
                    <button
                      type="button"
                      onClick={() => {
                        setFilter("all");
                        setVendorFilter("all");
                        setSearch("");
                      }}
                      className="text-xs font-medium text-cyan-400 hover:text-cyan-300"
                    >
                      Clear filters
                    </button>
                  </div>
                )}
              </div>
            ) : (
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
                {visiblePrinters.map((printer) => (
                  <PrinterCard
                    key={printer.ip}
                    printer={printer}
                    syncedAtMs={syncedAtMs}
                    nowMs={nowMs}
                    isBusy={Boolean(busyIps[printer.ip])}
                    onRefresh={(ip) => void handleRefreshOne(ip)}
                    onRequestPrint={(p) => {
                      setPrintTargetPrinter(p);
                      setPrintModalOpen(true);
                    }}
                    onRequestHeadClean={(p) => setConfirmDialog({ type: "head_clean", printer: p })}
                    onRequestNozzleCheck={(p) => void handleNozzleCheck(p)}
                    onRequestReboot={(p) => setConfirmDialog({ type: "reboot", printer: p })}
                    onEdit={(p) => {
                      setEditingPrinter(p);
                      setAddModalOpen(true);
                    }}
                    onDelete={(p) => setConfirmDialog({ type: "delete", printer: p })}
                  />
                ))}
              </div>
            )}
          </>
        )}
      </main>

      {/* Modals & Drawers */}
      <ConfirmModal
        dialog={confirmDialog}
        headCleanCooldownSeconds={settings.head_clean_cooldown_seconds}
        rebootCooldownSeconds={settings.reboot_cooldown_seconds}
        onClose={() => setConfirmDialog(null)}
        onConfirmHeadClean={(ip, mode, strength) => void handleHeadClean(ip, mode, strength)}
        onConfirmReboot={(ip, comm, resetType) => void handleReboot(ip, comm, resetType)}
        onConfirmDelete={(ip) => void handleDeletePrinter(ip)}
      />

      <AddPrinterModal
        open={addModalOpen}
        editingPrinter={editingPrinter}
        defaultReadCommunity={settings.snmp_read_community}
        defaultWriteCommunity={settings.snmp_write_community}
        onClose={() => {
          setAddModalOpen(false);
          setEditingPrinter(null);
        }}
        onAdd={handleAddPrinter}
        onUpdate={handleUpdatePrinter}
      />

      <SettingsModal
        open={settingsOpen}
        settings={settings}
        hasDemoPrinters={hasDemoPrinters}
        onClose={() => setSettingsOpen(false)}
        onSave={handleSaveSettings}
        onLoadDemo={handleLoadDemo}
        onClearDemo={handleClearDemo}
      />

      <ScheduleModal
        open={scheduleOpen}
        automation={automation}
        printers={printers}
        onClose={() => setScheduleOpen(false)}
        onSave={handleSaveAutomationSchedule}
      />

      <PrintModal
        open={printModalOpen}
        printers={printers}
        initialPrinter={printTargetPrinter}
        onClose={() => {
          setPrintModalOpen(false);
          setPrintTargetPrinter(null);
        }}
        onCompleted={(outcomes) => void handlePrintCompleted(outcomes)}
      />

      <ActivityLogDrawer
        open={logsOpen}
        logs={logs}
        nowMs={nowMs}
        onClose={() => setLogsOpen(false)}
        onClear={() => void handleClearLogs()}
      />
    </div>
  );
}

import type {
  ActionResponse,
  ActivityLogEntry,
  AuthStatus,
  DailyHeadCleanSchedule,
  DailyHeadCleanStatus,
  HeadCleanMode,
  HeadCleanStrength,
  Printer,
  PrinterCapabilities,
  PrinterCreatePayload,
  PrinterUpdatePayload,
  PrintFileOptions,
  PrintJobResponse,
  PrintTextPayload,
  RebootMode,
  RuntimeSettings,
  ScheduledPrintJob,
  ScheduledPrintJobPayload,
} from "../types/printer";

const TOKEN_STORAGE_KEY = "epson_manager_token";

export class ApiError extends Error {
  status: number;
  payload?: unknown;

  constructor(message: string, status: number, payload?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.payload = payload;
  }
}

export function getAuthToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setAuthToken(token: string | null): void {
  try {
    if (token) {
      localStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage quota errors
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getAuthToken();
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData) && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
  }

  const res = await fetch(path, { ...init, headers });
  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }

  if (!res.ok) {
    const obj = typeof data === "object" && data !== null ? (data as Record<string, unknown>) : null;
    const message =
      (obj && typeof obj.message === "string" && obj.message) ||
      (obj && typeof obj.detail === "string" && obj.detail) ||
      `Request failed (${res.status})`;
    throw new ApiError(message, res.status, data);
  }

  return data as T;
}

export const api = {
  getAuthStatus(): Promise<AuthStatus> {
    return request<AuthStatus>("/api/auth/status");
  },

  async login(password: string): Promise<void> {
    const res = await request<{ token: string; expires_in: number }>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ password }),
    });
    setAuthToken(res.token);
  },

  logout(): void {
    setAuthToken(null);
  },

  listPrinters(): Promise<Printer[]> {
    return request<Printer[]>("/api/printers");
  },

  addPrinter(payload: PrinterCreatePayload): Promise<Printer> {
    return request<Printer>("/api/printers", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  updatePrinter(ip: string, payload: PrinterUpdatePayload): Promise<Printer> {
    return request<Printer>(`/api/printers/${encodeURIComponent(ip)}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  deletePrinter(ip: string): Promise<{ status: string; ip: string }> {
    return request(`/api/printers/${encodeURIComponent(ip)}`, { method: "DELETE" });
  },

  refreshPrinter(ip: string): Promise<Printer> {
    return request<Printer>(`/api/printers/${encodeURIComponent(ip)}/refresh`, {
      method: "POST",
    });
  },

  refreshAllPrinters(): Promise<Printer[]> {
    return request<Printer[]>("/api/printers/refresh-all", { method: "POST" });
  },

  discover(subnet?: string): Promise<Printer[]> {
    const query = subnet?.trim() ? `?subnet=${encodeURIComponent(subnet.trim())}` : "";
    return request<Printer[]>(`/api/discover${query}`, { method: "POST" });
  },

  async headClean(
    ip: string,
    mode: HeadCleanMode = "all",
    strength: HeadCleanStrength = "normal"
  ): Promise<ActionResponse> {
    try {
      return await request<ActionResponse>(`/api/printers/${encodeURIComponent(ip)}/head-clean`, {
        method: "POST",
        body: JSON.stringify({ mode, strength }),
      });
    } catch (err) {
      if (err instanceof ApiError && (err.status === 429 || err.status === 502) && err.payload) {
        return err.payload as ActionResponse;
      }
      throw err;
    }
  },

  async nozzleCheck(ip: string): Promise<ActionResponse> {
    try {
      return await request<ActionResponse>(`/api/printers/${encodeURIComponent(ip)}/nozzle-check`, {
        method: "POST",
      });
    } catch (err) {
      if (err instanceof ApiError && (err.status === 429 || err.status === 502) && err.payload) {
        return err.payload as ActionResponse;
      }
      throw err;
    }
  },

  async reboot(
    ip: string,
    opts: { community?: string; reset_type?: RebootMode } = {}
  ): Promise<ActionResponse> {
    try {
      return await request<ActionResponse>(`/api/printers/${encodeURIComponent(ip)}/reboot`, {
        method: "POST",
        body: JSON.stringify({
          community: opts.community || undefined,
          reset_type: opts.reset_type || "cold",
        }),
      });
    } catch (err) {
      if (err instanceof ApiError && (err.status === 429 || err.status === 502) && err.payload) {
        return err.payload as ActionResponse;
      }
      throw err;
    }
  },

  getPrinterCapabilities(ip: string): Promise<PrinterCapabilities> {
    return request<PrinterCapabilities>(
      `/api/printers/${encodeURIComponent(ip)}/capabilities`
    );
  },

  printFile(ip: string, file: File, opts: PrintFileOptions): Promise<PrintJobResponse> {
    const form = new FormData();
    form.append("file", file, file.name);
    form.append("copies", String(opts.copies));
    form.append("color_mode", opts.color_mode);
    form.append("paper_size", opts.paper_size);
    form.append("sides", opts.sides);
    form.append("fit_mode", opts.fit_mode);
    if (opts.page_range && opts.page_range.trim()) {
      form.append("page_range", opts.page_range.trim());
    }
    return request<PrintJobResponse>(`/api/printers/${encodeURIComponent(ip)}/print`, {
      method: "POST",
      body: form,
    });
  },

  printText(ip: string, payload: PrintTextPayload): Promise<PrintJobResponse> {
    return request<PrintJobResponse>(`/api/printers/${encodeURIComponent(ip)}/print-text`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  getDailyCleanAutomation(): Promise<DailyHeadCleanStatus> {
    return request<DailyHeadCleanStatus>("/api/automation/daily-clean");
  },

  updateDailyCleanAutomation(schedule: DailyHeadCleanSchedule): Promise<DailyHeadCleanStatus> {
    return request<DailyHeadCleanStatus>("/api/automation/daily-clean", {
      method: "PUT",
      body: JSON.stringify(schedule),
    });
  },

  toggleDailyCleanAutomation(enabled: boolean): Promise<DailyHeadCleanStatus> {
    return request<DailyHeadCleanStatus>("/api/automation/daily-clean/toggle", {
      method: "POST",
      body: JSON.stringify({ enabled }),
    });
  },

  runDailyCleanNow(refresh = false): Promise<DailyHeadCleanStatus> {
    return request<DailyHeadCleanStatus>(
      `/api/automation/daily-clean/run-now?refresh=${refresh ? "true" : "false"}`,
      { method: "POST" }
    );
  },

  listScheduledPrintJobs(): Promise<ScheduledPrintJob[]> {
    return request<ScheduledPrintJob[]>("/api/automation/print-jobs");
  },

  createScheduledPrintJob(payload: ScheduledPrintJobPayload): Promise<ScheduledPrintJob> {
    return request<ScheduledPrintJob>("/api/automation/print-jobs", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  updateScheduledPrintJob(
    jobId: string,
    payload: ScheduledPrintJobPayload
  ): Promise<ScheduledPrintJob> {
    return request<ScheduledPrintJob>(`/api/automation/print-jobs/${encodeURIComponent(jobId)}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    });
  },

  toggleScheduledPrintJob(jobId: string, enabled: boolean): Promise<ScheduledPrintJob> {
    return request<ScheduledPrintJob>(
      `/api/automation/print-jobs/${encodeURIComponent(jobId)}/toggle`,
      {
        method: "POST",
        body: JSON.stringify({ enabled }),
      }
    );
  },

  deleteScheduledPrintJob(jobId: string): Promise<{ status: string; id: string }> {
    return request(`/api/automation/print-jobs/${encodeURIComponent(jobId)}`, {
      method: "DELETE",
    });
  },

  uploadScheduledPrintFiles(jobId: string, files: File[]): Promise<ScheduledPrintJob> {
    const form = new FormData();
    for (const file of files) {
      form.append("files", file, file.name);
    }
    return request<ScheduledPrintJob>(
      `/api/automation/print-jobs/${encodeURIComponent(jobId)}/files`,
      {
        method: "POST",
        body: form,
      }
    );
  },

  removeScheduledPrintFile(jobId: string, fileId: string): Promise<ScheduledPrintJob> {
    return request<ScheduledPrintJob>(
      `/api/automation/print-jobs/${encodeURIComponent(jobId)}/files/${encodeURIComponent(fileId)}`,
      { method: "DELETE" }
    );
  },

  runScheduledPrintJobNow(jobId: string): Promise<ScheduledPrintJob> {
    return request<ScheduledPrintJob>(
      `/api/automation/print-jobs/${encodeURIComponent(jobId)}/run-now`,
      { method: "POST" }
    );
  },

  getLogs(limit = 80): Promise<ActivityLogEntry[]> {
    return request<ActivityLogEntry[]>(`/api/logs?limit=${limit}`);
  },

  clearLogs(): Promise<{ status: string }> {
    return request("/api/logs", { method: "DELETE" });
  },

  getSettings(): Promise<RuntimeSettings> {
    return request<RuntimeSettings>("/api/settings");
  },

  updateSettings(settings: Omit<RuntimeSettings, "auth_enabled">): Promise<RuntimeSettings> {
    return request<RuntimeSettings>("/api/settings", {
      method: "PUT",
      body: JSON.stringify(settings),
    });
  },

  loadDemoFleet(): Promise<Printer[]> {
    return request<Printer[]>("/api/demo/load", { method: "POST" });
  },

  clearDemoFleet(): Promise<Printer[]> {
    return request<Printer[]>("/api/demo", { method: "DELETE" });
  },
};

import type {
  ActionResponse,
  ActivityLogEntry,
  AuthStatus,
  HeadCleanMode,
  HeadCleanStrength,
  Printer,
  PrinterCreatePayload,
  PrinterUpdatePayload,
  RebootMode,
  RuntimeSettings,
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
  if (init.body && !headers.has("Content-Type")) {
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

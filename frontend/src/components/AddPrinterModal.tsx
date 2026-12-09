import { FormEvent, useEffect, useState } from "react";
import { Loader2, Plus, Save, X } from "lucide-react";
import type { Printer, PrinterCreatePayload, PrinterUpdatePayload } from "../types/printer";

interface AddPrinterModalProps {
  open: boolean;
  editingPrinter: Printer | null;
  defaultReadCommunity: string;
  defaultWriteCommunity: string;
  onClose: () => void;
  onAdd: (payload: PrinterCreatePayload) => Promise<void>;
  onUpdate: (ip: string, payload: PrinterUpdatePayload) => Promise<void>;
}

export function AddPrinterModal({
  open,
  editingPrinter,
  defaultReadCommunity,
  defaultWriteCommunity,
  onClose,
  onAdd,
  onUpdate,
}: AddPrinterModalProps) {
  const [ip, setIp] = useState("");
  const [name, setName] = useState("");
  const [port, setPort] = useState("9100");
  const [readCommunity, setReadCommunity] = useState(defaultReadCommunity);
  const [writeCommunity, setWriteCommunity] = useState(defaultWriteCommunity);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    if (editingPrinter) {
      setIp(editingPrinter.ip);
      setName(editingPrinter.name);
      setPort(String(editingPrinter.port));
      setReadCommunity(editingPrinter.read_community);
      setWriteCommunity(editingPrinter.write_community);
    } else {
      setIp("");
      setName("");
      setPort("9100");
      setReadCommunity(defaultReadCommunity);
      setWriteCommunity(defaultWriteCommunity);
    }
  }, [open, editingPrinter, defaultReadCommunity, defaultWriteCommunity]);

  if (!open) return null;

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const parsedPort = Number(port);
    if (!Number.isInteger(parsedPort) || parsedPort < 1 || parsedPort > 65535) {
      setError("TCP port must be between 1 and 65535.");
      return;
    }

    setSubmitting(true);
    try {
      if (editingPrinter) {
        await onUpdate(editingPrinter.ip, {
          name: name.trim() || undefined,
          port: parsedPort,
          read_community: readCommunity.trim() || "public",
          write_community: writeCommunity.trim() || "private",
        });
      } else {
        await onAdd({
          ip: ip.trim(),
          name: name.trim() || undefined,
          port: parsedPort,
          read_community: readCommunity.trim() || "public",
          write_community: writeCommunity.trim() || "private",
        });
      }
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save printer");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4 backdrop-blur-sm">
      <form
        onSubmit={handleSubmit}
        className="w-full max-w-md rounded-xl border border-slate-700/80 bg-slate-900 shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <h3 className="text-sm font-semibold text-slate-100">
            {editingPrinter ? `Edit Printer (${editingPrinter.ip})` : "Add Printer Manually"}
          </h3>
          <button
            type="button"
            onClick={onClose}
            className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="p-5 space-y-3.5">
          {error && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-500/15 px-3 py-2 text-xs text-rose-200">
              {error}
            </div>
          )}

          {!editingPrinter && (
            <div className="space-y-1">
              <label className="text-xs font-medium text-slate-300">Printer IPv4 Address *</label>
              <input
                type="text"
                required
                value={ip}
                onChange={(e) => setIp(e.target.value)}
                placeholder="192.168.1.50"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
              />
            </div>
          )}

          <div className="space-y-1">
            <label className="text-xs font-medium text-slate-300">
              Display Name {editingPrinter ? "" : "(optional)"}
            </label>
            <input
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. Accounting ET-5850"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
            />
          </div>

          <div className="grid grid-cols-3 gap-3">
            <div className="space-y-1">
              <label className="text-xs font-medium text-slate-300">Raw Port</label>
              <input
                type="number"
                value={port}
                onChange={(e) => setPort(e.target.value)}
                min={1}
                max={65535}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
              />
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium text-slate-300">SNMP Read</label>
              <input
                type="text"
                value={readCommunity}
                onChange={(e) => setReadCommunity(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
              />
            </div>
            <div className="space-y-1">
              <label className="text-xs font-medium text-slate-300">SNMP Write</label>
              <input
                type="text"
                value={writeCommunity}
                onChange={(e) => setWriteCommunity(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
              />
            </div>
          </div>
        </div>

        <div className="flex items-center justify-end gap-2 border-t border-slate-800 px-5 py-3.5">
          <button
            type="button"
            onClick={onClose}
            className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={submitting}
            className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-4 py-2 text-xs font-semibold text-white hover:bg-cyan-500 disabled:opacity-50"
          >
            {submitting ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : editingPrinter ? (
              <Save className="h-3.5 w-3.5" />
            ) : (
              <Plus className="h-3.5 w-3.5" />
            )}
            <span>{editingPrinter ? "Save Changes" : "Probe & Add"}</span>
          </button>
        </div>
      </form>
    </div>
  );
}

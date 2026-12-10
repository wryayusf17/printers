import { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertCircle,
  Check,
  CheckCircle2,
  FileCode2,
  FileImage,
  FileText,
  FileUp,
  Loader2,
  Minus,
  Plus,
  Printer as PrinterIcon,
  Search,
  Type,
  Upload,
  X,
} from "lucide-react";
import { api } from "../api/client";
import type {
  ColorMode,
  DuplexMode,
  FitMode,
  PaperSize,
  Printer,
  PrinterCapabilities,
  PrintJobResponse,
} from "../types/printer";

interface PrintModalProps {
  open: boolean;
  printers: Printer[];
  initialPrinter: Printer | null;
  onClose: () => void;
  onCompleted: (results: PrintJobResponse[]) => void;
}

const ACCEPTED_FILE_TYPES =
  ".pdf,.png,.jpg,.jpeg,.webp,.bmp,.gif,.tif,.tiff,.docx,.txt,.md,.csv,.log,.json,.xml,.yaml,.yml,.pcl,.ps,.prn";

const IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "webp", "bmp", "gif", "tif", "tiff"]);
const RAW_EXTS = new Set(["pcl", "ps", "prn", "eps"]);

function getExtension(name: string): string {
  const idx = name.lastIndexOf(".");
  return idx >= 0 ? name.slice(idx + 1).toLowerCase() : "";
}

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function describeFileKind(file: File): { label: string; isPdf: boolean; isImage: boolean; isRaw: boolean } {
  const ext = getExtension(file.name);
  if (ext === "pdf" || file.type === "application/pdf") {
    return { label: "PDF Document", isPdf: true, isImage: false, isRaw: false };
  }
  if (IMAGE_EXTS.has(ext) || file.type.startsWith("image/")) {
    return { label: "Image", isPdf: false, isImage: true, isRaw: false };
  }
  if (ext === "docx") {
    return { label: "Word Document", isPdf: false, isImage: false, isRaw: false };
  }
  if (RAW_EXTS.has(ext)) {
    return { label: "Raw Print Stream", isPdf: false, isImage: false, isRaw: true };
  }
  return { label: "Text / Document", isPdf: false, isImage: false, isRaw: false };
}

export function PrintModal({
  open,
  printers,
  initialPrinter,
  onClose,
  onCompleted,
}: PrintModalProps) {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const wasOpenRef = useRef(false);

  const [tab, setTab] = useState<"file" | "text">("file");
  const [selectedIps, setSelectedIps] = useState<string[]>([]);
  const [showPicker, setShowPicker] = useState(false);
  const [printerSearch, setPrinterSearch] = useState("");

  // File mode state
  const [file, setFile] = useState<File | null>(null);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const [pageRange, setPageRange] = useState("");
  const [fitMode, setFitMode] = useState<FitMode>("fit");

  // Quick Text mode state
  const [textTitle, setTextTitle] = useState("Quick Note");
  const [textBody, setTextBody] = useState("");

  // Shared print options
  const [copies, setCopies] = useState(1);
  const [paperSize, setPaperSize] = useState<PaperSize>("a4");
  const [colorMode, setColorMode] = useState<ColorMode>("color");
  const [sides, setSides] = useState<DuplexMode>("one-sided");

  // Capabilities for single selected printer
  const [capabilities, setCapabilities] = useState<PrinterCapabilities | null>(null);
  const [loadingCaps, setLoadingCaps] = useState(false);

  // Submission state
  const [submitting, setSubmitting] = useState(false);
  const [results, setResults] = useState<PrintJobResponse[]>([]);
  const [localError, setLocalError] = useState<string | null>(null);

  const onlinePrinters = useMemo(() => printers.filter((p) => p.online), [printers]);

  // Reset modal state only when opening (do not wipe results/file when background polling updates `printers`)
  useEffect(() => {
    if (!open) {
      wasOpenRef.current = false;
      return;
    }
    if (wasOpenRef.current) return;
    wasOpenRef.current = true;

    setTab("file");
    setFile(null);
    setPageRange("");
    setFitMode("fit");
    setTextTitle("Quick Note");
    setTextBody("");
    setCopies(1);
    setPaperSize("a4");
    setColorMode("color");
    setSides("one-sided");
    setResults([]);
    setLocalError(null);
    setPrinterSearch("");

    if (initialPrinter) {
      setSelectedIps([initialPrinter.ip]);
      setShowPicker(false);
    } else {
      const firstOnline = printers.find((p) => p.online);
      setSelectedIps(firstOnline ? [firstOnline.ip] : []);
      setShowPicker(true);
    }
  }, [open, initialPrinter, printers]);

  // Image preview URL lifecycle
  useEffect(() => {
    if (!file) {
      setPreviewUrl(null);
      return;
    }
    const kind = describeFileKind(file);
    if (!kind.isImage) {
      setPreviewUrl(null);
      return;
    }
    const url = URL.createObjectURL(file);
    setPreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [file]);

  // Support Ctrl+V pasting screenshots/images while modal is open
  useEffect(() => {
    if (!open || tab !== "file") return;
    const handlePaste = (e: ClipboardEvent) => {
      const items = e.clipboardData?.items;
      if (!items) return;
      for (const item of Array.from(items)) {
        if (item.kind === "file") {
          const pasted = item.getAsFile();
          if (pasted) {
            const named =
              pasted.name && pasted.name !== "image.png"
                ? pasted
                : new File([pasted], `pasted-image-${Date.now()}.png`, {
                    type: pasted.type || "image/png",
                  });
            setFile(named);
            setResults([]);
            setLocalError(null);
            break;
          }
        }
      }
    };
    window.addEventListener("paste", handlePaste);
    return () => window.removeEventListener("paste", handlePaste);
  }, [open, tab]);

  // Probe capabilities when exactly 1 printer is selected
  useEffect(() => {
    if (!open || selectedIps.length !== 1) {
      setCapabilities(null);
      setLoadingCaps(false);
      return;
    }
    const targetIp = selectedIps[0];
    let cancelled = false;
    setLoadingCaps(true);
    api
      .getPrinterCapabilities(targetIp)
      .then((caps) => {
        if (cancelled) return;
        setCapabilities(caps);
        if (!caps.color_supported) {
          setColorMode("monochrome");
        }
        if (caps.default_media.toLowerCase().includes("letter")) {
          setPaperSize("letter");
        }
      })
      .catch(() => {
        if (!cancelled) setCapabilities(null);
      })
      .finally(() => {
        if (!cancelled) setLoadingCaps(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, selectedIps]);

  const filteredPrinters = useMemo(() => {
    const q = printerSearch.trim().toLowerCase();
    const sorted = [...printers].sort((a, b) => {
      if (a.online !== b.online) return a.online ? -1 : 1;
      return a.name.localeCompare(b.name);
    });
    if (!q) return sorted;
    return sorted.filter((p) =>
      `${p.name} ${p.ip} ${p.model} ${p.vendor}`.toLowerCase().includes(q)
    );
  }, [printers, printerSearch]);

  if (!open) return null;

  const fileKind = file ? describeFileKind(file) : null;
  const selectedPrinters = printers.filter((p) => selectedIps.includes(p.ip));
  const duplexSupported =
    !capabilities ||
    capabilities.sides_supported.length === 0 ||
    capabilities.sides_supported.some((s) => s.startsWith("two-sided"));

  const toggleIp = (ip: string) => {
    setSelectedIps((prev) =>
      prev.includes(ip) ? prev.filter((item) => item !== ip) : [...prev, ip]
    );
    setResults([]);
    setLocalError(null);
  };

  const handleSelectFile = (chosen: File | null) => {
    if (!chosen) return;
    if (chosen.size === 0) {
      setLocalError("Selected file is empty.");
      return;
    }
    if (chosen.size > 50 * 1024 * 1024) {
      setLocalError("File exceeds the 50 MB upload limit.");
      return;
    }
    setFile(chosen);
    setPageRange("");
    setResults([]);
    setLocalError(null);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setIsDragging(false);
    const dropped = e.dataTransfer.files?.[0];
    if (dropped) handleSelectFile(dropped);
  };

  const canSubmit =
    !submitting &&
    selectedIps.length > 0 &&
    (tab === "file" ? Boolean(file) : textBody.trim().length > 0);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!canSubmit) return;

    setSubmitting(true);
    setResults([]);
    setLocalError(null);

    try {
      const promises = selectedIps.map(async (ip): Promise<PrintJobResponse> => {
        try {
          if (tab === "file" && file) {
            return await api.printFile(ip, file, {
              copies,
              color_mode: colorMode,
              paper_size: paperSize,
              sides,
              page_range: fileKind?.isPdf ? pageRange : undefined,
              fit_mode: fitMode,
            });
          }
          return await api.printText(ip, {
            text: textBody,
            title: textTitle.trim() || "Quick Note",
            copies,
            color_mode: colorMode,
            paper_size: paperSize,
            sides,
          });
        } catch (err) {
          return {
            status: "error",
            ip,
            filename: tab === "file" && file ? file.name : textTitle || "Quick Note",
            pages: 0,
            copies,
            transport: "",
            document_format: "",
            job_id: null,
            message: err instanceof Error ? err.message : "Print job failed",
            printer: null,
          };
        }
      });

      const outcomes = await Promise.all(promises);
      setResults(outcomes);
      onCompleted(outcomes);
    } finally {
      setSubmitting(false);
    }
  };

  const singlePrinter = selectedPrinters.length === 1 ? selectedPrinters[0] : null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 backdrop-blur-sm p-4 overflow-y-auto">
      <div className="w-full max-w-2xl rounded-2xl border border-slate-800 bg-slate-900 shadow-2xl overflow-hidden my-auto">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-cyan-500/15 border border-cyan-500/30 text-cyan-300">
              <FileUp className="h-4 w-4" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-slate-100">
                Print Document / PDF
              </h3>
              <p className="text-[11px] text-slate-400">
                Upload PDF, images, Word (.docx), text, or print quick notes to any printer
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={submitting}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-40"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="p-5 space-y-4 max-h-[82vh] overflow-y-auto">
          {/* Target Printer Selection */}
          <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 space-y-2.5">
            <div className="flex items-center justify-between gap-2">
              <div className="flex items-center gap-2 min-w-0">
                <PrinterIcon className="h-3.5 w-3.5 text-cyan-400 shrink-0" />
                <span className="text-xs font-medium text-slate-300">
                  Target Printer{selectedIps.length > 1 ? `s (${selectedIps.length})` : ""}
                </span>
                {singlePrinter && (
                  <span className="truncate rounded-md bg-slate-800/90 border border-slate-700 px-2 py-0.5 text-[11px] text-slate-200">
                    {singlePrinter.name}{" "}
                    <span className="font-mono text-slate-400">({singlePrinter.ip})</span>
                  </span>
                )}
                {selectedPrinters.length > 1 && (
                  <span className="rounded-md bg-cyan-500/15 border border-cyan-500/30 px-2 py-0.5 text-[11px] font-medium text-cyan-200">
                    {selectedPrinters.length} selected
                  </span>
                )}
                {selectedIps.length === 0 && (
                  <span className="text-[11px] text-amber-300">Select at least one printer</span>
                )}
              </div>

              <button
                type="button"
                onClick={() => setShowPicker((v) => !v)}
                className="shrink-0 text-[11px] font-medium text-cyan-400 hover:text-cyan-300"
              >
                {showPicker ? "Hide list" : "Change / Multi-print"}
              </button>
            </div>

            {/* Detected Capabilities Strip (single printer) */}
            {singlePrinter && (
              <div className="flex flex-wrap items-center gap-1.5 text-[10px]">
                {loadingCaps ? (
                  <span className="inline-flex items-center gap-1 text-slate-400">
                    <Loader2 className="h-3 w-3 animate-spin" />
                    Probing IPP print capabilities...
                  </span>
                ) : capabilities ? (
                  <>
                    {capabilities.supports_direct_pdf && (
                      <span className="rounded border border-emerald-500/30 bg-emerald-500/10 px-1.5 py-0.5 text-emerald-300">
                        Native PDF
                      </span>
                    )}
                    {capabilities.supports_pwg_raster && (
                      <span className="rounded border border-cyan-500/30 bg-cyan-500/10 px-1.5 py-0.5 text-cyan-300">
                        IPP PWG-Raster 300 DPI
                      </span>
                    )}
                    {!capabilities.supports_pwg_raster && capabilities.supports_pcl && (
                      <span className="rounded border border-violet-500/30 bg-violet-500/10 px-1.5 py-0.5 text-violet-300">
                        PCL5c Raster
                      </span>
                    )}
                    {!capabilities.ipp_url && (
                      <span className="rounded border border-slate-700 bg-slate-800 px-1.5 py-0.5 text-slate-300">
                        Raw TCP {singlePrinter.port} (PCL5c)
                      </span>
                    )}
                    <span className="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 text-slate-300">
                      {capabilities.color_supported ? "Color" : "Monochrome"}
                    </span>
                    <span className="rounded border border-slate-800 bg-slate-900 px-1.5 py-0.5 text-slate-300">
                      {duplexSupported ? "Duplex Supported" : "One-Sided Only"}
                    </span>
                  </>
                ) : null}
              </div>
            )}

            {/* Multi-select Printer Picker */}
            {showPicker && (
              <div className="pt-1 space-y-2 border-t border-slate-800/80">
                <div className="flex items-center gap-2">
                  <div className="relative flex-1">
                    <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-slate-500" />
                    <input
                      type="text"
                      value={printerSearch}
                      onChange={(e) => setPrinterSearch(e.target.value)}
                      placeholder="Filter printers by name, IP, model..."
                      className="w-full rounded-lg border border-slate-800 bg-slate-900 pl-8 pr-3 py-1.5 text-xs text-slate-200 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
                    />
                  </div>
                  <button
                    type="button"
                    onClick={() => setSelectedIps(onlinePrinters.map((p) => p.ip))}
                    className="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1.5 text-[11px] text-slate-300 hover:bg-slate-800"
                  >
                    All Online ({onlinePrinters.length})
                  </button>
                  {selectedIps.length > 0 && (
                    <button
                      type="button"
                      onClick={() => setSelectedIps([])}
                      className="rounded-lg border border-slate-800 bg-slate-900 px-2 py-1.5 text-[11px] text-slate-400 hover:text-slate-200"
                    >
                      Clear
                    </button>
                  )}
                </div>

                <div className="max-h-36 overflow-y-auto grid grid-cols-1 sm:grid-cols-2 gap-1.5 pr-1">
                  {filteredPrinters.map((p) => {
                    const checked = selectedIps.includes(p.ip);
                    return (
                      <button
                        key={p.ip}
                        type="button"
                        disabled={!p.online}
                        onClick={() => toggleIp(p.ip)}
                        className={`flex items-center gap-2 rounded-lg border px-2.5 py-1.5 text-left transition-colors ${
                          checked
                            ? "border-cyan-500/60 bg-cyan-500/15 text-slate-100"
                            : p.online
                            ? "border-slate-800 bg-slate-900/80 text-slate-300 hover:border-slate-700"
                            : "border-slate-800/50 bg-slate-950/40 text-slate-500 opacity-50 cursor-not-allowed"
                        }`}
                      >
                        <span
                          className={`flex h-4 w-4 shrink-0 items-center justify-center rounded border ${
                            checked
                              ? "border-cyan-400 bg-cyan-500 text-slate-950"
                              : "border-slate-700 bg-slate-950"
                          }`}
                        >
                          {checked && <Check className="h-3 w-3 stroke-[3]" />}
                        </span>
                        <div className="min-w-0 flex-1">
                          <div className="truncate text-xs font-medium">{p.name}</div>
                          <div className="truncate font-mono text-[10px] text-slate-400">
                            {p.ip} &middot; {p.online ? p.vendor.toUpperCase() : "Offline"}
                          </div>
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>

          {/* Mode Tabs */}
          <div className="grid grid-cols-2 gap-1.5 rounded-xl bg-slate-950/80 p-1 border border-slate-800">
            <button
              type="button"
              onClick={() => {
                setTab("file");
                setLocalError(null);
              }}
              className={`inline-flex items-center justify-center gap-1.5 rounded-lg py-2 text-xs font-medium transition-colors ${
                tab === "file"
                  ? "bg-slate-800 text-white shadow-sm"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <Upload className="h-3.5 w-3.5 text-cyan-400" />
              <span>Upload File (PDF / Image / Doc)</span>
            </button>
            <button
              type="button"
              onClick={() => {
                setTab("text");
                setLocalError(null);
              }}
              className={`inline-flex items-center justify-center gap-1.5 rounded-lg py-2 text-xs font-medium transition-colors ${
                tab === "text"
                  ? "bg-slate-800 text-white shadow-sm"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <Type className="h-3.5 w-3.5 text-indigo-400" />
              <span>Quick Print Text</span>
            </button>
          </div>

          {/* Tab Body */}
          {tab === "file" ? (
            <div className="space-y-3">
              <input
                ref={fileInputRef}
                type="file"
                accept={ACCEPTED_FILE_TYPES}
                onChange={(e) => handleSelectFile(e.target.files?.[0] ?? null)}
                className="hidden"
              />

              {!file ? (
                <div
                  onDragOver={(e) => {
                    e.preventDefault();
                    setIsDragging(true);
                  }}
                  onDragLeave={() => setIsDragging(false)}
                  onDrop={handleDrop}
                  onClick={() => fileInputRef.current?.click()}
                  className={`cursor-pointer rounded-xl border-2 border-dashed px-6 py-8 text-center transition-colors ${
                    isDragging
                      ? "border-cyan-400 bg-cyan-500/10"
                      : "border-slate-700/80 bg-slate-950/40 hover:border-cyan-500/50 hover:bg-slate-950/70"
                  }`}
                >
                  <div className="mx-auto mb-3 flex h-11 w-11 items-center justify-center rounded-xl bg-slate-800/90 text-cyan-300 border border-slate-700">
                    <FileUp className="h-5 w-5" />
                  </div>
                  <p className="text-sm font-medium text-slate-200">
                    Drop a PDF or file here, or click to browse
                  </p>
                  <p className="mt-1 text-xs text-slate-400">
                    Supports PDF, PNG, JPG, WebP, TIFF, Word (.docx), TXT/CSV/MD/LOG, Raw PCL/PS
                    &middot; Paste screenshots with <kbd className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">Ctrl+V</kbd>
                  </p>
                </div>
              ) : (
                <div className="rounded-xl border border-cyan-500/35 bg-slate-950/70 p-3.5 flex items-center gap-3.5">
                  {previewUrl ? (
                    <img
                      src={previewUrl}
                      alt={file.name}
                      className="h-14 w-14 rounded-lg object-cover border border-slate-700 bg-white shrink-0"
                    />
                  ) : (
                    <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-lg bg-cyan-500/15 border border-cyan-500/30 text-cyan-300">
                      {fileKind?.isImage ? (
                        <FileImage className="h-5 w-5" />
                      ) : fileKind?.isRaw ? (
                        <FileCode2 className="h-5 w-5" />
                      ) : (
                        <FileText className="h-5 w-5" />
                      )}
                    </div>
                  )}

                  <div className="min-w-0 flex-1">
                    <div className="truncate text-sm font-medium text-slate-100" title={file.name}>
                      {file.name}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                      <span className="rounded bg-slate-800 px-1.5 py-0.5 text-cyan-300 font-medium">
                        {fileKind?.label}
                      </span>
                      <span>{formatBytes(file.size)}</span>
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5 shrink-0">
                    <button
                      type="button"
                      onClick={() => fileInputRef.current?.click()}
                      className="rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-1.5 text-xs text-slate-200 hover:bg-slate-700"
                    >
                      Replace
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setFile(null);
                        setResults([]);
                        if (fileInputRef.current) fileInputRef.current.value = "";
                      }}
                      className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-rose-300"
                      title="Remove file"
                    >
                      <X className="h-4 w-4" />
                    </button>
                  </div>
                </div>
              )}

              {/* Contextual File Controls (PDF page range / Image Fit vs Fill) */}
              {fileKind?.isPdf && (
                <div>
                  <label className="block text-xs font-medium text-slate-300 mb-1">
                    PDF Page Range <span className="text-slate-500 font-normal">(optional)</span>
                  </label>
                  <input
                    type="text"
                    value={pageRange}
                    onChange={(e) => setPageRange(e.target.value)}
                    placeholder="All pages (or e.g. 1-3, 5)"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
                  />
                </div>
              )}

              {fileKind?.isImage && (
                <div>
                  <label className="block text-xs font-medium text-slate-300 mb-1">
                    Image Scaling
                  </label>
                  <div className="grid grid-cols-2 gap-2">
                    {(
                      [
                        { id: "fit", label: "Fit to Page", desc: "Preserve full image with margins" },
                        { id: "fill", label: "Fill Page", desc: "Scale edge-to-edge (may crop)" },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.id}
                        type="button"
                        onClick={() => setFitMode(opt.id)}
                        className={`rounded-lg border p-2 text-left transition-colors ${
                          fitMode === opt.id
                            ? "border-cyan-500 bg-cyan-500/15 text-slate-100"
                            : "border-slate-800 bg-slate-950/60 text-slate-400 hover:border-slate-700"
                        }`}
                      >
                        <div className="text-xs font-medium">{opt.label}</div>
                        <div className="text-[10px] opacity-75">{opt.desc}</div>
                      </button>
                    ))}
                  </div>
                </div>
              )}
            </div>
          ) : (
            <div className="space-y-3">
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Document Title
                </label>
                <input
                  type="text"
                  value={textTitle}
                  onChange={(e) => setTextTitle(e.target.value)}
                  maxLength={120}
                  placeholder="Quick Note"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none"
                />
              </div>
              <div>
                <label className="block text-xs font-medium text-slate-300 mb-1">
                  Text to Print
                </label>
                <textarea
                  rows={6}
                  value={textBody}
                  onChange={(e) => setTextBody(e.target.value)}
                  placeholder="Type or paste text, labels, notes, or reports to print immediately..."
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-500 focus:border-cyan-500 focus:outline-none font-mono leading-relaxed"
                />
              </div>
            </div>
          )}

          {/* Print Options Grid */}
          {!fileKind?.isRaw && (
            <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 pt-1">
              {/* Copies */}
              <div>
                <label className="block text-[11px] font-medium text-slate-400 mb-1">Copies</label>
                <div className="flex items-center rounded-lg border border-slate-700 bg-slate-950 overflow-hidden">
                  <button
                    type="button"
                    onClick={() => setCopies((c) => Math.max(1, c - 1))}
                    className="px-2.5 py-2 text-slate-300 hover:bg-slate-800"
                  >
                    <Minus className="h-3 w-3" />
                  </button>
                  <input
                    type="number"
                    min={1}
                    max={50}
                    value={copies}
                    onChange={(e) =>
                      setCopies(Math.max(1, Math.min(50, Number(e.target.value) || 1)))
                    }
                    className="w-full bg-transparent text-center font-mono text-xs text-slate-100 focus:outline-none"
                  />
                  <button
                    type="button"
                    onClick={() => setCopies((c) => Math.min(50, c + 1))}
                    className="px-2.5 py-2 text-slate-300 hover:bg-slate-800"
                  >
                    <Plus className="h-3 w-3" />
                  </button>
                </div>
              </div>

              {/* Paper Size */}
              <div>
                <label className="block text-[11px] font-medium text-slate-400 mb-1">Paper</label>
                <select
                  value={paperSize}
                  onChange={(e) => setPaperSize(e.target.value as PaperSize)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                >
                  <option value="a4">A4 (210&times;297 mm)</option>
                  <option value="letter">Letter (8.5&times;11 in)</option>
                </select>
              </div>

              {/* Color Mode */}
              <div>
                <label className="block text-[11px] font-medium text-slate-400 mb-1">Color</label>
                <select
                  value={colorMode}
                  onChange={(e) => setColorMode(e.target.value as ColorMode)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                >
                  <option value="color">Color</option>
                  <option value="monochrome">Grayscale (B&amp;W)</option>
                </select>
              </div>

              {/* Duplex / Sides */}
              <div>
                <label className="block text-[11px] font-medium text-slate-400 mb-1">Sides</label>
                <select
                  value={sides}
                  onChange={(e) => setSides(e.target.value as DuplexMode)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-100 focus:border-cyan-500 focus:outline-none"
                >
                  <option value="one-sided">One-Sided</option>
                  <option value="two-sided-long-edge" disabled={!duplexSupported}>
                    2-Sided (Long Edge)
                  </option>
                  <option value="two-sided-short-edge" disabled={!duplexSupported}>
                    2-Sided (Short Edge)
                  </option>
                </select>
              </div>
            </div>
          )}

          {/* Raw stream copies only */}
          {fileKind?.isRaw && (
            <div className="flex items-center gap-3 text-xs text-slate-400">
              <span>Raw print file will be streamed directly to TCP Port 9100.</span>
            </div>
          )}

          {localError && (
            <div className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-950/60 px-3 py-2.5 text-xs text-rose-200">
              <AlertCircle className="h-4 w-4 shrink-0 mt-0.5" />
              <span>{localError}</span>
            </div>
          )}

          {/* Per-printer Job Results */}
          {results.length > 0 && (
            <div className="space-y-1.5">
              {results.map((r) => (
                <div
                  key={`${r.ip}-${r.job_id ?? r.status}`}
                  className={`flex items-start gap-2 rounded-lg border px-3 py-2 text-xs ${
                    r.status === "success"
                      ? "border-emerald-500/35 bg-emerald-950/40 text-emerald-200"
                      : "border-rose-500/40 bg-rose-950/50 text-rose-200"
                  }`}
                >
                  {r.status === "success" ? (
                    <CheckCircle2 className="h-4 w-4 shrink-0 mt-0.5 text-emerald-400" />
                  ) : (
                    <AlertCircle className="h-4 w-4 shrink-0 mt-0.5 text-rose-400" />
                  )}
                  <span className="leading-relaxed">{r.message}</span>
                </div>
              ))}
            </div>
          )}

          {/* Footer Actions */}
          <div className="flex items-center justify-end gap-2 pt-2 border-t border-slate-800/80">
            <button
              type="button"
              onClick={onClose}
              disabled={submitting}
              className="rounded-lg border border-slate-700 bg-slate-800 px-4 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-40"
            >
              {results.length > 0 ? "Done" : "Cancel"}
            </button>
            <button
              type="submit"
              disabled={!canSubmit}
              className="inline-flex items-center gap-2 rounded-lg bg-cyan-600 px-4 py-2 text-xs font-semibold text-white shadow-sm hover:bg-cyan-500 disabled:bg-slate-800 disabled:text-slate-500 disabled:cursor-not-allowed transition-colors"
            >
              {submitting ? (
                <>
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  <span>Rendering &amp; Sending...</span>
                </>
              ) : (
                <>
                  <PrinterIcon className="h-3.5 w-3.5" />
                  <span>
                    Print Now
                    {selectedIps.length > 1 ? ` (${selectedIps.length} printers)` : ""}
                  </span>
                </>
              )}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

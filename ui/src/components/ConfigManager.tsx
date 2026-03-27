/**
 * ConfigManager — lists all generator configs with edit, delete, export, and import actions.
 */
import React, { useEffect, useRef, useState, useCallback } from "react";
import type { ConfigSummary, ImportResult } from "../types";
import { listConfigs, deleteConfig, exportConfigs, importConfigs } from "../api/client";

interface Props {
  onEdit:    (name: string, isNew: boolean) => void;
  onProfile: () => void;
}

type ConflictResolution = "skip" | "overwrite" | "rename";

const DOMAIN_TAGS: Record<string, { label: string; color: string }> = {
  wiz:         { label: "Wiz",        color: "#7c3aed" },
  nexpose:     { label: "Nexpose",    color: "#b45309" },
  cloudflare:  { label: "CF",         color: "#0369a1" },
  ecommerce:   { label: "E-comm",     color: "#047857" },
  iot:         { label: "IoT",        color: "#0f766e" },
  financial:   { label: "Finance",    color: "#b91c1c" },
  clickstream: { label: "Clickstream", color: "#6d28d9" },
};

function getDomainTag(name: string) {
  for (const [key, tag] of Object.entries(DOMAIN_TAGS)) {
    if (name.startsWith(key)) return tag;
  }
  return { label: "Custom", color: "#475569" };
}

// ---------------------------------------------------------------------------
// Import results modal
// ---------------------------------------------------------------------------

const ImportResultModal: React.FC<{
  result: ImportResult;
  onClose: () => void;
}> = ({ result, onClose }) => {
  const total =
    result.imported.length + result.skipped.length +
    result.overwritten.length + Object.keys(result.renamed).length;

  return (
    <div style={s.overlay}>
      <div style={s.modal}>
        <div style={s.modalHeader}>
          Import Complete
          <button style={s.closeBtn} onClick={onClose}>✕</button>
        </div>

        <div style={s.modalBody}>
          {/* Summary chips */}
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 20 }}>
            {result.imported.length > 0 && (
              <Chip color="#064e3b" text={`${result.imported.length} imported`} />
            )}
            {result.overwritten.length > 0 && (
              <Chip color="#1e3a5f" text={`${result.overwritten.length} overwritten`} />
            )}
            {Object.keys(result.renamed).length > 0 && (
              <Chip color="#4a1d96" text={`${Object.keys(result.renamed).length} renamed`} />
            )}
            {result.skipped.length > 0 && (
              <Chip color="#334155" text={`${result.skipped.length} skipped`} />
            )}
            {result.errors.length > 0 && (
              <Chip color="#7f1d1d" text={`${result.errors.length} errors`} />
            )}
          </div>

          {/* Detail lists */}
          {result.imported.length > 0 && (
            <Section title="Imported" color="#34d399">
              {result.imported.map(n => <Row key={n} text={n} />)}
            </Section>
          )}
          {result.overwritten.length > 0 && (
            <Section title="Overwritten" color="#60a5fa">
              {result.overwritten.map(n => <Row key={n} text={n} />)}
            </Section>
          )}
          {Object.keys(result.renamed).length > 0 && (
            <Section title="Renamed" color="#a78bfa">
              {Object.entries(result.renamed).map(([orig, newName]) => (
                <Row key={orig} text={`${orig} → ${newName}`} />
              ))}
            </Section>
          )}
          {result.skipped.length > 0 && (
            <Section title="Skipped (already exists)" color="#94a3b8">
              {result.skipped.map(n => <Row key={n} text={n} />)}
            </Section>
          )}
          {result.errors.length > 0 && (
            <Section title="Errors" color="#f87171">
              {result.errors.map((e, i) => (
                <Row key={i} text={`${e.name}: ${e.reason}`} />
              ))}
            </Section>
          )}

          {total === 0 && result.errors.length === 0 && (
            <div style={{ color: "#64748b", fontSize: 13 }}>Nothing was imported.</div>
          )}
        </div>

        <div style={s.modalFooter}>
          <button style={s.primaryBtn} onClick={onClose}>Done</button>
        </div>
      </div>
    </div>
  );
};

const Chip: React.FC<{ color: string; text: string }> = ({ color, text }) => (
  <span style={{ background: color, color: "#e2e8f0", borderRadius: 6,
    padding: "4px 12px", fontSize: 12, fontWeight: 600 }}>{text}</span>
);

const Section: React.FC<{ title: string; color: string; children: React.ReactNode }> = (
  { title, color, children }
) => (
  <div style={{ marginBottom: 14 }}>
    <div style={{ fontSize: 11, fontWeight: 700, color, textTransform: "uppercase",
      letterSpacing: 0.5, marginBottom: 6 }}>{title}</div>
    <div style={{ display: "flex", flexDirection: "column", gap: 3 }}>{children}</div>
  </div>
);

const Row: React.FC<{ text: string }> = ({ text }) => (
  <div style={{ fontFamily: "monospace", fontSize: 12, color: "#cbd5e1",
    background: "#0f172a", borderRadius: 4, padding: "3px 8px" }}>{text}</div>
);

// ---------------------------------------------------------------------------
// Import panel (file drop / conflict resolution)
// ---------------------------------------------------------------------------

const ImportPanel: React.FC<{
  onImported: () => void;
  onCancel:   () => void;
}> = ({ onImported, onCancel }) => {
  const fileRef = useRef<HTMLInputElement>(null);
  const [bundleName, setBundleName]       = useState<string | null>(null);
  const [bundle, setBundle]               = useState<Record<string, unknown> | null>(null);
  const [resolution, setResolution]       = useState<ConflictResolution>("skip");
  const [importing, setImporting]         = useState(false);
  const [parseError, setParseError]       = useState<string | null>(null);
  const [result, setResult]               = useState<ImportResult | null>(null);
  const [dragOver, setDragOver]           = useState(false);

  const parseFile = (file: File) => {
    setParseError(null);
    const reader = new FileReader();
    reader.onload = (e) => {
      try {
        const parsed = JSON.parse(e.target?.result as string);
        if (parsed.format !== "data-generator-config-bundle") {
          setParseError("Not a valid data-generator export file.");
          return;
        }
        setBundleName(file.name);
        setBundle(parsed);
      } catch {
        setParseError("Could not parse file — must be a valid JSON export.");
      }
    };
    reader.readAsText(file);
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) parseFile(file);
  };

  const handleDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragOver(false);
    const file = e.dataTransfer.files?.[0];
    if (file) parseFile(file);
  };

  const handleImport = async () => {
    if (!bundle) return;
    setImporting(true);
    try {
      const r = await importConfigs(bundle, resolution);
      setResult(r);
    } catch (e: any) {
      setParseError(e.message);
    } finally {
      setImporting(false);
    }
  };

  if (result) {
    return (
      <ImportResultModal
        result={result}
        onClose={() => { setResult(null); onImported(); }}
      />
    );
  }

  const configCount = (bundle as any)?.count ?? 0;

  return (
    <div style={s.importPanel}>
      <div style={s.importHeader}>
        Import Configs
        <button style={s.closeBtn} onClick={onCancel}>✕</button>
      </div>

      {/* Drop zone */}
      <div
        style={{ ...s.dropZone, borderColor: dragOver ? "#60a5fa" : "#334155" }}
        onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
        onDragLeave={() => setDragOver(false)}
        onDrop={handleDrop}
        onClick={() => fileRef.current?.click()}
      >
        <input
          ref={fileRef}
          type="file"
          accept=".json"
          style={{ display: "none" }}
          onChange={handleFileChange}
        />
        {bundle ? (
          <div style={{ textAlign: "center" }}>
            <div style={{ fontSize: 24, marginBottom: 6 }}>✓</div>
            <div style={{ color: "#f8fafc", fontWeight: 600, fontSize: 14 }}>{bundleName}</div>
            <div style={{ color: "#94a3b8", fontSize: 12, marginTop: 4 }}>
              {configCount} config{configCount !== 1 ? "s" : ""} ready to import
            </div>
          </div>
        ) : (
          <div style={{ textAlign: "center", color: "#64748b" }}>
            <div style={{ fontSize: 28, marginBottom: 8 }}>↑</div>
            <div style={{ fontSize: 14, marginBottom: 4 }}>Drop export file here</div>
            <div style={{ fontSize: 12 }}>or click to browse — accepts .json export bundles</div>
          </div>
        )}
      </div>

      {parseError && (
        <div style={{ background: "#7f1d1d", color: "#fca5a5", borderRadius: 6,
          padding: "8px 12px", fontSize: 12, marginTop: 8 }}>{parseError}</div>
      )}

      {/* Conflict resolution */}
      {bundle && (
        <div style={{ marginTop: 16 }}>
          <div style={{ fontSize: 12, fontWeight: 600, color: "#94a3b8",
            textTransform: "uppercase", letterSpacing: 0.4, marginBottom: 8 }}>
            If a config already exists…
          </div>
          <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            {(["skip", "overwrite", "rename"] as ConflictResolution[]).map((opt) => (
              <label key={opt} style={{ display: "flex", alignItems: "center",
                gap: 8, cursor: "pointer", fontSize: 13, color: resolution === opt ? "#f8fafc" : "#94a3b8" }}>
                <input
                  type="radio"
                  name="resolution"
                  value={opt}
                  checked={resolution === opt}
                  onChange={() => setResolution(opt)}
                  style={{ accentColor: "#3b82f6" }}
                />
                <span>
                  {opt === "skip"      && <><b>Skip</b> — leave the existing config untouched</>}
                  {opt === "overwrite" && <><b>Overwrite</b> — replace the existing config</>}
                  {opt === "rename"    && <><b>Rename</b> — import as a new config with a suffix (e.g. _2)</>}
                </span>
              </label>
            ))}
          </div>
        </div>
      )}

      <div style={{ display: "flex", gap: 8, marginTop: 16 }}>
        <button
          style={{ ...s.primaryBtn, flex: 1, opacity: !bundle || importing ? 0.6 : 1 }}
          onClick={handleImport}
          disabled={!bundle || importing}
        >
          {importing ? "Importing…" : `Import ${configCount > 0 ? configCount + " Config" + (configCount !== 1 ? "s" : "") : ""}`}
        </button>
        <button style={s.cancelBtn} onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Main component
// ---------------------------------------------------------------------------

const ConfigManager: React.FC<Props> = ({ onEdit, onProfile }) => {
  const [configs, setConfigs]         = useState<ConfigSummary[]>([]);
  const [loading, setLoading]         = useState(true);
  const [search, setSearch]           = useState("");
  const [deleting, setDeleting]       = useState<string | null>(null);
  const [error, setError]             = useState<string | null>(null);
  const [exporting, setExporting]     = useState<string | null>(null); // config name or "all"
  const [showImport, setShowImport]   = useState(false);
  const [selectedNames, setSelected]  = useState<Set<string>>(new Set());
  const [selectMode, setSelectMode]   = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setConfigs(await listConfigs());
      setError(null);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const handleDelete = async (name: string) => {
    if (!confirm(`Delete generator "${name}"? This cannot be undone.`)) return;
    setDeleting(name);
    try {
      await deleteConfig(name);
      await load();
    } catch (e: any) {
      alert(`Delete failed: ${e.message}`);
    } finally {
      setDeleting(null);
    }
  };

  const handleExportOne = async (name: string) => {
    setExporting(name);
    try {
      await exportConfigs([name]);
    } catch (e: any) {
      alert(`Export failed: ${e.message}`);
    } finally {
      setExporting(null);
    }
  };

  const handleExportSelected = async () => {
    const names = [...selectedNames];
    if (!names.length) return;
    setExporting("selected");
    try {
      await exportConfigs(names);
    } catch (e: any) {
      alert(`Export failed: ${e.message}`);
    } finally {
      setExporting(null);
      setSelectMode(false);
      setSelected(new Set());
    }
  };

  const handleExportAll = async () => {
    setExporting("all");
    try {
      await exportConfigs();
    } catch (e: any) {
      alert(`Export failed: ${e.message}`);
    } finally {
      setExporting(null);
    }
  };

  const toggleSelect = (name: string) => {
    setSelected(prev => {
      const next = new Set(prev);
      next.has(name) ? next.delete(name) : next.add(name);
      return next;
    });
  };

  const filtered = configs.filter(
    (c) =>
      c.name.toLowerCase().includes(search.toLowerCase()) ||
      c.description.toLowerCase().includes(search.toLowerCase())
  );

  return (
    <div>
      {showImport && (
        <ImportPanel
          onImported={() => { setShowImport(false); load(); }}
          onCancel={() => setShowImport(false)}
        />
      )}

      {/* Header */}
      <div style={s.header}>
        <div>
          <h2 style={s.title}>Generator Configs</h2>
          <p style={s.subtitle}>
            Data source templates — profile a table to create one, then export it to share across instances.
          </p>
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", justifyContent: "flex-end" }}>
          <button style={s.profileBtn} onClick={onProfile}>
            Profile Table
          </button>
          <button
            style={s.importBtn}
            onClick={() => setShowImport(true)}
          >
            ↑ Import
          </button>
          {selectMode ? (
            <>
              <button
                style={{ ...s.exportBtn, opacity: selectedNames.size === 0 || exporting ? 0.6 : 1 }}
                onClick={handleExportSelected}
                disabled={selectedNames.size === 0 || !!exporting}
              >
                {exporting === "selected"
                  ? "Exporting…"
                  : `↓ Export ${selectedNames.size > 0 ? `(${selectedNames.size})` : ""}`}
              </button>
              <button style={s.cancelBtn} onClick={() => { setSelectMode(false); setSelected(new Set()); }}>
                Cancel
              </button>
            </>
          ) : (
            <>
              <button
                style={{ ...s.exportBtn, opacity: exporting === "all" ? 0.6 : 1 }}
                onClick={handleExportAll}
                disabled={!!exporting}
              >
                {exporting === "all" ? "Exporting…" : "↓ Export All"}
              </button>
              <button style={s.selectBtn} onClick={() => setSelectMode(true)} disabled={!!exporting}>
                Select
              </button>
            </>
          )}
          <button style={s.newBtn} onClick={() => onEdit("", true)}>
            + New Config
          </button>
        </div>
      </div>

      {/* Select mode banner */}
      {selectMode && (
        <div style={s.selectBanner}>
          <span>Select configs to export. {selectedNames.size > 0 ? `${selectedNames.size} selected.` : "None selected yet."}</span>
          <button style={{ ...s.cancelBtn, padding: "4px 12px", fontSize: 12 }}
            onClick={() => { setSelectMode(false); setSelected(new Set()); }}>
            Cancel selection
          </button>
        </div>
      )}

      {/* Search */}
      <input
        style={s.search}
        placeholder="Search configs..."
        value={search}
        onChange={(e) => setSearch(e.target.value)}
      />

      {/* Error */}
      {error && <div style={s.errorBanner}>{error}</div>}

      {/* Loading */}
      {loading && <div style={s.empty}>Loading configs...</div>}

      {/* Empty */}
      {!loading && filtered.length === 0 && (
        <div style={s.empty}>
          {search ? "No configs match your search." : "No configs found."}
        </div>
      )}

      {/* Grid */}
      <div style={s.grid}>
        {filtered.map((cfg) => {
          const tag        = getDomainTag(cfg.name);
          const isDeleting = deleting === cfg.name;
          const isSelected = selectedNames.has(cfg.name);
          const isExporting = exporting === cfg.name;

          return (
            <div
              key={cfg.name}
              style={{
                ...s.card,
                borderColor: isSelected ? "#3b82f6" : "#334155",
                cursor: selectMode ? "pointer" : undefined,
              }}
              onClick={selectMode ? () => toggleSelect(cfg.name) : undefined}
            >
              {/* Selection indicator */}
              {selectMode && (
                <div style={{
                  position: "absolute" as any, top: 12, right: 12,
                  width: 18, height: 18, borderRadius: 4,
                  background: isSelected ? "#3b82f6" : "transparent",
                  border: `2px solid ${isSelected ? "#3b82f6" : "#475569"}`,
                  display: "flex", alignItems: "center", justifyContent: "center",
                  fontSize: 11, color: "#fff", fontWeight: 700,
                }}>
                  {isSelected && "✓"}
                </div>
              )}

              {/* Card header */}
              <div style={s.cardTop}>
                <span style={{ ...s.tag, background: tag.color }}>{tag.label}</span>
                <span style={s.filename}>{cfg.file}</span>
              </div>

              {/* Name + description */}
              <div style={s.cardName}>{cfg.name}</div>
              <div style={s.cardDesc}>
                {cfg.error
                  ? <span style={{ color: "#f87171" }}>⚠ {cfg.error}</span>
                  : cfg.description || <em style={{ color: "#64748b" }}>No description</em>}
              </div>

              {/* Stats */}
              {!cfg.error && (
                <div style={s.stats}>
                  <span style={s.stat}>{cfg.field_count} fields</span>
                  <span style={s.statDivider}>·</span>
                  <span style={s.stat}>{cfg.transform_count} transforms</span>
                  {cfg.config?.output_fields && (
                    <>
                      <span style={s.statDivider}>·</span>
                      <span style={s.stat}>{cfg.config.output_fields.length} output cols</span>
                    </>
                  )}
                </div>
              )}

              {/* Actions */}
              {!selectMode && (
                <div style={s.actions}>
                  <button style={s.editBtn} onClick={() => onEdit(cfg.name, false)}>
                    Edit
                  </button>
                  <button
                    style={{ ...s.exportCardBtn, opacity: isExporting ? 0.6 : 1 }}
                    onClick={() => handleExportOne(cfg.name)}
                    disabled={isExporting || !!exporting}
                    title="Export this config as a JSON bundle"
                  >
                    {isExporting ? "…" : "↓"}
                  </button>
                  <button
                    style={{ ...s.deleteBtn, opacity: isDeleting ? 0.5 : 1 }}
                    onClick={() => handleDelete(cfg.name)}
                    disabled={isDeleting}
                  >
                    {isDeleting ? "Deleting…" : "Delete"}
                  </button>
                </div>
              )}
            </div>
          );
        })}
      </div>

      {/* Footer */}
      {!loading && (
        <div style={s.count}>
          {filtered.length} of {configs.length} configs
          {search && ` matching "${search}"`}
          {configs.length > 0 && !selectMode && (
            <span style={{ marginLeft: 12 }}>
              <button style={s.linkBtn} onClick={handleExportAll} disabled={!!exporting}>
                {exporting === "all" ? "Exporting…" : "Export all as bundle"}
              </button>
            </span>
          )}
        </div>
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------

const s: Record<string, React.CSSProperties> = {
  header:    { display: "flex", justifyContent: "space-between", alignItems: "flex-start", marginBottom: 20, gap: 16 },
  title:     { margin: 0, fontSize: 22, fontWeight: 700, color: "#f8fafc" },
  subtitle:  { margin: "6px 0 0", fontSize: 13, color: "#94a3b8" },
  profileBtn: {
    background: "transparent", color: "#a78bfa", border: "1px solid #6d28d9",
    borderRadius: 8, padding: "10px 18px", cursor: "pointer", fontWeight: 600,
    fontSize: 14, whiteSpace: "nowrap", flexShrink: 0,
  },
  importBtn: {
    background: "transparent", color: "#34d399", border: "1px solid #065f46",
    borderRadius: 8, padding: "10px 16px", cursor: "pointer", fontWeight: 600,
    fontSize: 14, whiteSpace: "nowrap", flexShrink: 0,
  },
  exportBtn: {
    background: "transparent", color: "#60a5fa", border: "1px solid #1e40af",
    borderRadius: 8, padding: "10px 16px", cursor: "pointer", fontWeight: 600,
    fontSize: 14, whiteSpace: "nowrap", flexShrink: 0,
  },
  selectBtn: {
    background: "transparent", color: "#94a3b8", border: "1px solid #334155",
    borderRadius: 8, padding: "10px 14px", cursor: "pointer", fontWeight: 500,
    fontSize: 14, whiteSpace: "nowrap", flexShrink: 0,
  },
  newBtn: {
    background: "#3b82f6", color: "#fff", border: "none", borderRadius: 8,
    padding: "10px 20px", cursor: "pointer", fontWeight: 600, fontSize: 14,
    whiteSpace: "nowrap", flexShrink: 0,
  },
  cancelBtn: {
    background: "transparent", color: "#94a3b8", border: "1px solid #334155",
    borderRadius: 6, padding: "8px 16px", cursor: "pointer", fontWeight: 500, fontSize: 13,
  },
  selectBanner: {
    background: "#1e3a5f", border: "1px solid #1e40af", borderRadius: 8,
    padding: "10px 16px", fontSize: 13, color: "#93c5fd",
    display: "flex", justifyContent: "space-between", alignItems: "center",
    marginBottom: 16,
  },
  search: {
    width: "100%", boxSizing: "border-box", background: "#1e293b", border: "1px solid #334155",
    borderRadius: 8, color: "#e2e8f0", padding: "10px 16px", fontSize: 14,
    marginBottom: 24, outline: "none",
  },
  errorBanner: { background: "#7f1d1d", color: "#fca5a5", borderRadius: 8, padding: "10px 16px", marginBottom: 16, fontSize: 13 },
  empty:       { color: "#64748b", textAlign: "center", padding: "48px 0", fontSize: 14 },
  grid: {
    display: "grid",
    gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))",
    gap: 16,
  },
  card: {
    background: "#1e293b", border: "1px solid #334155", borderRadius: 12,
    padding: 20, display: "flex", flexDirection: "column", gap: 8,
    position: "relative" as any, transition: "border-color 0.15s",
  },
  cardTop:    { display: "flex", justifyContent: "space-between", alignItems: "center" },
  tag:        { color: "#fff", borderRadius: 4, padding: "2px 8px", fontSize: 11, fontWeight: 700 },
  filename:   { color: "#475569", fontSize: 11, fontFamily: "monospace" },
  cardName:   { fontSize: 16, fontWeight: 700, color: "#f1f5f9" },
  cardDesc:   { fontSize: 13, color: "#94a3b8", lineHeight: 1.5, minHeight: 36 },
  stats:      { display: "flex", gap: 4, alignItems: "center", marginTop: 4 },
  stat:       { fontSize: 12, color: "#64748b" },
  statDivider:{ color: "#334155", fontSize: 12 },
  actions:    { display: "flex", gap: 6, marginTop: 8 },
  editBtn: {
    flex: 1, background: "#334155", color: "#e2e8f0", border: "none", borderRadius: 6,
    padding: "8px 0", cursor: "pointer", fontWeight: 500, fontSize: 13,
  },
  exportCardBtn: {
    background: "transparent", color: "#60a5fa", border: "1px solid #1e40af",
    borderRadius: 6, padding: "8px 10px", cursor: "pointer", fontSize: 14, fontWeight: 700,
  },
  deleteBtn: {
    background: "transparent", color: "#f87171", border: "1px solid #7f1d1d",
    borderRadius: 6, padding: "8px 14px", cursor: "pointer", fontWeight: 500, fontSize: 13,
  },
  count:   { marginTop: 24, fontSize: 12, color: "#475569", textAlign: "right" },
  linkBtn: {
    background: "none", border: "none", color: "#60a5fa", cursor: "pointer",
    fontSize: 12, padding: 0, textDecoration: "underline",
  },

  // Import panel
  importPanel: {
    background: "#1e293b", border: "1px solid #334155", borderRadius: 12,
    padding: 24, marginBottom: 24,
  },
  importHeader: {
    fontSize: 16, fontWeight: 700, color: "#f8fafc",
    display: "flex", justifyContent: "space-between", alignItems: "center",
    marginBottom: 16,
  },
  dropZone: {
    border: "2px dashed #334155", borderRadius: 8, padding: "32px 24px",
    cursor: "pointer", transition: "border-color 0.15s",
    display: "flex", alignItems: "center", justifyContent: "center",
  },
  closeBtn: {
    background: "transparent", border: "none", color: "#64748b",
    cursor: "pointer", fontSize: 16, padding: "2px 6px",
  },
  primaryBtn: {
    background: "#3b82f6", color: "#fff", border: "none", borderRadius: 6,
    padding: "10px 24px", fontSize: 14, fontWeight: 600, cursor: "pointer",
  },

  // Modal
  overlay: {
    position: "fixed" as any, inset: 0, background: "rgba(0,0,0,0.6)",
    display: "flex", alignItems: "center", justifyContent: "center", zIndex: 1000,
  },
  modal: {
    background: "#1e293b", border: "1px solid #334155", borderRadius: 12,
    width: "min(520px, 95vw)", maxHeight: "80vh", display: "flex", flexDirection: "column",
  },
  modalHeader: {
    padding: "16px 20px", fontWeight: 700, fontSize: 16, color: "#f8fafc",
    borderBottom: "1px solid #334155",
    display: "flex", justifyContent: "space-between", alignItems: "center",
  },
  modalBody: {
    padding: "20px", overflow: "auto", flex: 1,
  },
  modalFooter: {
    padding: "12px 20px", borderTop: "1px solid #334155", display: "flex", justifyContent: "flex-end",
  },
};

export default ConfigManager;

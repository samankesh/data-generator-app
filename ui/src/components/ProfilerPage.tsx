import React, { useState } from "react";
import type { ColumnProfile, ProfileResult } from "../types";
import { profileTable, createConfig } from "../api/client";

interface Props {
  onSaved: (name: string) => void;
  onBack: () => void;
}

const DIST_COLORS: Record<string, string> = {
  normal:             "#60a5fa",
  lognormal:          "#34d399",
  uniform:            "#a78bfa",
  exponential:        "#f97316",
  bernoulli:          "#fbbf24",
  categorical:        "#e879f9",
  uuid:               "#94a3b8",
  timestamp_sequence: "#f472b6",
  constant:           "#475569",
};

const GEN_TYPE_COLORS: Record<string, string> = {
  int:       "#60a5fa",
  float:     "#34d399",
  boolean:   "#fbbf24",
  string:    "#a78bfa",
  timestamp: "#f472b6",
};

const ProfilerPage: React.FC<Props> = ({ onSaved, onBack }) => {
  const [table, setTable]         = useState("");
  const [sampleSize, setSample]   = useState(50_000);
  const [profiling, setProfiling] = useState(false);
  const [result, setResult]       = useState<ProfileResult | null>(null);
  const [configName, setConfigName] = useState("");
  const [saving, setSaving]       = useState(false);
  const [error, setError]         = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);

  const handleProfile = async () => {
    if (!table.trim()) return;
    setProfiling(true);
    setResult(null);
    setError(null);
    try {
      const r = await profileTable(table.trim(), sampleSize);
      setResult(r);
      setConfigName(r.config.name);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setProfiling(false);
    }
  };

  const handleSave = async () => {
    if (!result) return;
    setSaving(true);
    setSaveError(null);
    try {
      const cfg = { ...result.config, name: configName.trim() || result.config.name };
      await createConfig(cfg);
      onSaved(cfg.name);
    } catch (e: any) {
      setSaveError(e.message);
    } finally {
      setSaving(false);
    }
  };

  return (
    <div>
      <button style={s.backBtn} onClick={onBack}>
        &larr; Back to configs
      </button>

      <h2 style={s.title}>Profile Table</h2>
      <p style={s.subtitle}>
        Analyze an existing Unity Catalog table and generate a matching data generator config.
        Column statistics drive automatic distribution selection.
      </p>

      {/* Input panel */}
      <div style={s.inputPanel}>
        <div style={s.inputRow}>
          <div style={{ flex: 1 }}>
            <label style={s.label}>Table Name</label>
            <input
              style={s.input}
              value={table}
              onChange={(e) => setTable(e.target.value)}
              placeholder="catalog.schema.table_name"
              onKeyDown={(e) => e.key === "Enter" && handleProfile()}
            />
          </div>
          <div style={{ width: 140 }}>
            <label style={s.label}>Sample Size</label>
            <input
              type="number"
              style={s.input}
              value={sampleSize}
              min={1000}
              max={500_000}
              step={10_000}
              onChange={(e) => setSample(parseInt(e.target.value) || 50_000)}
            />
          </div>
          <div style={s.profileBtnWrapper}>
            <button
              style={{ ...s.profileBtn, opacity: profiling || !table.trim() ? 0.6 : 1 }}
              onClick={handleProfile}
              disabled={profiling || !table.trim()}
            >
              {profiling ? "Profiling…" : "Profile Table"}
            </button>
          </div>
        </div>

        {profiling && (
          <div style={s.profilingStatus}>
            Connecting to Databricks and running column statistics…
            <span style={s.spinner} />
          </div>
        )}

        {error && <div style={s.errorBanner}>{error}</div>}
      </div>

      {/* Results */}
      {result && (
        <>
          {/* Summary bar */}
          <div style={s.summaryBar}>
            <SummaryChip label="Table"    value={result.table} />
            <SummaryChip label="Rows"     value={result.row_count.toLocaleString()} />
            <SummaryChip label="Sampled"  value={result.sampled_rows.toLocaleString()} />
            <SummaryChip label="Columns"  value={result.columns.filter(c => !c.skipped).length.toString()} />
            {result.columns.filter(c => c.skipped).length > 0 && (
              <SummaryChip
                label="Skipped"
                value={result.columns.filter(c => c.skipped).length.toString()}
                dim
              />
            )}
          </div>

          {/* Warnings */}
          {result.warnings.map((w, i) => (
            <div key={i} style={s.warning}>{w}</div>
          ))}

          {/* Column cards grid */}
          <div style={s.columnGrid}>
            {result.columns.map((col) => (
              <ColumnCard key={col.name} col={col} />
            ))}
          </div>

          {/* Save panel */}
          <div style={s.savePanel}>
            <div style={s.savePanelTitle}>Save as Generator Config</div>
            <p style={s.savePanelSub}>
              {result.columns.filter(c => !c.skipped).length} fields ready.
              This config can be used immediately to create jobs.
            </p>
            <div style={{ display: "flex", gap: 12, alignItems: "flex-end" }}>
              <div>
                <label style={s.label}>Config Name</label>
                <input
                  style={{ ...s.input, minWidth: 260 }}
                  value={configName}
                  onChange={(e) => setConfigName(e.target.value)}
                  placeholder="my_table_profile"
                />
              </div>
              <button
                style={{ ...s.saveBtn, opacity: saving ? 0.6 : 1 }}
                onClick={handleSave}
                disabled={saving || !configName.trim()}
              >
                {saving ? "Saving…" : "Save Config"}
              </button>
            </div>
            {saveError && <div style={s.errorBanner}>{saveError}</div>}
          </div>
        </>
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Column card
// ---------------------------------------------------------------------------

const ColumnCard: React.FC<{ col: ColumnProfile }> = ({ col }) => {
  if (col.skipped) {
    return (
      <div style={{ ...s.colCard, opacity: 0.45, borderStyle: "dashed" }}>
        <div style={s.colCardHeader}>
          <span style={s.colName}>{col.name}</span>
          <span style={{ ...s.typeBadge, background: "#334155", color: "#64748b" }}>
            {col.databricks_type}
          </span>
        </div>
        <div style={{ fontSize: 11, color: "#64748b", marginTop: 4 }}>
          Skipped — {col.skip_reason}
        </div>
      </div>
    );
  }

  const dist = col.distribution;
  const distColor = DIST_COLORS[dist?.type ?? ""] ?? "#64748b";
  const genColor  = GEN_TYPE_COLORS[col.generator_type ?? ""] ?? "#64748b";

  return (
    <div style={s.colCard}>
      {/* Header */}
      <div style={s.colCardHeader}>
        <span style={s.colName}>{col.name}</span>
        <span style={{ ...s.typeBadge, background: genColor + "33", color: genColor, border: `1px solid ${genColor}44` }}>
          {col.databricks_type}
        </span>
      </div>

      {/* Inferred distribution */}
      {dist && (
        <div style={s.distRow}>
          <span style={{ ...s.distBadge, background: distColor }}>
            {dist.type}
          </span>
          <span style={s.distParams}>
            {formatParams(dist.params)}
          </span>
        </div>
      )}

      {/* Stats */}
      <div style={s.statsGrid}>
        {renderStats(col)}
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function formatParams(params: Record<string, any>): string {
  const entries = Object.entries(params).slice(0, 3);
  return entries
    .map(([k, v]) => {
      if (Array.isArray(v)) return `${k}: [${v.slice(0, 3).join(", ")}${v.length > 3 ? "…" : ""}]`;
      if (typeof v === "number") return `${k}: ${Number(v.toFixed(4))}`;
      return `${k}: ${v}`;
    })
    .join("  ·  ");
}

function renderStats(col: ColumnProfile): React.ReactNode[] {
  const s2 = col.stats;
  const items: React.ReactNode[] = [];

  const add = (label: string, value: string | number | null | undefined) => {
    if (value === null || value === undefined) return;
    const v = typeof value === "number"
      ? Number.isInteger(value) ? value.toLocaleString() : value.toFixed(4)
      : value;
    items.push(
      <div key={label} style={statItem}>
        <span style={statLabel}>{label}</span>
        <span style={statValue}>{v}</span>
      </div>
    );
  };

  const genType = col.generator_type;
  if (genType === "int" || genType === "float") {
    add("min",  s2.min);
    add("max",  s2.max);
    add("mean", s2.mean);
    add("std",  s2.std);
    add("p50",  s2.p50);
  } else if (genType === "boolean") {
    const pct = s2.cnt > 0 ? ((s2.true_cnt / s2.cnt) * 100).toFixed(1) : "?";
    add("true %", pct + "%");
    add("count", s2.cnt);
  } else if (genType === "string") {
    add("distinct", s2.distinct_count);
    const cats = s2.top_categories?.length ?? 0;
    if (cats > 0) add("top cats", cats);
  } else if (genType === "timestamp") {
    // show epoch offsets as human dates
    if (s2.min_epoch != null) {
      add("min", new Date(s2.min_epoch * 1000).toLocaleDateString());
    }
    if (s2.max_epoch != null) {
      add("max", new Date(s2.max_epoch * 1000).toLocaleDateString());
    }
    add("count", s2.cnt);
  }

  return items;
}

const statItem: React.CSSProperties = { display: "flex", flexDirection: "column", gap: 1 };
const statLabel: React.CSSProperties = { fontSize: 9, color: "#475569", textTransform: "uppercase", letterSpacing: 0.5 };
const statValue: React.CSSProperties = { fontSize: 12, color: "#cbd5e1", fontFamily: "monospace" };

const SummaryChip: React.FC<{ label: string; value: string; dim?: boolean }> = ({ label, value, dim }) => (
  <div style={{ ...s.chip, opacity: dim ? 0.5 : 1 }}>
    <span style={s.chipLabel}>{label}</span>
    <span style={s.chipValue}>{value}</span>
  </div>
);

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------

const s: Record<string, React.CSSProperties> = {
  backBtn: { background: "transparent", border: "none", color: "#94a3b8", cursor: "pointer", fontSize: 13, padding: 0, marginBottom: 16 },
  title: { fontSize: 22, fontWeight: 700, margin: 0, color: "#f8fafc" },
  subtitle: { color: "#94a3b8", margin: "6px 0 20px", fontSize: 14, maxWidth: 600 },
  inputPanel: {
    background: "#1e293b",
    border: "1px solid #334155",
    borderRadius: 10,
    padding: 20,
    marginBottom: 24,
  },
  inputRow: { display: "flex", gap: 12, alignItems: "flex-end", flexWrap: "wrap" },
  label: { display: "block", fontSize: 12, fontWeight: 600, color: "#94a3b8", marginBottom: 6, textTransform: "uppercase", letterSpacing: 0.4 },
  input: {
    background: "#0f172a",
    color: "#e2e8f0",
    border: "1px solid #334155",
    borderRadius: 6,
    padding: "10px 14px",
    fontSize: 14,
    width: "100%",
    boxSizing: "border-box",
  },
  profileBtnWrapper: { paddingBottom: 0, flexShrink: 0 },
  profileBtn: {
    background: "#3b82f6",
    color: "#fff",
    border: "none",
    borderRadius: 6,
    padding: "10px 24px",
    fontSize: 14,
    fontWeight: 600,
    cursor: "pointer",
    height: 42,
    whiteSpace: "nowrap",
  },
  profilingStatus: {
    marginTop: 12,
    fontSize: 13,
    color: "#60a5fa",
    display: "flex",
    alignItems: "center",
    gap: 8,
  },
  spinner: {
    display: "inline-block",
    width: 14,
    height: 14,
    border: "2px solid #334155",
    borderTop: "2px solid #60a5fa",
    borderRadius: "50%",
    animation: "spin 0.8s linear infinite",
  },
  errorBanner: { background: "#7f1d1d", color: "#fca5a5", borderRadius: 6, padding: "10px 16px", marginTop: 12, fontSize: 13 },
  warning: { background: "#422006", color: "#fde68a", borderRadius: 6, padding: "8px 14px", marginBottom: 8, fontSize: 12 },
  summaryBar: { display: "flex", gap: 12, flexWrap: "wrap", marginBottom: 16 },
  chip: {
    background: "#1e293b",
    border: "1px solid #334155",
    borderRadius: 8,
    padding: "8px 14px",
    display: "flex",
    flexDirection: "column",
    gap: 2,
    minWidth: 80,
  },
  chipLabel: { fontSize: 10, color: "#64748b", textTransform: "uppercase", letterSpacing: 0.5, fontWeight: 600 },
  chipValue: { fontSize: 15, color: "#f8fafc", fontWeight: 700 },
  columnGrid: {
    display: "grid",
    gridTemplateColumns: "repeat(auto-fill, minmax(260px, 1fr))",
    gap: 12,
    marginBottom: 28,
  },
  colCard: {
    background: "#1e293b",
    border: "1px solid #334155",
    borderRadius: 8,
    padding: 14,
    display: "flex",
    flexDirection: "column",
    gap: 8,
  },
  colCardHeader: { display: "flex", alignItems: "center", gap: 8, justifyContent: "space-between" },
  colName: { fontWeight: 600, fontSize: 13, color: "#f8fafc", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", flex: 1 },
  typeBadge: { fontSize: 10, fontWeight: 600, padding: "2px 7px", borderRadius: 4, whiteSpace: "nowrap", flexShrink: 0 },
  distRow: { display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" },
  distBadge: { color: "#0f172a", fontSize: 11, fontWeight: 700, padding: "2px 8px", borderRadius: 4 },
  distParams: { fontSize: 11, color: "#64748b", fontFamily: "monospace", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" },
  statsGrid: { display: "flex", flexWrap: "wrap", gap: 10, marginTop: 2 },
  savePanel: {
    background: "#1e293b",
    border: "1px solid #334155",
    borderRadius: 10,
    padding: 24,
  },
  savePanelTitle: { fontSize: 16, fontWeight: 700, color: "#f8fafc", marginBottom: 4 },
  savePanelSub: { fontSize: 13, color: "#94a3b8", marginBottom: 16 },
  saveBtn: {
    background: "#22c55e",
    color: "#fff",
    border: "none",
    borderRadius: 6,
    padding: "10px 28px",
    fontSize: 14,
    fontWeight: 600,
    cursor: "pointer",
    whiteSpace: "nowrap",
    height: 42,
  },
};

export default ProfilerPage;

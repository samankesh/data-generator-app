import React from "react";
import type { FieldDistribution, FieldSchema } from "../types";

interface Props {
  field: FieldSchema;
  distribution: FieldDistribution;
  onChange: (dist: FieldDistribution) => void;
  onReset: () => void;
}

const DIST_TYPES = [
  "normal",
  "lognormal",
  "uniform",
  "exponential",
  "poisson",
  "bernoulli",
  "categorical",
  "constant",
  "uuid",
  "timestamp_sequence",
];

const TYPE_COLORS: Record<string, string> = {
  string: "#a78bfa",
  int: "#60a5fa",
  float: "#34d399",
  boolean: "#fbbf24",
  timestamp: "#f472b6",
};

const DistributionEditor: React.FC<Props> = ({ field, distribution, onChange, onReset }) => {
  const setParam = (key: string, value: any) => {
    onChange({
      ...distribution,
      params: { ...distribution.params, [key]: value },
    });
  };

  const setType = (type: string) => {
    // Reset params when switching distribution type
    const defaults: Record<string, Record<string, any>> = {
      normal: { mean: 0, std: 1 },
      lognormal: { mean: 0, sigma: 1, shift: 0 },
      uniform: { min: 0, max: 1 },
      exponential: { scale: 1 },
      poisson: { lambda: 1 },
      bernoulli: { p: 0.5 },
      categorical: { categories: ["a", "b"], weights: [50, 50] },
      constant: { value: "" },
      uuid: {},
      timestamp_sequence: { start_offset_seconds: 3600, freq_seconds: 1, jitter_seconds: 0 },
    };
    onChange({ type, params: defaults[type] || {} });
  };

  const p = distribution.params;

  return (
    <div style={styles.row}>
      <div style={styles.fieldInfo}>
        <span style={styles.fieldName}>{field.name}</span>
        <span style={{ ...styles.typeBadge, background: TYPE_COLORS[field.type] || "#64748b" }}>
          {field.type}
        </span>
      </div>

      <div style={styles.controls}>
        <select
          style={styles.select}
          value={distribution.type}
          onChange={(e) => setType(e.target.value)}
        >
          {DIST_TYPES.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>

        <div style={styles.params}>
          {distribution.type === "normal" && (
            <>
              <ParamInput label="Mean" value={p.mean ?? 0} onChange={(v) => setParam("mean", v)} />
              <ParamInput label="Std" value={p.std ?? 1} onChange={(v) => setParam("std", v)} min={0.01} />
            </>
          )}
          {distribution.type === "lognormal" && (
            <>
              <ParamInput label="Mean" value={p.mean ?? 0} onChange={(v) => setParam("mean", v)} />
              <ParamInput label="Sigma" value={p.sigma ?? 1} onChange={(v) => setParam("sigma", v)} min={0.01} />
              <ParamInput label="Shift" value={p.shift ?? 0} onChange={(v) => setParam("shift", v)} />
            </>
          )}
          {distribution.type === "uniform" && (
            <>
              <ParamInput label="Min" value={p.min ?? 0} onChange={(v) => setParam("min", v)} />
              <ParamInput label="Max" value={p.max ?? 1} onChange={(v) => setParam("max", v)} />
            </>
          )}
          {distribution.type === "exponential" && (
            <ParamInput label="Scale" value={p.scale ?? 1} onChange={(v) => setParam("scale", v)} min={0.01} />
          )}
          {distribution.type === "poisson" && (
            <ParamInput label="Lambda" value={p.lambda ?? 1} onChange={(v) => setParam("lambda", v)} min={0.01} />
          )}
          {distribution.type === "bernoulli" && (
            <ParamInput
              label="Probability"
              value={p.p ?? 0.5}
              onChange={(v) => setParam("p", v)}
              min={0}
              max={1}
              step={0.01}
            />
          )}
          {distribution.type === "constant" && (
            <div style={styles.paramGroup}>
              <label style={styles.paramLabel}>Value</label>
              <input
                style={styles.textInput}
                value={p.value ?? ""}
                onChange={(e) => setParam("value", e.target.value)}
              />
            </div>
          )}
          {distribution.type === "categorical" && (
            <CategoricalEditor
              categories={p.categories || []}
              weights={p.weights || null}
              onChange={(cats, wts) => {
                onChange({
                  ...distribution,
                  params: { categories: cats, weights: wts },
                });
              }}
            />
          )}
          {distribution.type === "timestamp_sequence" && (
            <>
              <ParamInput
                label="Offset (s)"
                value={p.start_offset_seconds ?? 3600}
                onChange={(v) => setParam("start_offset_seconds", v)}
                min={0}
                step={1}
              />
              <ParamInput
                label="Freq (s)"
                value={p.freq_seconds ?? 1}
                onChange={(v) => setParam("freq_seconds", v)}
                min={0.1}
                step={0.1}
              />
              <ParamInput
                label="Jitter (s)"
                value={p.jitter_seconds ?? 0}
                onChange={(v) => setParam("jitter_seconds", v)}
                min={0}
                step={0.1}
              />
            </>
          )}
          {(distribution.type === "uuid") && (
            <span style={{ color: "#64748b", fontSize: 12 }}>No parameters</span>
          )}
        </div>

        <button style={styles.resetBtn} onClick={onReset} title="Reset to default">
          Reset
        </button>
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Param input (numeric)
// ---------------------------------------------------------------------------

const ParamInput: React.FC<{
  label: string;
  value: number;
  onChange: (v: number) => void;
  min?: number;
  max?: number;
  step?: number;
}> = ({ label, value, onChange, min, max, step = 0.1 }) => (
  <div style={styles.paramGroup}>
    <label style={styles.paramLabel}>{label}</label>
    <input
      type="number"
      style={styles.numInput}
      value={value}
      min={min}
      max={max}
      step={step}
      onChange={(e) => onChange(parseFloat(e.target.value) || 0)}
    />
  </div>
);

// ---------------------------------------------------------------------------
// Categorical editor (mini)
// ---------------------------------------------------------------------------

const CategoricalEditor: React.FC<{
  categories: string[];
  weights: number[] | null;
  onChange: (cats: string[], weights: number[] | null) => void;
}> = ({ categories, weights, onChange }) => {
  const displayed = categories.slice(0, 8); // show at most 8 for space
  const wts = weights || categories.map(() => 1);

  const updateCat = (i: number, val: string) => {
    const next = [...categories];
    next[i] = val;
    onChange(next, weights);
  };

  const updateWeight = (i: number, val: number) => {
    const next = [...wts];
    next[i] = val;
    onChange(categories, next);
  };

  const addCategory = () => {
    onChange([...categories, "new"], weights ? [...weights, 1] : null);
  };

  const removeCategory = (i: number) => {
    const nextCats = categories.filter((_, idx) => idx !== i);
    const nextWts = weights ? weights.filter((_, idx) => idx !== i) : null;
    onChange(nextCats, nextWts);
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 4, maxWidth: 320 }}>
      <div style={{ fontSize: 11, color: "#64748b" }}>
        {categories.length} categories{categories.length > 8 ? " (showing first 8)" : ""}
      </div>
      {displayed.map((cat, i) => (
        <div key={i} style={{ display: "flex", gap: 4, alignItems: "center" }}>
          <input
            style={{ ...styles.textInput, flex: 1, minWidth: 60 }}
            value={cat}
            onChange={(e) => updateCat(i, e.target.value)}
          />
          <input
            type="number"
            style={{ ...styles.numInput, width: 56 }}
            value={wts[i]}
            min={0}
            step={1}
            onChange={(e) => updateWeight(i, parseFloat(e.target.value) || 0)}
          />
          <button
            style={{ ...styles.resetBtn, padding: "2px 6px", fontSize: 11 }}
            onClick={() => removeCategory(i)}
          >
            x
          </button>
        </div>
      ))}
      <button
        style={{ ...styles.resetBtn, alignSelf: "flex-start", marginTop: 2 }}
        onClick={addCategory}
      >
        + Add
      </button>
    </div>
  );
};

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------

const styles: Record<string, React.CSSProperties> = {
  row: {
    background: "#1e293b",
    border: "1px solid #334155",
    borderRadius: 8,
    padding: 16,
    display: "flex",
    flexDirection: "column",
    gap: 10,
  },
  fieldInfo: { display: "flex", alignItems: "center", gap: 10 },
  fieldName: { fontWeight: 600, fontSize: 14, color: "#f8fafc" },
  typeBadge: {
    fontSize: 11,
    fontWeight: 600,
    padding: "2px 8px",
    borderRadius: 4,
    color: "#0f172a",
  },
  controls: { display: "flex", alignItems: "flex-start", gap: 12, flexWrap: "wrap" },
  select: {
    background: "#0f172a",
    color: "#e2e8f0",
    border: "1px solid #334155",
    borderRadius: 6,
    padding: "6px 10px",
    fontSize: 13,
    minWidth: 140,
  },
  params: { display: "flex", gap: 10, flexWrap: "wrap", alignItems: "flex-start", flex: 1 },
  paramGroup: { display: "flex", flexDirection: "column", gap: 2 },
  paramLabel: { fontSize: 11, color: "#64748b", fontWeight: 500 },
  numInput: {
    background: "#0f172a",
    color: "#e2e8f0",
    border: "1px solid #334155",
    borderRadius: 4,
    padding: "4px 8px",
    fontSize: 13,
    width: 80,
  },
  textInput: {
    background: "#0f172a",
    color: "#e2e8f0",
    border: "1px solid #334155",
    borderRadius: 4,
    padding: "4px 8px",
    fontSize: 13,
    width: 120,
  },
  resetBtn: {
    background: "transparent",
    border: "1px solid #334155",
    color: "#94a3b8",
    borderRadius: 4,
    padding: "4px 10px",
    cursor: "pointer",
    fontSize: 12,
    whiteSpace: "nowrap",
  },
};

export default DistributionEditor;

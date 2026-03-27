import React, { useEffect, useState } from "react";
import type {
  CorrelationType,
  FieldBinding,
  FieldSchema,
  GeneratorSchema,
  JobStatus,
} from "../types";
import { CORRELATION_TYPE_META } from "../types";
import { getGeneratorSchema } from "../api/client";

interface Props {
  /** Fields of the job being configured */
  fields: FieldSchema[];
  /** All existing jobs (for source job selection) */
  allJobs: JobStatus[];
  /** Current bindings state */
  bindings: Record<string, FieldBinding>;
  onChange: (bindings: Record<string, FieldBinding>) => void;
}

const BindingEditor: React.FC<Props> = ({ fields, allJobs, bindings, onChange }) => {
  // Cache of source job schemas keyed by generator name
  const [schemaCache, setSchemaCache] = useState<Record<string, GeneratorSchema>>({});

  const fetchSchema = async (generatorName: string) => {
    if (schemaCache[generatorName]) return;
    try {
      const schema = await getGeneratorSchema(generatorName);
      setSchemaCache((prev) => ({ ...prev, [generatorName]: schema }));
    } catch {
      // ignore — source field dropdown will be empty
    }
  };

  // Pre-fetch schemas for jobs that already have bindings
  useEffect(() => {
    Object.values(bindings).forEach((b) => {
      const srcJob = allJobs.find((j) => j.id === b.source_job_id);
      if (srcJob) fetchSchema(srcJob.generator_name);
    });
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const setBinding = (fieldName: string, binding: FieldBinding) => {
    onChange({ ...bindings, [fieldName]: binding });
  };

  const clearBinding = (fieldName: string) => {
    const next = { ...bindings };
    delete next[fieldName];
    onChange(next);
  };

  const setBindingParam = (fieldName: string, key: string, value: any) => {
    const b = bindings[fieldName];
    if (!b) return;
    setBinding(fieldName, { ...b, params: { ...b.params, [key]: value } });
  };

  // Jobs that can be used as correlation sources (exclude ZeroMQ — no read-back)
  const eligibleJobs = allJobs.filter((j) => j.sink?.type !== "zeromq");

  return (
    <div style={styles.container}>
      <div style={styles.intro}>
        Optionally link fields to an existing job's output for correlated generation.
        Fields without a binding generate independently.
      </div>

      {fields.map((field) => {
        const binding = bindings[field.name];
        const srcJob = binding ? allJobs.find((j) => j.id === binding.source_job_id) : null;
        const srcSchema = srcJob ? schemaCache[srcJob.generator_name] : null;
        const bound = !!binding;

        return (
          <div key={field.name} style={{ ...styles.row, borderColor: bound ? "#3b82f6" : "#334155" }}>
            {/* Field header */}
            <div style={styles.fieldHeader}>
              <span style={styles.fieldName}>{field.name}</span>
              <span style={{ ...styles.typeBadge, background: TYPE_COLORS[field.type] || "#64748b" }}>
                {field.type}
              </span>
              <div style={{ flex: 1 }} />
              <label style={styles.toggleLabel}>
                <input
                  type="checkbox"
                  checked={bound}
                  style={{ marginRight: 6 }}
                  onChange={(e) => {
                    if (e.target.checked) {
                      const firstJob = eligibleJobs[0];
                      if (!firstJob) return;
                      fetchSchema(firstJob.generator_name);
                      setBinding(field.name, {
                        source_job_id: firstJob.id,
                        source_field: "",
                        correlation_type: "shared_pool",
                        params: {},
                      });
                    } else {
                      clearBinding(field.name);
                    }
                  }}
                />
                Link to job
              </label>
            </div>

            {/* Binding controls */}
            {bound && binding && (
              <div style={styles.controls}>
                {/* Source job */}
                <div style={styles.controlGroup}>
                  <label style={styles.controlLabel}>Source Job</label>
                  <select
                    style={styles.select}
                    value={binding.source_job_id}
                    onChange={(e) => {
                      const j = allJobs.find((j) => j.id === e.target.value);
                      if (j) fetchSchema(j.generator_name);
                      setBinding(field.name, {
                        ...binding,
                        source_job_id: e.target.value,
                        source_field: "",
                      });
                    }}
                  >
                    {eligibleJobs.length === 0 && (
                      <option value="">No eligible jobs</option>
                    )}
                    {eligibleJobs.map((j) => (
                      <option key={j.id} value={j.id}>
                        {j.name} ({j.generator_name})
                      </option>
                    ))}
                  </select>
                </div>

                {/* Source field */}
                <div style={styles.controlGroup}>
                  <label style={styles.controlLabel}>Source Field</label>
                  <select
                    style={styles.select}
                    value={binding.source_field}
                    onChange={(e) =>
                      setBinding(field.name, { ...binding, source_field: e.target.value })
                    }
                  >
                    <option value="">— select field —</option>
                    {srcSchema?.fields.map((f) => (
                      <option key={f.name} value={f.name}>
                        {f.name} ({f.type})
                      </option>
                    ))}
                    {!srcSchema && srcJob && (
                      <option value="" disabled>Loading…</option>
                    )}
                  </select>
                </div>

                {/* Correlation type */}
                <div style={styles.controlGroup}>
                  <label style={styles.controlLabel}>Correlation Type</label>
                  <select
                    style={styles.select}
                    value={binding.correlation_type}
                    onChange={(e) =>
                      setBinding(field.name, {
                        ...binding,
                        correlation_type: e.target.value as CorrelationType,
                        params: defaultParams(e.target.value as CorrelationType),
                      })
                    }
                  >
                    {(Object.keys(CORRELATION_TYPE_META) as CorrelationType[]).map((t) => (
                      <option key={t} value={t}>
                        {CORRELATION_TYPE_META[t].label}
                      </option>
                    ))}
                  </select>
                  <div style={styles.typeDesc}>
                    {CORRELATION_TYPE_META[binding.correlation_type]?.description}
                  </div>
                </div>

                {/* Type-specific params */}
                <CorrelationParams
                  type={binding.correlation_type}
                  params={binding.params}
                  onChange={(key, val) => setBindingParam(field.name, key, val)}
                />
              </div>
            )}
          </div>
        );
      })}

      {fields.length === 0 && (
        <div style={styles.empty}>No fields available.</div>
      )}
    </div>
  );
};

// ---------------------------------------------------------------------------
// Per-type param editors
// ---------------------------------------------------------------------------

const CorrelationParams: React.FC<{
  type: CorrelationType;
  params: Record<string, any>;
  onChange: (key: string, val: any) => void;
}> = ({ type, params, onChange }) => {
  if (type === "shared_pool") {
    return (
      <div style={styles.paramsRow}>
        <NumParam
          label="Pool Size"
          hint="Max distinct values to cache"
          value={params.pool_size ?? 1000}
          min={10}
          step={100}
          onChange={(v) => onChange("pool_size", v)}
        />
        <NumParam
          label="Refresh (batches)"
          hint="Re-query source every N batches"
          value={params.refresh_interval_batches ?? 10}
          min={1}
          step={1}
          onChange={(v) => onChange("refresh_interval_batches", v)}
        />
      </div>
    );
  }

  if (type === "statistical") {
    return (
      <div style={styles.paramsRow}>
        <NumParam
          label="Coefficient"
          hint="Pearson correlation target (−1 to 1)"
          value={params.coefficient ?? 0.8}
          min={-1}
          max={1}
          step={0.05}
          onChange={(v) => onChange("coefficient", v)}
        />
      </div>
    );
  }

  if (type === "time_signal") {
    return (
      <div style={styles.paramsRow}>
        <NumParam
          label="Baseline rows/min"
          hint="0 = auto-derive from source config"
          value={params.baseline_rows_per_min ?? 0}
          min={0}
          step={10}
          onChange={(v) => onChange("baseline_rows_per_min", v)}
        />
        <NumParam
          label="Min multiplier"
          hint="Floor on batch-size scaling"
          value={params.min_multiplier ?? 0.1}
          min={0.01}
          step={0.1}
          onChange={(v) => onChange("min_multiplier", v)}
        />
        <NumParam
          label="Max multiplier"
          hint="Ceiling on batch-size scaling"
          value={params.max_multiplier ?? 10}
          min={1}
          step={1}
          onChange={(v) => onChange("max_multiplier", v)}
        />
      </div>
    );
  }

  if (type === "causal") {
    return (
      <div style={styles.paramsRow}>
        <NumParam
          label="Lookback rows"
          hint="How many recent source rows to sample from"
          value={params.lookback_rows ?? 1000}
          min={10}
          step={100}
          onChange={(v) => onChange("lookback_rows", v)}
        />
      </div>
    );
  }

  return null;
};

const NumParam: React.FC<{
  label: string;
  hint: string;
  value: number;
  min?: number;
  max?: number;
  step?: number;
  onChange: (v: number) => void;
}> = ({ label, hint, value, min, max, step = 1, onChange }) => (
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
    <div style={styles.paramHint}>{hint}</div>
  </div>
);

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

function defaultParams(type: CorrelationType): Record<string, any> {
  switch (type) {
    case "shared_pool":   return { pool_size: 1000, refresh_interval_batches: 10 };
    case "statistical":   return { coefficient: 0.8 };
    case "time_signal":   return { baseline_rows_per_min: 0, min_multiplier: 0.1, max_multiplier: 10 };
    case "causal":        return { lookback_rows: 1000 };
    default:              return {};
  }
}

const TYPE_COLORS: Record<string, string> = {
  string:    "#a78bfa",
  int:       "#60a5fa",
  float:     "#34d399",
  boolean:   "#fbbf24",
  timestamp: "#f472b6",
};

// ---------------------------------------------------------------------------
// Styles
// ---------------------------------------------------------------------------

const styles: Record<string, React.CSSProperties> = {
  container: { display: "flex", flexDirection: "column", gap: 12 },
  intro: { fontSize: 13, color: "#94a3b8", marginBottom: 4 },
  row: {
    background: "#1e293b",
    border: "1px solid #334155",
    borderRadius: 8,
    padding: 16,
    display: "flex",
    flexDirection: "column",
    gap: 12,
    transition: "border-color 0.15s",
  },
  fieldHeader: { display: "flex", alignItems: "center", gap: 10 },
  fieldName: { fontWeight: 600, fontSize: 14, color: "#f8fafc" },
  typeBadge: {
    fontSize: 11,
    fontWeight: 600,
    padding: "2px 8px",
    borderRadius: 4,
    color: "#0f172a",
  },
  toggleLabel: {
    display: "flex",
    alignItems: "center",
    fontSize: 13,
    color: "#94a3b8",
    cursor: "pointer",
    fontWeight: 500,
  },
  controls: {
    display: "flex",
    flexWrap: "wrap",
    gap: 16,
    paddingTop: 4,
  },
  controlGroup: { display: "flex", flexDirection: "column", gap: 4, minWidth: 160 },
  controlLabel: { fontSize: 11, color: "#64748b", fontWeight: 600, textTransform: "uppercase" as const, letterSpacing: 0.4 },
  select: {
    background: "#0f172a",
    color: "#e2e8f0",
    border: "1px solid #334155",
    borderRadius: 6,
    padding: "6px 10px",
    fontSize: 13,
    minWidth: 160,
  },
  typeDesc: { fontSize: 11, color: "#64748b", marginTop: 4, maxWidth: 300, lineHeight: 1.4 },
  paramsRow: { display: "flex", flexWrap: "wrap", gap: 12, alignItems: "flex-start" },
  paramGroup: { display: "flex", flexDirection: "column", gap: 2 },
  paramLabel: { fontSize: 11, color: "#64748b", fontWeight: 500 },
  numInput: {
    background: "#0f172a",
    color: "#e2e8f0",
    border: "1px solid #334155",
    borderRadius: 4,
    padding: "4px 8px",
    fontSize: 13,
    width: 90,
  },
  paramHint: { fontSize: 10, color: "#475569", marginTop: 1 },
  empty: { color: "#64748b", fontSize: 13 },
};

export default BindingEditor;

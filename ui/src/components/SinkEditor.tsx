/**
 * SinkEditor — sink type selector + dynamic parameter fields.
 * Rendered inside JobConfig Step 1.
 */
import React, { useEffect, useState } from "react";
import type { SinkConfig, SinkSchema } from "../types";
import { defaultSink } from "../types";
import { getSinkSchema } from "../api/client";

interface Props {
  sink: SinkConfig;
  onChange: (sink: SinkConfig) => void;
}

const SINK_ORDER = ["delta", "file", "zeromq"];

const SINK_COLORS: Record<string, { border: string; badge: string; text: string }> = {
  delta:  { border: "#3b82f6", badge: "#1d4ed8", text: "#93c5fd" },
  file:   { border: "#10b981", badge: "#047857", text: "#6ee7b7" },
  zeromq: { border: "#f59e0b", badge: "#b45309", text: "#fcd34d" },
};

const SinkEditor: React.FC<Props> = ({ sink, onChange }) => {
  const [schema, setSchema] = useState<SinkSchema>({});

  useEffect(() => {
    getSinkSchema().then(setSchema).catch(() => {});
  }, []);

  const setType = (type: string) => {
    const base = defaultSink();
    base.type = type;
    // Pre-fill sensible defaults from schema
    const meta = schema[type];
    if (meta) {
      for (const [key, pmeta] of Object.entries(meta.params)) {
        if ("default" in pmeta && pmeta.default !== undefined) {
          (base as any)[key] = pmeta.default;
        }
      }
    }
    onChange(base);
  };

  const setField = (key: keyof SinkConfig, value: string) => {
    onChange({ ...sink, [key]: value });
  };

  const meta = schema[sink.type];

  return (
    <div>
      {/* Type cards */}
      <div style={s.cards}>
        {SINK_ORDER.map((type) => {
          const m = schema[type];
          const col = SINK_COLORS[type] || SINK_COLORS.delta;
          const active = sink.type === type;
          return (
            <button
              key={type}
              style={{
                ...s.card,
                borderColor: active ? col.border : "#334155",
                background: active ? "#0f172a" : "#1e293b",
              }}
              onClick={() => setType(type)}
            >
              <div style={s.cardHeader}>
                <span style={{ ...s.cardIcon, color: col.text }}>{m?.icon ?? "·"}</span>
                <span style={{ ...s.cardLabel, color: active ? col.text : "#94a3b8" }}>
                  {m?.label ?? type}
                </span>
                {active && (
                  <span style={{ ...s.activeDot, background: col.border }} />
                )}
              </div>
              <p style={s.cardDesc}>{m?.description?.split(".")[0]}.</p>
            </button>
          );
        })}
      </div>

      {/* Dynamic param fields */}
      {meta && (
        <div style={s.params}>
          {Object.entries(meta.params).map(([key, pmeta]) => {
            const val: string = (sink as any)[key] ?? pmeta.default ?? "";
            return (
              <div key={key} style={s.paramGroup}>
                <label style={s.paramLabel}>
                  {key.replace(/_/g, " ")}
                  {pmeta.required && <span style={s.required}> *</span>}
                </label>

                {pmeta.type === "enum" ? (
                  <select
                    style={s.select}
                    value={val}
                    onChange={(e) => setField(key as keyof SinkConfig, e.target.value)}
                  >
                    {pmeta.options?.map((opt) => (
                      <option key={opt} value={opt}>
                        {pmeta.option_labels?.[opt] ?? opt}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    style={s.input}
                    value={val}
                    placeholder={pmeta.placeholder ?? ""}
                    onChange={(e) => setField(key as keyof SinkConfig, e.target.value)}
                  />
                )}

                <span style={s.hint}>{pmeta.description}</span>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
};

const s: Record<string, React.CSSProperties> = {
  cards: { display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: 12, marginBottom: 20 },
  card: {
    border: "2px solid", borderRadius: 10, padding: "14px 16px",
    cursor: "pointer", textAlign: "left", transition: "border-color 0.15s",
  },
  cardHeader: { display: "flex", alignItems: "center", gap: 8, marginBottom: 6 },
  cardIcon: { fontSize: 18, lineHeight: 1 },
  cardLabel: { fontSize: 14, fontWeight: 700 },
  activeDot: { width: 8, height: 8, borderRadius: "50%", marginLeft: "auto" },
  cardDesc: { margin: 0, fontSize: 12, color: "#64748b", lineHeight: 1.4 },
  params: { display: "flex", flexDirection: "column", gap: 16, background: "#0f172a", borderRadius: 8, padding: 20, border: "1px solid #334155" },
  paramGroup: { display: "flex", flexDirection: "column", gap: 4 },
  paramLabel: { fontSize: 13, fontWeight: 600, color: "#94a3b8", textTransform: "capitalize" },
  required: { color: "#f87171" },
  input: {
    background: "#1e293b", color: "#e2e8f0", border: "1px solid #334155",
    borderRadius: 6, padding: "9px 14px", fontSize: 14,
    width: "100%", maxWidth: 520, boxSizing: "border-box" as const,
  },
  select: {
    background: "#1e293b", color: "#e2e8f0", border: "1px solid #334155",
    borderRadius: 6, padding: "9px 14px", fontSize: 14,
    width: "100%", maxWidth: 520,
  },
  hint: { fontSize: 12, color: "#475569" },
};

export default SinkEditor;

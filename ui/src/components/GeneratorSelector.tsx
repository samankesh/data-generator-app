import React from "react";
import type { GeneratorInfo } from "../types";

interface Props {
  generators: GeneratorInfo[];
  onSelect: (name: string) => void;
}

const ICONS: Record<string, string> = {
  ecommerce_orders: "🛒",
  iot_sensors: "📡",
  financial_transactions: "💳",
  clickstream: "🖱️",
};

const GeneratorSelector: React.FC<Props> = ({ generators, onSelect }) => {
  return (
    <div>
      <h2 style={styles.title}>Available Generators</h2>
      <p style={styles.subtitle}>
        Choose a generator to configure a new data generation job.
      </p>
      <div style={styles.grid}>
        {generators.map((g) => (
          <div key={g.name} style={styles.card}>
            <div style={styles.cardIcon}>{ICONS[g.name] || "📊"}</div>
            <div style={styles.cardName}>{g.name.replace(/_/g, " ")}</div>
            <div style={styles.cardDesc}>{g.description}</div>
            <div style={styles.cardMeta}>{g.field_count} fields</div>
            <button style={styles.cardBtn} onClick={() => onSelect(g.name)}>
              Configure New Job
            </button>
          </div>
        ))}
      </div>
    </div>
  );
};

const styles: Record<string, React.CSSProperties> = {
  title: { fontSize: 22, fontWeight: 700, margin: 0, color: "#f8fafc" },
  subtitle: { color: "#94a3b8", margin: "6px 0 24px", fontSize: 14 },
  grid: {
    display: "grid",
    gridTemplateColumns: "repeat(auto-fill, minmax(280px, 1fr))",
    gap: 20,
  },
  card: {
    background: "#1e293b",
    border: "1px solid #334155",
    borderRadius: 12,
    padding: 24,
    display: "flex",
    flexDirection: "column",
    gap: 8,
    transition: "border-color 0.15s",
  },
  cardIcon: { fontSize: 32 },
  cardName: {
    fontSize: 16,
    fontWeight: 600,
    color: "#f8fafc",
    textTransform: "capitalize",
  },
  cardDesc: { fontSize: 13, color: "#94a3b8", lineHeight: 1.5, flex: 1 },
  cardMeta: { fontSize: 12, color: "#64748b", marginTop: 4 },
  cardBtn: {
    marginTop: 12,
    padding: "8px 16px",
    background: "#3b82f6",
    color: "#fff",
    border: "none",
    borderRadius: 6,
    cursor: "pointer",
    fontWeight: 600,
    fontSize: 13,
  },
};

export default GeneratorSelector;

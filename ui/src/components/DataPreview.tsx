import React from "react";
import type { PreviewResult } from "../types";

interface Props {
  preview: PreviewResult | null;
  loading: boolean;
}

const DataPreview: React.FC<Props> = ({ preview, loading }) => {
  if (loading) {
    return <div style={styles.loading}>Generating preview...</div>;
  }
  if (!preview) {
    return null;
  }

  return (
    <div style={styles.wrapper}>
      <div style={styles.meta}>
        {preview.row_count} rows, {preview.columns.length} columns
      </div>
      <div style={styles.tableContainer}>
        <table style={styles.table}>
          <thead>
            <tr>
              <th style={{ ...styles.th, width: 36 }}>#</th>
              {preview.columns.map((col) => (
                <th key={col} style={styles.th}>
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {preview.rows.map((row, ri) => (
              <tr key={ri} style={ri % 2 === 0 ? styles.rowEven : styles.rowOdd}>
                <td style={{ ...styles.td, color: "#64748b", textAlign: "center" }}>{ri + 1}</td>
                {row.map((val, ci) => (
                  <td key={ci} style={styles.td}>
                    {formatCell(val)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};

function formatCell(val: any): string {
  if (val === null || val === undefined || val === "None") return "--";
  if (typeof val === "number") {
    if (Number.isInteger(val)) return val.toLocaleString();
    return val.toLocaleString(undefined, { maximumFractionDigits: 4 });
  }
  if (typeof val === "boolean") return val ? "true" : "false";
  const s = String(val);
  return s.length > 40 ? s.slice(0, 37) + "..." : s;
}

const styles: Record<string, React.CSSProperties> = {
  wrapper: { marginTop: 16 },
  meta: { fontSize: 12, color: "#64748b", marginBottom: 8 },
  loading: { color: "#94a3b8", fontSize: 14, padding: 20, textAlign: "center" },
  tableContainer: {
    overflow: "auto",
    maxHeight: 400,
    border: "1px solid #334155",
    borderRadius: 8,
  },
  table: {
    width: "100%",
    borderCollapse: "collapse",
    fontSize: 13,
    fontFamily: '"SF Mono", "Fira Code", "Consolas", monospace',
  },
  th: {
    position: "sticky",
    top: 0,
    background: "#1e293b",
    color: "#94a3b8",
    fontWeight: 600,
    textAlign: "left",
    padding: "8px 12px",
    borderBottom: "1px solid #334155",
    whiteSpace: "nowrap",
    fontSize: 12,
  },
  td: {
    padding: "6px 12px",
    borderBottom: "1px solid #1e293b",
    color: "#e2e8f0",
    whiteSpace: "nowrap",
    maxWidth: 200,
    overflow: "hidden",
    textOverflow: "ellipsis",
  },
  rowEven: { background: "#0f172a" },
  rowOdd: { background: "#141d30" },
};

export default DataPreview;

"""
Named transform patterns — applied in order after fields are sampled.

PATTERN_REGISTRY_META is the single source of truth:
  - "fn"          callable (df, params, rng) → df
  - "description" human-readable summary
  - "params"      dict of param_name → {type, default?, required?, description, ...}

PATTERN_REGISTRY (name → fn) is derived from it for backward-compat dispatch.
"""
from __future__ import annotations

import uuid as _uuid
from datetime import timedelta

import numpy as np
import pandas as pd

from src.models import FieldDistribution
from src.generators.distributions import sample as dist_sample


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _eval_condition(df: pd.DataFrame, cond: dict) -> pd.Series:
    field = cond["field"]
    op = cond.get("op", "eq")
    if op == "eq":      return df[field] == cond["value"]
    if op == "ne":      return df[field] != cond["value"]
    if op == "in":      return df[field].isin(cond["values"])
    if op == "not_in":  return ~df[field].isin(cond["values"])
    raise ValueError(f"Unknown condition op: {op!r}")


def apply_post_ops(series: pd.Series, post_ops: list) -> pd.Series:
    for spec in post_ops:
        op = spec["op"]
        if op == "round":   series = series.round(spec.get("decimals", 2))
        elif op == "abs":   series = series.abs()
        elif op == "clamp": series = series.clip(spec.get("min"), spec.get("max"))
        elif op == "floor": series = series.clip(lower=spec["value"])
        elif op == "int":   series = series.round(0).astype("Int64")
    return series


_UNIT_SECS = {"seconds": 1, "minutes": 60, "hours": 3600, "days": 86400}


# ---------------------------------------------------------------------------
# Pattern functions — (df, params, rng) → df
# ---------------------------------------------------------------------------

def _timestamp_add(df, params, rng):
    secs = _UNIT_SECS[params.get("unit", "seconds")]
    from_col = pd.to_datetime(df[params["from_field"]])
    delta = df[params["delta_field"]].astype(float) * secs
    df[params["output_field"]] = from_col + pd.to_timedelta(delta, unit="s")
    return df


def _timestamp_add_status_factor(df, params, rng):
    secs = _UNIT_SECS[params.get("unit", "seconds")]
    from_col = pd.to_datetime(df[params["from_field"]])
    delta_base = df[params["delta_field"]].astype(float) * secs
    is_complete = df[params["status_field"]] == params.get("completed_value", "completed")
    n = len(df)
    factors = np.where(
        is_complete,
        1.0,
        rng.uniform(params.get("factor_min", 0.1), params.get("factor_max", 0.7), size=n),
    )
    df[params["output_field"]] = from_col + pd.to_timedelta(delta_base * factors, unit="s")
    return df


def _copy_field(df, params, rng):
    df[params["output_field"]] = df[params["source_field"]]
    return df


def _conditional_copy(df, params, rng):
    mask = _eval_condition(df, params["condition"])
    df[params["output_field"]] = None
    df.loc[mask, params["output_field"]] = df.loc[mask, params["source_field"]]
    return df


def _lookup(df, params, rng):
    table = params["table"]
    n = len(table)
    idxs = df[params["index_field"]].astype(int) % n
    for col_i, field_name in enumerate(params["output_fields"]):
        df[field_name] = [table[i][col_i] for i in idxs]
    return df


def _value_map(df, params, rng):
    df[params["output_field"]] = df[params["input_field"]].map(params["mapping"]).fillna(params.get("default"))
    return df


def _conditional_null(df, params, rng):
    mask = _eval_condition(df, params["condition"])
    for field in params.get("when_true_null", []):
        if field in df.columns:
            df.loc[mask, field] = None
    for field in params.get("when_false_null", []):
        if field in df.columns:
            df.loc[~mask, field] = None
    return df


def _value_override(df, params, rng):
    mask = _eval_condition(df, params["condition"])
    for field, value in params["set"].items():
        if field not in df.columns:
            df[field] = None
        df.loc[mask, field] = value
    return df


def _category_scale(df, params, rng):
    scales = params["scales"]
    scale_series = df[params["category_field"]].map(scales).fillna(params.get("default", 1.0))
    df[params["value_field"]] = (df[params["value_field"]].astype(float) * scale_series).round(0).astype("Int64")
    return df


def _negate_if(df, params, rng):
    mask = _eval_condition(df, params["condition"])
    df.loc[mask, params["value_field"]] = -df.loc[mask, params["value_field"]].abs()
    return df


def _boost_if(df, params, rng):
    mask = _eval_condition(df, params["condition"])
    n_boost = int(mask.sum())
    if n_boost > 0:
        boosts = rng.uniform(params.get("boost_min", 0.0), params.get("boost_max", 1.0), size=n_boost)
        df.loc[mask, params["value_field"]] = df.loc[mask, params["value_field"]].astype(float).values + boosts
    clamp_min, clamp_max = params.get("clamp_min"), params.get("clamp_max")
    if clamp_min is not None or clamp_max is not None:
        df[params["value_field"]] = df[params["value_field"]].clip(clamp_min, clamp_max)
    return df


def _anomaly_spike(df, params, rng):
    mask = _eval_condition(df, params["condition"])
    n_anom = int(mask.sum())
    if n_anom > 0:
        spikes = rng.uniform(params.get("spike_min", 2.0), params.get("spike_max", 4.0), size=n_anom)
        df.loc[mask, params["value_field"]] = df.loc[mask, params["value_field"]].astype(float).values * spikes
    for spec in params.get("post", []):
        df[params["value_field"]] = apply_post_ops(df[params["value_field"]], [spec])
    return df


def _category_distribution(df, params, rng):
    out_field = params["output_field"]
    cat_field = params["category_field"]
    distributions = params["distributions"]
    values = np.zeros(len(df), dtype=float)
    for cat, dist_spec in distributions.items():
        mask = (df[cat_field] == cat).values
        n = int(mask.sum())
        if n > 0:
            sampled = dist_sample(FieldDistribution(**dist_spec), n, rng)
            values[mask] = sampled.astype(float)
    series = pd.Series(values, index=df.index)
    series = apply_post_ops(series, params.get("post", []))
    df[out_field] = series
    return df


def _name_from_email(df, params, rng):
    df[params["output_field"]] = df[params["email_field"]].apply(
        lambda e: e.split("@")[0].replace(".", " ").replace("-", " ").title()
        if isinstance(e, str) else None
    )
    return df


def _session_group(df, params, rng):
    out_field = params.get("output_field", "session_id")
    avg = params.get("avg_group_size", 5)
    n = len(df)
    sids, i = [], 0
    while i < n:
        group_size = max(1, int(rng.poisson(avg)))
        sid = _uuid.uuid4().hex[:12]
        for _ in range(min(group_size, n - i)):
            sids.append(sid)
            i += 1
    df[out_field] = sids
    return df


# ---------------------------------------------------------------------------
# Registry with metadata — single source of truth
# ---------------------------------------------------------------------------

PATTERN_REGISTRY_META: dict[str, dict] = {
    "timestamp_add": {
        "fn": _timestamp_add,
        "description": "Derive a new timestamp by adding a numeric duration column to an existing timestamp column.",
        "params": {
            "from_field":   {"type": "field_ref", "required": True,  "description": "Source timestamp column name"},
            "delta_field":  {"type": "field_ref", "required": True,  "description": "Numeric duration column name"},
            "unit":         {"type": "enum",      "default": "seconds", "options": ["seconds", "minutes", "hours", "days"], "description": "Unit of the delta_field values"},
            "output_field": {"type": "string",    "required": True,  "description": "Name of the output column to create"},
        },
    },
    "timestamp_add_status_factor": {
        "fn": _timestamp_add_status_factor,
        "description": "Like timestamp_add but truncates the duration by a random factor for rows whose status is not the completed value (e.g. aborted/paused scans).",
        "params": {
            "from_field":       {"type": "field_ref", "required": True,  "description": "Source timestamp column"},
            "delta_field":      {"type": "field_ref", "required": True,  "description": "Numeric duration column"},
            "unit":             {"type": "enum",      "default": "seconds", "options": ["seconds", "minutes", "hours", "days"], "description": "Unit of the delta_field"},
            "output_field":     {"type": "string",    "required": True,  "description": "Output column name"},
            "status_field":     {"type": "field_ref", "required": True,  "description": "Column holding the completion status"},
            "completed_value":  {"type": "string",    "default": "completed", "description": "Value of status_field meaning 100% complete"},
            "factor_min":       {"type": "float",     "default": 0.1,   "description": "Min truncation factor for incomplete rows", "min": 0.0, "max": 1.0},
            "factor_max":       {"type": "float",     "default": 0.7,   "description": "Max truncation factor for incomplete rows", "min": 0.0, "max": 1.0},
        },
    },
    "copy_field": {
        "fn": _copy_field,
        "description": "Duplicate an existing column under a new name. Useful for aliasing (e.g. updated_at → status_changed_at).",
        "params": {
            "source_field": {"type": "field_ref", "required": True, "description": "Column to copy from"},
            "output_field": {"type": "string",    "required": True, "description": "New column name"},
        },
    },
    "conditional_copy": {
        "fn": _conditional_copy,
        "description": "Copy source_field → output_field only where condition is true; remaining rows are set to null.",
        "params": {
            "source_field": {"type": "field_ref", "required": True, "description": "Column to copy from"},
            "output_field": {"type": "string",    "required": True, "description": "Output column name"},
            "condition":    {"type": "condition", "required": True, "description": "When true, the row is copied"},
        },
    },
    "lookup": {
        "fn": _lookup,
        "description": "Map an integer index column to multiple correlated output columns via an inline lookup table. Great for keeping hostname/email/IP correlated per user or device.",
        "params": {
            "index_field":   {"type": "field_ref",    "required": True,  "description": "Integer index column (values mod table length)"},
            "table":         {"type": "array[array]", "required": True,  "description": "2D lookup table — each row is a list of values for output_fields"},
            "output_fields": {"type": "array[string]","required": True,  "description": "Column names to populate from table columns (in order)"},
        },
    },
    "value_map": {
        "fn": _value_map,
        "description": "Map a categorical column's values to new values via a dict. Like a SQL CASE/DECODE expression.",
        "params": {
            "input_field":  {"type": "field_ref", "required": True,  "description": "Source categorical column"},
            "output_field": {"type": "string",    "required": True,  "description": "Output column name"},
            "mapping":      {"type": "object",    "required": True,  "description": "Dict mapping input values to output values"},
            "default":      {"type": "any",       "default": None,   "description": "Value to use when input is not in mapping"},
        },
    },
    "conditional_null": {
        "fn": _conditional_null,
        "description": "Set specified columns to null based on a condition — for when_true_null, nulls where condition is true; for when_false_null, nulls where condition is false.",
        "params": {
            "condition":      {"type": "condition",    "required": True,  "description": "Evaluated per row"},
            "when_true_null": {"type": "array[string]","default": [],     "description": "Columns to set null when condition is true"},
            "when_false_null":{"type": "array[string]","default": [],     "description": "Columns to set null when condition is false"},
        },
    },
    "value_override": {
        "fn": _value_override,
        "description": "Set one or more column values to fixed values when a condition is met. Useful for hardcoding resolution_reason when status==REJECTED.",
        "params": {
            "condition": {"type": "condition", "required": True, "description": "Rows matching this get their values overridden"},
            "set":       {"type": "object",    "required": True, "description": "Dict of column_name → value to set for matching rows"},
        },
    },
    "category_scale": {
        "fn": _category_scale,
        "description": "Multiply a numeric column by a per-category scale factor. Good for adjusting vulnerability counts by credential_status.",
        "params": {
            "value_field":    {"type": "field_ref", "required": True,  "description": "Numeric column to scale"},
            "category_field": {"type": "field_ref", "required": True,  "description": "Categorical column that determines the scale"},
            "scales":         {"type": "object",    "required": True,  "description": "Dict mapping category values to numeric multipliers"},
            "default":        {"type": "float",     "default": 1.0,    "description": "Multiplier for categories not in scales dict"},
        },
    },
    "negate_if": {
        "fn": _negate_if,
        "description": "Make a numeric column negative (|value| → -|value|) where a condition is met. Good for marking debit transactions as negative amounts.",
        "params": {
            "value_field": {"type": "field_ref", "required": True, "description": "Numeric column to negate"},
            "condition":   {"type": "condition", "required": True, "description": "Rows where condition is true get negated"},
        },
    },
    "boost_if": {
        "fn": _boost_if,
        "description": "Add a random boost in [boost_min, boost_max] to a numeric column where condition is met, then clamp to a range. Good for bumping fraud_score when is_fraud=true.",
        "params": {
            "value_field": {"type": "field_ref", "required": True,  "description": "Numeric column to boost"},
            "condition":   {"type": "condition", "required": True,  "description": "Rows matching this get the boost applied"},
            "boost_min":   {"type": "float",     "default": 0.0,   "description": "Minimum random boost amount"},
            "boost_max":   {"type": "float",     "default": 1.0,   "description": "Maximum random boost amount"},
            "clamp_min":   {"type": "float|null","default": None,  "description": "Clip result to this minimum after boost (null = no clamp)"},
            "clamp_max":   {"type": "float|null","default": None,  "description": "Clip result to this maximum after boost (null = no clamp)"},
        },
    },
    "anomaly_spike": {
        "fn": _anomaly_spike,
        "description": "Multiply a value column by a random spike factor in [spike_min, spike_max] where an anomaly condition is met.",
        "params": {
            "value_field": {"type": "field_ref", "required": True,  "description": "Numeric column to spike"},
            "condition":   {"type": "condition", "required": True,  "description": "Rows matching this get the spike applied"},
            "spike_min":   {"type": "float",     "default": 2.0,   "description": "Minimum spike multiplier", "min": 1.0},
            "spike_max":   {"type": "float",     "default": 4.0,   "description": "Maximum spike multiplier", "min": 1.0},
            "post":        {"type": "array",     "default": [],    "description": "Optional post-processing ops applied after spiking (e.g. round)"},
        },
    },
    "category_distribution": {
        "fn": _category_distribution,
        "description": "Generate a numeric column using different distributions per category value. Used for IoT sensor readings where temperature/humidity/pressure each have different ranges.",
        "params": {
            "output_field":   {"type": "string",    "required": True,  "description": "Column name to create"},
            "category_field": {"type": "field_ref", "required": True,  "description": "Categorical column that determines which distribution to use"},
            "distributions":  {"type": "object",    "required": True,  "description": "Dict mapping category values to distribution specs ({type, params})"},
            "post":           {"type": "array",     "default": [],    "description": "Post-processing ops applied after sampling (e.g. round)"},
        },
    },
    "name_from_email": {
        "fn": _name_from_email,
        "description": "Derive a display name from an email address local part (john.doe@co.com → John Doe).",
        "params": {
            "email_field":  {"type": "field_ref", "required": True, "description": "Source email column"},
            "output_field": {"type": "string",    "required": True, "description": "Output display name column"},
        },
    },
    "session_group": {
        "fn": _session_group,
        "description": "Assign shared session IDs to consecutive groups of rows. Group size is Poisson-distributed around avg_group_size.",
        "params": {
            "output_field":   {"type": "string", "default": "session_id", "description": "Column name for session IDs"},
            "avg_group_size": {"type": "float",  "default": 5,            "description": "Average number of rows per session (Poisson mean)", "min": 1},
        },
    },
}

# Backward-compatible dispatch dict (name → fn)
PATTERN_REGISTRY: dict[str, callable] = {
    name: meta["fn"] for name, meta in PATTERN_REGISTRY_META.items()
}

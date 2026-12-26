"""Subsea Pipeline Digital Twin — Team Continuum V.

Streamlit replay dashboard for negative-pressure-wave (NPW) leak
detection/localization on a 10 km subsea pipeline:
X = (L - C*dt) / 2 with L = 10,000 m, C = 1,000 m/s, dt = t_out - t_in
(negative when the outlet hears the transient first). Bundled demo
scenarios are auto-loaded; users may upload their own telemetry CSV/XLSX.
Detection lives in backend.PipelineBackend, the 3D hero in twin3d.
"""

from __future__ import annotations

import html
import io
import re
import time
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

from backend import PipelineBackend, analyze_dataframe
from twin3d import twin_html

DATA_DIR = Path(__file__).resolve().parent / "data"
TIME_COL, INLET_COL, OUTLET_COL = (
    "Time (s)", "Inlet Pressure (Bar)", "Outlet Pressure (Bar)")
PIPELINE_LENGTH_M, WAVE_SPEED_MPS, UNCERTAINTY_M = 10_000.0, 1_000.0, 100.0
SEGMENTS = [("S1", 0, 2), ("S2", 2, 4), ("S3", 4, 6), ("S4", 6, 8), ("S5", 8, 10)]
SEGMENT_COLORS = ["#38bdf8", "#22d3ee", "#2dd4bf", "#a3e635", "#facc15"]
STATES = ["NORMAL", "ANOMALY", "LOCALIZED", "ISOLATED"]
STATE_COLORS = {"NORMAL": "#22c55e", "ANOMALY": "#f59e0b",
                "LOCALIZED": "#ef4444", "ISOLATED": "#a855f7"}
PLOTLY_CONFIG = {"scrollZoom": False, "displaylogo": False, "responsive": True}

# Bundled scenarios (auto-loaded; default is the reference test dataset).
# Labels are deliberately neutral: the selector must not reveal
# which segment (or whether) a scenario leaks in.
BUNDLED = {
    "test_dataset.csv": "Test dataset",
    "BLIND_01.csv": "BLIND_01 — blind scenario",
    "BLIND_02.csv": "BLIND_02 — blind scenario",
    "BLIND_03.csv": "BLIND_03 — blind scenario",
    "BLIND_04.csv": "BLIND_04 — blind scenario",
    "BLIND_05.csv": "BLIND_05 — blind scenario",
    "BLIND_06.csv": "BLIND_06 — blind scenario",
    "BLIND_07.csv": "BLIND_07 — blind scenario",
}
DEFAULT_BUNDLED = "test_dataset.csv"
SOURCE_BUNDLED, SOURCE_UPLOAD = "Bundled demo scenario", "Upload telemetry"
SCHEMA_HELP = (
    "Expected a time column ('Time (s)', 'Relative Time (ms)', 'Time', or "
    "'Timestamp') plus 'Inlet Pressure (Bar)' and 'Outlet Pressure (Bar)' "
    "— fuzzy header names are accepted — with at least 3 valid numeric rows.")
UPLOAD_CAPTION = ("Upload schema: " + SCHEMA_HELP + " XLSX workbooks: usable "
                  "sheets appear in a sheet picker ('Read_Me' is skipped).")


# ----------------------------------------------------------------------
# Telemetry normalization (fuzzy column mapping)
# ----------------------------------------------------------------------
def _norm_col(name) -> str:
    """Lowercase alphanumeric-only header form, for fuzzy matching."""
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def _to_numeric(series: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(series):
        return pd.to_numeric(series, errors="coerce")
    cleaned = (series.astype(str).str.strip().str.replace(",", "", regex=False)
               .str.replace(r"(?i)\s*bar$", "", regex=True))
    return pd.to_numeric(cleaned.where(series.notna()), errors="coerce")


def _pressure_score(norm: str, channel: str) -> int:
    other = "outlet" if channel == "inlet" else "inlet"
    if channel not in norm or other in norm:
        return 0
    if norm == f"{channel}pressurebar":
        return 100
    if "pressure" in norm:
        return 90
    if norm in (channel, f"{channel}bar", f"{channel}pressure"):
        return 80
    return 70 if norm.endswith("bar") else 0


def _time_score(norm: str) -> tuple[int, str]:
    """Score a header as a time column; also return its parsing kind."""
    is_ms = "millisecond" in norm or norm.endswith("ms")
    if "relativetime" in norm and is_ms:
        return 100, "ms"
    if "time" in norm and is_ms:
        return 95, "ms"
    if "relativetime" in norm:
        return 90, "seconds"
    if norm in ("times", "timesec", "timeseconds", "elapsedtimes", "elapsedtime"):
        return 85, "seconds"
    if norm == "time":
        return 80, "plain"
    if "timestamp" in norm or "datetime" in norm or norm == "date":
        return 75, "timestamp"
    if "time" in norm or "elapsed" in norm:
        return 60, "plain"
    return 0, ""


def _parse_time(series: pd.Series, kind: str) -> pd.Series:
    """Parse a time column into float seconds (zero-started later)."""
    series = series.reset_index(drop=True)
    numeric = _to_numeric(series)
    numeric_ratio = float(numeric.notna().mean()) if len(series) else 0.0
    if kind == "ms" and numeric_ratio >= 0.5:
        return numeric / 1000.0
    if kind in ("seconds", "plain") and numeric_ratio >= 0.5:
        return numeric
    if kind == "timestamp" and numeric_ratio >= 0.5:
        median = float(numeric.median())  # rescale ms/us epochs to seconds
        return numeric / 1e6 if median > 1e14 else \
            numeric / 1000.0 if median > 1e11 else numeric
    # String/datetime path: time-of-day strings, full timestamps, or
    # real datetime cells from a spreadsheet.
    if pd.api.types.is_datetime64_any_dtype(series):
        stamps = pd.to_datetime(series, errors="coerce", utc=True)
    else:
        text = series.astype(str).str.strip().where(series.notna())
        time_of_day = text.str.match(
            r"^\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?\s*([AaPp][Mm])?$", na=False)
        stamps = pd.to_datetime(text, errors="coerce", utc=True, format="mixed")
        if len(text) and float(time_of_day.mean()) >= 0.5:
            seconds = pd.Series(np.nan, index=series.index, dtype=float)
            valid = stamps.notna()
            if valid.any():
                p = stamps[valid]
                seconds.loc[valid] = (p.dt.hour * 3600 + p.dt.minute * 60
                                      + p.dt.second + p.dt.microsecond / 1e6)
            return seconds
    return (stamps - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds()


def normalize_df(raw: pd.DataFrame) -> pd.DataFrame:
    """Map raw telemetry onto the canonical 3-column schema.

    Fuzzy-matches inlet/outlet pressure and a time column ('Relative
    Time (ms)' / 1000, 'Time (s)', plain 'Time', or 'Timestamp'
    including time-of-day strings). Drops incomplete rows, sorts by
    time, zero-starts the clock. Raises ValueError with a helpful
    schema message if columns are missing or < 3 valid rows remain.
    """
    if raw is None or len(raw.columns) == 0:
        raise ValueError(f"No columns found. {SCHEMA_HELP}")
    columns = [str(c).strip() for c in raw.columns]
    norms = [_norm_col(c) for c in columns]

    def best_pressure(channel):
        score, pos = max((_pressure_score(n, channel), i)
                         for i, n in enumerate(norms))
        return pos if score > 0 else None

    inlet_pos, outlet_pos = best_pressure("inlet"), best_pressure("outlet")
    time_pos, time_kind, best = None, "", 0
    for i, norm in enumerate(norms):
        if i in (inlet_pos, outlet_pos):
            continue
        score, kind = _time_score(norm)
        if score > best:
            time_pos, time_kind, best = i, kind, score
    if inlet_pos is None or outlet_pos is None or time_pos is None:
        raise ValueError(f"Could not find the required telemetry columns. "
                         f"{SCHEMA_HELP} Found columns: {columns}.")
    df = pd.DataFrame({
        TIME_COL: _parse_time(raw.iloc[:, time_pos], time_kind),
        INLET_COL: _to_numeric(raw.iloc[:, inlet_pos].reset_index(drop=True)),
        OUTLET_COL: _to_numeric(raw.iloc[:, outlet_pos].reset_index(drop=True)),
    })
    df = df.dropna().sort_values(TIME_COL, kind="mergesort").reset_index(drop=True)
    if len(df) < 3:
        raise ValueError(f"Only {len(df)} valid numeric row(s) after cleaning. "
                         f"{SCHEMA_HELP} Found columns: {columns}.")
    df[TIME_COL] = df[TIME_COL] - df[TIME_COL].iloc[0]
    if float(df[TIME_COL].iloc[-1]) <= 0:
        raise ValueError("All timestamps are identical, so there is no replay "
                         f"duration. {SCHEMA_HELP}")
    return df.astype(float)


# ----------------------------------------------------------------------
# Session state / replay bookkeeping
# ----------------------------------------------------------------------
@st.cache_data(show_spinner=False)
def load_bundled_df(filename: str) -> pd.DataFrame:
    return normalize_df(pd.read_csv(DATA_DIR / filename))


def rebuild_to(index: int) -> None:
    """Replay samples 0..index through a fresh backend (scrub support)."""
    ss, df = st.session_state, st.session_state.df
    index = int(min(max(index, 0), len(df) - 1))
    backend, history = PipelineBackend(), []
    for t, pin, pout in zip(df[TIME_COL].tolist()[:index + 1],
                            df[INLET_COL].tolist()[:index + 1],
                            df[OUTLET_COL].tolist()[:index + 1]):
        history.append(backend.process_sample(t, pin, pout))
    ss.backend, ss.history, ss.index = backend, history, index
    ss.completed = index >= len(df) - 1


def load_dataset(df: pd.DataFrame, dataset_id: str, dataset_label: str) -> None:
    """Install a new dataset and reset the replay to sample 0."""
    ss = st.session_state
    ss.df, ss.dataset_id, ss.dataset_label = \
        df.reset_index(drop=True).copy(), dataset_id, dataset_label
    ss.running, ss.completed, ss.twin_cache = False, False, {}
    ss.scrub_index, ss._last_index = 0, -1
    rebuild_to(0)


def load_bundled(filename: str) -> None:
    load_dataset(load_bundled_df(filename), f"bundled:{filename}", BUNDLED[filename])


def ensure_state() -> None:
    ss = st.session_state
    for key, val in [("validation", None), ("twin_cache", {}),
                     ("source_choice", SOURCE_BUNDLED),
                     ("bundled_choice", DEFAULT_BUNDLED), ("speed_choice", 1.0)]:
        ss.setdefault(key, val)
    if "df" not in ss or "backend" not in ss:
        load_bundled(DEFAULT_BUNDLED)


def replay_status() -> str:
    ss = st.session_state
    if ss.completed:
        return "COMPLETED"
    if ss.running:
        return "RUNNING"
    return "READY" if ss.index == 0 else "PAUSED"


def fmt_seconds(value, signed: bool = False) -> str:
    if value is None:
        return "—"
    return f"{value:+.2f} s" if signed else f"{value:.2f} s"


def fmt_confidence(result: dict) -> str:
    label, value = result.get("confidence_label"), result.get("confidence")
    if label is None:
        return "—"
    return f"{label} ({value:.2f})" if value is not None else label


def _vs_baseline(diff: float) -> str:
    """Pressure-vs-baseline as words (signed deltas get a misleading
    up/down arrow in st.metric, especially with delta_color inverse)."""
    if abs(diff) < 0.0005:
        return "at baseline"
    return f"{abs(diff):.3f} bar {'above' if diff > 0 else 'below'} baseline"


def _metric(column, label, value, delta=None) -> None:
    """st.metric without a delta pill when delta is None.

    Passing delta=None (or a None value such as isolated_segment before
    isolation) renders a stray "None" pill in some Streamlit versions,
    so omit the argument entirely in that case.
    """
    if delta is None:
        column.metric(label, value)
    else:
        column.metric(label, value, delta=delta, delta_color="off")


def segment_range(code) -> str:
    for name, start_km, end_km in SEGMENTS:
        if name == code:
            return f"{start_km}–{end_km} km"
    return "—"


# ----------------------------------------------------------------------
# Theme / header
# ----------------------------------------------------------------------
def inject_theme() -> None:
    st.markdown("""
        <style>
        .stApp { background: radial-gradient(ellipse at 50% 0%, #0a2c47 0%,
                 #061c30 45%, #03101d 100%); color: #e6f4ff; }
        .block-container { padding-top: 1.6rem; max-width: 1280px; }
        h1, h2, h3 { color: #eaf7ff !important; }
        [data-testid="stMetric"] { background: rgba(10,47,73,.55);
            border: 1px solid rgba(56,189,248,.28); border-radius: 12px;
            padding: 10px 14px; }
        [data-testid="stMetricLabel"] { color: #9fd8f5 !important; }
        [data-testid="stMetricValue"] { color: #fff !important; }
        .twin-badge { display: inline-block; background: rgba(34,197,94,.16);
            color: #4ade80; border: 1px solid rgba(74,222,128,.55);
            border-radius: 999px; padding: 3px 12px; font-size: .8rem;
            font-weight: 700; letter-spacing: .08em; }
        .twin-subtitle { color: #bfe6fa; font-size: 1.02rem; margin-top: 2px; }
        .twin-method { background: rgba(8,47,73,.55);
            border: 1px solid rgba(56,189,248,.28); border-radius: 12px;
            padding: 10px 16px; margin: 10px 0 4px; color: #dff4ff;
            line-height: 1.65; }
        .state-pill { display: inline-block; border-radius: 999px;
            padding: 4px 14px; margin-right: 8px; font-weight: 700;
            font-size: .85rem; border: 1px solid rgba(159,216,245,.4);
            color: #7fa8c4; background: rgba(8,47,73,.45); }
        </style>""", unsafe_allow_html=True)


def render_header() -> None:
    st.markdown('<span class="twin-badge">● SIMULATED REAL-TIME</span>',
                unsafe_allow_html=True)
    st.title("Subsea Pipeline Digital Twin")
    st.markdown('<div class="twin-subtitle">Team Continuum V — '
                'negative-pressure-wave (NPW) leak detection &amp; '
                'localization</div>', unsafe_allow_html=True)
    segments = " · ".join(f"{n} {a}–{b} km" for n, a, b in SEGMENTS)
    st.markdown(
        '<div class="twin-method"><b>NPW method:</b> X = (L − C·Δt) / 2 '
        'with L = 10,000 m, C = 1,000 m/s, Δt = t<sub>out</sub> − '
        't<sub>in</sub> (Δt is negative when the outlet hears the '
        f'transient first).<br><b>Segments:</b> {segments}</div>',
        unsafe_allow_html=True)


# ----------------------------------------------------------------------
# Dataset source selection (bundled scenarios / upload)
# ----------------------------------------------------------------------
def handle_bundled_source() -> None:
    choice = st.selectbox("Bundled demo scenario", options=list(BUNDLED),
                          format_func=lambda n: BUNDLED[n], key="bundled_choice")
    if st.session_state.dataset_id != f"bundled:{choice}":
        load_bundled(choice)


def handle_upload_source() -> None:
    ss = st.session_state
    uploaded = st.file_uploader("Upload telemetry (CSV or XLSX)",
                                type=["csv", "xlsx"], key="telemetry_upload")
    if uploaded is None:
        if str(ss.dataset_id).startswith("upload:"):
            # Upload removed: clear stale state, back to the bundled demo.
            ss.bundled_choice = DEFAULT_BUNDLED
            load_bundled(DEFAULT_BUNDLED)
            st.info("Upload removed — showing the bundled demo scenario again.")
        else:
            st.info("Upload a CSV/XLSX file, or switch to a bundled demo "
                    "scenario. The bundled demo is shown meanwhile.")
        return
    name, size = uploaded.name, getattr(uploaded, "size", 0)
    try:
        if name.lower().endswith(".xlsx"):
            workbook = pd.ExcelFile(io.BytesIO(uploaded.getvalue()))
            usable = {}
            for sheet in workbook.sheet_names:
                if _norm_col(sheet) == "readme":
                    continue  # skip Read_Me-style sheets
                try:
                    usable[sheet] = normalize_df(workbook.parse(sheet))
                except Exception:
                    continue  # sheet does not match the telemetry schema
            if not usable:
                raise ValueError(f"No usable sheet in '{name}'. {SCHEMA_HELP} "
                                 f"Sheets found: {workbook.sheet_names}.")
            sheet = st.selectbox("Workbook sheet (usable sheets only)",
                                 options=list(usable))
            dataset_id = f"upload:{name}:{size}:{sheet}"
            if ss.dataset_id != dataset_id:
                load_dataset(usable[sheet], dataset_id,
                             f"{name} · sheet '{sheet}'")
        else:
            dataset_id = f"upload:{name}:{size}"
            if ss.dataset_id != dataset_id:
                load_dataset(normalize_df(pd.read_csv(
                    io.BytesIO(uploaded.getvalue()))), dataset_id, name)
    except Exception as exc:  # keep previous dataset/dashboard on failure
        st.error(f"Could not load '{name}': {exc}")
        st.caption("Previous dataset kept — the dashboard below is unchanged.")


def render_source() -> None:
    st.subheader("Telemetry Source")
    source = st.radio("Data source", [SOURCE_BUNDLED, SOURCE_UPLOAD],
                      horizontal=True, key="source_choice")
    handle_bundled_source() if source == SOURCE_BUNDLED else handle_upload_source()
    st.caption(UPLOAD_CAPTION)


# ----------------------------------------------------------------------
# Replay controls (the one and only control set)
# ----------------------------------------------------------------------
def render_controls() -> float:
    """START/PAUSE/RESET + speed + scrub slider. Returns replay speed."""
    ss, n = st.session_state, len(st.session_state.df)
    st.subheader("Replay Controls")
    c1, c2, c3, c4 = st.columns([1, 1, 1, 1.4])
    start = c1.button("START", type="primary", disabled=ss.running,
                      use_container_width=True)
    pause = c2.button("PAUSE", disabled=not ss.running, use_container_width=True)
    reset = c3.button("RESET", use_container_width=True)
    speed = c4.selectbox("Replay speed", options=[0.5, 1.0, 2.0, 5.0],
                         format_func=lambda v: f"{v:g}×", key="speed_choice")
    if start:
        if ss.completed or ss.index >= n - 1:
            rebuild_to(0)  # START after completion restarts from sample 0
        ss.completed, ss.running = False, True
    if pause:
        ss.running = False
    if reset:  # also clears the report (not localized / not completed)
        ss.running = False
        rebuild_to(0)
    # Sync the slider only when the index moved programmatically (replay
    # advance, reset, new dataset).  Unconditionally assigning here would
    # overwrite the user's drag before the widget is created.
    if ss.get("_last_index") != ss.index:
        ss.scrub_index = ss.index
    scrub = st.slider(f"Scrub replay (sample 0–{n - 1})", min_value=0,
                      max_value=n - 1, step=1, key="scrub_index",
                      disabled=ss.running,
                      help="Drag while not running to jump through the "
                           "replay; the backend is rebuilt to that sample.")
    if scrub != ss.index and not ss.running:
        rebuild_to(scrub)
    ss._last_index = ss.index
    result, status = ss.history[-1], replay_status()
    color = {"READY": "#38bdf8", "RUNNING": "#4ade80",
             "PAUSED": "#facc15", "COMPLETED": "#a855f7"}[status]
    st.markdown(
        f'<span class="state-pill" style="color:{color};'
        f'border-color:{color};">{status}</span><span>Sample '
        f"{ss.index + 1} / {n} · t = {result['time']:.2f} s / "
        f"{float(ss.df[TIME_COL].iloc[-1]):.2f} s</span>",
        unsafe_allow_html=True)
    st.progress(ss.index / (n - 1) if n > 1 else 1.0)
    return float(speed)


# ----------------------------------------------------------------------
# KPI metrics
# ----------------------------------------------------------------------
def render_kpis(df: pd.DataFrame, result: dict) -> None:
    ss = st.session_state
    duration = float(df[TIME_COL].iloc[-1])
    diffs = np.diff(df[TIME_COL].to_numpy())
    sampling = float(np.median(diffs)) if len(diffs) else 0.0
    row = st.columns(4)
    row[0].metric("Dataset", ss.dataset_label.split(" — ")[0],
                  help=ss.dataset_label)
    row[1].metric("Samples", f"{len(df)}")
    row[2].metric("Duration", f"{duration:.2f} s")
    row[3].metric("Sampling",
                  f"{sampling:.3f} s/sample" if sampling > 0 else "—",
                  help=f"≈ {1.0 / sampling:.1f} Hz" if sampling > 0 else None)
    st.caption(f"Dataset: {ss.dataset_label}")
    base_in = float(df[INLET_COL].head(10).median())   # baseline: median
    base_out = float(df[OUTLET_COL].head(10).median())  # of first 10 samples
    row = st.columns(5)
    row[0].metric("Current time", f"{result['time']:.2f} s",
                  delta=f"sample {ss.index + 1}/{len(df)}", delta_color="off")
    row[1].metric("Inlet pressure", f"{result['inlet_pressure']:.3f} bar",
                  delta=_vs_baseline(result['inlet_pressure'] - base_in),
                  delta_color="off",
                  help=f"Baseline (median of first 10): {base_in:.3f} bar")
    row[2].metric("Outlet pressure", f"{result['outlet_pressure']:.3f} bar",
                  delta=_vs_baseline(result['outlet_pressure'] - base_out),
                  delta_color="off",
                  help=f"Baseline (median of first 10): {base_out:.3f} bar")
    row[3].metric("Pipeline state", result["state"])
    row[4].metric("Alarm", "ACTIVE" if result["alarm"] else "—")


# ----------------------------------------------------------------------
# 3D hero (cached Three.js scene) + Plotly fallback
# ----------------------------------------------------------------------
def render_twin(result: dict) -> None:
    ss, leak_m = st.session_state, result["leak_coordinate"]
    st.subheader("3D Digital Twin")
    # Cache iframe HTML by bucket so it is not rebuilt every replay tick:
    # rounded leak position once localized, else 0.5 s time buckets.
    bucket = (ss.dataset_id, result["state"],
              round(leak_m) if leak_m is not None else int(result["time"] * 2))
    if bucket not in ss.twin_cache:
        if len(ss.twin_cache) > 12:
            ss.twin_cache = {}
        ev_in, ev_out = result["inlet_event"], result["outlet_event"]
        ss.twin_cache[bucket] = twin_html({
            "state": result["state"], "time_s": float(result["time"]),
            "inlet_bar": float(result["inlet_pressure"]),
            "outlet_bar": float(result["outlet_pressure"]),
            "leak_m": float(leak_m) if leak_m is not None else None,
            "segment_code": result["segment_code"],
            "t_in": float(ev_in["time"]) if ev_in else None,
            "t_out": float(ev_out["time"]) if ev_out else None,
        }, height=520)
    components.html(ss.twin_cache[bucket], height=535, scrolling=False)
    with st.expander("Plotly 3D fallback (if the 3D scene cannot load)"):
        st.plotly_chart(plotly_fallback_fig(result), use_container_width=True,
                        config=PLOTLY_CONFIG)


def plotly_fallback_fig(result: dict) -> go.Figure:
    fig, depth = go.Figure(), -850
    for (code, a, b), color in zip(SEGMENTS, SEGMENT_COLORS):
        affected = result["segment_code"] == code
        fig.add_trace(go.Scatter3d(
            x=[a * 1000, b * 1000], y=[0, 0], z=[depth, depth], mode="lines",
            name=f"{code} ({a}–{b} km)",
            line=dict(color="#ef4444" if affected else color, width=14),
            hovertemplate=f"{code}: {a}–{b} km<extra></extra>"))
        fig.add_trace(go.Scatter3d(
            x=[(a + b) * 500], y=[0], z=[depth + 90], mode="text", text=[code],
            showlegend=False, textfont=dict(color="#dff4ff", size=13),
            hoverinfo="skip"))
    fig.add_trace(go.Scatter3d(
        x=[0, PIPELINE_LENGTH_M], y=[0, 0], z=[depth, depth],
        mode="markers+text", text=["INLET", "OUTLET"], name="Ends",
        textposition=["top right", "top left"],
        marker=dict(size=7, color="#ffffff"),
        textfont=dict(color="#ffffff", size=11)))
    if result["leak_coordinate"] is not None:
        fig.add_trace(go.Scatter3d(
            x=[result["leak_coordinate"]], y=[0], z=[depth + 40],
            mode="markers+text", name="Leak", textposition="top center",
            text=[f"LEAK {result['leak_coordinate']:.0f} m"],
            marker=dict(size=11, color="#ef4444", symbol="diamond"),
            textfont=dict(color="#ff8a8a", size=12)))
    fig.update_layout(
        template="plotly_dark", height=430, paper_bgcolor="rgba(0,0,0,0)",
        margin=dict(l=30, r=30, t=30, b=10), legend=dict(orientation="h", y=-0.05),
        scene=dict(
            xaxis=dict(title="Distance along pipeline (m)",
                       range=[-700, PIPELINE_LENGTH_M + 700],
                       backgroundcolor="#062238"),
            yaxis=dict(title="", range=[-600, 600], backgroundcolor="#062238"),
            zaxis=dict(title="Depth (m)", range=[-1000, -600],
                       backgroundcolor="#062238"),
            aspectmode="manual", aspectratio=dict(x=3, y=1, z=0.6),
            camera=dict(eye=dict(x=0.4, y=-1.6, z=0.7))))
    return fig


# ----------------------------------------------------------------------
# Charts
# ----------------------------------------------------------------------
def _dark_layout(fig: go.Figure, height: int, duration: float) -> go.Figure:
    fig.update_layout(template="plotly_dark", height=height,
                      paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="rgba(6,34,56,0.55)",
                      margin=dict(l=10, r=10, t=30, b=10),
                      legend=dict(orientation="h", y=1.12),
                      hovermode="x unified",
                      xaxis=dict(title="Time (s)", range=[0, duration]))
    return fig


def render_charts(df: pd.DataFrame, history: list, result: dict) -> None:
    duration, times = float(df[TIME_COL].iloc[-1]), [h["time"] for h in history]
    st.subheader("Pressure Telemetry")
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=times, name="Inlet", mode="lines",
                             y=[h["inlet_pressure"] for h in history],
                             line=dict(color="#38bdf8", width=2.5)))
    fig.add_trace(go.Scatter(x=times, name="Outlet", mode="lines",
                             y=[h["outlet_pressure"] for h in history],
                             line=dict(color="#fb923c", width=2.5)))
    lo = float(min(df[INLET_COL].min(), df[OUTLET_COL].min()))
    hi = float(max(df[INLET_COL].max(), df[OUTLET_COL].max()))
    pad = max(1.0, (hi - lo) * 0.08)  # adaptive, stable y range
    fig.update_yaxes(title="Pressure (bar)", range=[lo - pad, hi + pad])
    for event, label, color, side in (
            (result["inlet_event"], "t_in", "#38bdf8", "top left"),
            (result["outlet_event"], "t_out", "#fb923c", "top right")):
        if event is not None and result["time"] >= event["time"]:
            fig.add_vline(x=event["time"], line_dash="dash", line_color=color,
                          annotation_text=f"{label} {event['time']:.2f} s",
                          annotation_position=side, annotation_font_color=color)
    st.plotly_chart(_dark_layout(fig, 360, duration), use_container_width=True,
                    config=PLOTLY_CONFIG)

    st.subheader("Anomaly Scores")
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=times, name="Inlet score", mode="lines",
                             y=[min(h["inlet_score"], 52) for h in history],
                             line=dict(color="#38bdf8", width=2)))
    fig.add_trace(go.Scatter(x=times, name="Outlet score", mode="lines",
                             y=[min(h["outlet_score"], 52) for h in history],
                             line=dict(color="#fb923c", width=2)))
    fig.update_yaxes(title="Anomaly score (capped)", range=[0, 52])
    st.plotly_chart(_dark_layout(fig, 300, duration), use_container_width=True,
                    config=PLOTLY_CONFIG)
    st.caption(
        "Scores are capped robust z-scores of one-sample pressure steps, "
        "computed identically for both channels. A transient is accepted "
        "only by step + persistence detection: a step of at least 1.0 bar "
        "must be followed by a confirmation sample still at least 0.5 bar "
        "below the pre-event baseline, so isolated noise spikes that "
        "rebound are rejected.")


# ----------------------------------------------------------------------
# Anomaly monitoring & leak localization (single section)
# ----------------------------------------------------------------------
def render_anomaly_section(result: dict) -> None:
    ss = st.session_state
    st.subheader("Anomaly Monitoring & Leak Localization")
    ev_in, ev_out, leak_m = (result["inlet_event"], result["outlet_event"],
                             result["leak_coordinate"])
    row = st.columns(4)
    _metric(row[0], "Inlet transient (t_in)",
            fmt_seconds(ev_in["time"]) if ev_in else "—",
            delta=(f"step {ev_in['dp']:.2f} bar · score "
                   f"{ev_in['score']:.1f}") if ev_in else None)
    _metric(row[1], "Outlet transient (t_out)",
            fmt_seconds(ev_out["time"]) if ev_out else "—",
            delta=(f"step {ev_out['dp']:.2f} bar · score "
                   f"{ev_out['score']:.1f}") if ev_out else None)
    _metric(row[2], "Leak position (X)",
            f"{leak_m:.0f} m" if leak_m is not None else "—",
            delta=f"±{UNCERTAINTY_M:.0f} m" if leak_m is not None else None)
    _metric(row[3], "Segment", result["segment_code"] or "—",
            delta=segment_range(result["segment_code"])
            if result["segment_code"] else None)
    row = st.columns(4)
    row[0].metric("Δt = t_out − t_in", fmt_seconds(result["delta_t"], signed=True))
    row[1].metric("Confidence", fmt_confidence(result))
    row[2].metric("Inlet score (now / max)",
                  f"{result['inlet_score']:.1f} / {result['max_inlet_score']:.1f}")
    row[3].metric("Outlet score (now / max)",
                  f"{result['outlet_score']:.1f} / {result['max_outlet_score']:.1f}")

    if leak_m is not None:
        st.success(f"Leak localized at {leak_m:.0f} m ± {UNCERTAINTY_M:.0f} m "
                   f"in {result['segment_code']} "
                   f"({segment_range(result['segment_code'])}) — "
                   f"Δt = {result['delta_t']:+.2f} s, confidence "
                   f"{fmt_confidence(result)}.")
    elif ss.completed and (ev_in or ev_out):
        st.warning("Replay complete with only one confirmed transient, so NPW "
                   "localization (which needs both arrival times) was not "
                   "possible.")
    elif ss.completed:
        st.success("Replay complete — no leak localized. No pair of confirmed "
                   "transients was detected, consistent with a no-leak / "
                   "high-noise scenario.")
    elif ev_in or ev_out:
        heard, waiting = ("inlet", "outlet") if ev_in else ("outlet", "inlet")
        st.warning(f"{heard.capitalize()} transient confirmed; waiting for "
                   f"the {waiting} transient to localize the leak (NPW "
                   "needs both arrival times).")
    else:
        st.info("Waiting for transients — no confirmed inlet/outlet transient "
                "yet. Press START to replay the telemetry.")

    pills = ""
    for state in STATES:
        style = (f"color:#03101d;background:{STATE_COLORS[state]};"
                 f"border-color:{STATE_COLORS[state]};"
                 if state == result["state"] else "")
        pills += f'<span class="state-pill" style="{style}">{state}</span>'
    st.markdown(pills, unsafe_allow_html=True)

    row = st.columns(3)
    row[0].metric("Alarm", "ACTIVE" if result["alarm"] else "—")
    _metric(row[1], "Virtual isolation",
            "COMPLETE" if result["isolation_complete"] else "Not initiated",
            delta=result["isolated_segment"])
    row[2].metric("Affected segment",
                  f"{result['segment_code']} ({result['segment']})"
                  if result["segment_code"] else "—")
    with st.expander("Event log"):
        if result["events"]:
            for event in result["events"]:
                st.write(f"{event['time']:.2f} s — "
                         f"{html.escape(event['message'])}")
        else:
            st.caption("No events yet.")


# ----------------------------------------------------------------------
# Validation across all bundled scenarios
# ----------------------------------------------------------------------
def run_validation() -> pd.DataFrame:
    rows = []
    for filename in BUNDLED:
        try:
            s = analyze_dataframe(load_bundled_df(filename))
            confidence = s["confidence_label"] or "—"
            if s["confidence"] is not None:
                confidence = f"{confidence} ({s['confidence']:.2f})"
            rows.append({
                "Scenario": filename, "t_in": fmt_seconds(s["t_in"]),
                "t_out": fmt_seconds(s["t_out"]),
                "Δt": fmt_seconds(s["delta_t"], signed=True),
                "Leak X": (f"{s['coordinate_m']:.0f} m"
                           if s["coordinate_m"] is not None else "—"),
                "Segment": s["segment_code"] or "—", "Confidence": confidence,
                "Result": "LEAK LOCALIZED" if s["leak_detected"] else "NO LEAK"})
        except Exception as exc:
            rows.append({"Scenario": filename, "t_in": "—", "t_out": "—",
                         "Δt": "—", "Leak X": "—", "Segment": "—",
                         "Confidence": "—", "Result": f"ERROR: {exc}"})
    return pd.DataFrame(rows, columns=["Scenario", "t_in", "t_out", "Δt",
                                       "Leak X", "Segment", "Confidence",
                                       "Result"])


def render_validation() -> None:
    st.subheader("Validation — All Bundled Scenarios")
    st.caption("Runs the full detection/localization backend over every "
               "bundled scenario.")
    if st.button("Run validation on all bundled scenarios"):
        st.session_state.validation = run_validation()
    if st.session_state.validation is not None:
        st.dataframe(st.session_state.validation, hide_index=True,
                     use_container_width=True)
    else:
        st.caption("Validation has not been run yet in this session.")


# ----------------------------------------------------------------------
# Incident report (only once localized or the replay has completed)
# ----------------------------------------------------------------------
def build_report(df: pd.DataFrame, result: dict, localized: bool) -> str:
    ss = st.session_state
    ev_in, ev_out = result["inlet_event"], result["outlet_event"]
    lines = [
        "SUBSEA PIPELINE INCIDENT REPORT" if localized
        else "SUBSEA PIPELINE REPLAY REPORT — NO LEAK LOCALIZED",
        "TEAM PROTOCOL — NPW leak detection & localization", "=" * 62,
        f"Dataset          : {ss.dataset_label}",
        f"Samples          : {len(df)} ({float(df[TIME_COL].iloc[-1]):.2f} s "
        f"total; {ss.index + 1} processed)",
        "Method           : X = (L - C*dt) / 2, L = 10,000 m, "
        "C = 1,000 m/s, dt = t_out - t_in",
        f"Inlet transient  : {fmt_seconds(ev_in['time']) if ev_in else 'none confirmed'}",
        f"Outlet transient : {fmt_seconds(ev_out['time']) if ev_out else 'none confirmed'}",
        f"Delta t (dt)     : {fmt_seconds(result['delta_t'], signed=True)}",
    ]
    if localized:
        lines += [
            f"Leak position X  : {result['leak_coordinate']:.0f} m "
            f"+/- {UNCERTAINTY_M:.0f} m from inlet",
            f"Segment          : {result['segment_code']} "
            f"({segment_range(result['segment_code'])})",
            f"Confidence       : {fmt_confidence(result)}"]
    else:
        lines += ["Leak position X  : not localized",
                  "Conclusion       : no pair of confirmed inlet/outlet "
                  "transients; consistent with a no-leak / high-noise scenario."]
    lines += [
        f"Max inlet score  : {result['max_inlet_score']:.1f}",
        f"Max outlet score : {result['max_outlet_score']:.1f}",
        f"Alarm            : {'ACTIVE' if result['alarm'] else 'none'}",
        "Virtual isolation: " + (f"COMPLETE ({result['isolated_segment']})"
                                 if result["isolation_complete"]
                                 else "not initiated"),
        f"Affected segment : {result['segment_code'] or 'none'}",
        f"Final state      : {result['state']}",
        f"Replay status    : {replay_status()} at t = {result['time']:.2f} s"]
    return "\n".join(lines)


def render_report(df: pd.DataFrame, result: dict) -> None:
    st.subheader("Incident Report — TEAM PROTOCOL")
    if result["leak_coordinate"] is not None:
        report = build_report(df, result, localized=True)
        st.text_area("Incident report", report, height=340)
        st.download_button("Download TEAM PROTOCOL incident report", report,
                           file_name="team_protocol_incident_report.txt", mime="text/plain",
                           key="download_incident_report")
    elif st.session_state.completed:
        report = build_report(df, result, localized=False)
        st.text_area("No-leak report", report, height=340)
        st.download_button("Download TEAM PROTOCOL no-leak report", report,
                           file_name="team_protocol_no_leak_report.txt", mime="text/plain",
                           key="download_no_leak_report")
    else:
        st.info("The incident report is generated once a leak is localized "
                "or the replay completes. Press START to run the replay.")


# ----------------------------------------------------------------------
# Replay engine (runs last, after everything has rendered)
# ----------------------------------------------------------------------
def run_replay_engine(speed: float) -> None:
    ss = st.session_state
    if not ss.running:
        return
    df = ss.df
    if ss.index >= len(df) - 1:
        ss.running, ss.completed = False, True
        st.rerun()
    dt = float(df[TIME_COL].iloc[ss.index + 1] - df[TIME_COL].iloc[ss.index])
    time.sleep(min(max(dt, 0.0) / speed, 0.6))
    ss.index += 1
    row = df.iloc[ss.index]
    ss.history.append(ss.backend.process_sample(
        float(row[TIME_COL]), float(row[INLET_COL]), float(row[OUTLET_COL])))
    if ss.index >= len(df) - 1:
        ss.completed, ss.running = True, False
    st.rerun()


def main() -> None:
    st.set_page_config(
        page_title="Subsea Pipeline Digital Twin — Team Continuum V",
        page_icon="◉", layout="wide")
    inject_theme(); render_header(); ensure_state(); render_source()
    speed = render_controls()
    ss = st.session_state
    df, history, result = ss.df, ss.history, ss.history[-1]
    render_kpis(df, result); render_twin(result)
    render_charts(df, history, result); render_anomaly_section(result)
    render_validation(); render_report(df, result)
    run_replay_engine(speed)


if __name__ == "__main__":
    main()

# Subsea Pipeline Digital Twin

**Team Continuum V** — real-time subsea pipeline leak detection and
localization from inlet/outlet pressure telemetry, with an interactive
3D digital twin and simulated automated isolation.

Pipeline: **L = 10,000 m**, wave speed **C = 1000 m/s**, five 2-km
segments **S1** 0–2 km · **S2** 2–4 km · **S3** 4–6 km · **S4** 6–8 km ·
**S5** 8–10 km.

## How it works

1. **Detection** — a pressure transient is accepted only when a
   one-sample step drop of ≥ 1.0 bar stays ≥ 0.5 bar below the pre-event
   baseline median on the next sample (step + persistence). This rejects
   sensor-noise spikes that rebound immediately, so the high-noise
   no-leak scenario does not false-alarm. Inlet and outlet are detected
   independently, so leaks closer to the outlet (outlet hears the wave
   first) also localize.
2. **Localization** — Negative Pressure Wave timing:
   `X = (L − C·Δt) / 2` with `Δt = t_out − t_in` (negative when the
   outlet transient arrives first). Reported with ±100 m uncertainty
   (0.1 s sampling) and a confidence derived from step size and
   persistence, not a fixed label.
3. **Response** — affected segment identification, alarm, and virtual
   isolation, plus a downloadable incident report.

Anomaly scores use one identical capped robust z-score for both
channels, so inlet/outlet scores are directly comparable.

## Features

- Bundled demo scenarios (auto-loaded, no upload needed to demo):
  test dataset + BLIND_01–BLIND_07 with neutral labels that do not
  reveal the answer
- CSV/XLSX upload with documented schema and multi-sheet workbook
  support (sheet picker; `Read_Me`-style sheets are skipped)
- Telemetry replay: start / pause / reset, speed control, time scrubber
- Realistic 3D twin (Three.js): seabed, water fog, marine snow, light
  rays, flanges/valves at segment boundaries, inlet/outlet manifolds,
  blinking sensors, flow particles, leak plume + pulsing marker,
  NPW wave animation to both ends, camera fly-to-leak, view buttons.
  Three.js r149 is bundled locally (`assets/three.min.js`, MIT) and
  inlined into the scene, so the 3D twin works offline / with CDNs
  blocked. A Plotly fallback chart is also included.
- Pressure chart with picked `t_in` / `t_out` markers; anomaly chart
- One-click validation across all bundled scenarios
- Automatic incident / no-leak monitoring report with download

## Upload schema

CSV or XLSX with columns (name variants are accepted):

| Column | Notes |
|---|---|
| `Time (s)` | or `Relative Time (ms)`, or `Timestamp` |
| `Inlet Pressure (Bar)` | |
| `Outlet Pressure (Bar)` | |

## Run locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

Then open the printed local URL (default http://localhost:8501).
The test scenario loads automatically — press **START**.

## Test the detection backend (headless)

```bash
python tests/test_backend.py
# or: pytest tests/test_backend.py
```

Expected: test dataset 2.7 s / 6.9 s → 2900 m, S2; BLIND_01–06
localized in S1/S2/S2/S3/S4/S5; BLIND_07 no leak, no alarm.

## Deploy (Streamlit Community Cloud)

1. Push this repo to GitHub.
2. On https://share.streamlit.io create an app from the repo,
   main file `app.py`.
3. `requirements.txt`, the bundled `data/` scenarios and
   `assets/three.min.js` are picked up automatically. The 3D scene
   needs no CDN/internet access (Three.js is inlined).

## Project structure

```text
Subsea-Monitoring/
├── app.py            # Streamlit UI, replay, charts, validation, reports
├── backend.py        # detection (step+persistence) + NPW localization
├── twin3d.py         # embedded Three.js 3D scene
├── assets/
│   └── three.min.js  # bundled Three.js r149 (MIT), inlined, no CDN
├── requirements.txt
├── CHANGES.md
├── data/             # bundled demo scenarios (CSV)
│   ├── test_dataset.csv
│   └── BLIND_01.csv … BLIND_07.csv
└── tests/
    └── test_backend.py
```

## Tech stack

Python · Streamlit · Pandas · NumPy · Plotly · OpenPyXL · Three.js

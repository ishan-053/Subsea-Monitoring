# Changes — 2026-12-26 update

Fixes from the live-app review, plus the realistic 3D upgrade.

## Critical fix: transient picker (`backend.py`, rewritten)

- Old trigger (anomaly score ≥ 2.5) fired on baseline noise: on the test
  dataset it picked the inlet transient at **0.70 s** instead of 2.7 s,
  localizing to 1900 m / Segment 1 with fixed "CONFIDENCE HIGH".
- New rule — **step + persistence**: a transient needs a one-sample drop
  ≥ 1.0 bar that stays ≥ 0.5 bar below the pre-event baseline median on
  the next sample. Noise spikes that rebound are discarded.
- Inlet/outlet detected **independently** (old code required inlet
  first and rejected Δt ≤ 0, so outlet-first leaks could never
  localize). Δt = t_out − t_in may now be negative.
- Confidence is computed from step size + persistence (label + 0–1
  value), not fixed text. Position reported with ±100 m uncertainty.
- Anomaly scores: one identical capped (≤ 50) robust z-score for both
  channels (was live 1.35/0.18 vs report max 3.56/170.06 on different
  scales). UI labels current vs max.
- `analyze_samples` / `analyze_dataframe` helpers for validation/tests.

## Demo data (`data/`, new)

- Bundled `test_dataset.csv` + `BLIND_01.csv` … `BLIND_07.csv`
  (exported from the team's XLSX files, normalized columns).
- A scenario **auto-loads on open** (test dataset) with a selector
  including the outlet-first and no-leak cases — a judge can press
  START immediately. Upload is secondary, schema documented.

## Upload (`app.py`, rewritten 2949 → ~800 lines)

- Multi-sheet XLSX: usable sheets listed in a picker, `Read_Me`-style
  sheets skipped (old code read Read_Me, errored, and the whole
  dashboard disappeared). Errors are inline; previous dataset stays.
- Removing an upload clears stale state and returns to the demo.
- Column variants accepted: `Time (s)`, `Relative Time (ms)`,
  `Timestamp`, inlet/outlet pressure name variants.

## UI consolidation and state bugs

- One control set (START/PAUSE/RESET, speed, scrub slider) — duplicate
  Telemetry Replay / Time Machine controls and duplicate Anomaly
  Monitoring sections removed; duplicate `create_pipe_segment` gone.
- Status now reaches **COMPLETED** at 100% (was stuck on RUNNING).
- RESET clears the incident report/download; report appears only after
  localization or a completed no-leak run (which gets its own report).
- Consistent empty states (`—`), exact current-sample KPI pressures,
  pressure chart with dashed t_in/t_out markers and realistic axes,
  anomaly chart on a fixed 0–52 scale, scroll-zoom disabled.
- Header: Team Continuum V, NPW method, L/C, segment definitions;
  badge spacing fixed (`● SIMULATED REAL-TIME`).
- One-click validation table over all bundled scenarios.

## Realistic 3D (`twin3d.py`, new)

- Embedded Three.js scene: seabed with rocks, blue water fog, marine
  snow, light rays, depth readout, full 10 km pipe framed with
  concrete-coating bands, gold flanges + red isolation valves every
  2 km (S1–S5 labels), inlet/outlet manifolds with blinking sensor
  nodes, flow particles, leak bubble plume + pulsing red marker pinned
  at the leak point, affected segment turns red, NPW wave rings race
  from the leak to both ends with t_in/t_out in the HUD, slow idle
  orbit, drag orbit + scroll zoom, Overview/Top/Leak view buttons,
  camera flies to the leak on localization.
- Scene HTML is cached by state bucket so the iframe is not rebuilt on
  every replay tick. Plotly 3D fallback in an expander if the Three.js
  CDN is blocked (CDN needs viewer internet access).

## Tests

`python tests/test_backend.py` — all 8 scenarios, exact:

| Scenario | t_in (s) | t_out (s) | Δt (s) | X (m) | Segment | Confidence | Result |
|---|---|---|---|---|---|---|---|
| test_dataset | 2.70 | 6.90 | +4.20 | 2900 | S2 | HIGH (0.85) | LEAK |
| BLIND_01 | 2.10 | 9.70 | +7.60 | 1200 | S1 | HIGH (1.00) | LEAK |
| BLIND_02 | 2.70 | 7.10 | +4.40 | 2800 | S2 | HIGH (1.00) | LEAK |
| BLIND_03 | 3.20 | 6.00 | +2.80 | 3600 | S2 | HIGH (1.00) | LEAK |
| BLIND_04 | 1.90 | 3.10 | +1.20 | 4400 | S3 | HIGH (1.00) | LEAK |
| BLIND_05 | 7.50 | 3.90 | −3.60 | 6800 | S4 | HIGH (1.00) | LEAK |
| BLIND_06 | 9.60 | 2.00 | −7.60 | 8800 | S5 | HIGH (1.00) | LEAK |
| BLIND_07 | — | — | — | — | — | — | NO LEAK, no alarm |

Also verified: `py_compile` on all modules; Streamlit AppTest load
(auto-loaded demo, no exceptions), validation button table, scrub to
end (ISOLATED, 2900 m S2, exact final pressures 60.068/55.115 bar),
RESET clears report, BLIND_07 end state NORMAL with no-leak report,
multi-sheet XLSX upload (7 usable sheets, BLIND_05 → 6800 m S4);
headless server health check `ok`, HTTP 200, no tracebacks in log.

## v2 fix — 2026-12-26 (on top of c183ae0)

- **3D scene blank on the live app**: the Three.js CDN URL used in v1
  (`.../three.js/r149/three.min.js`) returns 404. Three.js **r149 is
  now bundled locally** at `assets/three.min.js` (MIT license header
  preserved) and inlined into the scene HTML by `twin3d.py` — no CDN
  or internet access needed for the 3D twin. Fallback message + Plotly
  fallback kept for WebGL-off / missing-asset cases. Twin HTML cache
  capped at 12 buckets (each cached scene now carries the inlined
  library, ~0.6 MB).
- **Stray "None" pill** removed: metrics whose delta is `None`
  (transient/segment/isolation before detection) no longer pass a
  delta argument to `st.metric`.
- **Neutral scenario labels**: selector, dataset caption and incident
  report now say "Test dataset" / "BLIND_0X — blind scenario" instead
  of revealing outlet-first / no-leak answers. Validation table still
  shows full results. Internal filenames unchanged.
- **Plotly fallback**: INLET/OUTLET labels offset inward, x-range
  padded (−700…10,700 m), margins added — INLET no longer clipped.
- **KPI pressure delta**: shown as words ("5.680 bar below baseline")
  instead of a signed delta with a misleading arrow.

## v3 — 2026-12-26 (on top of v2)

- **Sea decoration removed** from the 3D twin: seabed, rocks, marine
  snow, light rays, water fog and depth/seabed HUD readouts are gone;
  clean dark background instead. All pipe animation kept unchanged:
  segments/coating bands, flanges/valves, S1–S5 labels, manifolds,
  blinking sensors, flow particles, leak plume + pulsing marker,
  red affected segment, NPW wave rings, idle orbit, drag/zoom,
  Overview/Top/Leak buttons, fly-to-leak.
- **Report download renamed to TEAM PROTOCOL**: incident and no-leak
  report text, report section heading, download buttons and filenames
  (`team_protocol_incident_report.txt` /
  `team_protocol_no_leak_report.txt`). App header/title unchanged.

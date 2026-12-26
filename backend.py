"""Detection and NPW localization backend for the subsea pipeline twin.

Design notes (2026-12-26 fix):
- A transient is only accepted when a one-sample pressure *step* of at
  least ``step_threshold`` bar is followed by a confirmation sample that
  is still at least ``persistence_threshold`` bar below the pre-event
  baseline median.  The old score-only trigger fired on baseline noise
  (inlet picked at 0.70 s instead of 2.7 s on the test dataset) and the
  persistence check rejects the high-noise no-leak scenario, whose large
  one-sample dips rebound on the very next sample.
- Inlet and outlet are detected independently, so outlet-first leaks
  (leak closer to the outlet) localize correctly with a negative dt.
- Anomaly scores use one identical, capped robust-z formula for both
  channels, so inlet/outlet scores are directly comparable.
"""

from __future__ import annotations

import math
from statistics import median

import numpy as np


class PipelineBackend:
    def __init__(
        self,
        pipeline_length: float = 10000.0,
        wave_speed: float = 1000.0,
        num_segments: int = 5,
        step_threshold: float = 1.0,
        persistence_threshold: float = 0.5,
    ):
        self.pipeline_length = float(pipeline_length)
        self.wave_speed = float(wave_speed)
        self.num_segments = int(num_segments)
        self.step_threshold = float(step_threshold)
        self.persistence_threshold = float(persistence_threshold)
        # Kept for backwards compatibility with the old UI.
        self.anomaly_threshold = self.step_threshold
        self.confirmation_threshold = self.step_threshold
        self.reset()

    # ------------------------------------------------------------------
    def reset(self):
        self.previous_inlet = None
        self.previous_outlet = None
        self._inlet_pressures: list[float] = []
        self._outlet_pressures: list[float] = []
        self._inlet_dps: list[float] = []
        self._outlet_dps: list[float] = []

        self.inlet_baseline = None
        self.outlet_baseline = None

        self.inlet_candidate = None
        self.outlet_candidate = None
        self.inlet_event = None
        self.outlet_event = None

        self.localization = None
        self.leak_coordinate = None
        self.segment = None
        self.segment_code = None
        self.delta_t = None
        self.confidence = None
        self.confidence_label = None

        self.state = "NORMAL"
        self.alarm = False
        self.isolation_required = False
        self.isolation_initiated = False
        self.isolation_complete = False
        self.isolated_segment = None
        self.events: list[dict] = []
        self.max_inlet_score = 0.0
        self.max_outlet_score = 0.0
        self.sample_count = 0

    # ------------------------------------------------------------------
    # Scoring: identical capped robust z-score for both channels.
    # ------------------------------------------------------------------
    @staticmethod
    def _robust_sigma(dps: list[float]) -> float:
        """Noise sigma from prior small steps only (events excluded)."""
        small = [d for d in dps[-80:] if abs(d) < 1.0]
        if len(small) < 3:
            return 0.05
        med = median(small)
        mad = median([abs(d - med) for d in small])
        sigma = 1.4826 * mad
        # Floor avoids absurd scores on near-noiseless channels.
        return max(sigma, 0.05)

    def anomaly_score(self, dp: float, dps: list[float]) -> float:
        return float(min(abs(dp) / self._robust_sigma(dps), 50.0))

    # Backwards-compatible name.
    def modified_z_score(self, value, history):
        return self.anomaly_score(float(value), list(history))

    def health_status(self, pressure, baseline):
        if not baseline:
            return "GREEN"
        ratio = pressure / baseline
        if ratio >= 0.95:
            return "GREEN"
        if ratio >= 0.80:
            return "YELLOW"
        if ratio >= 0.60:
            return "ORANGE"
        return "RED"

    def get_segment(self, coordinate):
        seg_len = self.pipeline_length / self.num_segments
        number = int(float(coordinate) // seg_len) + 1
        number = min(max(number, 1), self.num_segments)
        return f"SEGMENT {number}"

    def get_segment_code(self, coordinate):
        return "S" + self.get_segment(coordinate).split()[-1]

    # ------------------------------------------------------------------
    def _baseline(self, pressures: list[float]):
        """Median of recent pre-event pressures (robust to noise)."""
        window = pressures[-20:] if pressures else []
        return float(median(window)) if window else None

    def _check_channel(self, channel, time, pressure, dp, score):
        """Candidate -> confirmed transient state machine for one channel."""
        event = getattr(self, f"{channel}_event")
        if event is not None:
            return
        candidate = getattr(self, f"{channel}_candidate")
        pressures = getattr(self, f"_{channel}_pressures")

        if candidate is not None:
            # Confirmation sample: must stay well below pre-event baseline.
            if candidate["baseline"] - pressure >= self.persistence_threshold:
                confirmed = dict(candidate)
                confirmed["confirmed_time"] = time
                confirmed["persistence"] = candidate["baseline"] - pressure
                setattr(self, f"{channel}_event", confirmed)
                setattr(self, f"{channel}_candidate", None)
                if self.state == "NORMAL":
                    self.state = "ANOMALY"
                self.alarm = True
                self.events.append({
                    "time": candidate["time"],
                    "type": f"{channel.upper()}_TRANSIENT",
                    "message": (
                        f"{channel.capitalize()} transient at "
                        f"{candidate['time']:.2f} s "
                        f"(step {candidate['dp']:.2f} bar, "
                        f"score {candidate['score']:.1f})"
                    ),
                })
                self._maybe_localize(time)
            else:
                # Rebounded: noise spike, discard and keep watching.
                setattr(self, f"{channel}_candidate", None)
            return

        if dp <= -self.step_threshold:
            baseline = self._baseline(pressures[:-1]) if len(pressures) > 1 else pressure - dp
            if baseline is None:
                baseline = pressure - dp
            setattr(self, f"{channel}_candidate", {
                "time": float(time),
                "score": float(score),
                "dp": float(dp),
                "baseline": float(baseline),
            })

    def _maybe_localize(self, now):
        if self.inlet_event is None or self.outlet_event is None:
            return
        if self.localization is not None:
            return
        tin = self.inlet_event["time"]
        tout = self.outlet_event["time"]
        self.delta_t = tout - tin  # negative when outlet hears it first
        x = (self.pipeline_length - self.wave_speed * self.delta_t) / 2.0
        x = max(0.0, min(self.pipeline_length, x))
        self.leak_coordinate = x
        self.segment = self.get_segment(x)
        self.segment_code = self.get_segment_code(x)

        # Confidence from pick quality, not a fixed label.
        steps = [abs(self.inlet_event["dp"]), abs(self.outlet_event["dp"])]
        persists = [self.inlet_event["persistence"], self.outlet_event["persistence"]]
        step_quality = min(1.0, min(steps) / 3.0)
        persist_quality = min(1.0, min(persists) / 1.0)
        self.confidence = round(0.5 * step_quality + 0.5 * persist_quality, 3)
        self.confidence_label = (
            "HIGH" if self.confidence >= 0.75
            else "MEDIUM" if self.confidence >= 0.45
            else "LOW"
        )
        self.localization = {
            "inlet_time": tin,
            "outlet_time": tout,
            "delta_t": self.delta_t,
            "coordinate": x,
            "segment": self.segment,
            "segment_code": self.segment_code,
            "confidence": self.confidence,
            "confidence_label": self.confidence_label,
            # 0.1 s sampling -> roughly +/-50-100 m; report a range.
            "uncertainty_m": 100.0,
        }
        self.state = "LOCALIZED"
        self.alarm = True
        self.events.append({
            "time": now, "type": "LOCALIZATION",
            "message": f"Leak localized at {x:.0f} m ({self.segment_code})",
        })
        self.initiate_isolation(now)

    def localize(self):
        """Backwards-compatible explicit localization entry point."""
        self._maybe_localize(
            max(
                self.inlet_event["time"] if self.inlet_event else 0.0,
                self.outlet_event["time"] if self.outlet_event else 0.0,
            )
        )

    def initiate_isolation(self, time):
        if self.leak_coordinate is None or self.isolation_initiated:
            return
        self.isolation_required = True
        self.isolation_initiated = True
        self.isolated_segment = self.segment
        self.events.append({
            "time": time, "type": "ISOLATION_INITIATED",
            "message": f"Virtual isolation initiated for {self.isolated_segment}",
        })
        self.isolation_complete = True
        self.events.append({
            "time": time, "type": "ISOLATION_COMPLETE",
            "message": f"Virtual isolation completed for {self.isolated_segment}",
        })
        self.state = "ISOLATED"

    # ------------------------------------------------------------------
    def process_sample(self, time, inlet_pressure, outlet_pressure):
        time = float(time)
        inlet_pressure = float(inlet_pressure)
        outlet_pressure = float(outlet_pressure)
        self.sample_count += 1

        if self.previous_inlet is None:
            self.previous_inlet = inlet_pressure
            self.previous_outlet = outlet_pressure
            self._inlet_pressures.append(inlet_pressure)
            self._outlet_pressures.append(outlet_pressure)
            self.inlet_baseline = inlet_pressure
            self.outlet_baseline = outlet_pressure
            return self._result(time, inlet_pressure, outlet_pressure, 0.0, 0.0)

        inlet_dp = inlet_pressure - self.previous_inlet
        outlet_dp = outlet_pressure - self.previous_outlet
        inlet_score = self.anomaly_score(inlet_dp, self._inlet_dps)
        outlet_score = self.anomaly_score(outlet_dp, self._outlet_dps)
        self.max_inlet_score = max(self.max_inlet_score, inlet_score)
        self.max_outlet_score = max(self.max_outlet_score, outlet_score)

        self._inlet_pressures.append(inlet_pressure)
        self._outlet_pressures.append(outlet_pressure)
        # Baselines track pre-event operation only.
        if self.inlet_event is None and self.inlet_candidate is None:
            self.inlet_baseline = self._baseline(self._inlet_pressures)
        if self.outlet_event is None and self.outlet_candidate is None:
            self.outlet_baseline = self._baseline(self._outlet_pressures)

        self._check_channel("inlet", time, inlet_pressure, inlet_dp, inlet_score)
        self._check_channel("outlet", time, outlet_pressure, outlet_dp, outlet_score)

        self._inlet_dps.append(inlet_dp)
        self._outlet_dps.append(outlet_dp)
        self.previous_inlet = inlet_pressure
        self.previous_outlet = outlet_pressure
        return self._result(
            time, inlet_pressure, outlet_pressure,
            inlet_dp, outlet_dp, inlet_score, outlet_score,
        )

    def _result(self, time, inlet_pressure, outlet_pressure,
                inlet_dp, outlet_dp, inlet_score=0.0, outlet_score=0.0):
        return {
            "time": time,
            "inlet_pressure": inlet_pressure,
            "outlet_pressure": outlet_pressure,
            "inlet_dp": inlet_dp,
            "outlet_dp": outlet_dp,
            "inlet_score": inlet_score,
            "outlet_score": outlet_score,
            "inlet_health": self.health_status(inlet_pressure, self.inlet_baseline),
            "outlet_health": self.health_status(outlet_pressure, self.outlet_baseline),
            "inlet_baseline": self.inlet_baseline,
            "outlet_baseline": self.outlet_baseline,
            "state": self.state,
            "alarm": self.alarm,
            "inlet_event": self.inlet_event,
            "outlet_event": self.outlet_event,
            "inlet_candidate": self.inlet_candidate,
            "outlet_candidate": self.outlet_candidate,
            "delta_t": self.delta_t,
            "leak_coordinate": self.leak_coordinate,
            "segment": self.segment,
            "segment_code": self.segment_code,
            "confidence": self.confidence,
            "confidence_label": self.confidence_label,
            "isolation_required": self.isolation_required,
            "isolation_initiated": self.isolation_initiated,
            "isolation_complete": self.isolation_complete,
            "isolated_segment": self.isolated_segment,
            "events": list(self.events),
            "max_inlet_score": self.max_inlet_score,
            "max_outlet_score": self.max_outlet_score,
        }


def analyze_samples(times, inlet, outlet, **backend_kwargs) -> dict:
    """Run a fresh backend over a full scenario; return a summary dict."""
    backend = PipelineBackend(**backend_kwargs)
    last = None
    for t, pin, pout in zip(times, inlet, outlet):
        if any(v is None or (isinstance(v, float) and math.isnan(v))
               for v in (t, pin, pout)):
            continue
        last = backend.process_sample(float(t), float(pin), float(pout))
    return {
        "leak_detected": backend.localization is not None,
        "alarm": backend.alarm,
        "state": backend.state,
        "t_in": backend.inlet_event["time"] if backend.inlet_event else None,
        "t_out": backend.outlet_event["time"] if backend.outlet_event else None,
        "delta_t": backend.delta_t,
        "coordinate_m": backend.leak_coordinate,
        "segment": backend.segment,
        "segment_code": backend.segment_code,
        "confidence": backend.confidence,
        "confidence_label": backend.confidence_label,
        "max_inlet_score": backend.max_inlet_score,
        "max_outlet_score": backend.max_outlet_score,
        "events": list(backend.events),
        "last_result": last,
        "backend": backend,
    }


def analyze_dataframe(df, time_col="Time (s)",
                      inlet_col="Inlet Pressure (Bar)",
                      outlet_col="Outlet Pressure (Bar)", **kwargs) -> dict:
    return analyze_samples(
        np.asarray(df[time_col], dtype=float),
        np.asarray(df[inlet_col], dtype=float),
        np.asarray(df[outlet_col], dtype=float),
        **kwargs,
    )

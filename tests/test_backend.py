"""Headless detection tests over the bundled scenarios.

Run with either:
    python tests/test_backend.py
    pytest tests/test_backend.py
"""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend import analyze_dataframe  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "data"

# filename -> (t_in, t_out, coordinate_m, segment_code); None = no leak.
EXPECTED = {
    "test_dataset.csv": (2.7, 6.9, 2900, "S2"),
    "BLIND_01.csv": (2.1, 9.7, 1200, "S1"),
    "BLIND_02.csv": (2.7, 7.1, 2800, "S2"),
    "BLIND_03.csv": (3.2, 6.0, 3600, "S2"),
    "BLIND_04.csv": (1.9, 3.1, 4400, "S3"),
    "BLIND_05.csv": (7.5, 3.9, 6800, "S4"),   # outlet hears it first
    "BLIND_06.csv": (9.6, 2.0, 8800, "S5"),   # outlet hears it first
    "BLIND_07.csv": None,                     # high-noise no-leak case
}


def run_all():
    results = {}
    for filename, expected in EXPECTED.items():
        df = pd.read_csv(DATA / filename)
        res = analyze_dataframe(df)
        results[filename] = res
        if expected is None:
            assert not res["leak_detected"], f"{filename}: false leak"
            assert not res["alarm"], f"{filename}: false alarm"
            assert res["state"] == "NORMAL", f"{filename}: state {res['state']}"
        else:
            t_in, t_out, coord, segment = expected
            assert res["leak_detected"], f"{filename}: leak missed"
            assert abs(res["t_in"] - t_in) <= 0.1, (filename, res["t_in"])
            assert abs(res["t_out"] - t_out) <= 0.1, (filename, res["t_out"])
            assert abs(res["coordinate_m"] - coord) <= 100, (
                filename, res["coordinate_m"])
            assert res["segment_code"] == segment, (filename, res["segment_code"])
    return results


def test_all_scenarios():
    run_all()


if __name__ == "__main__":
    for name, res in run_all().items():
        print(
            f"{name:18s} t_in={res['t_in']} t_out={res['t_out']} "
            f"X={res['coordinate_m']} segment={res['segment_code']} "
            f"confidence={res['confidence_label']} state={res['state']} "
            f"alarm={res['alarm']}"
        )
    print("ALL SCENARIO TESTS PASSED")

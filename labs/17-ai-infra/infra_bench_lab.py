import argparse
import csv
from math import ceil
from statistics import median
import sys
import unittest


def report(rows, *, window_seconds, gpu_hours, gpu_hourly_price):
    if not rows or window_seconds <= 0 or gpu_hours < 0 or gpu_hourly_price < 0:
        raise ValueError("invalid measurement window")
    for row in rows:
        if not 0 <= row["queued_at"] <= row["start_at"] <= row["end_at"] <= window_seconds:
            raise ValueError("timestamps must be in the same measurement window")
        if row["audio_seconds"] <= 0 or row["status"] not in {"ok", "failed", "timeout"}:
            raise ValueError("invalid task row")

    completed_latencies = sorted(
        row["end_at"] - row["queued_at"] for row in rows if row["status"] == "ok"
    )
    queue_wait = [row["start_at"] - row["queued_at"] for row in rows]
    audio_seconds = sum(row["audio_seconds"] for row in rows if row["status"] == "ok")
    completed_audio_hours = audio_seconds / 3600
    return {
        "submitted": len(rows),
        "completed": len(completed_latencies),
        "timeouts": sum(row["status"] == "timeout" for row in rows),
        "p95_completed_seconds": (
            completed_latencies[ceil(0.95 * len(completed_latencies)) - 1]
            if completed_latencies else None
        ),
        "p50_queue_seconds": median(queue_wait),
        "audio_seconds_per_second": audio_seconds / window_seconds,
        "gpu_cost_per_audio_hour": (
            gpu_hours * gpu_hourly_price / completed_audio_hours
            if completed_audio_hours else None
        ),
    }


def load_csv(path):
    with open(path, newline="", encoding="utf-8") as source:
        return [
            dict(status=row["status"], **{
                field: float(row[field])
                for field in ("queued_at", "start_at", "end_at", "audio_seconds")
            })
            for row in csv.DictReader(source)
        ]


class BenchmarkTests(unittest.TestCase):
    def test_failed_work_is_not_credited_as_audio_throughput(self):
        rows = [
            dict(status="ok", queued_at=0, start_at=1, end_at=4, audio_seconds=60),
            dict(status="ok", queued_at=1, start_at=4, end_at=8, audio_seconds=120),
            dict(status="timeout", queued_at=2, start_at=4, end_at=10, audio_seconds=200),
        ]
        actual = report(rows, window_seconds=10, gpu_hours=0.05, gpu_hourly_price=4)
        self.assertEqual((actual["submitted"], actual["completed"], actual["timeouts"]), (3, 2, 1))
        self.assertEqual(actual["p50_queue_seconds"], 2)
        self.assertEqual(actual["p95_completed_seconds"], 7)
        self.assertEqual(actual["audio_seconds_per_second"], 18)
        self.assertAlmostEqual(actual["gpu_cost_per_audio_hour"], 4)

    def test_all_failed_has_no_success_latency_or_unit_cost(self):
        row = dict(status="failed", queued_at=0, start_at=1, end_at=2, audio_seconds=60)
        actual = report([row], window_seconds=10, gpu_hours=0.05, gpu_hourly_price=4)
        self.assertIsNone(actual["p95_completed_seconds"])
        self.assertIsNone(actual["gpu_cost_per_audio_hour"])
        self.assertEqual(actual["audio_seconds_per_second"], 0)


if __name__ == "__main__":
    if "--csv" in sys.argv:
        parser = argparse.ArgumentParser()
        parser.add_argument("--csv", required=True)
        parser.add_argument("--window-seconds", type=float, required=True)
        parser.add_argument("--gpu-hours", type=float, required=True)
        parser.add_argument("--gpu-hourly-price", type=float, required=True)
        args = parser.parse_args()
        print(report(load_csv(args.csv), window_seconds=args.window_seconds,
                     gpu_hours=args.gpu_hours, gpu_hourly_price=args.gpu_hourly_price))
    else:
        unittest.main(verbosity=2)

"""Time the Windows HLS probe from process launch through a 5-second seek.

Both probes use the same synthetic upstream, loopback relay, native Media
Foundation readers and trace markers. No external service or account.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
from statistics import quantiles
import subprocess
import sys
import tempfile
import threading
import time

import hls_identity

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bloodcue-core/tests"))
from daily import verify


def measure(exe, fixture):
    with tempfile.TemporaryDirectory(prefix="BloodCueStreamProbe-Hls-") as d:
        media = Path(d) / "mock-hls"
        shutil.copytree(fixture, media)
        hls_identity.install_keys(media)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("BLOOD_", "BLOODCUE_"))}
        env.update(BLOOD_TRACE="1", BLOODCUE_ENGINE="decode")
        command = [exe, "--profile-dir", d, "--demo"]
        before = time.perf_counter_ns()
        with subprocess.Popen(command, env=env, stdout=subprocess.PIPE) as child:
            timeout = threading.Timer(60, child.kill)
            timeout.start()
            stamps = {}
            try:
                for line in child.stdout:
                    if line.startswith(b"engine=decoded-"):
                        stamps[line.strip()] = (time.perf_counter_ns() - before) / 1e6
                if child.wait() != 0:
                    raise RuntimeError("HLS playback probe failed")
            finally:
                timeout.cancel()
                if child.poll() is None:
                    child.kill()
        video = stamps[b"engine=decoded-video"]
        audio = stamps[b"engine=decoded-pcm"]
        seek = stamps[b"engine=decoded-seek"]
        if not 0 < video <= audio <= seek:
            raise RuntimeError("Invalid decoder timing order")
        return dict(video_ms=video, both_ms=audio, seek_ms=seek-audio)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("fixture", type=Path)
    p.add_argument("reference", type=Path)
    p.add_argument("reference_sha")
    p.add_argument("candidate", type=Path)
    p.add_argument("candidate_sha")
    p.add_argument("--runs", type=int, default=5)
    args = p.parse_args()
    if os.name != "nt" or args.runs < 3:
        p.error("Run on Windows with at least three trials")
    verify(args.reference, args.reference_sha)
    verify(args.candidate, args.candidate_sha)
    manifest = (args.fixture / "index.m3u8").read_text("utf-8")
    if "RESOLUTION=1920x1080,FRAME-RATE=60.000" not in manifest:
        p.error("Use the protected 1080p60 fixture")
    builds = [("release", args.reference.resolve()), ("pr", args.candidate.resolve())]
    values = {label: [] for label, _ in builds}
    for _, exe in builds:
        measure(exe, args.fixture)
    for trial in range(args.runs):
        for label, exe in (builds if trial % 2 == 0 else reversed(builds)):
            row = measure(exe, args.fixture)
            print("hls-sample", label, trial, json.dumps(row), flush=True)
            values[label].append(row)
    for label, rows in values.items():
        stats = {k: [round(v, 3) for v in quantiles([r[k] for r in rows], method="inclusive")] for k in rows[0]}
        print("hls-quartiles", label, json.dumps(stats), flush=True)


if __name__ == "__main__":
    main()

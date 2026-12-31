"""Time the Windows HLS probe from process launch through a 5-second seek.

Both probes use the same synthetic upstream, loopback relay, native Media
Foundation readers and trace markers. No external service or account.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
from statistics import quantiles
import struct
import subprocess
import sys
import tempfile
import threading
import time

import hls_identity
from hls_probe import probe_environment

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bloodcue-core/tests"))
from daily import verify


def protected_fixture(folder):
    """Check the generated split tracks before warming either executable."""
    master = (folder / "index.m3u8").read_text("utf-8")
    if ("RESOLUTION=1920x1080,FRAME-RATE=60.000" not in master or 'URI="audio.m3u8"' not in master
            or [s for s in master.splitlines() if s and not s.startswith("#")] != ["video.m3u8"]):
        raise ValueError("Use the protected 1080p60 fixture")
    # In this generated split fixture the AVC sample entry stays clear.
    # Check its coded dimensions independently of the master playlist.
    init_video = (folder / "v-init.cmfv").read_bytes()
    sample = init_video.index(b"avc1", init_video.index(b"stsd") + 16)
    if len(init_video) < sample + 32 or struct.unpack_from(">HH", init_video, sample + 28) != (1920, 1080):
        raise ValueError("Expected 1920x1080 video in the protected fixture")
    names = {"index.m3u8", "video.m3u8", "audio.m3u8"}
    for track in ("video", "audio"):
        kind = track[0]
        init = f"{kind}-init.cmf{kind}"
        protected = False
        parts = 0
        for line in (folder / f"{track}.m3u8").read_text("utf-8").splitlines():
            if line.startswith("#EXT-X-KEY:"):
                protected = (line.startswith("#EXT-X-KEY:METHOD=AES-128,") and
                             re.search(r',URI="(?:/fixture/)?k[0-6]\.key"(?:,|$)', line) is not None)
            elif line.startswith("#EXT-X-MAP:"):
                if not line.endswith(f'/{init}"') or protected != (track == "audio"):
                    raise ValueError(f"Unexpected {track} initialization map")
                names.add(init)
            elif line and not line.startswith("#"):
                # The generated identity fixture deliberately leaves part 5 clear.
                name = f"{kind}{parts}.cmf{kind}"
                if not line.endswith("/" + name) or protected != (parts != 5):
                    raise ValueError(f"Unexpected {track} protection or fragment at {parts}")
                names.add(name)
                parts += 1
        if init not in names or not 8 <= parts <= 9:
            raise ValueError(f"Incomplete {track} fixture")
    return {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in sorted(names)}


def measure(exe, fixture, expected):
    with tempfile.TemporaryDirectory(prefix="BloodCueStreamProbe-Hls-") as d:
        media = Path(d) / "mock-hls"
        shutil.copytree(fixture, media)
        for name, digest in expected.items():
            verify(media / name, digest)
        hls_identity.install_keys(media)
        env = probe_environment(BLOOD_TRACE="1", BLOODCUE_ENGINE="decode")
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
    try:
        expected = protected_fixture(args.fixture)
    except (OSError, ValueError) as error:
        p.error(str(error))
    builds = [("release", args.reference.resolve()), ("pr", args.candidate.resolve())]
    values = {label: [] for label, _ in builds}
    for _, exe in builds:
        measure(exe, args.fixture, expected)
    for trial in range(args.runs):
        for label, exe in (builds if trial % 2 == 0 else reversed(builds)):
            row = measure(exe, args.fixture, expected)
            print("hls-sample", label, trial, json.dumps(row), flush=True)
            values[label].append(row)
    for label, rows in values.items():
        stats = {k: [round(v, 3) for v in quantiles([r[k] for r in rows], method="inclusive")] for k in rows[0]}
        print("hls-quartiles", label, json.dumps(stats), flush=True)


if __name__ == "__main__":
    main()

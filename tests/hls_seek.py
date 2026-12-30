"""Measure native MF Range behaviour and actual WinHTTP body reads on generated HLS."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from seek_origin import digest, origin

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bloodcue-core/tests"))
import daily
import renderer


def report(trace, label):
    lines = [daily.fields(line) for line in trace if line.startswith("seekdiag=")]
    events = sorted([{k: int(v) if v.isdecimal() else v for k, v in r.items()} for r in lines],
                    key=lambda e: e["us"])
    begins = [r for r in events if r["seekdiag"] == "begin"]
    parts = {r["us"]: r["part"] for r in events if r["seekdiag"] == "fetch"}
    listeners = {r["id"]: r["us"] for r in events if r["seekdiag"] == "listen"}
    seen = Counter()
    results = []
    for i, begin in enumerate([dict(us=0, gen=0, second=0)] + begins):
        start = begin["us"]
        end = begins[i]["us"] if i < len(begins) else sys.maxsize
        period = [r for r in events if start <= r["us"] < end]

        def select(kind):
            return [r for r in period if r["seekdiag"] == kind]

        reads = select("read")
        fetches = [r["part"] for r in select("fetch")]
        totals = Counter()
        for r in reads:
            totals[parts[r["start"]]] += r["bytes"]
        windows = select("window")
        accepts = [r["us"] - listeners[r["id"]] for r in select("accept")]
        point = dict(gen=i, second=begin["second"], bytes=sum(totals.values()),
                     old_bytes=sum(r["bytes"] for r in reads if r["start"] < start),
                     parts=fetches, repeats=[p for p in fetches if seen[p]],
                     hits=[r["group"] for r in windows if r["hit"] == "true"],
                     misses=[r["group"] for r in windows if r["hit"] == "false"],
                     ranges=[[r["id"], r["start"], r["end"]] for r in select("range")],
                     accept_us=max(accepts, default=0))
        seen.update(fetches)
        if i and select("present"):
            shown = select("present")[0]
            ready = select("primed")[0]
            point.update(target_ms=begin["target"]/10000, video_ms=ready["video"]/10000,
                         marker=ready["marker"], hz=shown["hz"], decoded=ready["decoded"],
                         ready_ms=(ready["us"]-start)/1000, present_ms=(shown["us"]-start)/1000,
                         audio_ms=(shown["audio_us"]-start)/1000,
                         to_present_bytes=sum(r["bytes"] for r in reads if r["us"] <= shown["us"]))
            if select("progress"):
                progress = select("progress")[0]
                point.update(av_ms=(progress["audio"]-progress["video"])/10000,
                             underruns=progress["underruns"])
        print(label, json.dumps(point, separators=(",", ":")), flush=True)
        results.append(point)
    return results


def trial(exe, folder, logs, speed, mode):
    label = f"{mode}-{speed}x"
    with tempfile.TemporaryDirectory(prefix="BloodCueStreamProbe-Hls-") as root, origin(folder) as (port, requests):
        profile = Path(root)
        daily.profile(profile, "Stream", renderer=mode)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("BLOOD_", "BLOODCUE_"))}
        env.update(BLOOD_TRACE="1", BLOOD_POC_SPEED=str(speed), BLOODCUE_ENGINE="1",
                   BLOODCUE_HLS_RENDER="pcm", BLOODCUE_SEEK_PORT=str(port), BLOODCUE_TEST_DIR=root)
        proc = subprocess.run([exe, "--profile-dir", root, "--demo"], cwd=exe.parent, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=145,
                              encoding="utf-8", errors="replace")
    trace = proc.stdout.splitlines()
    rows = [daily.fields(s) for s in trace]
    kept = [s for s in trace if s.startswith(("seekdiag=", "relaydiag=", "engine=", "contract=",
                                             "renderer=", "pipeline=", "error=", "video=", "display=",
                                             "event=seek ", "event=avc_seek ", "event=tick "))]
    (logs / f"{label}.log").write_text("\n".join(kept) + "\n", encoding="utf-8")
    (logs / f"{label}-origin.json").write_text(json.dumps(requests, indent=2) + "\n")
    for line in kept:
        if line.startswith(("error=", "renderer=", "pipeline=", "seekdiag=stall", "relaydiag=error")):
            print(label, line, flush=True)
    results = report(kept, label)
    (logs / f"{label}.json").write_text(json.dumps(results, indent=2) + "\n")
    if proc.returncode or "contract=hls-seek" not in trace or len(results) != 10:
        raise RuntimeError(f"Seek trial {label} exited with {proc.returncode}")
    renderer.pipeline_details(rows, mode, check_native=True)
    if not any(r.get("engine") == "synthetic-pcm-clock" for r in rows):
        raise RuntimeError("Missing the independent audio clock")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe-sha", required=True)
    parser.add_argument("--manifest-sha", required=True)
    parser.add_argument("--logs", type=Path, default=ROOT / "dist/seek-logs")
    args = parser.parse_args()
    folder = ROOT / "dist/seek-hls"
    exe = ROOT / "dist/BloodCueStreamProbe.exe"
    daily.verify(exe, args.probe_sha)
    daily.verify(folder / "manifest.json", args.manifest_sha)
    media = json.loads((folder / "manifest.json").read_bytes())
    if media != {f.name: digest(f) for f in folder.iterdir() if f.name != "manifest.json"}:
        raise ValueError("Fixture mismatch")
    args.logs.mkdir(parents=True)
    shutil.copyfile(ROOT / "bloodcue-core/testdata/sync.mp4", exe.parent / "sync.mp4")
    failures = []
    for speed in (1, 2):
        for mode in renderer.trial_order(0, speed):
            try:
                trial(exe, folder, args.logs, speed, mode)
            except (RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
                print(exc, flush=True)
                failures.append(f"{mode} {speed}x")
    if failures:
        raise RuntimeError("Failed trials " + ", ".join(failures))


if __name__ == "__main__":
    main()

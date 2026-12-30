"""Compare Stream's three playback paths on one pinned, loopback-only HLS rendition.

Only --generate invokes FFmpeg. All Windows trials use the CI probe, a
fresh profile and the same 16-second generated clip as the packaged run.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "bloodcue-core" / "tests"
sys.path.insert(0, str(CORE))
import daily
import renderer

BINARY = "BloodCueStreamProbe.exe"
ALLOWED = ("candidate=", "support=", "texture=", "h264=", "renderer=", "display=", "pipeline=",
           "engine=", "error=", "probe=", "contract=", "video=", "startup=", "stream=", "recovery=",
           "event=tick ", "event=seek ", "event=avc_seek ", "event=close ", "picture=staged ", "cost=decoder ")


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def packets(source, kind):
    args = ["ffprobe", "-v", "error", "-select_streams", kind, "-show_entries",
            "packet=pts,dts,pos,size,flags:stream=time_base,codec_name", "-of", "json", source]
    data = json.loads(subprocess.check_output(args))
    binary = source.read_bytes()
    queue = data["packets"]
    zero = int(queue[0]["pts"])
    result = []
    for row in queue:
        pos, size = int(row["pos"]), int(row["size"])
        if size <= 0 or pos < 0 or pos + size > len(binary):
            raise ValueError("Invalid media packet")
        result.append((int(row["pts"]) - zero, int(row["dts"]) - zero, "K" in row["flags"],
                       binary[pos:pos + size]))
    return data["streams"], result


def generate(clip, dest):
    from hls_probe import fixture
    # Keep the clear split rendition. No keys, credentials, or external origin.
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        fixture(work / "fixture", hd=clip)
        split = work / "fixture" / "split"
        info = {"motion": sha(clip), "files": {f.name: sha(f) for f in sorted(split.iterdir())}}
        for kind, codec in (("v", "h264"), ("a", "aac")):
            combined = work / f"{kind}.mp4"
            combined.write_bytes(b"".join(p.read_bytes() for p in sorted(split.glob(f"{kind}*.cmf{kind}"))))
            source, original = packets(clip, kind)
            remuxed, actual = packets(combined, kind)
            if (len(source) != 1 or source[0]["codec_name"] != codec or source != remuxed or original != actual):
                raise ValueError(f"Changed {codec} bytes, relative timestamps, key frames or decoding order")
            info[codec] = dict(samples=len(actual),
                               payload_sha256=hashlib.sha256(b"".join(row[3] for row in actual)).hexdigest())
            if kind == "v":
                keys = [i for i, row in enumerate(actual) if row[2]]
                reorders = sum(b[0] < a[0] for a, b in zip(actual, actual[1:]))
                if len(actual) != 960 or keys != list(range(0, 960, 120)) or not reorders:
                    raise ValueError("Expected eight 120-picture reordered GOPs")
                info[codec].update(keyframes=keys, reordered=reorders)
            print("matched", codec, info[codec], flush=True)
        shutil.copytree(split, dest)
        (dest / "manifest.json").write_text(json.dumps(info, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print("manifest-sha256", sha(dest / "manifest.json"), flush=True)


def check_media(inputs, expected, motion):
    manifest = inputs / "manifest.json"
    daily.verify(manifest, expected)
    info = json.loads(manifest.read_bytes())
    names = {f.name for f in inputs.iterdir() if f.name != manifest.name}
    if (info["motion"] != motion.lower() or set(info["files"]) != names or info["h264"]["samples"] != 960
            or info["h264"]["keyframes"] != list(range(0, 960, 120)) or not info["h264"]["reordered"]):
        raise ValueError("Unexpected HLS fixture")
    for name in names:
        daily.verify(inputs / name, info["files"][name])
    return info


def isolate(root, label, inputs):
    profile = root / f"BloodCueStreamProbe-Hls-{label}"
    (profile / "mock-hls").mkdir(parents=True)
    for item in inputs.iterdir():
        if item.name != "manifest.json":
            shutil.copyfile(item, profile / "mock-hls" / item.name)
    return profile


def record(trace, logs, label):
    lines = [line for line in trace if line.startswith(ALLOWED)]
    (logs / f"{label}.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for line in lines:
        if not line.startswith(("event=tick ", "cost=")):
            print(label, line, flush=True)


def extra_test(root, exe, inputs, logs, step):
    profile = isolate(root, step, inputs)
    daily.profile(profile, "Stream", renderer=renderer.NATIVE)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BLOODCUE_", "BLOOD_"))}
    env.update(BLOOD_TRACE="1", BLOODCUE_ENGINE="1", BLOODCUE_HLS_RENDER=step)
    if step == "pixels":
        env["BLOODCUE_SAVE_FRAMES"] = "1"
    result = subprocess.run([exe, "--profile-dir", profile, "--demo"], cwd=root, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=135, encoding="utf-8",
                            errors="replace")
    trace = result.stdout.splitlines()
    record(trace, logs, step)
    if result.returncode or f"contract=renderer-hls-{step}" not in trace:
        raise RuntimeError(f"Stream HLS {step} failed, exit {result.returncode}")
    if step == "pixels":
        rows = [daily.fields(line) for line in trace]
        device, _ = renderer.pipeline_details(rows, renderer.NATIVE, require_hardware=True)
        renderer.native_surfaces(rows, device)
        if (len([s for s in trace if s.startswith("probe=nv12-pts-") and "-bytes-3110400-changed-0-peak-0-" in s]) != 4
                or [int(r["frame"]) for r in rows if r.get("probe") == "landing_detail"
                    and r["same_output"] == "true" and int(r["pts"]) <= int(r["target"]) < int(r["next_pts"])
                    and int(r["poc"]) == 2 * (int(r["frame"]) % 120)] != [120, 373, 65, 300]
                or not all(any(line.startswith(f"probe=aperture-{i}-observed-{i}-y-0-uv-0-") for line in trace)
                           for i in (120, 373, 65, 300))
                or not any(r.get("voice") == "true" and r.get("same_output") == "true" for r in rows)
                or any(int(r.get("underruns", 0)) for r in rows)):
            raise ValueError("HLS native hardware or decoded image mismatch")
        subprocess.run(["pwsh", "-NoProfile", "-File", CORE / "save-synthetic-frames.ps1", "-Source",
                        profile / "BloodCueStream", "-Destination", logs.resolve(), "-Prefix", "native"], check=True)

def run(args):
    dist = ROOT / "dist"
    inputs = dist / "render-hls"
    manifest = check_media(inputs, args.manifest_sha, args.motion_sha)
    args.logs.mkdir(parents=True, exist_ok=False)
    trials = []
    with tempfile.TemporaryDirectory(prefix="BloodCue-HLS-") as temp:
        root = Path(temp)
        exe = root / BINARY
        shutil.copyfile(dist / BINARY, exe)
        shutil.copyfile(dist / "daily-motion.mp4", root / "sync.mp4")
        daily.verify(exe, args.probe_sha)
        daily.verify(root / "sync.mp4", args.motion_sha)
        extra_test(root, exe, inputs, args.logs, "avc")
        for repeat in range(args.runs):
            for speed in (1, 2):
                for mode in renderer.trial_order(repeat, speed, True):
                    label = f"Stream-HLS-{repeat + 1}-{speed}x-{mode}"
                    profile = isolate(root, label, inputs)
                    trace = []
                    try:
                        row = daily.play(exe, "Stream", None, profile, speed, False, seek=True, renderer=mode,
                                         trace=trace, hls_probe=True, pcm_probe=args.synthetic_pcm)
                        engine = "pcm" if args.synthetic_pcm else "xaudio"
                        if (row["audio"] != "true" or row["underruns"] or "contract=renderer-hls" not in trace
                                or f"probe=hls-active-{engine}" not in trace
                                or ("engine=synthetic-pcm-clock" in trace) != args.synthetic_pcm):
                            raise ValueError("Incorrect HLS audio source or missing playback evidence")
                        observed = renderer.inspect_trace(trace, mode, expected_cues=12, require_audio=True,
                                                          require_hardware=not args.synthetic_pcm,
                                                          check_native=args.synthetic_pcm)
                    finally:
                        record(trace, args.logs, label)
                    result = dict(trial=repeat + 1, speed=speed, engine=engine, **row, **observed)
                    result["uploaded_fps"] = 1000 * row["uploaded"] / row["elapsed_ms"]
                    trials.append(result)
                    (args.logs / f"{label}.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
                    status = "confirmed-fallback" if observed["fallback"] else "verified"
                    print(status, label, json.dumps(result), flush=True)
        if args.pixels:
            extra_test(root, exe, inputs, args.logs, "pixels")
    report = dict(product="Stream-HLS", probe_sha256=args.probe_sha, manifest_sha256=args.manifest_sha,
                  fixture=manifest, trials=trials)
    (args.logs / "summary.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for speed in (1, 2):
        for mode in (*renderer.MODES, renderer.NATIVE):
            group = [t for t in trials if t["speed"] == speed and t["actual"] == mode and not t["fallback"]]
            if group:
                metrics = ("uploaded_fps", "presents_s", "p95_ms", "peak_lag_ms", "forward_ms",
                           "back_ms", "forward_present_ms", "back_present_ms", "steady_cpu_one_core_pct", "underruns")
                print("median", speed, mode, len(group),
                      json.dumps({k: round(median(t[k] for t in group), 3) for k in metrics}), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--generate", action="store_true", help="Linux CI only, remux dist/daily-motion.mp4")
    parser.add_argument("--probe-sha")
    parser.add_argument("--motion-sha")
    parser.add_argument("--manifest-sha")
    parser.add_argument("--logs", type=Path)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--synthetic-pcm", action="store_true", help="Allow a synthetic clock and hosted GPU fallback")
    parser.add_argument("--pixels", action="store_true", help="Additionally check four hardware frames after seeks")
    args = parser.parse_args()
    if args.generate:
        generate(ROOT / "dist/daily-motion.mp4", ROOT / "dist/render-hls")
        return
    if (sys.platform != "win32" or not 1 <= args.runs <= 12 or (args.pixels and args.synthetic_pcm)
            or not all((args.logs, args.probe_sha, args.motion_sha, args.manifest_sha))):
        parser.error("Use Windows, 1 to 12 runs, pinned hashes and a fresh --logs folder. Pixels require real hardware.")
    run(args)


if __name__ == "__main__":
    main()

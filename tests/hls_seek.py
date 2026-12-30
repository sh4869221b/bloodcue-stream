"""Measure native MF Range behaviour and actual WinHTTP body reads on generated HLS."""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from seek_origin import digest, origin

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "bloodcue-core/tests"))
import daily
import renderer


def check_reads(events, requests):
    """Charge only bytes returned by WinHTTP, even after an interrupted response."""
    started = {r["us"]: r["part"] for r in events if r["seekdiag"] == "fetch"}
    finished = {r["start"]: r for r in events if r["seekdiag"] == "body"}
    if len(started) != sum(r["seekdiag"] == "fetch" for r in events) or len(finished) != sum(
            r["seekdiag"] == "body" for r in events):
        raise ValueError("Duplicate request or response")
    reads = Counter()
    for r in events:
        if r["seekdiag"] == "read":
            if r["start"] not in finished or not r["start"] <= r["us"] <= finished[r["start"]]["us"]:
                raise ValueError("Read outside response")
            reads[r["start"]] += r["bytes"]
    if not started or started.keys() != finished.keys() or list(started.values()) != [r["name"] for r in requests]:
        raise ValueError("Origin and WinHTTP requests differ")
    for (stamp, name), request in zip(started.items(), requests):
        body = finished[stamp]
        # The detached native read carries only the numeric start stamp.
        detached = body.get("detached") == "true"
        if ((not detached and name != body.get("part")) or (detached and body["complete"] != "false")
                or reads[stamp] != body["bytes"] or reads[stamp] > request["size"]
                or (body["complete"] == "true" and reads[stamp] != request["size"])):
            raise ValueError("Inconsistent body byte count")


def report(trace, label):
    lines = [daily.fields(line) for line in trace if line.startswith("seekdiag=")]
    events = sorted([{k: int(v) if v.isdecimal() else v for k, v in r.items()} for r in lines],
                    key=lambda e: e["us"])
    begins = [r for r in events if r["seekdiag"] == "begin"]
    parts = {r["us"]: r["part"] for r in events if r["seekdiag"] == "fetch"}
    bodies = {r["start"]: r for r in events if r["seekdiag"] == "body"}
    listeners = {}
    for r in events:
        if r["seekdiag"] == "listen":
            # A view change can re-poll the listener before the accept.
            listeners.setdefault(r["id"], r["us"])
    costs = iter(daily.fields(s) for s in trace if s.startswith("event=stream_seek "))
    phases = iter(daily.fields(s) for s in trace if s.startswith("event=stream_prime "))
    owners = {}
    owner = {}
    for r in events:
        if r["seekdiag"] == "window":
            owner = r
        if r["seekdiag"] == "fetch":
            owners[r["us"]] = owner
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
        transfers = []
        for event in select("fetch"):
            stamp, part = event["us"], event["part"]
            body = bodies.get(stamp, {})
            owner = owners[stamp]
            sample = re.fullmatch(r"([va])(\d+)\.cmf[va]", part)
            transfers.append(dict(part=part, id=owner.get("id"), view=owner.get("view"),
                                  group=owner.get("group") if sample else None,
                                  track=sample[1] if sample else None, ordinal=int(sample[2]) if sample else None,
                                  start_us=stamp, end_us=body.get("us"), response_bytes=body.get("bytes"),
                                  complete=body.get("complete") == "true", detached=body.get("detached") == "true"))
        repeats = []
        for part in fetches:
            if seen[part]:
                repeats.append(part)
            seen[part] += 1
        totals = Counter()
        for r in reads:
            totals[parts[r["start"]]] += r["bytes"]
        windows = select("window")
        accepts = [r["us"] - listeners[r["id"]] for r in select("accept")]
        point = dict(gen=i, second=begin["second"], bytes=sum(totals.values()), received=dict(totals),
                     old_bytes=sum(r["bytes"] for r in reads if r["start"] < start),
                     previous_connection_bytes=sum(r["bytes"] for r in reads
                                                   if listeners.get(owners[r["start"]].get("id"), r["start"]) < start),
                     parts=fetches, repeats=repeats, transfers=transfers,
                     hits=[r["group"] for r in windows if r["hit"] == "true"],
                     misses=[r["group"] for r in windows if r["hit"] == "false"],
                     ranges=[[r["id"], r["start"], r["end"]] for r in select("range")],
                     first_listener_us=min((r["us"]-start for r in select("listen")),default=None),
                     accept_us=max(accepts, default=0))
        if i and select("present"):
            shown = select("present")[0]
            ready = select("primed")[0]
            finished = [r["us"] for r in select("body") if r["us"] <= ready["us"]]
            cost = next(costs, None)
            if cost:
                phase = next(phases, {})
                if (int(cost["target"]) != begin["target"] or cost["ready"] != "true"
                        or phase.get("target") != cost["target"]):
                    raise ValueError("Mismatched reader timing")
                point.update(indexed=cost["indexed"] == "true", position_ms=int(cost["position_us"])/1000,
                             prime_ms=int(cost["prime_us"])/1000, audio_prime_ms=int(phase["audio_us"])/1000,
                             picture_prime_ms=int(phase["picture_us"])/1000, uploads=int(phase["uploads"]))
            point.update(target_ms=begin["target"]/10000, video_ms=ready["video"]/10000,
                         marker=ready["marker"], first_hz=ready.get("hz"), hz=shown["hz"],
                         decoded=ready["decoded"], after_body_ms=(ready["us"]-max(finished,default=start))/1000,
                         ready_ms=(ready["us"]-start)/1000, present_ms=(shown["us"]-start)/1000,
                         audio_ms=(shown["audio_us"]-start)/1000,
                         to_present_bytes=sum(r["bytes"] for r in reads if r["us"] <= shown["us"]))
            if select("progress"):
                progress = select("progress")[0]
                point.update(av_ms=(progress["audio"]-progress["video"])/10000,
                             underruns=progress["underruns"])
            if select("continued"):
                later = select("continued")[0]
                point.update(continued_av_ms=(later["audio"]-later["video"])/10000,
                             continued_underruns=later["underruns"])
        brief = {k: len(v) if isinstance(v, (list,dict)) else v for k,v in point.items()}
        print(label, json.dumps(brief, separators=(",", ":")), flush=True)
        results.append(point)
    return results, events


def check_landings(results, events, speed, pipeline, variant):
    """Check the actual rounded slider target and the samples that were presented."""
    ends = [e for e in events if e["seekdiag"] == "continued"]
    if len(ends) != 1 or ends[0]["gen"] != len(results)-1:
        raise ValueError("Missing a final playback observation")
    later = ends[0]
    for r in results[1:]:
        gen = r["gen"]
        grouped = {e["seekdiag"]: e for e in events if e.get("gen") == gen}
        if variant == "refusal" and gen in (2, 3):
            old = grouped["begin"]
            kept = grouped["refusal"]
            if not old["from"] < kept["media"] < old["target"] or kept["view"] != 1 or "primed" in grouped:
                raise ValueError("A refused seek replaced the playing reader")
            continue
        begin, primed, shown, progress = [grouped[k] for k in ("begin","primed","present","progress")]
        target = begin["target"]
        marker = target // 60_000_000
        hz = 500 + 50*marker
        if (begin["rate"] != speed*100 or abs(target/1e7 - r["second"]) >= 1
                or primed["media"] != target or primed["base"] != target
                or primed["comment"] != target//10000 or primed["queued"] == 0
                or not 0 <= target - primed["video"] <= 1_000_000
                or abs(target - shown["video"]) > 1_000_000):
            raise ValueError(f"Generation {gen} missed its picture or clock")
        if pipeline["convert"] == "CPU" and (primed["marker"] != marker or shown["marker"] != marker):
            raise ValueError(f"Generation {gen} showed another cut")
        if (abs(primed["hz"]-hz) > 15 or abs(shown["hz"]-hz) > 15
                or not begin["us"] <= shown["audio_us"] <= progress["us"]
                or progress["audio"] <= target or progress["video"] <= primed["video"]
                or abs(r["av_ms"]) > 100 or progress["queued"] == 0 or progress["underruns"]):
            raise ValueError(f"Generation {gen} has stale PCM, a stopped reader, or A/V drift")
        if gen == len(results) - 1:
            if (later["us"] <= progress["us"] or later["video"] <= progress["video"]
                    or later["audio"] <= progress["audio"] or later["underruns"] or later["queued"] == 0
                    or abs(r["continued_av_ms"]) > 100 or abs(later["hz"]-hz) > 15
                    or (pipeline["convert"] == "CPU" and later["marker"] != marker)):
                raise ValueError("Final playback stopped, drifted or used stale media")

    if variant == "stall":
        click = next(e["us"] for e in events if e["seekdiag"] == "begin" and e["gen"] == 3)
        shown = next(e["us"] for e in events if e["seekdiag"] == "present" and e["gen"] == 3)
        old = next(e["us"] for e in events if e["seekdiag"] == "fetch" and e["part"] == "v18.cmfv")
        body = next(e for e in events if e["seekdiag"] == "body" and e["start"] == old)
        if not (old < click < shown < body["us"] < later["us"] and body["complete"] == "false"
                and 65536 <= body["bytes"] <= 131072):
            raise ValueError("An old response delayed or continued past the new landing")

    if variant == "indexed":
        for gen in (4, 6):
            # 180 s needs v30 and the adjacent AAC overlap in slot 31.
            # Permit the opening and a single following prefetch, but
            # reject a scan or duplicate downloads for the landing.
            point = results[gen]
            if (not point["indexed"] or not set(point["misses"]) <= {0, 30, 31, 32}
                    or len(set(point["parts"])) != len(point["parts"])
                    or point["to_present_bytes"] > 8*1024*1024):
                raise ValueError(f"Generation {gen} scanned or re-fetched HLS groups")
        if results[7]["indexed"] or results[7]["to_present_bytes"] > 2*1024*1024:
            raise ValueError("An immediate warm seek re-opened both tracks")


def trial(exe, folder, logs, speed, mode, variant, require_hardware):
    label = f"{mode}-{speed}x-{variant}"
    delay = 1.2 if variant == "stall" else 0
    refuse = variant == "refusal"
    with tempfile.TemporaryDirectory(prefix="BloodCueStreamProbe-Hls-") as root, origin(
            folder, delay=delay, refusal=refuse) as (port, requests):
        profile = Path(root)
        daily.profile(profile, "Stream", renderer=mode)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("BLOOD_", "BLOODCUE_"))}
        env.update(BLOOD_TRACE="1", BLOOD_POC_SPEED=str(speed), BLOODCUE_ENGINE="1", BLOODCUE_COMPARE=variant,
                   BLOODCUE_HLS_RENDER="pcm", BLOODCUE_SEEK_PORT=str(port), BLOODCUE_TEST_DIR=root)
        proc = subprocess.run([exe, "--profile-dir", root, "--demo"], cwd=exe.parent, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=145,
                              encoding="utf-8", errors="replace")
    trace = proc.stdout.splitlines()
    rows = [daily.fields(s) for s in trace]
    kept = [s for s in trace if s.startswith(("seekdiag=", "relaydiag=", "engine=", "contract=",
                                             "renderer=", "pipeline=", "error=", "video=", "display=",
                                             "event=seek ", "event=avc_seek ", "event=tick ", "event=stream_seek ",
                                             "event=stream_prime ",
                                             "cost=decoder "))]
    (logs / f"{label}.log").write_text("\n".join(kept) + "\n", encoding="utf-8")
    (logs / f"{label}-origin.json").write_text(json.dumps(requests, indent=2) + "\n")
    for line in kept:
        if line.startswith(("error=", "renderer=", "pipeline=", "seekdiag=stall", "relaydiag=error")):
            print(label, line, flush=True)
    results, events = report(kept, label)
    (logs / f"{label}.json").write_text(json.dumps(results, indent=2) + "\n")
    if proc.returncode or "contract=hls-seek" not in trace or len(results) != (5 if delay or refuse else 13):
        raise RuntimeError(f"Seek trial {label} exited with {proc.returncode}")
    check_reads(events, requests)
    if refuse and [req["status"] for req in requests if "status" in req] != [429, 403]:
        raise ValueError("A failed fragment was retried or skipped")
    _, pipeline = renderer.pipeline_details(rows, mode, check_native=not require_hardware,
                                            require_hardware=require_hardware)
    if pipeline["pipeline"] == renderer.NATIVE:
        targets = {e["gen"]: e["target"] for e in events if e["seekdiag"] == "begin"}
        accepted = [targets[e["gen"]] for e in events if e["seekdiag"] == "primed"]
        renderer.native_seeks(rows, targets=accepted)
    check_landings(results, events, speed, pipeline, variant)
    if not any(r.get("engine") == "synthetic-pcm-clock" for r in rows):
        raise RuntimeError("Missing the independent audio clock")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--probe-sha", required=True)
    parser.add_argument("--manifest-sha", required=True)
    parser.add_argument("--logs", type=Path, default=ROOT / "dist/seek-logs")
    parser.add_argument("--renderer", choices=("D3D11", "D3D12Native"))
    parser.add_argument("--require-hardware", action="store_true",
                        help="Reject software video and any renderer fallback on a physical machine")
    parser.add_argument("--speed", choices=(1, 2), type=int)
    parser.add_argument("--case", choices=("plain", "indexed", "stall", "refusal"))
    parser.add_argument("--runs", type=int, choices=range(1, 6), default=1)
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
    modes = [args.renderer] if args.renderer else ["D3D11", "D3D12Native"]
    speeds = [args.speed] if args.speed else [1, 2]
    for run in range(1, args.runs + 1):
        print(f"Run {run}/{args.runs}", flush=True)
        logs = args.logs
        if args.runs > 1:
            logs = args.logs / f"run-{run}"
            logs.mkdir()
        for mode in modes:
            variants = ["plain", "indexed", "stall", "refusal"] if mode == "D3D11" else ["indexed"]
            for speed in speeds:
                for variant in [args.case] if args.case else variants:
                    try:
                        trial(exe, folder, logs, speed, mode, variant, args.require_hardware)
                    except (RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
                        print(exc, flush=True)
                        failures.append(f"{run}-{mode}-{speed}-{variant}")
    if failures:
        raise RuntimeError("Failed trials " + ", ".join(failures))


if __name__ == "__main__":
    main()

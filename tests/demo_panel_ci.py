"""Check demo startup semantics only. No device or performance qualification."""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import threading
import zipfile

from demo_panel import DemoPanel, check, configure_hidden, no_panel_layer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bloodcue-core" / "tests"))
import daily

BUILDS = {
    "main": ("f51c2ac350118951717e2ef7b1a19e9c2ee3771c",
             "67aec5750d50d0e24fa10006fb3bf08970f66d8e",
             "de50fc6dc53aa3fddf2da47bce93f00ae44a8ebcd881aac5aba08e06af6f1b6c",
             "c87e44bab7bc9d6486a40d060b7d9e82113e29394cbd87b6bb866f1ea6e6cc3a"),
    "candidate": ("e2b2eea56a108cda92d846ff5c3b990e86adcbae",
                  "71f33796d6732ebb2631bcba75f493e640ab3f52",
                  "090fb5077f519e47d5201a7d0badcb231bd3948146d5dc494976c3ffd4c80de7",
                  "0b0b8db6bb774b915ef3eefe59fb9d146693d669ab856cf01024cc67ed6f1e5a"),
}
MOTION = "7544081491763cff98b25d94d88fc285e448b1a0221af4670111bf13dc358a8e"


def fixture(path):
    # CI and the measured kit use the same motion.py --fixed AVC/AAC samples.
    # Normalize only the two encoder version strings and the enclosing box
    # sizes. Require byte-for-byte identity of the entire resulting MP4.
    daily.verify(path, "1674926306c6b65c9dafd576973bf29573bfd9c2c20af5c9748d8e34836c95ae")
    b = bytearray(path.read_bytes())
    pos = b.index(b"moov", 10038268)
    for tag in (b"moov", b"udta", b"meta", b"ilst", b"\xa9too", b"data"):
        pos = b.index(tag, pos)
        length, = struct.unpack_from(">I", b, pos-4)
        check(pos-4+length == len(b), "Unexpected MP4 encoder tag path")
        struct.pack_into(">I", b, pos-4, length-1)
    b = b.replace(b"Lavc60.31.102 libx264", b"Lavc61.19.101 libx264")
    b = b.replace(b"Lavf60.16.100", b"Lavf61.7.103")
    check(hashlib.sha256(b).hexdigest() == MOTION, "Different synthetic MP4")
    return b


def unpack(archive, exe, side):
    head, core, package, image = BUILDS[side]
    daily.verify(archive, package)
    with zipfile.ZipFile(archive) as z:
        check(z.read("COMMIT.txt").decode().strip() == head and
              z.read("CORE_COMMIT.txt").decode().strip() == core, "Wrong build pin")
        exe.write_bytes(z.read("BloodCueStream.exe"))
    daily.verify(exe, image)
    print(f"identity={side} stream={head} core={core} exe_sha256={image}", flush=True)


def trial(side, hidden, movie, root):
    exe = root / "BloodCueStream.exe"
    unpack(Path("dist") / side / "BloodCue-Stream-win-x64.zip", exe, side)
    (root / "sync.mp4").write_bytes(movie)
    daily.verify(root / "sync.mp4", MOTION)
    profile = root / "profile"
    daily.profile(profile, "Stream", renderer="D3D11")
    state = profile / "BloodCueStream"
    if hidden:
        configure_hidden(state)
    else:
        # The previous runner set only show=false. The demo opens Search.
        panel = state / "catalog-panel.json"
        data = json.loads(panel.read_bytes())
        data["show"] = False
        panel.write_text(json.dumps(data), encoding="utf-8")
    watch = DemoPanel(state, hidden=hidden)
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("BLOOD_", "BLOODCUE_"))}
    env.update(BLOOD_TRACE="1", BLOOD_POC_SPEED="2", BLOOD_POC_SECONDS="7", BLOOD_SOFTWARE="0")
    args = [exe, "--profile-dir", profile, "--demo"]
    rows = []
    with subprocess.Popen(args, cwd=root, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace") as child:
        timeout = threading.Timer(47, child.kill)
        timeout.start()
        try:
            for line in child.stdout:
                r = daily.fields(line)
                rows.append(r)
                if line.startswith("event=tick "):
                    watch.tick(child, r)
            check(child.wait() == 0, "Demo failed or timed out")
        finally:
            timeout.cancel()
            if child.poll() is None:
                child.kill()
    result = watch.finish()
    renderer, = [r for r in rows if "renderer" in r]
    close, = [r for r in rows if r.get("event") == "close"]
    displays = [r for r in rows if "display" in r]
    check(renderer["renderer"] == renderer["requested"] == "D3D11" and renderer["fallback"] == "false"
          and len(displays) >= 3 and all(r["display"] == "D3D11" and r["dxgi_ok"] == "true" for r in displays)
          and int(close["uploaded"]) > 2 and int(close["presents"]) > 2 and close["rate_pct"] == "200"
          and close["cues"] == "12" and int(close["visible_max"]) > 0 and int(close["elapsed_ms"]) >= 6500
          and any(r.get("catalog") == "ready" and r.get("rows") == "1" for r in rows)
          and all(int(r.get("underruns", 0)) == 0 for r in rows), "Missing D3D11 demo evidence")
    if side == "candidate":
        keys = ("panel_width", "panel_height", "panel_copies", "panel_reuses")
        result.update({k: max(int(r[k]) for r in displays) for k in keys})
        if hidden:
            no_panel_layer(displays)
        else:
            check(all(result[k] > 0 for k in keys), "Old runner did not exercise the visible library")
    result.update(side=side, initial_show=int(hidden), close_start=int(hidden),
                  live_ms=watch.times, displays=len(displays), audio_master=close["audio_master"],
                  video=daily.video_path(rows), adapter=renderer["adapter"], catalog_rows=1, cues=12)
    print("panel-proof=" + json.dumps(result, sort_keys=True), flush=True)
    return watch.size


def main():
    movie = fixture(Path("dist/fixture/daily-motion.mp4"))
    print(f"motion_sha256={MOTION}", flush=True)
    sizes = set()
    for hidden in (False, True):
        for side in BUILDS:
            with tempfile.TemporaryDirectory(prefix="BC-demo-") as tmp:
                sizes.add(trial(side, hidden, movie, Path(tmp)))
    check(len(sizes) == 1, "Unmatched test windows")
    print("contract=demo-panel-control trials=4 matched=true")


if __name__ == "__main__":
    main()

"""Synthetic HLS cross-platform probe. No connection outside 127.0.0.1."""
from __future__ import annotations

import argparse
import hls_identity
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from urllib.parse import urlsplit


DECODE_MARKERS = {"engine=decoded-video", "engine=decoded-pcm", "engine=decoded-seek"}


def probe_environment(**settings):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("BLOOD_", "BLOODCUE_"))}
    env.update(settings)
    return env


def wait_phase(proc, trace: Path, phase: str, seconds: int) -> None:
    # A combined child still gets the original reader/decoder deadline.
    # The marker follows cleanup. Only then start the relay's own clock.
    marker = f"relay=after-{phase}".encode("ascii")
    deadline = time.monotonic() + seconds
    while proc.poll() is None:
        if time.monotonic() >= deadline:
            proc.kill()
            raise TimeoutError(f"{phase} did not finish within {seconds}s")
        if marker in trace.read_bytes().splitlines():
            return
        time.sleep(0.03)
    raise RuntimeError(f"Probe stopped during {phase}, status {proc.poll()}")


def wait_relay(proc, ready: Path, seconds: float) -> str:
    # A completed rename can be visible before Win32 releases the writer's
    # exclusive handle. Read the complete endpoint under the original timeout.
    deadline = time.monotonic() + seconds
    while proc.poll() is None:
        try:
            return ready.read_text(encoding="utf-8")
        except (FileNotFoundError, PermissionError):
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.03)
    raise RuntimeError(f"Relay stopped before startup. Probe status {proc.poll()}")


def fixture(dest: Path, identity=False, hd=None, *, split_only=False) -> None:
    dest.mkdir(parents=True, exist_ok=False)
    clip = Path(__file__).resolve().parents[1] / "bloodcue-core/testdata/sync.mp4"
    if hd:
        clip = hd.resolve()
        video = json.loads(subprocess.check_output([
            "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
            "stream=width,height,avg_frame_rate", "-of", "json", str(clip)]))["streams"]
        if not video or (video[0]["width"], video[0]["height"], video[0]["avg_frame_rate"]) != (1920, 1080, "60/1"):
            raise ValueError("--hd requires a 1920x1080 60 fps clip")
    if not split_only:
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(clip), "-c", "copy",
                        "-hls_playlist_type", "vod", "-hls_time", "2", "-hls_segment_type", "fmp4",
                        "-hls_segment_filename", "part%d.m4s", "index.m3u8"], cwd=dest, check=True)
        assert len(list(dest.glob("part*.m4s"))) == 8

    # The split VOD fixture has a normal master with an alternate AAC
    # rendition. All CMAF resources use the asset origin, for which the
    # delivery cookie must be absent. The test executable has no HTTP
    # transport for either upstream host. All bytes come from this clip.
    split = dest / "split"
    split.mkdir()
    for track in ["audio", "video"]:
        kind = track[0]
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(clip), "-map", f"0:{kind}:0",
                        "-c", "copy", "-hls_playlist_type", "vod", "-hls_time", "2",
                        "-hls_segment_type", "fmp4", "-hls_fmp4_init_filename", f"{kind}-init.cmf{kind}",
                        "-hls_segment_filename", f"{kind}%d.cmf{kind}", "-f", "hls", f"{track}.m3u8"],
                       cwd=split, check=True)
        playlist = split / f"{track}.m3u8"
        raw = playlist.read_text("utf-8")
        files = sorted(split.glob(f"{kind}*.cmf{kind}"))
        assert 9 <= len(files) <= 10
        for path in files:
            assert raw.count(path.name) == 1
            raw = raw.replace(path.name, f"https://asset.domand.nicovideo.jp/fixture/{path.name}")
        playlist.write_text(raw, encoding="utf-8")
    params = "BANDWIDTH=6400000,RESOLUTION=1920x1080" if hd else "BANDWIDTH=820000,RESOLUTION=480x270"
    # Advertise the profile and level of this fixture's actual AVC sample entry.
    video_init = (split / "v-init.cmfv").read_bytes()
    profile = video_init.index(b"avcC") + 5
    codec = video_init[profile:profile + 3].hex().upper()
    (split / "index.m3u8").write_text(
        '#EXTM3U\n#EXT-X-VERSION:7\n'
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="sound",NAME="Japanese",LANGUAGE="ja",DEFAULT=YES,AUTOSELECT=YES,URI="audio.m3u8"\n'
        f'#EXT-X-STREAM-INF:{params},FRAME-RATE=60.000,CODECS="avc1.{codec},mp4a.40.2",AUDIO="sound"\n'
        'video.m3u8\n', encoding="utf-8")
    if identity:
        hls_identity.generate(split)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def get(base, path, method="GET", headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", base.port, timeout=6)
    try:
        conn.request(method, path, headers=headers or {})
        resp = conn.getresponse()
        body = resp.read()
        require(resp.getheader("Cache-Control") == "no-store", "Relay response can be cached")
        require("Set-Cookie" not in resp.headers and "Location" not in resp.headers, "Relay set a cookie or redirected")
        return resp.status, resp.headers, body
    finally:
        conn.close()


def manifest(base, path):
    status, headers, body = get(base, path)
    require(status == 200 and headers.get_content_type() == "application/vnd.apple.mpegurl", "Expected an HLS manifest")
    raw = body.decode()
    require(raw.startswith("#EXTM3U\n") and "domand" not in raw and "file:" not in raw, "Unexpected relay manifest content")
    links = re.findall(r'http://[^"\s]+', raw)
    require(get(base, path)[2].decode() == raw, "Repeated manifest changed")
    for link in links:
        ref = urlsplit(link)
        require(ref.netloc == base.netloc and ref.scheme == "http", "Unexpected HLS destination")
    return links


def verify(url, media: Path, separate=False):
    base = urlsplit(url)
    require(base.scheme == "http" and base.hostname == "127.0.0.1" and base.port, "Expected a loopback relay")
    require(re.fullmatch(r"/[a-f0-9]{48}/0\.m3u8", base.path), "Unexpected relay path")
    links = manifest(base, base.path.removesuffix("0.m3u8") + "index.m3u8")
    if separate:
        require(len(links) == 2 and len(set(links)) == 2, "Expected two distinct tracks")
        master = links
        links, names = [], []
        for link, kind in zip(master, ("a", "v")):
            sub = manifest(base, urlsplit(link).path)
            require(9 <= len(sub) <= 10, "Unexpected track fragment count")
            links.extend(sub)
            names.append(f"{kind}-init.cmf{kind}")
            names.extend(f"{kind}{i}.cmf{kind}" for i in range(len(sub)-1))
    else:
        names = ["init.mp4"] + [f"part{i}.m4s" for i in range(8)]
    require(len(links) == len(names) == len(set(links)), "Missing or repeated media links")
    for link, name in zip(links, names):
        ref = urlsplit(link)
        expected = (media / name).read_bytes()
        status, headers, body = get(base, ref.path)
        require(status == 200 and body == expected and int(headers["Content-Length"]) == len(expected), "Media payload mismatch")
        status, headers, body = get(base, ref.path, "HEAD")
        require(status == 200 and not body and int(headers["Content-Length"]) == len(expected), "Invalid media HEAD response")
        status, headers, body = get(base, ref.path, headers={"Range": "bytes=2-43"})
        require(status == 206 and body == expected[2:44], "Invalid partial response")
        require(headers["Content-Range"] == f"bytes 2-43/{len(expected)}", "Invalid partial response range")
        status, headers, body = get(base, ref.path, headers={"Range": "bytes=-17"})
        require(status == 206 and body == expected[-17:], "Invalid suffix range")
    rejected = [
            ("POST", base.path, {}), ("GET", "/wrong/0.m3u8", {}),
            ("GET", base.path + "?view=1", {}), ("HEAD", base.path + "?view=1", {}),
            ("GET", base.path + "?upstream=x", {}), ("GET", base.path, {"Host": "example.invalid"}),
            ("GET", base.path, {"Range": "bytes=3-2"}), ("GET", "/missing", {}),
            ("GET", base.path + "?view=1", {"Range": "bytes=0-511"})]
    for method, path, headers in rejected:
        require(get(base, path, method, headers)[0] == 404, "Expected HTTP 404")
    status, headers, body = get(base, base.path, "HEAD")
    require(status == 200 and not body and headers.get_content_type() == "video/mp4", "Invalid movie HEAD response")
    total = int(headers["Content-Length"])
    status, headers, body = get(base, base.path, headers={"Range": "bytes=0-511"})
    require(status == 206 and body[4:8] == b"ftyp" and b"moov" in body, "Invalid MP4 prefix")
    require(headers["Content-Range"] == f"bytes 0-511/{total}", "Invalid MP4 prefix range")
    require(get(base, base.path, headers={"Range": "bytes=-16"})[2] == bytes(16), "Invalid movie trailer")
    require(get(base, base.path, headers={"Range": f"bytes={total}-"})[0] == 416, "Expected HTTP 416")
    count = len(names)
    print(f"relay=verified manifest={3 if separate else 1} init={2 if separate else 1} "
          f"fragments={count - (2 if separate else 1)} head={count} ranges={2*count} refused={len(rejected)}")


def launch(args, reader_port=None):
    result = None
    control = reader_port is not None
    windows = os.name == "nt"
    drive = None if windows else Path(os.environ["WINEPREFIX"]) / "drive_c"
    with tempfile.TemporaryDirectory(prefix="BloodCueStreamProbe-Hls-", dir=drive) as d:
        directory = Path(d).resolve()
        media = directory / "mock-hls"
        source = args.fixture or (directory / "inputs")
        if not args.fixture:
            fixture(source, args.identity, hd=args.hd, split_only=args.split)
        protected = args.identity and not control
        origin = source / "identity" if protected else source / "split" if args.split else source
        shutil.copytree(origin, media, ignore=shutil.ignore_patterns("split", "identity"))
        if protected:
            hls_identity.install_keys(media)
        profile = directory / "BloodCueStream"
        ready = profile / "relay.txt"
        path = str(directory) if windows else "C:\\" + directory.name
        cmd = ([] if windows else ["wine64"]) + [str(args.exe.resolve()), "--profile-dir", path, "--demo"]
        if args.whole or args.journey or args.decode:
            args.engine = True
        env = probe_environment(BLOODCUE_HLS_END="1" if args.whole else "0",
                   BLOODCUE_RELAY="0" if args.engine else "1",
                   BLOODCUE_HLS_STALL_MS=str(args.stall_ms or 0),
                   BLOODCUE_ENGINE="decode" if args.decode else "1" if args.engine else "0", BLOOD_TRACE="1")
        if control:
            env.update(BLOODCUE_RELAY="reader", BLOODCUE_IDENTITY_PORT=str(reader_port))
        elif args.suite and not args.journey:
            env["BLOODCUE_RELAY"] = "decode"
        if args.whole:
            env["BLOOD_POC_SPEED"] = args.whole
        if args.journey:
            env.update(BLOODCUE_PROFILE_STEP="play", BLOODCUE_TEST_DIR=path)
            if args.stall_ms:
                env["BLOODCUE_ENGINE"] = "stall"
            if protected:
                env["BLOODCUE_EXPIRE_KEY"] = "1"
        if (args.engine or env["BLOODCUE_RELAY"] == "decode") and not windows and "127.0.0.1" in env.get("no_proxy", "").split(","):
            # Wine WinINet expects semicolons, while GStreamer reads
            # commas. Keep 127.0.0.1 covered by the existing local-only
            # exemption with either delimiter for this child.
            env["no_proxy"] = "127.0.0.1," + env["no_proxy"] + ";127.0.0.1"
            # Wine's fallback GStreamer decoder reads local HTTP
            # using the curl backend, which honors no_proxy.
            env.setdefault("GST_PLUGIN_FEATURE_RANK", "curlhttpsrc:MAX,souphttpsrc:NONE")
        if args.engine:
            completed = subprocess.run(cmd, env=env, timeout=80, stdout=subprocess.PIPE)
            status = [line.decode("ascii") for line in completed.stdout.splitlines()
                      if re.fullmatch(rb"(?:engine|stream|journey)=[a-z0-9-]+", line)]
            for marker in status:
                print(marker)
            required = {"engine=original", "engine=cancelled-preserved-reader-voice-surface",
                        "engine=frame-audio-comments", "engine=complete" if args.whole else "engine=passed"}
            if args.decode:
                required = DECODE_MARKERS
            if args.journey:
                required = {"journey=video-gain-and-manual-volume", "journey=public-video-gain-unity",
                            "journey=public-launch-after-check-failure", "journey=reconnect-released-dialog-pause",
                            "journey=stream-reselect-kept-position", "journey=signed-grant", "journey=public-grant", "journey=expired-media-url",
                            "journey=renewed-native-no-login", "journey=manual-reconnect-kept-state",
                            "journey=permit-unauthorized", "journey=permit-401-kept-session",
                            "journey=public-playback-no-webview", "journey=native-signed-row-public-thumbnail", "journey=anonymous-labels", "journey=signed-search", "journey=automatic", "journey=double-click-native-stream-audio-comments",
                            "journey=economy", "journey=quality-position-voice-comments", "journey=high-refused",
                            "journey=quality-rejected-kept-old-playback", "journey=logout-stopped-stream-no-browser"}
                if protected:
                    required.update({"journey=expired-key-grant", "journey=identity-session"})
                if args.stall_ms:
                    required.update({"engine=synthetic-pcm-clock", "journey=delayed-refresh-cancelled"})
                # Each playback grant is preceded by exactly one watch, including
                # quality changes and retries. Ordinary comments must reuse it.
                for audience in ("guest", "signed"):
                    watches = status.count(f"journey={audience}-watch")
                    grants = status.count("journey=public-grant" if audience == "guest" else "journey=signed-grant")
                    if not grants or grants != watches:
                        raise RuntimeError(f"Unexpected {audience} watch count {watches} for {grants} grants")
            if args.stall_ms:
                fragments, motions = [], []
                for line in completed.stdout.splitlines():
                    if re.fullmatch(rb"probe=pcm-clock-[a-z0-9-]+", line):
                        print(line.decode("ascii"))
                    if not re.fullmatch(rb"cost=(?:fragment|hls)(?: [a-z_]+=(?:true|false|\d+))+", line):
                        continue
                    print(line.decode("ascii"))
                    values = {k: int(n) for k, n in re.findall(rb"([a-z_]+)=(\d+)", line)}
                    if values[b"delay_ms"] == args.stall_ms:
                        (motions if line.startswith(b"cost=hls ") else fragments).append(values)
                if not fragments or min(f[b"elapsed_us"] for f in fragments) < args.stall_ms * 1000:
                    raise RuntimeError(f"Delayed media fragment missing, status {completed.returncode}")
                if args.journey:
                    if len(fragments) != 1 or len(motions) != 1:
                        raise RuntimeError("Expected one delayed replacement and one cancellation")
                    f, m = fragments[0], motions[0]
                    if not f[b"begin_us"] <= m[b"first_us"] < m[b"cancel_us"] < f[b"end_us"]:
                        raise RuntimeError(f"Cancellation did not overlap fragment delivery, status {completed.returncode}")
            if completed.returncode or not required.issubset(status) or "engine=unavailable-preserved-reader-voice-surface" in status:
                raise RuntimeError(f"Streaming probe incomplete, status {completed.returncode}")
            return
        # The parent is busy driving the loopback listener; a pipe could
        # fill up before the relay receives its shutdown request.
        trace = directory / "relay.log"
        with trace.open("wb") as out:
            proc = subprocess.Popen(cmd, env=env, stdout=out)
        try:
            if control or args.suite:
                wait_phase(proc, trace, env["BLOODCUE_RELAY"], 40 if control else 80)
            url = wait_relay(proc, ready, 30)
            if control:
                result = hls_identity.read_movie(get, urlsplit(url))
            elif protected:
                result = hls_identity.verify_protected(get, url, media)
            else:
                verify(url, media, args.split)
        finally:
            if proc.poll() is None and profile.exists():
                (profile / "stop.txt").write_bytes(b"1")
            try:
                rc = proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise
        if rc:
            raise RuntimeError(f"Probe failed with {rc}")
        required = {"relay=ready", "relay=stopped"}
        if control:
            required.update(hls_identity.READER_MARKERS)
        elif args.suite:
            required.update(DECODE_MARKERS)
        lines = set(trace.read_bytes().splitlines())
        if b"engine=unavailable-preserved-reader-voice-surface" in lines:
            raise RuntimeError("Streaming engine unavailable")
        for marker in sorted(required):
            if marker.encode("ascii") not in lines:
                raise RuntimeError(f"Missing probe marker {marker}")
            print(marker)
        print("relay=joined")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--generate", type=Path, help="Remux the built-in synthetic clip and exit")
    p.add_argument("--exe", type=Path)
    p.add_argument("--hd", type=Path, help="Use the 1080p60 clip generated by Core tests/perf/motion.py")
    p.add_argument("--identity", action="store_true", help="Run the synthetic AES-128 identity fixture")
    p.add_argument("--split", action="store_true", help="Use separate video and audio playlists with CMAF assets")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--suite", action="store_true", help="Check identity relays, protected decode and stalled journey together")
    mode.add_argument("--decode", action="store_true", help="Decode and seek both streams without using an audio endpoint")
    mode.add_argument("--journey", action="store_true", help="Signed synthetic catalog to HLS using the actual Windows UI")
    p.add_argument("--engine", action="store_true", help="Require actual Windows HLS playback")
    mode.add_argument("--whole", choices=["1","2"], help="Play HLS to completion at 1x or 2x for loopback verification")
    p.add_argument("--fixture", type=Path)
    p.add_argument("--stall-ms", type=int, choices=[300, 700],
                   help="Delay a real fragment in --decode, or test --journey with a synthetic PCM sink and cancellation")
    opts = p.parse_args()
    if not __debug__:
        p.error("HLS checks require Python assertions")
    if opts.hd and opts.fixture:
        p.error("--hd generates a new fixture and cannot be used with --fixture")
    if opts.suite and (not opts.identity or not opts.stall_ms or not opts.exe or opts.engine or opts.generate):
        p.error("--suite requires --exe, --identity and --stall-ms, without --engine or --generate")
    if opts.stall_ms and not (opts.decode or opts.journey or opts.suite):
        p.error("--stall-ms requires --decode, --journey or --suite")
    if opts.generate:
        fixture(opts.generate.resolve(), identity=True, hd=opts.hd, split_only=opts.split)
    elif opts.exe:
        if opts.identity:
            opts.split = True
        if opts.identity and not (opts.engine or opts.journey or opts.decode or opts.whole):
            # Stall only the journey. The two comparisons use isolated
            # profiles and fixture copies, without delays or expiry.
            relays = argparse.Namespace(**{**vars(opts), "stall_ms": None})
            with hls_identity.reader() as port:
                reference = launch(relays, reader_port=port)
            protected = launch(relays)
            assert reference and protected == reference
            print("identity=matches-clear-movie")
            if opts.suite:
                opts.journey = True
                launch(opts)
        else:
            launch(opts)
    else:
        p.error("provide --exe or --generate")

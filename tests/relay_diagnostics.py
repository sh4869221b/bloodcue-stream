"""Synthetic short-opening HLS comparison. The only socket is the local test relay."""
import argparse
import math
import http.client
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit

from hls_probe import get, probe_environment, wait_relay

RESOLUTIONS = ("256x144", "1920x1080")
SENTINEL = "synthetic-private-value"


def generate(dest):
    # The opening GOP lasts less than half the target duration. RFC 8216
    # measures the peak over 0.5 to 1.5 target durations, not that GOP alone.
    clip = Path(__file__).resolve().parents[1] / "bloodcue-core/testdata/sync.mp4"
    for size in RESOLUTIONS:
        folder = dest / size
        folder.mkdir(parents=True)
        subprocess.run([
            "ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
            f"testsrc2=size={size}:rate=30:duration=16", "-i", str(clip), "-map", "0:v", "-map", "1:a",
            "-t", "16", "-vf", "noise=alls=30:allf=u:enable='lt(t,0.23)'", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-crf", "22", "-preset", "veryfast", "-threads", "1", "-g", "68",
            "-sc_threshold", "0", "-force_key_frames", "0.233333", "-c:a", "copy", "-f", "hls",
            "-hls_time", "0.23", "-hls_playlist_type", "vod", "-hls_segment_type", "fmp4",
            "-hls_segment_filename", "part%d.m4s", "video.m3u8"], cwd=folder, check=True)
        text = (folder / "video.m3u8").read_text()
        target = int(re.search(r"#EXT-X-TARGETDURATION:(\d+)", text)[1])
        durations = [float(d) for d in re.findall(r"#EXTINF:([\d.]+),", text)]
        assert len(durations) == 8 and durations[0] < target / 2
        sizes = [(folder / f"part{i}.m4s").stat().st_size for i in range(len(durations))]
        assert max(sizes) < 4194304
        peak = math.ceil(max(
            sum(sizes[i:j]) * 8 / sum(durations[i:j])
            for i in range(len(sizes)) for j in range(i+1, len(sizes)+1)
            if target/2 <= sum(durations[i:j]) <= target*1.5))
        slot = math.ceil((peak * int(durations[0]*1e6) // 4000000 + 262144) / 65536) * 65536
        print(f"fixture={size} bandwidth={peak} first={sizes[0]} slot={slot}")
        assert (sizes[0] > slot) == (size == RESOLUTIONS[1])
        init = (folder / "init.mp4").read_bytes()
        at = init.index(b"avcC") + 5
        profile = init[at:at+3].hex().upper()
        (folder / "index.m3u8").write_text(
            f'#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH={peak},RESOLUTION={size},'
            f'CODECS="avc1.{profile},mp4a.40.2",NAME="{SENTINEL}"\nvideo.m3u8\n', encoding="ascii")


def diagnostics(raw):
    lines = [v.decode("ascii") for v in raw.splitlines() if v.startswith(b"relaydiag=")]
    for line in lines:
        assert re.fullmatch(r"relaydiag=[a-z-]+(?: (?:[a-z_]+|win32)=[a-z0-9-]+)*", line)
        assert all(v not in line for v in (SENTINEL, "domand", "fixture", "cookie", "session", "secret"))
    return "\n".join(lines)


def short_response(base, cut, total, partial):
    """Expect data only up to the start of the deliberately corrupt second group."""
    conn = http.client.HTTPConnection("127.0.0.1", base.port, timeout=8)
    expected = 4096 if partial else total
    sent = 2048 if partial else cut
    status = 206 if partial else 200
    try:
        headers = {"Range": f"bytes={cut-2048}-{cut+2047}"} if partial else {}
        conn.request("GET", base.path, headers=headers)
        response = conn.getresponse()
        assert response.status == status and int(response.getheader("Content-Length")) == expected
        assert response.getheader("Cache-Control") == "no-store"
        # Read the known prefix first so even a reset can only indicate EOF
        # at the exact boundary. No sample data is written to disk or logs.
        if len(response.read(sent)) != sent:
            raise AssertionError("Truncated response before the corrupt group")
        try:
            if response.read(1):
                raise AssertionError("Unexpected response after the corrupt group")
        except ConnectionResetError:
            pass
    finally:
        conn.close()
    return f"local={status} expected={expected} sent={sent} group=1 "


def trial(exe, folder, *, old=False, trace=True, decode=False, fault="", padded=False):
    with tempfile.TemporaryDirectory(prefix="BloodCueStreamProbe-Hls-") as d:
        root = Path(d)
        media = root / "mock-hls"
        shutil.copytree(folder, media)
        if padded:
            # A legal free box is not part of the relocated samples. It must
            # not make group zero unreadable when its cache entry is evicted.
            pad = 65536
            with (media / "part0.m4s").open("ab") as out:
                out.write(pad.to_bytes(4, "big") + b"free" + bytes(pad-8))
            master = media / "index.m3u8"
            duration = sum(float(d) for d in re.findall(r"#EXTINF:([\d.]+),",
                           (media / "video.m3u8").read_text())[:2])
            peak = math.ceil(sum((media / f"part{i}.m4s").stat().st_size for i in (0, 1)) * 8 / duration)
            master.write_text(re.sub(r"BANDWIDTH=\d+", f"BANDWIDTH={peak}", master.read_text()))
        if fault == "variant":
            master = media / "index.m3u8"
            master.write_text(master.read_text().replace("BANDWIDTH=", "BANDWIDTH=bad"))
        elif fault == "parse-video-init":
            (media / "init.mp4").write_bytes(SENTINEL.encode())
        elif fault == "video-fragment":
            (media / "part0.m4s").write_bytes(SENTINEL.encode())
        elif fault == "body":
            (media / "part1.m4s").write_bytes(SENTINEL.encode())
        env = probe_environment(BLOOD_TRACE=str(int(trace)), BLOODCUE_RELAY="0" if decode else "1",
                   BLOODCUE_ENGINE="decode" if decode else "0", BLOODCUE_FIXTURE_STATUS=fault)
        cmd = [str(exe.resolve()), "--profile-dir", d, "--demo"]
        high = folder.name == RESOLUTIONS[1]
        if decode:
            proc = subprocess.run(cmd, env=env, timeout=65, capture_output=True)
            if high and old:
                assert proc.returncode == 92
                codes = re.findall(rb"error=SourceReader hr=(-?\d+)", proc.stdout)
                assert codes, "Expected a SourceReader failure on the original relay"
                print("baseline-source-reader=" + ",".join(c.decode() for c in codes))
            else:
                assert proc.returncode == 0, f"Decoder failed with code {proc.returncode}"
                for step in ("video", "pcm", "seek"):
                    assert ("engine=decoded-" + step).encode() in proc.stdout
                print(f"decode={folder.name} video=ok pcm=ok seek=ok")
            return
        profile = root / "BloodCueStream"
        ready = profile / "relay.txt"
        with subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                base = urlsplit(wait_relay(proc, ready, 20))
                assert base.hostname == "127.0.0.1"
                rejected = (fault and fault != "body") or (high and old)
                status = 403 if fault == "403" else 502 if rejected else 200
                for _ in range(2):
                    code, headers, body = get(base, base.path, "HEAD")
                    assert code == status and not body, (code, status)
                if status == 200:
                    total = int(headers["Content-Length"])
                    code, _, prefix = get(base, base.path, headers={"Range": "bytes=0-65535"})
                    assert code == 206 and prefix[4:8] == b"ftyp"
                    sidx = prefix.index(b"sidx") - 4
                    start = sidx + int.from_bytes(prefix[sidx:sidx+4], "big")
                    lengths = [int.from_bytes(prefix[sidx+32+i*12:sidx+36+i*12], "big") for i in range(8)]
                    assert start + sum(lengths) + 65536 == total
                    if padded:
                        raw_length = (media / "part0.m4s").stat().st_size
                        assert raw_length > lengths[0]
                    if fault == "body":
                        cuts = [short_response(base, start + lengths[0], total, partial)
                                for partial in (False, True)]
                    for i in ([] if fault == "body" else [0, 1, 3, 5, 6, 7, 0]):
                        offset = start + sum(lengths[:i])
                        code, _, body = get(base, base.path, headers={"Range": f"bytes={offset}-{offset+511}"})
                        assert code == 206 and body[4:8] == b"moof"
                        original = (media / f"part{i}.m4s").read_bytes()
                        at = original.index(b"moof") - 4
                        expected = bytearray(original[at:at+512])
                        # mfhd.sequence_number is intentionally remapped by the relay.
                        seq = expected.index(b"mfhd") + 8
                        expected[seq:seq+4] = (i * 512 + 1).to_bytes(4, "big")
                        assert body == expected
                    if padded:
                        code, repeated, check = get(base, base.path, headers={"Range": "bytes=0-65535"})
                        assert code == 206 and check == prefix
                        assert repeated["Content-Range"] == f"bytes 0-65535/{total}"
            finally:
                if profile.is_dir():
                    (profile / "stop.txt").write_bytes(b"1")
                try:
                    raw, _ = proc.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.communicate()
                    raise
        assert proc.returncode == 0
        lines = diagnostics(raw)
        if old or not trace:
            assert not lines
        elif fault in ("403", "429"):
            assert lines.count(f"relaydiag=http stage=playlist error=status status={fault} ") == 1
            assert lines.count(f"local={status} ") == 2
        elif fault == "body":
            for cut in cuts:
                assert f"relaydiag=error phase=body stage=video-fragment error=invalid {cut}" in lines
                print("short-body=" + cut.strip())
            assert "local=502 " not in lines
        elif fault:
            assert f"relaydiag=error phase=before stage={fault} " in lines
            assert "local=502 expected=0 sent=0 " in lines
        else:
            assert "codec=avc " in lines
            assert f"width={folder.name.split('x')[0]} height={folder.name.split('x')[1]} " in lines
            sizes = re.findall(r"reserved=(\d+) slot=(\d+)", lines)
            assert len(sizes) == 1 and (int(sizes[0][0]) < int(sizes[0][1])) == high
            assert "relaydiag=response local=206" in lines
            assert "relaydiag=close phase=body local=206 expected=512 sent=512 reason=complete" in lines
        if padded:
            print(f"cold-seek=ok raw={raw_length} slot={lengths[0]}")
        print(f"old={old} fixture={folder.name} trace={trace} fault={fault or 'none'} local={status}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Relay checks require Python assertions")
    if not args.exe:
        generate(args.folder.resolve())
    else:
        for size in RESOLUTIONS:
            fixture = args.folder / size
            if args.baseline:
                trial(args.baseline, fixture, old=True)
                trial(args.baseline, fixture, old=True, decode=True)
            trial(args.exe, fixture)
            trial(args.exe, fixture, decode=True)
        trial(args.exe, fixture, trace=False)
        trial(args.exe, fixture, padded=True)
        for failure in ("variant", "parse-video-init", "video-fragment", "403", "429", "body"):
            trial(args.exe, fixture, fault=failure)

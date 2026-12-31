"""A split 1080p VOD that crosses a version-zero movie duration at 429.497 s."""
import argparse
from decimal import Decimal
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit

from hls_probe import get, probe_environment, wait_relay
from relay_diagnostics import diagnostics


def number(data, at, width=4):
    return int.from_bytes(data[at:at+width], "big")


def intervals(playlist):
    return [int(Decimal(value) * 1_000_000)
            for value in re.findall(r"#EXTINF:([\d.]+),", playlist.read_text())]


def sized_init(path, size):
    # Drop the synthetic encoder's metadata. Match the two observed init
    # lengths using inert padding, without changing either media clock.
    data = bytearray(path.read_bytes())
    moov = data.index(b"moov") - 4
    pos = moov + 8
    assert moov + number(data, moov) == len(data)
    while pos < len(data):
        length = number(data, pos)
        assert length >= 8 and pos + length <= len(data)
        if data[pos+4:pos+8] == b"udta":
            del data[pos:pos+length]
        else:
            pos += length
    data[moov:moov+4] = (len(data)-moov).to_bytes(4, "big")
    padding = size - len(data)
    assert padding >= 8
    data.extend(padding.to_bytes(4, "big") + b"free" + bytes(padding-8))
    mvhd = data.index(b"mvhd") - 4
    assert number(data, mvhd) == 108 and data[mvhd+8] == 0
    assert number(data, mvhd+20) == 1000 and number(data, mvhd+24) == 0
    assert number(data, data.index(b"tkhd") + 24) == 0
    path.write_bytes(data)


def generate(folder):
    folder.mkdir(parents=True)

    def ffmpeg(*options):
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *options], cwd=folder, check=True)

    # Reuse one self-contained GOP to keep CI cheap. FFmpeg emits a
    # continuous 432 s decode timeline, not a shortened clip with a fake end.
    ffmpeg("-f", "lavfi", "-i", "testsrc=size=1920x1080:rate=30:duration=2", "-c:v", "libx264",
           "-pix_fmt", "yuv420p", "-crf", "24", "-preset", "veryfast", "-threads", "2",
           "-bf", "0", "-g", "60", "-sc_threshold", "0", "loop.mp4")
    for track, options, size in [
            ("video", ["-stream_loop", "215", "-i", "loop.mp4", "-map", "0:v", "-c", "copy"], 746),
            ("audio", ["-f", "lavfi", "-i", "sine=frequency=660:sample_rate=48000:duration=432",
                       "-c:a", "aac", "-b:a", "48k", "-threads", "1"], 732)]:
        k = track[0]
        init = f"{k}-init.cmf{k}"
        ffmpeg(*options, "-hls_segment_type", "fmp4", "-hls_time", "6", "-hls_playlist_type", "vod",
               "-hls_fmp4_init_filename", init, "-hls_segment_filename", f"{k}%d.cmf{k}",
               "-f", "hls", f"{track}.m3u8")
        sized_init(folder / init, size)
        playlist = folder / f"{track}.m3u8"
        raw = playlist.read_text()
        for path in folder.glob(f"{k}*.cmf{k}"):
            # Synthetic paths are resolved by Fragments.Fixture only.
            raw = raw.replace(path.name, f"https://asset.domand.nicovideo.jp/fixture/{path.name}")
        playlist.write_text(raw, encoding="ascii")
    (folder / "loop.mp4").unlink()
    v = intervals(folder / "video.m3u8")
    a = intervals(folder / "audio.m3u8")
    assert len(v) == 72 and sum(v) == 432_000_000
    assert 72 <= len(a) <= 73 and abs(sum(v)-sum(a)) < 50_000
    init = (folder / "v-init.cmfv").read_bytes()
    off = init.index(b"avcC") + 5
    codec = init[off:off+3].hex().upper()
    (folder / "index.m3u8").write_text(
        '#EXTM3U\n#EXT-X-VERSION:7\n'
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="tone",DEFAULT=YES,AUTOSELECT=YES,URI="audio.m3u8"\n'
        f'#EXT-X-STREAM-INF:BANDWIDTH=400000,RESOLUTION=1920x1080,CODECS="avc1.{codec},mp4a.40.2",AUDIO="a"\n'
        'video.m3u8\n', encoding="ascii")
    print(f"clock-fixture=1920x1080 video_us={sum(v)} audio_us={sum(a)} video_parts={len(v)} audio_parts={len(a)}")


def check_header(prefix, init, scale, total):
    # The first and second presentations differ only in the mvhd timescale.
    src = init.index(b"mvhd") - 4
    mvhd = prefix.index(b"mvhd") - 4
    mehd = prefix.index(b"mehd") - 4
    wide = int(scale != 1000)
    assert number(prefix, mvhd) == 108 + 12*wide and prefix[mvhd+8] == wide
    assert number(prefix, mvhd+20+8*wide) == scale
    assert number(prefix, mvhd+24+8*wide, 4+4*wide) == 432*scale
    assert prefix[mvhd+28+12*wide:mvhd+104+12*wide] == init[src+28:src+104]
    assert number(prefix, mvhd+104+12*wide) == 3
    assert number(prefix, mehd) == 16 + 4*wide and prefix[mehd+8] == wide
    assert number(prefix, mehd+12, 4+4*wide) == 432*scale
    sidx = prefix.index(b"sidx") - 4
    assert number(prefix, sidx+16) == 1_000_000
    count = number(prefix, sidx+28)
    assert 1 <= count <= 72 and number(prefix, sidx) == 32 + 12*count
    assert sum(number(prefix, sidx+36+12*i) for i in range(count)) == 432_000_000
    assert sidx + number(prefix, sidx) + sum(number(prefix, sidx+32+12*i) for i in range(count)) + 65536 == total
    return prefix[sidx:sidx+number(prefix, sidx)]


def probe(exe, folder, scale, *, old=False, decode=False, gap=None):
    with tempfile.TemporaryDirectory(prefix="BloodCueStreamProbe-Hls-") as d:
        root = Path(d)
        media = root / "mock-hls"
        shutil.copytree(folder, media)
        origin = media / "v-init.cmfv"
        init = bytearray(origin.read_bytes())
        off = init.index(b"mvhd") + 16
        init[off:off+4] = scale.to_bytes(4, "big")
        origin.write_bytes(init)
        audio = media / "audio.m3u8"
        if gap is not None:
            # Test the existing inclusive two-second admission boundary
            # without requiring the malformed fixture to decode.
            rest = 432_000_000 + gap - sum(intervals(audio)[:-1])
            text = audio.read_text()
            index = text.rindex("#EXTINF:")
            audio.write_text(text[:index] + f"#EXTINF:{rest//1000000}.{rest%1000000:06d}" +
                             text[text.index(",", index):])
            assert sum(intervals(audio)) == 432_000_000 + gap
        env = probe_environment(BLOOD_TRACE="1", BLOODCUE_RELAY="0" if decode else "1",
                   BLOODCUE_ENGINE="decode" if decode else "0", BLOODCUE_LONG_CLOCK="1")
        cmd = [str(exe.resolve()), "--profile-dir", d, "--demo"]
        if decode:
            finished = subprocess.run(cmd, env=env, capture_output=True, timeout=75)
            if old:
                assert finished.returncode == 92 and b"error=SourceReader hr=-1072877852" in finished.stdout
                print("clock-baseline-source-reader=-1072877852")
            else:
                assert finished.returncode == 0, f"long decode status {finished.returncode}"
                for step in (b"decoded-video", b"decoded-pcm", b"wide-seek second=430", b"wide-seek second=5"):
                    assert b"engine=" + step in finished.stdout
                print("clock-decode=1920x1080 video=ok pcm=ok seconds=432 seek=430,5")
            return
        directory = root / "BloodCueStream"
        status = 502 if (old and scale != 1000) or (gap is not None and gap > 2_000_000) else 200
        index = None
        with subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                base = urlsplit(wait_relay(proc, directory / "relay.txt", 20))
                assert base.hostname == "127.0.0.1"
                code, headers, body = get(base, base.path, "HEAD")
                assert code == status and not body, (code, status)
                if code == 200:
                    # The sidx ends at the aligned start of the first slot.
                    code, _, prefix = get(base, base.path, headers={"Range": "bytes=0-65535"})
                    assert code == 206
                    index = check_header(prefix, init, scale, int(headers["Content-Length"]))
                    if not old:
                        assert (prefix.index(b"sidx") - 4 + len(index)) % 65536 == 0
            finally:
                if directory.is_dir():
                    (directory / "stop.txt").write_bytes(b"1")
                try:
                    raw, _ = proc.communicate(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.communicate()
                    raise
        assert proc.returncode == 0
        trace = diagnostics(raw)
        if not old:
            assert "relaydiag=init video=746 audio=732" in trace
            assert f"video_us=432000000 audio_us={sum(intervals(audio))} " in trace
            assert f"relaydiag=duration video_scale={scale} audio_scale=1000 " in trace
            if status == 200:
                assert f"mvhd_in=0 mvhd_out={int(scale != 1000)} ticks={432*scale}" in trace
            else:
                assert "phase=before stage=duration-mismatch error=unavailable local=502 " in trace
        print(f"clock-old={old} scale={scale} ticks={432*scale} gap={gap} local={status}")
        return index


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--exe", type=Path)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("Relay checks require Python assertions")
    if bool(args.exe) != bool(args.baseline):
        parser.error("--exe and --baseline are required together for the duration comparison")
    if not args.exe:
        generate(args.folder)
    else:
        reference = probe(args.baseline, args.folder, 1000, old=True)
        probe(args.baseline, args.folder, 10_000_000, old=True)
        probe(args.baseline, args.folder, 10_000_000, old=True, decode=True)
        for scale in (1000, 10_000_000):
            index = probe(args.exe, args.folder, scale)
            if index != reference:
                raise AssertionError(f"Changed seek index at timescale {scale}")
        probe(args.exe, args.folder, 10_000_000, decode=True)
        probe(args.exe, args.folder, 10_000_000, gap=2_000_000)
        probe(args.exe, args.folder, 10_000_000, gap=2_000_001)

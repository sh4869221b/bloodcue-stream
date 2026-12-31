"""Exercise trace accounting and HLS probe inputs without Windows or a network."""
from argparse import Namespace
from contextlib import redirect_stdout
from email.message import Message
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import ANY, patch

import hls_daily
import hls_probe
from hls_seek import check_reads, report


class ProbeInputs(unittest.TestCase):
    def test_other_probe_modes_are_not_inherited(self):
        with patch.dict(os.environ, BLOODCUE_IDENTITY_PORT="90", BLOODCUE_SEEK_PORT="91", BLOOD_TRACE="1"):
            env = hls_probe.probe_environment(BLOODCUE_RELAY="1")
            self.assertEqual({k: v for k, v in env.items() if k.startswith(("BLOOD_", "BLOODCUE_"))},
                             {"BLOODCUE_RELAY": "1"})

    def test_decode_uses_the_requested_clip_when_preparing_a_fixture(self):
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, WINEPREFIX=temp):
            (Path(temp) / "drive_c").mkdir()
            args = Namespace(fixture=None, hd=Path("motion.mp4"), identity=True, split=True, decode=True)
            with patch.object(hls_probe, "fixture", side_effect=FileNotFoundError) as make:
                with self.assertRaises(FileNotFoundError):
                    hls_probe.launch(args)
                make.assert_called_once_with(ANY, True, hd=args.hd, split_only=True)

    def test_diagnostics_reject_missing_baseline_and_optimized_python_before_launch(self):
        for script, flags, args, message in [
                ("relay_duration.py", [], [], "--baseline"),
                ("relay_duration.py", ["-O"], ["--baseline", "old"], "assertions"),
                ("relay_diagnostics.py", ["-O"], [], "assertions"),
                ("hls_probe.py", [], ["--fixture", "inputs", "--hd", "hd.mp4"], "--hd")]:
            with self.subTest(script=script, flags=flags):
                folder = [] if script == "hls_probe.py" else ["inputs"]
                proc = subprocess.run([sys.executable, *flags, Path(__file__).with_name(script), *folder,
                                       "--exe", "probe", *args], capture_output=True, text=True)
                self.assertEqual(proc.returncode, 2, proc.stderr)
                self.assertIn(message, proc.stderr.splitlines()[-1])

    def test_protected_timing_requires_both_tracks_and_unchanged_parts(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "split"
            root.mkdir()
            (root / "index.m3u8").write_text('#EXTM3U\n#EXT-X-MEDIA:TYPE=AUDIO,URI="audio.m3u8"\n'
                '#EXT-X-STREAM-INF:RESOLUTION=1920x1080,FRAME-RATE=60.000\nvideo.m3u8\n')
            for track in ("video", "audio"):
                kind = track[0]
                init = f"{kind}-init.cmf{kind}"
                video = b"stsd" + bytes(12) + b"avc1" + bytes(24) + bytes.fromhex("0780 0438")
                (root / init).write_bytes(video if track == "video" else b"init")
                lines = ["#EXTM3U", f'#EXT-X-MAP:URI="/fixture/{init}"']
                for i in range(8):
                    name = f"{kind}{i}.cmf{kind}"
                    (root / name).write_bytes(b"part")
                    lines.extend(["#EXTINF:2,", "/fixture/" + name])
                (root / f"{track}.m3u8").write_text("\n".join(lines))
            with self.assertRaises(ValueError):
                hls_daily.protected_fixture(root)
            # Only playlist state and file identity are examined in this test.
            with patch.object(hls_probe.hls_identity, "encrypt"):
                hls_probe.hls_identity.generate(root)
            fixture = root.parent / "identity"
            expected = hls_daily.protected_fixture(fixture)
            init = fixture / "v-init.cmfv"
            valid = init.read_bytes()
            init.write_bytes(valid[:-4] + bytes.fromhex("01e0 010e"))
            with self.assertRaisesRegex(ValueError, "1920x1080"):
                hls_daily.protected_fixture(fixture)
            init.write_bytes(valid)
            for track in ("audio", "video"):
                path = fixture / f"{track}.m3u8"
                original = path.read_bytes()
                path.write_bytes((root / path.name).read_bytes())
                with self.assertRaises(ValueError):
                    hls_daily.protected_fixture(fixture)
                path.write_bytes(original)
            (fixture / "v0.cmfv").write_bytes(b"different part")
            with self.assertRaisesRegex(ValueError, "digest"):
                hls_daily.measure("probe", fixture, expected)

    def test_plain_relay_counts_only_verified_404_responses(self):
        origin = "http://127.0.0.1:12345/" + "a" * 48 + "/"
        url = origin + "0.m3u8"
        names = ["init.mp4"] + [f"part{i}.m4s" for i in range(8)]
        raw = ("#EXTM3U\n" + "\n".join(origin + n for n in names)).encode()
        data = bytes(range(64))
        movie = b"sizeftypmoov" + bytes(500)
        refused = []

        def get(base, path, method="GET", headers=None):
            headers = headers or {}
            result = Message()
            name = path.rsplit("/", 1)[-1]
            if name == "index.m3u8":
                result["Content-Type"] = "application/vnd.apple.mpegurl"
                return 200, result, raw
            if (method == "POST" or not path.startswith(base.path[:-6]) or "?" in path
                    or "Host" in headers or headers.get("Range") == "bytes=3-2"):
                refused.append(path)
                return 404, result, b""
            body = movie if name == "0.m3u8" else data
            result["Content-Type"] = "video/mp4"
            result["Content-Length"] = str(len(body))
            if "Range" not in headers:
                return 200, result, b"" if method == "HEAD" else body
            lo, hi = headers["Range"].removeprefix("bytes=").split("-")
            if not lo:
                return 206, result, body[-int(hi):]
            if int(lo) >= len(body):
                return 416, result, b""
            result["Content-Range"] = f"bytes {lo}-{hi}/{len(body)}"
            return 206, result, body[int(lo):int(hi)+1]

        with tempfile.TemporaryDirectory() as temp, patch.object(hls_probe, "get", get), redirect_stdout(StringIO()) as out:
            for name in names:
                (Path(temp) / name).write_bytes(data)
            hls_probe.verify(url, Path(temp))
            self.assertEqual(len(refused), 9)
            self.assertIn(f"refused={len(refused)}\n", out.getvalue())
            def accepts_wrong_view(base, path, method="GET", headers=None):
                if path.endswith("?view=1") and headers:
                    return 206, Message(), b""
                return get(base, path, method, headers)
            with patch.object(hls_probe, "get", accepts_wrong_view), self.assertRaisesRegex(ValueError, "404"):
                hls_probe.verify(url, Path(temp))


class BodyAccounting(unittest.TestCase):
    def test_interleaved_partial_read_is_charged_once(self):
        trace = """seekdiag=listen us=1 id=1
seekdiag=accept us=7 id=1
seekdiag=range us=8 id=1 start=0 end=9999999 size=9999999
seekdiag=window us=9 id=1 group=0 hit=false
seekdiag=fetch us=10 part=v0.cmfv
seekdiag=read us=12 start=10 bytes=456
seekdiag=begin us=15 gen=1 second=180 target=1800000000 from=100000000 rate=200
seekdiag=listen us=18 id=2
seekdiag=listen us=20 id=2
seekdiag=accept us=25 id=2
seekdiag=range us=26 id=2 start=8686344 end=9999999 size=9999999
seekdiag=window us=27 id=2 group=30 hit=false
seekdiag=fetch us=28 part=v30.cmfv
seekdiag=read us=29 start=28 bytes=4321
seekdiag=body us=30 start=28 part=v30.cmfv bytes=4321 complete=true
event=stream_prime target=1800000000 audio_us=1 picture_us=2 uploads=2
event=stream_seek target=1800000000 indexed=true ready=true position_us=11 prime_us=4
seekdiag=primed us=31 gen=1 video=1800000000 marker=30 decoded=20
seekdiag=present us=33 gen=1 hz=2000 audio_us=32
seekdiag=read us=34 start=10 bytes=123
seekdiag=body us=35 start=10 bytes=579 complete=false detached=true
seekdiag=window us=36 id=2 group=30 hit=false
seekdiag=fetch us=37 part=v30.cmfv
seekdiag=read us=38 start=37 bytes=1000
seekdiag=body us=39 start=37 part=v30.cmfv bytes=1000 complete=false
seekdiag=progress us=40 gen=1 audio=1801000000 video=1800900000 underruns=0"""
        with redirect_stdout(StringIO()):
            rows, events = report(trace.splitlines(), "partial")
        origin = [dict(name=f"v{i}.cmfv", size=4321) for i in (0,30,30)]
        check_reads(events, origin)
        self.assertEqual(rows[0]["bytes"], 456)
        self.assertEqual(rows[1]["bytes"], 5444)
        self.assertEqual(rows[1]["to_present_bytes"], 4321)
        self.assertEqual(rows[1]["old_bytes"], 123)
        self.assertEqual(rows[1]["previous_connection_bytes"], 123)
        self.assertEqual(rows[1]["accept_us"], 7)
        self.assertEqual(rows[1]["repeats"], ["v30.cmfv"])
        self.assertEqual(rows[0]["transfers"][0]["response_bytes"], 579)
        self.assertTrue(rows[0]["transfers"][0]["detached"])
        self.assertEqual(rows[1]["transfers"][0]["track"], "v")
        self.assertEqual(rows[1]["transfers"][0]["ordinal"], 30)
        self.assertEqual(rows[1]["picture_prime_ms"], .002)
        self.assertEqual(rows[1]["uploads"], 2)
        with self.assertRaises(ValueError):
            check_reads([r for r in events if r["us"] != 34], origin)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            check_reads(events + [next(r for r in events if r["us"] == 35)], origin)


if __name__ == "__main__":
    unittest.main()

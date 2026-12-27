"""Offline-only RFC 8216 fixtures and checks for the synthetic split clip."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import http.server
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
from urllib.parse import urlsplit


def fixture_key(index: int) -> bytes:
    # Public test material, never a service key. No secrets in CI artifacts.
    return bytes(range(16 * index, 16 * (index + 1)))


def encrypt(path: Path, key: int, iv: int) -> None:
    # Generate independent test vectors using the build host's OpenSSL.
    proc = subprocess.run(
        ["openssl", "enc", "-aes-128-cbc", "-nosalt",
         "-K", fixture_key(key).hex(), "-iv", iv.to_bytes(16, "big").hex()],
        input=path.read_bytes(), stdout=subprocess.PIPE, check=True)
    path.write_bytes(proc.stdout)


def generate(split: Path) -> None:
    """Encrypt only the files from our own generated video and audio playlists."""
    dst = split.parent / "identity"
    shutil.copytree(split, dst)
    for name in ("video", "audio"):
        manifest = dst / f"{name}.m3u8"
        kind = name[0]
        video = kind == "v"
        base = 2**32 + 255 if video else 37
        output = []
        index = 0
        for line in manifest.read_text("utf-8").splitlines():
            if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
                line = f"#EXT-X-MEDIA-SEQUENCE:{base}"
            elif line.startswith("#EXT-X-MAP:") and not video:
                # The audio map has its own explicit IV. The video map is clear.
                output.append('#EXT-X-KEY:METHOD=AES-128,URI="/fixture/k6.key",IV=0x11')
                encrypt(dst / "a-init.cmfa", 6, 17)
            elif line.startswith("#EXTINF:"):
                # Rotate across more grants than the bounded in-memory set.
                # Use independent sequence numbers and a temporary clear part.
                part = dst / f"{kind}{index}.cmf{kind}"
                if index == 5:
                    output.append("#EXT-X-KEY:METHOD=NONE")
                else:
                    key = (0 if video else 3) + (0 if index < 3 else 1 if index < 6 else 2)
                    iv = base + index
                    if index == 3:
                        iv = (1 << 127) + base + index
                        output.append(f'#EXT-X-KEY:METHOD=AES-128,KEYFORMAT="identity",'
                                      f'URI="k{key}.key",IV=0x{iv:032X},KEYFORMATVERSIONS="1"')
                    elif index in (0, 4, 6):
                        output.append(f'#EXT-X-KEY:METHOD=AES-128,URI="/fixture/k{key}.key"')
                    encrypt(part, key, iv)
                index += 1
            output.append(line)
        assert 8 <= index <= 9
        manifest.write_text("\n".join(output) + "\n", encoding="utf-8")


def install_keys(media: Path) -> None:
    assert media.parent.name.startswith("BloodCueStreamProbe-Hls-")
    for i in range(7):
        (media / f"k{i}.key").write_bytes(fixture_key(i))


def verify_protected(get, url: str, media: Path) -> bytes:
    """Fail without output on bad inputs, then read the unmodified fixture."""
    base = urlsplit(url)
    assert base.scheme == "http" and base.hostname == "127.0.0.1" and base.port
    assert media.parent.name.startswith("BloodCueStreamProbe-Hls-")
    # A failed preparation must never publish a partially initialized movie.
    manifest = media / "video.m3u8"
    doc = manifest.read_bytes()
    key = media / "k0.key"
    first = media / "v0.cmfv"
    invalid = [
        (manifest, doc.replace(b"METHOD=AES-128", b"METHOD=SAMPLE-AES", 1)),
        (manifest, doc.replace(b"METHOD=AES-128", b'METHOD=AES-128,KEYFORMAT="unsupported"', 1)),
        (key, fixture_key(0)[:-1]),
        (key, fixture_key(0) + b"x"),
        (key, fixture_key(7)),
        (first, first.read_bytes()[:-1]),
    ]
    for path, failure in invalid:
        saved = path.read_bytes()
        assert saved != failure
        try:
            path.write_bytes(failure)
            status, _, body = get(base, base.path, headers={"Range": "bytes=0-511"})
            assert status == 502 and not body
        finally:
            path.write_bytes(saved)
    print("identity=invalid-inputs-rejected")
    status, headers, _ = get(base, base.path, "HEAD")
    assert status == 200 and headers.get_content_type() == "video/mp4"
    # Neither a manifest route nor a guessed slot exposes the key.
    directory = base.path.removesuffix("0.m3u8")
    for relative in ["index.m3u8", "k0.key", "1.m3u8", "2.m3u8"] + [f"{i}.key" for i in range(32)]:
        status, _, body = get(base, directory + relative)
        assert status == 404 and not body
    print("identity=private")
    return read_movie(get, base)


def read_movie(get, base) -> bytes:
    status, headers, movie = get(base, base.path)
    assert status == 200 and 0 < len(movie) == int(headers["Content-Length"]) <= 32 * 1024 * 1024
    assert headers.get_content_type() == "video/mp4" and movie[4:8] == b"ftyp"
    # Read back across the movie after early windows and handles were evicted.
    for pos in [len(movie) // 2, 1024, len(movie) * 3 // 4, 0]:
        status, _, span = get(base, base.path, headers={"Range": f"bytes={pos}-{pos+65535}"})
        assert status == 206 and span == movie[pos:pos+65536]
    # Media Foundation uses separate audio and video readers. Exercise
    # simultaneous ranges on one relay, including an uncached seek.
    with ThreadPoolExecutor(max_workers=2) as pool:
        positions = [len(movie) // 2, 4096]
        pending = [pool.submit(get, base, base.path, headers={"Range": f"bytes={p}-{p+131071}"})
                   for p in positions]
        for p, reply in zip(positions, pending):
            status, _, span = reply.result()
            assert status == 206 and span == movie[p:p+131072]
    return movie


class KeyFixture(http.server.BaseHTTPRequestHandler):
    """Only these deterministic synthetic responses are available on loopback."""

    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.seen.append(self.path)
        if self.path in ("/401", "/403", "/410", "/redirect"):
            self.send_response(302 if self.path == "/redirect" else int(self.path[1:]))
            if self.path == "/redirect":
                self.send_header("Location", "/never-follow")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        data = fixture_key(0)
        if self.path.startswith("/body-"):
            data = bytes(range(256)) * 768 + bytes(range(5))
            if self.path == "/body-large":
                data += b"x"
            elif self.path == "/body-empty":
                data = b""
        if self.path == "/partial":
            self.send_header("Content-Range", "bytes 0-15/32")
        if self.path in ("/chunked", "/overflow", "/early", "/body-chunked", "/body-large"):
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            body = {"/overflow": data + b"x", "/early": data[:12]}.get(self.path, data)
            for piece in (body[:5], body[5:]):
                self.wfile.write(f"{len(piece):X}\r\n".encode("ascii") + piece + b"\r\n")
            self.wfile.write(b"0\r\n\r\n")
        else:
            body = {"/short": data[:-1], "/long": data + b"x"}.get(self.path, data)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


def check_reader(exe: Path) -> None:
    windows = os.name == "nt"
    drive = None if windows else Path(os.environ["WINEPREFIX"]) / "drive_c"
    with tempfile.TemporaryDirectory(prefix="BloodCueStreamProbe-Hls-", dir=drive) as d, \
            http.server.HTTPServer(("127.0.0.1", 0), KeyFixture) as server:
        server.seen = []
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            profile = d if windows else "C:\\" + Path(d).name
            cmd = ([] if windows else ["wine64"]) + [str(exe), "--profile-dir", profile, "--demo"]
            env = dict(os.environ, BLOODCUE_IDENTITY_PORT=str(server.server_port), BLOOD_TRACE="1")
            proc = subprocess.run(cmd, timeout=40, env=env, stdout=subprocess.PIPE)
        finally:
            server.shutdown()
            thread.join()
        markers = set(proc.stdout.splitlines())
        required = {b"media=bounded-bodies", b"identity=exact", b"identity=invalid-rejected", b"identity=delivery-rejected", b"identity=cancelled"}
        for marker in sorted(markers & required):
            print(marker.decode("ascii"))
        assert not proc.returncode and required.issubset(markers), proc.returncode
        assert server.seen == ["/body-fixed", "/body-chunked", "/body-large", "/body-text", "/body-empty",
                               "/exact", "/chunked", "/short", "/long", "/overflow", "/early",
                               "/partial", "/redirect", "/401", "/403", "/410", "/cancel"]

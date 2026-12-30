"""Generate a marked split VOD and serve it only on an ephemeral loopback port."""
from array import array
from contextlib import contextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import subprocess
import threading
import time

from relay_duration import intervals

SECONDS = 216
CUT = 6


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_markers(folder, video, audio):
    """Decode the generated inputs independently of the Windows pipeline."""
    def decode(k, count, options, fmt):
        names = [f"{k}-init.cmf{k}"] + [f"{k}{i}.cmf{k}" for i in range(count)]
        data = b"".join((folder / name).read_bytes() for name in names)
        return subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", *options,
                                        "-i", "pipe:0", *fmt, "pipe:1"], input=data)

    frames = decode("v", len(video), ["-skip_frame", "nokey"],
                    ["-vf", "crop=384:64:0:0,format=gray", "-fps_mode", "passthrough", "-f", "rawvideo"])
    size = 384 * 64
    if len(frames) != size * 3 * len(video):
        raise ValueError("Expected three intra pictures per video cut")
    for i in range(3 * len(video)):
        marker = sum(int(frames[i*size + 32*384 + bit*64 + 32] > 128) << bit for bit in range(6))
        if marker != i // 3:
            raise ValueError("Incorrect video marker")
    pcm = array("h", decode("a", len(audio), [], ["-f", "s16le"]))
    for i in range(len(video)):
        at = i * CUT * 48000 + 12000
        hop = pcm[at:at+4800]
        hz = 10 * sum(a < 0 <= b for a, b in zip(hop, hop[1:]))
        if abs(hz - (500 + i * 50)) > 10:
            raise ValueError("Incorrect audio marker")


def generate(folder):
    folder.mkdir(parents=True)

    def hls(track, args):
        k = track[0]
        init = f"{k}-init.cmf{k}"
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *args, "-f", "hls",
                        "-hls_playlist_type", "vod", "-hls_segment_type", "fmp4",
                        "-hls_time", str(CUT), "-hls_fmp4_init_filename", init,
                        "-hls_segment_filename", f"{k}%d.cmf{k}", f"{track}.m3u8"],
                       cwd=folder, check=True)
        file = folder / f"{track}.m3u8"
        data = file.read_text()
        for part in folder.glob(f"{k}*.cmf{k}"):
            if part.stat().st_size > 4194304:
                raise ValueError("Synthetic part too large")
            data = data.replace(part.name, f"https://asset.domand.nicovideo.jp/fixture/{part.name}")
        file.write_text(data, encoding="ascii")
        return intervals(file)

    # The top six luma tiles encode the video ordinal. Every cut is an
    # IDR, with two additional random access points within the fragment.
    bars = ["drawbox=0:0:384:64:black:fill"] + [
        f"drawbox={i*64}:0:64:64:white:fill:enable='bitand(floor(t/{CUT}),{1<<i})'" for i in range(6)]
    video = hls("video", ["-f", "lavfi", "-i", f"testsrc2=size=1920x1080:rate=30:duration={SECONDS}",
                          "-vf", ",".join(bars), "-c:v", "libx264", "-g", "60", "-sc_threshold", "0",
                          "-bf", "2", "-threads", "3", "-preset", "veryfast", "-b:v", "2200k",
                          "-maxrate", "3000k", "-bufsize", "4000k"])
    # Pitch identifies the source cut even at 2x. Shift the transition
    # slightly before the cut so encoder delay won't obscure a landing.
    tone = f"aevalsrc=0.15*sin(2*PI*(500+50*floor((t+0.2)/{CUT}))*t):s=48000:d={SECONDS}"
    audio = hls("audio", ["-f", "lavfi", "-i", tone, "-c:a", "aac", "-b:a", "96k", "-threads", "1"])
    if video != [CUT*1_000_000] * (SECONDS//CUT) or abs(sum(video)-sum(audio)) > 50_000:
        raise ValueError("Unexpected VOD duration")
    verify_markers(folder, video, audio)
    data = (folder / "v-init.cmfv").read_bytes()
    off = data.index(b"avcC") + 5
    codec = data[off:off+3].hex().upper()
    (folder / "index.m3u8").write_text(
        '#EXTM3U\n#EXT-X-VERSION:7\n'
        '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="tone",DEFAULT=YES,AUTOSELECT=YES,URI="audio.m3u8"\n'
        f'#EXT-X-STREAM-INF:BANDWIDTH=3400000,RESOLUTION=1920x1080,CODECS="avc1.{codec},mp4a.40.2",AUDIO="a"\n'
        'video.m3u8\n', encoding="ascii")
    manifest = {p.name: digest(p) for p in sorted(folder.iterdir())}
    (folder / "manifest.json").write_text(json.dumps(manifest, sort_keys=True) + "\n", encoding="ascii")
    print("seek-fixture", len(video), len(audio), sum(p.stat().st_size for p in folder.iterdir()),
          digest(folder / "manifest.json"), flush=True)


@contextmanager
def origin(folder, *, delay=0, refusal=False):
    names = set(json.loads((folder / "manifest.json").read_bytes()))
    requests = []

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def handle(self):
            try:
                super().handle()
            except ConnectionResetError:
                pass  # The player closed a keep-alive socket at shutdown.

        def do_GET(self):
            name = self.path[1:]
            if (self.path != "/" + name or name not in names or Path(name).name != name
                    or any(k in self.headers for k in ("Cookie", "Authorization", "Range"))):
                self.send_error(403)
                return
            data = (folder / name).read_bytes()
            entry = dict(name=name, size=len(data), sent=0)
            requests.append(entry)
            if refusal and name in ("v30.cmfv", "v28.cmfv"):
                code = 429 if name == "v30.cmfv" else 403
                entry.update(status=code, size=0)
                self.send_response(code)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Type", "application/octet-stream")
            self.end_headers()
            # This is a server-side count, never used as received bytes.
            try:
                for i in range(0, len(data), 65536):
                    if i == 0:
                        time.sleep(.012)
                    elif name == "v18.cmfv" and i == 65536 and delay:
                        entry["pause_s"] = delay
                        time.sleep(delay)
                    elif i % 262144 == 0:
                        time.sleep(.006)
                    chunk = data[i:i+65536]
                    self.wfile.write(chunk)
                    entry["sent"] += len(chunk)
            except (ConnectionError, TimeoutError):
                self.close_connection = True

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        thread.start()
        try:
            yield server.server_port, requests
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    import sys
    generate(Path(sys.argv[1]))

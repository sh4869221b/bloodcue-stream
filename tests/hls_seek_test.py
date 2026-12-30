"""Exercise trace accounting without Media Foundation or a network connection."""
from contextlib import redirect_stdout
from io import StringIO
import unittest

from hls_seek import check_reads, report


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

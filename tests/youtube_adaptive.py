"""Test the packaged concurrency controller with reproducible transfer traces."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(sys.argv[1]).resolve()))
from unifetch_transfer import ChunkSizer, MIB, Window


class Trace:
    def __init__(self, count=0):
        self.now = self.done = 0
        self.window = Window(count, clock=lambda: self.now)

    def progress(self, seconds, speed, active=None):
        self.now += seconds
        self.done += seconds * speed
        self.window.active = self.window.width if active is None else active
        self.window.progress({"status": "downloading", "downloaded_bytes": self.done})

    def sample(self, speed):
        self.progress(0, 0)
        self.progress(3, speed)

    def sweep(self, speeds):
        observed = []
        for speed in speeds:
            observed.append(self.window.width)
            self.sample(speed)
        assert observed == [2, 4, 6, 8, 12, 16], observed
        return self.window.width


def suite():
    trace = Trace()
    assert trace.sweep([100, 100, 100, 100, 140, 200]) == 16
    print("Auto explores beyond early plateaus and selects 16 when fastest")
    trace = Trace()
    assert trace.sweep([100, 180, 200, 310, 245, 195]) == 8
    trace.progress(4, 1000, active=14)
    assert trace.window.width == 8 and trace.window.started is None
    print("Auto returns to the fastest intermediate count and ignores draining workers")
    trace = Trace()
    assert trace.sweep([100, 200, 201, 202, 203, 208]) == 4
    print("Auto conserves connections within five percent of the fastest speed")
    for _ in range(15):
        trace.sample(200)
    assert trace.window.width == 6
    trace.sample(320)
    assert trace.window.width == 6
    trace.sample(320)
    assert trace.window.width == 6
    print("Periodic retesting can promote a faster connection count")
    trace.sample(150)
    assert trace.window.width == 6
    trace.sample(150)
    assert trace.sweep([120, 150, 180, 215, 270, 210]) == 12
    print("A sustained slowdown triggers a fresh comparison")
    trace.window.backoff()
    assert trace.window.width == 6
    trace.progress(1, 700)
    trace.progress(4, 700)
    assert trace.window.width == 6
    trace.progress(1, 0)
    trace.sample(60)
    trace.sample(110)
    trace.sample(110)
    trace.sample(90)
    assert trace.window.width == 8
    print("Retries reduce concurrency, cool down and clear old samples")
    for _ in range(5):
        trace.window.backoff()
    assert trace.window.width == 1
    trace.progress(10, 0)
    trace.progress(10, 0)
    assert trace.window.width == 1
    print("Auto never goes below one or ramps up a stalled transfer")
    for count in (1, 3, 8, 16):
        fixed = Trace(count)
        for speed in (20, 200, 2, 100):
            fixed.sample(speed)
            fixed.window.backoff()
            assert fixed.window.width == count
    print("Manual connection counts remain fixed")
    trace = Trace()
    for speed in [100, 120, 150, 170, 190]:
        trace.sample(speed)
    trace.progress(0, 0)
    for speed in (100, 410, 100):
        trace.progress(1, speed)
    assert trace.window.width == 12
    print("A single buffered burst cannot displace sustained higher throughput")
    trace.progress(0, 0)
    trace.progress(7, 0)
    assert trace.window.width == 6
    print("Stalled workers reduce Auto concurrency")
    sizing = ChunkSizer(2**33, None)
    for _ in range(8):
        sizing.record(16*MIB, .2)
    assert sizing.next_size(2**33, 8) == 32*MIB
    assert sizing.next_size(10*MIB, 8) == MIB
    assert sizing.next_size(5001, 2) == 5001
    assert sizing.slow(128*1024, 4, 2*MIB, 4*MIB)
    assert not sizing.slow(128*1024, 1, 2*MIB, 4*MIB)
    assert not sizing.slow(128*1024, 4, 2*MIB, 128*1024)
    print("Fast connections reach 32 MiB, with smaller final ranges and slow-worker detection")
    for _ in range(16):
        sizing.record(MIB, 8)
    assert sizing.next_size(2**33, 2) == MIB
    print("Sustained low bandwidth reduces future requests to 1 MiB")
    sizing = ChunkSizer(2**33, 10*MIB)
    for _ in range(6):
        sizing.record(4*MIB, .05)
    assert sizing.next_size(2**33, 2) == 10*MIB
    print("The extractor's per-request size cap is respected")


if __name__ == "__main__":
    suite()

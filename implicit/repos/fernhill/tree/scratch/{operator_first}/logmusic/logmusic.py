"""access log -> ambient music. run: python logmusic.py access.log | aplay -f cd"""
import math, re, sys, struct

RATE = 44100
PENTA = [0, 2, 4, 7, 9]  # semitones
LINE = re.compile(r'"(\w+) (\S+) HTTP/[\d.]+" (\d{3}) \d+ ([\d.]+)')


def note_for(path: str) -> float:
    base = 220.0
    idx = sum(map(ord, path.split("?")[0])) % len(PENTA)
    octave = (len(path) // 12) % 2
    return base * (2 ** ((PENTA[idx] + 12 * octave) / 12))


def tone(freq: float, secs: float, tail: float, amp: float = 0.3):
    n = int(RATE * (secs + tail))
    for i in range(n):
        t = i / RATE
        env = min(1.0, t / 0.05) * math.exp(-t / max(0.2, tail))
        yield amp * env * math.sin(2 * math.pi * freq * t)


def main(path: str) -> None:
    out = sys.stdout.buffer
    for line in open(path):
        m = LINE.search(line)
        if not m:
            continue
        method, route, status, latency = m.group(1), m.group(2), int(m.group(3)), float(m.group(4))
        tail = min(latency, 2.0) * 1.5   # slower request = longer tail
        for s in tone(note_for(route), 0.25, tail):
            out.write(struct.pack("<h", int(s * 32767)))


if __name__ == "__main__":
    main(sys.argv[1])

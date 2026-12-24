#!/usr/bin/env python3
"""Watch memory while apps compile.

Start it in the background before the compile and send SIGTERM afterwards. It
prints one line with the free memory at the start, one at the end, and one with
the peaks: the largest resident size a compiler process reached, the lowest
available memory and the highest swap use.
"""
import os
import signal
import sys
import time

# alc, the AL tool that wraps it, and altool (workspace compile).
COMPILERS = {"al", "alc", "altool"}
INTERVAL_SECONDS = 2


def fields(path):
    """The "Name: value kB" lines of a /proc file as {name: MiB}."""
    values = {}
    with open(path) as f:
        for line in f:
            name, _, rest = line.partition(":")
            parts = rest.split()
            if len(parts) == 2 and parts[1] == "kB":
                values[name] = int(parts[0]) // 1024
    return values


def compiler_name(args):
    # "alc ...", or "dotnet /path/alc.dll ..."
    for arg in args[:3]:
        name = os.path.basename(arg)
        stem = name[:-4] if name.lower().endswith(".dll") else name
        if stem.lower() in COMPILERS:
            return name
    return None


def compiler_peaks():
    """Peak resident MiB (VmHWM) of every running compiler process."""
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                args = f.read().decode(errors="replace").split("\0")
            name = compiler_name(args)
            if name:
                yield fields(f"/proc/{pid}/status").get("VmHWM", 0), name
        except OSError:  # the process ended while we read it
            pass


def state():
    m = fields("/proc/meminfo")
    return m["MemAvailable"], m["MemTotal"], m["SwapTotal"] - m["SwapFree"], m["SwapTotal"]


def line(label, s):
    available, total, swap_used, swap_total = s
    print(f"Compile memory {label}: {available} of {total} MiB available, "
          f"{swap_used} of {swap_total} MiB swap used", flush=True)


def main():
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(True))
    first = state()
    line("before", first)
    peak = (0, "none seen")
    lowest, swapped = first[0], first[2]
    while not stop:
        peak = max([peak, *compiler_peaks()])
        now = state()
        lowest, swapped = min(lowest, now[0]), max(swapped, now[2])
        time.sleep(INTERVAL_SECONDS)
    line("after", state())
    print(f"Compile memory peak: compiler process {peak[0]} MiB resident ({peak[1]}), "
          f"lowest available {lowest} MiB, highest swap used {swapped} MiB", flush=True)


if __name__ == "__main__":
    sys.exit(main())

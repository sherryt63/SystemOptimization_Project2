"""Check original query results and latency quantiles using Python 3.8+."""
import csv
import math
import random
import statistics
import sys
from collections import defaultdict
from pathlib import Path

EXPECTED = [1333,1125,1076,965,973,1121,1099,1176,854,1023,1107,1204,797,1015,984,1120]


def check(root):
    sequences = {}
    for rep in (1, 2, 3):
        seq = list(range(16)) * 128
        random.Random(314159 + rep).shuffle(seq)
        sequences[rep] = seq
    total = 0
    folders = sorted(root.glob("vcpu*-*/queries.csv"))
    if len(folders) != 4:
        raise ValueError("Expected four complete study runs")
    for path in folders:
        cells = defaultdict(dict)
        with path.open(newline="") as f:
            for row in csv.DictReader(f):
                key = int(row["repeat"]), row["group"], int(row["clients"])
                pos, case = int(row["position"]), int(row["case"])
                if not 0 <= pos < 2048 or pos in cells[key] or sequences[key[0]][pos] != case:
                    raise ValueError("Unexpected query sequence in " + str(path))
                if int(row["client"]) != pos % key[2] or int(row["trips"]) != EXPECTED[case]:
                    raise ValueError("Unexpected client or count in " + str(path))
                cells[key][pos] = float(row["ms"])
                total += 1
        expected = {(r,g,c) for r in range(1,4) for g in ("baseline","indexed") for c in (1,2,4,8)}
        if set(cells) != expected:
            raise ValueError("Missing experiment condition")
        with path.with_name("trials.csv").open(newline="") as f:
            for row in csv.DictReader(f):
                key = int(row["repeat"]), row["group"], int(row["clients"])
                times = sorted(cells.pop(key).values())
                if len(times) != 2048 or times[0] < 0:
                    raise ValueError("Invalid samples")
                for actual, col in [(statistics.median(times),"p50_ms"),(times[math.ceil(.95*len(times))-1],"p95_ms")]:
                    if not math.isclose(actual,float(row[col]),abs_tol=1e-8):
                        raise ValueError("Invalid " + col)
        if cells:
            raise ValueError("Missing trial summary")
        print(path.parent.name, "24 trials, counts and quantiles OK")
    print(total, "verified requests")


if __name__ == "__main__":
    check(Path(sys.argv[1]))

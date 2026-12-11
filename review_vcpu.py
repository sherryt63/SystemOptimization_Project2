"""Compare two pairs of completed vcpu_bench runs after copying results/ from Ubuntu."""
import argparse
import csv
import json
import statistics
from pathlib import Path


def locate(root, cpus, first, second):
    if second:
        if first == second:
            raise ValueError("Two distinct runs are required for each CPU count.")
        return [root / first, root / second]
    alternatives = sorted(p.parent.name for p in root.glob("vcpu{}-*/summary.json".format(cpus))
                          if p.parent.name != first)
    if len(alternatives) != 1:
        raise ValueError("Select a completed rerun with --new{}; candidates: {}".format(cpus, alternatives))
    return [root / first, root / alternatives[0]]


def read_run(folder, cpus):
    if not (folder / "summary.json").is_file():
        raise ValueError("Incomplete run: " + str(folder))
    env = json.loads((folder / "environment.json").read_text(encoding="utf-8"))
    if env["vcpu"] != cpus:
        raise ValueError("Unexpected CPU count: " + str(folder))
    with (folder / "trials.csv").open(newline="") as f:
        rows = list(csv.DictReader(f))
    expected = {(group, clients, r) for group in ("baseline", "indexed")
                for clients in (1, 2, 4, 8) for r in range(1, env["repetitions"] + 1)}
    actual = {(row["group"], int(row["clients"]), int(row["repeat"])) for row in rows}
    if len(rows) != len(expected) or actual != expected:
        raise ValueError("Incomplete or duplicate trial rows: " + str(folder))
    data = {}
    for group, clients, _ in sorted(expected):
        key = group, clients
        if key in data:
            continue
        cell = [r for r in rows if r["group"] == group and int(r["clients"]) == clients]
        data[key] = {k: statistics.median(float(r[k]) for r in cell) for k in
                     ("qps", "p95_ms", "mysqld_cpu_pct", "driver_cpu_pct", "guest_cpu_pct")}
    return env, data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results", type=Path, default=Path("results"))
    parser.add_argument("--first2", default="vcpu2-sw7d570j")
    parser.add_argument("--first4", default="vcpu4-_na9yuen")
    parser.add_argument("--new2")
    parser.add_argument("--new4")
    opt = parser.parse_args()
    paths = {2: locate(opt.results, 2, opt.first2, opt.new2),
             4: locate(opt.results, 4, opt.first4, opt.new4)}
    settings = []
    runs = {}
    for n, folders in paths.items():
        for pair, folder in enumerate(folders, start=1):
            env, runs[n, pair] = read_run(folder, n)
            settings.append(tuple(env[k] for k in ("image", "mysql", "storage", "buffer_pool_bytes",
                                                    "script_sha256", "requests", "repetitions")))
    if len(set(settings)) != 1:
        raise ValueError("The four runs do not share the same image, storage and benchmark settings.")
    output = opt.results / "vcpu-four-runs.csv"
    with output.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["pair","group","clients","run2","run4","qps2","qps4","qps_ratio_4_over_2",
                         "p95_ms2","p95_ms4","mysqld_cores2","mysqld_cores4","driver_cores2",
                         "driver_cores4","guest_busy_pct2","guest_busy_pct4"])
        print("group    clients  QPS ratio(4/2): original   rerun")
        for key in sorted(runs[2, 1]):
            ratios = []
            for pair in (1, 2):
                a, b = runs[2, pair][key], runs[4, pair][key]
                ratio = b["qps"] / a["qps"]
                ratios.append(ratio)
                writer.writerow([pair, *key, paths[2][pair-1].name, paths[4][pair-1].name,
                                 a["qps"], b["qps"], ratio, a["p95_ms"], b["p95_ms"],
                                 2*a["mysqld_cpu_pct"]/100, 4*b["mysqld_cpu_pct"]/100,
                                 2*a["driver_cpu_pct"]/100, 4*b["driver_cpu_pct"]/100,
                                 a["guest_cpu_pct"], b["guest_cpu_pct"]])
            print("{:8} {:7d} {:18.2f}x {:7.2f}x".format(*key, *ratios))
    print("Saved", output)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError) as exc:
        raise SystemExit(str(exc))

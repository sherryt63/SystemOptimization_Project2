"""Ubuntu guest benchmark. Run with sudo for socket discovery, or use --compare."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import random
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack


TABLES = {"baseline": "trips_pilot", "indexed": "trips_pilot_indexed"}
COUNTS = {132: [1333, 1125, 1076, 965], 161: [973, 1121, 1099, 1176],
          237: [854, 1023, 1107, 1204], 236: [797, 1015, 984, 1120]}
CASES = [(zone, start, count) for zone, counts in COUNTS.items()
         for start, count in zip((1, 8, 15, 22), counts)]
CLIENTS = (1, 2, 4, 8)
REQUESTS, REPEATS = 2048, 3
COMPOSE = ["docker", "compose", "-f", "compose.disk.yaml"]


def output(cmd):
    return subprocess.check_output(cmd, text=True).strip()


def scalar(conn, sql):
    with conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchone()[0]


def queries(table):
    return [f"SELECT COUNT(*) FROM {table} WHERE pu_location_id={zone} "
            f"AND pickup_at >= '2024-01-{day:02}' AND pickup_at < '2024-01-{day+7:02}'"
            for zone, day, _ in CASES]


def counters(pid):
    ticks = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    busy = sum(ticks[i] for i in (0, 1, 2, 5, 6))
    proc = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return sum(ticks), busy, ticks[4], int(proc[11]) + int(proc[12])


def workload(repetition):
    seq = list(range(len(CASES))) * (REQUESTS // len(CASES))
    random.Random(314159 + repetition).shuffle(seq)
    return seq


def trial(conns, table, seq, pid, cpus):
    texts = queries(table)
    clients = len(conns)
    ready = threading.Barrier(clients + 1, timeout=60)
    start = threading.Event()

    def client(i):
        data = []
        with conns[i].cursor() as cur:
            ready.wait()
            start.wait()
            for pos in range(i, len(seq), clients):
                case = seq[pos]
                t = time.perf_counter_ns()
                cur.execute(texts[case])
                count = cur.fetchone()[0]
                end = time.perf_counter_ns()
                if count != CASES[case][2]:
                    raise ValueError(f"Wrong count for {table}, case {case}: {count}")
                data.append((pos, i, case, count, (end - t) / 1e6))
        return end, data

    with ThreadPoolExecutor(max_workers=clients) as pool:
        futures = [pool.submit(client, i) for i in range(clients)]
        try:
            ready.wait()
            before = counters(pid)
            driver_before = time.process_time()
            tick = time.perf_counter_ns()
        finally:
            start.set()
        samples = [f.result() for f in futures]
        driver_seconds = time.process_time() - driver_before
        after = counters(pid)
    elapsed = (max(end for end, _ in samples) - tick) / 1e9
    rows = [row for _, records in samples for row in records]
    times = sorted(row[-1] for row in rows)
    total, busy, wait, mysql_ticks = [a - b for a, b in zip(after, before)]
    return rows, dict(qps=len(rows) / elapsed, p50_ms=statistics.median(times),
                      p95_ms=times[math.ceil(.95 * len(times)) - 1],
                      guest_cpu_pct=100 * busy / total, guest_iowait_pct=100 * wait / total,
                      mysqld_cpu_pct=100 * mysql_ticks / os.sysconf("SC_CLK_TCK") / elapsed / cpus,
                      driver_cpu_pct=100 * driver_seconds / elapsed / cpus)


def setup(cpus, stack):
    import pymysql
    if os.geteuid() or "SUDO_UID" not in os.environ:
        sys.exit("Run with sudo python3 -B ... from your normal Ubuntu account.")
    if os.cpu_count() != cpus or len(os.sched_getaffinity(0)) != cpus:
        sys.exit(f"Expected {cpus} online/available vCPUs. Check nproc and VMware settings.")
    subprocess.run(COMPOSE + ["up", "-d", "--wait", "--wait-timeout", "180"], check=True)
    info = json.loads(output(["docker", "inspect", output(COMPOSE + ["ps", "-q", "db"])]))[0]
    pid = info["State"]["Pid"]
    limits = info["HostConfig"]
    if (Path(f"/proc/{pid}/comm").read_text().strip() != "mysqld" or
            len(os.sched_getaffinity(pid)) != cpus or limits["NanoCpus"] or limits["CpuQuota"] > 0):
        sys.exit("Check mysqld PID, CPU affinity and Docker CPU limits.")
    source = next(m["Source"] for m in info["Mounts"] if m["Destination"] == "/var/lib/mysql")
    fs = output(["findmnt", "-T", source, "-n", "-o", "FSTYPE,SOURCE"])
    if fs.split()[0] != "ext4":
        sys.exit("Expected the ext4 disk instance.")
    sock = output(COMPOSE + ["exec", "-T", "db", "sh", "-c",
                  'MYSQL_PWD="$(cat /run/secrets/mysql_root_password)" mysql -uroot -BN -e "SELECT @@socket"'])
    path = f"/proc/{pid}/root/{sock.lstrip('/')}"
    conns = []
    for _ in range(max(CLIENTS)):
        conn = pymysql.connect(unix_socket=path, user="root", database="taxi",
                               password=Path("mysql-root-password").read_text().strip(),
                               autocommit=True, read_timeout=60, write_timeout=60)
        stack.callback(conn.close)
        conns.append(conn)
    os.setgroups([])
    os.setgid(int(os.environ["SUDO_GID"]))
    os.setuid(int(os.environ["SUDO_UID"]))
    return conns, pid, info["Image"], fs


def run(cpus):
    with ExitStack() as stack:
        conns, pid, image, fs = setup(cpus, stack)
        conn = conns[0]
        env = dict(vcpu=cpus, image=image, storage=fs, lscpu=output(["lscpu"]),
                   script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                   mysql=scalar(conn, "SELECT VERSION()"),
                   buffer_pool_bytes=scalar(conn, "SELECT @@innodb_buffer_pool_size"),
                   requests=REQUESTS, repetitions=REPEATS)
        plans = []
        for group, table in TABLES.items():
            if scalar(conn, f"SELECT COUNT(*) FROM {table}") != 98821:
                sys.exit(f"Expected 98,821 rows in {table}")
            plan = scalar(conn, "EXPLAIN FORMAT=TREE " + queries(table)[2])
            if (group == "indexed" and "idx_zone_pickup" not in plan) or (group == "baseline" and "table scan" not in plan.lower()):
                sys.exit(f"Unexpected {group} access plan: {plan}")
            plans.append(group + "\n" + plan)
            for j, sql in enumerate(queries(table)):
                if scalar(conn, sql) != CASES[j][2]:
                    sys.exit(f"Preflight count mismatch: {table}, case {j}")
        Path("results").mkdir(exist_ok=True)
        dest = Path(tempfile.mkdtemp(prefix=f"vcpu{cpus}-", dir="results"))
        print(f"Saving to {dest}", flush=True)
        (dest / "environment.json").write_text(json.dumps(env, indent=2))
        (dest / "plans.txt").write_text("\n".join(plans) + "\n")
        records = []
        with (dest / "queries.csv").open("w", newline="") as raw, (dest / "trials.csv").open("w", newline="") as trials:
            wr = csv.writer(raw)
            wr.writerow(["repeat","group","clients","position","client","case","trips","ms"])
            writer = None
            for repeat in range(1, REPEATS + 1):
                seq = workload(repeat)
                grid = [(g, c) for g in TABLES for c in CLIENTS]
                random.Random(718 + repeat).shuffle(grid)
                for group, clients in grid:
                    sqls = queries(TABLES[group])
                    for j, sql in enumerate(sqls):
                        scalar(conns[j % clients], sql)
                    rows, stats = trial(conns[:clients], TABLES[group], seq, pid, cpus)
                    for row in rows:
                        wr.writerow([repeat, group, clients, *row])
                    raw.flush()
                    record = dict(repeat=repeat, group=group, clients=clients, **stats)
                    if writer is None:
                        writer = csv.DictWriter(trials, fieldnames=record)
                        writer.writeheader()
                    writer.writerow(record)
                    trials.flush()
                    records.append(record)
                    print(f"{repeat}/{REPEATS} {group:8} clients={clients} QPS={stats['qps']:.1f} "
                          f"P95={stats['p95_ms']:.2f} ms mysqld={stats['mysqld_cpu_pct']:.1f}%", flush=True)
        summary = []
        for group in TABLES:
            for clients in CLIENTS:
                cell = [r for r in records if (r["group"],r["clients"]) == (group,clients)]
                summary.append(dict(group=group, clients=clients, **{
                    k:statistics.median(r[k] for r in cell) for k in stats}))
        (dest / "summary.json").write_text(json.dumps(summary, indent=2))
        print(f"Completed {dest}")


def compare():
    sets = []
    for n in (2, 4):
        paths = list(Path("results").glob(f"vcpu{n}-*/summary.json"))
        if not paths:
            sys.exit(f"No complete {n}-vCPU run")
        path = max(paths, key=lambda p:p.stat().st_mtime_ns)
        sets.append((path.parent, json.loads(path.read_text())))
    envs = [json.loads((folder/"environment.json").read_text()) for folder,_ in sets]
    for k in ("image","storage","mysql","buffer_pool_bytes","script_sha256","requests","repetitions"):
        if envs[0][k] != envs[1][k]:
            sys.exit("Incompatible runs: " + k)
    lines = [f"2 vCPU: {sets[0][0]}    4 vCPU: {sets[1][0]}",
             "group    clients  QPS_2  QPS_4  QPS_4/2  P95_2_ms  P95_4_ms  mysqld_2%  mysqld_4%"]
    for a,b in zip(sets[0][1],sets[1][1]):
        lines.append(f"{a['group']:8} {a['clients']:3} {a['qps']:8.1f} {b['qps']:8.1f} "
                     f"{b['qps']/a['qps']:7.2f}x {a['p95_ms']:9.3f} {b['p95_ms']:9.3f} "
                     f"{a['mysqld_cpu_pct']:9.1f} {b['mysqld_cpu_pct']:9.1f}")
    report="\n".join(lines) + "\n"
    (sets[1][0]/"comparison.txt").write_text(report)
    print(report)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--vcpu", type=int, choices=[2,4])
    mode.add_argument("--compare", action="store_true")
    args = parser.parse_args()
    if args.compare:
        compare()
    else:
        run(args.vcpu)

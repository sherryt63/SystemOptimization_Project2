"""Run from ~/taxi-mysql-bench with Python 3 after run_disk_pilot.sh."""
import csv
import math
import statistics
import subprocess
import tempfile
from pathlib import Path


COMPOSE = ["sudo", "docker", "compose", "-f", "compose.disk.yaml"]
TABLES = {"baseline": "trips_pilot", "indexed": "trips_pilot_indexed"}
PREDICATE = ("pu_location_id = 132 AND pickup_at >= '2024-01-15' "
             "AND pickup_at < '2024-01-22'")
WARMUPS, ROUNDS = 5, 100


def mysql(sql):
    command = COMPOSE + [
        "exec", "-T", "db", "sh", "-c",
        'export MYSQL_PWD="$(cat /run/secrets/mysql_root_password)"; '
        'exec mysql --batch --raw --skip-column-names -u root -D taxi',
    ]
    return subprocess.run(command, input=sql, text=True, stdout=subprocess.PIPE,
                          check=True).stdout.strip()


def prepare():
    if mysql("SELECT COUNT(*) FROM trips_pilot") != "98821":
        raise SystemExit("Expected 98,821 rows in trips_pilot. Run the disk pilot first.")
    if mysql("SELECT COUNT(*) FROM information_schema.statistics WHERE "
             "table_schema='taxi' AND table_name='trips_pilot' AND index_name <> 'PRIMARY'") != "0":
        raise SystemExit("The baseline table already has a secondary index.")
    mysql("""CREATE TABLE IF NOT EXISTS trips_pilot_indexed (
        source_row INT UNSIGNED PRIMARY KEY,
        pickup_at DATETIME NOT NULL,
        pu_location_id SMALLINT UNSIGNED NOT NULL,
        INDEX idx_zone_pickup (pu_location_id, pickup_at)
    ) ENGINE=InnoDB""")
    if mysql("SELECT COUNT(*) FROM trips_pilot_indexed") == "0":
        mysql("INSERT INTO trips_pilot_indexed (source_row,pickup_at,pu_location_id) "
              "SELECT source_row,pickup_at,pu_location_id FROM trips_pilot ORDER BY source_row")
    if mysql("SELECT COUNT(*) FROM trips_pilot_indexed") != "98821" or mysql(
            "SELECT COUNT(*) FROM trips_pilot b LEFT JOIN trips_pilot_indexed i "
            "ON i.source_row=b.source_row AND i.pickup_at=b.pickup_at "
            "AND i.pu_location_id=b.pu_location_id WHERE i.source_row IS NULL") != "0":
        raise SystemExit("Indexed table differs from the baseline; inspect trips_pilot_indexed.")
    mysql("ANALYZE TABLE trips_pilot, trips_pilot_indexed")


def measure():
    sql, order = [], []
    for pair in range(WARMUPS + ROUNDS):
        groups = ("baseline", "indexed") if pair % 2 == 0 else ("indexed", "baseline")
        for group in groups:
            table = TABLES[group]
            sql.append(f"SELECT COUNT(*) FROM {table} WHERE {PREDICATE};")
            # Read the preceding query's server-side timer in this same connection.
            sql.append("SELECT TIMER_WAIT, ROWS_EXAMINED FROM "
                       "performance_schema.events_statements_history "
                       "WHERE THREAD_ID=PS_CURRENT_THREAD_ID() AND "
                       f"SQL_TEXT LIKE 'SELECT COUNT(*) FROM {table} WHERE %' "
                       "ORDER BY EVENT_ID DESC LIMIT 1;")
            order.append((pair, group))
    lines = mysql("\n".join(sql)).splitlines()
    if len(lines) != len(order) * 2:
        raise SystemExit("Missing statement timings. Check events_statements_history in Performance Schema.")
    rows = []
    for i, (pair, group) in enumerate(order):
        count = int(lines[2 * i])
        if count != 1076:
            raise SystemExit(f"{group}: expected 1076, got {count}")
        ps, examined = map(int, lines[2 * i + 1].split("\t"))
        if ps <= 0:
            raise SystemExit("Missing statement timer.")
        if pair >= WARMUPS:
            rows.append((pair - WARMUPS + 1, group, count, examined, ps / 1_000_000_000))
    return rows


def buffer_reads():
    return int(mysql("SHOW GLOBAL STATUS LIKE 'Innodb_buffer_pool_reads'").split("\t")[1])


def benchmark(result):
    plans = []
    for group, table in TABLES.items():
        query = f"SELECT COUNT(*) FROM {table} WHERE {PREDICATE}"
        plans.extend([group, query, mysql("EXPLAIN ANALYZE " + query), ""])
    (result / "plans.txt").write_text("\n".join(plans) + "\n")
    reads_before = buffer_reads()
    rows = measure()
    reads_after = buffer_reads()
    with (result / "timings.csv").open("w", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["pair", "group", "matching_trips", "rows_examined", "server_ms"])
        writer.writerows(rows)
    summary, medians = [], {}
    for group in TABLES:
        times = sorted(row[-1] for row in rows if row[1] == group)
        medians[group] = statistics.median(times)
        p95 = times[math.ceil(.95 * len(times)) - 1]
        summary.append(f"{group}: n={len(times)}  P50={medians[group]:.3f} ms  P95={p95:.3f} ms")
    summary.append(f"P50 speedup = {medians['baseline'] / medians['indexed']:.2f}x")
    summary.append(f"Innodb_buffer_pool_reads (warmups + timed rounds): "
                   f"{reads_before} -> {reads_after} (delta={reads_after - reads_before})")
    (result / "summary.txt").write_text("\n".join(summary) + "\n")
    print("\n".join(plans + summary + [f"Saved {result}"]))
    return medians


def main():
    subprocess.run(["sudo", "-v"], check=True)
    prepare()
    Path("results").mkdir(exist_ok=True)
    benchmark(Path(tempfile.mkdtemp(prefix="disk-index-", dir="results")))


if __name__ == "__main__":
    main()

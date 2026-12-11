"""Usage: python make_sample.py yellow_tripdata_2024-01.parquet (pyarrow==20.0.0)."""
import gzip
import hashlib
import sys
from datetime import datetime
from pathlib import Path

import pyarrow.parquet as pq

# https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_2024-01.parquet
source = Path(sys.argv[1])
if hashlib.sha256(source.read_bytes()).hexdigest() != "c4d59da7bbc8abaeeeb1727947ee93d9891a71acb42854bd80db1571b2030510":
    sys.exit("Unexpected source file SHA256")

destination = Path(__file__).resolve().parent / "pilot.sql.gz"
start = datetime(2024, 1, 1)
end = datetime(2024, 2, 1)
query_start = datetime(2024, 1, 15)
query_end = datetime(2024, 1, 22)
scanned = rows = matches = 0
with destination.open("wb") as out, gzip.GzipFile(filename="", fileobj=out, mode="wb", mtime=0) as sql:
    sql.write(b"START TRANSACTION;\n")
    columns = ["tpep_pickup_datetime", "PULocationID"]
    for batch in pq.ParquetFile(source).iter_batches(batch_size=30000, columns=columns):
        values = []
        for pos in range((-scanned) % 30, batch.num_rows, 30):
            when = batch.column(0)[pos].as_py()
            zone = batch.column(1)[pos].as_py()
            if when is None or zone is None or not start <= when < end:
                continue
            values.append(f"({scanned + pos + 1},'{when:%Y-%m-%d %H:%M:%S}',{int(zone)})")
            rows += 1
            matches += int(zone == 132 and query_start <= when < query_end)
        if values:
            sql.write(("INSERT INTO trips_pilot (source_row,pickup_at,pu_location_id) VALUES " +
                       ",".join(values) + ";\n").encode("ascii"))
        scanned += batch.num_rows
    sql.write(b"COMMIT;\n")
print(f"source_rows={scanned} pilot_rows={rows} query_matches={matches}")

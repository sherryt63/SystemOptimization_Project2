#!/usr/bin/env bash
set -euo pipefail

package_dir="$(cd "$(dirname "$0")" && pwd)"
cd "$package_dir/.."
compose=(sudo docker compose -f compose.disk.yaml)
db() {
  "${compose[@]}" exec -T db sh -c 'export MYSQL_PWD="$(cat /run/secrets/mysql_root_password)"; exec mysql --batch --raw --skip-column-names -u root -D taxi "$@"' sh "$@"
}

expected_sql=893e224e0e9614b0a3825025ba1e24187a0e896e41e7cb736db6a8bab48872f4
actual_sql=$(gzip -dc "$package_dir/pilot.sql.gz" | sha256sum)
[[ ${actual_sql%% *} == "$expected_sql" ]] || { echo "Sample checksum mismatch" >&2; exit 1; }
"${compose[@]}" up -d --wait --wait-timeout 180
db -e 'CREATE TABLE IF NOT EXISTS trips_pilot (
  source_row INT UNSIGNED PRIMARY KEY,
  pickup_at DATETIME NOT NULL,
  pu_location_id SMALLINT UNSIGNED NOT NULL
) ENGINE=InnoDB'
rows=$(db -e 'SELECT COUNT(*) FROM trips_pilot')
if [[ $rows == 0 ]]; then
  gzip -dc "$package_dir/pilot.sql.gz" | db
fi
rows=$(db -e 'SELECT COUNT(*) FROM trips_pilot')
[[ $rows == 98821 ]] || { echo "Unexpected trips_pilot row count: $rows" >&2; exit 1; }
secondary=$(db -e "SELECT COUNT(*) FROM information_schema.statistics WHERE table_schema='taxi' AND table_name='trips_pilot' AND index_name <> 'PRIMARY'")
[[ $secondary == 0 ]] || { echo "trips_pilot already has a secondary index; use a separate table for the indexed run." >&2; exit 1; }

query="SELECT COUNT(*) FROM trips_pilot WHERE pu_location_id = 132 AND pickup_at >= '2024-01-15' AND pickup_at < '2024-01-22'"
matches=$(db -e "$query")
[[ $matches == 1076 ]] || { echo "Unexpected query result: $matches" >&2; exit 1; }
mkdir -p results
result=$(mktemp -d results/disk-pilot-XXXXXXXX)
{
  echo "mysql_version=$(db -e 'SELECT VERSION()')"
  echo "image_id=$(sudo docker inspect --format '{{.Image}}' "$("${compose[@]}" ps -q db)")"
  echo "sample_rows=$rows"
  echo "matching_trips=$matches"
  echo "$query"
  db -e "EXPLAIN ANALYZE $query"
} | tee "$result/baseline.txt"
echo "Saved $result/baseline.txt"

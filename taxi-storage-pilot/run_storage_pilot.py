"""Run from the project root, using the previously imported disk pilot."""
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

import run_disk_index as bench


def output(command):
    return subprocess.check_output(command, text=True).strip()


def main():
    subprocess.run(["sudo", "-v"], check=True)
    sample = gzip.decompress(Path("taxi-pilot/pilot.sql.gz").read_bytes())
    if hashlib.sha256(sample).hexdigest() != "893e224e0e9614b0a3825025ba1e24187a0e896e41e7cb736db6a8bab48872f4":
        raise SystemExit("Sample checksum mismatch.")
    Path("results").mkdir(exist_ok=True)
    result = Path(tempfile.mkdtemp(prefix="storage-", dir="results"))
    override = result / "compose.ram.yaml"
    override.write_text("""services:
  db:
    volumes: !override
      - type: tmpfs
        target: /var/lib/mysql
        tmpfs:
          size: 1610612736
""")
    disk = bench.COMPOSE.copy()
    ram = disk + ["-p", "taxi-" + result.name, "-f", str(override)]
    subprocess.run(disk + ["up", "-d", "--wait", "--wait-timeout", "180"], check=True)
    ddl = bench.mysql("SHOW CREATE TABLE trips_pilot").split("\t", 1)[1]
    try:
        subprocess.run(ram + ["up", "-d", "--wait", "--wait-timeout", "180"], check=True)
        configs = {}
        for label, command in [("disk", disk), ("tmpfs", ram)]:
            bench.COMPOSE = command
            container = output(command + ["ps", "-q", "db"])
            info = json.loads(output(["sudo", "docker", "inspect", container]))[0]
            fs = output(command + ["exec", "-T", "db", "stat", "-f", "-c", "%T", "/var/lib/mysql"])
            configs[label] = {
                "image": info["Image"], "filesystem": fs,
                "version_and_pool_bytes": bench.mysql("SELECT VERSION(), @@innodb_buffer_pool_size"),
                "datadir_mount": [m for m in info["Mounts"] if m["Destination"] == "/var/lib/mysql"],
            }
        (result / "environment.json").write_text(json.dumps(configs, indent=2))
        if (configs["disk"]["filesystem"] == "tmpfs" or configs["tmpfs"]["filesystem"] != "tmpfs"
                or any(configs["disk"][k] != configs["tmpfs"][k] for k in ("image", "version_and_pool_bytes"))):
            raise SystemExit("Storage or MySQL configuration mismatch; see environment.json.")
        bench.mysql(ddl)
        bench.mysql(sample.decode("ascii"))
        # Prepare both copies before taking any measurements.
        for command in (disk, ram):
            bench.COMPOSE = command
            bench.prepare()
        medians = {}
        for label, command in [("disk", disk), ("tmpfs", ram)]:
            bench.COMPOSE = command
            folder = result / label
            folder.mkdir()
            medians[label] = bench.benchmark(folder)
        comparison = []
        for group in bench.TABLES:
            ratio = medians["disk"][group] / medians["tmpfs"][group]
            comparison.append(f"{group}: disk P50 / tmpfs P50 = {ratio:.3f}x")
        (result / "comparison.txt").write_text("\n".join(comparison) + "\n")
        print("\n".join(comparison + [f"Saved {result}"]))
    finally:
        bench.COMPOSE = disk
        subprocess.run(ram + ["down"], check=True)


if __name__ == "__main__":
    main()

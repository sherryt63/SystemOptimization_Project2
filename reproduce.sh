#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
case "${1:-}" in
  setup)
    mkdir -p var/mysql-disk results
    (umask 077; test -s mysql-root-password || openssl rand -hex 24 >mysql-root-password)
    echo 'bdda3f4a96aa9f8bd35cbe48cfaa47a4e909d3962f3b4b1f8ebacc80543d1ae4  mysql-8.4-linux-amd64.tar' | sha256sum -c -
    sudo docker load -i mysql-8.4-linux-amd64.tar
    bash taxi-pilot/run_disk_pilot.sh
    python3 run_disk_index.py
    ;;
  storage) python3 taxi-storage-pilot/run_storage_pilot.py ;;
  cpu2|cpu4) sudo python3 -B taxi-vcpu/vcpu_bench.py --vcpu "${1#cpu}" ;;
  compare)
    mapfile -t two < <(ls -trd results/vcpu2-*/summary.json)
    mapfile -t four < <(ls -trd results/vcpu4-*/summary.json)
    if [[ ${#two[@]} != 2 || ${#four[@]} != 2 ]]; then
      echo 'Expected two completed runs of each CPU count. For more runs, select their names with review_vcpu.py.' >&2
      exit 1
    fi
    python3 review_vcpu.py --first2 "$(basename "$(dirname "${two[0]}")")" --new2 "$(basename "$(dirname "${two[1]}")")" --first4 "$(basename "$(dirname "${four[0]}")")" --new4 "$(basename "$(dirname "${four[1]}")")"
    ;;
  *) echo 'Usage: bash reproduce.sh {setup|storage|cpu2|cpu4|compare}' >&2; exit 2 ;;
esac

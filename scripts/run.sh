#!/usr/bin/env sh
set -eu

project_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$project_root"

praxis_command="$project_root/.venv/bin/praxis"
sync_stamp="$project_root/.venv/.praxis-sync-stamp"

if [ ! -x "$praxis_command" ] || [ ! -f "$sync_stamp" ] \
    || [ "$project_root/pyproject.toml" -nt "$sync_stamp" ] \
    || [ "$project_root/uv.lock" -nt "$sync_stamp" ]; then
    python3 "$project_root/setup.py"
fi

if [ ! -x "$praxis_command" ]; then
    printf '%s\n' "Praxisの実行環境を準備できませんでした: $praxis_command" >&2
    exit 1
fi

exec "$praxis_command" "$@"

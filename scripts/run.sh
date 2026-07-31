#!/usr/bin/env sh
set -eu

project_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$project_root"

if command -v uv >/dev/null 2>&1; then
    uv_command=uv
elif [ -x "$project_root/.praxis-bootstrap/bin/uv" ]; then
    uv_command="$project_root/.praxis-bootstrap/bin/uv"
else
    python3 "$project_root/setup.py"
    uv_command="$project_root/.praxis-bootstrap/bin/uv"
fi

exec "$uv_command" run --no-dev praxis "$@"

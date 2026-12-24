FROM ghcr.io/astral-sh/uv:0.13.6@sha256:af22a52f5eafef3d78e551599d405c02df61919d18028f0cea8eda93bc9986d0 AS uv
FROM ghcr.io/vectorize-io/hindsight:1.3.2@sha256:ca6b4698ea4ce9f1df45cd539fa3f558939ac4a6e6917af0f4c5c0603ec94272

# Rebuild the editable distribution from its own source. Preserve all entrypoints
# and use the fork's import compatibility package for existing Python callers.
RUN --mount=from=uv,source=/uv,target=/uv,ro \
    --mount=type=bind,source=build.lock,target=/build.lock,ro \
    --mount=type=bind,source=requirements.txt,target=/requirements.txt,ro \
    --mount=type=tmpfs,target=/tmp <<'SH'
set -eu
export UV_PYTHON_DOWNLOADS=never UV_NO_CACHE=1 UV_NO_CONFIG=1
py=/app/api/.venv/bin/python
/uv pip install --python "$py" --only-binary :all: --require-hashes --target /tmp/tools -r /build.lock
/uv pip uninstall --python "$py" orjson
/uv pip install --python "$py" --only-binary :all: --require-hashes --no-deps -r /requirements.txt
"$py" -B - <<'PY'
from pathlib import Path
path = Path('/app/api/pyproject.toml')
text = path.read_text()
old = '"orjson>=3.11.0"'
assert text.count(old) == 1
path.write_text(text.replace(old, '"meteorjson[orjson]==3.13.0"'))
PY
PYTHONPATH=/tmp/tools /uv pip install --python "$py" --no-index --no-deps --reinstall --no-build-isolation -e /app/api
/uv pip check --python "$py"
"$py" -B -c 'import orjson, meteorjson; assert orjson is meteorjson'
SH

USER root
RUN apt-get update && apt-get install -y --only-upgrade --no-install-recommends \
    login.defs=1:4.17.5-0+deb13u1 passwd=1:4.17.5-0+deb13u1 \
    && apt-get clean && rm -rf /var/lib/apt/lists/*
USER hindsight

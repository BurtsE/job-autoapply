#!/usr/bin/env bash
# Run the pipeline with the secrets from data/secrets.env, if the file exists.
cd "$(dirname "$0")/.." || exit 1
if [ -f data/secrets.env ]; then
  set -a
  . data/secrets.env
  set +a
fi
unset VIRTUAL_ENV
export PYTHONUNBUFFERED=1
exec uv run python -m job_autoapply run "$@"

#!/usr/bin/env bash
set -ex
poetry config virtualenvs.create false

if [[ "$ENV" == "prod" ]]; then
  poetry update
  ./scripts/install-dev.sh --no-root --only main
else
  ./scripts/install-dev.sh --no-root
fi
set +ex

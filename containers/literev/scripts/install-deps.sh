#!/usr/bin/env bash
set -ex
poetry config virtualenvs.create false

if [[ "$ENV" == "prod" ]]; then
  poetry update
  ./scripts/install-prod.sh
else
  ./scripts/install-dev.sh
fi
set +ex

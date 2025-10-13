#!/usr/bin/env bash

ID_FILE="/tmp/celery_random_id.txt"

# Check if the ID file exists and is not empty
if [ -f "$ID_FILE" ] && [ -s "$ID_FILE" ]; then
  RANDOM_ID=$(cat "$ID_FILE")
fi

# If RANDOM_ID is still empty, generate a new ID and save it to the file
if [ -z "$RANDOM_ID" ]; then
  RANDOM_ID=$(python -c "from uuid import uuid4; print(uuid4().hex)")
  echo -n "$RANDOM_ID" > "$ID_FILE"
fi
set -ex

CELERY_HOSTNAME_RANDOM="celery@celery_${RANDOM_ID}"
CELERY_HOSTNAME_REPLICA=${CELERY_HOSTNAME:-${CELERY_HOSTNAME}}

celery \
  --app=config worker \
  --loglevel=${CELERY_LOGLEVEL:-INFO} \
  --pool=threads \
  --concurrency=${CELERY_WORKER_CONCURRENCY} \
  --hostname=${CELERY_HOSTNAME_REPLICA}

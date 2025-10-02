#!/usr/bin/env bash
set -euo pipefail

# --- become root once (works in Makim & CLI) ---
if [ "$(id -u)" -ne 0 ]; then
  # passwordless sudo: OK
  if command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
    exec sudo -n "$0" "$@"
  fi
  # no TTY under Makim -> cannot prompt; tell the user what to do
  echo "This needs root. Run: sudo $0"
  exit 1
fi

# Pick your user-defined network
NET=literev-legal_literev

# Get its linux bridge name (br-<first 12 chars of network id>)
BR=br-$(docker network inspect -f '{{.Id}}' "$NET" | cut -c1-12)

# Get the Redis container IP on that network
REDIS_CONT=literev-legal-literev-redis-1
REDIS_IP=$(docker inspect -f '{{ (index .NetworkSettings.Networks "'"$NET"'").IPAddress }}' "$REDIS_CONT")
echo "$REDIS_IP"

# Insert an ACCEPT rule *above* the DROP to allow only intra-bridge traffic to Redis:6379
iptables -I DOCKER-USER 1 -i "$BR" -o "$BR" -p tcp -d "$REDIS_IP" --dport 6379 -j ACCEPT || true

echo "[II] iptables updated to allow Redis access from the $NET network"

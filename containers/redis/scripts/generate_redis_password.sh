#!/usr/bin/env bash
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if ROOT="$(git -C "$HERE" rev-parse --show-toplevel 2>/dev/null)"; then :; else
  ROOT="$(cd "$HERE/../../.." && pwd)"
fi

RDIR="$ROOT/containers/redis"
CONF="$RDIR/config/redis.conf"
PASS_FILE="$RDIR/config/redis.pass"

umask 077
mkdir -p "$RDIR/config"

# Generate password once if missing
if [ ! -s "$PASS_FILE" ]; then
  openssl rand -base64 36 | tr -d '\n' > "$PASS_FILE"
fi
PASS="$(cat "$PASS_FILE")"

# Write a fresh config atomically (no sed pitfalls)
TMP_CONF="$(mktemp "$RDIR/config/.redis.conf.XXXXXX")"
cat > "$TMP_CONF" <<EOF
protected-mode yes
user default off
user app on >$PASS ~* &* +@all -@dangerous
rename-command FLUSHALL ""
rename-command FLUSHDB  ""
rename-command CONFIG   ""
rename-command MODULE   ""
rename-command SHUTDOWN ""
EOF
mv "$TMP_CONF" "$CONF"

# Permissions so redis (container user) can read them
chmod 0644 "$CONF"
chmod 0644 "$PASS_FILE"

# Keep secret file out of git
grep -qxF 'containers/redis/config/redis.pass' "$ROOT/.gitignore" \
  || echo 'containers/redis/config/redis.pass' >> "$ROOT/.gitignore"

# Minimal status (mask the password)
echo "redis.conf written -> $CONF"
echo "redis.pass written -> $PASS_FILE"
grep -nE '^user[[:space:]]+app[[:space:]]+on' "$CONF" \
  | sed 's/>[^ ]\+/>******/'

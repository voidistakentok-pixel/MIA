#!/usr/bin/env bash
# One-time setup for the Oracle Always Free Ubuntu VM that serves the MIA API.
# Run on the VM as root:  sudo bash oracle_bootstrap.sh mia-api.duckdns.org
# Safe to re-run. It starts the API only when /opt/mia/.env exists.
set -euo pipefail

DOMAIN="${1:?usage: oracle_bootstrap.sh <domain, e.g. mia-api.duckdns.org>}"
REPO="${MIA_REPO:-https://github.com/voidistakentok-pixel/MIA.git}"
APP_DIR=/opt/mia
export DEBIAN_FRONTEND=noninteractive

apt-get update
apt-get install -y ca-certificates curl gnupg git docker.io docker-compose-v2 iptables-persistent debian-keyring debian-archive-keyring apt-transport-https

# Caddy from the official repository (not in default Ubuntu repos).
if ! command -v caddy >/dev/null; then
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
  curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' > /etc/apt/sources.list.d/caddy-stable.list
  apt-get update
  apt-get install -y caddy
fi

# Oracle's Ubuntu images ship iptables rules that reject most inbound ports. Open 80 and 443 for HTTPS.
iptables -C INPUT -p tcp -m multiport --dports 80,443 -j ACCEPT 2>/dev/null || \
  iptables -I INPUT 6 -p tcp -m multiport --dports 80,443 -j ACCEPT
netfilter-persistent save

systemctl enable --now docker

if [ -d "$APP_DIR/.git" ]; then
  git -C "$APP_DIR" pull --ff-only
else
  git clone "$REPO" "$APP_DIR"
fi

cat > /etc/caddy/Caddyfile <<EOF
$DOMAIN {
    reverse_proxy 127.0.0.1:8000
}
EOF
systemctl enable caddy
systemctl restart caddy

if [ -f "$APP_DIR/.env" ]; then
  cd "$APP_DIR"
  docker compose -f docker-compose.oracle.yml up -d --build
  for _ in $(seq 1 60); do
    if curl -fsS http://127.0.0.1:8000/health/ready >/dev/null 2>&1; then
      echo "API ready on 127.0.0.1:8000"
      break
    fi
    sleep 5
  done
  curl -fsS http://127.0.0.1:8000/health/ready && echo
else
  echo "Next: copy your env file to $APP_DIR/.env (see docs/MIGRATION.md step 4), then run this script again."
fi
echo "Caddy will issue the HTTPS certificate for $DOMAIN once its DNS points at this VM."

#!/bin/sh
# Copy the job to astrocrash.net and start its timer. Safe to run again. Never touches the keys already there.
set -e
cd "$(dirname "$0")/.."
tar -cf - scripts/check.py data/sources.toml server/astro-health.service server/astro-health.timer | ssh -o BatchMode=yes "${1:-root@astrocrash.net}" '
set -e
id astro-health >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin astro-health
install -d /opt/astro-health
tar -xf - -C /opt/astro-health --no-same-owner
install -d -o astro-health -g astro-health /var/www/html/astrocrash/astro-health
install -d -m 700 /etc/astro-health
[ -e /etc/astro-health/keys.env ] || install -m 600 /dev/null /etc/astro-health/keys.env
install -m 644 /opt/astro-health/server/astro-health.service /opt/astro-health/server/astro-health.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now astro-health.timer
systemctl start astro-health.service
cat /var/www/html/astrocrash/astro-health/results.json'

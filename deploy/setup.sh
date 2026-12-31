#!/usr/bin/env bash
# Install or update DeskMate on a fresh Linux server (Ubuntu/Debian or Amazon Linux 2023), behind Caddy
# with automatic HTTPS and a login prompt. Run it again at any time to update to the latest code.
#
#   sudo DESKMATE_DOMAIN=deskmate.example.com DESKMATE_PASSWORD='choose-one' bash deploy/setup.sh
#
# Optional: DESKMATE_USER (login name, default "deskmate"), DESKMATE_BRANCH (default "main"),
#           DESKMATE_REPO (default the GitHub repo below).
# Secrets are not handled here: put GEMINI_API_KEY and the AGENT_* settings in /opt/deskmate/.env.
set -euo pipefail

DOMAIN="${DESKMATE_DOMAIN:?set DESKMATE_DOMAIN, e.g. deskmate.example.com}"
LOGIN_USER="${DESKMATE_USER:-deskmate}"
BRANCH="${DESKMATE_BRANCH:-main}"
REPO="${DESKMATE_REPO:-https://github.com/sx1989827/DeskMate.git}"
APP_DIR=/opt/deskmate
APP_USER=deskmate
APP_HOME=/var/lib/deskmate

[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)"; exit 1; }
log() { printf '\n\033[1;33m==> %s\033[0m\n' "$*"; }
ARCH="$(uname -m)"

log "System packages"
if command -v apt-get >/dev/null; then
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -q
  apt-get install -y -q git curl ca-certificates tar
  if ! command -v node >/dev/null || [ "$(node -p 'process.versions.node.split(".")[0]')" -lt 20 ]; then
    curl -fsSL https://deb.nodesource.com/setup_22.x | bash -
    apt-get install -y -q nodejs
  fi
elif command -v dnf >/dev/null; then
  dnf install -y -q git tar ca-certificates
  command -v curl >/dev/null || dnf install -y -q curl-minimal
  if ! command -v node >/dev/null || [ "$(node -p 'process.versions.node.split(".")[0]')" -lt 20 ]; then
    curl -fsSL https://rpm.nodesource.com/setup_22.x | bash -
    dnf install -y -q nodejs
  fi
else
  echo "unsupported distribution (need apt or dnf)"; exit 1
fi

# torch and the MCP server need some headroom; small instances get a swap file.
if [ "$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)" -lt 3500 ] && ! grep -q "^/swapfile" /proc/swaps; then
  log "Adding a 2 GB swap file"
  fallocate -l 2G /swapfile || dd if=/dev/zero of=/swapfile bs=1M count=2048
  chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

log "uv and Caddy"
command -v uv >/dev/null || curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin INSTALLER_NO_MODIFY_PATH=1 sh
if ! command -v caddy >/dev/null; then
  case "$ARCH" in x86_64) CADDY_ARCH=amd64 ;; aarch64) CADDY_ARCH=arm64 ;; *) echo "unsupported arch $ARCH"; exit 1 ;; esac
  curl -fsSL -o /usr/local/bin/caddy "https://caddyserver.com/api/download?os=linux&arch=${CADDY_ARCH}"
  chmod 755 /usr/local/bin/caddy
fi
id caddy >/dev/null 2>&1 || useradd --system --home-dir /var/lib/caddy --create-home --shell /usr/sbin/nologin caddy

log "App user and code"
id "$APP_USER" >/dev/null 2>&1 || useradd --system --home-dir "$APP_HOME" --create-home --shell /usr/sbin/nologin "$APP_USER"
if [ -d "$APP_DIR/.git" ]; then
  sudo -u "$APP_USER" git -C "$APP_DIR" fetch -q origin "$BRANCH"
  sudo -u "$APP_USER" git -C "$APP_DIR" checkout -q "$BRANCH"
  sudo -u "$APP_USER" git -C "$APP_DIR" reset -q --hard "origin/$BRANCH"
else
  mkdir -p "$APP_DIR" && chown "$APP_USER:$APP_USER" "$APP_DIR"
  sudo -u "$APP_USER" git clone -q --branch "$BRANCH" "$REPO" "$APP_DIR"
fi
mkdir -p "$APP_DIR/data" && chown -R "$APP_USER:$APP_USER" "$APP_DIR/data"

log "Python environment (CPU-only torch, no wake-word/microphone packages)"
as_app() { sudo -u "$APP_USER" env HOME="$APP_HOME" UV_PYTHON_INSTALL_DIR="$APP_HOME/python" "$@"; }
as_app bash -c "cd '$APP_DIR' && uv venv -q --allow-existing --python 3.13 .venv"
TORCH_INDEX=()
[ "$ARCH" = x86_64 ] && TORCH_INDEX=(--index-url https://download.pytorch.org/whl/cpu)
as_app bash -c "cd '$APP_DIR' && uv pip install -q --python .venv ${TORCH_INDEX[*]:-} 'torch>=2.15.0'"
# Everything else from pyproject.toml except the local wake-word engine (it needs PyAudio/PortAudio,
# which a server has no use for).
as_app bash -c "cd '$APP_DIR' && .venv/bin/python - <<'PY' > '$APP_HOME/requirements.txt'
import tomllib
deps = tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']
print('\n'.join(d for d in deps if not d.lower().startswith(('efficientword-net', 'torch'))))
PY
uv pip install -q --python .venv -r '$APP_HOME/requirements.txt'"

log "Web page"
as_app bash -c "cd '$APP_DIR/web' && npm ci --no-audit --no-fund --loglevel=error && npm run build --silent"

if [ ! -f "$APP_DIR/.env" ]; then
  install -m 600 -o "$APP_USER" -g "$APP_USER" "$APP_DIR/deploy/env.example" "$APP_DIR/.env"
  ENV_CREATED=1
fi

log "Services"
install -m 644 "$APP_DIR/deploy/deskmate.service" /etc/systemd/system/deskmate.service
# Caddy may already serve other sites on this machine: never overwrite its main config. DeskMate gets its
# own site file, imported from the main Caddyfile, and Caddy is reloaded rather than restarted.
if ! systemctl cat caddy >/dev/null 2>&1; then
  install -m 644 "$APP_DIR/deploy/caddy.service" /etc/systemd/system/caddy.service
fi
mkdir -p /etc/caddy
SITE=/etc/caddy/deskmate.caddy
if [ -n "${DESKMATE_PASSWORD:-}" ]; then
  HASH="$(caddy hash-password --plaintext "$DESKMATE_PASSWORD")"
  sed -e "s|__DOMAIN__|$DOMAIN|g" -e "s|__USER__|$LOGIN_USER|g" -e "s|__HASH__|$HASH|g" \
    "$APP_DIR/deploy/Caddyfile" > "$SITE"
elif [ ! -f "$SITE" ]; then
  echo "DESKMATE_PASSWORD is required the first time (it protects the site with a login)"; exit 1
fi
chmod 640 "$SITE" && chown root:caddy "$SITE"
MAIN=/etc/caddy/Caddyfile
BACKUP=""
if [ ! -f "$MAIN" ]; then
  echo "import $SITE" > "$MAIN"
elif ! grep -qxF "import $SITE" "$MAIN"; then
  BACKUP="$MAIN.bak.$(date +%Y%m%d%H%M%S)"
  cp -p "$MAIN" "$BACKUP"
  printf '\nimport %s\n' "$SITE" >> "$MAIN"
fi
if ! HOME=/root caddy validate --config "$MAIN" --adapter caddyfile >/dev/null 2>/tmp/caddy-validate.log; then
  cat /tmp/caddy-validate.log
  [ -n "$BACKUP" ] && cp -p "$BACKUP" "$MAIN" && echo "Caddy config was invalid; $MAIN restored, other sites untouched"
  exit 1
fi
systemctl daemon-reload
systemctl enable -q caddy deskmate
if systemctl is-active -q caddy; then systemctl reload caddy; else systemctl start caddy; fi
if [ -n "${ENV_CREATED:-}" ]; then
  log "Fill in $APP_DIR/.env (GEMINI_API_KEY, AGENT_*), then: sudo systemctl restart deskmate"
else
  systemctl restart deskmate
  log "Done. https://$DOMAIN  (logs: journalctl -u deskmate -f)"
fi

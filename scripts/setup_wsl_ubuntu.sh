#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if ! sudo -n true 2>/dev/null; then
  if [[ -t 0 ]]; then
    echo "Sudo privileges are required. Prompting for password..."
    sudo -v
  else
    echo "ERROR: sudo password is required but this shell is non-interactive."
    echo "Run this script in an interactive WSL terminal, then enter your sudo password."
    exit 1
  fi
fi

export DEBIAN_FRONTEND=noninteractive
sudo apt-get update
sudo apt-get install -y python3 python3-pip python3-venv php-cli php-dev php-pear composer git build-essential

# VLD extension
if ! php -m | grep -qi '^vld$'; then
  yes '' | sudo pecl install channel://pecl.php.net/vld-0.19.1 || true
  VLD_SO="$(find /usr/lib -name vld.so | head -n 1 || true)"
  if [[ -n "${VLD_SO}" ]]; then
    PHP_VER="$(php -r 'echo PHP_MAJOR_VERSION.".".PHP_MINOR_VERSION;')"
    echo "extension=${VLD_SO}" | sudo tee "/etc/php/${PHP_VER}/cli/conf.d/99-vld.ini" >/dev/null || true
  fi
fi

if [[ ! -d .venv ]]; then
  python3 -m venv .venv
fi
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

if [[ ! -f composer.json ]]; then
  composer init --name malwareadvance/edrn-prep --no-interaction
fi
composer require nikic/php-parser --no-interaction

echo "WSL setup complete"

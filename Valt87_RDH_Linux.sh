#!/usr/bin/env bash
# Start Valt87 (Remote Dash Hub) on Linux.
# First run: makes a private Python environment (venv folder) next to this script and installs what the hub needs.
# Every run after that: starts the hub straight away.
# Usage:  bash Valt87_RDH_Linux.sh
set -u
cd "$(dirname "$(readlink -f "$0")")" || exit 1

if ! command -v python3 >/dev/null 2>&1; then
    echo "Python 3 is not installed. Run:  sudo apt install python3 python3-venv"
    exit 1
fi
if [ ! -f requirements.txt ] || [ ! -f Valt87_RDH_Linux.py ]; then
    echo "Keep this script in the same folder as Valt87_RDH_Linux.py and requirements.txt"
    exit 1
fi

if [ ! -x venv/bin/python ]; then
    echo "First start: setting up the Python environment (one time only)..."
    if ! python3 -m venv venv; then
        rm -rf venv
        echo
        echo "Could not create the environment. Run:  sudo apt install python3-venv"
        echo "then start this script again."
        exit 1
    fi
    if ! venv/bin/python -m pip install --upgrade pip -q || ! venv/bin/python -m pip install -r requirements.txt; then
        rm -rf venv
        echo
        echo "Installing the Python packages failed (check your internet connection), then start this script again."
        exit 1
    fi
    # optional extras: Lua Steam scanner, NVIDIA readings. The hub works without them.
    venv/bin/python -m pip install -q lupa || echo "(lupa not installed - Game Locker uses its Python scanner instead)"
    if command -v nvidia-smi >/dev/null 2>&1; then
        venv/bin/python -m pip install -q nvidia-ml-py || true
    fi
    echo "Setup done."
fi

IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo "Valt87 is starting. Open  http://localhost:${PORT:-5010}  on this PC"
[ -n "$IP" ] && echo "or  http://$IP:${PORT:-5010}  on your phone (same Wi-Fi)."
exec venv/bin/python Valt87_RDH_Linux.py

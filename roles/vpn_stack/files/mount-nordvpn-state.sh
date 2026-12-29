#!/bin/bash
set -euo pipefail
umask 077
instance=$1
state=$2
target=/var/lib/nordvpn
guest() { incus exec "$instance" -nT -- "$@"; }
attach() {
    incus config device add "$instance" nordvpn_state disk "source=$state" "path=$target" shift=true
}

test ! -L "$state"
guest_state=$(guest bash -ec '
    test ! -L "$1"
    if mountpoint -q "$1"; then
        echo "Unexpected NordVPN mount" >&2
        exit 1
    elif test -s "$1/data/settings.dat"; then
        echo populated
    elif test -d "$1" && test -n "$(find "$1" -mindepth 1 -print -quit)"; then
        echo "Incomplete guest NordVPN state" >&2
        exit 1
    else
        echo empty
    fi' -- "$target")

mkdir -p "$state"
if [[ -n "$(find "$state" -mindepth 1 -print -quit)" ]]; then
    if [[ "$guest_state" != empty || ! -s "$state/data/settings.dat" ]]; then
        echo 'Conflicting or incomplete NordVPN state' >&2
        exit 1
    fi
fi
if [[ "$guest_state" == empty ]]; then
    # Both new installations and rebuilds mount state before installing NordVPN.
    attach
    exit 0
fi

# Never extract files from an unprivileged guest as root on the host.
mkdir -p /var/backups
backup=$(mktemp /var/backups/"$instance"-nordvpn.XXXXXXXX.tar)
attached=false
rollback() {
    if "$attached"; then
        incus config device remove "$instance" nordvpn_state
    fi
    guest systemctl start nordvpnd.socket nordvpnd.service
}
# The role starts the applications again only after checking the VPN guard.
for unit in vpn-qbittorrent vpn-squid; do
    if guest systemctl is-active -q "$unit"; then
        guest systemctl stop "$unit"
    fi
done
trap rollback ERR
guest systemctl stop nordvpnd.socket nordvpnd.service
guest tar -C "$target" -cf - . >"$backup"
attach
attached=true
guest mountpoint -q "$target"
incus exec "$instance" -T -- tar --numeric-owner -C "$target" -xpf - <"$backup"
incus exec "$instance" -T -- tar -C "$target" --compare -f - <"$backup"
guest test -s "$target/data/settings.dat"
trap - ERR
guest systemctl start nordvpnd.socket nordvpnd.service
echo "NordVPN state backup: $backup"

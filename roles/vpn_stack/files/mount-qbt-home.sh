#!/bin/bash
set -euo pipefail
umask 077
instance=$1
home=$2
owner=$3
guest_home=/var/lib/qbittorrent
config=.config/qBittorrent/qBittorrent.conf
guest() { incus exec "$instance" -nT -- "$@"; }

test ! -L "$home"
guest_state=$(guest bash -ec '
    test ! -L "$1"
    if mountpoint -q "$1"; then
        echo "Unexpected mount at the qBittorrent home" >&2
        exit 1
    elif test -s "$1/$2"; then
        echo populated
    elif test -d "$1" && test -n "$(find "$1" -mindepth 1 -print -quit)"; then
        echo "Incomplete qBittorrent profile in guest" >&2
        exit 1
    else
        echo empty
    fi' -- "$guest_home" "$config")
if [[ -d "$home" && -n "$(find "$home" -mindepth 1 -print -quit)" ]]; then
    # A rebuilt guest can reuse a populated host directory, but never
    # cover up a second profile or silently initialize a partial restore.
    if [[ "$guest_state" != empty || ! -s "$home/$config" ]]; then
        echo 'Conflicting or incomplete qBittorrent profiles' >&2
        exit 1
    fi
    test "$(stat -c %u "$home")" = "$(id -u "$owner")"
    chmod 0700 "$home"
else
    install -d -m 0700 -o "$owner" -g "$(id -gn "$owner")" "$home"
    if [[ "$guest_state" == populated ]]; then
        # Keep an independent, root-only rollback copy outside the guest.
        mkdir -p /var/backups
        backup=$(mktemp /var/backups/"$instance"-qbittorrent.XXXXXXXX.tar)
        if guest systemctl is-active -q vpn-qbittorrent; then
            trap 'guest systemctl start vpn-qbittorrent' EXIT
            guest systemctl stop vpn-qbittorrent
        fi
        guest tar -C "$guest_home" -cf - . >"$backup"
        # Extract as the mapped user, never as host root. The parent
        # directory may only be traversable by the provisioning account.
        # Preserve modes for the archive comparison despite the backup umask.
        (cd "$home" && runuser -u "$owner" -- tar --no-same-owner -xpf - <"$backup")
        test -s "$home/$config"
        echo "Profile backup: $backup"
    fi
fi
incus config device add "$instance" qbt_home disk "source=$home" "path=$guest_home" shift=true
guest mountpoint -q "$guest_home"
if [[ -n "${backup:-}" ]]; then
    incus exec "$instance" -T -- tar -C "$guest_home" --compare -f - <"$backup"
    chmod 0700 "$home"
fi

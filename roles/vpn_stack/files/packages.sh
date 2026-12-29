set -euo pipefail
export DEBIAN_FRONTEND=noninteractive LC_ALL=C
. /etc/os-release
test "$ID:$VERSION_ID" = debian:13
exec 9>/run/vpn-upgrade.lock
flock -w 120 9
if ! dpkg-query -W -f='${Status}\n' nordvpn squid nftables curl gnupg ca-certificates 2>/dev/null | grep -c '^install ok installed$' | grep -qx 6; then
    apt-get update
    apt-get install -y --no-install-recommends ca-certificates curl gnupg
    key=$(mktemp)
    trap 'rm -f "$key"' EXIT
    curl -fsSL https://repo.nordvpn.com/gpg/nordvpn_public.asc -o "$key"
    fingerprint=$(gpg --batch --show-keys --with-colons "$key" | awk -F: '/^pub:/ {pub=1} /^fpr:/ && pub {print $10; pub=0}')
    test "$fingerprint" = BC5480EFEC5C081CE5BCFBE26B219E535C964CA1
    install -m 0644 "$key" /etc/apt/keyrings/nordvpn.asc
    echo 'deb [signed-by=/etc/apt/keyrings/nordvpn.asc] https://repo.nordvpn.com/deb/nordvpn/debian stable main' >/etc/apt/sources.list.d/nordvpn.list
    apt-get update
    systemctl mask squid.service
    apt-get install -y --no-install-recommends nordvpn squid nftables
fi
# Opt only qBittorrent into backports. Subsequent upgrades use Debian's
# normal automatic backports policy via the existing vpn-upgrade timer.
source_file=/etc/apt/sources.list.d/vpn-backports.list
source_line='deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] http://deb.debian.org/debian trixie-backports main'
if ! grep -Fxq "$source_line" "$source_file" 2>/dev/null; then
    printf '%s\n' "$source_line" >"$source_file"
    echo backports-configured
fi
if ! apt-cache show qbittorrent-nox/trixie-backports 2>/dev/null | grep '^Version:' >/dev/null; then
    apt-get -o Acquire::Retries=3 --error-on=any update
fi
apt-get install -y --no-remove --no-install-recommends qbittorrent-nox/trixie-backports
dpkg --compare-versions "$(dpkg-query -W -f='${Version}' qbittorrent-nox)" ge 5.2.0
pid=$(systemctl show vpn-qbittorrent.service -p MainPID --value 2>/dev/null || true)
if [[ -n "$pid" && "$pid" != 0 && "$(readlink "/proc/$pid/exe")" == *" (deleted)" ]]; then
    systemctl try-restart vpn-qbittorrent.service
fi
systemctl enable --now nordvpnd.service

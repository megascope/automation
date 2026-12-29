set -euo pipefail
export DEBIAN_FRONTEND=noninteractive LC_ALL=C
. /etc/os-release
test "$ID:$VERSION_ID" = debian:13
if ! dpkg-query -W -f='${Status}\n' nordvpn squid qbittorrent-nox nftables curl gnupg ca-certificates 2>/dev/null | grep -c '^install ok installed$' | grep -qx 7; then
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
    apt-get install -y --no-install-recommends nordvpn squid qbittorrent-nox nftables
fi
systemctl enable --now nordvpnd.service

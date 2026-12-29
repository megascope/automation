# Native VPN stack

Enable `vpn_stack_enabled: true` on an Incus host with a working default
profile, outbound IPv4, WireGuard kernel support and shifted disk mounts.
Use a dedicated directory owned by a normal host user. Its numeric UID
must be free in the Debian 13 guest. The role uses the host's Incus CLI
over SSH. The guest needs neither SSH nor Docker.

Use the `vpn_stack` tag after the Incus role has provisioned the host.
The first run creates an unprivileged container, mounts downloads, installs
signed packages and prepares the services. Authenticate once with
`incus exec vpn-stack -- bash` and `nordvpn login` on the host, then rerun
the tag. Authentication stays inside the guest. Protect snapshots accordingly.
Changing the chosen country configures the next connection. It does not
interrupt an active tunnel.

By default both proxies are local. To share Squid, set
`vpn_stack_squid_address` to the host's Tailscale IPv4 address. The proxy
permits web traffic on ports 80 and 443 only. Tailnet ACLs control clients.
The qBittorrent Web UI remains on host loopback. The initial application
profile is seeded once. Subsequent changes and passwords belong to the
application. Keep the Web UI on loopback and torrent traffic on nordlynx.

The guest's nftables table restricts the proxy and torrent UIDs separately
from the NordVPN kill switch. Only NordLynx IPv4, local replies, Squid IPC
and marked WireGuard transport are permitted. If a future NordVPN release
changes its firewall mark or transport port, review the guard before use.
Do not enable the stock Squid unit or flush the guest firewall.

The guest timer runs a non-removing APT upgrade on Sundays at 04:00 UTC
plus up to 30 minutes of jitter. Set `vpn_stack_update_schedule` to another
systemd calendar expression or pass `-e vpn_stack_upgrade=true` to upgrade
immediately. Inspect `journalctl -u vpn-upgrade` in the guest for results.
No host upgrades or automatic reboots are performed by this role.
Check mode skips guest mutations and cannot validate live connectivity.

## get_iplayer

Run `incus exec vpn-stack -- get_iplayer -V` or replace `-V` with other CLI
arguments. The wrapper starts a transient systemd service under the mapped
downloads UID with the same VPN guard and DNS restrictions as qBittorrent.
It uses a separate home at /var/lib/get-iplayer and writes to
/downloads/iplayer. No web service or inbound port is added.

The weekly timer updates Debian dependencies including FFmpeg and
AtomicParsley. To upgrade the upstream script, update both
`vpn_stack_iplayer_version` and `vpn_stack_iplayer_sha256` for the reviewed
release, then rerun the role. The installer verifies the digest before
installing the script.

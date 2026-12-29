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
the tag. On a rebuild the role reuses the saved session when it is valid.
Changing the chosen country configures the next connection. It does not
interrupt an active tunnel.

On the host, `sudo nordvpn status` and `sudo get_iplayer -V` invoke the
corresponding commands in the managed instance. Both scripts in
`/usr/local/bin` pass arguments directly to the guest without a shell.
The `vpn_stack_helpers` tag refreshes just the wrappers on a provisioned host.
The users role manages passwordless access separately via
`main_user_sudo_nopasswd_host` and the `sudoers` tag.

By default both proxies are local. To share Squid, set
`vpn_stack_squid_address` to the host's Tailscale IPv4 address. The proxy
permits web traffic on ports 80 and 443 only. Tailnet ACLs control clients.
The qBittorrent Web UI remains on host loopback. The initial application
profile is seeded once. Subsequent changes and passwords belong to the
application. Keep the Web UI on loopback and torrent traffic on nordlynx.

The host directory `vpn_stack_qbt_home` is mounted with shifted IDs at
`/var/lib/qbittorrent`. Keep it separate from the shared downloads tree.
The first run against an existing guest stops qBittorrent briefly, archives
its home under `/var/backups/` on the host, and verifies the migrated files
before resuming service. Protect both the archive and the live directory
as credentials. Include the host directory in regular backups.

When recreating the guest, retain the host directory and its numeric owner.
The role reattaches it before provisioning qBittorrent. If both the guest
and host already have profiles, resolve the conflict before rerunning.

NordVPN uses its own shifted mount at `/var/lib/nordvpn`. Keep the host
directory `vpn_stack_nordvpn_state` under the root-only `/var/lib/vpn-stack/`
parent. The role attaches it before installing the client in a new guest.
For an existing guest it pauses the VPN applications and daemon, archives
the state to a root-only tar file in `/var/backups/`, and verifies the
mounted copy before restarting. Protect both copies as credentials.
Keep this state dedicated to one instance. A revoked or expired session
can still require a new login.

The role selects `qbittorrent-nox` from Debian 13's signed
`trixie-backports` repository for Web API key support (5.2 or later).
Other packages retain their normal APT priorities. The guest upgrade
timer also picks up newer backports of the installed package.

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
/downloads/iplayer. Its `~/.get_iplayer` symlink points to that same directory,
so preferences, history and downloaded media persist together. The role
refuses to replace a nonempty local profile or an unexpected symlink.
No web service or inbound port is added.

The weekly timer updates Debian dependencies including FFmpeg and
AtomicParsley. To upgrade the upstream script, update both
`vpn_stack_iplayer_version` and `vpn_stack_iplayer_sha256` for the reviewed
release, then rerun the role. The installer verifies the digest before
installing the script.

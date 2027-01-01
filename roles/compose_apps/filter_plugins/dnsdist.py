"""Build client rules from one local Tailscale snapshot, including offline peers."""

from ipaddress import IPv4Network
import re

from ansible.errors import AnsibleFilterError

TAILNET = IPv4Network("100.64.0.0/10")


def dnsdist_clients(status, profiles, default_profile, local_ip):
    if (status.get("BackendState") != "Running"
            or local_ip not in status.get("Self", {}).get("TailscaleIPs", [])
            or not IPv4Network(local_ip).subnet_of(TAILNET)):
        raise AnsibleFilterError("Tailscale is disconnected or the interface address is stale")
    if default_profile not in profiles:
        raise AnsibleFilterError("Missing default dnsdist profile")

    peers = {}
    for peer in status["Peer"].values():
        name = peer.get("DNSName", "").lower().rstrip(".")
        if name:
            for alias in {name, name.split(".")[0]}:
                peers.setdefault(alias, []).append(peer)

    result, assigned = {}, {}
    for profile, settings in profiles.items():
        clients = settings.get("clients", [])
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", profile) or not isinstance(clients, list):
            raise AnsibleFilterError("Expected a dnsdist profile name and client list")
        result[profile] = []
        for client in clients:
            try:
                network = IPv4Network(client)
            except ValueError:
                matches = peers.get(client.lower().rstrip("."), [])
                if len(matches) != 1:
                    raise AnsibleFilterError(f"Expected exactly one Tailscale peer for {client}")
                addresses = [ip for ip in matches[0]["TailscaleIPs"] if ":" not in ip]
                if len(addresses) != 1:
                    raise AnsibleFilterError(f"Expected one Tailscale IPv4 address for {client}")
                network = IPv4Network(addresses[0])
            if not network.subnet_of(TAILNET):
                raise AnsibleFilterError(f"Outside Tailscale IPv4 range: {client}")
            for previous, owner in assigned.items():
                if network.overlaps(previous):
                    raise AnsibleFilterError(f"Overlapping clients in {owner} and {profile}: {client}")
            assigned[network] = profile
            result[profile].append(str(network))
    return result


class FilterModule:
    def filters(self):
        return {"dnsdist_clients": dnsdist_clients}

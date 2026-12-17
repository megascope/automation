"""Resolve Incus Compose default networks without depending on bridge names."""

from ipaddress import IPv4Interface

from ansible.errors import AnsibleFilterError


def incus_tailnet_sources(networks, rules):
    sources = {}
    for app in {rule["app"] for rule in rules if "app" in rule}:
        description = f"incus-compose: {app}:default"
        matches = [
            network for network in networks
            if network["managed"] and network["type"] == "bridge"
            and network["description"] == description
        ]
        if not matches:  # Compose may not have created this network yet.
            continue
        if len(matches) != 1:
            raise AnsibleFilterError(f"Multiple bridges for {description}")
        sources[app] = bridge_subnet(matches[0])
    return sources


def bridge_subnet(network):
    address = network["config"].get("ipv4.address", "")
    try:
        subnet = IPv4Interface(address).network
    except ValueError as exc:
        raise AnsibleFilterError(f"Invalid bridge IPv4 address: {address}") from exc
    if not subnet.prefixlen:
        raise AnsibleFilterError("Refusing unrestricted bridge source")
    return str(subnet)


class FilterModule:
    def filters(self):
        return {"incus_tailnet_sources": incus_tailnet_sources, "incus_bridge_subnet": bridge_subnet}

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


def compose_dns_address(address):
    """Match Incus Compose's calcIPv4DNSAddress on the shared bridge."""
    gateway = IPv4Interface(address)
    if gateway.network.prefixlen > 26 or gateway.ip == gateway.network[53]:
        raise AnsibleFilterError(f"Cannot reserve DNS host 53 on {address}")
    return str(gateway.network[53])


def incus_check_networks(networks, shared, applications):
    """Allow absent bridges, but never retarget an exception to a different subnet."""
    pins = {f"incus-compose: {app}:default": address for app, address in applications.items()}
    if shared is not None:
        pins["icompose0"] = shared

    expected = {}
    for key, address in pins.items():
        try:
            gateway = IPv4Interface(address)
        except (ValueError, TypeError) as exc:
            raise AnsibleFilterError(f"Invalid IPv4 gateway for {key}: {address}") from exc
        subnet = gateway.network
        if not subnet.prefixlen or gateway.ip in (subnet.network_address, subnet.broadcast_address):
            raise AnsibleFilterError(f"Expected a usable gateway and prefix for {key}: {address}")
        for other, previous in expected.items():
            if subnet.overlaps(previous.network):
                raise AnsibleFilterError(f"Overlapping Compose networks: {key} and {other}")
        expected[key] = gateway

    seen = set()
    for network in networks:
        name = network["name"]
        key = name if name == "icompose0" else network.get("description")
        address = network.get("config", {}).get("ipv4.address")
        bridge = network["managed"] and network["type"] == "bridge"
        if key in expected:
            if key in seen or not bridge or network.get("status", "Created") != "Created":
                raise AnsibleFilterError(f"Expected one available managed bridge for {key}, found {name}")
            seen.add(key)
            if address != str(expected[key]):
                raise AnsibleFilterError(
                    f"{name} ({key}) has {address}, expected {expected[key]}. "
                    "Refusing to renumber the bridge or change firewall access."
                )
        elif bridge and address and address != "none":
            try:
                subnet = IPv4Interface(address).network
            except ValueError as exc:
                raise AnsibleFilterError(f"Cannot verify IPv4 range of {name}: {address}") from exc
            for reserved, gateway in expected.items():
                if subnet.overlaps(gateway.network):
                    raise AnsibleFilterError(f"{name} uses {subnet}, reserved for {reserved}")
    return True


class FilterModule:
    def filters(self):
        return {
            "incus_tailnet_sources": incus_tailnet_sources,
            "incus_bridge_subnet": bridge_subnet,
            "incus_compose_dns_address": compose_dns_address,
            "incus_check_networks": incus_check_networks,
        }

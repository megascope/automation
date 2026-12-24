"""Controller-side tests for pinned networks and firewall source selection."""

import json
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import jinja2
import yaml
from ansible.errors import AnsibleFilterError

ROLE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROLE / "filter_plugins"))
from incus_networks import FilterModule, incus_check_networks, incus_tailnet_sources

SHARED = "10.31.0.1/24"
APPS = {"radarr": "10.32.0.1/24", "squid": "10.33.0.1/24"}


def bridge(name, address, app=None):
    return {
        "name": name,
        "type": "bridge",
        "status": "Created",
        "managed": True,
        "description": f"incus-compose: {app}:default" if app else "",
        "config": {"ipv4.address": address},
    }


class TestNetworks(unittest.TestCase):
    def test_compose_dns_forwarding(self):
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(ROLE / "templates"))
        env.filters.update(FilterModule().filters())
        template = env.get_template("incus-dns.xml.j2")
        for gateway, resolver in [(SHARED, "10.31.0.53"), ("10.31.0.65/26", "10.31.0.117")]:
            policy = ET.fromstring(template.render(incus_compose_ipv4_address=gateway))
            self.assertEqual(policy.get("target"), "CONTINUE")
            for direction in ("ingress", "egress"):
                self.assertEqual(policy.find(direction + "-zone").get("name"), "incus-bridge")
            rule, = policy.findall("rule")
            self.assertEqual(rule.find("destination").get("address"), resolver)
            self.assertEqual(rule.find("service").get("name"), "dns")
            self.assertIsNotNone(rule.find("accept"))
        for invalid in ("10.31.0.1/27", "10.31.0.53/24"):
            with self.assertRaises(AnsibleFilterError):
                template.render(incus_compose_ipv4_address=invalid)

    def test_absent_and_dynamic_networks(self):
        self.assertTrue(incus_check_networks([], SHARED, APPS))
        other = bridge("ic-other", "10.34.0.1/24", "other")
        self.assertTrue(incus_check_networks([other], SHARED, APPS))
        self.assertEqual(incus_tailnet_sources([other], [{"app": "radarr"}]), {})

    def test_reject_conflicts(self):
        for networks in (
            [bridge("icompose0", "10.31.0.2/24")],
            [bridge("icompose0", SHARED) | {"managed": False}],
            [bridge("icompose0", SHARED) | {"type": "ovn"}],
            [bridge("ic-stale", "10.99.1.1/24", "squid")],
            [bridge("ic-other", "10.32.0.129/25", "other")],
            [bridge(name, APPS["radarr"], "radarr") for name in ("ic-one", "ic-two")],
        ):
            with self.subTest(networks=networks), self.assertRaises(AnsibleFilterError):
                incus_check_networks(networks, SHARED, APPS)
        for address in ("auto", "10.32.0.1/25", "0.0.0.0/0", "10.31.0.0/24", "10.31.0.1"):
            with self.subTest(address=address), self.assertRaises(AnsibleFilterError):
                incus_check_networks([], address, APPS)

    def test_firewall_uses_only_matching_sources(self):
        networks = [bridge("icompose0", SHARED), bridge("ic-renamed", APPS["radarr"], "radarr"),
                    bridge("squid-default", APPS["squid"], "squid")]
        self.assertTrue(incus_check_networks(networks, SHARED, APPS))
        rules = [{"app": "radarr", "destination": "100.64.0.9", "port": 443},
                 {"app": "squid", "destination": "100.64.0.8", "port": 3128}]
        env = jinja2.Environment(loader=jinja2.FileSystemLoader(ROLE / "templates"), undefined=jinja2.StrictUndefined)
        env.filters.update(FilterModule().filters(), from_json=json.loads)
        env.tests["match"] = lambda text, pattern: re.match(pattern, text)
        zone = ET.fromstring(env.get_template("incus-bridge.xml.j2").render(
            incus_networks={"stdout": json.dumps(networks)}, incus_bridge_name="incusbr0",
            incus_compose_firewalld_interfaces=["ic-+", "icompose0"],
            incus_managed_bridges=[n["name"] for n in networks], incus_https_address="192.0.2.1:8443"))
        policy = ET.fromstring(env.get_template("incus-tailnet.xml.j2").render(
            incus_firewalld_tailnet_rules=rules, incus_app_sources=incus_tailnet_sources(networks, rules)))

        def accepted(root):
            return [(r.find("source").get("address"), r.find("destination").get("address"),
                     r.find("port").get("protocol"), r.find("port").get("port"))
                    for r in root.findall("rule") if r.find("accept") is not None]

        self.assertEqual(accepted(zone), [("10.31.0.0/24", "192.0.2.1", "tcp", "8443")])
        self.assertEqual(accepted(policy), [("10.32.0.0/24", "100.64.0.9", "tcp", "443"),
                                            ("10.33.0.0/24", "100.64.0.8", "tcp", "3128")])
        self.assertEqual({i.get("name") for i in zone.findall("interface")},
                         {"ic-+", "icompose0", "incusbr0", "squid-default"})

    def test_only_pinned_incus_apps_get_network_settings(self):
        compose = ROLE.parent / "compose_apps"
        app_pins = {**APPS, "immich": "10.34.0.1/24"}
        for app in app_pins:
            defaults = yaml.safe_load((compose / f"defaults/main/{app}_defaults.yml").read_text())
            template = jinja2.Template((compose / f"templates/{app}.yml.j2").read_text(),
                                       trim_blocks=True, undefined=jinja2.StrictUndefined)
            for runtime, pins in (("docker", app_pins), ("incus", {}), ("incus", app_pins)):
                config = yaml.safe_load(template.render(defaults, compose_runtime=runtime, time_zone="Etc/UTC",
                                                        incus_compose_app_ipv4_addresses=pins))
                if runtime == "incus" and pins:
                    self.assertEqual(config["networks"], {"default": {"x-incus": {
                        "ipv4.address": app_pins[app], "ipv4.nat": "true"}}})
                else:
                    self.assertNotIn("networks", config)
                for service in config["services"].values():
                    self.assertNotIn("networks", service)


if __name__ == "__main__":
    unittest.main()

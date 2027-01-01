import unittest

from ansible.errors import AnsibleFilterError
from filter_plugins.dnsdist import dnsdist_clients


class ClientRules(unittest.TestCase):
    def setUp(self):
        self.local = "100.64.1.1"
        self.peer = {"DNSName": "tablet.example.ts.net.", "Online": False,
                     "TailscaleIPs": ["100.64.1.2", "fd00::2"]}
        self.status = {"BackendState": "Running", "Self": {"TailscaleIPs": [self.local]},
                       "Peer": {"a": self.peer}}

    def resolve(self, clients):
        profiles = {"default": {}, "other": {"clients": clients}}
        return dnsdist_clients(self.status, profiles, "default", self.local)["other"]

    def test_offline_short_name_and_fqdn(self):
        for name in ("TABLET", "tablet.example.ts.net."):
            self.assertEqual(self.resolve([name]), ["100.64.1.2/32"])

    def test_empty_and_literal(self):
        self.assertEqual(self.resolve([]), [])
        self.assertEqual(self.resolve(["100.65.0.0/24"]), ["100.65.0.0/24"])

    def test_reject_missing_overlapping_or_external(self):
        for clients in (["unknown"], ["tablet", "100.64.1.0/24"], ["192.0.2.1"]):
            with self.assertRaises(AnsibleFilterError):
                self.resolve(clients)

    def test_reject_duplicate_or_missing_address(self):
        self.status["Peer"]["b"] = self.peer
        with self.assertRaises(AnsibleFilterError):
            self.resolve(["tablet"])
        del self.status["Peer"]["b"]
        self.peer["TailscaleIPs"] = ["fd00::2"]
        with self.assertRaises(AnsibleFilterError):
            self.resolve(["tablet"])

    def test_disconnected(self):
        self.status["BackendState"] = "Stopped"
        with self.assertRaises(AnsibleFilterError):
            self.resolve([])

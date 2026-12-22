"""Run with Debian 13 /usr/bin/python3 and python3-apt. No daemon or root required."""

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import apt_pkg

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "files"))
import incus_packages as role

RELEASE = "1:7.0.2-debian13-202612191430"


def packages(version=RELEASE):
    origin = SimpleNamespace(archive="trixie", label="incus-lts-7.0", trusted=True, site="pkgs.zabbly.com")
    build = SimpleNamespace(version=version, origins=[origin], record={"Maintainer": role.ZABBLY})
    return {name: SimpleNamespace(name=name, versions=[build]) for name in role.CORE}


class TestPackages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        apt_pkg.init()

    def test_fresh_and_backports(self):
        for current in ({}, {"incus": SimpleNamespace(version="7.0.2-4~bpo13+1")}):
            targets, version = role.plan(packages(), current, "lts-7.0")
            self.assertEqual(version, RELEASE)
            self.assertIn(f"incus-extra={RELEASE}", targets)
            self.assertEqual(set(targets), {f"{name}={RELEASE}" for name in role.CORE})

    def test_reject_downgrade_even_across_epoch(self):
        for old in ("7.0.3-1~bpo13+1", "1:7.0.2-debian13-202612201430", "2:7.0.2-1"):
            with self.assertRaises(SystemExit):
                role.plan(packages(), {"incus": SimpleNamespace(version=old)}, "lts-7.0")

    def test_reject_wrong_series_or_origin(self):
        for version in ("1:7.1.0-debian13-202612191430", "1:7.0.1-debian13-202610120000"):
            with self.assertRaises(SystemExit):
                role.plan(packages(version), {}, "lts-7.0")
        for field, value in (("trusted", False), ("site", "example.com"), ("label", "incus-stable")):
            cache = packages()
            setattr(cache["incus"].versions[0].origins[0], field, value)
            with self.assertRaises(SystemExit):
                role.plan(cache, {}, "lts-7.0")

    @patch.object(role, "run")
    def test_simulation(self, run):
        run.return_value = "Remv incus-agent [7.0.2-4~bpo13+1]"
        role.simulate([], {"incus-agent"})
        for action in ("Remv other", "Purg incus-agent", "Inst libfoo [2] (1 Debian:13 [amd64])",
                       "Inst incus-extra (1 Debian:13 [amd64])"):
            run.return_value = action
            with self.assertRaises(SystemExit):
                role.simulate([], set())

    @patch.object(role, "run")
    def test_active_daemon_blocks_archive_and_recovers_service(self, run):
        run.return_value = "active"
        with tempfile.TemporaryDirectory() as root:
            marker = Path(root) / "pending"
            with patch.object(role, "PENDING", marker), patch.object(role, "instances", return_value=[]), self.assertRaises(SystemExit):
                role.backup({"instances": []})
            self.assertFalse(marker.exists())
        actions = [call.args[:2] for call in run.call_args_list]
        self.assertEqual(actions[:2], [("systemctl", "stop"), ("systemctl", "stop")])
        self.assertFalse(any(cmd == "tar" for cmd, _ in actions))
        self.assertEqual(actions[-1], ("systemctl", "start"))

    @patch.object(role, "run")
    @patch.object(role, "instances")
    def test_restore_only_previously_running_guests_by_project(self, instances, run):
        instances.return_value = [["one", "web", "Stopped"], ["two", "web", "Stopped"], ["three", "db", "Running"]]
        role.restore_guests([["one", "web", "Running"], ["two", "web", "Stopped"], ["three", "db", "Running"]])
        run.assert_called_once_with("incus", "start", "--project", "one", "web")

    @patch.object(role, "query")
    def test_refuse_ephemeral_and_frozen_guests(self, query):
        for status, ephemeral in [("Running", True), ("Frozen", False)]:
            query.return_value = [{"project": "test", "name": "web", "status": status, "ephemeral": ephemeral}]
            with self.assertRaises(SystemExit):
                role.instances()

    def test_pending_marker_blocks_retries(self):
        with patch.object(role, "PENDING", Path(__file__)), self.assertRaisesRegex(SystemExit, "Unfinished"):
            role.main("lts-7.0", "--apply")

    @patch.object(role, "query")
    def test_pair_driver_names_with_versions(self, query):
        env = {"server_version": "7.0.2", "driver": "qemu | lxc", "driver_version": "10.0 | 7.0.0"}
        query.return_value = {"environment": env}
        role.verify_runtime(RELEASE)
        env["driver_version"] = "10.0 | 6.0.4"
        with self.assertRaises(SystemExit):
            role.verify_runtime(RELEASE)


if __name__ == "__main__":
    unittest.main()

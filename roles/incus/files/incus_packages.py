"""Run one simulated, version-locked APT transaction on a standalone Incus host."""

import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

import apt
import apt_pkg

STATE = Path("/var/lib/incus")
PENDING = Path("/var/backups/incus-migration.pending")
CORE = {"incus", "incus-base", "incus-client", "incus-extra"}
ZABBLY = "Zabbly <info@zabbly.com>"
COMPOSE = ("/usr/bin/incus-compose", "/opt/incus/bin/incus-compose")


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def run(*args):
    try:
        return subprocess.check_output(args, text=True).strip()
    except subprocess.CalledProcessError as error:
        print(error.output, file=sys.stderr)
        raise


def patch(version):
    match = re.fullmatch(r"(?:\d+:)?7\.0\.(\d+)(?:-.*)?", version)
    require(match, f"Expected Incus 7.0.x, found {version}")
    return int(match[1])


def installed(cache):
    return {p.name: p.installed for p in cache
            if (p.name == "incus" or p.name.startswith("incus-")) and p.is_installed}


def candidate_for(package, channel):
    for candidate in package.versions:
        origins = [o for o in candidate.origins if o.archive != "now"]
        if not any(o.label == f"incus-{channel}" for o in origins):
            continue
        require(all(o.trusted and o.site == "pkgs.zabbly.com" and
                    o.label == f"incus-{channel}" for o in origins)
                and candidate.record["Maintainer"] == ZABBLY,
                f"Ambiguous or untrusted origin for {package.name} {candidate.version}")
        return candidate.version
    raise SystemExit(f"No signed Zabbly {channel} version for {package.name}")


def plan(cache, current, channel):
    names = CORE | (current.keys() & {"incus-ui-canonical"})
    unsupported = current.keys() - names - {"incus-agent"}
    require(not unsupported, f"Unsupported Incus packages: {unsupported}")
    targets = []
    release = candidate_for(cache["incus"], channel)
    require(re.fullmatch(r"1:7\.0\.\d+-debian13-\d+", release) and patch(release) >= 2,
            f"Expected Zabbly Debian 13 Incus 7.0.2 or newer 7.0.x, got {release}")
    for name in sorted(names):
        version = candidate_for(cache[name], channel)
        require(version == release, f"Mismatched Zabbly build: {name} {version}")
        if name in current:
            old = current[name].version
            require(apt_pkg.version_compare(version, old) >= 0 and
                    patch(version) >= patch(old),
                    f"Refusing downgrade of {name} from {old} to {version}")
        targets.append(f"{name}={version}")
    return targets, release


def simulate(command, removals):
    output = run(*command, "--simulate")
    removed = set()
    for line in output.splitlines():
        if line.startswith(("Remv ", "Purg ")):
            removed.add(line.split()[1])
        if line.startswith("Inst "):
            match = re.match(r"Inst (\S+)(?: \[([^]]+)\])? \((\S+)", line)
            require(match, f"Unrecognized APT action: {line}")
            name, old, new = match.groups()
            require(not old or apt_pkg.version_compare(new, old) >= 0, f"Downgrade: {line}")
            if name.startswith("incus-") or name == "incus":
                require(f"{name}={new}" in command, f"Unexpected package: {line}")
    require("Purg " not in output and removed == removals, f"Unexpected removal plan: {output}")


def query(endpoint=""):
    return json.loads(run("/usr/bin/incus", "query", "local:/1.0" + endpoint))


def instances():
    result = []
    for item in query("/instances?recursion=1&all-projects=true"):
        project, name, status = item["project"], item["name"], item["status"]
        require(status == "Stopped" or (status == "Running" and not item["ephemeral"]),
                f"Cannot safely stop and restore {project}/{name} ({status}, possibly ephemeral)")
        result.append([project, name, status])
    return sorted(result)


def restore_guests(previous):
    # Start only previously running instances. A health monitor may briefly
    # hold an update operation on another instance during startup.
    stopped = {(p, n) for p, n, status in instances() if status == "Stopped"}
    failures = []
    for project, name, status in reversed(previous):
        if status != "Running" or (project, name) not in stopped:
            continue
        for attempt in range(3):
            try:
                run("incus", "start", "--project", project, name)
                break
            except subprocess.CalledProcessError:
                if [project, name, "Running"] in instances():
                    break
                if attempt < 2:
                    time.sleep(3)
        else:
            failures.append(f"{project}/{name}")
    require(not failures, f"Failed to restore guests: {failures}. See {PENDING}")


def inventory():
    projects = sorted(p["name"] for p in query("/projects?recursion=1"))
    pools = query("/storage-pools?recursion=1")
    networks = []
    for project in projects:
        for net in query("/networks?recursion=1&project=" + quote(project, safe="")):
            if net["managed"]:
                networks.append([project, net["name"], net["status"]])
    return {
        "projects": projects,
        "pools": sorted([p["name"], p["driver"], p["status"]] for p in pools),
        "networks": sorted(networks),
        "instances": instances(),
    }


def verify_runtime(version):
    env = query()["environment"]
    require(env["server_version"] == version.split(":")[1].split("-")[0],
            f"Unexpected running server: {env['server_version']} (package {version})")
    drivers = dict(zip(env["driver"].split(" | "), env["driver_version"].split(" | "), strict=True))
    require(int(drivers.get("lxc", "0").split(".")[0]) >= 7,
            f"Incus did not report LXC 7 or newer: {drivers}")
    print(f"Incus {env['server_version']}, drivers {drivers}")


def backup(before):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    directory = PENDING.parent / f"incus-{stamp}"
    directory.mkdir(mode=0o700)
    print(f"Migration backup: {directory}", flush=True)
    (directory / "inventory.json").write_text(json.dumps(before, indent=2))
    paths = [STATE / "database", STATE / "networks", *STATE.glob("*.crt"), *STATE.glob("*.key"),
             Path("/etc/default/incus"), Path("/etc/incus"), Path("/etc/subuid"), Path("/etc/subgid"),
             *Path("/etc/systemd/system").glob("incus*")]
    previous = before["instances"]
    with PENDING.open("x") as marker:
        marker.write(str(directory) + "\n")
    try:
        # Debian's running LXC monitors reference hooks removed by the upgrade.
        for project, name, status in previous:
            if status == "Running":
                run("incus", "stop", "--project", project, name, "--timeout", "90")
        require(instances() == [[p, n, "Stopped"] for p, n, _ in previous],
                "Guest inventory changed during shutdown")
        run("systemctl", "stop", "incus.service")
        run("systemctl", "stop", "incus.socket")
        for unit in ("incus.service", "incus.socket"):
            require(run("systemctl", "show", "-p", "ActiveState", "--value", unit) == "inactive",
                    f"{unit} is still active")
        require((STATE / "database/local.db").is_file() and (STATE / "database/global").is_dir(),
                "Database disappeared during shutdown")
        archive = directory / "metadata.tar"
        run("tar", "--acls", "--xattrs", "--numeric-owner", "-cf", str(archive), "-C", "/",
            *(str(p.relative_to("/")) for p in paths if p.exists()))
        run("tar", "-tf", str(archive))
    except BaseException:
        run("systemctl", "start", "incus.socket", "incus.service", "incus-startup.service")
        restore_guests(previous)
        require(instances() == previous, f"Check guest state against {directory}/inventory.json")
        PENDING.unlink()
        raise


def main(channel, mode):
    require(channel == "lts-7.0" and mode in ("--check", "--pending", "--apply"), "Invalid arguments")
    require(not PENDING.exists(), f"Unfinished migration. Inspect {PENDING} and docs/incus.md")
    require(not run("dpkg", "--audit"), "Resolve incomplete dpkg transactions first")
    cache = apt.Cache()
    current = installed(cache)
    base = current.get("incus-base")
    migration = base is not None and base.record["Maintainer"] != ZABBLY
    if base:
        require("incus-client" in current, "Missing Incus client")
        require(shutil.which("incus") == "/usr/bin/incus", "Unexpected Incus client in PATH")
        require(run("incus", "remote", "get-default") == "local" and
                run("incus", "project", "get-current") == "default",
                "Root must target the local Incus server and default project")
        require(all(v.version == base.version and v.record["Maintainer"] == base.record["Maintainer"]
                    for v in current.values()), "Mixed Incus installation")
        require((STATE / "database/local.db").is_file() and (STATE / "database/global").is_dir(),
                "Existing Incus database missing or nonstandard state path")
        if migration:
            require(all("Debian" in v.record["Maintainer"] and "~bpo13" in v.version
                        for v in current.values()), "Expected a consistent Debian 13 Backports installation")
            require(not os.path.lexists("/etc/sysctl.d/50-incus.conf") and
                    not any(p.is_symlink() for p in Path("/etc/systemd/system").glob("incus*")),
                    "Review custom units/sysctls that Zabbly postinst may remove")
            guests = instances()
            print(f"Migrating Debian {base.version}. Guests to restart: "
                  f"{[f'{p}/{n}' for p, n, status in guests if status == 'Running']}")
        env = query()["environment"]
        require(not env["server_clustered"] and patch(env["server_version"]) == patch(base.version),
                "Expected a standalone server matching the installed 7.0.x package")
    else:
        require(not current and not os.path.lexists(STATE), "Refusing to initialize existing state or partial install")
    for path in COMPOSE:
        require(run("dpkg-divert", "--truename", path) == path, f"Review existing diversion of {path}")
        if migration or "incus-extra" not in current:
            require(not os.path.lexists(path), f"Unmanaged file conflicts with incus-extra: {path}")
    if mode == "--pending":
        print("Repository changes pending. APT simulation deferred until signed indexes are available.")
        return

    targets, version = plan(cache, current, channel)
    print(" ".join(targets))
    removals = {"incus-agent"} if migration and "incus-agent" in current and "incus" in current else set()
    require("incus-agent" not in current or removals, "Unexpected standalone incus-agent")
    if removals:
        require(run("systemctl", "show", "-p", "ActiveState", "--value", "incus-agent.service") == "inactive",
                "Refusing to remove an active VM guest agent")
    command = ["apt-get", "-y", "--no-install-recommends", "-o", "Dpkg::Options::=--force-confold",
               "-o", "APT::Get::AutomaticRemove=false", "-o", "APT::Get::Purge=false",
               "install", *targets, *(["incus-agent-"] if removals else ["--no-remove"])]
    simulate(command, removals)
    if {f"{k}={v.version}" for k, v in current.items()} == set(targets):
        require(not migration, "Mixed package origins")
        verify_runtime(version)
        print("unchanged")
        return
    if mode == "--check":
        print("Simulation passed")
        return
    run(*command, "--download-only")
    simulate(command, removals)
    if migration:
        before = inventory()
        if "qemu" in env["driver"].split(" | "):
            before["vm_support"] = True
        backup(before)
    run(*command, "--no-download")
    actual = installed(apt.Cache())
    require({f"{k}={v.version}" for k, v in actual.items()} == set(targets)
            and all(v.record["Maintainer"] == ZABBLY for v in actual.values()),
            "Installed packages differ from verified Zabbly plan")
    run("systemctl", "start", "incus.socket", "incus.service")
    verify_runtime(version)
    if migration:
        run("systemctl", "is-active", "incus-startup.service")
        restore_guests(before["instances"])
        after = inventory()
        if before.get("vm_support"):
            after["vm_support"] = "qemu" in query()["environment"]["driver"].split(" | ")
        require(before == after, f"Incus inventory changed. See {PENDING}. Current inventory: {after}")
        PENDING.unlink()
    elif not base:
        state = inventory()
        require(state == {"projects": ["default"], "instances": [], "pools": [], "networks": []},
                "Refusing to initialize a non-empty Incus server")
        print("fresh")


if __name__ == "__main__":
    os.environ.update(LC_ALL="C", DEBIAN_FRONTEND="noninteractive")
    main(*sys.argv[1:])

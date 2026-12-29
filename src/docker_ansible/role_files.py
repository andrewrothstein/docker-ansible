"""Render the generated files of an Ansible role: CI workflow, platform matrix, .gitignore and meta/main.yml."""

import json
from typing import Any

import yaml

# docker-ansible OS name -> Ansible Galaxy platform name
GALAXY_OS_NAME = {
    "alpine": "Alpine",
    "archlinux": "ArchLinux",
    "debian": "Debian",
    "fedora": "Fedora",
    "kali": "Kali",
    "rockylinux": "EL",
    "ubi": "EL",
    "ubuntu": "Ubuntu",
}

# Galaxy only accepts some version strings for these, so list them as "all"
GALAXY_ALL_VERSIONS = {"alpine", "archlinux", "fedora", "kali"}

GITIGNORE = """\
**~*.retry
Dockerfile.*
requirements.yml
!meta/requirements.yml
**/*undo-tree*
.ansible
dagger.lock
"""


class _Dumper(yaml.SafeDumper):
    """Indents list items under their parent key and writes multi-line strings as blocks."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        return super().increase_indent(flow, False)

    def represent_str(self, data: str) -> yaml.Node:
        style = "|" if "\n" in data else None
        return self.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_Dumper.add_representer(str, _Dumper.represent_str)


def _to_yaml(data: dict[str, Any]) -> str:
    return yaml.dump(data, Dumper=_Dumper, explicit_start=True, sort_keys=False)


def _to_json(data: Any) -> str:
    return json.dumps(data, indent=2) + "\n"


def select_platforms(
    master: list[dict[str, str]], exclusions: dict[str, Any]
) -> list[dict[str, str]]:
    """
    Apply a role's exclude-platforms.json to docker-ansible's platform matrix.

    {
      "exclude_os": [
        {"OS": "ubi"},                              every ubi version
        {"OS": "debian", "OS_VER": "bookworm"},     one version
        {"OS": "alpine", "arch": ["linux/arm64"]}   one architecture of an OS
      ],
      "exclude_arch": ["linux/arm64"]               one architecture everywhere
    }
    """
    if unknown := exclusions.keys() - {"exclude_os", "exclude_arch"}:
        raise ValueError(f"exclude-platforms.json: unknown keys {sorted(unknown)}")
    rules = [*exclusions.get("exclude_os", [])]
    known_os = {p["OS"] for p in master}
    for rule in rules:
        if rule.get("OS") not in known_os or rule.keys() - {"OS", "OS_VER", "arch"}:
            raise ValueError(f"exclude-platforms.json: invalid entry {rule}")
    everywhere = set(exclusions.get("exclude_arch", []))

    selected = []
    for p in master:
        archs = p["PLATFORMS"].split(",")
        excluded = set(everywhere)
        for rule in rules:
            if rule["OS"] == p["OS"] and rule.get("OS_VER", p["OS_VER"]) == p["OS_VER"]:
                excluded.update(rule.get("arch", archs))
        if kept := [a for a in archs if a not in excluded]:
            selected.append(
                {"OS": p["OS"], "OS_VER": p["OS_VER"], "platforms": ",".join(kept)}
            )
    if not selected:
        raise ValueError("exclude-platforms.json excludes every platform")
    return selected


def _galaxy_platforms(platforms: list[dict[str, str]]) -> list[dict[str, Any]]:
    versions: dict[str, set[str]] = {}
    for p in platforms:
        version = "all" if p["OS"] in GALAXY_ALL_VERSIONS else p["OS_VER"]
        versions.setdefault(GALAXY_OS_NAME[p["OS"]], set()).add(version)
    return [{"name": n, "versions": sorted(v)} for n, v in sorted(versions.items())]


def render(
    role_name: str,
    workflow_ref: str,
    master: list[dict[str, str]],
    exclusions: str | None,
    meta: str | None,
) -> dict[str, str]:
    """Return {path: contents}; exclusions and meta are the role's existing files, if any."""
    platforms = select_platforms(master, json.loads(exclusions) if exclusions else {})

    meta_main = (yaml.safe_load(meta) if meta else None) or {}
    galaxy_info = meta_main.setdefault("galaxy_info", {})
    galaxy_info.setdefault("author", "andrewrothstein")
    galaxy_info.setdefault("namespace", "andrewrothstein")
    galaxy_info.setdefault("role_name", role_name.removeprefix("ansible-"))
    galaxy_info["platforms"] = _galaxy_platforms(platforms)

    workflow = {
        "name": "build",
        "on": "push",
        # needed where the repository's default token is read-only; the called workflow cannot raise it
        "permissions": {
            "contents": "read",
            "packages": "write",
            "security-events": "write",
        },
        "jobs": {
            "dagger-ansible-test-role": {
                "uses": f"andrewrothstein/docker-ansible/.github/workflows/dagger-ansible-test-role.yml@{workflow_ref}",
                "secrets": "inherit",
            }
        },
    }
    return {
        ".github/workflows/build.yml": _to_yaml(workflow),
        "platform-matrix-v1.json": _to_json(platforms),
        ".gitignore": GITIGNORE,
        "meta/main.yml": _to_yaml(meta_main),
    }

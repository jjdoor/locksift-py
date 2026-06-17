"""locksift core — pure lockfile diffing. No fs, no clock, no network, no color.

The model: a lockfile pins every installed package to an exact version.
``locksift`` parses two lockfiles into flat ``{name: version}`` maps and reports
what changed between them — which packages were ADDED (the supply-chain surface
a reviewer actually needs to look at), REMOVED, or version-CHANGED (flagging
major bumps and downgrades).

Supported formats, all pure JSON so this matches the Node build byte-for-byte:
npm ``package-lock.json`` (lockfileVersion 1, 2 and 3) and pipenv
``Pipfile.lock``.
"""

import json
import re

_SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)")
_PREFIX_RE = re.compile(r"^[\^~=v\s]+")


def parse_semver(v):
    """Parse a version-ish string into a numeric ``[major, minor, patch]``,
    tolerating leading range operators (``^``, ``~``, ``=``, ``v``). Returns
    ``None`` if the core release numbers can't be found.
    """
    s = _PREFIX_RE.sub("", str(v).strip())
    m = _SEMVER_RE.match(s)
    return [int(m.group(1)), int(m.group(2)), int(m.group(3))] if m else None


def classify_bump(frm, to):
    """Classify a version change as ``major``/``minor``/``patch``/``downgrade``/
    ``other``/``none``. Prerelease/build suffixes are ignored for the numeric
    comparison; equal cores but differing strings count as ``other``.
    """
    if frm == to:
        return "none"
    a, b = parse_semver(frm), parse_semver(to)
    if not a or not b:
        return "other"
    labels = ["major", "minor", "patch"]
    for i in range(3):
        if b[i] > a[i]:
            return labels[i]
        if b[i] < a[i]:
            return "downgrade"
    return "other"


def parse_lock(text):
    """Parse lockfile text into ``{"packages": {name: version}, "format", "lockfileVersion"}``."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"not valid JSON: {e}")
    if not isinstance(data, dict):
        raise ValueError("unrecognized lockfile (not a JSON object)")

    # npm lockfile v2/v3: the authoritative `packages` map, keyed by install path.
    packages = data.get("packages")
    if isinstance(packages, dict):
        out = {}
        mark = "node_modules/"
        for key, info in packages.items():
            if not key:  # "" is the project root
                continue
            idx = key.rfind(mark)  # nested deps: take the last segment
            if idx == -1:  # a workspace/local package dir, not a dependency
                continue
            name = key[idx + len(mark):]
            if name and isinstance(info, dict) and info.get("version"):
                out[name] = info["version"]
        return {"packages": out, "format": "npm", "lockfileVersion": data.get("lockfileVersion")}

    # npm lockfile v1: a nested `dependencies` tree.
    deps = data.get("dependencies")
    if isinstance(deps, dict) and data.get("lockfileVersion") is not None:
        out = {}

        def walk(d):
            for name, info in d.items():
                if isinstance(info, dict):
                    if info.get("version"):
                        out[name] = info["version"]
                    if isinstance(info.get("dependencies"), dict):
                        walk(info["dependencies"])

        walk(deps)
        return {"packages": out, "format": "npm", "lockfileVersion": data["lockfileVersion"]}

    # pipenv Pipfile.lock: `default` + `develop` sections of { name: { version } }.
    if data.get("_meta") or data.get("default") or data.get("develop"):
        out = {}
        for section in ("default", "develop"):
            sec = data.get(section)
            if not isinstance(sec, dict):
                continue
            for name, info in sec.items():
                ver = info.get("version") if isinstance(info, dict) else None
                if isinstance(ver, str) and ver.startswith("=="):
                    ver = ver[2:]
                if ver:
                    out[name] = ver
        return {"packages": out, "format": "pipfile", "lockfileVersion": None}

    raise ValueError("unrecognized lockfile format (supported: package-lock.json, Pipfile.lock)")


def diff_locks(old_map, new_map):
    """Diff two ``{name: version}`` maps into added/removed/changed, each sorted."""
    added, removed, changed = [], [], []
    for name in sorted(new_map):
        if name not in old_map:
            added.append({"name": name, "version": new_map[name]})
        elif old_map[name] != new_map[name]:
            changed.append({
                "name": name,
                "from": old_map[name],
                "to": new_map[name],
                "bump": classify_bump(old_map[name], new_map[name]),
            })
    for name in sorted(old_map):
        if name not in new_map:
            removed.append({"name": name, "version": old_map[name]})
    return {"added": added, "removed": removed, "changed": changed}


def summarize(diff):
    """Roll a diff up into headline counts."""
    majors = sum(1 for c in diff["changed"] if c["bump"] == "major")
    downgrades = sum(1 for c in diff["changed"] if c["bump"] == "downgrade")
    return {
        "added": len(diff["added"]),
        "removed": len(diff["removed"]),
        "changed": len(diff["changed"]),
        "majors": majors,
        "downgrades": downgrades,
        "total": len(diff["added"]) + len(diff["removed"]) + len(diff["changed"]),
    }


def _identity(s):
    return s


_NO_PALETTE = {"add": _identity, "del": _identity, "chg": _identity,
               "dim": _identity, "bold": _identity, "major": _identity}


def render_report(diff, palette=None, added_only=False):
    """Render a diff to a plain string. Color is injected via ``palette`` so the
    core stays pure and testable (default = identity = no ANSI)."""
    p = dict(_NO_PALETTE)
    if palette:
        p.update(palette)

    if added_only:
        return "\n".join(f"{a['name']}@{a['version']}" for a in diff["added"])

    s = summarize(diff)
    if s["total"] == 0:
        return p["dim"]("no dependency changes")

    lines = []
    if diff["added"]:
        lines.append(p["bold"](f"Added ({len(diff['added'])})") + p["dim"]("  — new in tree, review these"))
        for a in diff["added"]:
            lines.append("  " + p["add"](f"+ {a['name']}@{a['version']}"))
    if diff["removed"]:
        if lines:
            lines.append("")
        lines.append(p["bold"](f"Removed ({len(diff['removed'])})"))
        for r in diff["removed"]:
            lines.append("  " + p["del"](f"- {r['name']}@{r['version']}"))
    if diff["changed"]:
        if lines:
            lines.append("")
        lines.append(p["bold"](f"Changed ({len(diff['changed'])})"))
        for c in diff["changed"]:
            arrow = "↓" if c["bump"] == "downgrade" else "↑"
            if c["bump"] in ("major", "downgrade"):
                tag = p["major"](f" [{c['bump']}]")
            else:
                tag = p["dim"](f" [{c['bump']}]")
            lines.append("  " + p["chg"](f"{arrow} {c['name']}  {c['from']} → {c['to']}") + tag)

    lines.append("")
    summary = "  ".join([p["add"](f"+{s['added']}"), p["del"](f"-{s['removed']}"), p["chg"](f"~{s['changed']}")])
    flags = []
    if s["majors"]:
        flags.append(p["major"](f"{s['majors']} major"))
    if s["downgrades"]:
        flags.append(p["major"](f"{s['downgrades']} downgrade" + ("s" if s["downgrades"] > 1 else "")))
    if flags:
        summary += p["dim"]("   (") + p["dim"](", ").join(flags) + p["dim"](")")
    lines.append(summary)

    return "\n".join(lines)

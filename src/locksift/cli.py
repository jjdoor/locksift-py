"""locksift command-line interface."""

import json
import os
import subprocess
import sys

from . import core

VERSION = "0.1.0"

# ---- tiny color helpers (no dep) ----
_COLOR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def _c(code, s):
    return f"\x1b[{code}m{s}\x1b[0m" if _COLOR else s


def red(s): return _c("31", s)
def green(s): return _c("32", s)
def yellow(s): return _c("33", s)
def dim(s): return _c("2", s)
def bold(s): return _c("1", s)
def bold_red(s): return _c("1;31", s)


PALETTE = {"add": green, "del": red, "chg": yellow, "dim": dim, "bold": bold, "major": bold_red}

HELP = f"""{bold('locksift')} — see which dependencies a lockfile change adds, removes, or bumps.

{bold('Usage')}
  locksift <old-lockfile> <new-lockfile>   Diff two lockfiles
  locksift <lockfile> --git [ref]          Diff working tree vs a git ref (default HEAD)

{bold('Options')}
  --json          Machine-readable output (diff + summary)
  --added-only    Print only newly added packages, one per line (supply-chain review)
  --exit-code     Exit 1 if there are any changes (for CI gates)
  -h, --help      Show this help
  -v, --version   Show version

{bold('Supports')}  package-lock.json (v1/v2/v3) · Pipfile.lock
{bold('Exit')}  0 ok · 1 changes (with --exit-code) · 2 error
"""


def fail(msg):
    sys.stderr.write(red(f"locksift: {msg}\n"))
    sys.exit(2)


def read_file(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        fail(f"cannot read {path}: no such file")
    except OSError as e:
        fail(f"cannot read {path}: {e}")


def git_show(ref, path):
    spec = f"{ref}:./{path}"
    try:
        res = subprocess.run(["git", "show", spec], capture_output=True, text=True)
    except FileNotFoundError:
        fail("could not run git: not found")
    if res.returncode != 0:
        msg = res.stderr.strip() or "not found in that ref"
        fail(f"git show {spec} failed: {msg}")
    return res.stdout


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)

    git_mode = False
    ref = "HEAD"
    as_json = False
    added_only = False
    exit_code = False
    paths = []

    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-h", "--help"):
            sys.stdout.write(HELP)
            return 0
        elif a in ("-v", "--version"):
            sys.stdout.write(VERSION + "\n")
            return 0
        elif a == "--git":
            git_mode = True
            nx = argv[i + 1] if i + 1 < len(argv) else None
            if nx and not nx.startswith("-"):
                ref = nx
                i += 1
        elif a == "--json":
            as_json = True
        elif a == "--added-only":
            added_only = True
        elif a == "--exit-code":
            exit_code = True
        elif a.startswith("-"):
            fail(f"unknown option: {a} (try --help)")
        else:
            paths.append(a)
        i += 1

    if git_mode:
        if len(paths) != 1:
            fail("--git mode takes exactly one <lockfile> path")
        if paths[0].startswith("/"):
            fail("--git needs a repo-relative path, not an absolute one")
        old_text = git_show(ref, paths[0])
        new_text = read_file(paths[0])
    else:
        if len(paths) != 2:
            fail("usage: locksift <old> <new>  |  locksift <lockfile> --git [ref]  (try --help)")
        old_text = read_file(paths[0])
        new_text = read_file(paths[1])

    try:
        old_lock = core.parse_lock(old_text)
    except ValueError as e:
        fail(f"old lockfile: {e}")
    try:
        new_lock = core.parse_lock(new_text)
    except ValueError as e:
        fail(f"new lockfile: {e}")

    diff = core.diff_locks(old_lock["packages"], new_lock["packages"])

    if as_json:
        payload = diff["added"] if added_only else {**diff, "summary": core.summarize(diff)}
        sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    else:
        out = core.render_report(diff, palette=PALETTE, added_only=added_only)
        if out:
            sys.stdout.write(out + "\n")

    changed = core.summarize(diff)["total"] > 0
    return 1 if (exit_code and changed) else 0

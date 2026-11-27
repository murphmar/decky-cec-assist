#!/usr/bin/env python3
"""Fails if CEC Assist gains abilities it doesn't need.

Unlike Gaugeshift, this plugin needs root: blocking cecd's Wake() means
writing a D-Bus policy file under /etc/dbus-1 and reading input devices.
So instead of "no root, no programs", this check pins down exactly what it
may do, and fails the build if that ever grows:

* root is the only flag in plugin.json;
* the backend imports only a short list of modules;
* programs run only through ``system.run``/``system.spawn``, which refuse
  anything but busctl, systemd-inhibit and pgrep, never through a shell;
* files are only written by the functions meant to write them (the settings
  file, the D-Bus policy file, and cecd's drop-in config in the user's home),
  the policy file only ever blocks cecd's Wake, the wake drop-in only ever
  turns off cecd's wake_tv and allow_standby, and the address drop-in only
  ever makes cecd a recording device;
* nothing reaches the network or runs code from strings, and the frontend
  calls only the listed backend methods.

Run after building (it also checks the built bundle): python3 scripts/check_safety.py
"""

from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = [ROOT / "main.py", *sorted((ROOT / "py_modules" / "cecassist").glob("*.py"))]

ALLOWED_FLAGS = ["root"]
ALLOWED_PROGRAMS = ("busctl", "systemd-inhibit", "pgrep")

# Modules each backend file may import. Anything else (network, native code,
# ...) needs a deliberate change here, in review.
COMMON = {"__future__", "asyncio", "json", "os", "time", "typing"}
ALLOWED_PY_IMPORTS = {
    "main.py": COMMON | {"decky", "cecassist"},
    "__init__.py": set(),
    "config.py": COMMON | {"tempfile"},
    "engine.py": COMMON,
    "system.py": COMMON | {"glob", "pwd", "signal", "struct", "subprocess"},
}
FORBIDDEN_PY_BUILTINS = {"eval", "exec", "compile", "__import__"}
FORBIDDEN_PY_METHODS = {
    "system",
    "popen",
    "spawnl",
    "spawnv",
    "execv",
    "execve",
    "execvp",
    "fork",
    "rmtree",
    "chmod",
    "create_subprocess_shell",
    "check_output",
    "Popen",
}
# Calls that run programs, and the only functions allowed to make them.
PROGRAM_CALLS = {"run", "create_subprocess_exec"}
PROGRAM_CALLERS = {("system.py", "run"), ("system.py", "spawn")}
# Only these functions may create, write, replace, delete or chown files:
# the settings file, the D-Bus policy file, and cecd's drop-in in the user's
# home (written through O_NOFOLLOW directory descriptors, owned by the user).
WRITERS = {
    ("config.py", "write_json_atomic"),
    ("system.py", "install_guard"),
    ("system.py", "remove_guard"),
    ("system.py", "_open_user_dir"),
    ("system.py", "_write_user_file"),
    ("system.py", "_remove_user_file"),
    # Removes only the files of CEC Wake Guard (this plugin's earlier name),
    # pinned in check_programs_and_policy below.
    ("system.py", "remove_legacy"),
}
WRITE_CALLS = {
    "replace",
    "remove",
    "unlink",
    "mkstemp",
    "fdopen",
    "mkdir",
    "makedirs",
    "chown",
    "fchown",
    "rename",
    "write",
}

# Backend methods the frontend may call.
ALLOWED_BACKEND_METHODS = {
    "get_state",
    "set_setting",
    "set_source_override",
    "release_now",
    "simulate_network_wake",
    "test_guard",
    "wake_tv_now",
    "steam_input",
    "set_streaming",
    "log",
}

FORBIDDEN_JS = {
    r"\bfetch\s*\(": "network request (fetch)",
    r"fetchNoCors": "network request (Decky fetchNoCors)",
    r"XMLHttpRequest": "network request (XMLHttpRequest)",
    r"\bWebSocket\b": "network connection (WebSocket)",
    r"\bEventSource\b": "network connection (EventSource)",
    r"sendBeacon": "network request (sendBeacon)",
    r"\beval\s*\(": "runs code from a string (eval)",
    r"new\s+Function\s*\(": "runs code from a string (new Function)",
    r"\bimport\s*\(": "loads code at runtime (dynamic import)",
    r"openFilePicker": "file access (Decky file picker)",
}
ALLOWED_URLS = {"http://www.w3.org/2000/svg"}
# URLs allowed in the backend: the D-Bus policy file's standard DTD.
ALLOWED_PY_URLS = {"http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd"}

errors: list[str] = []


def check_plugin_json() -> None:
    flags = json.loads((ROOT / "plugin.json").read_text()).get("flags", [])
    if flags != ALLOWED_FLAGS:
        errors.append(f"plugin.json: flags must be exactly {ALLOWED_FLAGS}, found {flags}")


def _functions(tree):
    """Yields (function name, node) for every node, with its enclosing function."""

    def walk(node, current):
        for child in ast.iter_child_nodes(node):
            name = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else current
            yield name, child
            yield from walk(child, name)

    yield from walk(tree, None)


def check_backend_file(path: Path) -> None:
    rel = path.relative_to(ROOT)
    text = path.read_text()
    tree = ast.parse(text)
    allowed = ALLOWED_PY_IMPORTS.get(path.name)
    if allowed is None:
        errors.append(f"{rel}: new backend file; add it to ALLOWED_PY_IMPORTS deliberately")
        return
    for func, node in _functions(tree):
        if isinstance(node, ast.Import):
            names = [a.name.split(".")[0] for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [(node.module or "").split(".")[0]] if node.level == 0 else []
        else:
            names = []
        for name in names:
            if name not in allowed:
                errors.append(f"{rel}:{node.lineno}: imports {name!r}, which isn't on its allowed list")
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        called = f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None
        if isinstance(f, ast.Name) and f.id in FORBIDDEN_PY_BUILTINS:
            errors.append(f"{rel}:{node.lineno}: calls {f.id}()")
        if isinstance(f, ast.Attribute) and f.attr in FORBIDDEN_PY_METHODS:
            errors.append(f"{rel}:{node.lineno}: calls .{f.attr}()")
        for kw in node.keywords:
            if kw.arg == "shell":
                errors.append(f"{rel}:{node.lineno}: passes shell=")
        # Running programs: only from system.run / system.spawn.
        if isinstance(f, ast.Attribute) and f.attr in PROGRAM_CALLS and isinstance(f.value, ast.Name):
            if f.value.id in ("subprocess", "asyncio") and (path.name, func) not in PROGRAM_CALLERS:
                errors.append(f"{rel}:{node.lineno}: runs a program outside system.run/spawn")
        # Writing files: only from the functions meant to.
        writer = (path.name, func) in WRITERS
        on_module = isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in ("os", "tempfile")
        if on_module and called in WRITE_CALLS and not writer:
            errors.append(f"{rel}:{node.lineno}: os.{called}() outside the allowed writers")
        if isinstance(f, ast.Name) and f.id == "open" and len(node.args) > 1 and not writer:
            mode = node.args[1]
            if not (isinstance(mode, ast.Constant) and mode.value == "r"):
                errors.append(f"{rel}:{node.lineno}: opens a file for writing outside the allowed writers")
        if on_module and called == "open" and not writer and "O_RDONLY" not in ast.unparse(node):
            errors.append(f"{rel}:{node.lineno}: os.open() without O_RDONLY outside the allowed writers")
    for url in sorted(set(re.findall(r"https?://[^\s\"'`)]+", text)) - ALLOWED_PY_URLS):
        errors.append(f"{rel}: contains URL {url}")


def check_programs_and_policy() -> None:
    sys.path.insert(0, str(ROOT / "py_modules"))
    from cecassist import system  # noqa: PLC0415

    if tuple(system.ALLOWED_PROGRAMS) != ALLOWED_PROGRAMS:
        errors.append(f"system.ALLOWED_PROGRAMS is {system.ALLOWED_PROGRAMS}, expected {ALLOWED_PROGRAMS}")
    # The policy file may only ever deny, and only cecd's Wake.
    rules = re.findall(r"<(allow|deny)\b([^>]*)/>", system.POLICY_XML)
    if not rules or any(kind != "deny" for kind, _ in rules):
        errors.append("POLICY_XML must contain only <deny> rules")
    for _, attrs in rules:
        if f'send_destination="{system.CEC_DEST}"' not in attrs or 'send_member="Wake"' not in attrs:
            errors.append(f"POLICY_XML rule doesn't target only cecd's Wake: {attrs.strip()}")
    for directory in system.POLICY_DIRS.values():
        if not directory.startswith("/etc/dbus-1/"):
            errors.append(f"POLICY_DIRS points outside /etc/dbus-1: {directory}")
    # cecd's drop-in: only ever these two settings, only ever false, in cecd's folder.
    settings = [line for line in system.CECD_OVERRIDE.splitlines() if line.strip() and not line.startswith("#")]
    if sorted(settings) != ["allow_standby = false", "wake_tv = false"]:
        errors.append(f"CECD_OVERRIDE may only turn off wake_tv and allow_standby, found {settings}")
    address = [line for line in system.CECD_ADDRESS.splitlines() if line.strip() and not line.startswith("#")]
    if address != ['logical_address = "record"']:
        errors.append(f'CECD_ADDRESS may only set logical_address = "record", found {address}')
    # The only files remove_legacy may delete: what CEC Wake Guard wrote.
    if system.LEGACY_POLICY_FILENAME != "zz-cec-wake-guard.conf" or tuple(system.LEGACY_CECD_NAMES) != (
        "zz-cec-wake-guard.toml",
        "zz-cec-wake-guard-address.toml",
    ):
        errors.append("LEGACY_* file names changed: remove_legacy may only delete CEC Wake Guard's files")
    names = (system.CECD_OVERRIDE_NAME, system.CECD_ADDRESS_NAME, *system.LEGACY_CECD_NAMES)
    if tuple(system.CECD_CONFIG_PARTS) != (".config", "cecd", "config.d") or any("/" in n for n in names):
        errors.append("cecd's drop-in must stay in ~/.config/cecd/config.d")


def check_frontend(paths: list[Path]) -> None:
    for path in paths:
        text = path.read_text(encoding="utf-8")
        rel = path.relative_to(ROOT)
        for pattern, what in FORBIDDEN_JS.items():
            for m in re.finditer(pattern, text):
                line = text.count("\n", 0, m.start()) + 1
                errors.append(f"{rel}:{line}: {what}")
        for url in sorted(set(re.findall(r"https?://[^\s\"'`)]+", text)) - ALLOWED_URLS):
            errors.append(f"{rel}: contains URL {url}")
        if path.parent.name == "src":
            for method in re.findall(r"callable<[^>]*>\(\s*\"([^\"]+)\"", text, flags=re.S):
                if method not in ALLOWED_BACKEND_METHODS:
                    errors.append(f"{rel}: calls backend method {method!r}, which isn't on the allowed list")


def main() -> int:
    check_plugin_json()
    for path in BACKEND:
        check_backend_file(path)
    check_programs_and_policy()
    sources = sorted((ROOT / "src").rglob("*.ts")) + sorted((ROOT / "src").rglob("*.tsx"))
    bundle = ROOT / "dist" / "index.js"
    if not bundle.exists():
        errors.append("dist/index.js not found: build first (pnpm build)")
    else:
        sources.append(bundle)
    check_frontend(sources)

    if errors:
        print("Safety check failed:")
        for e in errors:
            print(f"  - {e}")
        return 1
    print(
        "Safety check passed: root only, runs only busctl/systemd-inhibit/pgrep, writes only its settings, "
        "the cecd Wake block and cecd's two drop-ins, no network, no runtime code loading."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

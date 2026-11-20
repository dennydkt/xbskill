#!/usr/bin/env python3
"""Manage registered entry directories for one xbskill installation (Python 3.10+)."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import uuid

import suite_manager as suite

NAME = re.compile(r"(?:xbskill|xb-[a-z0-9]+(?:-[a-z0-9]+)*)\Z")


def absolute(value):
    path = Path(value).expanduser()
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Use an absolute path without parent traversal: {value}")
    return Path(os.path.abspath(path))


def exists(path):
    return os.path.lexists(path)


def linked(path):
    return suite.is_link_or_reparse(path)


def plain_parent(path):
    if path.parent.resolve() != path.parent:
        raise ValueError(f"Parent directory is redirected: {path}")


def write_json(path, data):
    plain_parent(path)
    if linked(path):
        raise ValueError(f"Refusing linked record: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    with temporary.open("x", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


@contextmanager
def lock(path):
    plain_parent(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    if linked(lock_path):
        raise ValueError(f"Linked lock file: {lock_path}")
    with lock_path.open("a+b") as handle:
        if not handle.tell():
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("Another installation change is running") from exc
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def load(path):
    plain_parent(path)
    if linked(path) or not path.is_file():
        raise ValueError(f"Installation record is missing or linked: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != 1 or not isinstance(data.get("roots"), list):
        raise ValueError("Unsupported installation record")
    source = absolute(data["source"])
    if source.resolve() != source:
        raise ValueError("Registered source has moved or become a link")
    seen = set()
    for item in data["roots"]:
        root = absolute(item["path"])
        if str(root).casefold() in seen:
            raise ValueError("Duplicate registered root")
        seen.add(str(root).casefold())
        if not isinstance(item.get("owned"), list) or any(not NAME.fullmatch(n) for n in item["owned"]):
            raise ValueError("Invalid owned entry names")
        if source in root.parents or root in source.parents:
            raise ValueError("Source and entry roots must not contain each other")
        if root == path or root in path.parents:
            raise ValueError("Installation record must be outside entry roots")
    if source == path or source in path.parents:
        raise ValueError("Installation record must be outside the source")
    return data


def source_info(source, allow_drift=False):
    manifest = suite.load_manifest(source) if allow_drift else suite.verified_reference(source)
    names = sorted({rel.split("/", 1)[0] for rel in manifest["files"]})
    if "xbskill" not in names or any(not NAME.fullmatch(n) for n in names):
        raise ValueError("Manifest must describe an xbskill suite")
    for name in names:
        if not allow_drift and not (source / name / "SKILL.md").is_file():
            raise ValueError(f"Skill entry missing: {source / name}")
    return {"version": manifest["version"], "manifest_sha256": suite.digest(source / suite.MANIFEST), "names": names}


def root_mode(root, source):
    plain_parent(root)
    if root.resolve() == source:
        return "shared-root"
    if linked(root):
        raise ValueError(f"Entry root points elsewhere: {root}")
    if exists(root) and not root.is_dir():
        raise ValueError(f"Entry root is not a directory: {root}")
    common_bootstrap = root.name == "skills" and root.parent.name == ".agents" and root.parent.parent.is_dir()
    if not root.parent.is_dir() and not common_bootstrap:
        raise ValueError(f"Host parent is missing: {root.parent}")
    return "entries"


def inspect(data, allow_drift=False):
    source = Path(data["source"])
    info = source_info(source, allow_drift)
    rows, operations, conflicts = [], [], []
    for item in data["roots"]:
        root = Path(item["path"])
        try:
            mode = root_mode(root, source)
        except ValueError as exc:
            conflicts.append(str(exc))
            continue
        if mode == "shared-root":
            rows.append({"root": str(root), "state": mode, "skills": len(info["names"])})
            continue
        for name in info["names"]:
            entry, target = root / name, source / name
            if linked(entry) and entry.resolve() == target:
                state = "linked"
            elif exists(entry):
                state = "conflict"
                conflicts.append(f"Preserved real directory or foreign link: {entry}")
            else:
                state = "missing"
                operations.append({"action": "link", "entry": str(entry), "target": str(target)})
            rows.append({"root": str(root), "name": name, "state": state})
        # Only entries explicitly adopted/created in this record may be retired.
        for name in item["owned"]:
            if name in info["names"]:
                continue
            entry = root / name
            if not exists(entry):
                continue
            if linked(entry) and entry.resolve() == source / name:
                operations.append({"action": "retire", "entry": str(entry), "target": str(source / name)})
            else:
                conflicts.append(f"Retired entry was replaced; preserved: {entry}")
        if root.is_dir():
            for entry in root.iterdir():
                if NAME.fullmatch(entry.name) and entry.name not in info["names"] and entry.name not in item["owned"]:
                    conflicts.append(f"Unregistered xbskill entry; preserved: {entry}")
    current = data.get("verified", {}) == info
    return {"source": str(source), "source_info": info, "roots": len(data["roots"]), "entries": rows,
            "operations": operations, "conflicts": conflicts, "record_current": current,
            "ok": bool(data["roots"]) and not conflicts and not operations and current}


def register(path, source, roots):
    source = absolute(source).resolve()
    info = source_info(source)
    if exists(path):
        data = load(path)
        if data["source"] != str(source):
            raise ValueError("Record already selects a different source; preserve it and resolve the conflict")
    else:
        data = {"schema": 1, "source": str(source), "roots": [], "verified": {}}
    for label, value in roots:
        root = absolute(value)
        if any(Path(x["path"]) == root for x in data["roots"]):
            continue
        root_mode(root, source)
        owned = [p.name for p in root.iterdir() if NAME.fullmatch(p.name) and linked(p) and p.resolve() == source / p.name] if root.is_dir() and root.resolve() != source else []
        data["roots"].append({"label": label, "path": str(root), "owned": sorted(owned)})
    if not data["roots"]:
        raise ValueError("Select at least one existing host's entry root")
    # Validate before writing, including containment and record location.
    for item in data["roots"]:
        root = Path(item["path"])
        if source in root.parents or root in source.parents or root == path or root in path.parents:
            raise ValueError("Overlapping source/entry/record paths")
    if source == path or source in path.parents:
        raise ValueError("Keep the installation record outside the source")
    data["verified"] = {}  # Registration never claims that links were installed.
    write_json(path, data)
    return inspect(data)


def make_link(target, entry):
    if os.name == "nt":
        import _winapi
        if not hasattr(_winapi, "CreateJunction"):
            raise ValueError("This Python lacks Windows Junction support")
        _winapi.CreateJunction(str(target), str(entry))
    else:
        entry.symlink_to(target, target_is_directory=True)


def backup_fingerprint(root):
    """Include LOCAL files and the manifest, which the release manifest excludes."""
    suite.assert_no_managed_symlinks(root)
    return {path.relative_to(root).as_posix(): suite.digest(path)
            for directory in suite.skill_dirs(root)
            for path in directory.rglob("*") if path.is_file()}


def sync(path, data):
    before = inspect(data)
    if before["conflicts"]:
        raise ValueError("\n".join(before["conflicts"]))
    if before["ok"]:
        return before
    source = Path(data["source"])
    folder = path.parent / "installation-backups" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    write_json(folder / "before.json", data)
    journal = []
    try:
        for op in before["operations"]:
            entry, target = Path(op["entry"]), Path(op["target"])
            # Physical parents must be the registered roots, never a redirected path.
            root = entry.parent
            if root_mode(root, source) != "entries" or root.resolve() != root:
                raise ValueError(f"Entry parent changed: {entry}")
            root.mkdir(parents=True, exist_ok=True)
            if op["action"] == "link":
                if exists(entry):
                    raise ValueError(f"Entry appeared during sync: {entry}")
                make_link(target, entry)
                journal.append({**op, "state": "created"})
            else:
                if not linked(entry) or entry.resolve() != target:
                    raise ValueError(f"Entry changed during sync: {entry}")
                saved = folder / (str(len(journal)) + "-" + entry.name)
                os.rename(entry, saved)
                journal.append({**op, "saved": str(saved), "state": "archived"})
            write_json(folder / "moves.json", journal)
        if source_info(source) != before["source_info"]:
            raise ValueError("Source changed during entry synchronization")
        updated = json.loads(json.dumps(data))
        for item in updated["roots"]:
            root = Path(item["path"])
            item["owned"] = [] if root.resolve() == source else list(before["source_info"]["names"])
        updated["verified"] = before["source_info"]
        after = inspect(updated)
        if not after["ok"]:
            raise ValueError("Entry verification failed after synchronization")
        write_json(path, updated)
        write_json(folder / "after.json", after)
        return after
    except BaseException as exc:
        recovery_errors = []
        for op in reversed(journal):
            entry, target = Path(op["entry"]), Path(op["target"])
            try:
                plain_parent(entry)
                if op["state"] == "created":
                    if not linked(entry) or entry.resolve() != target:
                        raise ValueError(f"Created entry changed: {entry}")
                    if entry.is_symlink():
                        entry.unlink()
                    else:
                        os.rmdir(entry)  # Junction itself only; never recursive.
                else:
                    if exists(entry):
                        raise ValueError(f"Restore path occupied: {entry}")
                    os.rename(op["saved"], entry)
            except (OSError, ValueError) as restore_error:
                recovery_errors.append(str(restore_error))
        write_json(folder / "failure.json", {"error": str(exc), "recovery_errors": recovery_errors})
        write_json(path, data)
        raise


def update(path, incoming, backup, overwrite):
    data = load(path)
    before = inspect(data, allow_drift=bool(overwrite))
    if before["conflicts"]:
        raise ValueError("Resolve entry conflicts before updating: " + "; ".join(before["conflicts"]))
    source = Path(data["source"])
    incoming, backup = absolute(incoming).resolve(), absolute(backup).resolve()
    if exists(backup):
        raise ValueError(f"Backup must be a new directory: {backup}")
    source_info(incoming)
    for root in [source, incoming, path.parent, *[Path(x["path"]).resolve() for x in data["roots"]]]:
        if root == backup or root in backup.parents or backup in root.parents:
            raise ValueError("Use a new backup directory separate from source, registry and entries")
    # The updater retains its existing no-link, local-drift and rollback protections.
    original = backup_fingerprint(source)
    try:
        suite.copy_suite(incoming, source, backup, set(overwrite))
        result = sync(path, data)
    except BaseException:
        if backup.is_dir():
            if backup_fingerprint(backup) != original:
                raise ValueError(f"Backup incomplete; inspect source and backup before recovery: {backup}")
            suite.restore_suite(backup, source)
        write_json(path, data)
        raise
    result["backup"] = str(backup)
    return result


def discover(home, workspace=None):
    home = absolute(home)
    candidates = [("Agents", home / ".agents/skills")]
    for label, directory in [("Claude", ".claude"), ("WorkBuddy", ".workbuddy"), ("Hermes", ".hermes"), ("Kiro", ".kiro"), ("Qwen", ".qwen"), ("Cline", ".cline"), ("Doubao", "Doubao"), ("KimiClaw", ".kimi_openclaw/workspace")]:
        if (home / directory).is_dir():
            candidates.append((label, home / directory / "skills"))
    kimi = home / "AppData/Roaming/kimi-desktop/daimon-share/daimon/skills"
    if kimi.is_dir():
        candidates.append(("KimiWork", kimi))
    if workspace:
        base = absolute(workspace)
        candidates += [("Workspace", base / ".agents/skills")]
        if (base / ".claude").is_dir():
            candidates.append(("WorkspaceClaude", base / ".claude/skills"))
    common_host = any((home / name).is_dir() for name in (".codex", ".zcode", ".kimi-code", ".kimi", ".copilot", ".gemini", ".cursor"))
    return {"candidates": [{"label": label, "path": str(path), "exists": path.is_dir()} for label, path in candidates if path.parent.is_dir() or label == "Agents" and common_host], "scope": "Candidate directories only; Agents is shared by Codex/ZCode/Kimi Code and compatible loaders. Registration may initialize .agents/skills. No client-load claim. Grok generated bridges remain externally managed."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registry", type=absolute, default=Path.home() / ".config/xbskill/installation.json")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("discover")
    p.add_argument("--home", required=True)
    p.add_argument("--workspace")
    p = sub.add_parser("register")
    p.add_argument("--source", required=True)
    p.add_argument("--host-root", action="append", default=[], metavar="LABEL=ABSOLUTE_PATH")
    p.add_argument("--yes", action="store_true")
    sub.add_parser("status")
    p = sub.add_parser("sync")
    p.add_argument("--yes", action="store_true")
    p = sub.add_parser("update")
    p.add_argument("--source", required=True, help="verified official candidate skills root")
    p.add_argument("--backup", required=True)
    p.add_argument("--overwrite-drift", action="append", default=[])
    p.add_argument("--yes", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "discover":
            result = discover(args.home, args.workspace)
        elif args.command == "status":
            result = inspect(load(args.registry))
        else:
            if not args.yes:
                raise ValueError("Confirm source, registry and entry scope before using --yes")
            with lock(args.registry):
                if args.command == "register":
                    roots = [value.split("=", 1) for value in args.host_root]
                    if any(len(pair) != 2 or not pair[0] for pair in roots):
                        raise ValueError("Use --host-root LABEL=ABSOLUTE_PATH")
                    result = register(args.registry, args.source, roots)
                elif args.command == "sync":
                    result = sync(args.registry, load(args.registry))
                else:
                    result = update(args.registry, args.source, args.backup, args.overwrite_drift)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if args.command in {"discover", "register"} or result["ok"] else 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"Installation verification failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

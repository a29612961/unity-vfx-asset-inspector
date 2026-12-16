"""Read-only GUID inventory for Unity text-serialized VFX assets."""
import argparse
from collections import defaultdict
import json
import os
from pathlib import Path
import re
import sys

GUID = r"[a-fA-F0-9]{32}"
META = re.compile(r"^guid:[ \t]*(" + GUID + r")[ \t]*$", re.M)
REF = re.compile(r'\bfileID\s*:\s*(-?\d+)\s*,\s*guid\s*:\s*(' + GUID + r')\s*(?=[,}])')
TEXT = {".vfx", ".prefab", ".mat", ".asset", ".unity", ".anim", ".controller"}
LIMIT = 16 * 1024 * 1024
BUILTIN = {"0000000000000000e000000000000000", "0000000000000000f000000000000000"}


def read_text(path):
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    if len(raw) > LIMIT or b"\0" in raw:
        raise ValueError("binary or over 16 MiB")
    return raw.decode("utf-8-sig")


def inventory(root):
    root = root.resolve()
    roots = [root / "Assets"] if (root / "Assets").is_dir() else [root]
    idx, sources, warnings = defaultdict(list), [], []
    package = root / "Packages"
    if roots[0] != root and package.is_dir() and not package.is_symlink():
        roots.append(package)
    for base in roots:
        if base.is_symlink():
            raise ValueError("Assets/Packages must not be a symlink")
        def on_error(err):
            warnings.append({"path": Path(err.filename).relative_to(root).as_posix(),
                             "reason": "unreadable directory"})
        for directory, dirs, files in os.walk(base, followlinks=False, onerror=on_error):
            parent = Path(directory)
            dirs[:] = sorted(d for d in dirs if not d.startswith(".") and
                             d not in {"Library", "Temp", "Logs", "obj"} and
                             not (parent / d).is_symlink())
            for name in sorted(files):
                path = parent / name
                if name.startswith(".") or path.is_symlink() or not path.is_file():
                    continue
                rel = path.relative_to(root).as_posix()
                if path.suffix.lower() in TEXT:
                    sources.append((path, rel))
                elif path.suffix.lower() == ".meta":
                    try:
                        m = META.search(read_text(path))
                    except (OSError, UnicodeError, ValueError):
                        m = None
                    if not m:
                        warnings.append({"path": rel, "reason": "invalid or unreadable meta GUID"})
                        continue
                    target = path.with_suffix("")
                    if not target.exists() or target.is_symlink():
                        warnings.append({"path": rel, "reason": "asset absent or symlink"})
                        continue
                    idx[m[1].lower()].append(rel[:-5])
    if not idx and not sources:
        raise ValueError("no Unity metadata or supported text assets found")
    duplicates = [{"guid": g, "paths": sorted(ps)} for g, ps in sorted(idx.items()) if len(ps) > 1]
    records = []
    for path, rel in sources:
        try:
            body = read_text(path)
            if not body.startswith("%YAML"):
                raise ValueError("not Unity text YAML")
        except (OSError, UnicodeError, ValueError):
            warnings.append({"path": rel, "reason": "binary, oversized, unreadable or not Unity text YAML"})
            continue
        for line, value in enumerate(body.splitlines(), 1):
            for file_id, guid in REF.findall(value):
                guid, targets = guid.lower(), idx.get(guid.lower(), [])
                state = ("none" if file_id == "0" and guid == "0" * 32 else
                         "builtin" if guid in BUILTIN else
                         "ambiguous" if len(targets) > 1 else
                         "resolved" if targets else "unresolved")
                records.append(dict(source=rel, line=line, file_id=file_id, guid=guid,
                                    state=state, targets=sorted(targets)))
    return dict(indexed_guids=len(idx), candidate_sources=len(sources), references=records,
                duplicate_guids=duplicates, warnings=warnings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Unity project or Assets folder")
    parser.add_argument("--strict", action="store_true",
                        help="exit 1 on unresolved or ambiguous references, duplicates or warnings")
    args = parser.parse_args()
    try:
        if not args.root.is_dir() or args.root.is_symlink():
            raise ValueError("input must be a real directory")
        report = inventory(args.root)
    except (OSError, ValueError) as exc:
        print(f"inspect-vfx: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=True, indent=2, sort_keys=True))
    return int(args.strict and bool(report["warnings"] or report["duplicate_guids"] or any(
        r["state"] in {"unresolved", "ambiguous"} for r in report["references"])))


if __name__ == "__main__":
    raise SystemExit(main())

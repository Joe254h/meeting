"""Offline, checksummed backups. Stop the application before backup or restore."""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import tarfile


def checksum(stream):
    digest = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(block)
    return digest.hexdigest()


def backup(root, archive):
    root, archive = Path(root).resolve(), Path(archive).resolve()
    if not root.is_dir() or archive.is_relative_to(root):
        raise ValueError("Use an existing data directory and an archive outside it.")
    manifest = {}
    with tarfile.open(archive, "x:gz") as target:
        for path in sorted(root.rglob("*")):
            if path.is_symlink():
                raise ValueError("Backups do not follow symbolic links.")
            if path.is_file():
                relative = path.relative_to(root).as_posix()
                with path.open("rb") as content:
                    manifest[relative] = checksum(content)
                target.add(path, arcname="data/" + relative, recursive=False)
        content = json.dumps(manifest, sort_keys=True).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(content)
        target.addfile(info, io.BytesIO(content))


def restore(archive, root):
    root = Path(root).resolve()
    if root.exists() and any(root.iterdir()):
        raise ValueError("Restore into an empty data directory.")
    with tarfile.open(archive, "r:gz") as source:
        members = source.getmembers()
        names = [item.name for item in members]
        if len(names) != len(set(names)):
            raise ValueError("Duplicate archive paths are not allowed.")
        manifest = json.load(source.extractfile("manifest.json"))
        entries = []
        for member in members:
            if member.name == "manifest.json":
                continue
            path = PurePosixPath(member.name)
            if not member.isfile() or not member.name.startswith("data/") or ".." in path.parts or path.is_absolute() or "\\" in member.name:
                raise ValueError("Unsafe archive entry.")
            relative = str(path.relative_to("data"))
            destination = (root / relative).resolve()
            if not destination.is_relative_to(root) or ":" in relative:
                raise ValueError("Unsafe archive path.")
            with source.extractfile(member) as content:
                if manifest.get(relative) != checksum(content):
                    raise ValueError("Backup checksum mismatch.")
            entries.append((relative, member))
        if set(manifest) != {relative for relative, _ in entries}:
            raise ValueError("Backup manifest is incomplete.")
        # Validate the entire archive before writing any restored files.
        for relative, member in entries:
            destination = root / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            with destination.open("xb") as output, source.extractfile(member) as content:
                import shutil
                shutil.copyfileobj(content, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["backup", "restore"])
    parser.add_argument("--data-dir", required=True)
    parser.add_argument("--archive", required=True)
    parser.add_argument("--server-stopped", action="store_true", required=True,
                        help="Confirm that all application workers have been stopped for a consistent snapshot.")
    args = parser.parse_args()
    if args.action == "backup":
        backup(args.data_dir, args.archive)
    else:
        restore(args.archive, args.data_dir)
    print(args.action.capitalize() + " completed.")

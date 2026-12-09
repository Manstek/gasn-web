"""Reject unsafe or incomplete media archives before touching a server database."""
import hashlib
import json
from pathlib import Path, PurePosixPath
import tarfile


def main():
    root = Path(__file__).resolve().parent
    manifest = json.loads((root / "data-manifest.json").read_text(encoding="utf-8"))
    for section in ["photo_store", "media", "import_reports"]:
        seen = set()
        with tarfile.open(root / (section + ".tar")) as archive:
            for item in archive:
                path = PurePosixPath(item.name)
                if path.is_absolute() or ".." in path.parts or "\\" in item.name or item.name in seen:
                    raise SystemExit(f"Unsafe archive member: {item.name}")
                seen.add(item.name)
                if not item.isdir() and not item.isfile():
                    raise SystemExit(f"Links/special files not allowed: {item.name}")
                if item.isfile():
                    if section == "photo_store":
                        expected = manifest["photo_store"]["sha256"].get(item.name)
                    else:
                        expected = manifest[section]["sha256"].get(item.name)
                    if not expected:
                        raise SystemExit(f"Unexpected file: {item.name}")
                    digest = hashlib.sha256()
                    with archive.extractfile(item) as handle:
                        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                            digest.update(chunk)
                    if digest.hexdigest() != expected:
                        raise SystemExit(f"Damaged archive file: {item.name}")
        expected_names = set(manifest[section]["sha256"])
        assert expected_names.issubset(seen) and len(expected_names) == manifest[section]["files"], section
    with (root / "database.dump").open("rb") as handle:
        assert handle.read(5) == b"PGDMP"
    print("Data archives verified: paths, types, file counts and SHA256")


if __name__ == "__main__":
    main()

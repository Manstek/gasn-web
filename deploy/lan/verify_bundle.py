"""Verify an offline release without importing Django or reading server secrets."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--images", action="store_true", help="Also verify loaded Docker image IDs")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    manifest = json.loads((root / "release.json").read_text(encoding="utf-8"))
    if manifest["platform"] != "linux/amd64":
        raise SystemExit("Unexpected platform")
    for name, expected in manifest["files"].items():
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file() or sha256(path) != expected:
            raise SystemExit(f"Missing or damaged release file: {name}")
    if args.images:
        for record in manifest["images"]:
            image = json.loads(subprocess.check_output(
                ["docker", "image", "inspect", record["ref"]], text=True))[0]
            if (image["Id"] not in {record["id"], record["config_digest"]} or image["Os"] != "linux"
                    or image["Architecture"] != "amd64"):
                raise SystemExit(f"Unexpected Docker image: {record['ref']}")
    print(f"Release {manifest['release']}: checks passed")


if __name__ == "__main__":
    main()

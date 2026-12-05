"""Build an amd64 offline release outside the checkout; never include local data/secrets."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

from verify_bundle import sha256

ROOT = Path(__file__).resolve().parents[2]


def run(*args, **kwargs):
    return subprocess.run(list(args), check=True, **kwargs)


def output(*args):
    return subprocess.check_output(list(args), cwd=ROOT, text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="New directory outside the checkout")
    args = parser.parse_args()
    destination = args.destination.resolve()
    if destination == ROOT or destination.is_relative_to(ROOT):
        parser.error("Release destination must be outside the checkout")
    destination.mkdir(parents=True, exist_ok=False)
    revision = output("git", "rev-parse", "HEAD")
    names = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT
    ).decode("utf-8").split("\0")
    names = sorted(set(name for name in names if name and (ROOT / name).is_file()))
    # Allow exactly the public sample env files, never a developer's real credentials.
    for name in names:
        path = Path(name)
        if (path.name.startswith(".env") and not path.name.endswith(".example")) or path.suffix in {".bak", ".dump", ".sqlite3"}:
            raise SystemExit(f"Refusing private input: {name}")
    source_digest = hashlib.sha256()
    with tempfile.TemporaryDirectory(prefix="gasn-build-") as temporary:
        snapshot = Path(temporary)
        for name in names:
            data = (ROOT / name).read_bytes()
            source_digest.update(name.encode("utf-8") + b"\0" + hashlib.sha256(data).digest())
            target = snapshot / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(data)
        source_hash = source_digest.hexdigest()
        release = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + source_hash[:12]
        app = f"gasn-transfer/app:{release}"
        run("docker", "build", "--platform", "linux/amd64", "--label",
            f"org.opencontainers.image.revision={revision}", "--label",
            f"ru.gasn.source-sha256={source_hash}", "-t", app,
            "-f", str(snapshot / "deploy/lan/Dockerfile"), str(snapshot))
        refs = {"GASN_APP_IMAGE": app}
        for key, base, component in [
            ("GASN_POSTGRES_IMAGE", "postgres:16", "postgres"),
            ("GASN_NGINX_IMAGE", "nginx:stable-alpine", "nginx"),
        ]:
            run("docker", "pull", "--platform", "linux/amd64", base)
            refs[key] = f"gasn-transfer/{component}:{release}"
            run("docker", "tag", base, refs[key])
        with tarfile.open(destination / "source.tar.gz", "w:gz") as archive:
            for name in names:
                archive.add(snapshot / name, arcname=name, recursive=False)
        for name in [".env.lan.example", "LAN_DEPLOYMENT.md", "REDOS_TRANSFER.md",
                     "deploy/lan/nginx.conf.template", "deploy/lan/prepare_env.py",
                     "deploy/lan/verify_bundle.py", "deploy/lan/load.sh", "deploy/lan/start.sh"]:
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(snapshot / name, target)
        compose = (snapshot / "compose.lan.yaml").read_text(encoding="utf-8")
        build = "  build:\n    context: .\n    dockerfile: deploy/lan/Dockerfile\n"
        if compose.count(build) != 1:
            raise SystemExit("Unexpected Compose build configuration")
        (destination / "compose.lan.yaml").write_text(compose.replace(build, ""), encoding="utf-8", newline="\n")
    (destination / "images.env").write_text("".join(f"{key}={value}\n" for key, value in refs.items()), encoding="utf-8", newline="\n")
    images = []
    for ref in refs.values():
        record = json.loads(output("docker", "image", "inspect", ref))[0]
        if record["Os"] != "linux" or record["Architecture"] != "amd64":
            raise SystemExit(f"Wrong image platform: {ref}")
        images.append({"ref": ref, "id": record["Id"], "repo_digests": record.get("RepoDigests", [])})
    run("docker", "save", "--output", str(destination / "images.tar"), *refs.values())
    # Classic Docker exposes config digest as Id; containerd may expose the index digest.
    with tarfile.open(destination / "images.tar") as archive:
        entries = json.load(archive.extractfile("manifest.json"))
        for image in images:
            entry = next(item for item in entries if image["ref"] in item.get("RepoTags", []))
            config = archive.extractfile(entry["Config"]).read()
            image["config_digest"] = "sha256:" + hashlib.sha256(config).hexdigest()
    files = {path.relative_to(destination).as_posix(): sha256(path)
             for path in sorted(destination.rglob("*")) if path.is_file()}
    manifest = {"release": release, "platform": "linux/amd64", "git_revision": revision,
                "working_tree_modified": bool(output("git", "status", "--porcelain")),
                "source_sha256": source_hash, "images": images, "files": files}
    (destination / "release.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    files["release.json"] = sha256(destination / "release.json")
    (destination / "SHA256SUMS").write_text("".join(f"{digest}  {name}\n" for name, digest in sorted(files.items())), encoding="utf-8", newline="\n")
    run(sys.executable, str(destination / "deploy/lan/verify_bundle.py"))
    # A missing COMPLETE means the directory must not be used for deployment.
    (destination / "COMPLETE").write_text(release + "\n", encoding="utf-8")
    print(f"Offline release ready: {destination}")


if __name__ == "__main__":
    main()

"""Exercise a real offline release in an isolated disposable Compose project."""
import argparse
import http.cookiejar
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("release", type=Path)
    parser.add_argument("--port", type=int, default=18085)
    parser.add_argument("--bash", help="Run the actual Bash launchers (Git Bash on Windows)")
    args = parser.parse_args()
    root = args.release.resolve()
    project = "gasn-transfer-check-" + secrets.token_hex(4)
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("DJANGO_", "POSTGRES_", "GASN_", "COMPOSE_"))}
    manifest = json.loads((root / "release.json").read_text(encoding="utf-8"))
    checks = []

    def run(command, **kwargs):
        return subprocess.run(command, env=env, check=True, **kwargs)

    with tempfile.TemporaryDirectory(prefix="gasn-release-test-") as temporary:
        if args.bash:
            runtime = Path(temporary) / "release"
            shutil.copytree(root, runtime)
            root = runtime
            if os.name == "nt":
                shim = Path(temporary) / "bin"
                shim.mkdir()
                (shim / "python3").write_text(
                    "#!/bin/sh\nexec '" + Path(sys.executable).as_posix() + "' \"$@\"\n", encoding="utf-8")
                env["PATH"] = str(shim) + os.pathsep + env["PATH"]
        settings = root / ".env.lan" if args.bash else Path(temporary) / "test.env"
        if args.bash:
            run([args.bash, str(root / "deploy/lan/load.sh")])
            checks.append("actual Bash load.sh including fresh secret generation")
        else:
            run([sys.executable, str(root / "deploy/lan/prepare_env.py"), str(settings)])
        content = settings.read_text(encoding="utf-8").replace("10.23.0.12", "127.0.0.1")
        settings.write_text(content + f"\nGASN_HTTP_PORT={args.port}\n", encoding="utf-8")
        dc = ["docker", "compose", "--env-file", str(settings), "--env-file", str(root / "images.env"),
              "-p", project, "-f", str(root / "compose.lan.yaml")]

        def compose(*parts, **kwargs):
            return run(dc + list(parts), **kwargs)

        run([sys.executable, str(root / "deploy/lan/verify_bundle.py")])
        # Drop only the three unique release tags, then prove they can be loaded back.
        for image in manifest["images"]:
            run(["docker", "image", "rm", image["ref"]], stdout=subprocess.DEVNULL)
        run(["docker", "load", "--input", str(root / "images.tar")])
        run([sys.executable, str(root / "deploy/lan/verify_bundle.py"), "--images"])
        checks.append("archive load and image identity/platform")
        compose("config", "--quiet")
        config = json.loads(compose("config", "--format", "json", capture_output=True, text=True).stdout)
        assert not any("build" in service for service in config["services"].values())
        assert not config["services"]["db"].get("ports") and not config["services"]["web"].get("ports")
        assert config["services"]["proxy"]["ports"][0]["host_ip"] == "127.0.0.1"
        assert config["networks"]["backend"]["internal"]
        bind = next(m for m in config["services"]["proxy"]["volumes"] if m["type"] == "bind")
        assert bind["read_only"] and bind["bind"]["selinux"] == "Z"
        if args.bash:
            run([args.bash, str(root / "deploy/lan/start.sh"), "--test-project", project])
            # A second first-install attempt must refuse existing containers/data.
            repeat = subprocess.run([args.bash, str(root / "deploy/lan/start.sh"), "--test-project", project],
                                    env=env, capture_output=True, text=True)
            assert repeat.returncode != 0 and "Existing containers found" in repeat.stderr
            checks.append("actual Bash start.sh and refusal to reinitialize existing installation")
        else:
            compose("up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "240")
        checks.append("offline init/migrations/collectstatic/health and isolated network")
        # Run the existing application suite on disposable PostgreSQL inside the shipped app.
        compose("exec", "-T", "web", "env", "DJANGO_SETTINGS_MODULE=config.settings",
                "python", "manage.py", "test", "--noinput")
        checks.append("complete Django suite on PostgreSQL in shipped image")
        compose("exec", "-T", "web", "bash", "-n", "deploy/lan/load.sh")
        compose("exec", "-T", "web", "bash", "-n", "deploy/lan/start.sh")
        compose("exec", "-T", "proxy", "nginx", "-t")
        compose("exec", "-T", "web", "python", "-c",
                "import os,pathlib; assert os.getuid()==10001; assert not pathlib.Path('/app/.env').exists(); assert not pathlib.Path('/app/.env.lan').exists()")
        checks.append("nginx config, Bash syntax, nonroot app and secret exclusion")
        password = secrets.token_urlsafe(24)
        seed = """
import json,sys
from django.contrib.auth import get_user_model
from django.urls import reverse
from core.models import ConstructionObject,District
from inspections.models import Inspection
from inspections.act_pdf import party_options
data=json.load(sys.stdin)
get_user_model().objects.create_superuser('release-check',password=data['password'])
d=District.objects.create(name='Проверочный район')
o=ConstructionObject.objects.create(name='Локальная проверка переноса',district=d)
i=Inspection.objects.create(object=o,number=1,form='onsite')
party=party_options(i,[])[0]
print(json.dumps({'object':reverse('workplace:object',args=[o.pk]),'pdf':reverse('workplace:act_pdf',args=[i.pk,'act',party.key])}))
"""
        result = compose("exec", "-T", "web", "python", "manage.py", "shell", "-c", seed,
                         input=json.dumps({"password": password}), capture_output=True, text=True)
        urls = json.loads(result.stdout.strip().splitlines()[-1])
        base = f"http://127.0.0.1:{args.port}"
        jar = http.cookiejar.CookieJar()
        browser = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

        def get(path):
            with browser.open(base + path, timeout=30) as response:
                return response.status, response.read(), response.geturl()

        assert get("/healthz/")[0] == 200
        assert get("/static/admin/css/base.css")[0] == 200
        assert "/login/" in get(urls["object"])[2]
        get("/login/")
        csrf = next(cookie.value for cookie in jar if cookie.name == "csrftoken")
        data = urllib.parse.urlencode({"username": "release-check", "password": password,
                                      "csrfmiddlewaretoken": csrf}).encode()
        with browser.open(urllib.request.Request(base + "/login/", data=data,
                          headers={"Referer": base + "/login/"}), timeout=30) as response:
            assert response.status == 200 and "/login/" not in response.geturl()
        assert "Локальная проверка переноса".encode() in get(urls["object"])[1]
        assert get(urls["pdf"])[1].startswith(b"%PDF-")
        checks.append("HTTP nginx: health, static, login/CSRF, object and PDF")
        compose("stop", "db")
        try:
            get("/healthz/")
            raise AssertionError("Expected 503 while database is stopped")
        except urllib.error.HTTPError as error:
            assert error.code == 503
        compose("start", "db")
        for attempt in range(30):
            try:
                if get("/healthz/")[0] == 200:
                    break
            except urllib.error.HTTPError:
                time.sleep(1)
        else:
            raise AssertionError("Database did not recover")
        compose("restart", "web", "proxy")
        for attempt in range(30):
            try:
                if get("/healthz/")[0] == 200:
                    break
            except (urllib.error.URLError, ConnectionError):
                time.sleep(1)
        assert get(urls["pdf"])[1].startswith(b"%PDF-")
        checks.append("database outage 503/recovery 200 and persistence across restart")
        # This command can only address the randomly named project constructed above.
        assert project.startswith("gasn-transfer-check-")
        compose("down", "--volumes")
    report = {"release": manifest["release"], "project": project, "checks": checks,
              "limitations": ["No RED OS SELinux Enforcing host available", "No fresh legacy snapshot imported",
                              "Host engine: Docker Desktop Linux, not the office server"]}
    report_path = args.release.resolve().parent / (args.release.name + "-validation.json")
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Validation passed: {report_path}")


if __name__ == "__main__":
    main()

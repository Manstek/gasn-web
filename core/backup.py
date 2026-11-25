"""Локальная резервная копия Docker PostgreSQL и файлов приложения."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from uuid import uuid4

import psycopg
from psycopg import sql
from django.conf import settings
from django.core.management.base import CommandError
from django.db import connection


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def run(args, **kwargs):
    result = subprocess.run(args, stderr=subprocess.PIPE, **kwargs)
    if result.returncode:
        raise CommandError(result.stderr.decode("utf8", errors="replace")[-2000:])
    return result


def db_connect(name=None):
    params = connection.get_connection_params()
    if name:
        params["dbname"] = name
    return psycopg.connect(**params, autocommit=True)


def snapshot(conn):
    result = {"tables": {}, "sequences": {}}
    with conn.cursor() as cur:
        cur.execute("SET TIME ZONE 'UTC'")
        cur.execute("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")
        for (table,) in cur.fetchall():
            cur.execute(sql.SQL("SELECT count(*),md5(coalesce(string_agg(md5(to_jsonb(t)::text),'' ORDER BY md5(to_jsonb(t)::text)),'')) FROM {} AS t").format(sql.Identifier("public",table)))
            n,checksum=cur.fetchone();result["tables"][table]={"rows":n,"checksum":checksum}
        cur.execute("SELECT sequencename FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename")
        for (sequence,) in cur.fetchall():
            cur.execute(sql.SQL("SELECT last_value,is_called FROM {}").format(sql.Identifier("public",sequence)))
            result["sequences"][sequence]=list(cur.fetchone())
    return result


def container_id(conn):
    cid=run(["docker","compose","ps","-q","db"],cwd=settings.BASE_DIR,stdout=subprocess.PIPE).stdout.decode().strip()
    if not cid or len(cid.splitlines())!=1:
        raise CommandError("Нужен один запущенный контейнер docker compose db")
    with conn.cursor() as cur:
        cur.execute("SELECT system_identifier::text FROM pg_control_system()")
        expected=cur.fetchone()[0]
    actual=run(["docker","exec",cid,"psql","-U",settings.DATABASES["default"]["USER"],"-d",settings.DATABASES["default"]["NAME"],"-Atc","SELECT system_identifier::text FROM pg_control_system()"],stdout=subprocess.PIPE).stdout.decode().strip()
    if actual!=expected:
        raise CommandError("Django и контейнер db подключены к разным кластерам PostgreSQL")
    return cid


def safe_file(root, relative):
    rel=Path(relative)
    if rel.is_absolute() or ".." in rel.parts or "\\" in relative or ":" in relative:
        raise CommandError("Недопустимый путь в manifest")
    target=root/rel
    if not target.resolve().is_relative_to(root.resolve()) or target.is_symlink():
        raise CommandError("Путь выходит из резервной копии")
    return target


def verify_files(root, manifest):
    for name,info in manifest["files"].items():
        p=safe_file(root,name)
        if not p.is_file() or p.stat().st_size!=info["size"] or digest(p)!=info["sha256"]:
            raise CommandError(f"Повреждён или отсутствует файл: {name}")


def copy_assets(source, destination, files, label):
    source=Path(source).resolve()
    if not source.exists():
        return
    if destination.resolve().is_relative_to(source) or source.is_relative_to(destination.resolve()):
        raise CommandError("Резервную копию нельзя поместить внутрь копируемого каталога")
    for p in sorted(source.rglob("*")):
        if p.is_symlink():
            raise CommandError(f"Символьная ссылка не поддерживается: {p}")
        if p.is_file():
            rel=p.relative_to(source);target=destination/rel;target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(p,target)
            files[f"{label}/{rel.as_posix()}"]={"size":target.stat().st_size,"sha256":digest(target)}


def create_backup(destination, progress=print):
    root=Path(destination).resolve()
    if root.is_relative_to(Path(settings.BASE_DIR).resolve()):
        raise CommandError("Выберите каталог резервной копии вне проекта, чтобы секреты и данные не попали в Git")
    root.mkdir(parents=True,exist_ok=False)
    manifest={"version":1,"created_at":datetime.now(timezone.utc).isoformat(),"files":{}}
    with db_connect() as conn:
        cid=container_id(conn);before=snapshot(conn)
        progress("Создание PostgreSQL dump…")
        with (root/"database.dump").open("wb") as handle:
            run(["docker","exec",cid,"pg_dump","-U",settings.DATABASES["default"]["USER"],"-d",settings.DATABASES["default"]["NAME"],"-Fc","--no-owner","--no-acl"],stdout=handle)
        progress("Копирование фото, media и отчётов…")
        for label,source in [("photo_store",settings.PHOTO_ROOT),("media",settings.MEDIA_ROOT),("import_reports",settings.BASE_DIR/"import_reports")]:
            copy_assets(source,root/label,manifest["files"],label)
        # Настройки нужны для восстановления SECRET_KEY; копия остаётся локальной.
        env=settings.BASE_DIR/".env"
        if env.exists():
            shutil.copy2(env,root/"config.env")
            manifest["files"]["config.env"]={"size":env.stat().st_size,"sha256":digest(root/"config.env")}
        if before!=snapshot(conn):
            raise CommandError("Во время копирования база изменилась. Остановите запись и создайте новую копию; текущая не завершена.")
    manifest["database"]=before
    manifest["files"]["database.dump"]={"size":(root/"database.dump").stat().st_size,"sha256":digest(root/"database.dump")}
    from photos.models import Photo
    for photo in Photo.objects.iterator():
        key=f"photo_store/{photo.sha256[:2]}/{photo.sha256}.{photo.format}"
        if manifest["files"].get(key)!={"size":photo.size,"sha256":photo.sha256}:
            raise CommandError(f"Файл фотографии {photo.pk} не совпал с базой")
    (root/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf8")
    return manifest


@contextmanager
def restored_database(cid):
    name="gasn_restore_check_"+uuid4().hex
    if name==settings.DATABASES["default"]["NAME"]:
        raise CommandError("Нельзя восстанавливать поверх рабочей базы")
    with db_connect() as owner:
        owner.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
        try:
            yield name
        finally:
            owner.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))


def verify_backup(source, progress=print):
    root=Path(source).resolve()
    manifest=json.loads((root/"manifest.json").read_text(encoding="utf8"))
    if manifest.get("version")!=1 or "database.dump" not in manifest.get("files",{}):
        raise CommandError("Неподдерживаемая или незавершённая резервная копия")
    progress("Проверка SHA-256 всех файлов…");verify_files(root,manifest)
    with db_connect() as conn:
        cid=container_id(conn)
    with restored_database(cid) as name:
        progress("Восстановление в отдельную временную базу…")
        with (root/"database.dump").open("rb") as handle:
            run(["docker","exec","-i",cid,"pg_restore","-U",settings.DATABASES["default"]["USER"],"-d",name,"--exit-on-error","--no-owner","--no-acl"],stdin=handle,stdout=subprocess.DEVNULL)
        with db_connect(name) as restored:
            actual=snapshot(restored)
        if actual!=manifest["database"]:
            raise CommandError("После восстановления отличаются содержимое таблиц или последовательности")
    result={"verified_at":datetime.now(timezone.utc).isoformat(),"files":len(manifest["files"]),"tables":len(actual["tables"]),"rows":sum(t["rows"] for t in actual["tables"].values()),"temporary_database_removed":True}
    (root/"verification.json").write_text(json.dumps(result,indent=2),encoding="utf8")
    return result

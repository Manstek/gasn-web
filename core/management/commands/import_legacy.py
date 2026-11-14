"""Атомарный импорт выбранной очереди из распакованного снимка SQL Server."""
import json
from pathlib import Path
from datetime import datetime, timezone

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import DatabaseError, connection, transaction

from core.legacy.correspondence import CorrespondenceImporter
from core.legacy.importer import Importer
from core.legacy.inspections import InspectionImporter
from core.legacy.photos import PhotoImporter
from core.legacy.reader import Dump, LegacyError
from core.legacy.registries import RegistryImporter


STAGES = {
    "core": Importer, "inspections": InspectionImporter, "registries": RegistryImporter,
    "correspondence": CorrespondenceImporter,
    "photos": PhotoImporter,
}


class Command(BaseCommand):
    help = "Импорт дампа ГАСН по этапам: объекты, проверки, журналы, переписка и фотографии."

    def add_arguments(self, parser):
        parser.add_argument("--dump-dir", type=Path, default=settings.LEGACY_DUMP_DIR)
        parser.add_argument("--stage", choices=tuple(STAGES), default="core")
        parser.add_argument("--dry-run", action="store_true", help="Выполнить импорт и откатить транзакцию.")
        parser.add_argument("--report", type=Path, help="Путь JSON-отчёта (не внутри исходного дампа).")
        parser.add_argument("--inspector-map", type=Path,
                            help="JSON: исходный текст → точное ФИО/алиас справочника или null.")

    def handle(self, *args, **options):
        dump_dir = options["dump_dir"].resolve()
        report_path = options["report"]
        if report_path is None:
            report_dir = settings.BASE_DIR / "import_reports"
            report_dir.mkdir(exist_ok=True)
            report_path = report_dir / (options["stage"] + datetime.now(timezone.utc).strftime("-%Y%m%dT%H%M%S-%fZ") + ".json")
        if report_path:
            report_path = report_path.resolve()
            if report_path == dump_dir or dump_dir in report_path.parents:
                raise CommandError("Отчёт нельзя записывать внутрь исходного дампа.")
            if report_path.exists():
                raise CommandError(f"Отчёт уже существует: {report_path}. Укажите новый путь.")
            if not report_path.parent.is_dir():
                raise CommandError(f"Каталог отчёта не существует: {report_path.parent}")
        mapping = {}
        if options["inspector_map"]:
            try:
                mapping = json.loads(options["inspector_map"].read_text(encoding="utf-8-sig"))
            except (OSError, ValueError) as exc:
                raise CommandError(f"Не удалось прочитать inspector-map: {exc}") from exc
            if not isinstance(mapping, dict) or any(not isinstance(k, str) or (v is not None and not isinstance(v, str))
                                                    for k, v in mapping.items()):
                raise CommandError("inspector-map должен содержать строки или null в значениях.")
        importer = None
        report = {"stage": options["stage"], "started_at": datetime.now(timezone.utc).isoformat(),
                  "dump_dir": str(dump_dir), "dry_run": options["dry_run"], "status": "failed"}
        try:
            dump = Dump(dump_dir)
            self.stdout.write(f"Очередь импорта: {options['stage']}")
            with transaction.atomic():
                if connection.vendor == "postgresql":
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT pg_try_advisory_xact_lock(%s)", [724192086])
                        if not cursor.fetchone()[0]:
                            raise LegacyError("Другой import_legacy уже выполняется в этой базе.")
                importer_class = STAGES[options["stage"]]
                stage_options = {"dry_run": options["dry_run"]} if importer_class is PhotoImporter else {}
                importer = importer_class(dump, inspector_map=mapping,
                                    progress=self.progress if options["verbosity"] else None, **stage_options)
                report.update(importer.run())
                if options["dry_run"]:
                    transaction.set_rollback(True)
            report["status"] = "rolled_back" if options["dry_run"] else "committed"
        except (LegacyError, OSError, UnicodeError, DatabaseError) as exc:
            report["error"] = str(exc)
            if importer:
                report["tables"] = dict(importer.counts)
                report["events"] = importer.events
            self.write_report(report_path, report)
            raise CommandError(str(exc)) from exc
        self.write_report(report_path, report)
        self.stdout.write(f"Отчёт: {report_path}")
        for table, counts in report["tables"].items():
            self.stdout.write(f"{table}: " + ", ".join(f"{k}={v}" for k, v in counts.items()))
        self.stdout.write(f"Событий в отчёте: {len(report['events'])}. "
                          + ("Проверка завершена, строки БД не сохранены." if options["dry_run"] else "Импорт сохранён."))

    def progress(self, message):
        self.stdout.write(message)
        self.stdout.flush()

    def write_report(self, path, report):
        if path:
            report["finished_at"] = datetime.now(timezone.utc).isoformat()
            try:
                with path.open("x", encoding="utf-8") as handle:
                    json.dump(report, handle, ensure_ascii=False, indent=2)
                    handle.write("\n")
            except OSError as exc:
                raise CommandError(f"Статус БД: {report['status']}. Не удалось сохранить отчёт: {exc}") from exc

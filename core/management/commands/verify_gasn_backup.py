from django.core.management.base import BaseCommand, CommandError
import psycopg
from core.backup import verify_backup


class Command(BaseCommand):
    help = "Проверить файлы и восстановление в отдельную временную базу."

    def add_arguments(self, parser):
        parser.add_argument("directory")

    def handle(self, *args, **options):
        try:
            verify_backup(options["directory"], self.stdout.write)
        except (OSError, ValueError, psycopg.Error) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS("Готово: " + str(options["directory"])))

from django.core.management.base import BaseCommand, CommandError
import psycopg
from core.backup import create_backup


class Command(BaseCommand):
    help = "Создать локальную копию PostgreSQL, фотографий и файлов."

    def add_arguments(self, parser):
        parser.add_argument("directory")

    def handle(self, *args, **options):
        try:
            create_backup(options["directory"], self.stdout.write)
        except (OSError, ValueError, psycopg.Error) as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(self.style.SUCCESS("Готово: " + str(options["directory"])))

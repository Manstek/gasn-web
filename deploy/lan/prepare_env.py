"""Создать отдельные серверные секреты локально, без вывода и перезаписи файлов."""
import argparse
import os
from pathlib import Path
import secrets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", nargs="?", default=".env.lan")
    args = parser.parse_args()
    template = Path(__file__).resolve().parents[2] / ".env.lan.example"
    content = template.read_text(encoding="utf-8")
    content = content.replace("CHANGE_ME_GENERATE_A_NEW_RANDOM_SECRET", secrets.token_urlsafe(64))
    content = content.replace("CHANGE_ME_GENERATE_A_NEW_RANDOM_PASSWORD", secrets.token_urlsafe(32))
    path = Path(args.destination)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        parser.error("Файл уже существует; для нового комплекта выберите другое имя")
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)
    print(f"Создан {path}. Секреты не выводятся. Проверьте адрес и имена сервера.")


if __name__ == "__main__":
    main()

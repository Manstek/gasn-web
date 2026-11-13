"""Строгий читатель формата bcp, описанного в from_vm/README.md."""
import hashlib
import json
import re
from pathlib import Path


class LegacyError(ValueError):
    pass


def text(value):
    return (value or "").strip()


def normalized(value):
    return " ".join(text(value).casefold().replace("ё", "е").split())


def district_key(value):
    return normalized(value).replace("г. ", "г.")


def json_key(*parts):
    return json.dumps(parts, ensure_ascii=False, separators=(",", ":"))


def fingerprint(row):
    value = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


class Dump:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.tables = {}
        self.cache = {}
        for path in sorted((self.root / "data").glob("T*.cols")):
            lines = path.read_text(encoding="utf-16").splitlines()
            if not lines:
                raise LegacyError(f"Пустое описание таблицы: {path}")
            table = lines[0].removeprefix("dbo.")
            columns = [c for c in lines[1:] if c]
            if not columns or len(columns) != len(set(columns)) or table in self.tables:
                raise LegacyError(f"Некорректное/повторное описание таблицы: {path}")
            self.tables[table] = (path, columns)
        if not self.tables:
            raise LegacyError(f"Не найдены data/T*.cols в {self.root}")

    def rows(self, table, *, nul_columns=()):
        cache_key = (table, nul_columns) if nul_columns else table
        if cache_key in self.cache:
            return self.cache[cache_key]
        if table not in self.tables:
            raise LegacyError(f"В дампе нет таблицы {table}")
        descriptor, columns = self.tables[table]
        parts = sorted(descriptor.parent.glob(descriptor.stem + "_*.dat"))
        if not parts:
            raise LegacyError(f"Нет частей данных для {table}")
        numbers = [re.fullmatch(re.escape(descriptor.stem) + r"_(\d+)\.dat", p.name) for p in parts]
        if not all(numbers):
            raise LegacyError(f"Некорректные имена частей данных для {table}")
        numbered = sorted((int(match[1]), part) for match, part in zip(numbers, parts))
        if [n for n, _ in numbered] != list(range(1, len(parts) + 1)):
            raise LegacyError(f"Пропущены или повторены номера частей данных для {table}")
        rows = []
        for _, part in numbered:
            # newline='' обязателен: перевод строк — часть разделителя записей.
            with part.open(encoding="utf-16", newline="") as handle:
                raw = handle.read()
            if raw and not raw.endswith("|$|\r\n"):
                raise LegacyError(f"{part.name}: нет завершающего разделителя записи")
            records = raw.split("|$|\r\n")[:-1] if raw else []
            log = part.with_suffix(".log")
            if log.exists():
                # Служебные строки журнала bcp на английском; содержимое таблицы не читается из лога.
                counts = re.findall(r"(?m)^\s*(\d+) rows copied\.\s*$",
                                    log.read_text(encoding="utf-8-sig", errors="replace"))
                if len(counts) != 1 or int(counts[0]) != len(records):
                    raise LegacyError(f"{part.name}: число строк не совпало с итогом журнала bcp")
            for number, record in enumerate(records, 1):
                values = record.split("|^|")
                if len(values) != len(columns):
                    raise LegacyError(f"{part.name}, строка {number}: ожидалось {len(columns)} полей, "
                                      f"получено {len(values)}")
                if any("\0" in v and v != "\0" and column not in nul_columns
                       for column, v in zip(columns, values)):
                    raise LegacyError(f"{part.name}, строка {number}: NUL внутри значения")
                rows.append(dict(zip(columns, [None if v == "" else "" if v == "\0" else v
                                                for v in values])))
        self.cache[cache_key] = rows
        return rows

    def keyed(self, table, key, *, nul_columns=()):
        seen = set()
        for row in self.rows(table, nul_columns=nul_columns):
            value = key(row)
            if len(value) > 500:
                raise LegacyError(f"{table}: слишком длинный исходный ключ")
            if value in seen:
                raise LegacyError(f"{table}: повтор исходного ключа {value}")
            seen.add(value)
            yield value, row

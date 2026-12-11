"""Справочники, организации и объекты строительства.

Соответствие старым таблицам базы gasn — в SCHEMA.md, раздел 3.
"""
from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.db import models

from .construction_classes import ConstructionClass, construction_class_for


class LegacySource(models.TextChoices):
    MAIN = "main", "Основная база"
    JS = "js", "Таблицы …ЖС"


class LegacyRecord(models.Model):
    """Соответствие каждой исходной строки результату, в том числе после слияния.

    Несколько строк могут указывать на один объект. Оригинал нужен для сверки
    и обнаружения изменившегося снимка при повторном запуске импорта.
    """

    table = models.CharField("исходная таблица", max_length=100)
    key = models.CharField("исходный ключ (JSON)", max_length=500)
    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT)
    object_id = models.PositiveBigIntegerField()
    target = GenericForeignKey("content_type", "object_id")
    source_data = models.JSONField("исходная строка")
    fingerprint = models.CharField("SHA-256 строки", max_length=64)
    needs_review = models.BooleanField("нужна проверка", default=False)
    imported_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "соответствие старой записи"
        verbose_name_plural = "соответствия старых записей"
        constraints = [models.UniqueConstraint(fields=["table", "key"], name="uniq_legacy_table_key")]
        indexes = [models.Index(fields=["content_type", "object_id"], name="legacy_target_idx")]

    def __str__(self):
        return f"{self.table}: {self.key}"


class LegacySkip(models.Model):
    """Исходные строки, осознанно не перенесённые по правилам миграции."""

    table = models.CharField("исходная таблица", max_length=100)
    key = models.CharField("исходный ключ (JSON)", max_length=500)
    source_data = models.JSONField("исходная строка")
    fingerprint = models.CharField("SHA-256 строки", max_length=64)
    reason = models.CharField("причина пропуска", max_length=100)
    imported_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "пропущенная старая запись"
        verbose_name_plural = "пропущенные старые записи"
        constraints = [models.UniqueConstraint(fields=["table", "key"], name="uniq_legacy_skip_table_key")]

    def __str__(self):
        return f"{self.table}: {self.key} ({self.reason})"


class LegacyMixin(models.Model):
    """Откуда запись пришла при переносе из старой базы — для сверки и повторного импорта."""

    legacy_source = models.CharField("источник", max_length=8, choices=LegacySource.choices, blank=True)
    legacy_key = models.CharField("старый ключ", max_length=200, blank=True, db_index=True)
    legacy_extra = models.JSONField("прочие поля старой базы", default=dict, blank=True)

    class Meta:
        abstract = True


class District(models.Model):
    """Район (таблица Районы)."""

    name = models.CharField("название", max_length=150, unique=True)
    legacy_code = models.IntegerField("код в старой базе", null=True, blank=True)

    class Meta:
        verbose_name = "район"
        verbose_name_plural = "районы"
        ordering = ["name"]

    def __str__(self):
        return self.name


class Department(models.Model):
    """Отдел инспекции (Объекты.КодОтдела: 1 — жилищного, 2 — промышленного, 3 — гражданского, 4 — специального назначения)."""

    code = models.PositiveSmallIntegerField("код", unique=True)
    name = models.CharField("название", max_length=150)

    class Meta:
        verbose_name = "отдел"
        verbose_name_plural = "отделы"
        ordering = ["code"]

    def __str__(self):
        return self.name


class Inspector(LegacyMixin):
    """Инспектор (таблицы Исполнители + Исполнители1). Падежные формы нужны для печатных форм."""

    full_name = models.CharField("ФИО", max_length=150)
    short_name = models.CharField("фамилия (кратко)", max_length=50, blank=True, db_index=True)
    name_with_initials = models.CharField("фамилия с инициалами", max_length=150, blank=True)
    name_dative = models.CharField("ФИО в дательном падеже", max_length=150, blank=True)
    name_genitive = models.CharField("ФИО в родительном падеже", max_length=150, blank=True)
    name_prepositional = models.CharField("ФИО в предложном падеже", max_length=150, blank=True)
    name_possessive = models.CharField("ФИО «чьи»", max_length=150, blank=True)
    position = models.CharField("должность", max_length=150, blank=True)
    position_full = models.CharField("должность полностью", max_length=150, blank=True)
    position_in_act = models.CharField("должность для акта", max_length=150, blank=True)
    position_dative = models.CharField("должность в дательном падеже", max_length=150, blank=True)
    position_genitive = models.CharField("должность в родительном падеже", max_length=150, blank=True)
    position_prepositional = models.CharField("должность в предложном падеже", max_length=150, blank=True)
    phone = models.CharField("телефон", max_length=150, blank=True)
    department = models.ForeignKey(Department, verbose_name="отдел", on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="inspectors")
    user = models.OneToOneField(settings.AUTH_USER_MODEL, verbose_name="пользователь", on_delete=models.SET_NULL,
                                null=True, blank=True, related_name="inspector")
    is_active = models.BooleanField("работает", default=True,
                                    help_text="Уволенных не удаляем, а снимаем отметку — старые акты остаются связанными.")

    class Meta:
        verbose_name = "инспектор"
        verbose_name_plural = "инспекторы"
        ordering = ["-is_active", "full_name"]

    def __str__(self):
        return self.full_name


class Organization(LegacyMixin):
    """Организация — застройщик, заказчик, подрядчик или проектировщик (таблица Организации)."""

    short_name = models.CharField("краткое наименование", max_length=255)
    full_name = models.CharField("полное наименование", max_length=1000, blank=True)
    full_name_dative = models.CharField("полное наименование в дательном падеже", max_length=4000, blank=True)
    name_genitive = models.CharField("наименование в родительном падеже", max_length=200, blank=True)
    inn = models.CharField("ИНН", max_length=20, blank=True, db_index=True)
    ogrn = models.CharField("ОГРН", max_length=250, blank=True)
    registration_number = models.CharField("номер регистрации юрлица", max_length=50, blank=True)
    legal_address = models.CharField("адрес регистрации", max_length=250, blank=True)
    postal_code = models.CharField("почтовый индекс", max_length=20, blank=True)
    postal_address = models.CharField("почтовый адрес", max_length=255, blank=True)
    other_addresses = models.CharField("прочие адреса", max_length=150, blank=True)
    email = models.CharField("электронная почта", max_length=150, blank=True)

    head_last_name = models.CharField("руководитель: фамилия", max_length=100, blank=True)
    head_first_name = models.CharField("руководитель: имя", max_length=100, blank=True)
    head_middle_name = models.CharField("руководитель: отчество", max_length=100, blank=True)
    head_position = models.CharField("должность руководителя", max_length=150, blank=True)
    head_position_dative = models.CharField("должность руководителя в дательном падеже", max_length=150, blank=True)
    head_name_dative = models.CharField("руководитель в дательном падеже", max_length=50, blank=True)
    head_phone = models.CharField("телефон руководителя", max_length=50, blank=True)
    phones = models.CharField("другие телефоны", max_length=800, blank=True)
    fax = models.CharField("факс", max_length=255, blank=True)
    greeting = models.CharField("обращение в письмах («Уважаемый …»)", max_length=200, blank=True)
    bank_details = models.CharField("банковские реквизиты", max_length=300, blank=True)

    license_number = models.CharField("номер лицензии / свидетельства", max_length=255, blank=True)
    license_issued_at = models.DateField("дата выдачи лицензии", null=True, blank=True)
    certificate_issued_by = models.CharField("свидетельство выдано", max_length=200, blank=True)
    sro_name = models.CharField("СРО", max_length=500, blank=True)
    sro_email = models.CharField("эл. адрес СРО", max_length=500, blank=True)
    msp_status = models.CharField("субъект МСП", max_length=50, blank=True)

    is_developer = models.BooleanField("застройщик", default=False)
    is_customer = models.BooleanField("заказчик", default=False)
    is_contractor = models.BooleanField("подрядчик", default=False)
    is_designer = models.BooleanField("проектировщик", default=False)
    activity_raw = models.CharField("вид деятельности (как в старой базе)", max_length=255, blank=True)
    flag = models.BooleanField("отметка", default=False)

    class Meta:
        verbose_name = "организация"
        verbose_name_plural = "организации"
        ordering = ["short_name"]

    def __str__(self):
        return self.short_name


class OrganizationRepresentative(models.Model):
    """Представитель организации (Организации.Представит1..3 / ТелПредстав1..3)."""

    organization = models.ForeignKey(Organization, on_delete=models.CASCADE, related_name="representatives")
    full_name = models.CharField("ФИО", max_length=100)
    phone = models.CharField("телефон", max_length=50, blank=True)

    class Meta:
        verbose_name = "представитель"
        verbose_name_plural = "представители"

    def __str__(self):
        return self.full_name


class ConstructionKind(models.Model):
    """Вид строительства (таблица Классификатор): жилищное, промышленное, коммунальное…"""

    name = models.CharField("название", max_length=100, unique=True)
    legacy_code = models.IntegerField("код в старой базе", null=True, blank=True)

    class Meta:
        verbose_name = "вид строительства"
        verbose_name_plural = "виды строительства"
        ordering = ["name"]

    def __str__(self):
        return self.name


class WorkType(models.TextChoices):
    CONSTRUCTION = "construction", "строительство"
    RECONSTRUCTION = "reconstruction", "реконструкция"
    OVERHAUL = "overhaul", "капитальный ремонт"
    OTHER = "other", "другое"


class RiskCategory(models.TextChoices):
    HIGH = "high", "высокий риск"
    SIGNIFICANT = "significant", "значительный риск"
    MODERATE = "moderate", "умеренный риск"


class ConstructionObject(LegacyMixin):
    """Объект капитального строительства (таблица Объекты; в старой базе ключ — пара Код + Район)."""

    legacy_code = models.IntegerField("код в старой базе", null=True, blank=True)
    district = models.ForeignKey(District, verbose_name="район", on_delete=models.PROTECT, related_name="construction_objects")
    name = models.TextField("наименование объекта")
    address = models.CharField("адрес", max_length=600, blank=True)
    residential_area = models.CharField("жилой район / микрорайон", max_length=150, blank=True)
    okrug = models.CharField("округ", max_length=50, blank=True)
    cadastral_number = models.CharField("кадастровый номер", max_length=500, blank=True)

    kind = models.ForeignKey(ConstructionKind, verbose_name="вид строительства", on_delete=models.SET_NULL,
                             null=True, blank=True, related_name="construction_objects")
    construction_class = models.CharField("вид строительства", max_length=20, choices=ConstructionClass.choices, blank=True)
    work_type = models.CharField("вид работ", max_length=20, choices=WorkType.choices, blank=True)
    work_type_raw = models.CharField("вид работ (как в старой базе)", max_length=100, blank=True)
    financing = models.CharField("финансирование", max_length=50, blank=True)
    ownership = models.CharField("вид собственности", max_length=200, blank=True)
    risk_category = models.CharField("категория риска", max_length=20, choices=RiskCategory.choices, blank=True)

    department = models.ForeignKey(Department, verbose_name="отдел", on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="construction_objects")
    inspector = models.ForeignKey(Inspector, verbose_name="инспектор", on_delete=models.SET_NULL,
                                  null=True, blank=True, related_name="construction_objects")

    developer = models.ForeignKey(Organization, verbose_name="застройщик", on_delete=models.SET_NULL,
                                  null=True, blank=True, related_name="objects_as_developer")
    customer = models.ForeignKey(Organization, verbose_name="заказчик", on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="objects_as_customer")
    contractor = models.ForeignKey(Organization, verbose_name="подрядчик", on_delete=models.SET_NULL,
                                   null=True, blank=True, related_name="objects_as_contractor")
    contractor2 = models.ForeignKey(Organization, verbose_name="подрядчик 2", on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="objects_as_contractor2")
    contractor3 = models.ForeignKey(Organization, verbose_name="подрядчик 3", on_delete=models.SET_NULL,
                                    null=True, blank=True, related_name="objects_as_contractor3")
    designer = models.ForeignKey(Organization, verbose_name="проектировщик", on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="objects_as_designer")
    other_contractors = models.CharField("прочие подрядчики", max_length=250, blank=True)

    unit = models.CharField("единица измерения", max_length=150, blank=True)
    quantity = models.FloatField("количество (мощность)", null=True, blank=True)
    floors = models.CharField("этажность", max_length=50, blank=True)
    material = models.CharField("материал", max_length=255, blank=True)
    land_area = models.FloatField("площадь земельного участка", null=True, blank=True)
    built_area = models.FloatField("площадь застройки", null=True, blank=True)
    length = models.FloatField("протяжённость", null=True, blank=True)
    other_characteristics = models.TextField("прочие характеристики", blank=True)

    start_date = models.DateField("начало строительства", null=True, blank=True)
    planned_date = models.DateField("ожидаемый срок ввода", null=True, blank=True)
    pos_date = models.DateField("срок ввода по ПОС", null=True, blank=True)
    actual_date = models.DateField("фактический срок ввода", null=True, blank=True)
    actual_area = models.FloatField("фактическая площадь ввода", null=True, blank=True)

    case_number = models.CharField("номер дела", max_length=150, blank=True)
    case_started = models.DateField("дело начато", null=True, blank=True)
    case_closed = models.DateField("дело окончено", null=True, blank=True)
    archive_note = models.CharField("сдано в архив", max_length=4000, blank=True)

    conclusion_number = models.CharField("номер заключения (ЗОС)", max_length=50, blank=True)
    conclusion_date = models.DateField("дата заключения (ЗОС)", null=True, blank=True)
    program_date = models.DateField("дата программы проверок", null=True, blank=True)
    program_corrected_date = models.DateField("дата корректировки программы", null=True, blank=True)
    program_change_reason = models.TextField("основание изменения программы", blank=True)
    program_approver = models.CharField("кем утверждена программа, ФИО", max_length=150, blank=True)
    program_approver_position = models.CharField("должность утверждающего", max_length=150, blank=True)
    program_endorser = models.CharField("кем завизирована программа, ФИО", max_length=150, blank=True)
    program_endorser_position = models.CharField("должность визирующего", max_length=150, blank=True)
    assignment_number = models.CharField("номер приказа о назначении ответственного", max_length=100, blank=True)
    assignment_date = models.DateField("дата приказа о назначении ответственного", null=True, blank=True)
    start_notice_number = models.CharField("номер извещения о начале работ", max_length=100, blank=True)
    start_notice_date = models.DateField("дата извещения о начале работ", null=True, blank=True)
    notification_number = models.CharField("регистрационный номер уведомления", max_length=100, blank=True)
    notification_date = models.DateField("дата уведомления", null=True, blank=True)
    project_code = models.CharField("шифр проекта", max_length=250, blank=True)
    project_author = models.TextField("кем разработан проект", blank=True)

    is_not_supervised = models.BooleanField("не поднадзорный", default=False)
    is_hazardous = models.BooleanField("опасный производственный объект", default=False)
    is_sez = models.BooleanField("объект ОЭЗ", default=False)
    is_written_off = models.BooleanField("списан", default=False)
    is_archived = models.BooleanField(
        "в архиве", default=False,
        help_text="Вместо дат, зашитых в запросы старой базы: действующие объекты — без отметки.")

    state = models.TextField("состояние", blank=True)
    special_marks = models.TextField("особые отметки", blank=True)
    notes = models.TextField("примечание", blank=True)

    class Meta:
        verbose_name = "объект строительства"
        verbose_name_plural = "объекты строительства"
        ordering = ["district__name", "legacy_code"]
        constraints = [
            models.UniqueConstraint(fields=["district", "legacy_code", "legacy_source"],
                                    name="uniq_object_legacy_code_per_district"),
        ]

    def __str__(self):
        code = f"№{self.legacy_code} " if self.legacy_code else ""
        return f"{code}{self.name[:80]}"

    @property
    def effective_construction_class(self):
        return (self.construction_class or
                construction_class_for(self.kind.name if self.kind_id else self.legacy_extra.get("ВидОбъекта")))

    @property
    def construction_class_label(self):
        value = self.effective_construction_class
        return ConstructionClass(value).label if value else "Не указан"

    @property
    def in_archive(self):
        return self.is_archived or self.is_written_off or bool(self.archive_note)


class Permit(models.Model):
    """Разрешение на строительство (Объекты.НомРазр…НомРазр4 и связанные поля)."""

    object = models.ForeignKey(ConstructionObject, verbose_name="объект", on_delete=models.CASCADE,
                               related_name="permits")
    seq = models.PositiveSmallIntegerField("порядковый номер", default=1)
    number = models.CharField("номер", max_length=150, blank=True)
    issue_date = models.DateField("дата выдачи", null=True, blank=True)
    valid_until = models.DateField("срок действия", null=True, blank=True)
    extended_until = models.DateField("продлено до", null=True, blank=True)
    issued_by = models.CharField("кем выдано", max_length=250, blank=True)

    class Meta:
        verbose_name = "разрешение на строительство"
        verbose_name_plural = "разрешения на строительство"
        ordering = ["object", "seq"]

    def __str__(self):
        return f"Разрешение {self.number or '(без номера)'}"


class Expertise(models.Model):
    """Экспертиза проектной документации (Объекты.Экспертиза, Экспертиза2, НомЭколЭксперт)."""

    class Kind(models.TextChoices):
        PROJECT = "project", "экспертиза проекта"
        ECOLOGICAL = "ecological", "экологическая экспертиза"

    object = models.ForeignKey(ConstructionObject, verbose_name="объект", on_delete=models.CASCADE,
                               related_name="expertises")
    kind = models.CharField("вид", max_length=20, choices=Kind.choices, default=Kind.PROJECT)
    conclusion = models.TextField("заключение экспертизы (номер, дата)", blank=True)
    issued_by = models.TextField("кем выдано", blank=True)

    class Meta:
        verbose_name = "экспертиза"
        verbose_name_plural = "экспертизы"

    def __str__(self):
        return f"{self.get_kind_display()}: {self.conclusion[:60]}"

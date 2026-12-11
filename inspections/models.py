"""Проверки (Акты), их участники и выявленные нарушения (ТаблНаруш) со справочниками.

Соответствие старым таблицам базы gasn — в SCHEMA.md, разделы 3, 4 и 6.
"""
from django.db import models

from core.models import ConstructionObject, District, Inspector, LegacyMixin, Organization


class ViolationType(models.Model):
    """Вид нарушения (таблица ВидыНарушений)."""

    name = models.CharField("название", max_length=100)
    legacy_code = models.IntegerField("код в старой базе", unique=True, null=True, blank=True)

    class Meta:
        verbose_name = "вид нарушения"
        verbose_name_plural = "виды нарушений"
        ordering = ["name"]

    def __str__(self):
        return self.name


class MandatoryRequirement(models.Model):
    """Обязательное требование (таблица РеестрОТ)."""

    code = models.CharField("код", max_length=50, unique=True)
    name = models.TextField("наименование")
    law = models.TextField("нормативный акт", blank=True)

    class Meta:
        verbose_name = "обязательное требование"
        verbose_name_plural = "обязательные требования"
        ordering = ["code"]

    def __str__(self):
        return f"{self.code}: {self.name[:80]}"


class NormativeDocument(models.Model):
    """Нормативный документ (таблица НормативнДокументы): СП, СНиП, ГОСТ…"""

    code = models.CharField("обозначение", max_length=50, unique=True)
    short_name = models.CharField("краткое наименование", max_length=100, blank=True)
    full_name = models.CharField("полное наименование", max_length=300, blank=True)
    notes = models.CharField("примечание", max_length=150, blank=True)

    class Meta:
        verbose_name = "нормативный документ"
        verbose_name_plural = "нормативные документы"
        ordering = ["code"]

    def __str__(self):
        return self.code


class ViolationTemplate(models.Model):
    """Типовое нарушение из каталога (таблица Нарушения) — подсказки при вводе нарушений."""

    text = models.TextField("формулировка")
    normative_doc_name = models.TextField("нормативный документ", blank=True)
    normative_doc_code = models.CharField("обозначение документа", max_length=250, blank=True)
    section = models.CharField("раздел", max_length=250, blank=True)
    clause = models.CharField("пункт", max_length=50, blank=True)
    allowed_deviation = models.CharField("допустимое отклонение", max_length=50, blank=True)
    classification = models.CharField("классификация", max_length=250, blank=True)
    notes = models.CharField("примечание", max_length=150, blank=True)
    legacy_code = models.IntegerField("код в старой базе", unique=True, null=True, blank=True)

    class Meta:
        verbose_name = "типовое нарушение"
        verbose_name_plural = "каталог типовых нарушений"
        ordering = ["text"]

    def __str__(self):
        return self.text[:100]


class InspectionKind(models.TextChoices):
    PROGRAM = "program", "программная"
    UNSCHEDULED = "unscheduled", "внепрограммная"
    FINAL = "final", "итоговая"
    OTHER = "other", "другая"


class InspectionForm(models.TextChoices):
    ONSITE = "onsite", "выездная"
    DOCUMENTARY = "documentary", "документарная"


class Inspection(LegacyMixin):
    """Проверка и акт проверки (таблица Акты).

    В старой базе у части актов код объекта записан со смещением (+10000 и др.) — вероятно,
    акты предыдущей версии программы проверок. Смещение сохраняется в legacy_code_offset.
    """

    object = models.ForeignKey(ConstructionObject, verbose_name="объект", on_delete=models.PROTECT,
                               null=True, blank=True, related_name="inspections",
                               help_text="Пусто только у перенесённых актов с 2016 года, объект которых не найден.")
    district = models.ForeignKey(District, verbose_name="район", on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="inspections")
    number = models.PositiveIntegerField("номер акта", null=True, blank=True)
    kind = models.CharField("вид проверки", max_length=20, choices=InspectionKind.choices, blank=True)
    form = models.CharField("форма проверки", max_length=20, choices=InspectionForm.choices, blank=True)
    kind_raw = models.CharField("вид проверки (как в старой базе)", max_length=50, blank=True)
    knm_type = models.CharField("вид КНМ", max_length=500, blank=True)
    unscheduled_basis = models.CharField("основание внепрограммной проверки", max_length=50, blank=True)

    date_start = models.DateTimeField("дата и время начала проверки", null=True, blank=True)
    date_end = models.DateTimeField("окончание проверки", null=True, blank=True)
    act_date = models.DateTimeField("дата составления акта", null=True, blank=True)
    program_date = models.DateField("дата проверки по программе", null=True, blank=True)
    place = models.CharField("место составления", max_length=150, blank=True)
    documentary_address = models.CharField("место проведения документарной проверки", max_length=600, blank=True,
        help_text="Адрес проведения документарной проверки для пункта 6 акта. Не путать с местом составления.")
    protocol_number = models.CharField("номер протокола осмотра", max_length=100, blank=True)
    protocol_place = models.CharField("место составления протокола осмотра", max_length=600, blank=True)
    protocol_date = models.DateTimeField("дата и время составления протокола осмотра", null=True, blank=True,
        help_text="Если не указаны, в PDF используется окончание осмотра.")
    observation_start = models.DateTimeField("начало осмотра", null=True, blank=True)
    observation_end = models.DateTimeField("окончание осмотра", null=True, blank=True)
    observation_result = models.TextField("результат осмотра", blank=True)
    observation_video = models.TextField("применение видеозаписи при осмотре", blank=True)
    observation_attachments = models.TextField("приложения к протоколу осмотра", blank=True)
    mandatory_basis = models.TextField("основание обязательного профвизита", blank=True)
    mandatory_assignment = models.CharField("номер и дата поручения об обязательном профвизите", max_length=250, blank=True)
    mandatory_activity = models.TextField("деятельность при обязательном профвизите", blank=True)
    mandatory_documentation = models.BooleanField("представлена производственная и исполнительная документация", null=True, blank=True)
    mandatory_photography = models.BooleanField("при обязательном профвизите проводилась фотосъёмка", null=True, blank=True)
    mandatory_interaction_duration = models.CharField("продолжительность взаимодействия при профвизите", max_length=150, blank=True)
    mandatory_suspension_reason = models.TextField("причина приостановления профвизита", blank=True)
    mandatory_suspended_from = models.DateTimeField("начало приостановления профвизита", null=True, blank=True)
    mandatory_suspended_until = models.DateTimeField("окончание приостановления профвизита", null=True, blank=True)
    mandatory_attachments = models.TextField("приложения к акту обязательного профвизита", blank=True)
    work_type = models.CharField("вид работ", max_length=50, blank=True)

    inspectors = models.ManyToManyField(Inspector, verbose_name="проверяющие", through="InspectionInspector",
                                        related_name="inspections", blank=True)

    subject = models.TextField("предмет проверки", blank=True)
    program_subject = models.TextField("предмет КНМ по программе", blank=True)
    program_event = models.TextField("событие или этап для проверки", blank=True)
    provided_documents = models.TextField("перечень предоставляемых документов", blank=True)
    order = models.CharField("приказ (распоряжение) о проверке", max_length=150, blank=True)
    works_on_day = models.TextField("на день проверки выполнялись работы", blank=True)
    text = models.TextField("текст акта", blank=True)
    no_violations = models.TextField("нарушения не выявлены", blank=True)
    unfulfilled_prescription = models.TextField("не выполнено по предписанию", blank=True)
    proposals = models.TextField("предложения", blank=True)
    result = models.CharField("результат", max_length=100, blank=True)
    prescription_deadline = models.DateField("срок исполнения предписания", null=True, blank=True)
    time_spent = models.PositiveIntegerField("затраты времени, ч", null=True, blank=True)
    erknm_code = models.CharField("номер в ЕРКНМ", max_length=50, blank=True)
    qr_code = models.TextField("QR-код (данные)", blank=True)
    notes = models.TextField("примечание", blank=True)

    legacy_code_offset = models.PositiveIntegerField(
        "смещение кода объекта в старой базе", default=0,
        help_text="0 — обычный акт; 10000 и др. — акт предыдущей программы проверок.")
    is_archived = models.BooleanField("в архиве", default=False)

    class Meta:
        verbose_name = "проверка"
        verbose_name_plural = "проверки"
        ordering = ["-date_start"]
        indexes = [models.Index(fields=["date_start"])]

    def __str__(self):
        num = f"№{self.number} " if self.number else ""
        date = f"от {self.date_start:%d.%m.%Y}" if self.date_start else "(без даты)"
        return f"Акт {num}{date}"

    @property
    def is_previous_program(self):
        return self.legacy_code_offset > 0


class SRONotice(models.Model):
    inspection = models.OneToOneField(Inspection, on_delete=models.CASCADE, related_name="sro_notice")
    developer_number = models.CharField("номер уведомления застройщику", max_length=100, blank=True)
    customer_number = models.CharField("номер уведомления заказчику", max_length=100, blank=True)
    contractor_number = models.CharField("номер уведомления подрядчику", max_length=100, blank=True)
    contractor2_number = models.CharField("номер уведомления подрядчику 2", max_length=100, blank=True)
    contractor3_number = models.CharField("номер уведомления подрядчику 3", max_length=100, blank=True)
    issued_on = models.DateField("дата уведомления", null=True, blank=True)
    subject = models.TextField("предмет проверки для СРО", blank=True)
    signatory = models.CharField("подписант, ФИО", max_length=150, blank=True)
    position = models.CharField("должность подписанта", max_length=150, blank=True)


class InspectionInspector(models.Model):
    """Проверяющий в проверке (Акты.ФИОПровер, Провер2…Провер4); порядок — как в акте."""

    inspection = models.ForeignKey(Inspection, on_delete=models.CASCADE, related_name="inspector_links")
    inspector = models.ForeignKey(Inspector, verbose_name="инспектор", on_delete=models.PROTECT)
    seq = models.PositiveSmallIntegerField("порядок", default=1)

    class Meta:
        verbose_name = "проверяющий"
        verbose_name_plural = "проверяющие"
        ordering = ["seq"]
        constraints = [models.UniqueConstraint(fields=["inspection", "inspector"], name="uniq_inspection_inspector")]

    def __str__(self):
        return str(self.inspector)


class ParticipantRole(models.TextChoices):
    DEVELOPER = "developer", "застройщик"
    CUSTOMER = "customer", "заказчик"
    CONTRACTOR = "contractor", "подрядчик"
    OTHER = "other", "иное лицо"
    PRESENT = "present", "присутствовал"


class InspectionParticipant(models.Model):
    """Представитель участника строительства на проверке (Акты.ДолжнПрисутст1…5, Подрядчик3…6 и др.)."""

    inspection = models.ForeignKey(Inspection, on_delete=models.CASCADE, related_name="participants")
    role = models.CharField("роль", max_length=20, choices=ParticipantRole.choices)
    organization = models.ForeignKey(Organization, verbose_name="организация", on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name="inspection_participations")
    full_name = models.CharField("ФИО", max_length=500, blank=True)
    position = models.CharField("должность", max_length=250, blank=True)
    act_number = models.CharField("номер акта для этого лица", max_length=50, blank=True)
    order = models.CharField("приказ о проверке для этого лица", max_length=150, blank=True)
    erknm_code = models.CharField("номер в ЕРКНМ", max_length=50, blank=True)
    seq = models.PositiveSmallIntegerField("порядок", default=1)

    class Meta:
        verbose_name = "участник проверки"
        verbose_name_plural = "участники проверки"
        ordering = ["seq"]

    def __str__(self):
        return f"{self.get_role_display()}: {self.full_name or self.position}"


class Violation(LegacyMixin):
    """Нарушение, выявленное при проверке (таблицы ТаблНаруш, ТаблНарушЖС)."""

    inspection = models.ForeignKey(Inspection, verbose_name="проверка", on_delete=models.CASCADE,
                                   related_name="violations")
    seq_no = models.PositiveIntegerField("№ п/п", null=True, blank=True)
    text = models.TextField("нарушение")
    wording = models.TextField("формулировка", blank=True)
    place = models.CharField("место нарушения", max_length=150, blank=True)
    violation_type = models.ForeignKey(ViolationType, verbose_name="вид нарушения", on_delete=models.SET_NULL,
                                       null=True, blank=True, related_name="violations")
    requirement = models.ForeignKey(MandatoryRequirement, verbose_name="обязательное требование",
                                    on_delete=models.SET_NULL, null=True, blank=True, related_name="violations")
    normative_doc = models.ForeignKey(NormativeDocument, verbose_name="нормативный документ",
                                      on_delete=models.SET_NULL, null=True, blank=True, related_name="violations")
    normative_doc_text = models.TextField("нормативный документ (как в старой базе)", blank=True)
    clause = models.CharField("пункт нормативного документа", max_length=50, blank=True)
    tech_regulation_ref = models.TextField("ссылка на техрегламент", blank=True)
    allowed_deviation = models.CharField("допустимое отклонение", max_length=50, blank=True)
    actual_deviation = models.CharField("фактическое отклонение", max_length=50, blank=True)
    classification = models.CharField("классификация", max_length=250, blank=True)
    violator = models.CharField("кто нарушил", max_length=50, blank=True)
    article_koap = models.CharField("статья КоАП", max_length=50, blank=True)
    measures = models.TextField("меры", blank=True)
    deadline = models.DateField("срок исполнения", null=True, blank=True)
    fixed_date = models.DateField("фактически устранено", null=True, blank=True)
    notes = models.CharField("примечание", max_length=250, blank=True)
    legacy_photo_code = models.IntegerField("код фото в старой базе", null=True, blank=True)

    class Meta:
        verbose_name = "нарушение"
        verbose_name_plural = "нарушения"
        ordering = ["inspection", "seq_no"]

    @property
    def violator_label(self):
        from .act_pdf import PARTIES, violation_group

        group = violation_group(self)
        return next((party.label for party in PARTIES if group in party.aliases), self.violator)

    def __str__(self):
        return self.text[:100]

class AdminCase(LegacyMixin):
    class Punishment(models.TextChoices):
        FINE = "fine", "административный штраф"
        WARNING = "warning", "предупреждение"
        OTHER = "other", "другое"

    case_no = models.CharField("номер дела", max_length=100, blank=True)
    respondent_role = models.CharField("участник строительства, к которому относятся нарушения", max_length=20,
        blank=True, choices=[("developer", "Застройщик"), ("customer", "Заказчик"),
            ("contractor", "Подрядчик"), ("contractor2", "Подрядчик 2"), ("contractor3", "Подрядчик 3")],
        help_text="Для новых дел выберите участника для печати нарушений. У перенесённых дел пустое поле сохраняет исходный отбор.")
    inspection = models.ForeignKey(Inspection, verbose_name="проверка", null=True, blank=True,
                                   on_delete=models.PROTECT, related_name="admin_cases")
    inspector = models.ForeignKey(Inspector, verbose_name="инспектор", null=True, blank=True,
                                  on_delete=models.SET_NULL)
    person_type = models.CharField("вид лица", max_length=30, blank=True)
    official = models.TextField("должностное лицо", blank=True)
    legal_entity = models.TextField("юридическое лицо", blank=True)
    facts = models.TextField("факты нарушения", blank=True)
    article_koap = models.CharField("статья КоАП", max_length=100, blank=True)
    protocol_no = models.CharField("номер протокола", max_length=100, blank=True)
    protocol_date = models.DateField("дата протокола", null=True, blank=True)
    protocol_time = models.TimeField("время составления протокола", null=True, blank=True,
        help_text="У перенесённого дела пустое поле сохраняет исходное время, если дата протокола не изменена.")
    resolution_no = models.CharField("номер постановления", max_length=100, blank=True)
    resolution_date = models.DateField("дата постановления", null=True, blank=True)
    punishment = models.CharField("наказание", max_length=20, choices=Punishment.choices, blank=True)
    punishment_raw = models.TextField("исходный вид наказания", blank=True)
    fine = models.DecimalField("сумма штрафа", max_digits=16, decimal_places=2, null=True, blank=True)
    paid_amount = models.DecimalField("уплачено", max_digits=16, decimal_places=2, null=True, blank=True)
    paid_date = models.DateField("дата оплаты", null=True, blank=True)
    prescription_no = models.CharField("номер предписания", max_length=100, blank=True)
    prescription_date = models.DateField("дата предписания", null=True, blank=True)
    prescription_deadline = models.DateField("срок предписания", null=True, blank=True)
    decision_date = models.DateField("дата решения", null=True, blank=True)
    extension_decision_date = models.DateField("дата решения о продлении", null=True, blank=True)
    extended_until = models.DateField("срок после продления", null=True, blank=True)
    invitation_date = models.DateField("дата приглашения", null=True, blank=True)
    invitation_time = models.TimeField("время приглашения", null=True, blank=True)

    class Meta:
        verbose_name = "административное дело"
        verbose_name_plural = "административные дела"

    def __str__(self):
        return self.case_no or self.protocol_no or self.resolution_no or f"Дело {self.pk}"


class Refusal(LegacyMixin):
    inspection = models.ForeignKey(Inspection, verbose_name="проверка", null=True, blank=True,
                                   on_delete=models.PROTECT, related_name="refusals")
    object = models.ForeignKey(ConstructionObject, verbose_name="объект", null=True, blank=True,
                               on_delete=models.PROTECT, related_name="refusals")
    number = models.CharField("номер решения", max_length=100, blank=True)
    date = models.DateField("дата решения", null=True, blank=True)
    approved_by = models.TextField("кем утверждено", blank=True)
    requested_conclusion = models.TextField("заявление о выдаче заключения", blank=True)

    class Meta:
        verbose_name = "отказ в выдаче заключения"
        verbose_name_plural = "отказы в выдаче заключений"

    def __str__(self):
        return self.number or f"Отказ {self.pk}"


class Suspension(LegacyMixin):
    object = models.ForeignKey(ConstructionObject, verbose_name="объект", null=True, blank=True,
                               on_delete=models.PROTECT, related_name="suspensions")
    notice_date = models.DateField("дата извещения о приостановке", null=True, blank=True)
    suspended_date = models.DateField("дата приостановки", null=True, blank=True)
    resume_notice_date = models.DateField("дата извещения о возобновлении", null=True, blank=True)
    resumed_date = models.DateField("дата возобновления", null=True, blank=True)
    conservation_order_date = models.DateField("дата приказа о консервации", null=True, blank=True)

    class Meta:
        verbose_name = "приостановка строительства"
        verbose_name_plural = "приостановки строительства"

    def __str__(self):
        return f"Приостановка {self.suspended_date or self.pk}"


class Notice(LegacyMixin):
    object = models.ForeignKey(ConstructionObject, verbose_name="объект", null=True, blank=True,
                               on_delete=models.PROTECT, related_name="notices")
    inspector = models.ForeignKey(Inspector, verbose_name="проверяющий", null=True, blank=True,
                                  on_delete=models.SET_NULL)
    number = models.CharField("номер извещения", max_length=100, blank=True)
    date = models.DateField("дата извещения", null=True, blank=True)
    reg_number = models.CharField("регистрационный номер", max_length=100, blank=True)
    reg_date = models.DateField("дата регистрации", null=True, blank=True)
    note = models.TextField("примечание", blank=True)

    class Meta:
        verbose_name = "извещение"
        verbose_name_plural = "журнал извещений"

    def __str__(self):
        return self.reg_number or self.number or f"Извещение {self.pk}"


class PreventiveMeasure(LegacyMixin):
    object = models.ForeignKey(ConstructionObject, verbose_name="объект", null=True, blank=True,
                               on_delete=models.PROTECT, related_name="preventive_measures")
    organization = models.ForeignKey(Organization, verbose_name="организация", null=True, blank=True,
                                     on_delete=models.SET_NULL)
    inspector = models.ForeignKey(Inspector, verbose_name="инспектор", null=True, blank=True,
                                  on_delete=models.SET_NULL)
    kind = models.CharField("вид мероприятия", max_length=150, blank=True)
    act_no = models.CharField("номер акта", max_length=100, blank=True)
    act_date = models.DateField("дата акта", null=True, blank=True)
    conducted_date = models.DateField("дата проведения", null=True, blank=True)
    decision = models.TextField("решение", blank=True)
    form = models.CharField("форма", max_length=150, blank=True)
    place = models.TextField("место проведения", blank=True)
    act_place = models.TextField("место составления", blank=True)
    info = models.TextField("информация", blank=True)
    consultation = models.TextField("консультация", blank=True)
    result = models.TextField("результат", blank=True)
    result_text = models.TextField("описание результата", blank=True)
    refusal = models.TextField("отказ от мероприятия", blank=True)
    erknm_no = models.CharField("номер ЕРКНМ", max_length=100, blank=True)
    erknm_date = models.DateField("дата регистрации в ЕРКНМ", null=True, blank=True)
    qr_code = models.TextField("данные QR-кода", blank=True)

    class Meta:
        verbose_name = "профилактическое мероприятие"
        verbose_name_plural = "профилактические мероприятия"

    def __str__(self):
        return f"{self.kind or 'Мероприятие'} №{self.act_no or self.pk}"

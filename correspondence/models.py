from django.db import models

from core.models import ConstructionObject, Department, District, Inspector, LegacyMixin


class IncomingLetter(LegacyMixin):
    reg_no = models.CharField("регистрационный номер", max_length=100, blank=True, db_index=True)
    reg_date = models.DateField("дата регистрации", null=True, blank=True)
    letter_no = models.CharField("номер письма", max_length=100, blank=True)
    letter_date = models.DateField("дата письма", null=True, blank=True)
    correspondent = models.TextField("корреспондент", blank=True)
    summary = models.TextField("содержание", blank=True)
    resolution = models.TextField("резолюция", blank=True)
    deadline = models.DateField("срок исполнения", null=True, blank=True)
    completion_mark = models.CharField("исходная отметка об исполнении", max_length=100, blank=True)
    notes = models.TextField("особые отметки", blank=True)
    district = models.ForeignKey(District, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="район")
    district_raw = models.CharField("исходный район", max_length=150, blank=True)
    executor = models.ForeignKey(Inspector, on_delete=models.SET_NULL, null=True, blank=True,
                                 verbose_name="исполнитель")
    department = models.ForeignKey(Department, on_delete=models.SET_NULL, null=True, blank=True,
                                   verbose_name="отдел")

    class Meta:
        verbose_name = "входящее письмо"
        verbose_name_plural = "входящие письма"

    def __str__(self):
        return self.reg_no or self.letter_no or f"Входящее письмо {self.pk}"


class OutgoingLetter(LegacyMixin):
    number = models.CharField("исходящий номер", max_length=100, db_index=True)
    date = models.DateField("дата письма", null=True, blank=True)
    subject = models.TextField("тема", blank=True)
    text = models.TextField("текст", blank=True)
    addressee = models.TextField("адресат", blank=True)
    addressee_position = models.TextField("должность адресата", blank=True)
    second_addressee = models.TextField("второй адресат", blank=True)
    second_addressee_position = models.TextField("должность второго адресата", blank=True)
    greeting = models.TextField("обращение", blank=True)
    attachments = models.TextField("перечень приложений", blank=True)
    signed_by = models.CharField("подпись", max_length=150, blank=True)
    reply_reference = models.CharField("ссылка на входящее письмо из оригинала", max_length=150, blank=True)
    reply_note = models.CharField("отметка «Ответ на»", max_length=150, blank=True)
    reply_to = models.ForeignKey(IncomingLetter, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="replies", verbose_name="ответ на входящее письмо")
    executor = models.ForeignKey(Inspector, on_delete=models.SET_NULL, null=True, blank=True,
                                 verbose_name="исполнитель")
    department = models.ForeignKey(Department, on_delete=models.SET_NULL, null=True, blank=True,
                                   verbose_name="отдел")
    district = models.ForeignKey(District, on_delete=models.SET_NULL, null=True, blank=True, verbose_name="район")
    district_raw = models.CharField("исходный район", max_length=150, blank=True)
    locality = models.CharField("населённый пункт", max_length=150, blank=True)
    street_type = models.CharField("тип улицы", max_length=100, blank=True)
    street = models.CharField("улица", max_length=150, blank=True)
    house = models.CharField("дом", max_length=100, blank=True)
    apartment = models.CharField("квартира", max_length=30, blank=True)
    postal_code = models.CharField("индекс", max_length=20, blank=True)
    object = models.ForeignKey(ConstructionObject, on_delete=models.SET_NULL, null=True, blank=True,
                               verbose_name="объект")

    class Meta:
        verbose_name = "исходящее письмо"
        verbose_name_plural = "исходящие письма"

    def __str__(self):
        return self.number


class LetterTemplate(LegacyMixin):
    code = models.CharField("код шаблона", max_length=100, unique=True)
    text = models.TextField("текст")
    greeting = models.TextField("обращение", blank=True)
    attachments = models.TextField("перечень приложений", blank=True)

    class Meta:
        verbose_name = "шаблон письма"
        verbose_name_plural = "шаблоны писем"

    def __str__(self):
        return f"Шаблон письма {self.code}"


class TextTemplate(LegacyMixin):
    class Kind(models.TextChoices):
        INSPECTION_SUBJECT = "inspection_subject", "предмет проверки"
        DOCUMENT_LIST = "document_list", "перечень документов"

    kind = models.CharField("вид текста", max_length=30, choices=Kind.choices)
    code = models.CharField("код шаблона", max_length=100)
    text = models.TextField("текст")

    class Meta:
        verbose_name = "текстовый шаблон документа"
        verbose_name_plural = "текстовые шаблоны документов"
        constraints = [models.UniqueConstraint(fields=("kind", "code"), name="uniq_text_template_kind_code")]

    def __str__(self):
        return f"{self.get_kind_display()} {self.code}"

from django.db import models
from django.db.models import Q


class Photo(models.Model):
    class Format(models.TextChoices):
        JPEG = "jpg", "JPEG"
        BMP = "bmp", "BMP"
        PNG = "png", "PNG"

    sha256 = models.CharField("SHA-256 файла", max_length=64, unique=True)
    format = models.CharField("формат", max_length=3, choices=Format.choices)
    size = models.PositiveBigIntegerField("размер файла")

    class Meta:
        verbose_name = "фотография"
        verbose_name_plural = "фотографии"

    def __str__(self):
        return f"Фотография {self.pk}"

    @property
    def content_type(self):
        return {"jpg": "image/jpeg", "bmp": "image/bmp", "png": "image/png"}[self.format]


class PhotoLink(models.Model):
    photo = models.ForeignKey(Photo, on_delete=models.CASCADE, related_name="links", verbose_name="фотография")
    object = models.ForeignKey("core.ConstructionObject", on_delete=models.CASCADE, null=True, blank=True,
                               related_name="photo_links", verbose_name="объект")
    inspection = models.ForeignKey("inspections.Inspection", on_delete=models.CASCADE, null=True, blank=True,
                                   related_name="photo_links", verbose_name="проверка")
    violation = models.ForeignKey("inspections.Violation", on_delete=models.CASCADE, null=True, blank=True,
                                  related_name="photo_links", verbose_name="нарушение")

    class Meta:
        verbose_name = "связь фотографии"
        verbose_name_plural = "связи фотографий"
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(object__isnull=False, inspection__isnull=True, violation__isnull=True)
                    | Q(object__isnull=True, inspection__isnull=False, violation__isnull=True)
                    | Q(object__isnull=True, inspection__isnull=True, violation__isnull=False)
                ),
                name="photo_link_single_target",
            ),
            models.UniqueConstraint(fields=("photo", "object"), name="uniq_photo_object"),
            models.UniqueConstraint(fields=("photo", "inspection"), name="uniq_photo_inspection"),
            models.UniqueConstraint(fields=("photo", "violation"), name="uniq_photo_violation"),
        ]

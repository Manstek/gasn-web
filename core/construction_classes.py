from django.db import models


class ConstructionClass(models.TextChoices):
    HOUSING = "housing", "Жилищное строительство"
    CIVIL = "civil", "Объекты гражданского назначения"
    INDUSTRIAL = "industrial", "Объекты промышленного назначения"
    INFRASTRUCTURE = "infrastructure", "Объекты инженерной инфраструктуры"


# CASE «КлассОбъекта» из представления «Объекты2».
SOURCE_CLASSES = {
    ConstructionClass.HOUSING: ("жилищное строительство",),
    ConstructionClass.CIVIL: (
        "объекты торговли и питания", "здравоохранение", "народное образование",
        "объекты бытового обслуживания", "административные здания",
        "прочие объекты гражданского строительства", "культура и спорт", "объекты торговли",
    ),
    ConstructionClass.INDUSTRIAL: ("промышленное строительство", "сельскохозяйственное строительство"),
    ConstructionClass.INFRASTRUCTURE: (
        "гаражи и автостоянки", "коммунальное строительство", "коммунальное",
        "объекты автосервиса и автозаправочные комплексы", "объекты энергетики и связи",
    ),
}


def construction_class_for(value):
    name = " ".join((value or "").casefold().split())
    return next((key for key, names in SOURCE_CLASSES.items() if name in names), "")

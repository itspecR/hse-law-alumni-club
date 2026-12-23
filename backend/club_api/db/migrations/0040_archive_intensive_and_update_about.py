from django.db import migrations

OLD_ABOUT_BODIES = (
    "Клуб выпускников факультета права НИУ ВШЭ объединяет выпускников в сообщество и поддерживает связь между ними, студентами и сотрудниками факультета.\n\n"
    "Клуб развивает сотрудничество факультета с выпускниками и помогает выпускникам и студентам строить карьеру. Мы проводим встречи, запускаем тренинги и курсы и рассказываем о новостях клуба и факультета.\n\n"
    "Прием новых участников временно приостановлен, мы обновляем правила программы лояльности.\n\n"
    "Клуб дает выпускникам возможность поддержать факультет и внести вклад в его развитие. Участие помогает в реализации проектов, которые способствуют укреплению его статуса как ведущего центра юридического образования.\n\n"
    "Сайт ведет АНО «Клуб выпускников факультета Права НИУ ВШЭ». Написать нам можно на [club@pravohse.ru](mailto:club@pravohse.ru), новости клуба выходят в [нашем канале в Telegram](https://t.me/AlumniLawHSE).",
    "Клуб выпускников факультета права НИУ ВШЭ объединяет выпускников в сообщество и поддерживает связь между ними, студентами и сотрудниками факультета.\n\n"
    "Клуб развивает сотрудничество факультета с выпускниками и помогает выпускникам и студентам строить карьеру. Мы проводим встречи, запускаем тренинги и курсы и рассказываем о новостях клуба и факультета.\n\n"
    "Клуб дает выпускникам возможность поддержать факультет и внести вклад в его развитие. Участие помогает в реализации проектов, которые способствуют укреплению его статуса как ведущего центра юридического образования.\n\n"
    "Сайт ведет АНО «Клуб выпускников факультета Права НИУ ВШЭ». Написать нам можно на [club@pravohse.ru](mailto:club@pravohse.ru), новости клуба выходят в [нашем канале в Telegram](https://t.me/AlumniLawHSE), в [нашем канале в MAX](https://max.ru/channel_alumni).",
)
NEW_ABOUT_BODY = (
    "Клуб выпускников факультета права НИУ ВШЭ помогает выпускникам разных лет не терять связь друг с другом, со студентами и с факультетом.\n\n"
    "Мы проводим встречи выпускников, запускаем образовательные интенсивы и карьерные проекты, делимся новостями клуба и факультета.\n\n"
    "Через клуб можно поддержать проекты факультета права - конференции, наставничество для студентов и развитие сообщества.\n\n"
    "Сайт ведет АНО «Клуб выпускников факультета Права НИУ ВШЭ». По вопросам пишите на [club@pravohse.ru](mailto:club@pravohse.ru), анонсы и новости выходят в [канале клуба в Telegram](https://t.me/AlumniLawHSE) и [канале клуба в MAX](https://max.ru/channel_alumni)."
)
OLD_ABOUT_META = (
    "Клуб объединяет выпускников факультета права НИУ ВШЭ. "
    "Встречи, тренинги и курсы, участие в развитии факультета. Как вступить и как с нами связаться."
)
NEW_ABOUT_META = (
    "Клуб выпускников факультета права НИУ ВШЭ. "
    "Встречи, образовательные интенсивы, поддержка проектов факультета и контакты для связи."
)


def forward(apps, schema_editor):
    apps.get_model("club_data", "Campaigns").objects.filter(slug="intensive", status="published").update(
        status="archived"
    )
    pages = apps.get_model("club_data", "Pages")
    pages.objects.filter(slug="about", body__in=OLD_ABOUT_BODIES).update(body=NEW_ABOUT_BODY)
    pages.objects.filter(slug="about", meta_description=OLD_ABOUT_META).update(meta_description=NEW_ABOUT_META)


def backward(apps, schema_editor):
    apps.get_model("club_data", "Campaigns").objects.filter(slug="intensive", status="archived").update(
        status="published"
    )
    pages = apps.get_model("club_data", "Pages")
    pages.objects.filter(slug="about", body=NEW_ABOUT_BODY).update(body=OLD_ABOUT_BODIES[0])
    pages.objects.filter(slug="about", meta_description=NEW_ABOUT_META).update(meta_description=OLD_ABOUT_META)


class Migration(migrations.Migration):
    dependencies = [("club_data", "0039_clear_home_hero_subtitle")]
    operations = [migrations.RunPython(forward, backward)]

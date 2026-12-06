from django.db import migrations

OLD_GOALS = (
    "- Объединение выпускников факультета права НИУ ВШЭ, создание сообщества интеллектуальной элиты\n"
    "- Поддержка и развитие долгосрочного и взаимовыгодного сотрудничества с выпускниками факультета права\n"
    "- Содействие выпускникам и студентам в построении карьерной траектории и профессионального роста\n"
    "- Формирование пространства для профессионального развития"
)
NEW_GOALS = (
    "- Сохраняем связь выпускников разных лет между собой и с факультетом права\n"
    "- Развиваем профессиональные встречи, тренинги и обмен юридической практикой\n"
    "- Помогаем студентам и молодым юристам через наставничество и карьерные проекты\n"
    "- Поддерживаем проекты, традиции и развитие факультета права НИУ ВШЭ"
)


def forward(apps, schema_editor):
    apps.get_model("club_data", "Pages").objects.filter(slug="home", body=OLD_GOALS).update(body=NEW_GOALS)


def backward(apps, schema_editor):
    apps.get_model("club_data", "Pages").objects.filter(slug="home", body=NEW_GOALS).update(body=OLD_GOALS)


class Migration(migrations.Migration):
    dependencies = [("club_data", "0037_home_slogan_capital_s")]
    operations = [migrations.RunPython(forward, backward)]

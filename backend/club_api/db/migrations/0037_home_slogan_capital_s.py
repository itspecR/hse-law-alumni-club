from django.db import migrations

OLD_SLOGANS = ("Объединяем людей, сохраняем традиции.", "Объединяем людей сохраняем традиции")
NEW_SLOGAN = "Объединяем людей Сохраняем традиции"
PREVIOUS_SLOGAN = "Объединяем людей сохраняем традиции"


def forward(apps, schema_editor):
    apps.get_model("club_data", "BlockHero").objects.filter(title_pre__in=OLD_SLOGANS).update(title_pre=NEW_SLOGAN)


def backward(apps, schema_editor):
    apps.get_model("club_data", "BlockHero").objects.filter(title_pre=NEW_SLOGAN).update(title_pre=PREVIOUS_SLOGAN)


class Migration(migrations.Migration):
    dependencies = [("club_data", "0036_home_slogan_without_punctuation")]
    operations = [migrations.RunPython(forward, backward)]

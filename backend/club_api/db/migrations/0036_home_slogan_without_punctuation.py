from django.db import migrations

OLD_SLOGAN = "Объединяем людей, сохраняем традиции."
NEW_SLOGAN = "Объединяем людей сохраняем традиции"


def replace_slogan(apps, old, new):
    apps.get_model("club_data", "BlockHero").objects.filter(title_pre=old).update(title_pre=new)


def forward(apps, schema_editor):
    replace_slogan(apps, OLD_SLOGAN, NEW_SLOGAN)


def backward(apps, schema_editor):
    replace_slogan(apps, NEW_SLOGAN, OLD_SLOGAN)


class Migration(migrations.Migration):
    dependencies = [("club_data", "0035_home_sections")]
    operations = [migrations.RunPython(forward, backward)]

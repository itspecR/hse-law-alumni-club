from django.db import migrations

OLD_SUBTITLES = (
    "Встречи выпускников, тренинги и обучающие программы, события клуба.",
    "Вышка остается с вами после выпуска. Сообщество факультета права на всю жизнь.",
)
PREVIOUS_SUBTITLE = "Встречи выпускников, тренинги и обучающие программы, события клуба."


def forward(apps, schema_editor):
    apps.get_model("club_data", "BlockHero").objects.filter(subtitle__in=OLD_SUBTITLES).update(subtitle="")


def backward(apps, schema_editor):
    apps.get_model("club_data", "BlockHero").objects.filter(subtitle="").update(subtitle=PREVIOUS_SUBTITLE)


class Migration(migrations.Migration):
    dependencies = [("club_data", "0038_home_goals_text")]
    operations = [migrations.RunPython(forward, backward)]

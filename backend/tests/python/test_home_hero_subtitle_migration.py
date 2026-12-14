import importlib

hero_subtitle = importlib.import_module("club_api.db.migrations.0039_clear_home_hero_subtitle")


class Rows:
    def __init__(self, log):
        self.log = log

    def filter(self, **found):
        self.log.append(found)
        return self

    def update(self, **values):
        self.log.append(values)


class Apps:
    def __init__(self):
        self.log = []

    def get_model(self, app, name):
        assert (app, name) == ("club_data", "BlockHero")
        return type("BlockHero", (), {"objects": Rows(self.log)})


def test_migration_clears_old_hero_subtitles():
    apps = Apps()
    hero_subtitle.forward(apps, None)
    assert apps.log == [
        {
            "subtitle__in": (
                "Встречи выпускников, тренинги и обучающие программы, события клуба.",
                "Вышка остается с вами после выпуска. Сообщество факультета права на всю жизнь.",
            )
        },
        {"subtitle": ""},
    ]


def test_rollback_restores_previous_hero_subtitle():
    apps = Apps()
    hero_subtitle.backward(apps, None)
    assert apps.log == [
        {"subtitle": ""},
        {"subtitle": "Встречи выпускников, тренинги и обучающие программы, события клуба."},
    ]

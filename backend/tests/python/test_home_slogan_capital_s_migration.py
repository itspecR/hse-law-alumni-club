import importlib

slogan = importlib.import_module("club_api.db.migrations.0037_home_slogan_capital_s")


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


def test_migration_capitalizes_second_half_of_slogan():
    apps = Apps()
    slogan.forward(apps, None)
    assert apps.log == [
        {"title_pre__in": ("Объединяем людей, сохраняем традиции.", "Объединяем людей сохраняем традиции")},
        {"title_pre": "Объединяем людей Сохраняем традиции"},
    ]


def test_rollback_restores_lowercase_slogan():
    apps = Apps()
    slogan.backward(apps, None)
    assert apps.log == [
        {"title_pre": "Объединяем людей Сохраняем традиции"},
        {"title_pre": "Объединяем людей сохраняем традиции"},
    ]

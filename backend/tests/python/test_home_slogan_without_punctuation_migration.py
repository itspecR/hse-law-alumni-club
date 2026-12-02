import importlib

slogan = importlib.import_module("club_api.db.migrations.0036_home_slogan_without_punctuation")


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


def test_only_the_exact_slogan_loses_the_punctuation():
    apps = Apps()
    slogan.forward(apps, None)
    assert apps.log == [
        {"title_pre": "Объединяем людей, сохраняем традиции."},
        {"title_pre": "Объединяем людей сохраняем традиции"},
    ]


def test_rollback_restores_the_punctuation_only_where_it_was_removed():
    apps = Apps()
    slogan.backward(apps, None)
    assert apps.log == [
        {"title_pre": "Объединяем людей сохраняем традиции"},
        {"title_pre": "Объединяем людей, сохраняем традиции."},
    ]

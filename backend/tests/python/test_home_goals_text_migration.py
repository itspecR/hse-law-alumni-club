import importlib

goals = importlib.import_module("club_api.db.migrations.0038_home_goals_text")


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
        assert (app, name) == ("club_data", "Pages")
        return type("Pages", (), {"objects": Rows(self.log)})


def test_migration_updates_only_exact_default_home_goals():
    apps = Apps()
    goals.forward(apps, None)
    assert apps.log == [
        {"slug": "home", "body": goals.OLD_GOALS},
        {"body": goals.NEW_GOALS},
    ]


def test_rollback_restores_previous_home_goals():
    apps = Apps()
    goals.backward(apps, None)
    assert apps.log == [
        {"slug": "home", "body": goals.NEW_GOALS},
        {"body": goals.OLD_GOALS},
    ]

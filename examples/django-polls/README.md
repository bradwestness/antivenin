# Django Polls

A small Django app with scheduled polls, authenticated voting, and public
results. It uses Django's built-in admin for polls, choices, and voter accounts.
The [case study](CASE_STUDY.md) follows one ballot from the Markdown contract
through the Django form, vote handler, and database.

## Run the app

Run these commands from the Antivenin repository root with Python 3.12, uv,
and Z3 on `PATH`.

```bash
uv sync --python 3.12 --group polls
uv run --group polls python examples/django-polls/manage.py migrate
uv run --group polls python examples/django-polls/manage.py seed_polls
uv run --group polls python examples/django-polls/manage.py createsuperuser
uv run --group polls python examples/django-polls/manage.py runserver
```

Open [the poll list](http://127.0.0.1:8000/), sign in with the account you just
created, and open the poll about the next Python meetup. Submit a ballot to see
the results. Use the [Django admin](http://127.0.0.1:8000/admin/) to edit polls or
create another voter. The seed command creates open, upcoming, and closed polls
and preserves existing ballots when rerun.

## Verify it

```bash
uv run antivenin verify examples/django-polls --json
uv run pytest examples/django-polls -q
uv run --group polls python examples/django-polls/manage.py test polls
```

The first two commands run directly against the paired Python and Markdown
files. The Django test command exercises the web app, migrations, and ballot
persistence. The app uses vendored [Pico CSS](https://picocss.com/) for its local
pages.

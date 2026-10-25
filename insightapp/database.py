"""Swap the app's whole SQLite database in or out — an exact copy, unlike the JSON export."""
import os
import sqlite3
import tempfile

SQLITE_HEADER = b"SQLite format 3\x00"


def db_path():
    from django.conf import settings

    return str(settings.DATABASES["default"]["NAME"])


def snapshot():
    """A consistent copy of the live database, as bytes (safe while the server runs)."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, "insight.sqlite3")
        src = sqlite3.connect(db_path())
        dst = sqlite3.connect(copy)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        with open(copy, "rb") as f:
            return f.read()


def replace_with(data):
    """
    Replace the live database with `data` (bytes of a .sqlite3 file from this project) and
    migrate it. Raises ValueError if it isn't one. Django opens a fresh connection per
    request, so the next page load already reads the new file.
    """
    from django.core.management import call_command
    from django.db import connections

    if not data.startswith(SQLITE_HEADER):
        raise ValueError("That file isn't a SQLite database.")
    path = db_path()
    tmp = path + ".incoming"
    with open(tmp, "wb") as f:
        f.write(data)
    check = sqlite3.connect(tmp)
    try:
        has_items = check.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='finance_item'"
        ).fetchone()
    finally:
        check.close()
    if not has_items:
        os.remove(tmp)
        raise ValueError("That database isn't from Insight (no items table).")
    connections.close_all()
    os.replace(tmp, path)
    call_command("migrate", interactive=False, verbosity=0)

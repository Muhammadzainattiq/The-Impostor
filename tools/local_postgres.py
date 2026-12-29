"""A small Postgres on this computer, for trying things out without Supabase or Docker."""

from pathlib import Path

DATA = Path.home() / ".cache" / "the-impostor"
"""Not in the project folder: Postgres can't start in a path with an apostrophe in it."""


def local_postgres(name: str = "postgres") -> str:
    import pixeltable_pgserver  # from requirements-dev.txt

    DATA.mkdir(parents=True, exist_ok=True)
    return pixeltable_pgserver.get_server(DATA / name, cleanup_mode="stop").get_uri()

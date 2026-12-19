"""Helpers for the multi-film config.

config.yaml holds a `films:` list. Each entry has the same shape the providers already read
(`name`, `runtime_minutes`, `show_dates`, `providers.bms`, `providers.district`). A legacy
single `film:` block still works and is treated as a one-film list.
"""

from __future__ import annotations

from typing import Any, Optional

from box_office.db import BoxOfficeDB


def get_films(config: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Return active films from the SQLite `films` table (ordered by priority).
    If the table is empty on first run, automatically seed it from config.yaml.
    """
    db_path = (config.get("database") or {}).get("path", "data/box_office.db")
    db = BoxOfficeDB(db_path)
    films = db.list_films(active_only=True)
    if not films:
        db.seed_films_from_config(config)
        films = db.list_films(active_only=True)
    if films:
        return films
    # Fallback only if both DB and config are empty
    if config.get("film"):
        return [dict(config["film"])]
    return []


def find_film(config: dict[str, Any], name: Optional[str]) -> Optional[dict[str, Any]]:
    """Case-insensitive match on film name; returns None when nothing matches."""
    films = get_films(config)
    if not name:
        return films[0] if len(films) == 1 else None
    wanted = name.strip().lower()
    for f in films:
        if str(f.get("name", "")).strip().lower() == wanted:
            return f
    # Allow partial match, e.g. "dune" for "Dune: Part Three", when unambiguous.
    partial = [f for f in films if wanted in str(f.get("name", "")).lower()]
    return partial[0] if len(partial) == 1 else None


def film_config(config: dict[str, Any], film: dict[str, Any]) -> dict[str, Any]:
    """Config view for one film: providers read `config["film"]`, so swap that block in."""
    return {**config, "film": film}


def film_runtime(film: dict[str, Any]) -> int:
    return int(film.get("runtime_minutes", 151))

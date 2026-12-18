"""Helpers for the multi-film config.

config.yaml holds a `films:` list. Each entry has the same shape the providers already read
(`name`, `runtime_minutes`, `show_dates`, `providers.bms`, `providers.district`). A legacy
single `film:` block still works and is treated as a one-film list.
"""

from __future__ import annotations

from typing import Any, Optional


def get_films(config: dict[str, Any]) -> list[dict[str, Any]]:
    films = config.get("films") or []
    if films:
        # Lower `priority` runs first so key films get BookMyShow quota before rate-limits.
        return sorted((dict(f) for f in films), key=lambda f: int(f.get("priority", 100)))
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

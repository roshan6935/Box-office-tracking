from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

import typer
import uvicorn
from rich.console import Console
from rich.table import Table

from box_office.breakdown import build_breakdown, now_ist
from box_office.db import BoxOfficeDB
from box_office.films import film_runtime, find_film, get_films
from box_office.tracker import BoxOfficeTracker
from box_office.walkins import apply_walkins_to_scope
from box_office.web.app import create_app, load_config

app = typer.Typer(help="Live Box Office Tracker — India (BMS + District) & Worldwide Overseas")
console = Console()
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

VIEW_LABELS = {
    "all": "All shows",
    "live": "Live (running + upcoming)",
    "final": "Final (completed)",
}


def _print_breakdown(bd: dict[str, Any]) -> None:
    console.print(f"\n[bold cyan]India breakdown[/bold cyan] as of {bd['as_of']} (runtime {bd['runtime_min']} min)")

    totals = Table(title="Totals by date and status")
    for col in ("Scope", "View", "Shows", "Sold", "Occ %", "Gross (₹ Cr)", "Gross ($)"):
        totals.add_column(col)
    for scope_key in ["overall", *bd["dates"]]:
        scope = bd["scopes"][scope_key]
        label = "Overall" if scope_key == "overall" else scope_key
        for view in ("all", "live", "final"):
            t = scope[view]["totals"]
            totals.add_row(
                label,
                VIEW_LABELS[view],
                f"{t['shows']:,}",
                f"{t['sold_seats']:,}",
                f"{t['occupancy_pct']}%",
                f"₹{t['gross_cr']} Cr",
                f"${t['gross_usd']:,.2f}",
            )
    console.print(totals)

    for scope_key in ["overall", *bd["dates"]]:
        c = bd["scopes"][scope_key]["status_counts"]
        label = "Overall" if scope_key == "overall" else scope_key
        console.print(
            f"[dim]{label}:[/dim] completed {c['completed']} • running {c['running']} • "
            f"upcoming {c['upcoming']}" + (f" • unknown {c['unknown']}" if c["unknown"] else "")
        )

    overall = bd["scopes"]["overall"]
    live_map = {r["state"]: r for r in overall["live"]["states"]}
    final_map = {r["state"]: r for r in overall["final"]["states"]}
    states = Table(title="Top India states (overall)")
    for col in ("State", "Live (₹ Cr)", "Final (₹ Cr)", "Total (₹ Cr)", "Sold"):
        states.add_column(col)
    for r in overall["all"]["states"][:10]:
        states.add_row(
            r["state"],
            f"₹{live_map.get(r['state'], {}).get('gross_cr', 0)} Cr",
            f"₹{final_map.get(r['state'], {}).get('gross_cr', 0)} Cr",
            f"₹{r['gross_cr']} Cr",
            f"{r['sold_seats']:,}",
        )
    console.print(states)


def _resolve_targets(cfg: dict[str, Any], film: Optional[str]) -> list[dict[str, Any]]:
    """`--film` narrows to one film (name match); otherwise every configured film."""
    if film:
        target = find_film(cfg, film)
        if target is None:
            names = ", ".join(f.get("name", "?") for f in get_films(cfg))
            console.print(f"[red]Unknown or ambiguous film '{film}'.[/red] Configured: {names}")
            raise typer.Exit(code=1)
        return [target]
    return get_films(cfg)


def _film_breakdown(db: BoxOfficeDB, film: dict[str, Any]) -> dict[str, Any]:
    return build_breakdown(db.get_latest_india_shows(film["name"]), runtime_min=film_runtime(film))


def _today_walkins(bd: dict[str, Any], walkin_cfg: dict[str, Any]) -> dict[str, Any]:
    """Walk-in estimate for today's scope only (finished past dates get +0)."""
    today_scope = bd["scopes"].get(now_ist().date().isoformat())
    if not today_scope:
        return {"est_walkin_tickets": 0, "est_walkin_gross_cr": 0.0, "est_walkin_gross_inr": 0.0}
    _, tot = apply_walkins_to_scope(today_scope["all"]["states"], today_scope["all"]["totals"], walkin_cfg)
    return tot


@app.command()
def track(
    config_path: str = typer.Option("config.yaml", "--config", "-c", help="Path to YAML config"),
    film: Optional[str] = typer.Option(None, "--film", help="Track only this film (default: every film in config)"),
    date: Optional[str] = typer.Option(None, "--date", help="Show date YYYY-MM-DD (default: each film's show_dates)"),
    demo: bool = typer.Option(False, "--demo", help="Run with realistic simulated seat-map data"),
    interval_minutes: int = typer.Option(0, "--interval", help="Repeat every N minutes (0 = run once)"),
) -> None:
    """Run a live (or demo) box office tracking snapshot for every configured film."""
    cfg = load_config(config_path)
    db = BoxOfficeDB(cfg.get("database", {}).get("path", "data/box_office.db"))
    tracker = BoxOfficeTracker(cfg, db)
    targets = _resolve_targets(cfg, film)

    async def _run_once(step: int) -> None:
        summary = Table(title="Snapshot summary (India, all shows)")
        for col in ("Film", "Shows", "Completed", "Running", "Upcoming", "Sold", "Gross (₹ Cr)", "Status"):
            summary.add_column(col)
        last_result: Optional[dict[str, Any]] = None
        for f in targets:
            try:
                result = await tracker.run_snapshot(
                    film_name=f["name"],
                    show_date=date,
                    demo=demo,
                    growth_factor=1.0 + (step * 0.05),
                )
            except Exception as exc:  # keep going so one film's failure doesn't stop the rest
                summary.add_row(f["name"], "-", "-", "-", "-", "-", "-", f"[red]failed: {exc}[/red]")
                continue
            last_result = result
            t = result["breakdown"]["scopes"]["overall"]["all"]["totals"]
            c = result["breakdown"]["scopes"]["overall"]["status_counts"]
            summary.add_row(
                result["film_name"],
                f"{t['shows']:,}",
                str(c["completed"]),
                str(c["running"]),
                str(c["upcoming"]),
                f"{t['sold_seats']:,}",
                f"₹{t['gross_cr']} Cr",
                "[green]ok[/green]",
            )
        console.print(summary)

        # Full per-date breakdown and overseas table only when tracking one film.
        if film and last_result:
            console.print(
                f"\n[bold cyan]{last_result['film_name']}[/bold cyan] ({last_result['show_date']}) — "
                f"Run [green]{last_result['run_id']}[/green]"
            )
            s = last_result["summary"]
            console.print(
                f"India: [bold]₹{s['india_gross_cr']} Cr[/bold] ({s['india_shows']} shows) | "
                f"Overseas: [bold]${s['overseas_gross_usd']:,.2f}[/bold] (₹{s['overseas_gross_cr']} Cr)"
            )
            _print_breakdown(last_result["breakdown"])

            t_os = Table(title="Overseas Territory-wise Advances")
            for col in ("Territory", "Shows", "Sold", "Local Gross", "USD", "INR Cr"):
                t_os.add_column(col)
            for row in last_result["overseas_territories"]:
                t_os.add_row(
                    row["territory"],
                    str(row["shows"]),
                    f"{row['sold_seats']:,}",
                    f"{row['currency']} {row['gross_local']:,.0f}",
                    f"${row['gross_usd']:,.2f}",
                    f"₹{row['gross_cr']} Cr",
                )
            console.print(t_os)
        else:
            console.print("[dim]Run `python cli.py report --film \"<name>\"` for a film's full breakdown.[/dim]")

    async def _loop() -> None:
        step = 0
        while True:
            await _run_once(step)
            step += 1
            if interval_minutes <= 0:
                break
            console.print(f"[dim]Sleeping {interval_minutes}m before next snapshot...[/dim]")
            await asyncio.sleep(interval_minutes * 60)

    asyncio.run(_loop())


def _overseas_totals(db: BoxOfficeDB, film_name: str) -> tuple[float, float]:
    """Return (overseas_gross_usd, overseas_gross_cr) from the latest overseas run for this film."""
    run_row = db.latest_overseas_run(film_name)
    if not run_row:
        return 0.0, 0.0
    rows = [r for r in db.get_shows_for_run(run_row["run_id"]) if r.market == "overseas"]
    usd = round(sum(r.gross_usd for r in rows), 2)
    cr = round(sum(r.gross_inr for r in rows) / 1e7, 2)
    return usd, cr


def _print_all_films(db: BoxOfficeDB, cfg: dict[str, Any]) -> None:
    """One row per film: India (tracked + today's walk-ins) + Overseas = Worldwide Gross."""
    walkin_cfg = cfg.get("walkins", {}) or {}
    table = Table(title=f"All films — Worldwide Box Office (as of {now_ist().strftime('%H:%M IST')})")
    for col in (
        "Film",
        "India Tracked",
        "Walk-in (today)",
        "India Est",
        "Overseas",
        "Worldwide Gross",
    ):
        table.add_column(col)

    grand_india_tracked = 0.0
    grand_walkin = 0.0
    grand_overseas_cr = 0.0
    grand_overseas_usd = 0.0

    for f in get_films(cfg):
        bd = _film_breakdown(db, f)
        t = bd["scopes"]["overall"]["all"]["totals"]
        os_usd, os_cr = _overseas_totals(db, f["name"])
        if not t["shows"] and os_cr <= 0:
            table.add_row(f["name"], "[dim]no data yet[/dim]", "-", "-", "-", "-")
            continue
        tw = _today_walkins(bd, walkin_cfg)
        tracked = float(t["gross_cr"])
        walkin = float(tw["est_walkin_gross_cr"])
        india_est = round(tracked + walkin, 2)
        worldwide = round(india_est + os_cr, 2)

        grand_india_tracked += tracked
        grand_walkin += walkin
        grand_overseas_cr += os_cr
        grand_overseas_usd += os_usd

        os_cell = f"₹{os_cr} Cr (${os_usd/1e6:.2f}M)" if os_usd >= 1e6 else (f"₹{os_cr} Cr (${os_usd:,.0f})" if os_usd > 0 else "₹0.0 Cr")
        table.add_row(
            f["name"],
            f"₹{tracked} Cr",
            f"+₹{walkin} Cr",
            f"₹{india_est} Cr",
            os_cell,
            f"[bold]₹{worldwide} Cr[/bold]",
        )
    grand_india_est = round(grand_india_tracked + grand_walkin, 2)
    grand_ww = round(grand_india_est + grand_overseas_cr, 2)
    table.add_section()
    table.add_row(
        "[bold]TOTAL[/bold]",
        f"[bold]₹{round(grand_india_tracked, 2)} Cr[/bold]",
        f"[bold]+₹{round(grand_walkin, 2)} Cr[/bold]",
        f"[bold]₹{grand_india_est} Cr[/bold]",
        f"[bold]₹{round(grand_overseas_cr, 2)} Cr (${grand_overseas_usd/1e6:.2f}M)[/bold]",
        f"[bold]₹{grand_ww} Cr[/bold]",
    )
    console.print(table)
    console.print(
        "[dim]Walk-ins are estimated only for today's scope. Per-film detail: "
        "`python cli.py report --film \"<name>\" [--date YYYY-MM-DD] [--states]`, "
        "overseas breakdown: `python cli.py overseas`.[/dim]"
    )


def _report_film(
    db: BoxOfficeDB,
    cfg: dict[str, Any],
    film: dict[str, Any],
    date: Optional[str],
    states: bool,
    walkins: bool,
) -> None:
    name = film["name"]
    bd = _film_breakdown(db, film)
    scope_key = date or "overall"
    if scope_key not in bd["scopes"]:
        console.print(
            f"[yellow]No data for {scope_key} ({name}). "
            f"Available: {', '.join(['overall', *bd['dates']])}[/yellow]"
        )
        return

    console.print(f"[bold cyan]{name}[/bold cyan] — {scope_key} — as of {bd['as_of']}")
    if not states:
        _print_breakdown(bd)
        return

    scope = bd["scopes"][scope_key]
    ref = scope.get("reference_live")
    if not ref and scope_key == "overall":
        ref = (bd["scopes"].get(now_ist().date().isoformat()) or {}).get("reference_live")
    ref_map = {r["state"]: r for r in (ref or scope["live"])["states"]}
    walkin_cfg = cfg.get("walkins", {}) or {}

    if scope_key == "overall":
        # Only estimate daytime walk-ins for today's date; finished past dates get +0 walk-ins.
        today_str = now_ist().date().isoformat()
        today_scope = bd["scopes"].get(today_str)
        today_walkin_by_state: dict[str, dict[str, Any]] = {}
        if today_scope:
            tw_rows, _ = apply_walkins_to_scope(
                today_scope["all"]["states"], today_scope["all"]["totals"], walkin_cfg
            )
            today_walkin_by_state = {r["state"]: r for r in tw_rows}

        state_rows = []
        tot_w_tickets = 0
        tot_w_gross = 0.0
        for row in scope["all"]["states"]:
            tw = today_walkin_by_state.get(row["state"])
            w_tickets = tw["est_walkin_tickets"] if tw else 0
            w_gross = tw["est_walkin_gross_inr"] if tw else 0.0
            tot_seats = int(row.get("total_seats", 0))
            presales_occ = float(row.get("occupancy_pct", 0.0))
            w_lift = round((w_tickets / tot_seats) * 100.0, 2) if tot_seats else 0.0
            est_total_inr = round(float(row.get("gross_inr", 0.0)) + w_gross, 2)
            state_rows.append(
                {
                    **row,
                    "presales_occ_pct": presales_occ,
                    "walkin_occ_lift_pct": w_lift,
                    "est_final_occ_pct": round(presales_occ + w_lift, 2),
                    "est_walkin_tickets": w_tickets,
                    "est_walkin_gross_inr": round(w_gross, 2),
                    "est_walkin_gross_cr": round(w_gross / 1e7, 2),
                    "est_total_gross_inr": est_total_inr,
                    "est_total_gross_cr": round(est_total_inr / 1e7, 2),
                }
            )
            tot_w_tickets += w_tickets
            tot_w_gross += w_gross

        t_base = scope["all"]["totals"]
        tot_seats = int(t_base.get("total_seats", 0))
        tot_w_lift = round((tot_w_tickets / tot_seats) * 100.0, 2) if tot_seats else 0.0
        est_tot_inr = round(float(t_base.get("gross_inr", 0.0)) + tot_w_gross, 2)
        total_row = {
            **t_base,
            "presales_occ_pct": float(t_base.get("occupancy_pct", 0.0)),
            "walkin_occ_lift_pct": tot_w_lift,
            "est_final_occ_pct": round(float(t_base.get("occupancy_pct", 0.0)) + tot_w_lift, 2),
            "est_walkin_tickets": tot_w_tickets,
            "est_walkin_gross_inr": round(tot_w_gross, 2),
            "est_walkin_gross_cr": round(tot_w_gross / 1e7, 2),
            "est_total_gross_inr": est_tot_inr,
            "est_total_gross_cr": round(est_tot_inr / 1e7, 2),
        }
    else:
        state_rows, total_row = apply_walkins_to_scope(scope["all"]["states"], scope["all"]["totals"], walkin_cfg)

    if walkins:
        table = Table(title=f"State-wise with Walk-in Estimation — {name} — {scope_key}")
        for col in (
            "State",
            "Shows",
            "Pre-sales Occ",
            "Walk-in Lift",
            "Est Final Occ",
            "Tracked Gross",
            "Walk-in Gross",
            "Est Total Gross",
        ):
            table.add_column(col)
        for r in state_rows:
            table.add_row(
                r["state"],
                f"{r['shows']:,}",
                f"{r['presales_occ_pct']}%",
                f"+{r['walkin_occ_lift_pct']}%",
                f"{r['est_final_occ_pct']}%",
                f"₹{r['gross_cr']} Cr",
                f"+₹{r['est_walkin_gross_cr']} Cr",
                f"[bold]₹{r['est_total_gross_cr']} Cr[/bold]",
            )
        table.add_section()
        table.add_row(
            "[bold]TOTAL[/bold]",
            f"[bold]{total_row['shows']:,}[/bold]",
            f"[bold]{total_row['presales_occ_pct']}%[/bold]",
            f"[bold]+{total_row['walkin_occ_lift_pct']}%[/bold]",
            f"[bold]{total_row['est_final_occ_pct']}%[/bold]",
            f"[bold]₹{total_row['gross_cr']} Cr[/bold]",
            f"[bold]+₹{total_row['est_walkin_gross_cr']} Cr[/bold]",
            f"[bold]₹{total_row['est_total_gross_cr']} Cr[/bold]",
        )
        console.print(table)
        console.print(
            f"[dim]Est. walk-ins: +{total_row['est_walkin_tickets']:,} tickets "
            f"(+₹{total_row['est_walkin_gross_cr']} Cr) → Est. Total: ₹{total_row['est_total_gross_cr']} Cr. "
            f"Tune lift % in config.yaml under `walkins:`.[/dim]"
        )
    else:
        ref_label = "Live pull ref (₹ Cr)" if ref else "Live (₹ Cr)"
        table = Table(title=f"State-wise — {name} — {scope_key}")
        for col in ("State", "Shows", "Sold", "Occ %", "Gross", "ATP (₹)", ref_label):
            table.add_column(col)
        for r in scope["all"]["states"]:
            table.add_row(
                r["state"],
                f"{r['shows']:,}",
                f"{r['sold_seats']:,}",
                f"{r['occupancy_pct']}%",
                f"₹{r['gross_cr']} Cr",
                f"₹{r['atp_inr']:,.0f}",
                f"₹{ref_map.get(r['state'], {}).get('gross_cr', 0)} Cr",
            )
        t = scope["all"]["totals"]
        table.add_section()
        table.add_row(
            "[bold]TOTAL[/bold]",
            f"[bold]{t['shows']:,}[/bold]",
            f"[bold]{t['sold_seats']:,}[/bold]",
            f"[bold]{t['occupancy_pct']}%[/bold]",
            f"[bold]₹{t['gross_cr']} Cr[/bold]",
            f"[bold]₹{t['atp_inr']:,.0f}[/bold]",
            f"[bold]₹{(ref or scope['live'])['totals']['gross_cr']} Cr[/bold]",
        )
        console.print(table)
    if ref:
        console.print(
            f"[dim]Live pull (BookMyShow + District, reference only, not in totals): "
            f"{ref['totals']['shows']:,} shows, ₹{ref['totals']['gross_cr']} Cr[/dim]"
        )
    if scope_key == "overall":
        os_usd, os_cr = _overseas_totals(db, name)
        india_cr = float(total_row["est_total_gross_cr"]) if walkins else float(scope["all"]["totals"]["gross_cr"])
        ww_cr = round(india_cr + os_cr, 2)
        console.print(
            f"[bold cyan]Worldwide ({name}):[/bold cyan] India ₹{india_cr} Cr + "
            f"Overseas ₹{os_cr} Cr (${os_usd:,.0f}) = [bold]₹{ww_cr} Cr[/bold]"
        )


@app.command()
def report(
    config_path: str = typer.Option("config.yaml", "--config", "-c", help="Path to YAML config"),
    film: Optional[str] = typer.Option(None, "--film", "-f", help="One film (default: summary of all films)"),
    date: Optional[str] = typer.Option(None, "--date", "-d", help="Show date YYYY-MM-DD (default: overall)"),
    states: bool = typer.Option(False, "--states", help="Print the state-wise table for the chosen scope (all states)"),
    walkins: bool = typer.Option(True, "--walkins/--no-walkins", help="Include daytime walk-in occupancy lift & extra gross estimation"),
) -> None:
    """Print the breakdown for the latest snapshot per show, with statuses as of now."""
    cfg = load_config(config_path)
    db = BoxOfficeDB(cfg.get("database", {}).get("path", "data/box_office.db"))
    if not get_films(cfg):
        console.print("[yellow]No films configured in config.yaml.[/yellow]")
        return

    # No film selected and no drill-down options: summary across every film.
    if not film and not date and not states:
        _print_all_films(db, cfg)
        return

    for f in _resolve_targets(cfg, film):
        _report_film(db, cfg, f, date, states, walkins)


@app.command("import-past")
def import_past(
    url: str = typer.Option(..., "--url", help="TrackTollywood or Bollywood Hungama Day URL"),
    date: str = typer.Option(..., "--date", help="Show date YYYY-MM-DD (e.g. 2026-12-17)"),
    subtract_live: bool = typer.Option(
        False,
        "--subtract-live",
        help="For today's date, subtract already-tracked live BMS/District shows per state to avoid double-counting",
    ),
    config_path: str = typer.Option("config.yaml", "--config", "-c", help="Path to YAML config"),
    film: Optional[str] = typer.Option(None, "--film", help="Film name from config (required when several films are configured)"),
) -> None:
    """Import completed/past day tracked numbers from TrackTollywood or Bollywood Hungama."""
    import uuid
    from box_office.models import SnapshotRun
    from box_office.providers.past_tracked import fetch_past_tracked_records
    from box_office.registries.overseas_territories import INR_TO_USD

    cfg = load_config(config_path)
    target = find_film(cfg, film)
    if target is None:
        names = ", ".join(f.get("name", "?") for f in get_films(cfg))
        console.print(f"[red]Pick a film with --film.[/red] Configured: {names}")
        raise typer.Exit(code=1)
    film_name = target["name"]
    db = BoxOfficeDB(cfg.get("database", {}).get("path", "data/box_office.db"))
    runtime = film_runtime(target)

    run_id = f"past_{uuid.uuid4().hex[:10]}"
    db.create_run(SnapshotRun(run_id=run_id, film_name=film_name, show_date=date, status="running", notes="past_import"))
    records = fetch_past_tracked_records(url=url, run_id=run_id, film_name=film_name, show_date=date)

    if subtract_live and records:
        existing_bd = build_breakdown(db.get_latest_india_shows(film_name), runtime_min=runtime)
        day_scope = existing_bd["scopes"].get(date, {})
        live_by_state = {r["state"]: r for r in day_scope.get("live", {}).get("states", [])}
        adjusted = []
        for rec in records:
            live = live_by_state.get(rec.state_or_territory)
            if live:
                rem_gross = max(0.0, round(rec.gross_inr - live["gross_inr"], 2))
                rem_sold = max(0, rec.sold_seats - live["sold_seats"])
                rem_total = max(rem_sold, rec.total_seats - live["total_seats"])
                orig_shows = int(rec.screen_name.split(":", 1)[1]) if rec.screen_name.startswith("tracked_shows:") else 1
                rem_shows = max(0, orig_shows - live["shows"])
                rec.gross_inr = rem_gross
                rec.gross_local = rem_gross
                rec.gross_usd = round(rem_gross * INR_TO_USD, 2)
                rec.sold_seats = rem_sold
                rec.total_seats = rem_total
                rec.available_seats = max(0, rem_total - rem_sold)
                rec.occupancy_pct = round((rem_sold / rem_total) * 100.0, 2) if rem_total else 0.0
                rec.screen_name = f"tracked_shows:{rem_shows}"
            if rec.gross_inr > 0 or rec.sold_seats > 0:
                adjusted.append(rec)
        records = adjusted

    db.insert_shows(records)
    db.finish_run(run_id, "completed", len(records), notes=f"past_import:{url}")
    console.print(f"[green]Imported {len(records)} tracked records for {film_name} / {date}[/green] from {url}")

    _print_breakdown(build_breakdown(db.get_latest_india_shows(film_name), runtime_min=runtime))


@app.command("import-history")
def import_history(
    config_path: str = typer.Option("config.yaml", "--config", "-c", help="Path to YAML config"),
    film: Optional[str] = typer.Option(None, "--film", "-f", help="Import only this film (default: every film in config)"),
    skip_bh: bool = typer.Option(True, "--skip-bh/--no-skip-bh", help="Skip dates that already have Bollywood Hungama tracked rows"),
) -> None:
    """Import day-by-day state-wise history from release day via TrackTollywood for all configured films."""
    import uuid
    from box_office.models import SnapshotRun
    from box_office.providers.past_tracked import fetch_track_tollywood_history

    cfg = load_config(config_path)
    db = BoxOfficeDB(cfg.get("database", {}).get("path", "data/box_office.db"))
    targets = _resolve_targets(cfg, film)

    summary = Table(title="TrackTollywood day-by-day history import")
    for col in ("Film", "Days", "Date range", "Rows", "Status"):
        summary.add_column(col)

    for f in targets:
        name = f["name"]
        slug = (f.get("providers", {}).get("district", {}) or {}).get("slug") or ""
        if not slug:
            summary.add_row(name, "0", "-", "0", "[yellow]no slug[/yellow]")
            continue
        url = f"https://tracktollywood.com/box-office-collection/{slug}/"
        run_id = f"hist_{uuid.uuid4().hex[:10]}"
        try:
            by_date = fetch_track_tollywood_history(url=url, run_id=run_id, film_name=name)
        except Exception as exc:
            summary.add_row(name, "0", "-", "0", f"[red]failed: {exc}[/red]")
            continue

        if skip_bh and by_date:
            existing_bh_dates = {
                s.show_date for s in db.get_latest_india_shows(name) if s.provider == "bh_tracked"
            }
            by_date = {d: recs for d, recs in by_date.items() if d not in existing_bh_dates}

        if not by_date:
            summary.add_row(name, "0", "-", "0", "[dim]no new days[/dim]")
            continue

        dates = sorted(by_date.keys())
        all_recs = [r for d in dates for r in by_date[d]]
        db.create_run(
            SnapshotRun(
                run_id=run_id,
                film_name=name,
                show_date=f"{dates[0]}..{dates[-1]}",
                status="running",
                notes=f"tt_history:{url}",
            )
        )
        db.insert_shows(all_recs)
        db.finish_run(run_id, "completed", len(all_recs), notes=f"tt_history:{url}")
        summary.add_row(
            name,
            str(len(dates)),
            f"{dates[0]} → {dates[-1]}",
            str(len(all_recs)),
            "[green]ok[/green]",
        )

    console.print(summary)


_ORDINALS = {
    1: "First", 2: "Second", 3: "Third", 4: "Fourth", 5: "Fifth",
    6: "Sixth", 7: "Seventh", 8: "Eighth", 9: "Ninth", 10: "Tenth",
}


@app.command("fill-gaps")
def fill_gaps(
    config_path: str = typer.Option("config.yaml", "--config", "-c", help="Path to YAML config"),
    film: Optional[str] = typer.Option(None, "--film", "-f", help="Check only this film (default: all films)"),
    stale_minutes: int = typer.Option(30, "--stale-minutes", help="Re-pull today from fallback sources if last refresh is older than N minutes"),
) -> None:
    """
    Detect exact untracked date gaps (release_date -> today) AND intra-day missed windows
    (> stale_minutes since last refresh) per film, and pull missing data from fallback sources
    (TrackTollywood -> Sacnilk).
    """
    import re
    import uuid
    from datetime import date as _date, datetime, timedelta
    from box_office.breakdown import TRACKED_PROVIDERS
    from box_office.models import SnapshotRun
    from box_office.providers.past_tracked import (
        fetch_past_tracked_records,
        fetch_track_tollywood_history,
    )

    cfg = load_config(config_path)
    db = BoxOfficeDB(cfg.get("database", {}).get("path", "data/box_office.db"))
    today = now_ist().date()
    today_str = today.isoformat()
    now_utc = datetime.utcnow()
    all_runs = db.list_runs(limit=500)

    table = Table(title=f"Gap detection & auto-fill (as of {now_ist().strftime('%H:%M IST')})")
    for col in ("Film", "Expected days", "Gaps / Stale", "Filled", "Source"):
        table.add_column(col)

    for f in _resolve_targets(cfg, film):
        name = f["name"]
        rel_str = str(f.get("release_date") or "").strip()
        if not rel_str:
            table.add_row(name, "-", "0", "0", "[dim]no release_date[/dim]")
            continue
        rel = _date.fromisoformat(rel_str)
        if rel > today:
            # Upcoming film (e.g. King): check its configured advance show_dates instead.
            expected = [str(d) for d in (f.get("show_dates") or []) if str(d).lower() != "today"]
        else:
            expected = [(rel + timedelta(days=i)).isoformat() for i in range((today - rel).days + 1)]

        existing_tracked = {
            s.show_date for s in db.get_latest_india_shows(name) if s.provider in TRACKED_PROVIDERS
        }
        gaps = [d for d in expected if d not in existing_tracked]

        # Intra-day missed window check: if last completed run for this film is older than
        # stale_minutes (e.g. 2h gap while cron wasn't running), re-pull today from fallbacks.
        stale_note = ""
        last_run = next((r for r in all_runs if r["film_name"] == name and r["status"] == "completed"), None)
        if rel <= today and last_run and last_run.get("completed_at"):
            try:
                age_min = (now_utc - datetime.fromisoformat(last_run["completed_at"])).total_seconds() / 60.0
                if age_min > stale_minutes:
                    stale_note = f"missed {age_min/60:.1f}h" if age_min >= 60 else f"missed {int(age_min)}m"
                    if today_str not in gaps:
                        gaps.append(today_str)
            except Exception:
                pass

        # Today's BOI24 totals are live and change every ~15 min, so always re-pull them for
        # released films (the stale-window heuristic above is not reliable on its own).
        if rel <= today and today_str not in gaps:
            gaps.append(today_str)
            stale_note = stale_note or "live"

        if not gaps:
            table.add_row(name, str(len(expected)), "0", "0", "[green]complete[/green]")
            continue

        filled_dates: list[str] = []
        sources_used: list[str] = []

        # Fallback 1: BoxOfficeIndia24 live/completed state-wise Day N pages
        if gaps and rel <= today:
            boi_slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
            boi_title = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")
            for d_str in gaps:
                day_num = (_date.fromisoformat(d_str) - rel).days + 1
                if day_num < 1:
                    continue
                boi_url = (
                    f"https://www.boxofficeindia24.com/movie/{boi_slug}"
                    f"/box-office-collection/{boi_title}_{rel.year}_Box_Office_Collection_Day_{day_num}"
                )
                run_id = f"gap_{uuid.uuid4().hex[:10]}"
                try:
                    recs = fetch_past_tracked_records(url=boi_url, run_id=run_id, film_name=name, show_date=d_str)
                    if recs:
                        db.create_run(
                            SnapshotRun(
                                run_id=run_id,
                                film_name=name,
                                show_date=d_str,
                                status="running",
                                notes=f"gap_fill:boi24:{boi_url}",
                            )
                        )
                        db.insert_shows(recs)
                        db.finish_run(run_id, "completed", len(recs), notes=f"gap_fill:boi24:{boi_url}")
                        filled_dates.append(d_str)
                        if "boi24" not in sources_used:
                            sources_used.append("boi24")
                except Exception:
                    continue

        # Fallback 2: Track Tollywood day-by-day history (also covers upcoming India advances)
        remaining = [d for d in gaps if d not in filled_dates]
        if remaining:
            tt_slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
            tt_url = f"https://tracktollywood.com/box-office-collection/{tt_slug}/"
            try:
                run_id = f"gap_{uuid.uuid4().hex[:10]}"
                tt_recs = fetch_track_tollywood_history(url=tt_url, run_id=run_id, film_name=name)
                matched = [r for r in tt_recs if r.show_date in remaining]
                if matched:
                    db.create_run(
                        SnapshotRun(
                            run_id=run_id,
                            film_name=name,
                            show_date=matched[-1].show_date,
                            status="running",
                            notes=f"gap_fill:tracktollywood:{tt_url}",
                        )
                    )
                    db.insert_shows(matched)
                    db.finish_run(run_id, "completed", len(matched), notes=f"gap_fill:tracktollywood:{tt_url}")
                    for d_str in sorted({r.show_date for r in matched}):
                        if d_str not in filled_dates:
                            filled_dates.append(d_str)
                    if "tracktollywood" not in sources_used:
                        sources_used.append("tracktollywood")
            except Exception:
                pass

        # Fallback 3: Sacnilk Day N / Advance Booking report for any still-missing dates
        remaining = [d for d in gaps if d not in filled_dates]
        if remaining:
            sac_title = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")
            for d_str in remaining:
                day_num = max(1, (_date.fromisoformat(d_str) - rel).days + 1)
                sac_urls = [
                    f"https://www.sacnilk.com/quicknews/{sac_title}_{rel.year}_Box_Office_Collection_Day_{day_num}",
                    f"https://www.sacnilk.com/quicknews/{sac_title}_{rel.year}_Advance_Booking_Report_Day_{day_num}",
                ]
                for sac_url in sac_urls:
                    run_id = f"gap_{uuid.uuid4().hex[:10]}"
                    try:
                        recs = fetch_past_tracked_records(url=sac_url, run_id=run_id, film_name=name, show_date=d_str)
                        if recs:
                            db.create_run(
                                SnapshotRun(
                                    run_id=run_id,
                                    film_name=name,
                                    show_date=d_str,
                                    status="running",
                                    notes=f"gap_fill:sacnilk:{sac_url}",
                                )
                            )
                            db.insert_shows(recs)
                            db.finish_run(run_id, "completed", len(recs), notes=f"gap_fill:sacnilk:{sac_url}")
                            filled_dates.append(d_str)
                            if "sacnilk" not in sources_used:
                                sources_used.append("sacnilk")
                            break
                    except Exception:
                        continue

        still_missing = len(gaps) - len(filled_dates)
        src_label = ", ".join(sources_used) if sources_used else "[yellow]none available[/yellow]"
        if still_missing > 0 and sources_used:
            src_label += f" ([yellow]{still_missing} still missing[/yellow])"
        gap_label = f"{len(gaps)} ({stale_note})" if stale_note else str(len(gaps))
        table.add_row(name, str(len(expected)), gap_label, str(len(filled_dates)), src_label)

    console.print(table)


@app.command()
def overseas(
    config_path: str = typer.Option("config.yaml", "--config", "-c", help="Path to YAML config"),
    film: Optional[str] = typer.Option(None, "--film", "-f", help="One film (default: all films)"),
) -> None:
    """Show the latest overseas territory-wise gross (USD / ₹ Cr) for every film (India excluded)."""
    cfg = load_config(config_path)
    db = BoxOfficeDB(cfg.get("database", {}).get("path", "data/box_office.db"))
    for f in _resolve_targets(cfg, film):
        run_row = db.latest_overseas_run(f["name"])
        if not run_row:
            console.print(f"[dim]{f['name']}: no overseas data yet (set providers.bom.imdb_id in config.yaml).[/dim]")
            continue
        rows = db.get_shows_for_run(run_row["run_id"])
        rows = sorted((r for r in rows if r.market == "overseas"), key=lambda r: -r.gross_usd)
        t = Table(title=f"Overseas — {f['name']} (as of {run_row['started_at'][:16]} UTC)")
        for col in ("Territory", "Gross (USD)", "Gross (₹ Cr)", "Source"):
            t.add_column(col)
        for r in rows:
            t.add_row(
                r.state_or_territory,
                f"${r.gross_usd:,.0f}",
                f"₹{round(r.gross_inr / 1e7, 2)} Cr",
                r.provider,
            )
        total_usd = sum(r.gross_usd for r in rows)
        total_inr = sum(r.gross_inr for r in rows)
        t.add_section()
        t.add_row("[bold]TOTAL[/bold]", f"[bold]${total_usd:,.0f}[/bold]", f"[bold]₹{round(total_inr / 1e7, 2)} Cr[/bold]", "")
        console.print(t)


@app.command("discover-films")
def discover_films(
    config_path: str = typer.Option("config.yaml", "--config", "-c", help="Path to YAML config"),
    limit: int = typer.Option(25, "--limit", help="Inspect top N now-showing movies on District"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show newly discovered films without editing config.yaml"),
) -> None:
    """Auto-discover newly released films on District and append them to config.yaml."""
    import re
    import httpx
    from bs4 import BeautifulSoup

    cfg = load_config(config_path)
    existing_films = cfg.get("films") or []
    existing_ids = {
        str(((f.get("providers") or {}).get("district") or {}).get("movie_id") or "").strip().upper()
        for f in existing_films
    }
    existing_names = {
        re.sub(r"[^a-z0-9]+", "", str(f.get("name") or "").lower())
        for f in existing_films
    }

    url = "https://www.district.in/movies"
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        )
    }
    try:
        resp = httpx.get(url, headers=headers, timeout=20, follow_redirects=True)
        resp.raise_for_status()
    except Exception as exc:
        console.print(f"[yellow]discover-films skipped: failed to fetch {url} ({exc})[/yellow]")
        return

    soup = BeautifulSoup(resp.text, "lxml")
    today_str = now_ist().date().isoformat()
    seen_ids: set[str] = set()
    new_entries: list[dict[str, Any]] = []

    for a in soup.find_all("a", href=re.compile(r"/movies/[a-z0-9-]+-movie-tickets-in-[a-z-]+-MV\d+")):
        m = re.search(r"/movies/([a-z0-9-]+)-movie-tickets-in-[a-z-]+-(MV\d+)", a["href"])
        if not m:
            continue
        slug, movie_id = m.group(1), m.group(2).upper()
        if movie_id in seen_ids:
            continue
        seen_ids.add(movie_id)
        if len(seen_ids) > limit:
            break

        title = next((t.strip() for t in a.stripped_strings if t.strip()), "").strip()
        if not title:
            continue
        # Skip older re-releases like "Mohra (1994)" or "R... Rajkumar (2013)"
        if re.search(r"\((19\d\d|20[01]\d|202[0-4])\)", title):
            continue
        norm_name = re.sub(r"[^a-z0-9]+", "", title.lower())
        if movie_id in existing_ids or norm_name in existing_names:
            continue

        new_entries.append(
            {
                "name": title,
                "release_date": today_str,
                "runtime_minutes": 151,
                "show_dates": ["today"],
                "providers": {
                    "district": {
                        "movie_id": movie_id,
                        "slug": slug,
                    }
                },
            }
        )
        existing_ids.add(movie_id)
        existing_names.add(norm_name)

    if not new_entries:
        console.print("[green]discover-films: no new releases found.[/green]")
        return

    t = Table(title=f"Discovered {len(new_entries)} new release(s) on District")
    for col in ("Film", "District ID", "Slug", "Release Date"):
        t.add_column(col)
    for entry in new_entries:
        d = entry["providers"]["district"]
        t.add_row(entry["name"], d["movie_id"], d["slug"], entry["release_date"])
    console.print(t)

    if dry_run:
        return

    # Append new entries to config.yaml cleanly without disturbing comments/formatting.
    raw = Path(config_path).read_text(encoding="utf-8")
    blocks: list[str] = []
    for entry in new_entries:
        safe_name = entry["name"].replace('"', '\\"')
        d = entry["providers"]["district"]
        blocks.append(
            f'\n  - name: "{safe_name}"\n'
            f'    release_date: "{entry["release_date"]}"\n'
            f'    runtime_minutes: {entry["runtime_minutes"]}\n'
            f'    show_dates: ["today"]\n'
            f'    providers:\n'
            f'      district:\n'
            f'        movie_id: "{d["movie_id"]}"\n'
            f'        slug: "{d["slug"]}"\n'
        )
    # Insert right before the next top-level YAML key after `films:` (e.g. `database:` or `providers:`)
    m_next = re.search(r"(?m)^(database|providers|scraping|logging|overseas):", raw)
    if m_next:
        idx = m_next.start()
        updated = raw[:idx].rstrip() + "\n" + "".join(blocks) + "\n" + raw[idx:]
    else:
        updated = raw.rstrip() + "\n" + "".join(blocks)
    Path(config_path).write_text(updated, encoding="utf-8")
    console.print(f"[green]Added {len(new_entries)} new release(s) to {config_path}.[/green]")


@app.command()
def serve(
    config_path: str = typer.Option("config.yaml", "--config", "-c", help="Path to YAML config"),
    host: str = typer.Option("127.0.0.1", "--host"),
    port: int = typer.Option(8000, "--port"),
) -> None:
    """Start the live FastAPI web dashboard."""
    web_app = create_app(config_path)
    uvicorn.run(web_app, host=host, port=port)


if __name__ == "__main__":
    app()

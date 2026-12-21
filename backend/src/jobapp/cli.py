"""Command line entry point: `uv run jobapp --help`."""

from __future__ import annotations

import logging

import typer

from pathlib import Path

from . import db, pipeline, users
from .config import current_user, get_settings
from .profile import load_profile
from .sources import SourceError, fetch_company_jobs, load_companies, make_client

app = typer.Typer(help="Collect jobs, score them with Claude, and tailor resumes and cover letters.", no_args_is_help=True)
users_app = typer.Typer(help="Add, list and remove the people using this install.", no_args_is_help=True)
app.add_typer(users_app, name="users")


@app.callback()
def main(
    user: str = typer.Option(None, "--user", "-u", envvar="JOBAPP_USER",
                             help="Which user to act as (see `jobapp users list`). Defaults to the first user."),
) -> None:
    users.migrate_single_user_layout()
    if user:
        if not users.user_exists(user):
            raise typer.BadParameter(f"No user '{user}'. Run `jobapp users list`.", param_hint="--user")
        current_user.set(user)


def _setup() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")


def _report() -> None:
    state = pipeline.state_for()
    for error in state.errors:
        typer.secho(f"  ! {error}", fg="yellow")
    if state.usage:
        typer.echo(f"Token usage: {state.usage}")


@app.command()
def collect() -> None:
    """Pull open roles from every company in data/companies.yaml and keep the ones matching your filters."""
    _setup()
    pipeline.collect()
    _report()


@app.command()
def score(limit: int = typer.Option(None, help="Max jobs to score (default JOBAPP_MAX_SCORE_PER_RUN).")) -> None:
    """Score new jobs with the judgment model."""
    _setup()
    pipeline.score(limit=limit)
    _report()


@app.command()
def tailor(limit: int = typer.Option(None, help="Max applications to tailor (default JOBAPP_MAX_TAILOR_PER_RUN).")) -> None:
    """Write a tailored resume and cover letter for every scored job above the threshold."""
    _setup()
    pipeline.tailor(limit=limit)
    _report()


@app.command()
def run() -> None:
    """Collect, score and tailor in one go."""
    _setup()
    pipeline.run_all()
    _report()


@app.command()
def top(n: int = 20) -> None:
    """Print the best-scoring open jobs."""
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, score, track, status, company, title, location FROM jobs "
            "WHERE score IS NOT NULL AND status NOT IN ('closed','skipped') ORDER BY score DESC LIMIT ?", (n,)
        ).fetchall()
    profile = load_profile()
    for r in rows:
        track = profile.track_label(r["track"]) if r["track"] else "-"
        typer.echo(f"#{r['id']:<5} {r['score']:>3} {track:<8} {r['status']:<10} {r['company']} - {r['title']} ({r['location']})")


@app.command("check-companies")
def check_companies() -> None:
    """Check that every board slug in data/companies.yaml resolves, and how many roles each has."""
    profile = load_profile()
    from .filters import prefilter

    bad = 0
    with make_client() as client:
        for company in load_companies():
            try:
                jobs = fetch_company_jobs(company, client)
            except (SourceError, Exception) as exc:  # noqa: BLE001
                bad += 1
                typer.secho(f"FAIL  {company.name:<28} {company.ats}:{company.slug}  {exc}", fg="red")
                continue
            kept = sum(prefilter(j, profile.search).keep for j in jobs)
            typer.echo(f"ok    {company.name:<28} {len(jobs):>4} roles, {kept:>3} match your filters")
    typer.echo(f"\n{bad} board(s) failed. Fix or remove them in data/companies.yaml.")


@app.command()
def serve(port: int = 8000, reload: bool = False) -> None:
    """Start the API (and the built dashboard, if present) at http://localhost:8000."""
    import uvicorn

    get_settings()
    uvicorn.run("jobapp.api:app", host="127.0.0.1", port=port, reload=reload)


@users_app.command("list")
def users_list() -> None:
    """Show everyone set up on this install."""
    for user in users.list_users():
        note = "" if user["has_profile"] else "  (no profile yet)"
        typer.echo(f"{user['id']:<20} {user['name']}{note}")


@users_app.command("add")
def users_add(
    name: str,
    resume: list[Path] = typer.Option(None, "--resume", "-r", exists=True, help="Resume PDF(s) to draft the profile from."),
    notes: str = typer.Option("", help="What they're looking for: roles, locations, preferences."),
) -> None:
    """Add a user. With --resume, Claude drafts their profile from the PDF(s)."""
    user = users.create_user(name)
    typer.echo(f"Added {user['name']} as '{user['id']}'.")
    if resume:
        from .profile_builder import build_profile

        current_user.set(user["id"])
        text, _ = build_profile([(p.name, p.read_bytes()) for p in resume], notes)
        settings = get_settings()
        settings.profile_path.write_text(text)
        typer.echo(f"Drafted {settings.profile_path}. Review it (especially `search`) before running.")
    else:
        typer.echo("Next: set up their profile in the dashboard's Profile tab.")


@users_app.command("remove")
def users_remove(user_id: str, yes: bool = typer.Option(False, "--yes", help="Skip the confirmation.")) -> None:
    """Permanently delete a user and all their jobs, scores and PDFs."""
    if not users.user_exists(user_id):
        raise typer.BadParameter(f"No user '{user_id}'.")
    if not yes:
        typer.confirm(f"Delete '{user_id}' and all their data?", abort=True)
    users.delete_user(user_id)
    typer.echo(f"Deleted {user_id}.")


if __name__ == "__main__":
    app()

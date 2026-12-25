import os
from pathlib import Path
from typing import Callable, Optional

from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlmodel import Session

from .agents import Agent
from .agents.demo import DemoAgent
from .agents.fake import FakeAgent
from .agents.real import build_real_agent
from .db import make_engine
from .events import EventBus
from .guard import LocalOnlyMiddleware
from .backup import BackupScheduler, router as backup_router, settings_from_env as backup_settings
from .routes import router
from .routes_work import router as work_router
from .routes_screen import router as screen_router
from .routes_conferences import router as conference_router
from .routes_content import router as content_router
from .routes_seo import router as seo_router
from .seo_hub import router as seo_hub_router
from .seo_writer import router as seo_writer_router
from .seo_volume import router as seo_volume_router
from . import usage
from .search_console import DemoSearchConsole, SearchConsoleSource, source_for
from .routes_drafts import router as drafts_router
from .routes_headlines import router as headlines_router
from .routes_outreach import router as outreach_router
from .routes_linkedin import router as linkedin_router
from .linkedin import Fetch, default_fetch
from .decisions import router as decisions_router
from .week import router as week_router
from .agent_runs import router as agent_runs_router
from .hibernate import router as hibernate_router
from .model_list import router as model_list_router
from .conferences import Finder
from .screen import NoScreener, Screener, build_screener
from .cadence import AgentScheduler
from .setup import router as setup_router


AgentFactory = Callable[[Session], Agent]


def create_app(
    database_url: str = "sqlite:///data/issue-radar.db",
    agent: Optional[Agent] = None,
    agent_factory: Optional[AgentFactory] = None,
    daily_schedule: bool = False,
    screener_factory: Optional[Callable[[Session], Screener]] = None,
    finder_factory: Optional[Callable[[Session], Finder]] = None,
    search_console_factory: Optional[Callable[[Session], Optional[SearchConsoleSource]]] = None,
    linkedin_fetch: Optional[Callable[[Session], Optional[Fetch]]] = None,
    daily_backup: bool = False,
    backup_dir: Path = Path("backups"),
    backup_keep: int = 14,
) -> FastAPI:
    """GTM OS runs this on its internal network only; requests must name localhost (LocalOnlyMiddleware)."""

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        scheduler = AgentScheduler(app) if daily_schedule else None
        backups = BackupScheduler(app) if daily_backup else None
        if scheduler:
            scheduler.start()  # its first check also catches up whatever was missed while the computer was off
        if backups:
            backups.start()
        yield
        if scheduler:
            scheduler.stop()
        if backups:
            backups.stop()

    app = FastAPI(title="Issue Radar", lifespan=lifespan)
    app.state.engine = make_engine(database_url)
    usage.attach(app.state.engine)  # count outside API calls for the Costs card
    fixed = agent or FakeAgent({})
    app.state.agent_factory = agent_factory or (lambda _session: fixed)
    app.state.bus = EventBus()
    app.state.stop_requests = set()  # ids of runs the user asked to stop
    app.state.screener_factory = screener_factory or (lambda _session: NoScreener())  # Agent 2
    app.state.finder_factory = finder_factory or (lambda _session: NoScreener())  # Agents 3 to 7
    app.state.stops = set()  # searches the user asked to stop (search_job.stop_key)
    app.state.linkedin_fetch = linkedin_fetch or default_fetch  # Agent 8: None until an Apify token is set
    app.state.search_console_factory = search_console_factory or source_for  # Agent 4's content priorities
    app.state.backup_dir = backup_dir
    app.state.backup_keep = backup_keep
    app.add_middleware(LocalOnlyMiddleware)
    app.include_router(backup_router)
    app.include_router(router)
    app.include_router(work_router)
    app.include_router(screen_router)
    app.include_router(conference_router)
    app.include_router(content_router)
    app.include_router(seo_router)
    app.include_router(seo_hub_router)
    app.include_router(seo_writer_router)
    app.include_router(seo_volume_router)
    app.include_router(usage.router)
    app.include_router(drafts_router)
    app.include_router(headlines_router)
    app.include_router(outreach_router)
    app.include_router(linkedin_router)
    app.include_router(decisions_router)
    app.include_router(week_router)
    app.include_router(hibernate_router)
    app.include_router(agent_runs_router)
    app.include_router(setup_router)
    app.include_router(model_list_router)
    return app


def app_from_env() -> FastAPI:
    Path("data").mkdir(exist_ok=True)
    demo = os.environ.get("ISSUE_RADAR_DEMO") == "1"
    # Demo mode keeps its canned complaints in a database of its own: in the real one, their made-up links would
    # show on the dashboard and add to the real counts.
    url = os.environ.get("ISSUE_RADAR_DB", "sqlite:///data/issue-radar-demo.db" if demo else "sqlite:///data/issue-radar.db")
    hosting = hosting_from_env()
    if demo:
        app = create_app(url, agent=DemoAgent(), search_console_factory=lambda _session: DemoSearchConsole(), **hosting)  # canned data, no model or network, no daily run
        app.state.demo = True  # nothing to set up
        return app
    # Inside GTM OS its scheduler keeps the time (it calls POST /api/agents/tick every minute); on its own the engine
    # keeps its own schedule thread.
    in_gtmos = bool(os.environ.get("GTMOS_AI_URL"))
    return create_app(url, agent_factory=build_real_agent, daily_schedule=not in_gtmos, screener_factory=build_screener, finder_factory=build_screener, **hosting)


def hosting_from_env() -> dict:
    """Daily backups, from the environment (ISSUE_RADAR_BACKUPS, ISSUE_RADAR_BACKUP_DIR, ISSUE_RADAR_BACKUP_KEEP)."""
    backup_dir, backup_keep = backup_settings()
    return {
        "daily_backup": os.environ.get("ISSUE_RADAR_BACKUPS", "0") == "1",
        "backup_dir": backup_dir,
        "backup_keep": backup_keep,
    }

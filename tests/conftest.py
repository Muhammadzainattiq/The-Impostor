"""A real Postgres for the tests, with Supabase's visitor role in it."""

import tempfile

import pixeltable_pgserver
import psycopg
import pytest

from impostor import flow, job, score
from impostor.db import Database
from impostor.gateway import Gateway
from impostor.ledger import Ledger


@pytest.fixture(scope="session")
def postgres_url():
    server = pixeltable_pgserver.get_server(tempfile.mkdtemp(prefix="impostor-pg-"), cleanup_mode="delete")
    url = server.get_uri()
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute("create role anon nologin")
    yield url
    server.cleanup()


@pytest.fixture(scope="session")
async def db(postgres_url):
    database = Database(postgres_url, size=12)
    await database.open()
    yield database
    await database.close()


@pytest.fixture
def new_round(db):
    """Makes a round and the kit to play it with."""

    async def make(deal: job.Deal, models) -> flow.Kit:
        row = await db.row("insert into impostor.rounds (seed, status, visitor) values (0, 'running', 'test') returning id")
        ledger = await Ledger(db, row["id"], deal.bills).load()
        await ledger.write("begin", "begin")
        return flow.Kit(ledger, Gateway("test-secret"), models, deal)

    return make


@pytest.fixture
def play(new_round):
    """Plays a whole round and says how it ended."""

    async def run(deal: job.Deal, models):
        kit = await new_round(deal, models)
        await flow.play(kit)
        return kit, score.outcome(kit.ledger.state, deal)

    return run

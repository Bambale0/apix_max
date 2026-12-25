"""CI-only fresh disposable PostgreSQL service, never a production DB."""
import os
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse
import pytest
from alembic import command
from alembic.config import Config
from apix_max.auth import Identity
from apix_max.db import Store
from apix_max.wallet import Wallet, InsufficientCredits

URL=os.environ.get('APIX_TEST_POSTGRES_URL','')
@pytest.mark.skipif(not URL,reason='Disposable PostgreSQL CI service not supplied')
def test_pg_migrations_and_concurrent_wallet(monkeypatch):
    parsed=urlparse(URL)
    assert parsed.hostname in ('localhost','127.0.0.1') and parsed.path=='/apix_max_test'
    monkeypatch.setenv('APIX_MAX_DATABASE_URL',URL)
    config=Config(str(Path(__file__).resolve().parents[1]/'alembic.ini'))
    config.set_main_option('script_location',str(Path(__file__).resolve().parents[1]/'migrations'))
    command.upgrade(config,'head')
    store=Store(URL); w=Wallet(store)
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(uuid.uuid4().int % (2**62)+1,'Test','',None,'ru')).id
    w.credit(uid,'initial',100)
    def attempt(i):
        try: return w.reserve(uid,'job-'+str(i),60).status
        except InsufficientCredits: return 'rejected'
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(attempt,range(8)))
    assert results.count('held')==1 and results.count('rejected')==7
    assert w.balance(uid)==40
    i=results.index('held')
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert list(pool.map(lambda _:w.refund(uid,'job-'+str(i)).status,range(8)))==['refunded']*8
    assert w.balance(uid)==100 and len(w.entries(uid))==3
    store.engine.dispose()

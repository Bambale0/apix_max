from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select
from apix_max.auth import Identity
from apix_max.db import Store, User, WalletEntry
from apix_max.wallet import Wallet, WalletConflict, InsufficientCredits

@pytest.fixture
def accounts(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'wallet.db'))
    store.initialize_local_schema()
    with store.transaction() as s:
        a=store.get_or_create(s,Identity(1,'A','',None,'ru')).id
        b=store.get_or_create(s,Identity(2,'B','',None,'ru')).id
    return store,Wallet(store),a,b

def test_credit_idempotent_and_owner_scoped(accounts):
    store,w,a,b=accounts
    assert w.credit(a,'test-credit',1000)==1000
    assert w.credit(a,'test-credit',1000)==1000
    with pytest.raises(WalletConflict): w.credit(a,'test-credit',999)
    assert w.credit(b,'test-credit',200)==200
    assert w.balance(a)==1000 and w.balance(b)==200
    with store.transaction() as s:
        assert len(s.scalars(select(WalletEntry)).all())==2

def test_reserve_capture_and_refund(accounts):
    store,w,a,b=accounts
    w.credit(a,'initial',1000)
    assert w.reserve(a,'job-1',350).status=='held'
    assert w.reserve(a,'job-1',350).status=='held'
    assert w.balance(a)==650
    with pytest.raises(WalletConflict): w.reserve(a,'job-1',351)
    assert w.capture(a,'job-1').status=='captured'
    assert w.capture(a,'job-1').status=='captured'
    with pytest.raises(WalletConflict): w.refund(a,'job-1')
    with pytest.raises(WalletConflict): w.capture(b,'job-1')
    assert w.reserve(a,'job-2',250).status=='held'
    assert w.refund(a,'job-2').status=='refunded'
    assert w.refund(a,'job-2').status=='refunded'
    assert w.balance(a)==650
    with pytest.raises(WalletConflict): w.capture(a,'job-2')
    assert len(w.entries(a))==4 and w.entries(b)==[]

def test_concurrent_debits_cannot_overdraw(accounts):
    _,w,a,_=accounts
    w.credit(a,'initial',100)
    def reserve(i):
        try: return w.reserve(a,'job-'+str(i),60).status
        except InsufficientCredits: return 'rejected'
    with ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(reserve,range(8)))
    assert results.count('held')==1 and results.count('rejected')==7
    assert w.balance(a)==40

def test_parallel_same_reservation_and_refund(accounts):
    _,w,a,_=accounts
    w.credit(a,'initial',500)
    with ThreadPoolExecutor(max_workers=6) as pool:
        assert list(pool.map(lambda _:w.reserve(a,'same',300).status,range(6)))==['held']*6
        assert list(pool.map(lambda _:w.refund(a,'same').status,range(6)))==['refunded']*6
    assert w.balance(a)==500 and len(w.entries(a))==3

@pytest.mark.parametrize('bad',[0,-1,True,1.5,10**18])
def test_invalid_amount_fails_closed(accounts,bad):
    _,w,a,_=accounts
    with pytest.raises(ValueError): w.credit(a,'bad',bad)

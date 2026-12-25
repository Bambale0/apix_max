from uuid import uuid4
import pytest
from sqlalchemy import select,func
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.db import Store,ReferralAccount,ReferralCashout,ReferralCashoutEvent,ReferralPayoutReviewer,User
from apix_max.referral_cashout import CashoutService,CashoutQuote,CashoutSubmit,CashoutReview
from apix_max.referrals import ReferralDenied,ReferralConflict,ReferralError
from apix_max.wallet import Wallet
from test_referrals import make_user,active_policy
from test_foundation import TOKEN,SECRET,auth


def setup_cashouts(store):
    owner=make_user(store);reviewer=make_user(store);other=make_user(store)
    active_policy(store,owner)
    with store.transaction() as s:
        s.get(ReferralAccount,owner).balance_minor=200000
        s.add(ReferralPayoutReviewer(user_id=reviewer))
        s.add(ReferralPayoutReviewer(user_id=owner))
    return CashoutService(store,enabled=True,review_enabled=True),owner,reviewer,other


@pytest.fixture
def env(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'cashouts.db'));store.initialize_local_schema()
    yield (store,*setup_cashouts(store))
    store.engine.dispose()


def request(svc,owner,kind,amount,key="one"):
    q=svc.quote(owner,CashoutQuote(kind=kind,amount_minor=amount))
    return CashoutSubmit(kind=kind,amount_minor=amount,request_key=key,expected_revision=q["revision"],quoted_credits_minor=q["credits_minor"],
        destination_method="sbp" if kind=="withdrawal" else None,destination_tail="1234" if kind=="withdrawal" else None)


def balance(store,uid):
    with store.transaction() as s:
        row=s.get(ReferralAccount,uid)
        return row.balance_minor,row.held_minor,row.debt_minor


def test_exchange_exact_quote_idempotent_and_atomic(env):
    store,svc,uid,_,_=env
    with pytest.raises(ReferralDenied):CashoutService(store).quote(uid,CashoutQuote(kind="exchange",amount_minor=10000))
    with pytest.raises(ReferralError):svc.quote(uid,CashoutQuote(kind="exchange",amount_minor=10001))
    assert not svc.quote(uid,CashoutQuote(kind="exchange",amount_minor=9990))["can_submit"]
    data=request(svc,uid,"exchange",10000)
    assert data.quoted_credits_minor==1000
    item=svc.submit(uid,data)
    assert item["status"]=="exchanged" and svc.submit(uid,data)==item
    assert Wallet(store).balance(uid)==1000 and balance(store,uid)==(190000,0,0)
    with pytest.raises(ReferralConflict):svc.submit(uid,data.model_copy(update={"amount_minor":11000}))
    with store.transaction() as s:assert s.scalar(select(func.count(ReferralCashoutEvent.id)))==1


def test_reserve_review_no_paid_endpoint_and_release(env):
    store,svc,uid,reviewer,other=env
    data=request(svc,uid,"withdrawal",100000)
    row=svc.submit(uid,data)
    assert row["active"] and row["status"]=="requested" and balance(store,uid)==(100000,100000,0)
    assert svc.submit(uid,data)==row
    with pytest.raises(ReferralConflict):svc.submit(uid,data.model_copy(update={"request_key":"two"}))
    assert svc.get(other,row["id"]) is None
    with pytest.raises(ReferralDenied):svc.review(uid,row["id"],CashoutReview(action="approve",expected_version=1))
    with pytest.raises(ReferralDenied):svc.queue(other)
    approved=svc.review(reviewer,row["id"],CashoutReview(action="approve",expected_version=1))
    assert approved["status"]=="approved" and approved["active"] and balance(store,uid)==(100000,100000,0)
    with pytest.raises(ReferralConflict):svc.cancel(uid,row["id"])
    with pytest.raises(ValueError):CashoutReview(action="paid",expected_version=2)
    rejected=svc.review(reviewer,row["id"],CashoutReview(action="reject",expected_version=2))
    assert rejected["status"]=="rejected" and balance(store,uid)==(200000,0,0)
    assert svc.review(reviewer,row["id"],CashoutReview(action="reject",expected_version=2))==rejected
    assert [r["action"] for r in svc.audit(reviewer,row["id"])]==["hold","approve","reject"]


def test_debt_blocks_exchange_and_review_cancel_releases_to_debt(env):
    store,svc,uid,reviewer,_=env
    row=svc.submit(uid,request(svc,uid,"withdrawal",100000))
    # Synthetic verified-refund debt model: do not free reserved funds into spendable balance.
    with store.transaction() as s:
        account=s.get(ReferralAccount,uid);account.debt_minor=25000;account.balance_minor=0
    assert not svc.quote(uid,CashoutQuote(kind="exchange",amount_minor=10000))["can_submit"]
    with pytest.raises(ReferralConflict):svc.review(reviewer,row["id"],CashoutReview(action="approve",expected_version=1))
    final=svc.cancel(uid,row["id"])
    assert final["status"]=="cancelled" and balance(store,uid)==(75000,0,0)
    assert svc.cancel(uid,row["id"])==final


def test_owner_api_and_hard_closed_runtime(env):
    store,svc,uid,reviewer,other=env
    with store.transaction() as s:mid=s.get(User,uid).max_user_id;other_mid=s.get(User,other).max_user_id;review_mid=s.get(User,reviewer).max_user_id
    settings=Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET)
    data=request(svc,uid,"withdrawal",100000)
    with TestClient(create_app(settings,store,referrals_enabled=True,referral_review_enabled=True)) as c:
        assert c.post("/api/v1/referrals/operations",headers=auth(mid),json=data.model_dump()).status_code==403
    with TestClient(create_app(settings,store,referrals_enabled=True,referral_cashouts_enabled=True,referral_review_enabled=True)) as c:
        assert c.post("/api/v1/referrals/operations",headers=auth(mid),json={**data.model_dump(),"destination_tail":"1234567890123456"}).status_code==422
        r=c.post("/api/v1/referrals/operations",headers=auth(mid),json=data.model_dump());assert r.status_code==202
        row=r.json()
        assert c.get("/api/v1/referrals/operations/"+row["id"],headers=auth(other_mid)).status_code==404
        assert c.get("/api/v1/referrals/operations/history",headers=auth(other_mid)).json()==[]
        assert c.get("/api/v1/max-admin/referral-withdrawals",headers=auth(other_mid)).status_code==403
        assert c.get("/api/v1/max-admin/referral-withdrawals",headers=auth(review_mid)).json()[0]["destination_tail"]=="1234"
        assert c.post("/api/v1/max-admin/referral-withdrawals/"+row["id"]+"/review",headers=auth(review_mid),json={"action":"paid","expected_version":1}).status_code==422

def test_text_bot_exact_exchange_and_masked_withdrawal(env):
    from test_bot_flow import send,message,callback,choose
    store,svc,uid,reviewer,other=env
    with store.transaction() as s:mid=s.get(User,uid).max_user_id;other_mid=s.get(User,other).max_user_id
    settings=Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET)
    with TestClient(create_app(settings,store,bot_flows_enabled=True,referrals_enabled=True,referral_cashouts_enabled=True)) as c:
        e=(store,uid,c)
        start=send(e,message('/exchange',uid=mid));assert 'Введите сумму' in start['text']
        quoted=send(e,message('100',uid=mid));assert '100.00 ₽ → 10.00 кр.' in quoted['text']
        assert Wallet(store).balance(uid)==0
        confirm=callback(choose(quoted,"Подтвердить операцию"),uid=mid)
        assert 'Кредиты начислены' in send(e,confirm)['text']
        assert send(e,confirm) is None and Wallet(store).balance(uid)==1000
        start=send(e,message('/withdraw',uid=mid));assert 'Введите сумму' in start['text']
        method=send(e,message('1000',uid=mid));tail=send(e,callback(choose(method,'СБП'),uid=mid))
        assert 'четыре цифры' in tail['text']
        invalid=send(e,message('1234567890123456',uid=mid));assert 'четыре цифры' in invalid['text']
        confirm=send(e,message('1234',uid=mid))
        assert '1000.00 ₽ в резерв' in confirm['text']
        result=send(e,callback(choose(confirm,'Подтвердить операцию'),uid=mid))
        assert 'Ожидает рассмотрения' in result['text'] and balance(store,uid)==(90000,100000,0)
        row=c.get('/api/v1/referrals/operations/active',headers=auth(mid)).json()
        cancel=choose(result,'Отменить заявку '+row['id'][:8])
        assert 'недоступна' in send(e,callback(cancel,uid=other_mid))['text']
        assert balance(store,uid)==(90000,100000,0)
        assert 'Отменено' in send(e,callback(cancel,uid=mid))['text']
        assert balance(store,uid)==(190000,0,0)

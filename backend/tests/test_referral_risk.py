from datetime import timedelta
from uuid import uuid4
import pytest
from sqlalchemy import select,func
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import (Store,User,ReferralAccount,ReferralLineage,ReferralRiskCase,ReferralRiskEvent,ReferralRiskReviewer,
    ReferralAdminRole,ReferralPayoutReviewer)
from apix_max.referral_risk import ReferralRiskService,RiskPolicyChange,RiskReview,DEFAULT,should_flag,snapshot,now
from apix_max.referrals import ReferralService,ReferralDenied,ReferralConflict
from apix_max.referral_cashout import CashoutService,CashoutQuote,CashoutSubmit,CashoutReview
from apix_max.payments import PaymentService
from apix_max.wallet import Wallet
from test_payments import Adapter,proof,due
from test_referrals import make_user,code,active_policy,seed,pay_input
from test_foundation import TOKEN,SECRET,auth


@pytest.fixture
def store(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'risk.db'));store.initialize_local_schema()
    yield store
    store.engine.dispose()


def enable_risk(store,admin,reviewer,minimum=3,inactive=9500):
    with store.transaction() as s:
        s.execute(store.insert(ReferralAdminRole).values(user_id=admin).on_conflict_do_nothing())
        s.execute(store.insert(ReferralRiskReviewer).values(user_id=reviewer).on_conflict_do_nothing())
    risk=ReferralRiskService(store,detector_enabled=True,admin_enabled=True,review_enabled=True)
    view=risk.admin_view(admin)["policy"]
    risk.change(admin,RiskPolicyChange(expected_revision=view["revision"],enabled=True,window_minutes=60,min_l1=minimum,inactive_bps=inactive))
    return risk


def referred(store,parent,enabled=True,mid=None):
    ref="ref_"+code(store,parent)
    with store.transaction() as s:
        return store.get_or_create(s,Identity(mid or uuid4().int%(2**62)+1,"Synthetic","",None,"ru",start_param=ref),
            referral_enabled=True,referral_risk_enabled=enabled).id


def test_threshold_holds_without_banning_and_reviewer_release(store):
    parent=make_user(store,mid=101);admin=make_user(store,mid=102);reviewer=make_user(store,mid=103)
    risk=enable_risk(store,admin,reviewer);refs=active_policy(store,admin);w=Wallet(store)
    w.credit(parent,"seed",500)
    with store.transaction() as s:
        s.get(ReferralAccount,parent).balance_minor=200000
        s.add(ReferralPayoutReviewer(user_id=reviewer))
    cash=CashoutService(store,enabled=True,review_enabled=True)
    q=cash.quote(parent,CashoutQuote(kind="withdrawal",amount_minor=100000))
    held=cash.submit(parent,CashoutSubmit(kind="withdrawal",amount_minor=100000,request_key="w",expected_revision=q["revision"],
        quoted_credits_minor=0,destination_method="bank",destination_tail="1234"))
    first=[referred(store,parent) for _ in range(3)]
    flagged=risk.queue(reviewer)[0];assert flagged["total_refs"]==3 and flagged["inactive_bps"]==10000
    fourth=referred(store,parent,mid=105)
    assert referred(store,parent,mid=105)==fourth
    with store.transaction() as s:
        assert all(s.get(ReferralLineage,x).l1_id==parent for x in first)
        assert s.get(ReferralLineage,fourth) is None
        assert not s.get(User,parent).is_blocked
        assert s.scalar(select(func.count(ReferralRiskCase.id)))==1
    assert w.balance(parent)==500 and refs.stats(parent)["antifraud_review_hold"] and refs.stats(parent)["available_minor"]==0
    assert risk.evaluate(parent)["id"]==flagged["id"]
    assert not cash.quote(parent,CashoutQuote(kind="exchange",amount_minor=10000))["can_submit"]
    with pytest.raises(ReferralConflict):cash.review(reviewer,held["id"],CashoutReview(expected_version=1,action="approve"))
    cash.review(reviewer,held["id"],CashoutReview(expected_version=1,action="reject"))
    # Financial hold is not a wallet freeze; ordinary credits remain usable.
    assert w.reserve(parent,"normal-generation",100).status=="held"
    with pytest.raises(ReferralDenied):risk.queue(parent)
    with store.transaction() as s:s.add(ReferralRiskReviewer(user_id=parent))
    with pytest.raises(ReferralDenied):risk.review(parent,flagged["id"],RiskReview(expected_version=1,action="release",reason="legitimate_activity"))
    kept=risk.review(reviewer,flagged["id"],RiskReview(expected_version=1,action="keep",reason="manual_review"))
    with pytest.raises(ReferralConflict):risk.review(reviewer,flagged["id"],RiskReview(expected_version=1,action="release",reason="legitimate_activity"))
    released=risk.review(reviewer,flagged["id"],RiskReview(expected_version=kept["version"],action="release",reason="insufficient_evidence"))
    assert released["status"]=="released" and [v["action"] for v in risk.audit(reviewer,flagged["id"])]==["opened","keep","release"]
    assert refs.stats(parent)["available_minor"]==200000 and not refs.stats(parent)["antifraud_review_hold"]
    assert risk.evaluate(parent) is None
    newer=referred(store,parent)
    with store.transaction() as s:
        assert s.get(ReferralLineage,newer).l1_id==parent
        assert s.get(ReferralLineage,fourth) is None # no retroactive rebind


def test_net_paid_exempts_and_full_refund_reopens_eligibility(store):
    parent=make_user(store);admin=make_user(store);reviewer=make_user(store)
    risk=enable_risk(store,admin,reviewer)
    first=referred(store,parent);seed(store,"risk-paid")
    svc=PaymentService(store,enabled=True,merchant_ref="synthetic")
    inv=svc.submit(first,pay_input(svc,"risk-paid","one"));adapter=Adapter()
    assert svc.create_once(adapter)=="awaiting_payment";adapter.result=proof(store,inv["id"],adapter.external);due(store,inv["id"])
    assert svc.reconcile_once(adapter)=="paid"
    referred(store,parent);referred(store,parent)
    assert risk.queue(reviewer)==[]
    with store.transaction() as s:assert snapshot(s,parent,now()-timedelta(hours=1),now())==(3,0,1)
    from apix_max.refunds import RefundService,VerifiedCumulativeRefund
    receipt=VerifiedCumulativeRefund("lava","synthetic",adapter.external,inv["id"],15050,15050,"RUB","synthetic_test","b"*64)
    assert RefundService(store).apply(receipt)=="refunded"
    assert risk.evaluate(parent)["paid_refs"]==0
    assert should_flag(25,1,0,25,9500) and not should_flag(25,2,0,25,9500)
    assert not should_flag(25,0,1,25,9500) and not should_flag(24,0,0,25,9500)


def test_dormant_policy_and_role_api(store):
    parent=make_user(store,mid=101);admin=make_user(store,mid=102);reviewer=make_user(store,mid=103)
    risk=enable_risk(store,admin,reviewer)
    for _ in range(5):referred(store,parent,enabled=False)
    assert risk.queue(reviewer)==[]
    # Only explicit detector activation catches the existing burst.
    assert risk.evaluate(parent)["total_refs"]==5
    with TestClient(create_app(Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET),store,referral_admin_enabled=True,
        referral_risk_enabled=False,referral_risk_review_enabled=True)) as c:
        # auth() synthesizes exact signed MAX id.
        path="/api/v1/max-admin/referral-risk"
        assert c.get(path,headers=auth(101)).status_code==403
        p=c.get(path,headers=auth(102)).json()
        assert p["activation_allowed"] is False
        data={"expected_revision":p["policy"]["revision"],"enabled":True,"window_minutes":60,"min_l1":25,"inactive_bps":9500}
        assert c.patch(path,headers=auth(102),json=data).status_code==403
        assert c.get(path+"/cases",headers=auth(102)).status_code==403
        assert c.get(path+"/cases",headers=auth(103)).json()[0]["total_refs"]==5
        assert c.get("/api/v1/me",headers=auth(103)).json()["referral_risk_reviewer"]

def test_bounded_scan_catches_preexisting_bursts_without_rebinding(store):
    admin=make_user(store);reviewer=make_user(store);a=make_user(store);b=make_user(store)
    for parent in (a,b):
        for _ in range(3):referred(store,parent,enabled=False)
    risk=enable_risk(store,admin,reviewer)
    assert ReferralRiskService(store).scan_page()["status"]=="disabled"
    first=risk.scan_page(limit=1)
    assert first["checked"]==1 and first["opened"]==1 and first["next_cursor"] is not None
    second=risk.scan_page(after_id=first["next_cursor"],limit=1)
    assert second=={"status":"checked","checked":1,"opened":1,"next_cursor":None}
    assert risk.scan_page()["opened"]==0 and len(risk.queue(reviewer))==2

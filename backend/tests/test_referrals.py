from uuid import uuid4
import time
import pytest
from sqlalchemy import select,func,update
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,User,ReferralAccount,ReferralLineage,ReferralCommission,ReferralFirstReward,ReferralPolicy,PaymentInvoice,CreditPlan,PaymentBinding,ReferralAdminRole
from apix_max.referrals import ReferralService,DEFAULT_POLICY,PolicyChange,ReferralDenied,ReferralConflict,commission_minor
from apix_max.payments import PaymentService,PaymentQuote,PaymentSubmit
from apix_max.wallet import Wallet
from test_payments import Adapter,proof,due
from test_foundation import TOKEN,SECRET,auth,launch


def make_user(store,mid=None,payload=None,enabled=True):
    with store.transaction() as s:
        mid=mid or uuid4().int%(2**62)+1
        return store.get_or_create(s,Identity(mid,"Synthetic","",None,"ru",start_param=payload),referral_enabled=enabled).id


def code(store,uid):
    with store.transaction() as s:return s.get(ReferralAccount,uid).code


def chain(store):
    ids=[make_user(store)]
    for _ in range(3):ids.append(make_user(store,payload="ref_"+code(store,ids[-1])))
    return ids


def seed(store,key="referral-test",merchant_ref="synthetic"):
    with store.transaction() as s:
        s.add(CreditPlan(key=key,label="15",credits_minor=1500,price_rub_minor=15050,enabled=True,position=1));s.flush()
        s.add(PaymentBinding(plan_key=key,provider="lava",merchant_ref=merchant_ref,offer_id=str(uuid4()),product_name="Synthetic product",offer_name="Synthetic offer",enabled=True))
    return key


def active_policy(store,admin_id):
    with store.transaction() as s:
        s.execute(store.insert(ReferralPolicy).values(id=1,**DEFAULT_POLICY).on_conflict_do_nothing(index_elements=[ReferralPolicy.id]))
        s.execute(store.insert(ReferralAdminRole).values(user_id=admin_id).on_conflict_do_nothing())
    svc=ReferralService(store,enabled=True,commissions_enabled=True,admin_enabled=True,username="synthetic_bot")
    policy=svc.admin_view(admin_id)["policy"]
    svc.change(admin_id,PolicyChange(expected_revision=policy["revision"],**{**{k:v for k,v in policy.items() if k!="revision"},"enabled":True}))
    return svc


def pay_input(svc,key,request_key):
    q=svc.quote(PaymentQuote(plan_key=key))
    return PaymentSubmit(plan_key=key,email="buyer@example.test",request_key=request_key,quote=q["quote"],price_rub_minor=q["price_rub_minor"],credits_minor=q["credits_minor"])


@pytest.fixture
def store(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'referral.db'));store.initialize_local_schema()
    yield store
    store.engine.dispose()


def test_first_verified_account_immutable_three_level_chain(store):
    ids=chain(store);a,b,c,d=ids
    with store.transaction() as s:
        lineage=s.get(ReferralLineage,d);mid=s.get(User,d).max_user_id
        assert (lineage.l1_id,lineage.l2_id,lineage.l3_id)==(c,b,a)
    assert make_user(store,mid=mid,payload="ref_"+code(store,a))==d
    with store.transaction() as s:assert s.get(ReferralLineage,d).l1_id==c
    old_mid=777;old=make_user(store,mid=old_mid,enabled=False)
    assert make_user(store,mid=old_mid,payload="ref_"+code(store,a))==old
    with store.transaction() as s:assert s.get(ReferralLineage,old) is None
    svc=ReferralService(store,enabled=True,username="synthetic_bot")
    assert svc.stats(a)["counts"]=={"l1":1,"l2":1,"l3":1}
    assert svc.stats(a)["miniapp_link"]=="https://max.ru/synthetic_bot?startapp=ref_"+code(store,a)
    assert svc.stats(a)["policy"] is None and svc.stats(a)["balance_minor"]==0


def test_exact_commission_snapshot_first_paid_bonus_and_no_double_accrual(store):
    a,b,c,d=chain(store);key=seed(store);refs=active_policy(store,a)
    svc=PaymentService(store,enabled=True,merchant_ref="synthetic",referral_commissions_enabled=True)
    invoice=svc.submit(d,pay_input(svc,key,"one"))
    # Future policy edits cannot change the accepted invoice.
    policy=refs.admin_view(a)["policy"];refs.change(a,PolicyChange(expected_revision=policy["revision"],**{**{k:v for k,v in policy.items() if k!="revision"},"l1_bps":4700}))
    adapter=Adapter();assert svc.create_once(adapter)=="awaiting_payment"
    adapter.result=proof(store,invoice["id"],adapter.external)
    due(store,invoice["id"])
    # The worker does not need the admission flag to settle an already accepted snapshot.
    worker=PaymentService(store,enabled=True,merchant_ref="synthetic")
    assert worker.reconcile_once(adapter)=="paid" and worker.reconcile_once(adapter)=="idle"
    assert Wallet(store).balance(d)==1500 and Wallet(store).balance(c)==300
    assert [refs.stats(x)["balance_minor"] for x in (a,b,c)]==[452,1054,6020]
    with store.transaction() as s:
        assert s.scalar(select(func.count(ReferralCommission.id)))==3
        assert s.scalar(select(func.count(ReferralFirstReward.payer_id)))==1
    second=svc.submit(d,pay_input(svc,key,"two"));adapter=Adapter()
    assert svc.create_once(adapter)=="awaiting_payment";adapter.result=proof(store,second["id"],adapter.external);due(store,second["id"])
    assert worker.reconcile_once(adapter)=="paid"
    assert Wallet(store).balance(c)==300 and refs.stats(c)["balance_minor"]==6020+7074
    assert refs.stats(d)["ledger"]==[]


def test_no_missing_level_redistribution_or_first_bonus_after_old_payment(store):
    a=make_user(store);b=make_user(store,payload="ref_"+code(store,a));key=seed(store)
    refs=active_policy(store,a);disabled=PaymentService(store,enabled=True,merchant_ref="synthetic")
    i=disabled.submit(b,pay_input(disabled,key,"first"));adapter=Adapter();disabled.create_once(adapter)
    adapter.result=proof(store,i["id"],adapter.external);due(store,i["id"]);assert disabled.reconcile_once(adapter)=="paid"
    assert refs.stats(a)["balance_minor"]==0 and Wallet(store).balance(a)==0
    svc=PaymentService(store,enabled=True,merchant_ref="synthetic",referral_commissions_enabled=True)
    i=svc.submit(b,pay_input(svc,key,"second"));adapter=Adapter();svc.create_once(adapter)
    adapter.result=proof(store,i["id"],adapter.external);due(store,i["id"]);assert svc.reconcile_once(adapter)=="paid"
    assert refs.stats(a)["balance_minor"]==6020 and Wallet(store).balance(a)==0
    with store.transaction() as s:assert s.scalar(select(func.count(ReferralCommission.id)))==1


def test_verified_signed_launch_and_bot_payload_only(store):
    parent=make_user(store);payload="ref_"+code(store,parent)
    settings=Settings(str(store.engine.url),TOKEN,"test_max_bot",SECRET)
    app=create_app(settings,store,referrals_enabled=True,bot_flows_enabled=True)
    with TestClient(app) as c:
        uid=c.get("/api/v1/me",headers={"X-Max-Init-Data":launch(1001,start_param=payload)}).json()["id"]
        c.get("/api/v1/me?start_param="+payload,headers=auth(1002))
        mid=1003
        body={"update_type":"bot_started","timestamp":int(time.time()*1000),"chat_id":123,"user":{"user_id":mid,"is_bot":False},"payload":payload}
        assert c.post("/api/max/webhook",headers={"X-Max-Bot-Api-Secret":SECRET},json=body).status_code==200
        other=c.get("/api/v1/referrals/native",headers=auth(1002)).json()
        assert other["ledger"]==[] and "payer_id" not in other
    with store.transaction() as s:
        assert s.get(ReferralLineage,uid).l1_id==parent
        assert s.get(ReferralLineage,s.scalar(select(User.id).where(User.max_user_id==1002))) is None
        assert s.get(ReferralLineage,s.scalar(select(User.id).where(User.max_user_id==1003))).l1_id==parent


def test_policy_separate_role_default_closed_and_audit(store):
    a=make_user(store);b=make_user(store)
    service=ReferralService(store,enabled=True,admin_enabled=True)
    service.seed_local()
    with store.transaction() as s:mid=s.get(User,a).max_user_id
    service.grant_local(mid)
    p=service.admin_view(a)["policy"]
    assert p==DEFAULT_POLICY
    with pytest.raises(ReferralDenied):service.admin_view(b)
    data=PolicyChange(expected_revision=1,**{**{k:v for k,v in p.items() if k!="revision"},"enabled":True})
    with pytest.raises(ReferralDenied):service.change(a,data)
    result=service.change(a,data.model_copy(update={"enabled":False,"l1_bps":4700}))
    assert result["revision"]==2 and service.audit(a)[0]["before"]==p
    with pytest.raises(ReferralConflict):service.change(a,data.model_copy(update={"enabled":False}))
    assert commission_minor(15050,700)==1054

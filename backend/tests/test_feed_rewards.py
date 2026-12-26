import pytest
from uuid import uuid4
from sqlalchemy import select,func
from fastapi.testclient import TestClient
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import (Store,User,GenerationJob,FeedRewardPolicy,FeedRewardIntent,FeedRewardPayout,ReferralAccount,
    ReferralAdminRole,WalletReservation,CatalogModel)
from apix_max.generation import GenerationService,SubmitInput,ProviderOutcome
from apix_max.feed import FeedService
from apix_max.repeat import RepeatService,RepeatInput,RepeatSubmit
from apix_max.feed_rewards import FeedRewardService,RewardPolicyChange,DEFAULT
from apix_max.referrals import ReferralService,ReferralDenied,ReferralConflict
from apix_max.wallet import Wallet
from apix_max.media import Output
from test_generation import env,payload,MockProvider,SAMPLE
from test_foundation import TOKEN,SECRET,auth


def enable(store,admin):
    with store.transaction() as s:
        s.execute(store.insert(ReferralAdminRole).values(user_id=admin).on_conflict_do_nothing())
    svc=FeedRewardService(store,admission_enabled=True,admin_enabled=True)
    view=svc.admin_view(admin)["policy"]
    svc.change(admin,RewardPolicyChange(expected_revision=view["revision"],reward_minor=500,enabled=True))
    return svc


def repeat(svc,actor,source,key):
    plan=svc.plan(source)
    inputs=RepeatInput(recipe_key=plan["recipe_key"])
    q=svc.quote(actor,source,inputs)
    return svc.submit(actor,source,RepeatSubmit(**inputs.model_dump(),request_key=key,quote_revision=q.revision,quoted_minor=q.cost_minor))


def completed_provider():
    return MockProvider(ProviderOutcome("done",media=(Output(SAMPLE,"out.png","image/png"),)))


def test_reward_snapshot_chain_debt_owner_privacy_and_self_excluded(env):
    url,store,gen,wallet,a,b=env
    with store.transaction() as s:
        c=store.get_or_create(s,Identity(3,"C","",None,"ru")).id
        refs=ReferralService(store,enabled=True)
        refs.account_in(s,a).debt_minor=250
    wallet.credit(c,"seed",1000)
    service=enable(store,a);feed=FeedService(store,enabled=True)
    repeats=RepeatService(store,gen,enabled=True,reward_admission_enabled=True)
    source=gen.submit(a,"image",payload("root"));assert gen.run_once(completed_provider());feed.publish(a,source["id"])
    first=repeat(repeats,b,source["id"],"first")
    assert repeat(repeats,b,source["id"],"first")["id"]==first["id"]
    assert service.settle_once(enabled=True)=="idle"
    current=service.admin_view(a)["policy"]
    service.change(a,RewardPolicyChange(expected_revision=current["revision"],reward_minor=700,enabled=True))
    assert gen.run_once(completed_provider());assert service.settle_once()=="disabled"
    assert service.settle_once(enabled=True)=="earned" and service.settle_once(enabled=True)=="idle"
    feed.publish(b,first["id"])
    child=repeat(repeats,c,first["id"],"second");assert gen.run_once(completed_provider())
    # Revocation after an accepted repeat cannot erase author's accrued intent.
    feed.remove(b,first["id"]);assert service.settle_once(enabled=True)=="earned"
    own=repeat(repeats,a,source["id"],"self");assert gen.run_once(completed_provider())
    assert service.settle_once(enabled=True)=="idle"
    stats=refs.stats(a)
    assert stats["feed_earned_minor"]==1200 and stats["commission_earned_minor"]==0 and stats["balance_minor"]==950 and stats["debt_minor"]==0
    assert refs.stats(b)["feed_earned_minor"]==0 and refs.stats(c)["feed_earned_minor"]==0
    assert len(stats["feed_reward_history"])==2 and all(r["root_id"]==source["id"] and set(r)=={"root_id","amount_minor","created_at"} for r in stats["feed_reward_history"])
    with store.transaction() as s:
        assert s.scalar(select(func.count(FeedRewardIntent.generation_id)))==2
        assert s.scalar(select(func.count(FeedRewardPayout.generation_id)))==2
        assert s.get(FeedRewardIntent,first["id"]).amount_minor==500 and s.get(FeedRewardIntent,child["id"]).amount_minor==700
        assert s.get(FeedRewardIntent,own["id"]) is None
    assert wallet.balance(a)==800 and wallet.balance(b)==900 and wallet.balance(c)==900


def test_failed_not_captured_and_default_closed(env):
    url,store,gen,wallet,a,b=env
    service=enable(store,a);feed=FeedService(store,enabled=True)
    source=gen.submit(a,"image",payload("root"));assert gen.run_once(completed_provider());feed.publish(a,source["id"])
    # Default closed creates no reward intent even with enabled DB policy.
    disabled=RepeatService(store,gen,enabled=True)
    no=repeat(disabled,b,source["id"],"no");assert gen.run_once(completed_provider());assert service.settle_once(enabled=True)=="idle"
    repeats=RepeatService(store,gen,enabled=True,reward_admission_enabled=True)
    failed=repeat(repeats,b,source["id"],"failed");assert gen.run_once(MockProvider(ProviderOutcome("rejected")))
    assert service.settle_once(enabled=True)=="skipped"
    suspicious=repeat(repeats,b,source["id"],"unproven");assert gen.run_once(completed_provider())
    with store.transaction() as s:
        reservation=s.scalar(select(WalletReservation).where(WalletReservation.operation_key==f"generation:{suspicious['id']}"))
        reservation.status="held"
    assert service.settle_once(enabled=True)=="review"
    with store.transaction() as s:
        assert s.get(FeedRewardIntent,no["id"]) is None
        assert s.scalar(select(func.count(FeedRewardPayout.generation_id)))==0


def test_feed_reward_policy_api_admin_and_default_activation_gate(env):
    url,store,gen,wallet,a,b=env
    with store.transaction() as s:s.add(ReferralAdminRole(user_id=a))
    app=create_app(Settings(url,TOKEN,"test_max_bot",SECRET),store,referral_admin_enabled=True)
    with TestClient(app) as client:
        path="/api/v1/max-admin/feed-rewards"
        assert client.get(path,headers=auth(2)).status_code==403
        assert client.get(path,headers=auth(1)).json()=={"activation_allowed":False,"policy":DEFAULT}
        data={"expected_revision":1,"enabled":True,"reward_minor":500}
        assert client.patch(path,headers=auth(1),json=data).status_code==403
        result=client.patch(path,headers=auth(1),json={**data,"enabled":False,"reward_minor":550})
        assert result.status_code==200 and result.json()["revision"]==2
        assert client.patch(path,headers=auth(1),json={**data,"enabled":False}).status_code==409
        assert client.get(path+"/audit",headers=auth(1)).json()[0]["before"]==DEFAULT

def test_curated_trend_is_not_paid_feed_author_reward(env):
    url,store,gen,wallet,a,b=env
    svc=enable(store,a);feed=FeedService(store,enabled=True)
    from apix_max.trends import TrendService
    TrendService(store,gen,enabled=True).grant_local_manager(1)
    with TestClient(create_app(Settings(url,TOKEN,"test_max_bot",SECRET),store,generation_enabled=True,synthetic_model_catalog=True,trends_enabled=True)) as c:
        data={"title":"Synthetic trend","category":"Фото","kind":"image","model":"synthetic-image","prompt":"synthetic private trend",
            "mode":"text","count":1,"reference_slots":[]}
        create=c.post("/api/v1/max-admin/trends",headers=auth(1),json=data)
        assert create.status_code==201
        tid=create.json()["id"]
        c.post(f"/api/v1/max-admin/trends/{tid}/publish",headers=auth(1),json={"expected_revision":1})
        path=f"/api/v1/trends/{tid}"
        plan=c.get(path+"/native-plan",headers=auth(2)).json()
        req={"recipe_key":plan["recipe_key"],"reference_ids":[]}
        quote=c.post(path+"/native-quote",headers=auth(2),json=req).json()
        result=c.post(path+"/native-run",headers=auth(2),json={**req,"request_key":"trend","quote_revision":quote["quote_revision"],"quoted_minor":quote["cost_minor"]})
        assert result.status_code==202
        job=result.json()
    assert gen.run_once(completed_provider())
    feed.publish(b,job["id"])
    repeated=repeat(RepeatService(store,gen,enabled=True,reward_admission_enabled=True),a,job["id"],"trend-derived")
    assert gen.run_once(completed_provider()) and svc.settle_once(enabled=True)=="idle"
    with store.transaction() as s:assert s.get(FeedRewardIntent,repeated["id"]) is None

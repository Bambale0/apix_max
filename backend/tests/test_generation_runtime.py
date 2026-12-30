import base64
from datetime import datetime,timedelta,timezone
from uuid import uuid4
import httpx
import pytest
from sqlalchemy import select
from apix_max.auth import Identity
from apix_max.catalog import Catalog
from apix_max.db import CatalogModel,GenerationJob,Store,WalletReservation
from apix_max.generation import GenerationService,GenerationInput,SubmitInput,ProviderOutcome
from apix_max.generation_runtime import GenerationRuntime,route_registry
from apix_max.generation_worker import cycle_once
from apix_max.media import MediaStore,Output
from apix_max.model_registry import ModelRegistry
from apix_max.neironych import NeironychAdapter
from apix_max.wallet import Wallet

PNG=b'\x89PNG\r\n\x1a\nsynthetic'

def test_configuration_exact_versions_no_unknown_or_active_override(monkeypatch,capsys):
    from apix_max import generation_worker
    registry=route_registry();assert len(registry)==47
    assert ("happywan","sdk-d27b658-omni-v1:happywan") in registry and ("happywan","sdk-d27b658-omni-v2:happywan-ratios") in registry and ("happywan","sdk-d27b658-omni-v3:happywan-70-refs") in registry and ("happywan","sdk-d27b658-omni-v4:happywan-edit") in registry
    assert ("bytedance/seedance-2-5","sdk-d27b658-seedance-image-v2:seedance-2.5") in registry and ("bytedance/seedance-2-5","sdk-d27b658-seedance-audio-v3:seedance-2.5") in registry
    v=next(v for k,v in registry if k=='muse-image-2');base=f'muse-image-2@{v}'
    assert not GenerationRuntime.from_env({}).live_dispatch
    env={'MAX_GENERATION_NEIRONYCH_ROUTE_ALLOWLIST':base,'MAX_GENERATION_NEIRONYCH_REVIEWED':'1',
        'MAX_GENERATION_NEIRONYCH_DISPATCH_ENABLED':'1','MAX_GENERATION_NEIRONYCH_RECOVERY_ENABLED':'1'}
    runtime=GenerationRuntime.from_env(env);assert runtime.dispatch_ready and runtime.recovery_ready and not runtime.live_dispatch and not runtime.live_recovery
    assert runtime.scope==frozenset({('muse-image-2','image',v)})
    for wrong in ('muse-image-2@unknown',base+','+base,'bytedance/seedance-2-5@sdk-d27b658-omni-transport-v1:seedance-2.5',' muse-image-2@'+v):
        with pytest.raises(ValueError):GenerationRuntime.from_env({**env,'MAX_GENERATION_NEIRONYCH_ROUTE_ALLOWLIST':wrong})
    wan=next(v for k,v in registry if k=='wan/3-0-video' and 'ref-v3' in v)
    scoped={**env,'MAX_GENERATION_NEIRONYCH_ROUTE_ALLOWLIST':'wan/3-0-video@'+wan}
    r=GenerationRuntime.from_env(scoped);assert not r.dispatch_ready and r.recovery_ready
    r=GenerationRuntime.from_env({**scoped,'MAX_GENERATION_NEIRONYCH_UPLOAD_HOSTS':'upload.example.test'});assert r.dispatch_ready and not r.live_dispatch
    for host in ('127.0.0.1','x.internal','https://upload.example.test','*.example.test'):
        with pytest.raises(ValueError):GenerationRuntime.from_env({**scoped,'MAX_GENERATION_NEIRONYCH_UPLOAD_HOSTS':host})
    for k,value in env.items():monkeypatch.setenv(k,value)
    monkeypatch.delenv('APIX_MAX_DATABASE_URL',raising=False);monkeypatch.delenv('MAX_GENERATION_NEIRONYCH_API_KEY',raising=False)
    monkeypatch.setattr(generation_worker,'Store',lambda *a,**k:pytest.fail('Disabled worker must not open DB'))
    monkeypatch.setattr(generation_worker.httpx,'Client',lambda *a,**k:pytest.fail('Disabled worker must not create client'))
    generation_worker.main();assert 'disabled' in capsys.readouterr().out


def test_scoped_dispatch_and_recovery_only_touch_exact_job_identity(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'worker.db'));store.initialize_local_schema();catalog=Catalog(store);catalog.seed()
    with store.transaction() as s:uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
    catalog.grant_local_admin(1);ModelRegistry(store).stage_local(1)
    with store.transaction() as s:
        for k in ('muse-image-2','nano-banana-3'):s.get(CatalogModel,k).enabled=True # synthetic only
    wallet=Wallet(store);wallet.credit(uid,'synthetic',10000);svc=GenerationService(store,enabled=True)
    def job(key):
        p=GenerationInput(model=key,prompt='Synthetic',quality='1K',aspect_ratio='1:1');q=svc.quote(uid,'image',p)
        return svc.submit(uid,'image',SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    foreign=job('nano-banana-3');wrong_version=job('muse-image-2');wrong_identity=job('muse-image-2');correct=job('muse-image-2');poll_job=job('muse-image-2');old_unknown=job('muse-image-2');foreign_unknown=job('nano-banana-3');stale=job('muse-image-2');foreign_stale=job('nano-banana-3')
    now=datetime.now(timezone.utc);task=str(uuid4());route=next(r for (k,v),r in route_registry().items() if k=='muse-image-2')
    with store.transaction() as s:
        row=s.get(GenerationJob,wrong_version);row.payload={**row.payload,'provider_route_version':'not-reviewed'}
        row=s.get(GenerationJob,wrong_identity);row.payload={**row.payload,'model':'nano-banana-3'}
        row=s.get(GenerationJob,poll_job);row.status='processing';row.provider_task_id=task;row.poll_after=now-timedelta(seconds=1)
        for jid in (old_unknown,foreign_unknown):
            row=s.get(GenerationJob,jid);row.status='unknown';row.poll_after=now-timedelta(minutes=2)
        for jid in (stale,foreign_stale):
            row=s.get(GenerationJob,jid);row.status='submitting';row.claimed_at=now-timedelta(hours=3)
    calls=[];scope={('muse-image-2','image',route.version)}
    class Mock:
        def submit(self,**params):calls.append(('submit',params));return ProviderOutcome('done',media=(Output(PNG,'x.png','image/png'),))
        def poll(self,**params):calls.append(('poll',params));return ProviderOutcome('done',media=(Output(PNG,'x.png','image/png'),))
        def recover(self,**params):calls.append(('recover',params));return ProviderOutcome('unknown')
    provider=Mock()
    assert not any(cycle_once(store,provider,set(),dispatch=True,recovery=True).values()) and not calls
    read=cycle_once(store,provider,scope,recovery=True,now=now)
    assert read=={'submitted':False,'polled_terminal':True,'recovered':False,'stale_marked':1}
    assert [operation for operation,_ in calls]==['poll','recover']
    result=cycle_once(store,provider,scope,dispatch=True);assert result['submitted'] and [operation for operation,_ in calls]==['poll','recover','submit']
    assert not cycle_once(store,provider,scope,dispatch=True)['submitted']
    with store.transaction() as s:
        assert s.get(GenerationJob,correct).status=='done' and s.get(GenerationJob,poll_job).status=='done'
        assert all(s.get(GenerationJob,j).status=='pending' for j in (foreign,wrong_version,wrong_identity))
        assert s.get(GenerationJob,old_unknown).status=='unknown' and s.get(GenerationJob,foreign_unknown).poll_after.replace(tzinfo=timezone.utc)<now
        assert s.get(GenerationJob,stale).status=='unknown' and s.get(GenerationJob,foreign_stale).status=='submitting'
        reservations=s.scalars(select(WalletReservation).where(WalletReservation.user_id==uid)).all()
        assert sum(r.status=='captured' for r in reservations)==2 and sum(r.status=='held' for r in reservations)==7


def test_real_adapter_mock_worker_exact_once_and_no_replay(tmp_path):
    store=Store('sqlite:///'+str(tmp_path/'adapter-worker.db'));store.initialize_local_schema();catalog=Catalog(store);catalog.seed()
    with store.transaction() as s:uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
    catalog.grant_local_admin(1);ModelRegistry(store).stage_local(1)
    with store.transaction() as s:s.get(CatalogModel,'muse-image-2').enabled=True
    Wallet(store).credit(uid,'synthetic',1000);svc=GenerationService(store,enabled=True)
    p=GenerationInput(model='muse-image-2',prompt='Synthetic',quality='1K',aspect_ratio='1:1');q=svc.quote(uid,'image',p)
    job=svc.submit(uid,'image',SubmitInput(**p.model_dump(),request_key='synthetic',quote_revision=q.revision,quoted_minor=q.cost_minor))
    route=next(r for (k,v),r in route_registry().items() if k==p.model);scope={(p.model,route.kind,route.version)};requests=[]
    def handle(req):
        requests.append(req);assert req.headers['Idempotency-Key']==req.headers['X-Client-Request-Id'] and req.headers['Authorization']=='Bearer synthetic'
        return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(PNG).decode()}]})
    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        adapter=NeironychAdapter(client,'synthetic',{p.model:route},MediaStore(store),enabled=True)
        assert cycle_once(store,adapter,scope,dispatch=True)['submitted'];assert not cycle_once(store,adapter,scope,dispatch=True)['submitted']
    assert len(requests)==1 and svc.get(uid,job['id'])['status']=='done'

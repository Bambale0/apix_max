from datetime import datetime,timedelta,timezone
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from apix_max.app import Settings,create_app
from apix_max.auth import Identity
from apix_max.db import Store,CatalogModel,GenerationJob,WalletReservation,WalletEntry
from apix_max.generation import GenerationService,GenerationInput,SubmitInput,ProviderOutcome
from apix_max.media import Output
from apix_max.operations_admin import OperationsAdmin,OperationsDenied,OperationsConflict
from apix_max.user_admin import UserAdmin,AccessChange,UserAdminDenied
from apix_max.wallet import Wallet
from test_foundation import TOKEN,SECRET,auth


@pytest.fixture
def env(tmp_path):
    url='sqlite:///'+str(tmp_path/'ops.db');store=Store(url);store.initialize_local_schema()
    with store.transaction() as s:
        admin=store.get_or_create(s,Identity(1,'Operations','',None,'ru')).id
        actor=store.get_or_create(s,Identity(2,'Target','',None,'ru')).id
        other=store.get_or_create(s,Identity(3,'User Admin','',None,'ru')).id
        for key,kind in [('synthetic','image'),('sponsored','assistant')]:
            spec={'verified':True,'modes':['text'],'counts':[1],'max_prompt':1000,'max_refs':0,'reference_kinds':[],'pricing':'fixed'}
            if kind=='assistant':spec.update(sponsored_actor_limit=5,sponsored_global_limit=10)
            s.add(CatalogModel(key=key,kind=kind,enabled=True,revision=1,contract={'display_name':'Synthetic','credits_minor':100 if kind=='image' else 0,'generation':spec}))
    ops=OperationsAdmin(store,enabled=True);ops.grant_local(1)
    UserAdmin(store,enabled=True).grant_local(3)
    Wallet(store).credit(actor,'synthetic',10000);Wallet(store).credit(other,'synthetic',1000)
    return url,store,ops,admin,actor,other


def test_queue_exact_evidence_bounded_filters_and_no_private_data(env):
    _,store,ops,admin,actor,other=env;svc=GenerationService(store,enabled=True);wallet=Wallet(store)
    stamp=datetime.now(timezone.utc)
    def job(key='synthetic',kind='image'):
        p=GenerationInput(model=key,prompt='private synthetic prompt');q=svc.quote(actor,kind,p)
        return svc.submit(actor,kind,SubmitInput(**p.model_dump(),request_key=uuid4().hex,quote_revision=q.revision,quoted_minor=q.cost_minor))['id']
    pending=job();submitting=job();processing=job();unknown=job();done=job();failed=job();free=job('sponsored','assistant')
    with store.transaction() as s:
        s.get(GenerationJob,pending).created_at=stamp-timedelta(minutes=6)
        for jid in (submitting,processing,unknown,done,failed,free):
            r=s.get(GenerationJob,jid);r.status='submitting';r.claimed_at=stamp-timedelta(hours=3)
    assert svc._settle(processing,'submitting',ProviderOutcome('accepted',task_id='secret-provider-id'))
    assert svc._settle(unknown,'submitting',ProviderOutcome('unknown',result={'reason':'billing_mismatch'}))
    assert svc._settle(done,'submitting',ProviderOutcome('done',media=(Output(b'synthetic','private.png','image/png'),)))
    assert svc._settle(failed,'submitting',ProviderOutcome('rejected'))
    assert svc._settle(free,'submitting',ProviderOutcome('done',result={'text':'private synthetic result'}))
    with store.transaction() as s:
        r=s.get(GenerationJob,processing);r.poll_after=stamp-timedelta(minutes=3)
        bad=GenerationJob(user_id=actor,request_key=uuid4().hex,request_hash='a'*64,kind='image',model_key='synthetic',catalog_revision=1,cost_minor=100,payload={'prompt':'private'},status='unknown',error_code='private error detail')
        s.add(bad);s.flush();missing=bad.id
    # Deliberately create a foreign reservation with the same operation key;
    # exact owner binding must not falsely show the missing job as funded.
    wallet.reserve(other,f'generation:{missing}',100)
    before=wallet.balance(actor);entries=wallet.entries(actor);rows=ops.listing(admin,limit=30,now=stamp)['items'];cards={r['id']:r for r in rows}
    assert cards[pending]['attention']=='queued_over_5m'
    assert cards[submitting]['attention']=='submission_overdue'
    assert cards[processing]['attention']=='poll_overdue' and cards[processing]['has_provider_task']
    assert cards[unknown]['attention']=='reconciliation_required' and cards[unknown]['ledger_evidence']=='matched'
    assert cards[done]['reservation_status']=='captured' and cards[done]['debit_minor']==-100 and cards[done]['ledger_evidence']=='matched'
    assert cards[failed]['reservation_status']=='refunded' and cards[failed]['refund_minor']==100 and cards[failed]['ledger_evidence']=='matched'
    assert cards[free]['ledger_evidence']=='not_applicable'
    assert cards[missing]['ledger_evidence']=='missing' and cards[missing]['error_code']=='unclassified'
    assert 'private synthetic' not in str(rows) and 'secret-provider-id' not in str(rows) and 'user_id' not in str(rows)
    assert {r['id'] for r in ops.listing(admin,status='unknown',model='synthetic',kind='image')['items']}=={unknown,missing}
    first=ops.listing(admin,limit=2);second=ops.listing(admin,limit=2,before=first['next_before'])
    assert not {x['id'] for x in first['items']}&{x['id'] for x in second['items']}
    summary=ops.overview(admin,now=stamp);assert summary['sample_count']==8 and summary['status_counts']['unknown']==2 and summary['ledger_issue_count']==1 and summary['matched_held_minor']==400
    assert wallet.balance(actor)==before and wallet.entries(actor)==entries
    with store.transaction() as s:
        r=s.scalar(select(WalletReservation).where(WalletReservation.user_id==actor,WalletReservation.operation_key==f'generation:{done}'))
        r.status='held' # synthetic corruption, not an ordinary supported write
    assert ops.listing(admin,job_id=done)['items'][0]['ledger_evidence']=='mismatch'


def test_ops_role_disabled_distinct_and_http(env):
    url,store,ops,admin,actor,other=env;settings=Settings(url,TOKEN,'test_max_bot',SECRET)
    for uid in (actor,other):
        with pytest.raises(OperationsDenied):ops.listing(uid)
    with pytest.raises(OperationsDenied):OperationsAdmin(store).overview(admin)
    with pytest.raises(UserAdminDenied):UserAdmin(store,enabled=True).change(other,admin,AccessChange(expected_revision=1,blocked=True,reason='security'))
    with pytest.raises(OperationsConflict):ops.listing(admin,limit=101)
    c=TestClient(create_app(settings,store,operations_admin_enabled=True,user_admin_enabled=True))
    assert c.get('/api/v1/me',headers=auth(1)).json()['operations_admin'] is True
    assert c.get('/api/v1/me',headers=auth(3)).json()['operations_admin'] is False
    root='/api/v1/max-admin/operations'
    assert c.get(root+'/overview',headers=auth(2)).status_code==403
    assert c.get(root+'/jobs',headers=auth(3)).status_code==403
    assert c.get(root+'/jobs?status=unknown',headers=auth(1)).json()['items']==[]
    assert c.get(root+'/jobs?status=garbage',headers=auth(1)).status_code==422
    assert c.post(root+'/jobs/1/retry',headers=auth(1)).status_code==404
    assert c.get('/api/v1/max-admin/users',headers=auth(1)).status_code==403

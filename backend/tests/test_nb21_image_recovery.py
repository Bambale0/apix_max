"""One lost synchronous NB2.1 response, read-only exact receipt recovery."""
from datetime import datetime,timedelta,timezone
import hashlib
import shutil
import struct
import subprocess
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import select,func
from apix_max.auth import Identity
from apix_max.db import Store,CatalogModel,GenerationJob,MediaObject,WalletReservation,WalletEntry,BotResultPart
from apix_max.generation import GenerationService,GenerationInput,SubmitInput
from apix_max.image_candidates import reviewed_image_candidates
from apix_max.media import MediaStore
from apix_max.neironych import NeironychAdapter,ORIGIN
from apix_max.wallet import Wallet
from apix_max.max_results import MaxResultTransport,request_result,materialize_once,drain_result_once,result_status

KEY='nano-banana-2.1'
TOKEN='synthetic-provider-only'

@pytest.mark.parametrize('large',[False,True])
def test_nb21_lost_post_owned_receipt_recovers_original_once(tmp_path,large):
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):pytest.skip('ffmpeg required')
    source=tmp_path/('original.bmp' if large else 'original.jpg')
    if large:
        width,height=8000,3000;size=width*height;offset=14+40+1024
        with source.open('wb') as f:
            f.write(struct.pack('<2sIHHI',b'BM',offset+size,0,0,offset))
            f.write(struct.pack('<IiiHHIIiiII',40,width,height,1,8,0,size,0,0,256,256))
            f.write(bytes(x for i in range(256) for x in (i,i,i,0)));f.truncate(offset+size)
    else:
        subprocess.run(['ffmpeg','-nostdin','-v','error','-f','lavfi','-i','color=c=red:s=64x64',
            '-frames:v','1','-threads','1','-y',str(source)],check=True,timeout=10)
    original=source.read_bytes();mime='image/bmp' if large else 'image/jpeg';digest=hashlib.sha256(original).hexdigest()
    store=Store('sqlite:///'+str(tmp_path/'recovery.db'));store.initialize_local_schema()
    _,spec,route=reviewed_image_candidates()[KEY]
    with store.transaction() as s:
        uid=store.get_or_create(s,Identity(1,'QA','',None,'ru')).id
        other=store.get_or_create(s,Identity(2,'Other','',None,'ru')).id
        s.add(CatalogModel(key=KEY,kind='image',enabled=True,revision=1,contract={
            'display_name':'Synthetic NB2.1','credits_minor':100,'generation':spec.model_dump()}))
    wallet=Wallet(store);wallet.credit(uid,'synthetic',10000)
    cap=80*1024*1024;scope={(KEY,'image',route.version)}
    svc=GenerationService(store,enabled=True,route_scope=scope,owner_scope=uid,image_result_max_bytes=cap)
    p=GenerationInput(model=KEY,prompt='Synthetic',mode='text',quality='1K',aspect_ratio='1:1')
    q=svc.quote(uid,'image',p);job=svc.submit(uid,'image',SubmitInput(**p.model_dump(),request_key='synthetic',quote_revision=q.revision,quoted_minor=q.cost_minor));jid=job['id']
    with store.transaction() as s:
        request_result(store,s,uid,jid)
        op=s.get(GenerationJob,jid).provider_client_id
    gen=str(uuid4());asset=str(uuid4());path='/api/v1/media/'+asset+'/content'
    signed=ORIGIN+'/api/v1/media/results/'+gen+'/1234/'+'a'*64
    receipt={'id':gen,'client_request_id':op,'idempotency_key':op,'model_slug':KEY,'status':'completed',
        'mode':'images/generations','resolution':'1K','duration_seconds':1,'aspect_ratio':None,
        'actual_charge_rub':'2.00','public_error_code':None,'result_url':signed,'result_urls':[signed],
        'authenticated_result_url':ORIGIN+path}
    calls=[];state={'receipt':receipt,'content':original,'length':len(original),'mime':mime,'status':200}
    class Chunks(httpx.SyncByteStream):
        def __iter__(self):
            for i in range(0,len(state['content']),65536):yield state['content'][i:i+65536]
    def provider(req):
        calls.append((req.method,req.url.path))
        assert req.headers['Authorization']=='Bearer '+TOKEN
        if req.method=='POST':
            assert req.headers['idempotency-key']==op
            raise httpx.ReadTimeout('Lost successful response',request=req)
        if req.url.path.startswith('/api/v1/generations/by-client-request-id/'):
            assert req.url.path.endswith(op)
            return httpx.Response(200,json=state['receipt'])
        assert req.url.path==path and req.url.host==httpx.URL(ORIGIN).host
        headers={'Content-Type':state['mime']}
        if state['length'] is not None:headers['Content-Length']=str(state['length'])
        if state['status']==302:headers['Location']='https://external.invalid/steal'
        return httpx.Response(state['status'],headers=headers,stream=Chunks())
    base=datetime.now(timezone.utc)
    with httpx.Client(transport=httpx.MockTransport(provider)) as client:
        adapter=NeironychAdapter(client,TOKEN,{KEY:route},MediaStore(store),enabled=True,image_result_max_bytes=cap,stream_image_results=True)
        assert svc.run_once(adapter) and svc.get(uid,jid)['recovery_required']
        assert wallet.balance(uid)==10000-q.cost_minor and materialize_once(store,enabled=True)=='idle'
        if not large:
            invalid=[{'client_request_id':str(uuid4())},{'idempotency_key':str(uuid4())},{'model_slug':'other'},
                {'status':'processing'},{'actual_charge_rub':None},{'billing_status':'held'},{'mode':'images/edits'},{'resolution':'4K'},
                {'result_urls':[signed,signed]},{'authenticated_result_url':'https://external.invalid'+path},
                {'authenticated_result_url':ORIGIN+path+'?token=bad'},{'authenticated_result_url':ORIGIN+'/api/v1/media/not-a-uuid/content'}]
            for i,changes in enumerate(invalid):
                state['receipt']={**receipt,**changes}
                prev=len(calls)
                assert not svc.reconcile_unknown_once(adapter,now=base+timedelta(seconds=60*(i+1)))
                assert len(calls)==prev+1 and svc.get(uid,jid)['recovery_required']
            state['receipt']=receipt
            for i,patch in enumerate([{'content':original[:-8]},{'mime':'image/png'},{'content':b'broken bytes','length':12},{'status':302},{'length':None}]):
                state.update(content=original,length=len(original),mime=mime,status=200)
                state.update(patch)
                assert not svc.reconcile_unknown_once(adapter,now=base+timedelta(seconds=60*(len(invalid)+i+1)))
                assert svc.get(uid,jid)['recovery_required'] and wallet.balance(uid)==10000-q.cost_minor
            state.update(content=original,length=len(original),mime=mime,status=200)
        assert svc.reconcile_unknown_once(adapter,now=base+timedelta(hours=1))
        assert not svc.reconcile_unknown_once(adapter,now=base+timedelta(hours=2)) and not svc.run_once(adapter)
    assert sum(m=='POST' for m,_ in calls)==1 and wallet.balance(uid)==10000-q.cost_minor
    with store.transaction() as s:
        row=s.get(GenerationJob,jid);assert row.status=='done'
        obj=s.get(MediaObject,row.result['media_ids'][0]);assert obj.user_id==uid and obj.data==original and obj.content_type==mime and obj.sha256==digest
        assert s.scalar(select(func.count()).select_from(MediaObject).where(MediaObject.purpose=='result'))==1
        reservation=s.scalar(select(WalletReservation).where(WalletReservation.operation_key==f'generation:{jid}'))
        assert reservation.status=='captured' and reservation.amount_minor==q.cost_minor
        assert s.scalar(select(func.count()).select_from(WalletEntry).where(WalletEntry.operation_key==f'generation:{jid}'))==1
        assert s.get(MediaObject,obj.id).user_id!=other
    assert materialize_once(store,enabled=True)=='materialized' and materialize_once(store,enabled=True)=='idle'
    delivery=[];kind='file' if large else 'image'
    def max_api(req):
        delivery.append(req.url.path)
        if req.url.path=='/uploads':
            assert req.url.params['type']==kind
            return httpx.Response(200,json={'url':'https://upload.example.invalid/'+kind})
        if req.url.host=='upload.example.invalid':
            assert 'Authorization' not in req.headers and original in req.content
            return httpx.Response(200,json={'fileId':1,'token':'result-token'} if large else {'photos':{'1':{'token':'result-token'}}})
        assert req.url.path=='/messages' and req.url.params['user_id']=='1'
        assert __import__('json').loads(req.content)['attachments']==[{'type':kind,'payload':{'token':'result-token'}}]
        return httpx.Response(200,json={'message':{'body':{'mid':'sent-result'},'recipient':{'user_id':1,'chat_type':'dialog'}}})
    with httpx.Client(transport=httpx.MockTransport(max_api)) as client:
        transport=MaxResultTransport(client,'synthetic',upload_hosts={kind:['upload.example.invalid']},enabled=True,image_result_max_bytes=cap)
        assert drain_result_once(store,transport,enabled=True)=='ready'
        assert drain_result_once(store,transport,enabled=True,now=base+timedelta(hours=3))=='sent'
        assert drain_result_once(store,transport,enabled=True,now=base+timedelta(hours=4))=='idle'
    assert delivery==['/uploads','/'+kind,'/messages']
    with store.transaction() as s:
        assert result_status(s,uid,jid)=='sent' and s.scalar(select(func.count()).select_from(BotResultPart))==1

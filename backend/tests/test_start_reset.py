from datetime import datetime, timezone
from uuid import uuid4

import pytest
from sqlalchemy import select, func
from apix_max.db import BotFlowState, GenerationJob, BotMediaImport, MediaObject, CatalogAdmin, CatalogModel
from apix_max.media import MediaStore, Output
from apix_max.wallet import Wallet
from test_bot_flow import env, send, choose, callback, message, draft_to_quote
from test_generation import SAMPLE


def test_start_resets_quote_and_blocks_existing_confirmation_without_debit(env):
    store, uid, _ = env
    quoted = draft_to_quote(env)
    stale = choose(quoted, 'Запустить')
    started = message('/start')
    home = send(env, started)
    assert '✨ Создать' in str(home) and 'Продолжить' not in str(home)
    with store.transaction() as s:
        assert s.get(BotFlowState, uid).data == {}
    assert send(env, started) is None
    assert 'устарела' in send(env, callback(stale))['text'].lower()
    assert Wallet(store).balance(uid) == 1000
    with store.transaction() as s:
        assert s.scalar(select(func.count()).select_from(GenerationJob)) == 0


@pytest.mark.parametrize('step', ['payment','cashout','native_admin','repeat','library_search','library_submit','own_animate','pinterest','prompt','photo_edit','video_edit'])
def test_start_discards_nested_fsm_and_unlinks_active_imports_without_deleting_media(env, step):
    store, uid, _ = env
    media = MediaStore(store).create_reference(uid, Output(SAMPLE,'ref.png','image/png'))['id']
    stamp = datetime.now(timezone.utc)
    ids = [str(uuid4()) for _ in range(3)]
    with store.transaction() as s:
        # Simulate persisted nested draft from an earlier version, including
        # analysis return path and pending payment or admin confirmation.
        s.add(BotFlowState(user_id=uid,updated_at=stamp,data={
            'step':step,'nonce':'old123','draft_id':ids[0],'prompt':'old prompt','long_prompt':True,
            'resume':{'step':'photo_edit','draft_id':ids[1],'nonce':'older'},
            'return_photo':{'step':'photo_edit','draft_id':ids[2]},
            '_content_confirmation':{'action':'old','nonce':'secret'},
        }))
        for i,did in enumerate(ids):
            s.add(BotMediaImport(user_id=uid,draft_id=did,ordinal=1,kind='image',
                                 source={'url':'https://example.test/old'},status=['done','fetching','pending'][i],
                                 media_id=media if i==0 else None,claim_token='claim' if i==1 else None,
                                 attempts=1,created_at=stamp))
    page=send(env,message('/start'))
    assert '✨ Создать' in str(page) and 'Продолжить' not in str(page)
    with store.transaction() as s:
        assert s.get(BotFlowState,uid).data=={}
        imports=s.scalars(select(BotMediaImport).where(BotMediaImport.user_id==uid)).all()
        assert len(imports)==3 and all(r.status=='cancelled' and r.source=={} and r.claim_token is None for r in imports)
        assert s.get(MediaObject,media) is not None
    assert Wallet(store).balance(uid)==1000


def test_start_invalidates_native_admin_confirmation(env):
    store, uid, _ = env
    with store.transaction() as s:s.add(CatalogAdmin(user_id=uid))
    page=send(env,message('/adminprice qa-image 2.50'))
    old=choose(page,'✅ Сохранить тарифы')
    assert '✨ Создать' in str(send(env,message('/start')))
    assert 'устарела' in send(env,callback(old))['text'].lower()
    with store.transaction() as s:
        assert s.get(CatalogModel,'qa-image').contract['credits_minor']==100
    fresh=choose(send(env,message('/adminprice qa-image 2.50')),'✅ Сохранить тарифы')
    assert fresh != old
    assert 'сохранён' in send(env,callback(fresh))['text']


def test_start_after_acceptance_preserves_job_and_reservation(env):
    store,uid,_=env
    quoted=draft_to_quote(env)
    assert 'принята' in send(env,callback(choose(quoted,'Запустить')))['text']
    with store.transaction() as s:
        job=s.scalar(select(GenerationJob))
        original=(job.id,job.status,job.payload)
    assert '✨ Создать' in str(send(env,message('/start')))
    with store.transaction() as s:
        job=s.scalar(select(GenerationJob))
        assert (job.id,job.status,job.payload)==original
        assert s.scalar(select(func.count()).select_from(GenerationJob))==1
    assert Wallet(store).balance(uid)==900

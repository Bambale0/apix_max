"""Source parity: assistant/photo sponsored (source free), video 3 credits.
Explicit bounded local staging only. No provider or route activation.
"""
from sqlalchemy import select
from .db import CatalogAdmin,CatalogModel,CatalogChange,User
from .catalog import CatalogDenied,CatalogConflict
from .generation import VerifiedModel
from .neironych import Route

VERSION='sdk-d27b658-text-v1'
MODELS=(('max-assistant','assistant','text','AI-помощник',0,None),
        ('max-photo-prompt','analysis','image','Фото → промпт',0,'image'),
        ('max-video-prompt','analysis','video','Видео → промпт',300,'video_frames'))

def text_candidates(*,actor_limit:int,global_limit:int):
    if type(actor_limit) is not int or type(global_limit) is not int or not 1<=actor_limit<=100 or not actor_limit<=global_limit<=10000:
        raise ValueError('Explicit sponsored limits required')
    result={}
    for key,kind,mode,label,price,vision in MODELS:
        version=VERSION+':'+key
        spec=VerifiedModel(verified=True,modes=[mode],counts=[1],max_prompt=4000,max_refs=int(vision is not None),
          reference_kinds=[] if vision is None else [mode],pricing='fixed',provider_route_version=version,
          sponsored_actor_limit=actor_limit if price==0 else 0,sponsored_global_limit=global_limit if price==0 else 0,
          max_reference_bytes=20*1024*1024 if vision else None)
        route=Route('qwen4-max',kind,'chat',max_output_tokens=2048,chat_token_field='max_tokens',version=version,vision_mode=vision)
        result[key]=(kind,label,price,spec,route)
    return result

def stage_local(store,actor_max_id,*,actor_limit:int,global_limit:int):
    if store.engine.dialect.name!='sqlite':raise CatalogDenied('Local staging only')
    candidates=text_candidates(actor_limit=actor_limit,global_limit=global_limit)
    with store.transaction() as s:
        actor=s.scalar(select(User).where(User.max_user_id==actor_max_id,User.is_blocked.is_(False)))
        if actor is None or s.get(CatalogAdmin,actor.id) is None:raise CatalogDenied('Catalog admin required')
        staged=0
        for key,(kind,label,price,spec,route) in candidates.items():
            existing=s.get(CatalogModel,key)
            if existing is not None:
                if existing.enabled or existing.kind!=kind or existing.contract.get('generation')!=spec.model_dump():raise CatalogConflict('Existing text contract needs review')
                continue
            contract={'display_name':label,'credits_minor':price,'credits':price/100,'modes':spec.modes,'available_in_studio':False,
                'generation':spec.model_dump(),'provider':{'upstream_model':route.upstream_model,'endpoint':route.endpoint,'version':route.version},
                'candidate_evidence':{'source_commit':'c310c499d9a5717c71b58d4edd941d07503c667f','sdk_commit':'d27b65889075fec36cf87f657bd9e6fa2710378f','status':'offline_candidate','source_credits_minor':price}}
            s.add(CatalogModel(key=key,kind=kind,enabled=False,revision=1,contract=contract));s.flush()
            s.add(CatalogChange(model_key=key,admin_user_id=actor.id,revision=1,before={},after=contract));staged+=1
        return {'staged':staged,'enabled':0}

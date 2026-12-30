"""Restore an actor's own original work into the native editor without copying files.

Historical reference blobs are borrowed read-only. Cancel/clear detaches the
new slot, not the original media. Incompatible recipes remain in the app.
"""
from collections import Counter
from datetime import datetime,timezone
from pydantic import ValidationError
from .db import BotMediaImport
from .generation import GenerationInput,GenerationError,GenerationMissing
from .own_media import OwnMedia
from .preview_reference import refresh
from .private_recipe import is_service_recipe


def eligible(job):
    return job.status=='done' and job.kind in ('image','video') and not is_service_recipe(job) and job.repeat_source_id is None and job.trend_source_id is None


def prepare(bot,s,user,d,ident):
    unavailable=lambda:bot._unavailable('Сохранённый рецепт недоступен в чате. Проверьте работу в приложении.')
    if d:return d,bot._render(d,user.credits_minor,'У вас уже есть черновик. Завершите или отмените его.')
    # The reviewed native paid editor imports actual files. Synthetic preview
    # counters are not an entitlement to borrow a persisted media object.
    if not bot.native_paid_enabled or not bot.media_enabled or not bot.preview_reference_hosts:return d,unavailable()
    try:
        with s.begin_nested():
            recipe=OwnMedia(bot.store).recipe_in(s,user.id,ident)
            refs=recipe['references'];kind=recipe['kind']
            ids=[]
            for ref in refs:
                url=ref['url']
                if not url.startswith('/api/v1/media/'):raise GenerationMissing('Рецепт недоступен')
                ids.append(url.removeprefix('/api/v1/media/'))
            value=GenerationInput(**{k:v for k,v in recipe.items() if k in GenerationInput.model_fields},reference_ids=ids)
            pair=next(((r,sp) for r,sp in bot._selectable(s,kind) if r.key==value.model),None)
            if pair is None:raise GenerationMissing('Рецепт недоступен')
            _,spec=pair
            params={k:getattr(value,k) for k in ('count','duration','aspect_ratio','quality','resolution','generate_audio') if getattr(value,k) is not None}
            slots=Counter(ref['kind'] for ref in refs)
            if kind=='image':
                from .photo_editor import _configure,render
                seed=bot._state('photo_models',kind=kind,photo_editor=True,prompt=value.prompt,params=params,planned_refs=slots.get('image',0))
                prepared,_=_configure(bot,s,seed,value.model,requested_mode=value.mode)
                prepared['aspect_ratio_min_refs']=spec.aspect_ratio_min_refs
            elif kind=='video':
                from .video_editor import configure,render
                seed=bot._state('video_models',kind=kind,video_editor=True,prompt=value.prompt,params=params,planned_video_refs=dict(slots))
                prepared,_=configure(bot,s,seed,value.model,requested_mode=value.mode if value.mode in ('text','edit') else 'reference')
            else:raise GenerationMissing('Рецепт недоступен')
            if prepared.get('model')!=value.model or not prepared.get('draft_id'):raise GenerationMissing('Рецепт недоступен')
            # Keep original repeated IDs and exact display order. _input below
            # rejects any grouping that cannot represent the historical recipe.
            for ordinal,(ref,mid) in enumerate(zip(refs,ids),1):
                s.add(BotMediaImport(user_id=user.id,draft_id=prepared['draft_id'],ordinal=ordinal,kind=ref['kind'],
                    source={'borrowed_owned_reference':True},status='done',media_id=mid,attempts=0,created_at=datetime.now(timezone.utc)))
            s.flush()
            prepared=refresh(bot,s,user,prepared)
            actual=bot._input(s,user,prepared)
            if actual.model_dump()!=value.model_dump():raise GenerationMissing('Непредставимые параметры')
            # Read-only validation/price calculation uses the current reviewed
            # contract, reference limits/bytes and actor; no displayed quote,
            # reservation, job or provider request. Explicit quote is still required.
            bot.generation._quote_in(s,user.id,kind,actual)
            return prepared,render(bot,s,prepared,user.credits_minor,'Восстановлены ваши исходные параметры и материалы. Ничего не запущено.')
    except (GenerationError,ValidationError):
        return d,unavailable()

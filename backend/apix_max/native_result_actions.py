"""Native result keyboard and actor-scoped actions for a specific delivered part.

No network, no paid admission here. A result callback creates a separate chat
reply, not an edit of the media message. All mutable actions reuse existing
services and recheck current ownership, model capability and result membership.
"""
from datetime import datetime, timezone
import re
from sqlalchemy import select, func, case
from .db import GenerationJob, MediaObject, BotMediaImport, FeedPublication, LibraryPrompt
from .generation import GenerationError, GenerationService
from .media import MediaError, MAX_MEDIA_BYTES, native_av_reference_limit
from .own_media import OwnMedia
from .private_recipe import is_service_recipe
from . import native_own_recipe, native_animate

PREFIX = 'apix:result:'
ACTION = re.compile(r'apix:result:([a-z_]+):([1-9][0-9]{0,9}):([0-3]):([a-f0-9-]{36})(?::([0-9]{1,3}))?')
STYLE = {
    'clothes': ('👗 Одежда', 'одежду', 'Change ONLY the main person\'s clothing to: {detail}. Keep face, hair, body, pose, background, and all other objects unchanged. Do not recolor anything except clothing.'),
    'haircut': ('💇 Прическа', 'прическу', 'Change ONLY the main person\'s hairstyle or haircut to: {detail}. Keep the face, hair color, clothing, body, pose, background, and all other objects unchanged.'),
    'hair_color': ('🎨 Цвет волос', 'цвет волос', 'Change ONLY the main person\'s hair color to: {detail}. Keep hairstyle, face, skin, clothing, body, pose, background, and all other objects unchanged. Do not recolor anything except hair.'),
    'nails': ('💅 Ногти', 'ногти', 'Change ONLY the main person\'s nails or manicure to: {detail}. Keep hand shape, face, hair, clothing, body, pose, background, and all other objects unchanged.'),
}


def style_prompt(style, detail):
    """The same narrowly scoped edit directions as the TG result style picker."""
    return 'Edit the reference image. ' + STYLE[style][2].format(detail=detail.strip())


def dedicated_flow(store, username, ctx, reference_hosts):
    """Match the isolated preprod app capabilities, no new flags or providers."""
    from .bot_flow import BotFlow
    from .feed import FeedService
    from .library import LibraryService
    from .trends import TrendService
    from .repeat import RepeatService
    from .native_content import NativeContent
    from .native_repeat import NativeRepeat
    generation=GenerationService(store,enabled=True,route_scope=ctx.runtime.scope,owner_scope=ctx.owner_id)
    feed=FeedService(store,enabled=True,repeat_enabled=True)
    trends=TrendService(store,generation,enabled=True)
    content=NativeContent(username,feed,trends,LibraryService(store,enabled=True))
    flow=BotFlow(store,generation,username,media_enabled=True,delivery_enabled=True,content=content,
        preview_reference_hosts=reference_hosts,native_paid_enabled=True)
    flow.native_repeat=NativeRepeat(RepeatService(store,generation,enabled=True),trends)
    return flow


def private_prompt(job):
    if is_service_recipe(job) or job.repeat_source_id is not None or job.trend_source_id is not None:
        return None
    prompt=(job.payload or {}).get('prompt')
    return prompt if isinstance(prompt,str) and prompt.strip() and len(prompt)<=20000 else None


def _paid(bot,user):
    return bool(bot.native_paid_enabled and bot.media_enabled and bot.preview_reference_hosts and
                bot.generation.enabled and (bot.generation.owner_scope is None or bot.generation.owner_scope==user.id))


def _source(bot,s,user,jid,index,mid):
    job=OwnMedia._job(s,user.id,jid)
    if job.kind not in ('image','video') or user.is_blocked:raise MediaError('Результат недоступен')
    opt=next((x for x in OwnMedia(bot.store).result_options_in(s,user.id,jid) if x['index']==index and x['id']==mid),None)
    if opt is None:raise MediaError('Результат недоступен')
    return job,opt


def _photo_model(bot,s,job,opt):
    if job.kind!='image' or opt['size']>MAX_MEDIA_BYTES or not native_own_recipe.eligible(job):return None
    match=next(((r,sp) for r,sp in bot._selectable(s,'image') if r.key==job.model_key),None)
    if match is None:return None
    _,spec=match
    from .photo_editor import ref_limit
    if ref_limit(spec)<1:return None
    caps=(spec.max_reference_bytes,spec.reference_max_file_bytes)
    if any(v is not None and opt['size']>v for v in caps):return None
    if spec.reference_content_types and opt['content_type'] not in spec.reference_content_types:return None
    return spec


def _recipe_allowed(bot,s,user,job):
    if not _paid(bot,user) or not native_own_recipe.eligible(job):return False
    return native_own_recipe.available(bot,s,user,job.id)


def _repeat_source(bot,s,user,job):
    repeat=getattr(bot,'native_repeat',None)
    if not repeat or not _paid(bot,user):return None
    key,ident=('feed',job.repeat_source_id) if job.repeat_source_id is not None else ('trend',job.trend_source_id)
    if ident is None:return None
    service=repeat.services[key]
    try:
        plan=service.plan_in(s,ident)
        if plan['reference_count'] and not bot.media_enabled:return None
        return key,ident
    except GenerationError:return None


def _button(action,label,job,index,mid,page=None):
    from .bot_flow import button
    return button(label,f'{PREFIX}{action}:{job.id}:{index}:{mid}'+(':'+str(page) if page is not None else ''))


def rows(bot,s,user,job,index,mid):
    """Build from the current actor's result, not from stale admission payload."""
    from .native_content import hint
    try:job,opt=_source(bot,s,user,job.id,index,mid)
    except (GenerationError,MediaError):return []
    b=lambda action,label:_button(action,label,job,index,mid)
    result=[]
    recipe=_recipe_allowed(bot,s,user,job)
    photo=_paid(bot,user) and bool(_photo_model(bot,s,job,opt))
    if job.kind=='image':
        if photo:result.append([b('remix','✨ Ремикс')])
        if recipe:result.append([b('again','🔁 Ещё вариант')])
        elif _repeat_source(bot,s,user,job):result.append([b('protected_repeat','🔁 Ещё вариант')])
        if photo:result.append([b('style','💅 Изменить образ')])
        if _paid(bot,user) and opt['size']<=MAX_MEDIA_BYTES and native_animate._models(bot,s,opt):result.append([b('animate','🎬 Оживить')])
    else:
        if recipe:result.extend([[b('again','🔄 Ещё вариант')],[b('reprompt','✏️ Новый промпт')],[b('settings','⚙️ Изменить параметры')]])
        elif _repeat_source(bot,s,user,job):result.append([b('protected_repeat','🔄 Ещё вариант')])
    prompt=private_prompt(job)
    if prompt:
        # Same direct copy UX as Telegram for a short owner-owned prompt.
        # Longer text is paged on an explicit owner callback. MAX never
        # forwards inline keyboard buttons with a forwarded message.
        if len(prompt.encode('utf-16-le'))//2<=1000:
            result.append([{'type':'clipboard','text':'📋 Скопировать промпт','payload':prompt}])
        else:result.append([b('prompt','📋 Показать промпт')])
    # Use the same publication/library admission checks as /status. TG hides
    # publication on protected images; do not alter existing MAX feed policy.
    if bot.content:
        for row in bot.content.owned_actions(s,user,job):
            action=row[0];payload=action.get('payload','')
            if payload==f'apix:content:publish:{job.id}' and (job.kind=='video' or private_prompt(job)):
                result.append([b('publish','📤 В ленту')])
            elif payload==f'apix:content:fromjob:{job.id}':result.append([b('library','📚 В библиотеку')])
            elif payload.startswith('apix:content:prompt:'):
                result.append([b('library','📚 Промпт в библиотеке')])
        if bot.content.feed.enabled and s.get(FeedPublication,job.id) and (job.kind=='video' or private_prompt(job)):
            result.append([b('share','📤 Поделиться')])
    if job.kind=='image' and recipe:result.append([b('settings','⚙️ Настройки')])
    if _paid(bot,user) and bot._selectable(s,job.kind):result.append([b('new','🆕 Новая серия' if job.kind=='image' else '🆕 Новое видео')])
    result.extend([[hint(bot.username,'⬇️ Скачать оригинал','task',job.id)],[b('home','🏠 Главное меню')]])
    return result


def _split_clipboard(text):
    # MAX's clipboard cap is 1024 chars. Reserve a margin for UTF-16 clients.
    parts=[];chunk=[];units=0
    for ch in text:
        n=2 if ord(ch)>0xFFFF else 1
        if units+n>1000:parts.append(''.join(chunk));chunk=[];units=0
        chunk.append(ch);units+=n
    if chunk:parts.append(''.join(chunk))
    return parts


def _prompt(bot,job,index,mid,page):
    from .bot_flow import body
    chunks=_split_clipboard(private_prompt(job) or '')
    if not 0<=page<len(chunks):return bot._unavailable('Промпт недоступен.')
    chunk=chunks[page]
    buttons=[[{'type':'clipboard','text':'📋 Скопировать' if len(chunks)==1 else '📋 Скопировать часть','payload':chunk}]]
    nav=[]
    if page:nav.append(_button('prompt','◀️',job,index,mid,page-1))
    if page+1<len(chunks):nav.append(_button('prompt','▶️',job,index,mid,page+1))
    if nav:buttons.append(nav)
    buttons.append([_button('actions','← К результату',job,index,mid)])
    return body(f'📋 Промпт · {page+1}/{len(chunks)}\n\n'+chunk,buttons,bot.username,append_app=False)


def _borrow(bot,s,user,job,opt,draft):
    service=OwnMedia(bot.store);mid=service.clone_id(user.id,opt['id'])
    if s.scalar(select(MediaObject.id).where(MediaObject.id==mid)) is None:
        used=s.scalar(select(func.coalesce(func.sum(MediaObject.size_bytes),0)).where(MediaObject.purpose=='reference')) or 0
        av_cap=native_av_reference_limit()
        pending=s.scalar(select(func.coalesce(func.sum(case((BotMediaImport.kind.in_(('video','audio')),av_cap),else_=MAX_MEDIA_BYTES)),0)).where(BotMediaImport.status.in_(('pending','fetching')))) or 0
        if used+pending+opt['size']>512*1024*1024:raise MediaError('Хранилище заполнено')
    clone=service.clone_result_in(s,user.id,job.id,opt['index'])
    if clone['id']!=mid or clone['kind']!='image':raise MediaError('Результат недоступен')
    s.add(BotMediaImport(user_id=user.id,draft_id=draft['draft_id'],ordinal=1,kind='image',source={'borrowed_owned_reference':True},
                         status='done',media_id=mid,attempts=0,created_at=datetime.now(timezone.utc)))
    s.flush()
    from .preview_reference import refresh
    return refresh(bot,s,user,draft)


def _remix(bot,s,user,d,job,opt,style=None):
    from .photo_editor import _configure,render
    try:
        with s.begin_nested():
            spec=_photo_model(bot,s,job,opt)
            if not _paid(bot,user) or not spec:raise MediaError('Редактирование недоступно')
            params={k:job.payload.get(k) for k in ('aspect_ratio','quality','count') if job.payload.get(k) is not None}
            seed=bot._state('photo_models',kind='image',photo_editor=True,prompt='',planned_refs=1,params=params,
                            result_confirm_required=True,result_style=style)
            prepared,_=_configure(bot,s,seed,job.model_key,requested_mode='image',refs=1)
            if prepared.get('model')!=job.model_key or not prepared.get('draft_id'):raise MediaError('Модель недоступна')
            prepared['aspect_ratio_min_refs']=spec.aspect_ratio_min_refs
            prepared=_borrow(bot,s,user,job,opt,prepared)
            notice=('💅 Меняем '+STYLE[style][1]+'. Напишите детали изменения. Остальное в кадре сохраним.' if style else '✨ Ремикс: ваш результат добавлен как референс. Напишите, что изменить.')
            return prepared,render(bot,s,prepared,user.credits_minor,notice+' Генерация только после проверки цены и подтверждения.')
    except (GenerationError,MediaError):return d,bot._unavailable('Редактирование недоступно для этого результата или модели.')


def handle(bot,s,user,event,d,context):
    from .bot_flow import body
    invalid=lambda:(d,bot._unavailable('Результат или действие больше недоступны.'))
    match=ACTION.fullmatch(event.value)
    if not match or not bot.delivery_enabled:return invalid()
    action,jid,index,mid,page=match.groups();jid=int(jid);index=int(index)
    if jid>=2**31 or page is not None and action!='prompt':return invalid()
    try:job,opt=_source(bot,s,user,jid,index,mid)
    except (GenerationError,MediaError):return invalid()
    available=rows(bot,s,user,job,index,mid)
    allowed={ACTION.fullmatch(b.get('payload',''))[1] for row in available for b in row if b.get('type')=='callback' and ACTION.fullmatch(b.get('payload',''))}
    if action=='actions':return d,body('Действия с результатом',available,bot.username,append_app=False)
    if action.startswith('style_') and action[6:] in STYLE and 'style' in allowed:pass
    elif action=='prompt' and private_prompt(job):pass
    elif action not in allowed:return invalid()
    if action=='home':return d,bot._home(s,user,d)
    if action=='prompt':return d,_prompt(bot,job,index,mid,int(page or 0))
    if action in ('publish','library','share'):
        if action=='publish':route=['apix','content','publish',str(jid)]
        elif action=='share':route=['apix','content','share',str(jid),'mine','0']
        else:
            item=s.scalar(select(LibraryPrompt).where(LibraryPrompt.source_job_id==jid,LibraryPrompt.user_id==user.id))
            route=['apix','content','prompt',str(item.id)] if item and item.status!='deactivated' else ['apix','content','fromjob',str(jid)]
        return d,bot.content.callback(s,user,route,context)
    if d:return d,bot._render(d,user.credits_minor,'У вас уже есть черновик. Завершите или отмените его.')
    if action in ('again','reprompt','settings'):return native_own_recipe.prepare(bot,s,user,d,jid,intent=action)
    if action=='protected_repeat':
        source=_repeat_source(bot,s,user,job)
        return bot.native_repeat.start(bot,s,user,d,*source) if source else invalid()
    if action=='new':return bot._start(s,job.kind,d,user.credits_minor)
    if action=='animate':return native_animate.start(bot,s,user,d,jid,index=index)
    if action=='remix':return _remix(bot,s,user,d,job,opt)
    if action=='style':return d,body('💅 Что поменять в образе?',
        [[_button('style_'+k,style[0],job,index,mid)] for k,style in STYLE.items()]+[[_button('actions','← Назад',job,index,mid)]],bot.username,append_app=False)
    if action.startswith('style_'):return _remix(bot,s,user,d,job,opt,action[6:])
    return invalid()

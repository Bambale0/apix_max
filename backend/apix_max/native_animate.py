"""Owner-selected result image -> new editable native video draft, never launch."""
from datetime import datetime,timezone
from sqlalchemy import select,func,case
from .db import MediaObject,BotMediaImport
from .generation import GenerationError
from .media import MediaError,MAX_MEDIA_BYTES,native_av_reference_limit
from .own_media import OwnMedia
from .preview_reference import refresh
from .bot_flow import body

PAGE=8


def eligible(job):
    ids=(job.result or {}).get('media_ids',[])
    return job.status=='done' and job.kind=='image' and isinstance(ids,list) and bool(ids)


def _options(bot,s,user,ident):
    return [x for x in OwnMedia(bot.store).result_options_in(s,user.id,ident)
            if x['kind']=='image' and 0<x['size']<=MAX_MEDIA_BYTES]


def _models(bot,s,source):
    out=[]
    for row,spec in bot._selectable(s,'video'):
        if 'image' not in spec.modes or 'image' not in spec.reference_kinds or not spec.max_refs or not spec.reference_limits.get('image',spec.max_refs):continue
        sizes=[spec.max_reference_bytes,spec.reference_max_file_bytes]
        if spec.reference_policy:
            if not spec.reference_policy.limits.get('image'):continue
            sizes.extend([spec.reference_policy.max_bytes,spec.reference_policy.max_file_bytes])
        if any(cap is not None and source['size']>cap for cap in sizes):continue
        if spec.reference_content_types and source['content_type'] not in spec.reference_content_types:continue
        out.append({'key':row.key,'label':bot._label(row)})
    return out


def _model_page(bot,s,user,d,index,offset):
    source=next((x for x in _options(bot,s,user,d['job_id']) if x['index']==index),None)
    if source is None:raise MediaError('Результат недоступен')
    if d.get('source_id') and d['source_id']!=source['id']:raise MediaError('Результат изменился')
    choices=_models(bot,s,source);offset=max(0,min(offset,max(0,(len(choices)-1)//PAGE*PAGE)))
    return bot._rotate(d,phase='model',index=index,source_id=source['id'],offset=offset,choices=choices[offset:offset+PAGE],more=offset+PAGE<len(choices))


def render(bot,d,notice=''):
    ctrl=lambda label,action:bot._control(d,action,label)
    prefix=(notice+'\n\n' if notice else '')
    if d['phase']=='result':
        text='🖼 Выберите результат для оживления. Исходная работа не изменится.'
        rows=[[ctrl('Результат '+str(i+1),'ownanim_result:'+str(i))] for i in d['indices']]
    else:
        text='🎬 Выберите проверенную видеомодель для своего фото. Промпт и настройки зададите заново.'
        rows=[[ctrl(row['label'],'ownanim_model:'+str(i))] for i,row in enumerate(d['choices'])]
        nav=[]
        if d['offset']>0:nav.append(ctrl('◀️','ownanim_page:'+str(d['offset']-PAGE)))
        if d['more']:nav.append(ctrl('▶️','ownanim_page:'+str(d['offset']+PAGE)))
        if nav:rows.append(nav)
        if not rows:text+='\nПодходящих моделей сейчас нет.'
    rows.append([ctrl('Отменить','ownanim_cancel')])
    return body(prefix+text,rows,bot.username,append_app=False)


def start(bot,s,user,d,ident,*,index=None):
    if d:return d,bot._render(d,user.credits_minor,'У вас уже есть черновик. Завершите или отмените его.')
    unavailable=bot._unavailable('Результат недоступен для этого редактора.')
    if not bot.native_paid_enabled or not bot.media_enabled or not bot.preview_reference_hosts:return d,unavailable
    try:options=_options(bot,s,user,ident)
    except (GenerationError,MediaError):return d,unavailable
    if not options:return d,unavailable
    state=bot._state('own_animate',phase='result',job_id=ident,indices=[x['index'] for x in options])
    if index is not None:
        if index not in state['indices']:return d,unavailable
        try:state=_model_page(bot,s,user,state,index,0)
        except MediaError:return d,unavailable
    return state,render(bot,state)


def handle(bot,s,user,event,d):
    unavailable=lambda:bot._unavailable('Кнопка или результат больше недоступны.')
    if d.get('step')!='own_animate':return d,unavailable()
    if event.name=='/cancel':return {},bot._home(s,user,notice='Черновик отменён.')
    if event.name in ('/resume','/menu','/start'):return d,render(bot,d)
    if event.name!='callback':return d,render(bot,d,'Выберите результат и модель кнопками.')
    parts=event.value.split(':')
    if len(parts)<3 or parts[1]!=d.get('nonce'):return d,unavailable()
    action,args=parts[2],parts[3:]
    if action=='ownanim_cancel' and not args:return {},bot._home(s,user,notice='Черновик отменён.')
    try:
        if action=='ownanim_result' and d['phase']=='result' and len(args)==1 and args[0].isdigit() and int(args[0]) in d['indices']:
            new=_model_page(bot,s,user,d,int(args[0]),0);return new,render(bot,new)
        if action=='ownanim_page' and d['phase']=='model' and len(args)==1 and args[0].isdigit() and abs(int(args[0])-d['offset'])==PAGE:
            new=_model_page(bot,s,user,d,d['index'],int(args[0]));return new,render(bot,new)
        if action!='ownanim_model' or d['phase']!='model' or len(args)!=1 or not args[0].isdigit() or not 0<=int(args[0])<len(d['choices']):return d,unavailable()
        with s.begin_nested():
            source=next((x for x in _options(bot,s,user,d['job_id']) if x['index']==d['index']),None)
            model=d['choices'][int(args[0])]['key']
            if source is None or source['id']!=d['source_id'] or not any(x['key']==model for x in _models(bot,s,source)):raise MediaError('Результат недоступен')
            service=OwnMedia(bot.store);mid=service.clone_id(user.id,source['id'])
            # Same private preprod storage reservation as native reference queue.
            if s.scalar(select(MediaObject.id).where(MediaObject.id==mid)) is None:
                used=s.scalar(select(func.coalesce(func.sum(MediaObject.size_bytes),0)).where(MediaObject.purpose=='reference')) or 0
                av_cap=native_av_reference_limit()
                pending=s.scalar(select(func.coalesce(func.sum(case((BotMediaImport.kind.in_(('video','audio')),av_cap),else_=MAX_MEDIA_BYTES)),0)).where(BotMediaImport.status.in_(('pending','fetching')))) or 0
                if used+pending+source['size']>512*1024*1024:raise MediaError('Тестовое хранилище заполнено')
            from .video_editor import configure,render as render_video
            seed=bot._state('video_models',kind='video',video_editor=True,prompt='',planned_video_refs={'image':1},params={})
            prepared,_=configure(bot,s,seed,model,requested_mode='reference')
            if prepared.get('model')!=model or not prepared.get('draft_id'):raise MediaError('Модель недоступна')
            clone=service.clone_result_in(s,user.id,d['job_id'],source['index'])
            if clone['id']!=mid or clone['kind']!='image':raise MediaError('Результат недоступен')
            # Canonical clone is persistent and may already be used in a prior
            # job. Clear/cancel detaches only, never deletes it.
            s.add(BotMediaImport(user_id=user.id,draft_id=prepared['draft_id'],ordinal=1,kind='image',
                source={'borrowed_owned_reference':True},status='done',media_id=mid,attempts=0,created_at=datetime.now(timezone.utc)))
            s.flush();prepared=refresh(bot,s,user,prepared)
            return prepared,render_video(bot,s,prepared,user.credits_minor,'Ваше фото добавлено. Введите новый промпт; генерация не запущена.')
    except (GenerationError,MediaError):return d,unavailable()

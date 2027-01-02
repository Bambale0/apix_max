"""Task-first, editable video composer for isolated MAX preview.
No files, private URLs, provider calls, quotes or billable jobs are created.
"""
from uuid import uuid4
import re
from .reference_policy import MARKER

ORDER=('kling-4.0/reference-to-video','bytedance/seedance-2','wan/3-0-video','wan/3-0-video-prime',
       'grok-imagine-video-1-5-preview','happywan','bytedance/seedance-2-5')
SCENARIOS={'text':'✍️ Ролик по описанию','image':'🖼 Оживить фото','video':'🎞 Видео как референс'}
FIELDS={'duration':'⏱ Длительность','aspect_ratio':'📐 Формат','resolution':'💎 Разрешение','quality':'Качество','generate_audio':'🔊 Звук','count':'Количество'}
KIND={'image':'Фото','video':'Видео','audio':'Аудио'}
ORDERED_KINDS=('image','video','audio')
LEGACY_MARKER=re.compile(r'(?<![\w@])@?(image|video|audio)[ _]*([1-9][0-9]*)(?!\w)',re.I)

def models(bot,s,scenario=None):
    ranks={key:i for i,key in enumerate(ORDER)}
    rows=bot._selectable(s,'video')
    if scenario in SCENARIOS:rows=[(r,p) for r,p in rows if scenario in p.modes]
    return sorted(rows,key=lambda pair:(ranks.get(pair[0].key,len(ranks)),bot._label(pair[0]).lower(),pair[0].key))

def match(bot,s,key):
    return next(((r,p) for r,p in models(bot,s) if r.key==key),None)

def limits(spec):
    return {k:spec.reference_limits.get(k,spec.max_refs) for k in ORDERED_KINDS if k in spec.reference_kinds and spec.max_refs}

def slots_total(slots):return sum(slots.values())

def primary_mode(spec,slots,planned_mode):
    if planned_mode=='edit':return 'edit'
    return next((k for k in ('video','image','audio') if slots.get(k) and k in spec.modes),
                next((k for k in ('image','video','audio') if k in spec.modes), 'text')) if planned_mode=='reference' else 'text'

def options(spec,field,mode,slots):
    if field=='generate_audio':return [True,False] if spec.generate_audio_option else []
    if field=='count':return list(spec.counts)
    return list(spec.options_for(field,primary_mode(spec,slots,mode),slots_total(slots)))

def display(field,value):
    if field=='generate_audio':return 'По настройкам модели' if value is None else 'Со звуком' if value else 'Без звука'
    return f'{value} с' if field=='duration' else str(value)

def valid_slots(spec,slots):
    cap=limits(spec)
    return isinstance(slots,dict) and set(slots)<=set(ORDERED_KINDS) and all(type(n) is int and 0<=n<=cap.get(k,0) for k,n in slots.items()) and slots_total(slots)<=spec.max_refs

def configure(bot,s,d,key,*,requested_mode=None,slots=None,step='video_edit'):
    pair=match(bot,s,key)
    if pair is None:return d,'Модель перестала быть доступна.'
    row,spec=pair
    refs=d.get('planned_video_refs',{}) if slots is None else slots
    if not valid_slots(spec,refs):return d,'Типы или количество слотов не подходят выбранной модели. Черновик сохранён.'
    refs={k:n for k,n in refs.items() if n}
    modes=(['text'] if 'text' in spec.modes else [])+(['reference'] if limits(spec) and any(m!='text' for m in spec.modes) else [])
    if 'edit' in spec.modes and limits(spec).get('video'):modes.append('edit')
    if requested_mode and requested_mode not in modes:return d,'Режим недоступен для этой модели.'
    mode=requested_mode or ('reference' if refs else d.get('input_mode'))
    if mode=='text' and refs:return d,'Сначала уберите тестовые слоты, чтобы перейти к текстовому режиму.'
    if mode not in modes:mode='reference' if refs and 'reference' in modes else 'text' if 'text' in modes else 'reference'
    if not modes or (refs and mode not in ('reference','edit')):return d,'Референсы не поддерживаются выбранной моделью.'
    prompt=d.get('prompt','')
    if len(prompt)>spec.max_prompt:return d,'Промпт превышает лимит новой модели. Текст сохранён.'
    old=d.get('params',{});params={};changed=[]
    for field in FIELDS:
        vals=options(spec,field,mode,refs)
        if vals:
            preferred={'duration':5,'aspect_ratio':'9:16','resolution':'720p','count':1,'generate_audio':True}.get(field)
            default=preferred if type(preferred) is type(vals[0]) and preferred in vals else vals[0]
            prev=old.get(field)
            params[field]=None if field=='generate_audio' and field in old and prev is None else prev if type(prev) is type(vals[0]) and prev in vals else default
        if field in old and old[field]!=params.get(field):changed.append(FIELDS[field])
    state=bot._rotate(d,video_editor=True,step=step,preview=bot.model_preview_enabled,kind='video',model=key,label=bot._label(row),input_mode=mode,
        planned_video_refs=refs,params=params,prompt=prompt,max_prompt=spec.max_prompt,quote=None,
        draft_id=d.get('draft_id') or str(uuid4()),replace_prompt=False,long_prompt=bool(d.get('long_prompt') and spec.max_prompt>4000))
    for k in ('field','field_choices','models','page','more'):state.pop(k,None)
    return state,'Несовместимые параметры обновлены: '+', '.join(changed)+'.' if changed else ''

def start(bot,s,credits):
    d=bot._state('video_home',kind='video',video_editor=True,preview=bot.model_preview_enabled,prompt='',planned_video_refs={},params={})
    return d,render(bot,s,d,credits)

def upgrade(bot,s,d):
    if d.get('step')=='model' and not d.get('model'):
        new=bot._state('video_models',kind='video',video_editor=True,preview=bot.model_preview_enabled,prompt='',planned_video_refs={},params={})
        return new
    if not d.get('model'):return d
    prior={**d,'input_mode':'text' if d.get('input_mode')=='text' else 'reference','planned_video_refs':{}}
    new,_=configure(bot,s,prior,d['model'])
    return new if new.get('video_editor') else d

def _rows(items,n):return [items[i:i+n] for i in range(0,len(items),n)]

def render(bot,s,d,credits,notice=''):
    from .bot_flow import body,home_balance
    control=lambda action,label:bot._control(d,action,label)
    prefix=(notice+'\n\n' if notice else '')+('🧪 Предпрод: реальные генерации и списания только после подтверждения.\n\n' if bot.native_paid_enabled else (('🧪 Тестовый режим: файлы и настройки доступны, запуск закрыт.' if bot.preview_reference_hosts else '🧪 Тестовый режим: настройки доступны, загрузка и запуск закрыты.')+'\n\n'))
    step=d['step']
    if step=='video_home':
        rows=[]
        if match(bot,s,'happywan'):rows.append([control('video_happywan','HappyWan · Видео')])
        available=[control('video_scenario:'+k,label) for k,label in SCENARIOS.items() if models(bot,s,k)]
        rows+=_rows(available,2)+[[control('video_models','🧠 Все модели вручную')],[control('video_back','← К задаче' if d.get('model') else '← Назад')]]
        return body(prefix+'🎬 Какое видео хочешь получить?\n\nСначала выбери задачу или конкретную модель.\nДвижение камеры отдельным контрактом пока не подтверждено.',rows,bot.username,append_app=False)
    if step=='video_models':
        scenario=d.get('scenario')
        rows=[[control('video_model:'+r.key,bot._label(r))] for r,_ in models(bot,s,scenario)]
        rows.append([control('video_home','← К сценариям'),control('video_back','← К задаче' if d.get('model') else '← Назад')])
        return body(prefix+f'🎬 Выберите модель\n💋 Баланс: {home_balance(credits)}\nЦена будет показана перед запуском.',rows,bot.username,append_app=False)
    pair=match(bot,s,d.get('model'))
    if pair is None:return body(prefix+'Модель недоступна.',[[control('video_models','🧠 Сменить модель')],[control('cancel','Отменить черновик')]],bot.username)
    row,spec=pair
    mode=d['input_mode'];slots=d['planned_video_refs'];params=d['params'];caps=limits(spec)
    if step=='video_options':
        field=d['field'];vals=options(spec,field,mode,slots)
        buttons=[control('video_set:'+field+':'+str(i),('✅ ' if params.get(field)==v else '')+display(field,v)) for i,v in enumerate(vals)]
        rows=[]
        if field=='duration' and params.get(field) in vals:
            i=vals.index(params[field])
            steps=[]
            if i>0:steps.append(control('video_duration_step:-1','−1 с'))
            steps.append(control('video_back',f'{params[field]} с'))
            if i+1<len(vals):steps.append(control('video_duration_step:1','+1 с'))
            rows.append(steps)
        rows+=_rows(buttons,4 if field=='duration' else 3)+[[control('video_back','← Назад')]]
        return body(prefix+bot._label(row)+' · '+FIELDS[field],rows,bot.username,append_app=False)
    if step=='video_refs':
        rows=[];lines=[]
        for k in ORDERED_KINDS:
            if k not in caps:continue
            n=slots.get(k,0)
            labels=' · '.join(f'@{k.title()} {i}' for i in range(1,n+1))
            lines.append(f'{KIND[k]}: {n}/{caps[k]}'+('\n'+labels if labels else ''))
            edits=[]
            if not bot.preview_reference_hosts and n<caps[k] and slots_total(slots)<spec.max_refs:edits.append(control('video_ref_add:'+k,'➕ '+KIND[k]+' (слот)'))
            if n:edits.append(control('video_ref_remove:'+k,'➖ '+KIND[k]))
            if edits:rows.append(edits)
            if k=='audio' and n:rows.append([control('video_ref_clear:audio','🎙 Обнулить аудиореференсы')])
        if slots_total(slots):rows.append([control('video_ref_clear:all','🗑 Очистить референсы' if bot.preview_reference_hosts else '🗑 Очистить слоты')])
        if bot.preview_reference_hosts:rows.append([control('video_ref_status','Проверить файлы')])
        rows.append([control('video_back','← Назад')])
        text=(f'📎 Референсы: {slots_total(slots)}/{spec.max_refs}\nФайлов загружено: {d.get("ref_ready",0)}\n'+d.get('media_summary','')+'\nПришлите вложение в чат.\n' if bot.preview_reference_hosts else f'📎 Тестовые слоты: {slots_total(slots)}/{spec.max_refs}\nФайлов загружено: 0. Слоты — только макет, не референсы провайдера.\n')+'\n'.join(lines)
        if spec.reference_policy and spec.reference_policy.audio_requires_visual:text+='\nАудио требует фото/видео.'
        return body(prefix+text,rows,bot.username,append_app=False)
    if step=='video_mode':
        rows=[[control('video_mode_set:text',('✅ ' if mode=='text' else '')+'По описанию')]] if 'text' in spec.modes else []
        if caps:rows.append([control('video_mode_set:reference',('✅ ' if mode=='reference' else '')+'С референсами')])
        if 'edit' in spec.modes:rows.append([control('video_mode_set:edit',('✅ ' if mode=='edit' else '')+'Редактирование видео')])
        return body(prefix+bot._label(row)+' · Режим',rows+[[control('video_back','← Назад')]],bot.username,append_app=False)
    text=f'🎬 {bot._label(row)}\n\nРежим: '+('По описанию' if mode=='text' else 'Редактирование видео' if mode=='edit' else 'С референсами')
    if mode=='edit':text+='\nФормат и длительность наследуются от исходного видео. Нужен видеореференс. Резерв: до 45 с результата плюс исходные видео, остаток вернётся.'
    text+='\n'+'\n'.join(f'{FIELDS[k]}: {display(k,v)}' for k,v in params.items() if k!='count')
    if caps:text+='\n📎 '+' · '.join(f'{KIND[k]} {slots.get(k,0)}/{v}' for k,v in caps.items())+(f' · файлов загружено: {d.get("ref_ready",0)}\n'+d.get('media_summary','') if bot.preview_reference_hosts else ' · файлов загружено: 0')
    if row.key.startswith(('bytedance/seedance','seedance-')):text+=('\nФото и аудио MP3/WAV: до 15 МБ, 2–30 с на файл, суммарно до 30 с. Видеореференсы пока недоступны.' if caps.get('audio') else '\nВ подтверждённом маршруте Seedance доступны только фотореференсы.')
    if row.key.startswith('kling-4'):text+='\nОтдельные первый/последний кадры, персонажи и голоса не подтверждены этим маршрутом.'
    if spec.reference_policy and spec.reference_policy.audio_requires_visual:text+='\nДля аудио нужен визуальный референс.'
    prompt=d.get('prompt','')
    text+=f'\n\nПромпт: {len(prompt)}/{spec.max_prompt} символов'+('\n'+prompt[:400]+('…' if len(prompt)>400 else '') if prompt else ' — не задан')+'\nОтправьте описание несколькими сообщениями.'
    if d.get('long_prompt'):text+='\nРежим длинного промпта включён: отправляйте части, затем проверьте настройки.'
    if d.get('replace_prompt'):text+='\nСледующий текст заменит промпт; до этого старый сохранён.'
    if step=='video_review':text+='\n\nНастройки сохранены. Задача не создана.'+('' if bot.preview_reference_hosts else ' Файлы не проверялись.')
    rows=[]
    if row.key=='happywan':
        mode_buttons=[control('video_mode_set:'+m,('✓ ' if mode==m else '')+label) for m,label in [('text','По описанию'),('reference','PRO · референсы')]]
        rows.append(mode_buttons)
        if 'edit' in spec.modes:rows.append([control('video_mode_set:edit',('✓ ' if mode=='edit' else '')+'PRO · редактирование видео')])
        rows+=_rows([control('video_inline_res:'+v,('✓ ' if params.get('resolution')==v else '')+v) for v in options(spec,'resolution',mode,slots)],3)
        if mode!='edit':rows.append([control('video_field:duration',f'Длительность · {params["duration"]} с'),control('video_field:aspect_ratio',f'Формат · {params["aspect_ratio"]}')])
        if spec.generate_audio_option:rows.append([control('video_audio','Звук: авто' if params.get('generate_audio') is None else 'Звук: вкл.' if params['generate_audio'] else 'Звук: выкл.')])
    else:
        rows+=_rows([control('video_field:'+k,FIELDS[k]) for k in FIELDS if options(spec,k,mode,slots) and (k!='count' or len(options(spec,k,mode,slots))>1)],2)
        if len(spec.modes)>1:rows.append([control('video_mode','🔀 Режим')])
    if caps:rows.append([control('video_refs','📎 Референсы')])
    if spec.max_prompt>4000:rows.append([control('video_long','Длинный промпт')])
    rows.append([control('video_replace','✏️ Изменить промпт'),control('video_clear','Очистить промпт')])
    rows.append([control('video_models','🧠 Сменить модель'),control('video_check','Проверить цену' if bot.native_paid_enabled else 'Проверить настройки')])
    rows.append([control('video_return_home','← Назад'),control('cancel','Отменить черновик')])
    return body(prefix+text,rows,bot.username,append_app=False)

def _marker_error(spec,prompt,slots):
    if spec.reject_reference_markers and '@' in prompt:return 'Эта модель не принимает ярлыки референсов.'
    if (spec.reference_policy and spec.reference_policy.numbered_markers) or limits(spec):
        if any(int(m.group(2))>slots.get(m.group(1).lower(),0) for m in MARKER.finditer(prompt)):
            return 'Промпт ссылается на отсутствующий тестовый слот.'
        if any(int(m.group(2))>slots.get(m.group(1).lower(),0) for m in LEGACY_MARKER.finditer(prompt)):
            return 'Промпт ссылается на отсутствующий тестовый слот.'
        if spec.reference_policy:
            if spec.reference_policy.numbered_markers and '@' in MARKER.sub('',prompt):return 'Используйте ярлыки @Image N, @Video N, @Audio N.'
            try:spec.reference_policy.provider_prompt(prompt)
            except ValueError as exc:return str(exc)
    return None

def handle(bot,s,user,d,event):
    from .bot_flow import create_hub
    credits=user.credits_minor
    def changed(state,notice=''):return state,render(bot,s,state,credits,notice)
    def reject(notice):return changed(d,notice)
    step=d['step'];name=event.name;value=event.value
    if name=='attachment' and bot.preview_reference_hosts:
        from .preview_reference import queue
        if step not in ('video_edit','video_review','video_refs') or not d.get('model'):return reject('Сначала выберите модель.')
        pair=match(bot,s,d['model'])
        if not pair:return reject('Модель недоступна.')
        _,spec=pair
        state,notice,ok=queue(bot,s,user,d,event,limits(spec),spec.max_refs)
        if not ok:return changed(bot._rotate(state,step='video_edit'),notice)
        state,adjust=configure(bot,s,state,d['model'],requested_mode='edit' if d.get('input_mode')=='edit' else 'reference',step='video_edit')
        return changed(state,notice+' '+adjust)
    if name in ('text','/prompt','attachment'):
        if step not in ('video_edit','video_review'):return reject('Вернитесь к задаче, чтобы изменить промпт.')
        if name=='attachment' and not value.strip():return reject('Тестовый режим: файл не загружен и не использован.')
        notice='Тестовый режим: файл не загружен; подпись сохранена как описание.' if name=='attachment' else ''
        from .prompt_compose import compose
        state,error,ok=compose(d,event)
        return changed(bot._rotate(state,step='video_edit'),notice if ok else error)
    if name=='/quote':action='video_check';args=[]
    else:
        parts=value.split(':')
        if len(parts)<3 or parts[1]!=d.get('nonce'):return reject('Кнопка устарела. Используйте актуальное меню.')
        action=parts[2];args=parts[3:]
    if action=='confirm':return reject('Запуск в тестовом режиме закрыт. Списаний нет.')
    if action=='cancel' and not args:
        if bot.preview_reference_hosts:
            from .preview_reference import remove
            remove(bot,s,user,d)
        return {},bot._home(s,user,notice='Черновик отменён.')
    if action=='video_return_home' and not args:return bot._rotate(d,quote=None),create_hub(bot.username,user.language)
    if action=='video_back' and not args:
        if not d.get('model'):return {},create_hub(bot.username,user.language)
        return changed(bot._rotate(d,step='video_edit',replace_prompt=False))
    if action=='video_home' and not args:return changed(bot._rotate(d,step='video_home',scenario=None))
    if action=='video_models' and not args:return changed(bot._rotate(d,step='video_models',scenario=None))
    if action=='video_scenario' and step=='video_home' and len(args)==1 and args[0] in SCENARIOS and models(bot,s,args[0]):
        return changed(bot._rotate(d,step='video_models',scenario=args[0]))
    if action=='video_happywan' and step=='video_home' and not args:
        state,notice=configure(bot,s,d,'happywan');return changed(state,notice)
    if action=='video_model' and step=='video_models' and len(args)==1:
        if not any(r.key==args[0] for r,_ in models(bot,s,d.get('scenario'))):return reject('Модель недоступна для этого сценария.')
        requested='text' if d.get('scenario')=='text' else 'reference' if d.get('scenario') in ('image','video') else None
        state,notice=configure(bot,s,d,args[0],requested_mode=requested);return changed(state,notice)
    pair=match(bot,s,d.get('model'))
    if pair is None:return reject('Выберите доступную модель.')
    row,spec=pair;mode=d['input_mode'];slots=d['planned_video_refs'];caps=limits(spec)
    edit=step in ('video_edit','video_review')
    if action=='video_field' and edit and len(args)==1 and args[0] in FIELDS and options(spec,args[0],mode,slots):
        return changed(bot._rotate(d,step='video_options',field=args[0],field_choices=options(spec,args[0],mode,slots),replace_prompt=False))
    if action=='video_set' and step=='video_options' and len(args)==2 and args[0]==d.get('field') and args[0] in FIELDS and args[1].isdigit():
        vals=options(spec,args[0],mode,slots);i=int(args[1])
        if vals==d.get('field_choices') and i<len(vals):return changed(bot._rotate(d,step='video_edit',params={**d['params'],args[0]:vals[i]},quote=None))
    if action=='video_duration_step' and step=='video_options' and d.get('field')=='duration' and args in (['1'],['-1']):
        vals=options(spec,'duration',mode,slots)
        if vals==d.get('field_choices') and d['params'].get('duration') in vals:
            i=vals.index(d['params']['duration'])+int(args[0])
            if 0<=i<len(vals):return changed(bot._rotate(d,params={**d['params'],'duration':vals[i]},quote=None))
    if action=='video_inline_res' and edit and row.key=='happywan' and len(args)==1 and args[0] in options(spec,'resolution',mode,slots):
        return changed(bot._rotate(d,step='video_edit',params={**d['params'],'resolution':args[0]},quote=None))
    if action=='video_audio' and edit and not args and spec.generate_audio_option:
        return changed(bot._rotate(d,step='video_edit',params={**d['params'],'generate_audio':not d['params']['generate_audio']},quote=None))
    if action=='video_mode' and edit and not args:return changed(bot._rotate(d,step='video_mode'))
    if action=='video_mode_set' and (step=='video_mode' or edit and row.key=='happywan') and len(args)==1 and args[0] in ('text','reference','edit'):
        state,notice=configure(bot,s,d,row.key,requested_mode=args[0]);return changed(state,notice)
    if action=='video_refs' and edit and caps and not args:return changed(bot._rotate(d,step='video_refs'))
    if bot.preview_reference_hosts and action=='video_ref_status' and step=='video_refs' and not args:return changed(d)
    if action in ('video_ref_add','video_ref_remove','video_ref_clear') and step=='video_refs' and len(args)==1:
        if bot.preview_reference_hosts and action=='video_ref_add':return reject('Пришлите вложение в чат.')
        k=args[0];new=dict(slots)
        if action=='video_ref_clear' and k=='all':new={}
        elif k in caps:
            n=slots.get(k,0)+(1 if action=='video_ref_add' else -1) if action!='video_ref_clear' else 0
            if n<0:return reject('Нет тестового слота.')
            new[k]=n
        else:return reject('Тип референса не поддерживается.')
        if not valid_slots(spec,new):return reject('Превышен лимит тестовых слотов.')
        for marker in LEGACY_MARKER.finditer(d.get('prompt','')):
            kind,index=marker.group(1).lower(),int(marker.group(2))
            if new.get(kind,0)<slots.get(kind,0) and index>new.get(kind,0):return reject('Сначала уберите из промпта ярлыки удаляемых слотов. Черновик сохранён.')
        if bot.preview_reference_hosts:
            from .preview_reference import remove
            d=remove(bot,s,user,d,None if k=='all' else k,new.get(k,0))
        state,notice=configure(bot,s,d,row.key,requested_mode='edit' if mode=='edit' else 'reference' if slots_total(new) else mode,slots=new,step='video_refs')
        return changed(state,notice)
    if edit and not args:
        if action=='video_replace':return changed(bot._rotate(d,step='video_edit',replace_prompt=True))
        if action=='video_clear':return changed(bot._rotate(d,step='video_edit',prompt='',replace_prompt=False,prompt_overflow=False,quote=None))
        if action=='video_long' and spec.max_prompt>4000:return changed(bot._rotate(d,step='video_edit',long_prompt=not d.get('long_prompt',False)))
        if action=='video_check':
            if d.get('prompt_overflow'):
                from .prompt_compose import OVERFLOW
                return reject(OVERFLOW)
            if not d.get('prompt','').strip():return reject('Введите описание.')
            if mode=='edit' and not slots.get('video'):return reject('Для редактирования нужен видеореференс.')
            if mode=='reference' and not slots_total(slots):return reject('Пришлите вложение в чат.' if bot.preview_reference_hosts else 'Добавьте тестовый слот. Файлы не загружаются.')
            if bot.preview_reference_hosts and d.get('ref_ready',0)!=slots_total(slots):return reject('Дождитесь загрузки всех файлов или удалите непринятые.')
            if spec.reference_policy and spec.reference_policy.audio_requires_visual and slots.get('audio') and not (slots.get('image') or slots.get('video')):
                return reject('Для аудио нужен визуальный референс.')
            error=_marker_error(spec,d['prompt'],slots)
            if error:return reject(error)
            if bot.native_paid_enabled:
                draft={**d,'step':'prompt','preview':False,'quote':None}
                return bot._quote(s,user,draft)
            state,notice=configure(bot,s,d,row.key,requested_mode=mode,slots=slots,step='video_review')
            return changed(state,notice)
    return reject('Выберите актуальную кнопку.')

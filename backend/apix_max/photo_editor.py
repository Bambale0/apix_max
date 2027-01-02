"""Model-first photo composer for the dedicated read-only MAX preview.

Mirrors the source editor rather than forcing each parameter into a wizard.
Only reviewed model controls are shown. Test slots are an explicit UI plan,
not file IDs, uploaded bytes or paid-generation inputs.
"""
from uuid import uuid4

ORDER=('nano-banana-3','muse-image-2','nano-banana-pro','nano-banana-2','nano-banana-2.1',
       'nano-banana-2-lite','seedream/5-pro-text-to-image','seedream/5-pro-image-to-image',
       'gpt-image-2-text-to-image','gpt-image-2.5-sunburst','gpt-image-2-image-to-image')
FAST=(('nano-banana-pro','Pro'),('nano-banana-2','Banana 2'),('nano-banana-2.1','Nano Banana 2.1'))
FIELDS={'aspect_ratio':'📐 Формат','quality':'💎 Качество','count':'🔢 Количество'}
MODE={'text':'По описанию','image':'По фото'}

def models(bot,s):
    ranks={key:i for i,key in enumerate(ORDER)}
    return sorted(bot._selectable(s,'image'),key=lambda pair:(ranks.get(pair[0].key,len(ranks)),bot._label(pair[0]).lower(),pair[0].key))

def match(bot,s,key):
    return next(((row,spec) for row,spec in models(bot,s) if row.key==key),None)

def choices(spec,field,mode,refs):
    if field=='count':return list(spec.counts)
    return list(spec.options_for(field,mode,refs))

def editable(spec,field,mode,refs):
    options=choices(spec,field,mode,refs)
    return bool(options) and (field!='count' or len(options)>1)

def ref_limit(spec):
    return min(spec.max_refs,spec.reference_limits.get('image',spec.max_refs)) if 'image' in spec.modes and 'image' in spec.reference_kinds else 0

def _configure(bot,s,d,key,*,fast=False,requested_mode=None,refs=None,step='photo_edit'):
    selected=match(bot,s,key)
    if not selected:return d,'Модель перестала быть доступна.'
    row,spec=selected
    slots=d.get('planned_refs',0) if refs is None else refs
    if type(slots) is not int or slots<0 or slots>ref_limit(spec):
        return d,'У модели меньше слотов референсов. Сначала уберите лишние тестовые слоты. Черновик сохранён.'
    mode=requested_mode or ('image' if slots else d.get('input_mode'))
    if requested_mode and requested_mode not in spec.modes:return d,'Режим недоступен для этой модели.'
    if mode=='text' and slots:return d,'Сначала уберите тестовые слоты, чтобы перейти к текстовому режиму.'
    if mode not in spec.modes:mode='text' if 'text' in spec.modes else spec.modes[0]
    if slots and mode!='image':return d,'Тестовые слоты не поддерживаются выбранной моделью.'
    prompt=d.get('prompt','')
    if len(prompt)>spec.max_prompt:return d,'Промпт превышает лимит выбранной модели. Предыдущий текст сохранён.'
    selected_params={}
    old=d.get('params',{})
    changed=[]
    for field in FIELDS:
        values=choices(spec,field,mode,slots)
        if values:
            prev=old.get(field)
            default='1:1' if field=='aspect_ratio' and '1:1' in values else 1 if field=='count' and 1 in values else values[0]
            selected_params[field]=prev if type(prev) is type(values[0]) and prev in values else default
        if field in old and old[field]!=selected_params.get(field):changed.append(FIELDS[field].split(' ',1)[1])
    state=bot._rotate(d,step=step,photo_editor=True,preview=bot.model_preview_enabled,kind='image',model=row.key,label=bot._label(row),
        input_mode=mode,params=selected_params,prompt=prompt,planned_refs=slots,max_prompt=spec.max_prompt,
        fast=fast,quote=None,draft_id=d.get('draft_id') or str(uuid4()),replace_prompt=False)
    state.pop('field',None);state.pop('field_choices',None);state.pop('models',None);state.pop('page',None);state.pop('more',None)
    return state,('Несовместимые параметры обновлены: '+', '.join(changed)+'.') if changed else ''

def start(bot,s,credits):
    d=bot._state('photo_models',kind='image',preview=bot.model_preview_enabled,photo_editor=True,prompt='',planned_refs=0,params={})
    return d,render(bot,s,d,credits)

def upgrade(bot,s,d):
    """Existing test drafts from the wizard become a composer without losing text."""
    if d.get('step')=='model' and not d.get('model'):
        return bot._state('photo_models',kind='image',photo_editor=True,preview=bot.model_preview_enabled,prompt='',planned_refs=0,params={})
    if not d.get('model'):return d
    prior={**d,'input_mode':'image' if d.get('input_mode')=='reference' else d.get('input_mode'),'planned_refs':0}
    new,_=_configure(bot,s,prior,d['model'])
    return new if new.get('photo_editor') else d

def _label(field,value):
    if field=='aspect_ratio' and value in (None,'auto','default'):return 'Авто'
    if field=='count':return str(value)
    return str(value) if value is not None else 'Авто'

def _rows(items,n):
    return [items[i:i+n] for i in range(0,len(items),n)]

def render(bot,s,d,credits,notice=''):
    from .bot_flow import body,home_balance
    control=lambda action,label:bot._control(d,action,label)
    if bot.native_paid_enabled:
        status='🧪 Предпрод: проверьте цену и подтвердите запуск.' if d.get('result_confirm_required') else '🧪 Предпрод: отправка обычного текстового промпта запускает фото со списанием по текущему тарифу.'
    else:status='🧪 Тестовый режим: файлы и настройки доступны, запуск закрыт.' if bot.preview_reference_hosts else '🧪 Тестовый режим: настройки доступны, файлы и запуск закрыты.'
    prefix=(notice+'\n\n' if notice else '')+status+'\n\n'
    step=d['step']
    if step=='photo_models':
        rows=[[control('photo_model:'+row.key,bot._label(row))] for row,_ in models(bot,s)]
        rows.append([control('photo_fast','🍌 nana banano · быстрый режим')])
        rows.append([control('photo_back','← К задаче' if d.get('model') else '← Назад')])
        return body(prefix+f'🖼 Создание фото\n💋 Баланс: {home_balance(credits)}\n\nШаг 1. Выберите модель.\nПосле выбора откроется экран задачи с промптом, референсами и параметрами. Стоимость можно проверить перед отправкой промпта.',rows,bot.username,append_app=False)
    pair=match(bot,s,d.get('model'))
    if not pair:return body(prefix+'Модель недоступна.',[[control('photo_models','🧠 Сменить модель')],[control('cancel','Отменить черновик')]],bot.username)
    row,spec=pair
    params=d['params'];mode=d['input_mode'];slots=d['planned_refs'];limit=ref_limit(spec)
    if step=='photo_options':
        field=d['field'];values=choices(spec,field,mode,slots)
        text=prefix+bot._label(row)+' · '+FIELDS[field]
        buttons=[control('photo_set:'+field+':'+str(i),('✅ ' if params.get(field)==v else '')+_label(field,v)) for i,v in enumerate(values)]
        return body(text,_rows(buttons,3 if field=='aspect_ratio' else 2)+[[control('photo_back','← Назад')]],bot.username,append_app=False)
    if step=='photo_refs':
        if bot.preview_reference_hosts:
            rows=[[control('photo_ref_status','Проверить файлы')]]
            if slots:rows.append([control('photo_ref_remove','➖ Убрать последнее фото'),control('photo_ref_clear','Очистить референсы')])
            rows.append([control('photo_back','← Назад')])
            return body(prefix+f'📎 Референсы · {bot._label(row)}\nФото: {slots}/{limit} · загружено: {d.get("ref_ready",0)}\n'+d.get('media_summary','Пока нет референсов.')+'\nПришлите фото в чат.',rows,bot.username,append_app=False)
        rows=[]
        if limit:
            if slots<limit:rows.append([control('photo_ref_add','➕ Добавить тестовый слот')])
            if slots:rows.append([control('photo_ref_remove','➖ Убрать последний слот'),control('photo_ref_clear','Очистить слоты')])
        rows.append([control('photo_back','← Назад')])
        return body(prefix+f'📎 Референсы · {bot._label(row)}\nТестовые слоты: {slots}/{limit}\nФайлов загружено: 0. Слоты нужны только для проверки настройки. Фото, ссылки и токены не сохраняются.'+
            ('\nМодель работает только по описанию.' if not limit else ''),rows,bot.username,append_app=False)
    if step=='photo_mode':
        rows=[[control('photo_mode_set:'+m,('✅ ' if m==mode else '')+MODE[m])] for m in spec.modes if m in MODE]
        return body(prefix+bot._label(row)+' · Режим',rows+[[control('photo_back','← Назад')]],bot.username,append_app=False)
    prompt=d.get('prompt','')
    suffix=('\n'+prompt[:350]+('…' if len(prompt)>350 else '')) if prompt else ' — не задан'
    info=f'🎨 {bot._label(row)}\n\n📝 '+('Отправьте описание для запуска фото.\n' if bot.native_paid_enabled and not d.get('result_confirm_required') else 'Отправьте описание. Можно несколькими сообщениями.\n')
    if bot.native_paid_enabled and spec.max_prompt>4000:info+='Для нескольких частей включите длинный промпт.\n'
    if limit:info+=('🖼 Пришлите фото для редактирования.\n' if bot.preview_reference_hosts else '🖼 Фото — референс для редактирования (загрузка в тесте отключена).\n')
    info+=f'\nРежим: {MODE[mode]}\n📎 '+(f'Референсы: {slots}/{limit} · файлов загружено: {d.get("ref_ready",0)}\n'+d.get('media_summary','') if bot.preview_reference_hosts else f'Тестовые слоты: {slots}/{limit} · файлов загружено: 0')
    info+=f'\n📐 Формат: {_label("aspect_ratio",params.get("aspect_ratio"))}'
    info+=f'\n💎 Качество: {_label("quality",params.get("quality"))}'
    info+=f'\n🔢 Количество: {params.get("count",1)}\n\nПромпт: {len(prompt)}/{spec.max_prompt} символов'+suffix
    if d.get('long_prompt'):info+='\nРежим длинного промпта включён: отправляйте части без изменений. После последней части нажмите «Проверить цену».'
    if d.get('replace_prompt'):info+='\nОтправьте новый текст для замены. Предыдущий сохранён до принятия нового.'
    if step=='photo_review':info+='\n\nНастройки сохранены. Задача не создана.'
    rows=[]
    if d.get('fast'):
        fast_buttons=[control('photo_fast_set:'+str(i),('✅ ' if row.key==key else '')+label)
                      for i,(key,label) in enumerate(FAST) if match(bot,s,key)]
        rows.extend(_rows(fast_buttons,2))
        rows.extend(_rows([control('photo_fast_quality:'+str(v),('✅ ' if params.get('quality')==v else '')+_label('quality',v))
                           for i,v in enumerate(choices(spec,'quality',mode,slots))],3))
    fields=[control('photo_field:'+f,label) for f,label in FIELDS.items() if editable(spec,f,mode,slots)]
    rows.extend(_rows(fields,2))
    if len(spec.modes)>1:rows.append([control('photo_mode','🔀 Режим')])
    rows.append([control('photo_refs','📎 Референсы'),control('photo_models','🧠 Сменить модель')])
    if not d.get('fast'):rows.append([control('photo_fast','🍌 nana banano · быстрый режим')])
    rows.append([control('photo_replace','✏️ Изменить промпт'),control('photo_clear','Очистить промпт')])
    rows.append([control('photo_analysis:image','📸 Промпт по фото'),control('photo_analysis:video','🎬 Промпт по видео')])
    if spec.max_prompt>4000:rows.append([control('photo_long','Длинный промпт')])
    rows.append([control('photo_check','Проверить цену' if bot.native_paid_enabled else 'Проверить настройки')])
    rows.append([control('photo_home','← Назад'),control('cancel','Отменить черновик')])
    return body(prefix+info,rows,bot.username,append_app=False)

def handle(bot,s,user,d,event):
    from .bot_flow import create_hub
    credits=user.credits_minor
    def changed(state,notice=''):return state,render(bot,s,state,credits,notice)
    def rejected(notice):return changed(d,notice)
    step=d['step'];name=event.name;value=event.value
    if name=='attachment' and bot.preview_reference_hosts:
        from .preview_reference import queue
        if step not in ('photo_edit','photo_review','photo_refs') or not d.get('model'):return rejected('Сначала выберите модель.')
        pair=match(bot,s,d['model'])
        if not pair:return rejected('Модель недоступна.')
        _,spec=pair
        state,notice,ok=queue(bot,s,user,d,event,{'image':ref_limit(spec)},ref_limit(spec))
        if not ok:return changed(bot._rotate(state,step='photo_edit'),notice)
        state,adjust=_configure(bot,s,state,d['model'],fast=d.get('fast',False),requested_mode='image',step='photo_edit')
        return changed(state,notice+' '+adjust)
    if name in ('text','/prompt','attachment'):
        if step not in ('photo_edit','photo_review'):return rejected('Вернитесь к задаче, чтобы изменить промпт.')
        if name=='attachment':
            # No attachment metadata, URL, filename or token is persisted.
            if not value.strip():return rejected('Тестовый режим: файл не загружен и не использован.')
            notice='Тестовый режим: файл не загружен; подпись сохранена как описание.'
        else:notice=''
        from .prompt_compose import compose
        state,error,ok=compose(d,event)
        state=bot._rotate(state,step='photo_edit')
        # A normal explicit text prompt is the user's launch action. Multipart
        # pastes, captions, and reference-only uploads remain editable drafts.
        # The outer event receipt and the existing quote/confirm transaction
        # deduplicate a retransmitted MAX message and reserve credits atomically.
        if (ok and bot.native_paid_enabled and name in ('text','/prompt')
                and value.strip() and not state.get('result_confirm_required') and not state.get('long_prompt') and not state.get('prompt_overflow')):
            selected=match(bot,s,state.get('model'))
            if not selected:return changed(state,'Модель перестала быть доступна.')
            _,spec=selected
            slots=state.get('planned_refs',0)
            if state['input_mode']=='image' and not slots:
                return changed(state,'Пришлите фото в чат. Промпт сохранён.')
            if bot.preview_reference_hosts and state.get('ref_ready',0)!=slots:
                return changed(state,'Дождитесь загрузки всех файлов, затем нажмите «Проверить цену».')
            draft={**state,'step':'prompt','preview':False,'aspect_ratio_min_refs':spec.aspect_ratio_min_refs,'quote':None}
            quoted,reply=bot._quote(s,user,draft)
            if quoted.get('step')!='confirm':return quoted,reply
            if quoted.get('quote',{}).get('can_run'):
                return bot._confirm(s,user,quoted)
            # If available, open the established top-up UI, preserving the
            # exact quote as its resume state. Never create an invoice here.
            if bot.payments and bot.payments.enabled and bot.payments.plans_in(s):
                return bot._pay_begin(s,user,quoted,notice='Недостаточно средств для запуска фото.')
            return quoted,reply
        return changed(state,notice if ok else error)
    if name=='/quote':action='photo_check';args=[]
    else:
        parts=value.split(':')
        if len(parts)<3 or parts[1]!=d.get('nonce'):return rejected('Кнопка устарела. Используйте актуальное меню.')
        action=parts[2];args=parts[3:]
    if action=='confirm':return rejected('Запуск в тестовом режиме закрыт. Списаний нет.')
    if action=='cancel' and not args:
        if bot.preview_reference_hosts:
            from .preview_reference import remove
            remove(bot,s,user,d)
        return {},bot._home(s,user,notice='Черновик отменён.')
    if action=='photo_home' and not args:return bot._rotate(d,quote=None),create_hub(bot.username,user.language)
    if action=='photo_back' and not args:
        if not d.get('model'):return {},create_hub(bot.username,user.language)
        return changed(bot._rotate(d,step='photo_edit',replace_prompt=False))
    if action=='photo_models' and not args and d.get('model'):return changed(bot._rotate(d,step='photo_models'))
    if action=='photo_model' and step=='photo_models' and len(args)==1:
        state,notice=_configure(bot,s,d,args[0])
        return changed(state,notice)
    if action=='photo_fast' and step in ('photo_models','photo_edit','photo_review') and not args:
        state,notice=_configure(bot,s,d,FAST[0][0],fast=True)
        return changed(state,notice)
    if not d.get('model'):return rejected('Выберите доступную модель.')
    pair=match(bot,s,d['model'])
    if not pair:return rejected('Модель перестала быть доступна.')
    row,spec=pair;mode=d['input_mode'];slots=d['planned_refs']
    if action=='photo_fast_set' and step in ('photo_edit','photo_review') and d.get('fast') and len(args)==1 and args[0].isdigit() and int(args[0])<len(FAST):
        state,notice=_configure(bot,s,d,FAST[int(args[0])][0],fast=True)
        return changed(state,notice)
    if action=='photo_field' and step in ('photo_edit','photo_review') and len(args)==1 and args[0] in FIELDS and editable(spec,args[0],mode,slots):
        return changed(bot._rotate(d,step='photo_options',field=args[0],field_choices=choices(spec,args[0],mode,slots),replace_prompt=False))
    if action=='photo_analysis' and step in ('photo_edit','photo_review') and len(args)==1 and args[0] in ('image','video'):
        analysis,reply=bot._start(s,'analysis',{},credits,analysis_mode=args[0])
        if not analysis:return rejected('Анализ пока недоступен. Черновик сохранён.')
        analysis['return_photo']=bot._rotate(d,step='photo_edit',replace_prompt=False)
        return analysis,bot._render(analysis,credits)
    if action=='photo_mode' and step in ('photo_edit','photo_review') and not args:
        return changed(bot._rotate(d,step='photo_mode',replace_prompt=False))
    if action=='photo_mode_set' and step=='photo_mode' and len(args)==1 and args[0] in spec.modes:
        state,notice=_configure(bot,s,d,row.key,fast=d.get('fast',False),requested_mode=args[0])
        return changed(state,notice)
    if action=='photo_refs' and step in ('photo_edit','photo_review') and not args:
        return changed(bot._rotate(d,step='photo_refs',replace_prompt=False))
    if bot.preview_reference_hosts and step=='photo_refs' and not args:
        if action=='photo_ref_status':return changed(d)
        if action=='photo_ref_add':return rejected('Пришлите фото в чат.')
        if action in ('photo_ref_remove','photo_ref_clear'):
            from .preview_reference import remove
            state=remove(bot,s,user,d,'image',max(0,slots-1) if action=='photo_ref_remove' else 0)
            state,notice=_configure(bot,s,state,row.key,fast=d.get('fast',False),step='photo_refs')
            return changed(state,notice)
    if action in ('photo_ref_add','photo_ref_remove','photo_ref_clear') and step=='photo_refs' and not args:
        n=slots+(1 if action=='photo_ref_add' else -1) if action!='photo_ref_clear' else 0
        if 0<=n<=ref_limit(spec):
            state,notice=_configure(bot,s,d,row.key,fast=d.get('fast',False),requested_mode='image' if n else mode,refs=n,step='photo_refs')
            return changed(state,notice)
    if action=='photo_set' and step=='photo_options' and len(args)==2 and args[0]==d.get('field') and args[0] in FIELDS and args[1].isdigit():
        values=choices(spec,args[0],mode,slots);i=int(args[1])
        if values==d.get('field_choices') and i<len(values):return changed(bot._rotate(d,step='photo_edit',params={**d['params'],args[0]:values[i]},quote=None))
    if action=='photo_fast_quality' and step in ('photo_edit','photo_review') and d.get('fast') and len(args)==1:
        values=choices(spec,'quality',mode,slots)
        if args[0] in values:return changed(bot._rotate(d,step='photo_edit',params={**d['params'],'quality':args[0]},quote=None))
    if step in ('photo_edit','photo_review') and not args:
        if action=='photo_long' and spec.max_prompt>4000:return changed(bot._rotate(d,step='photo_edit',long_prompt=not d.get('long_prompt',False)))
        if action=='photo_replace':return changed(bot._rotate(d,step='photo_edit',replace_prompt=True))
        if action=='photo_clear':return changed(bot._rotate(d,step='photo_edit',prompt='',replace_prompt=False,prompt_overflow=False,quote=None))
        if action=='photo_check':
            if d.get('prompt_overflow'):
                from .prompt_compose import OVERFLOW
                return rejected(OVERFLOW)
            if not d.get('prompt','').strip():return rejected('Введите описание.')
            if mode=='image' and not slots:return rejected('Пришлите фото в чат.' if bot.preview_reference_hosts else 'Добавьте тестовый слот референса. Файлы не загружаются.')
            if bot.preview_reference_hosts and d.get('ref_ready',0)!=slots:return rejected('Дождитесь загрузки всех файлов или удалите непринятые.')
            if bot.native_paid_enabled:
                draft={**d,'step':'prompt','preview':False,'aspect_ratio_min_refs':spec.aspect_ratio_min_refs,'quote':None}
                return bot._quote(s,user,draft)
            # Recompute using current contract and existing valid values, never a quote.
            state,notice=_configure(bot,s,d,row.key,fast=d.get('fast',False),requested_mode=mode,refs=slots,step='photo_review')
            return changed(state,notice)
    return rejected('Выберите актуальную кнопку.')

"""Private native library search and explicit moderated arbitrary submission.

All state is actor-scoped in the existing dialog transaction. No references,
covers, payments or generation are copied or dispatched in this wizard.
"""
from pydantic import ValidationError
from sqlalchemy import select
from .db import CatalogModel,LibraryPrompt
from .library import LibraryError,PromptSubmission
from .bot_flow import body,button

PAGE=8
PREVIEW=1800
STEPS={'library_search','library_submit'}


def _models(s,library):
    rows=[]
    for row in s.scalars(select(CatalogModel).where(CatalogModel.enabled.is_(True),CatalogModel.kind.in_(('image','video'))).order_by(CatalogModel.key)):
        try:library._model(s,row.key)
        except LibraryError:continue
        rows.append({'key':row.key,'label':row.contract.get('display_name',row.key)})
    return rows


def _model_page(bot,s,d,offset):
    models=_models(s,bot.content.library);offset=max(0,min(offset,max(0,(len(models)-1)//PAGE*PAGE)))
    return bot._rotate(d,phase='model',offset=offset,choices=models[offset:offset+PAGE],more=offset+PAGE<len(models))


def _search(bot,s,user,d,query,offset):
    result=bot.content.library.public_search_in(s,user.id,query,offset)
    return bot._rotate(d,phase='results',query=query,offset=offset,items=result['items'],more=result['more'])


def render(bot,d,notice=''):
    ctrl=lambda label,action:bot._control(d,action,label)
    cancel=[ctrl('← Библиотека','lib_cancel')]
    prefix=(notice+'\n\n' if notice else '')
    rows=[]
    phase=d.get('phase')
    if d['step']=='library_search':
        if phase=='query':text='🔎 Поиск в библиотеке\nВведите название, описание, тег или модель (до 100 символов).'
        else:
            text=f"🔎 Поиск: {d['query']}\n"+('Выберите промпт.' if d['items'] else 'Ничего не найдено.')
            rows=[[ctrl('📌 '+item['title'],f"lib_open:{item['id']}")] for item in d['items']]
            nav=[]
            if d['offset']>0:nav.append(ctrl('◀️','lib_page:'+str(max(0,d['offset']-PAGE))))
            if d['more'] and d['offset']+PAGE<=100000:nav.append(ctrl('▶️','lib_page:'+str(d['offset']+PAGE)))
            if nav:rows.append(nav)
            rows.append([ctrl('Новый поиск','lib_search')])
    elif phase=='model':
        text='📚 Новый промпт\nВыберите доступную модель.'
        rows=[[ctrl(m['label']+' · '+m['key'],'lib_model:'+str(i))] for i,m in enumerate(d['choices'])]
        nav=[]
        if d['offset']>0:nav.append(ctrl('◀️','lib_model_page:'+str(d['offset']-PAGE)))
        if d['more']:nav.append(ctrl('▶️','lib_model_page:'+str(d['offset']+PAGE)))
        if nav:rows.append(nav)
    elif phase=='title':text='Введите название промпта (3–120 символов).'
    elif phase=='description':
        text='Введите описание (до 500 символов) или пропустите.'
        rows=[[ctrl('Пропустить','lib_skip_description')]]
    elif phase=='prompt':text='Введите собственный промпт (10–4000 символов), который можно сделать публичным после модерации.'
    elif phase=='tags':
        text='Введите до 12 тегов через запятую (до 40 символов каждый) или пропустите.'
        rows=[[ctrl('Пропустить','lib_skip_tags')]]
    elif phase=='preview':
        prompt=d['prompt_text'];page=d.get('preview_page',0);pages=(len(prompt)+PREVIEW-1)//PREVIEW
        text=(f"📚 Предпросмотр перед отправкой на модерацию\n{d['title']}\nМодель: {d['model']}\n{d['description']}\n"
              f"Теги: {', '.join(d['tags']) or '—'}\n\nПромпт {page+1}/{pages}:\n"+prompt[page*PREVIEW:(page+1)*PREVIEW]+
              '\n\nПосле одобрения этот текст станет доступным другим пользователям. Референсы и обложка не публикуются.')
        nav=[]
        if page>0:nav.append(ctrl('◀️','lib_preview:'+str(page-1)))
        if page+1<pages:nav.append(ctrl('▶️','lib_preview:'+str(page+1)))
        if nav:rows.append(nav)
        rows.append([ctrl('✅ Отправить на модерацию','lib_confirm')])
    else:text='Черновик библиотеки недоступен.'
    return body(prefix+text,rows+[cancel],bot.username,append_app=False)


def handle(bot,s,user,event,d):
    library=bot.content.library if bot.content else None
    unavailable=lambda:bot._unavailable('Кнопка библиотеки больше недоступна. Откройте актуальное меню.')
    if library is None or not library.enabled:return d,unavailable()
    if event.name=='callback' and event.value in ('apix:library:search','apix:library:submit'):
        if d:return d,bot._render(d,user.credits_minor,'У вас уже есть черновик. Завершите или отмените его.')
        if event.value.endswith(':search'):new=bot._state('library_search',phase='query')
        else:new=_model_page(bot,s,bot._state('library_submit'),0)
        return new,render(bot,new)
    if d.get('step') not in STEPS:return d,unavailable()
    if event.name in ('/cancel','/library'):return {},bot.content.library_home()
    if event.name in ('/resume','/menu','/start'):return d,render(bot,d)
    if event.name=='attachment':return d,render(bot,d,'Файлы здесь не используются. Отправьте текст.')
    phase=d.get('phase')
    def updated(**changes):
        new=bot._rotate(d,**changes);return new,render(bot,new)
    def invalid(message):return d,render(bot,d,message)
    def preview(tags):
        v=PromptSubmission(title=d['title'],description=d['description'],prompt_text=d['prompt_text'],
            model=d['model'],tags=tags,consent=True)
        tags=library._tags(v.tags)
        cap=library._model(s,v.model).contract.get('generation',{}).get('max_prompt',0)
        if type(cap) is not int or len(v.prompt_text)>cap:raise LibraryError('Промпт превышает лимит модели')
        return updated(phase='preview',preview_page=0,title=v.title,description=v.description,prompt_text=v.prompt_text,tags=tags)
    try:
        if event.name in ('text','/prompt'):
            value=event.value.strip()
            if d['step']=='library_search' and phase in ('query','results'):
                new=_search(bot,s,user,d,value,0);return new,render(bot,new)
            if phase=='title' and 3<=len(value)<=120:return updated(phase='description',title=value)
            if phase=='description' and len(value)<=500:return updated(phase='prompt',description=value)
            if phase=='prompt' and 10<=len(value)<=4000:return updated(phase='tags',prompt_text=value)
            if phase=='tags':return preview([t.strip() for t in value.split(',') if t.strip()])
            return invalid('Проверьте длину текста и текущий шаг.')
        if event.name!='callback':return invalid('Завершите или отмените черновик библиотеки.')
        parts=event.value.split(':')
        if len(parts)<3 or parts[1]!=d.get('nonce'):return d,unavailable()
        action,args=parts[2],parts[3:]
        if action=='lib_cancel' and not args:return {},bot.content.library_home()
        if action=='lib_search' and phase=='results' and not args:return updated(phase='query')
        if action=='lib_page' and phase=='results' and len(args)==1 and args[0].isdigit():
            offset=int(args[0])
            if offset<0 or offset>100000 or offset%PAGE or abs(offset-d['offset'])!=PAGE:return d,unavailable()
            new=_search(bot,s,user,d,d['query'],offset);return new,render(bot,new)
        if action=='lib_open' and phase=='results' and len(args)==1 and args[0].isdigit():
            ident=int(args[0])
            if not any(item['id']==ident for item in d['items']):return d,unavailable()
            item=library.detail_in(s,user.id,ident)
            if item['status']!='approved':return d,unavailable()
            # Recheck visibility even when viewer owns a now-deactivated row.
            if not s.scalar(library._visible().where(LibraryPrompt.id==ident)):return d,unavailable()
            return {},bot.content.prompt_card(s,user,ident)
        if action=='lib_model_page' and phase=='model' and len(args)==1 and args[0].isdigit():
            offset=int(args[0])
            if abs(offset-d['offset'])!=PAGE:return d,unavailable()
            new=_model_page(bot,s,d,offset);return new,render(bot,new)
        if action=='lib_model' and phase=='model' and len(args)==1 and args[0].isdigit() and 0<=int(args[0])<len(d['choices']):
            row=library._model(s,d['choices'][int(args[0])]['key'])
            if row.kind not in ('image','video'):return d,unavailable()
            return updated(phase='title',model=row.key,choices=[],more=False)
        if action=='lib_skip_description' and phase=='description' and not args:return updated(phase='prompt',description='')
        if action=='lib_skip_tags' and phase=='tags' and not args:return preview([])
        if action=='lib_preview' and phase=='preview' and len(args)==1 and args[0].isdigit():
            page=int(args[0]);pages=(len(d['prompt_text'])+PREVIEW-1)//PREVIEW
            if 0<=page<pages and abs(page-d.get('preview_page',0))==1:return updated(preview_page=page)
        if action=='lib_confirm' and phase=='preview' and not args:
            value=PromptSubmission(title=d['title'],description=d['description'],prompt_text=d['prompt_text'],
                model=d['model'],tags=d['tags'],consent=True)
            cap=library._model(s,value.model).contract.get('generation',{}).get('max_prompt',0)
            if type(cap) is not int or len(value.prompt_text)>cap:raise LibraryError('Промпт превышает лимит модели')
            with s.begin_nested():result=library.submit_in(s,user.id,value,None)
            return {},bot.content.prompt_card(s,user,result['id'])
        return d,unavailable()
    except (LibraryError,ValidationError):
        return invalid('Текст или модель больше недоступны либо не подходят. Проверьте текущий шаг.')

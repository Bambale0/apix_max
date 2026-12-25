"""MAX-only text conversations with durable state and explicit admission.

Runs entirely in the webhook's transaction. No network request is performed.
Media ingestion/result uploads are separate transport steps; a text run cannot
silently consume attachments or start a provider before confirmation.
"""
from datetime import datetime,timezone
import secrets
from uuid import uuid4
from sqlalchemy import select
from pydantic import ValidationError
from .db import BotFlowState,BotReply,CatalogModel,GenerationJob
from .generation import GenerationInput,SubmitInput,VerifiedModel,GenerationError,GenerationDisabled,QuoteChanged
from .wallet import InsufficientCredits,WalletConflict

MENU={'image':'Фото','video':'Видео','assistant':'Помощник'}
FIELDS={'aspect_ratio':'Формат','quality':'Качество','resolution':'Разрешение','duration':'Длительность','count':'Результатов','generate_audio':'Звук'}
def balance(minor):return f'{minor//100}.{minor%100:02d} кр.'
def money(minor):return 'Бесплатно' if minor==0 else balance(minor)
def button(text,payload):return {'type':'callback','text':str(text)[:128],'payload':payload}
def body(text,rows,username):
    return {'text':text[:4000],'attachments':[{'type':'inline_keyboard','payload':{'buttons':rows+[[{'type':'open_app','text':'Открыть студию','web_app':username}]]}}]}
def menu(username,credits,notice=''):
    text=('APIX MAX · текстовый бот\nБаланс: '+balance(credits)+'\nВыберите раздел.'+('\n'+notice if notice else ''))
    return body(text,[[button(label,'apix:menu:'+kind) for kind,label in MENU.items()],[button('Мои работы','apix:menu:works'),button('Баланс','apix:menu:balance')]],username)

class BotFlow:
    def __init__(self,store,generation,username):self.store=store;self.generation=generation;self.username=username
    def _active(self,s,kind):
        if not self.generation.enabled:return []
        result=[]
        for row in s.scalars(select(CatalogModel).where(CatalogModel.kind==kind,CatalogModel.enabled.is_(True)).order_by(CatalogModel.key)):
            try:spec=VerifiedModel.model_validate(row.contract.get('generation'))
            except ValidationError:continue
            if 'text' in spec.modes and 1 in spec.counts:result.append((row,spec))
        return result
    @staticmethod
    def _state(step,**fields):
        return {'step':step,'nonce':secrets.token_hex(8),**fields}
    def _rotate(self,d,**changes):
        return {**d,**changes,'nonce':secrets.token_hex(8)}
    def _control(self,d,action,label):
        return button(label,f"apix:{d['nonce']}:{action}")
    def _cancel_row(self,d):
        return [self._control(d,'cancel','Отменить черновик')]
    def _options(self,d,field):
        return d['options'].get(field,[])
    def _next(self,d):
        for field in FIELDS:
            choices=self._options(d,field)
            if choices and field not in d['params']:return self._rotate(d,step='option',field=field)
        return self._rotate(d,step='prompt')
    def _render(self,d,credits,notice=''):
        if not d:return menu(self.username,credits,notice)
        prefix=(notice+'\n') if notice else ''
        step=d['step']
        if step=='model':
            rows=[[self._control(d,'model:'+str(i),item['label'])] for i,item in enumerate(d['models'])]
            pages=[]
            if d.get('page',0)>0:pages.append(self._control(d,'page:'+str(d['page']-1),'Назад'))
            if d.get('more'):pages.append(self._control(d,'page:'+str(d['page']+1),'Далее'))
            return body(prefix+'Выберите модель. Доступны модели с текстовым вводом.',rows+([pages] if pages else [])+[self._cancel_row(d)],self.username)
        if step=='option':
            field=d['field'];choices=self._options(d,field)
            buttons=[self._control(d,'option:'+str(i),('Со звуком' if x else 'Без звука') if field=='generate_audio' else f'{x} с' if field=='duration' else str(x)) for i,x in enumerate(choices)]
            rows=[buttons[i:i+4] for i in range(0,len(buttons),4)]
            return body(prefix+f"{d['label']} · {FIELDS[field]}",rows+[self._cancel_row(d)],self.username)
        if step=='prompt':
            count=len(d.get('prompt',''))
            return body(prefix+f"{d['label']}\nОтправьте описание. Можно несколькими сообщениями.\nПромпт: {count}/{d['max_prompt']} символов.",
                [[self._control(d,'quote','Проверить цену')],[self._control(d,'clear','Очистить промпт')],self._cancel_row(d)],self.username)
        if step=='confirm':
            q=d['quote']
            summary=', '.join(f"{FIELDS[k]}: {v}" for k,v in d['params'].items())
            rows=[[self._control(d,'confirm','Запустить')]] if q['can_run'] else []
            return body(prefix+f"{d['label']}\n{summary}\nПромпт: {len(d['prompt'])} символов\nСтоимость: {money(q['minor'])}\nБаланс: {balance(credits)}\nПроверьте параметры. Без подтверждения задача не уйдёт.",
                rows+[[self._control(d,'edit','Изменить промпт')],[self._control(d,'quote','Обновить цену')],self._cancel_row(d)],self.username)
        return menu(self.username,credits,'Черновик недоступен. Используйте /cancel.')
    def _start(self,s,kind,d,credits,page=0):
        if d:return d,self._render(d,credits,'У вас уже есть черновик. Завершите или отмените его.')
        active=self._active(s,kind)
        if not active:return {},menu(self.username,credits,'Модели этого раздела пока недоступны.')
        # Bounded page of verified text models; no truncated option values.
        rows=[{'key':row.key,'label':row.contract.get('display_name',row.key)} for row,_ in active[page*24:(page+1)*24]]
        if not rows:return {},menu(self.username,credits,'Страница больше недоступна.')
        d=self._state('model',kind=kind,models=rows,page=page,more=len(active)>(page+1)*24)
        return d,self._render(d,credits)
    def _choose_model(self,s,d,index,credits):
        if d.get('step')!='model' or not 0<=index<len(d['models']):return d,self._render(d,credits,'Выберите доступную модель.')
        selected=d['models'][index]
        match=next(((r,sp) for r,sp in self._active(s,d['kind']) if r.key==selected['key']),None)
        if match is None:return d,self._render(d,credits,'Модель перестала быть доступна.')
        row,spec=match
        options={k:getattr(spec,k) if k!='count' else spec.counts for k in FIELDS if k!='generate_audio'}
        if spec.generate_audio_option:options['generate_audio']=[True,False]
        # Only known bounded controls. If a candidate introduces larger lists,
        # fail closed instead of silently omitting options.
        if any(len(v)>60 for v in options.values()):return d,self._render(d,credits,'Параметры модели пока недоступны в боте.')
        params={k:v[0] for k,v in options.items() if len(v)==1}
        base={'kind':d['kind'],'model':row.key,'label':selected['label'],'max_prompt':spec.max_prompt,
            'options':options,'params':params,'prompt':'','audio_control':spec.generate_audio_option}
        d=self._next(self._state('option',**base))
        return d,self._render(d,credits)
    def _input(self,d):
        args={k:v for k,v in d['params'].items() if k in FIELDS}
        return GenerationInput(model=d['model'],prompt=d['prompt'],mode='text',reference_ids=[],**args)
    def _quote(self,s,user,d):
        if d.get('step') not in ('prompt','confirm'):return d,self._render(d,user.credits_minor,'Сначала выберите параметры.')
        if not d.get('prompt','').strip():return d,self._render(d,user.credits_minor,'Введите описание.')
        try:q=self.generation._quote_in(s,user.id,d['kind'],self._input(d))
        except (GenerationError,ValidationError) as exc:return d,self._render(d,user.credits_minor,str(exc)[:180])
        d=self._rotate(d,step='confirm',quote={'revision':q.revision,'minor':q.cost_minor,'can_run':q.balance_minor>=q.cost_minor,
            'request_key':'max-bot:'+str(uuid4()),'issued':int(datetime.now(timezone.utc).timestamp())})
        return d,self._render(d,q.balance_minor)
    def _confirm(self,s,user,d):
        if d.get('step')!='confirm' or not d.get('quote',{}).get('can_run'):
            return d,self._render(d,user.credits_minor,'Сначала подтвердите действующую стоимость.')
        q=d['quote']
        if int(datetime.now(timezone.utc).timestamp())-q['issued']>600:
            return self._quote(s,user,d)
        try:
            params=SubmitInput(**self._input(d).model_dump(),request_key=q['request_key'],quote_revision=q['revision'],quoted_minor=q['minor'])
            # Reserve, job, event receipt and new draft state commit together.
            # A failed balance check rolls back the admission savepoint.
            with s.begin_nested():job=self.generation.submit_in(s,user.id,d['kind'],params)
        except (QuoteChanged,InsufficientCredits):return self._quote(s,user,d)
        except (GenerationError,WalletConflict,ValidationError) as exc:
            return d,self._render(d,user.credits_minor,str(exc)[:180])
        s.refresh(user)
        return {},body(f"Задача #{job['id']} принята.\nСтатус можно проверить кнопкой ниже.",
            [[button('Проверить статус','apix:status:'+str(job['id']))],[button('Меню','apix:menu:home')]],self.username)
    def _works(self,s,user):
        jobs=s.scalars(select(GenerationJob).where(GenerationJob.user_id==user.id).order_by(GenerationJob.id.desc()).limit(12)).all()
        return body('Мои работы' if jobs else 'У вас пока нет работ.',
            [[button(f'#{j.id} · {j.kind}','apix:status:'+str(j.id))] for j in jobs]+[[button('Меню','apix:menu:home')]],self.username)
    def _status(self,s,user,raw):
        if not raw.isdigit() or len(raw)>12:return body('Укажите номер задачи: /status 123',[],self.username)
        row=s.scalar(select(GenerationJob).where(GenerationJob.id==int(raw),GenerationJob.user_id==user.id))
        if row is None:return body('Задача не найдена.',[],self.username)
        label={'pending':'в очереди','submitting':'отправляется','processing':'в работе','unknown':'проверяем результат','done':'готова','failed':'не выполнена'}.get(row.status,'проверяется')
        content=f"Задача #{row.id}: {label}."
        if row.status=='done':
            result=(row.result or {}).get('text')
            if isinstance(result,str):
                content+='\n'+result[:3500]+('\nПолный текст в студии.' if len(result)>3500 else '')
            else:content+='\nРезультат сохранён в «Моих работах» студии.'
        return body(content,[[button('Обновить','apix:status:'+raw)],[button('Мои работы','apix:menu:works')]],self.username)
    def handle(self,s,user,event,d):
        name=event.name;value=event.value;credits=user.credits_minor
        if name in ('/start','/menu','/resume','/help'):
            return d,self._render(d,credits,'Команды: /photo, /video, /assistant, /works, /status, /cancel.' if name=='/help' else '')
        if name=='/balance':return d,self._render(d,credits,'Баланс: '+balance(credits))
        if name=='/cancel':return {},menu(self.username,credits,'Черновик отменён.')
        if name in ('/photo','/video','/assistant','/models'):
            return self._start(s,{'/photo':'image','/video':'video','/assistant':'assistant','/models':'image'}[name],d,credits)
        if name=='/works':return d,self._works(s,user)
        if name=='/status':return d,self._status(s,user,value)
        if name=='attachment':
            return d,self._render(d,credits,'Медиа в текстовом боте пока недоступны. Файл не использован; добавьте его в студии.')
        if name in ('text','/prompt'):
            if not d:return d,None
            if d.get('step') not in ('prompt','confirm'):return d,self._render(d,credits,'Выберите параметр кнопкой.')
            combined='\n'.join(filter(None,[d.get('prompt',''),value.strip()]))
            if len(combined)>d['max_prompt']:return d,self._render(d,credits,'Лимит промпта превышен. Предыдущий текст сохранён.')
            d=self._rotate(d,step='prompt',prompt=combined,quote=None)
            return d,self._render(d,credits)
        if name=='/quote':return self._quote(s,user,d)
        if name!='callback':return d,None
        parts=value.split(':')
        if len(parts)<3:return d,None
        if parts[1]=='menu':
            target=parts[2]
            if target in MENU:return self._start(s,target,d,credits)
            if target=='home':return d,self._render(d,credits)
            if target=='works':return d,self._works(s,user)
            if target=='balance':return d,self._render(d,credits,'Баланс: '+balance(credits))
            return d,None
        if parts[1]=='status':return d,self._status(s,user,parts[2])
        if not d or parts[1]!=d.get('nonce'):return d,self._render(d,credits,'Кнопка устарела. Используйте актуальное меню.')
        action=parts[2]
        if action=='cancel':return {},menu(self.username,credits,'Черновик отменён.')
        if action=='page' and d.get('step')=='model' and len(parts)==4 and parts[3].isdigit() and abs(int(parts[3])-d.get('page',0))==1:return self._start(s,d['kind'],{},credits,page=int(parts[3]))
        if action=='model' and len(parts)==4 and parts[3].isdigit():return self._choose_model(s,d,int(parts[3]),credits)
        if action=='option' and len(parts)==4 and parts[3].isdigit() and d.get('step')=='option':
            field=d['field'];choices=self._options(d,field);index=int(parts[3])
            if 0<=index<len(choices):
                d=self._next(self._rotate(d,params={**d['params'],field:choices[index]}));return d,self._render(d,credits)
        if action=='clear' and d.get('step')=='prompt':
            d=self._rotate(d,prompt='',quote=None);return d,self._render(d,credits)
        if action=='edit' and d.get('step')=='confirm':
            d=self._rotate(d,step='prompt',quote=None);return d,self._render(d,credits)
        if action=='quote':return self._quote(s,user,d)
        if action=='confirm':return self._confirm(s,user,d)
        return d,self._render(d,credits,'Выберите актуальную кнопку.')
    def process(self,s,user,event):
        now=datetime.now(timezone.utc)
        s.execute(self.store.insert(BotFlowState).values(user_id=user.id,data={},updated_at=now).on_conflict_do_nothing(index_elements=[BotFlowState.user_id]))
        row=s.scalar(select(BotFlowState).where(BotFlowState.user_id==user.id).with_for_update())
        d=dict(row.data or {})
        if event.name=='text' and not d:return False
        # A duplicate update must never mutate the draft or create a second job.
        claim=self.store.insert(BotReply).values(event_key=event.event_key,max_user_id=user.max_user_id,payload={},callback_id=event.callback_id,status='pending',created_at=now).on_conflict_do_nothing(index_elements=[BotReply.event_key])
        rid=s.scalar(claim.returning(BotReply.id))
        if rid is None:return False
        reply=s.get(BotReply,rid)
        if event.timestamp<d.get('last_event',0):
            if event.callback_id:
                reply.payload=self._render(d,user.credits_minor,'Кнопка устарела. Используйте актуальное меню.');return True
            reply.status='ignored';return False
        new,payload=self.handle(s,user,event,d)
        if new:new={**new,'last_event':event.timestamp}
        row.data=new;row.updated_at=now
        if payload is None:reply.status='ignored';return False
        reply.payload=payload
        return True

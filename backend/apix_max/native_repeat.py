"""Private MAX chat repeat composer, using the existing canonical repeat admission."""
from datetime import datetime, timezone
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import func, select

from .bot_flow import body, button, balance, home_button
from .db import BotMediaImport
from .generation import GenerationError, QuoteChanged
from .max_media import attachment_source
from .max_results import request_result
from .repeat import RepeatInput, RepeatSubmit
from .wallet import InsufficientCredits, WalletConflict


class NativeRepeat:
    def __init__(self, feed, trends):
        self.services = {'feed': feed, 'trend': trends}

    def render(self, flow, draft, credits, notice=''):
        plan = draft['plan']
        count = plan['reference_count']
        text = f"Повтор {'работы' if draft['source']=='feed' else 'тренда'} #{draft['source_id']}\nМодель: {draft['label']}"
        params = ' · '.join(str(plan[k]) for k in ('aspect_ratio','quality','resolution','duration') if plan.get(k) is not None)
        if params:
            text += '\n'+params
        text += '\nПромпт оригинала скрыт. Используются только ваши собственные материалы.'
        if plan.get('count') is not None:
            text += f"\nВариантов: {plan['count']}"
        q = draft.get('quote')
        if q:
            text += f"\nСтоимость: {balance(q['minor'])}\nБаланс: {balance(credits)}"
        if count:
            text += f'\nПришлите {count} фото в нужном порядке.'
            for idx, label in enumerate(plan.get('reference_slots') or [],1):
                text += f"\nФото {idx}: {str(label.get('caption') if isinstance(label,dict) else label)[:50]}"
            text += '\n'+draft.get('media_summary','Пока нет референсов.')
        rows=[]
        if q:
            if q['can_run']:
                rows.append([flow._control(draft,'repeat_confirm','Запустить')])
            else:
                rows.append([button('Пополнить баланс','apix:menu:balance')])
        rows.append([flow._control(draft,'repeat_quote','Проверить цену')])
        if count:
            rows.append([flow._control(draft,'repeat_status','Проверить файлы'),flow._control(draft,'repeat_clear','Сбросить фото')])
        rows.append([flow._control(draft,'repeat_cancel','Отмена'),home_button()])
        return body((notice+'\n\n' if notice else '')+text,rows,flow.username,append_app=False)

    def start(self, flow, s, user, d, source, ident):
        service=self.services.get(source)
        if service is None or not 1<=ident<2**31:
            return d,flow._unavailable('Повтор недоступен.')
        if d.get('step') in ('repeat','payment','cashout'):
            return d,flow._render(d,user.credits_minor,'Завершите или отмените активный черновик.')
        if any(r.status in ('pending','fetching') for r in flow._refs(s,user,d)):
            return d,flow._render(d,user.credits_minor,'Дождитесь загрузки текущих материалов.')
        try:
            if service.generation.owner_scope is not None and service.generation.owner_scope!=user.id:
                raise GenerationError('Недоступно')
            plan=service.plan_in(s,ident)
            if plan['reference_count'] and not flow.media_enabled:
                raise GenerationError('Недоступно')
        except GenerationError:
            return d,flow._unavailable('Повтор недоступен.')
        new=flow._state('repeat',source=source,source_id=ident,plan=plan,label=flow.content._model_label(s,plan['model']),draft_id=str(uuid4()),resume=d,quote=None)
        return new,self.render(flow,new,user.credits_minor)

    def _render_fresh(self,flow,s,user,d,notice=''):
        d=flow._summary(s,user,d)
        return d,self.render(flow,d,user.credits_minor,notice)

    def _input(self,flow,s,user,d):
        rows=flow._refs(s,user,d)
        if len(rows)!=d['plan']['reference_count'] or any(r.status!='done' or not r.media_id or r.kind!='image' for r in rows):
            raise GenerationError('Добавьте и дождитесь всех своих фото.')
        return RepeatInput(recipe_key=d['plan']['recipe_key'],reference_ids=[r.media_id for r in rows])

    def quote(self,flow,s,user,d):
        try:
            inp=self._input(flow,s,user,d)
            q=self.services[d['source']].quote_in(s,user.id,d['source_id'],inp)
        except (GenerationError,ValidationError):
            return self._render_fresh(flow,s,user,flow._rotate(d,quote=None),'Проверьте все фото и доступность публикации.')
        d=flow._rotate(d,quote={'revision':q.revision,'minor':q.cost_minor,'can_run':q.balance_minor>=q.cost_minor,
            'refs':inp.reference_ids,'request_key':'max-bot-repeat:'+str(uuid4()),'issued':int(datetime.now(timezone.utc).timestamp())})
        return self._render_fresh(flow,s,user,d)

    def handle(self,flow,s,user,d,event):
        value=event.value
        if event.name in ('/topup','/balance') or value=='apix:menu:balance':
            return flow._pay_begin(s,user,d)
        if event.name in ('/menu','/start') or value=='apix:menu:home':
            return d,flow._home(s,user,d)
        if event.name=='/resume' or value=='apix:menu:resume':
            return self._render_fresh(flow,s,user,d)
        if event.name=='/cancel':
            action='repeat_cancel'
        elif event.name=='/quote':
            action='repeat_quote'
        elif event.name=='attachment':
            try:
                if not flow.media_enabled or not event.attachments or event.value.strip():
                    raise ValueError()
                sources=[attachment_source(item) for item in event.attachments]
                if not sources or any(x['kind']!='image' for x in sources) or len(flow._refs(s,user,d))+len(sources)>d['plan']['reference_count']:
                    raise ValueError()
            except ValueError:
                return self._render_fresh(flow,s,user,d,'Добавьте только нужное количество фото без текста.')
            ordinal=s.scalar(select(func.max(BotMediaImport.ordinal)).where(BotMediaImport.user_id==user.id,BotMediaImport.draft_id==d['draft_id'])) or 0
            for index,source in enumerate(sources,1):
                s.add(BotMediaImport(user_id=user.id,draft_id=d['draft_id'],ordinal=ordinal+index,kind='image',source=source,status='pending',attempts=0,created_at=datetime.now(timezone.utc)))
            s.flush()
            return self._render_fresh(flow,s,user,flow._rotate(d,quote=None),'Фото приняты; дождитесь загрузки.')
        elif event.name=='callback':
            parts=value.split(':')
            if len(parts)!=3 or parts[1]!=d.get('nonce'):
                return self._render_fresh(flow,s,user,d,'Кнопка устарела.')
            action=parts[2]
        else:
            return self._render_fresh(flow,s,user,d,'Используйте кнопки повтора или отмените черновик.')
        if action=='repeat_status':
            return self._render_fresh(flow,s,user,d)
        if action=='repeat_clear':
            flow._cancel_media(s,user,d)
            return self._render_fresh(flow,s,user,flow._rotate(d,quote=None),'Фото сброшены.')
        if action=='repeat_cancel':
            flow._cancel_media(s,user,d)
            resume=d.get('resume',{})
            return resume,flow._render(resume,user.credits_minor,'Повтор отменён.')
        if action=='repeat_quote':
            return self.quote(flow,s,user,d)
        if action=='repeat_confirm':
            q=d.get('quote')
            if not q or not q['can_run'] or int(datetime.now(timezone.utc).timestamp())-q['issued']>600:
                return self.quote(flow,s,user,d)
            try:
                inp=self._input(flow,s,user,d)
                if inp.reference_ids!=q['refs']:
                    return self.quote(flow,s,user,d)
                submit=RepeatSubmit(**inp.model_dump(),request_key=q['request_key'],quote_revision=q['revision'],quoted_minor=q['minor'])
                with s.begin_nested():
                    job=self.services[d['source']].submit_in(s,user.id,d['source_id'],submit)
                    if flow.delivery_enabled:
                        request_result(flow.store,s,user.id,job['id'])
            except (QuoteChanged,InsufficientCredits):
                return self.quote(flow,s,user,d)
            except (GenerationError,WalletConflict,ValidationError):
                return self._render_fresh(flow,s,user,flow._rotate(d,quote=None),'Повтор недоступен. Проверьте публикацию.')
            s.refresh(user)
            resume=d.get('resume',{})
            return resume,body(f"Задача #{job['id']} принята.",[[button('Проверить статус','apix:status:'+str(job['id']))],[home_button()]],flow.username)
        return self._render_fresh(flow,s,user,d,'Кнопка устарела.')

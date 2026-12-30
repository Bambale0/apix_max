"""Owner-scoped native MAX trend and T-Bank tariff management, no payment action."""
import re
from decimal import Decimal
from time import time
from urllib.parse import quote,unquote

from pydantic import ValidationError
from sqlalchemy import select

from .bot_flow import body,button,home_button,balance
from .db import CatalogModel,CuratedTrend,MediaObject,TrendManager,PaymentAdminRole
from .generation import GenerationError,VerifiedModel
from .payment_admin import PaymentConfig,PaymentDenied
from .payments import PaymentError
from .trends import TrendDraft,TrendChange

TEXT_FIELDS={'title':'Название','description':'Описание','category':'Категория','prompt':'Промпт','reference_slots':'Подписи фото'}
PARAM_FIELDS={'count':'Количество','mode':'Режим','duration':'Длительность','aspect_ratio':'Формат','quality':'Качество','resolution':'Разрешение'}


class NativeManager:
    def __init__(self,trends,bank,*,owner_id=None,synthetic=False):
        self.trends=trends
        self.bank=bank
        self.owner_id=owner_id
        self.synthetic=synthetic

    def available(self,s,user):
        eligible=not user.is_blocked and (self.synthetic or self.owner_id==user.id)
        return {'trends':bool(eligible and self.trends.enabled and s.get(TrendManager,user.id)),
                'tbank':bool(eligible and self.bank.enabled and s.get(PaymentAdminRole,user.id))}

    @staticmethod
    def _page(flow,text,rows=()):
        return body(text,list(rows)+[[button('← Админ-панель','apix:menu:admin')],[home_button()]],flow.username,append_app=False)

    def _trend(self,s,user,ident):
        self.trends._admin(s,user.id)
        row=s.scalar(select(CuratedTrend).where(CuratedTrend.id==ident,CuratedTrend.owner_id==user.id))
        if row is None:raise GenerationError('Тренд недоступен')
        return row

    def _plan(self,s,user,key):
        row=next((x for x in self.bank.list(user.id,session=s)['plans'] if x['plan_key']==key),None)
        if not row:raise PaymentDenied('Пакет недоступен')
        return row

    def _list(self,flow,s,user,section,offset=0):
        if section=='trends':
            items=self.trends.admin_list(user.id,session=s)
            rows=[[button(f"#{r['id']} {r['title']}",f"apix:manage:trends:view:{r['id']}")] for r in items[offset:offset+20]]
            rows.append([button('Новый фото-тренд','apix:manage:trends:new:image'),button('Новый видео-тренд','apix:manage:trends:new:video')])
        else:
            items=self.bank.list(user.id,session=s)['plans']
            rows=[[button(f"{r['label']} · {r['price_rub_minor']/100:.2f} ₽",f"apix:manage:tbank:view:{quote(r['plan_key'],safe='')}")] for r in items[offset:offset+20]]
        nav=([button('←',f'apix:manage:{section}:list:{offset-20}')] if offset else [])+([button('→',f'apix:manage:{section}:list:{offset+20}')] if offset+20<len(items) else [])
        return self._page(flow,'👑 Ваши тренды' if section=='trends' else '💳 Пакеты Т-Банка',rows+([nav] if nav else []))

    def _view(self,flow,s,user,section,ident):
        if section=='trends':
            row=self._trend(s,user,int(ident))
            text=f"#{row.id} · {row.title}\nКатегория: {row.category}\nМодель: {row.model_key}\nСтатус: {row.status}\nРевизия: {row.revision}"
            rows=[]
            if row.status!='published':
                rows.extend([[button('Редактировать',f'apix:manage:trends:edit:{row.id}')],[button('Опубликовать',f'apix:manage:trends:transition:{row.id}:publish')]])
            else:
                text+='\nДля редактирования сначала снимите с публикации.'
            if row.status!='archived':rows.append([button('Снять с публикации',f'apix:manage:trends:transition:{row.id}:archive')])
        else:
            row=self._plan(s,user,ident)
            text=f"{row['label']}\nКредитов: {balance(row['credits_minor'])}\nЦена: {row['price_rub_minor']/100:.2f} ₽\n{'Активен' if row['binding_enabled'] else 'Отключён'}\nРевизия: {row['plan_revision']}/{row['binding_revision']}"
            rows=[]
            if row['binding_revision'] and row['merchant_ref']==self.bank.merchant_ref:
                rows.append([button('Изменить сумму',f"apix:manage:tbank:edit:{quote(ident,safe='')}")])
        return self._page(flow,text,rows+[[button('← Список',f'apix:manage:{section}:list:0')]])

    def _new(self,flow,s,user,d,section,action,ident):
        if d.get('step') in ('repeat','payment','cashout','native_admin') or any(r.status in ('pending','fetching') for r in flow._refs(s,user,d)):
            return d,flow._render(d,user.credits_minor,'Завершите или отмените активное действие.')
        attrs={'section':section,'action':action,'resume':d,'phase':'edit','expires':int(time())+1800}
        if section=='trends':
            if action=='new':
                if ident not in ('image','video'):raise ValueError()
                values={'kind':ident,'title':'','description':'','category':'','model':'','prompt':'','mode':'text','count':1,'reference_slots':[]}
            else:
                row=self._trend(s,user,int(ident))
                attrs.update(ident=row.id,revision=row.revision)
                if action=='edit' and row.status=='published':raise GenerationError('Сначала снимите с публикации')
                values={k:v for k,v in self.trends._admin_view(row).items() if k in TrendDraft.model_fields}
            attrs['values']=values
            if action in ('publish','archive'):attrs['phase']='confirm'
        else:
            row=self._plan(s,user,ident)
            if not row['binding_revision'] or row['merchant_ref']!=self.bank.merchant_ref:raise PaymentDenied('Привязка недоступна')
            attrs.update(ident=ident,revision=row['plan_revision'],binding_revision=row['binding_revision'],old_credits=row['credits_minor'],old_price=row['price_rub_minor'],phase='amount')
        state=flow._state('native_admin',**attrs)
        return state,self.render(flow,state)

    def _model_rows(self,s,kind):
        found=[]
        for row in s.scalars(select(CatalogModel).where(CatalogModel.kind==kind,CatalogModel.enabled.is_(True)).order_by(CatalogModel.key)):
            if not self.trends.store.model_allowed(row):continue
            try:VerifiedModel.model_validate(row.contract.get('generation'))
            except ValidationError:continue
            found.append(row)
        return found

    def render(self,flow,d,notice=''):
        phase=d.get('phase');section=d['section'];rows=[]
        if section=='tbank':
            if phase=='amount':
                text=f"Введите два числа: количество кредитов и цену в рублях через пробел.\nСейчас: {balance(d['old_credits'])} / {d['old_price']/100:.2f} ₽"
            else:
                text=f"Изменить пакет?\n{balance(d['old_credits'])} → {balance(d['new_credits'])}\n{d['old_price']/100:.2f} ₽ → {d['new_price']/100:.2f} ₽\nПривязка и доступность не меняются."
                rows.append([flow._control(d,'manager_confirm','✅ Подтвердить')])
        else:
            v=d['values']
            if phase=='confirm':
                action={'new':'Создать черновик','edit':'Сохранить изменения','publish':'Опубликовать','archive':'Снять с публикации'}[d['action']]
                text=f"{action}: {v['title']}\nКатегория: {v['category']}\nМодель: {v['model']}\nРежим: {v['mode']} · Количество: {v['count']}\nПромпт: {len(v['prompt'])} символов\nРеференсов: {len(v['reference_slots'])}"
                for key in ('aspect_ratio','quality','resolution','duration'):
                    if v.get(key) is not None:text+=f"\n{PARAM_FIELDS[key]}: {v[key]}"
                rows.append([flow._control(d,'manager_confirm','✅ Подтвердить')])
                rows.append([flow._control(d,'manager_readprompt:0','Прочитать промпт')])
                if d['action'] in ('new','edit'):rows.append([flow._control(d,'manager_back','Назад к редактированию')])
            elif phase=='readprompt':
                raw=v['prompt'];page=d['prompt_page'];size=3000
                text=f"Промпт · часть {page+1}\n\n"+raw[page*size:(page+1)*size]
                nav=([flow._control(d,'manager_readprompt:'+str(page-1),'←')] if page else [])+([flow._control(d,'manager_readprompt:'+str(page+1),'→')] if (page+1)*size<len(raw) else [])
                if nav:rows.append(nav)
                rows.append([flow._control(d,'manager_promptback','Назад к подтверждению')])
            elif phase=='model':
                text='Выберите проверенную модель'
                rows.extend([[flow._control(d,'manager_model:'+str(idx),r['label'])] for idx,r in enumerate(d['choices'])])
                offset=d['model_offset']
                nav=([flow._control(d,'manager_modelpage:'+str(offset-20),'←')] if offset else [])+([flow._control(d,'manager_modelpage:'+str(offset+20),'→')] if d['model_more'] else [])
                if nav: rows.append(nav)
                rows.append([flow._control(d,'manager_back','Назад')])
            elif phase=='text':
                field=d['field'];text=f"Введите: {TEXT_FIELDS[field]}."
                if field=='reference_slots':text+=' Каждая подпись с новой строки; для пустого списка отправьте «-».'
                if field=='prompt':
                    text+=f" Можно прислать части без изменения пробелов. Сейчас: {len(d.get('prompt_buffer',''))} символов."
                    rows.append([flow._control(d,'manager_prompt_done','Готово')])
                rows.append([flow._control(d,'manager_back','Назад')])
            elif phase=='choice':
                text='Выберите: '+PARAM_FIELDS[d['field']]
                rows.extend([[flow._control(d,'manager_option:'+str(i),str(value) if value is not None else 'Авто / нет')] for i,value in enumerate(d['choices'])])
                rows.append([flow._control(d,'manager_back','Назад')])
            elif phase=='cover':
                text='Выберите свою ранее загруженную обложку'
                rows.extend([[flow._control(d,'manager_cover:'+str(i),value['label'])] for i,value in enumerate(d['choices'])])
                rows.append([flow._control(d,'manager_cover_clear','Без обложки'),flow._control(d,'manager_back','Назад')])
            else:
                text=f"Черновик тренда\nНазвание: {v['title'] or '—'}\nКатегория: {v['category'] or '—'}\nМодель: {v['model'] or '—'}\nПромпт: {len(v['prompt'])} символов\nРежим: {v['mode']} · Количество: {v['count']}\nРеференсов: {len(v['reference_slots'])}\nОбложка: {'выбрана' if v.get('cover_id') else 'нет'}"
                rows=[[flow._control(d,'manager_text:'+k,label) for k,label in pair] for pair in [[('title','Название'),('category','Категория')],[('description','Описание'),('prompt','Промпт')],[('reference_slots','Подписи фото')]]]
                rows.append([flow._control(d,'manager_modelpage:0','Сменить модель')])
                for i,key in enumerate(PARAM_FIELDS):
                    if i%2==0:rows.append([])
                    rows[-1].append(flow._control(d,'manager_param:'+key,PARAM_FIELDS[key]))
                rows.append([flow._control(d,'manager_coverpage','Обложка')])
                rows.append([flow._control(d,'manager_preview','Проверить и сохранить')])
        rows.append([flow._control(d,'manager_cancel','Отмена')])
        return body((notice+'\n\n' if notice else '')+text,rows,flow.username,append_app=False)

    def _update(self,flow,d,**kwargs):
        new=flow._rotate(d,**kwargs)
        return new,self.render(flow,new)

    def _confirm(self,flow,s,user,d):
        action=d['action']
        try:
            with s.begin_nested():
                if d['section']=='trends':
                    if action=='new':
                        self.trends.create(user.id,TrendDraft(**d['values']),session=s);notice='Тренд сохранён как черновик.'
                    elif action=='edit':
                        self.trends.edit(user.id,d['ident'],TrendChange(expected_revision=d['revision'],**d['values']),session=s);notice='Тренд сохранён.'
                    elif action in ('publish','archive'):
                        self.trends.transition(user.id,d['ident'],d['revision'],action,session=s)
                        notice='Тренд опубликован.' if action=='publish' else 'Тренд снят с публикации.'
                    else:raise ValueError()
                else:
                    row=self._plan(s,user,d['ident'])
                    if row['merchant_ref']!=self.bank.merchant_ref or row['plan_revision']!=d['revision'] or row['binding_revision']!=d['binding_revision']:raise ValueError()
                    values=PaymentConfig(expected_plan_revision=d['revision'],expected_binding_revision=d['binding_revision'],
                        credits_minor=d['new_credits'],price_rub_minor=d['new_price'],offer_id=row['offer_id'],product_name=row['product_name'],
                        offer_name=row['offer_name'],enabled=row['binding_enabled'])
                    updated=self.bank.change(user.id,d['ident'],values,session=s)
                    # Even a legacy inconsistent plan must never become enabled through an amount edit.
                    if any(updated[k]!=row[k] for k in ('plan_enabled','binding_enabled','merchant_ref','offer_id','product_name','offer_name')):
                        raise ValueError('Изменение статуса или привязки запрещено')
                    notice='Тариф сохранён. Привязка и статус не изменены.'
        except (GenerationError,PaymentError,PaymentDenied,ValidationError,ValueError):
            return d.get('resume',{}),self._page(flow,'Данные изменились или действие недоступно. Откройте актуальный список.')
        return d.get('resume',{}),self._page(flow,notice)

    def handle(self,flow,s,user,event,d):
        grants=self.available(s,user)
        if d.get('step')=='native_admin':
            if not grants.get(d['section']):return d.get('resume',{}),self._page(flow,'Доступ ограничен.')
            if int(time())>d['expires']:return d.get('resume',{}),self._page(flow,'Черновик истёк.')
            if event.name in ('/cancel','/menu','/admin'):
                return d.get('resume',{}),self._page(flow,'Изменения отменены.')
            if event.name=='text':
                try:
                    if d['section']=='tbank' and d['phase']=='amount':
                        parts=event.value.split()
                        if len(parts)!=2 or not all(re.fullmatch(r"[0-9]{1,10}(?:\.[0-9]{1,2})?",p) for p in parts):raise ValueError()
                        credits,price=(int(Decimal(p)*100) for p in parts)
                        if credits<=0 or price<1000:raise ValueError()
                        return self._update(flow,d,phase='confirm',new_credits=credits,new_price=price)
                    if d['section']=='trends' and d['phase']=='text':
                        field=d['field'];v=dict(d['values'])
                        if field=='prompt':
                            chunk=event.raw_text if event.raw_text is not None else event.value
                            merged=d.get('prompt_buffer','')+chunk
                            if len(merged)>20000:
                                new=flow._rotate(d,prompt_overflow=True)
                                return new,self.render(flow,new,'Промпт превысил лимит. Откройте редактирование промпта заново; обрезанное описание нельзя сохранить.')
                            return self._update(flow,d,prompt_buffer=merged)
                        v[field]=([] if event.value=='-' else event.value.splitlines()) if field=='reference_slots' else event.value
                        return self._update(flow,d,values=v,phase='edit')
                    raise ValueError()
                except ValueError:return d,self.render(flow,d,'Некорректное значение.')
            if event.name!='callback':return d,self.render(flow,d,'Используйте актуальные кнопки.')
            parts=event.value.split(':')
            if len(parts)<3 or parts[1]!=d.get('nonce'):return d,self.render(flow,d,'Кнопка устарела.')
            action=parts[2];arg=parts[3] if len(parts)==4 else ''
            if action=='manager_cancel':return d.get('resume',{}),self._page(flow,'Изменения отменены.')
            if action=='manager_confirm' and d['phase']=='confirm':return self._confirm(flow,s,user,d)
            if d['section']!='trends':return d,self.render(flow,d,'Кнопка устарела.')
            v=dict(d['values'])
            try:
                if action=='manager_back':return self._update(flow,d,phase='edit')
                if action=='manager_readprompt' and d['phase'] in ('confirm','readprompt') and arg.isdigit() and int(arg)*3000<len(v['prompt']):
                    return self._update(flow,d,phase='readprompt',prompt_page=int(arg))
                if action=='manager_promptback' and d['phase']=='readprompt':return self._update(flow,d,phase='confirm')
                if action=='manager_text' and arg in TEXT_FIELDS:
                    return self._update(flow,d,phase='text',field=arg,prompt_buffer='',prompt_overflow=False)
                if action=='manager_prompt_done' and d['phase']=='text' and d.get('field')=='prompt':
                    if d.get('prompt_overflow') or not d.get('prompt_buffer','').strip():raise ValueError()
                    v['prompt']=d['prompt_buffer'];return self._update(flow,d,phase='edit',values=v,prompt_buffer='')
                if action=='manager_modelpage' and arg.isdigit() and int(arg)<=1000:
                    offset=int(arg);found=self._model_rows(s,v['kind'])
                    choices=[{'key':r.key,'label':r.contract.get('display_name',r.key)} for r in found[offset:offset+20]]
                    return self._update(flow,d,phase='model',choices=choices,model_offset=offset,model_more=len(found)>offset+20)
                if action=='manager_model' and d['phase']=='model' and arg.isdigit() and int(arg)<len(d['choices']):
                    v['model']=d['choices'][int(arg)]['key'];return self._update(flow,d,phase='edit',values=v)
                if action=='manager_param' and arg in PARAM_FIELDS:
                    row=s.get(CatalogModel,v['model'])
                    if not row or not row.enabled or not self.trends.store.model_allowed(row):raise ValueError()
                    spec=VerifiedModel.model_validate(row.contract['generation'])
                    choices=[m for m in spec.modes if m in ('text','image')] if arg=='mode' else list(spec.counts) if arg=='count' else list(spec.options_for(arg,v['mode'],len(v['reference_slots']))) or [None]
                    return self._update(flow,d,phase='choice',field=arg,choices=choices)
                if action=='manager_option' and d['phase']=='choice' and arg.isdigit() and int(arg)<len(d['choices']):
                    v[d['field']]=d['choices'][int(arg)];return self._update(flow,d,phase='edit',values=v)
                if action=='manager_coverpage':
                    rows=s.execute(select(MediaObject.id,MediaObject.filename).where(MediaObject.user_id==user.id,MediaObject.purpose=='reference',MediaObject.kind==v['kind']).order_by(MediaObject.created_at.desc()).limit(20)).all()
                    return self._update(flow,d,phase='cover',choices=[{'key':ident,'label':str(filename)[:95]+' · '+ident[-6:]} for ident,filename in rows])
                if action=='manager_cover_clear' and d['phase']=='cover':
                    v['cover_id']=None;return self._update(flow,d,phase='edit',values=v)
                if action=='manager_cover' and d['phase']=='cover' and arg.isdigit() and int(arg)<len(d['choices']):
                    v['cover_id']=d['choices'][int(arg)]['key'];return self._update(flow,d,phase='edit',values=v)
                if action=='manager_preview' and d['action'] in ('new','edit'):
                    self.trends._validate(s,user.id,TrendDraft(**v))
                    return self._update(flow,d,phase='confirm')
            except (GenerationError,ValidationError,ValueError,KeyError):
                return d,self.render(flow,d,'Проверьте совместимость модели, параметры, описание и материалы.')
            return d,self.render(flow,d,'Кнопка устарела.')

        parts=event.value.split(':')
        section=parts[2] if len(parts)>=4 else None
        if not grants.get(section):return d,self._page(flow,'Доступ ограничен.')
        action=parts[3]
        try:
            if action=='list' and len(parts)==5 and parts[4].isdigit() and 0<=int(parts[4])<=1000:
                return d,self._list(flow,s,user,section,int(parts[4]))
            if action=='view' and len(parts)==5:return d,self._view(flow,s,user,section,unquote(parts[4]))
            if action=='edit' and len(parts)==5:return self._new(flow,s,user,d,section,'edit',unquote(parts[4]))
            if section=='trends' and action=='new' and len(parts)==5:return self._new(flow,s,user,d,section,'new',parts[4])
            if section=='trends' and action=='transition' and len(parts)==6 and parts[5] in ('publish','archive'):
                return self._new(flow,s,user,d,section,parts[5],parts[4])
        except (GenerationError,PaymentError,PaymentDenied,ValidationError,ValueError):
            return d,self._page(flow,'Действие недоступно или данные изменились.')
        return d,self._page(flow,'Кнопка устарела.')

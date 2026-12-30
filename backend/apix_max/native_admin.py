"""Role-scoped MAX chat administration in the existing update transaction."""
from datetime import datetime, time, timezone
from uuid import NAMESPACE_URL, uuid5
import re
from decimal import Decimal
from urllib.parse import quote,unquote

from sqlalchemy import select, func
from pydantic import ValidationError

from .bot_flow import body, button, home_button, balance
from .db import CatalogAdmin, CatalogModel, ManualCreditAdminRole, OperationsAdminRole, FinanceAdminRole, UserAdminRole, User, PromptModerator, LibraryPrompt
from .manual_credit import ManualPreview, ManualConfirm, ManualDenied, ManualConflict, ManualMissing
from .finance_admin import MOSCOW, FinanceConflict
from .operations_admin import OperationsAdmin
from .catalog import PriceChange, CatalogDenied, CatalogConflict
from .user_admin import AccessChange, UserAdminDenied, UserAdminConflict, UserAdminMissing
from .library import LibraryError, Review

PRESETS=(10,100,1000)


class NativeAdmin:
    def __init__(self,store,username,credit,operations,finance,users,*,catalog,library):
        self.store=store
        self.username=username
        self.credit=credit
        self.operations=operations
        self.finance=finance
        self.users=users
        self.catalog=catalog
        self.library=library

    def _available(self,s,user):
        return {
            'catalog':s.get(CatalogAdmin,user.id) is not None,
            'credit':self.credit.enabled and self.credit.preprod_owner_id==user.id and s.get(ManualCreditAdminRole,user.id) is not None,
            'operations':self.operations.enabled and s.get(OperationsAdminRole,user.id) is not None,
            'finance':self.finance.enabled and s.get(FinanceAdminRole,user.id) is not None,
            'users':self.users.enabled and s.get(UserAdminRole,user.id) is not None,
            'moderation':self.library.enabled and s.get(PromptModerator,user.id) is not None,
        }

    def _page(self,text,rows=()):
        return body(text,list(rows)+[[button('← Админ-панель','apix:menu:admin')],[home_button()]],self.username,append_app=False)

    def handle(self,s,user,event):
        grants=self._available(s,user)
        manager=getattr(self,'management',None)
        management=manager.available(s,user) if manager else {}
        if user.is_blocked or not (any(grants.values()) or any(management.values())):
            return self._page('Доступ ограничен.')
        parts=event.value.split(':') if event.name=='callback' else []
        if event.name=='/adminprice':
            if not grants['catalog']:return self._page('Доступ ограничен.')
            return self._price_preview(s,event.value)
        if event.name=='/admin' or event.value=='apix:menu:admin':
            labels={'finance':'📊 Статистика / Финансы','operations':'📋 Очередь генераций','catalog':'💳 Прайс-лист','users':'👥 Пользователи','credit':'💰 Начислить тестовые кредиты','moderation':'🗂 Промпты (модерация)'}
            rows=[[button(label,'apix:admin:'+key)] for key,label in labels.items() if grants[key]]
            rows.extend([[button(label,f'apix:manage:{key}:list:0')] for key,label in {'trends':'👑 Тренды','tbank':'💳 Пакеты Т-Банка'}.items() if management.get(key)])
            return body('🔧 Панель администратора APIX MAX\n\nУправление в текстовом боте.',rows+[[home_button()]],self.username,append_app=False)
        if len(parts)<3 or not grants.get(parts[2],False):
            return self._page('Доступ ограничен.')
        action=parts[2]
        if action=='credit':
            try:
                with s.begin_nested():
                    return self._credit(s,user,event,parts)
            except (ManualDenied,ManualConflict,ManualMissing,ValidationError):
                return self._page('Корректировка недоступна. Создайте новый расчёт.')
        if action in ('catalog','users','moderation'):
            try:
                with s.begin_nested():
                    if action=='catalog':return self._catalog(s,user,parts)
                    if action=='users':return self._users(s,user,parts)
                    return self._moderation(s,user,parts)
            except (CatalogDenied,CatalogConflict,UserAdminDenied,UserAdminConflict,UserAdminMissing,LibraryError,ValidationError,ValueError):
                return self._page('Действие недоступно или данные изменились. Откройте актуальный список.')
        if len(parts)!=3:
            return self._page('Кнопка устарела.')
        if action=='operations':
            stamp=datetime.now(timezone.utc)
            rows=s.execute(OperationsAdmin._query([],20)).all()
            cards=[OperationsAdmin._card(row,stamp) for row in rows]
            lines=['📋 Последние 20 генераций']
            lines.extend(f"#{c['id']} • {c['model']} • {c['status']} • {balance(c['cost_minor'])}"+(' ⚠ Проверка' if c['review_required'] else '') for c in cards)
            return self._page('\n'.join(lines) if cards else '📋 Генераций пока нет.')
        if action=='finance':
            end=datetime.now(timezone.utc)
            start=datetime.combine(end.astimezone(MOSCOW).date(),time.min,MOSCOW).astimezone(timezone.utc)
            try:
                report=self.finance._report_in(s,start,end,1)
            except FinanceConflict:
                return self._page('Отчёт недоступен: слишком много записей.')
            totals=report['totals'];usage=report['usage']
            return self._page(f"📊 Финансы сегодня (МСК)\nПодтверждённые оплаты: {totals['paid_count']}\nЧистые поступления: {int(totals['net_minor'])/100:.2f} ₽\nЗачтённые генерации: {usage['captured_count']}\nПотрачено: {balance(int(usage['captured_credits_minor']))}\nРучные кредиты не являются оплатой.")
        return self._page('Кнопка устарела.')

    def _credit(self,s,user,event,parts):
        if len(parts)==3:
            return self._page(f'💰 Тестовый баланс: {balance(user.credits_minor)}\nВыберите сумму. Это не оплата; реальные генерации расходуют средства API.',[[button(f'+{amount} кр.',f'apix:admin:credit:preview:{amount}') for amount in PRESETS]])
        if len(parts)==5 and parts[3]=='preview' and parts[4] in tuple(map(str,PRESETS)):
            amount=int(parts[4])*100
            key=str(uuid5(NAMESPACE_URL,'max-native-credit:'+event.event_key))
            preview=self.credit.preview(user.id,ManualPreview(target_max_id=str(user.max_user_id),delta_minor=amount,reason='promotional',request_key=key),session=s)
            return self._page(f"Начислить {balance(amount)}?\nДо: {balance(preview['before_balance'])}\nПосле: {balance(preview['after_balance'])}\nПодтверждение действует 5 минут. Это не оплата.",[[button('✅ Подтвердить','apix:admin:credit:confirm:'+preview['id'])]])
        if len(parts)==5 and parts[3]=='confirm':
            result=self.credit.apply(user.id,parts[4],ManualConfirm(confirmed=True),session=s)
            return self._page(f"✅ Начисление учтено. Баланс после корректировки: {balance(result['after_balance'])}.")
        return self._page('Кнопка устарела.')

    @staticmethod
    def _price_dimensions(row):
        spec=row.contract.get('generation') or {}
        for dimension in ('quality_price_minor','resolution_price_minor'):
            values=spec.get(dimension) or {}
            if values:
                return dimension,sorted(values)
        return None,[]

    def _price_body(self,row,raw):
        dimension,keys=self._price_dimensions(row)
        values=raw.split(',')
        if len(values)!=(len(keys) or 1) or not all(re.fullmatch(r'[0-9]{1,10}(?:\.[0-9]{1,2})?',x) for x in values):
            raise ValueError('Invalid tariff')
        minor=[int(Decimal(x)*100) for x in values]
        if min(minor)<=0:raise ValueError('Positive tariff required')
        kwargs={dimension:dict(zip(keys,minor))} if dimension else {}
        return PriceChange(expected_revision=row.revision,credits_minor=min(minor),**kwargs)

    def _price_preview(self,s,raw):
        args=raw.split()
        if len(args)!=2:return self._page('Формат: /adminprice ключ 1.50 или список тарифов через запятую. Выберите модель в прайс-листе.')
        row=s.get(CatalogModel,args[0])
        if not row or not row.enabled or not self.store.model_listed(row):return self._page('Модель недоступна.')
        try:change=self._price_body(row,args[1])
        except (ValueError,ValidationError):return self._page('Укажите все положительные тарифы точно в указанном порядке.')
        dim,keys=self._price_dimensions(row)
        old=(row.contract.get('generation') or {}).get(dim,{}) if dim else {}
        new=getattr(change,dim) if dim else {}
        lines=[f"Изменить тарификацию {row.contract.get('display_name',row.key)}?"]
        if dim:lines.extend(f'{k}: {balance(old[k])} → {balance(new[k])}' for k in keys)
        else:lines.append(f"{balance(row.contract['credits_minor'])} → {balance(change.credits_minor)}")
        payload=f'apix:admin:catalog:confirm:{quote(row.key,safe="")}:{row.revision}:{args[1]}'
        if len(payload)>256:return self._page('Слишком длинная конфигурация.')
        return self._page('\n'.join(lines),[[button('✅ Сохранить тарифы',payload)]])

    def _catalog(self,s,user,parts):
        if len(parts)==3:
            rows=s.scalars(select(CatalogModel).where(CatalogModel.enabled.is_(True)).order_by(CatalogModel.kind,CatalogModel.key)).all()
            buttons=[[button(f"⚙ {r.contract.get('display_name',r.key)} · {balance(r.contract['credits_minor'])}",'apix:admin:catalog:view:'+quote(r.key,safe=''))] for r in rows if self.store.model_listed(r)]
            return self._page('💳 Прайс-лист · выберите модель для просмотра и редактирования',buttons[:27]+([[button('Ещё модели','apix:admin:catalog:more')]] if len(buttons)>27 else []))
        if parts[3]=='more' and len(parts)==4:
            rows=s.scalars(select(CatalogModel).where(CatalogModel.enabled.is_(True)).order_by(CatalogModel.kind,CatalogModel.key)).all()
            listed=[r for r in rows if self.store.model_listed(r)]
            return self._page('💳 Продолжение прайс-листа',[[button(r.contract.get('display_name',r.key),'apix:admin:catalog:view:'+quote(r.key,safe=''))] for r in listed[27:55]])
        if len(parts)<5:raise ValueError
        row=s.get(CatalogModel,unquote(parts[4]))
        if not row or not row.enabled or not self.store.model_listed(row):raise ValueError
        if parts[3]=='view' and len(parts)==5:
            dimension,keys=self._price_dimensions(row)
            rates=(row.contract.get('generation') or {}).get(dimension,{}) if dimension else {}
            text=f"{row.contract.get('display_name',row.key)}\nТекущий тариф: {balance(row.contract['credits_minor'])}"
            if dimension:text+='\n'+'\n'.join(f'{k}: {balance(rates[k])}' for k in keys)
            text+=f"\nДля изменения отправьте команду:\n/adminprice {row.key} "+(','.join(f'{rates[k]/100:.2f}' for k in keys) if dimension else f"{row.contract['credits_minor']/100:.2f}")
            return self._page(text)
        if parts[3]=='confirm' and len(parts)==7 and int(parts[5])==row.revision:
            change=self._price_body(row,parts[6])
            result=self.catalog.change_price(user.id,row.key,change,session=s)
            return self._page(f"✅ Тариф сохранён. Ревизия {result['revision']}.")
        raise ValueError

    def _users(self,s,user,parts):
        if len(parts)==3:
            total=s.scalar(select(func.count(User.id)))
            blocked=s.scalar(select(func.count(User.id)).where(User.is_blocked.is_(True)))
            rows=s.scalars(select(User).order_by(User.id.desc()).limit(20)).all()
            buttons=[[button(f"#{r.id} · {'Заблокирован' if r.is_blocked else 'Активен'}",'apix:admin:users:view:'+str(r.id))] for r in rows]
            return self._page(f'👥 Пользователи MAX\nВсего: {total}\nЗаблокировано: {blocked}\nПоследние 20',buttons)
        if len(parts)<5 or not parts[4].isdigit():raise ValueError
        target=int(parts[4]);row=s.get(User,target)
        if not row:raise ValueError
        protected=target==user.id or target in self.users._protected(s,[target])
        if parts[3]=='view' and len(parts)==5:
            text=f"Пользователь #{target}\nИмя: {row.first_name} {row.last_name or ''}\nБаланс: {balance(row.credits_minor)}\nСтатус: {'заблокирован' if row.is_blocked else 'активен'}"
            if protected:return self._page(text+'\nСлужебная учётная запись защищена.')
            action='unblock' if row.is_blocked else 'block'
            label='Разблокировать' if row.is_blocked else 'Заблокировать'
            return self._page(text,[[button(label,f'apix:admin:users:preview:{target}:{row.access_revision}:{action}')]])
        if protected or len(parts)!=7 or int(parts[5])!=row.access_revision or parts[6] not in ('block','unblock'):raise ValueError
        blocked=parts[6]=='block'
        if row.is_blocked==blocked:raise ValueError
        if parts[3]=='preview':
            return self._page(f"{'Заблокировать' if blocked else 'Разблокировать'} пользователя #{target}?",[[button('✅ Подтвердить',f'apix:admin:users:confirm:{target}:{row.access_revision}:{parts[6]}')]])
        if parts[3]=='confirm':
            self.users.change(user.id,target,AccessChange(expected_revision=row.access_revision,blocked=blocked,reason='manual_review' if blocked else 'resolved'),session=s)
            return self._page('✅ Статус изменён.')
        raise ValueError

    def _moderation(self,s,user,parts):
        if len(parts)==3:
            rows=s.scalars(select(LibraryPrompt).where(LibraryPrompt.status=='pending',LibraryPrompt.user_id!=user.id).order_by(LibraryPrompt.id).limit(20)).all()
            return self._page('🗂 Ожидают модерации' if rows else '🗂 Нет промптов для модерации',[[button(f"#{r.id} {r.title}",f'apix:admin:moderation:view:{r.id}')] for r in rows])
        if len(parts)<5 or not parts[4].isdigit():raise ValueError
        row=s.get(LibraryPrompt,int(parts[4]))
        if not row or row.user_id==user.id or row.status!='pending':raise ValueError
        if parts[3]=='view' and len(parts)==5:
            # Long prompts cannot safely be approved based on a truncated preview.
            if row.cover_media_id or len(row.prompt_text)+len(row.title)+len(row.description)>3600:
                return self._page(f'#{row.id}: {row.title}\nОбложка или длинный промпт требуют полного просмотра; решение из короткого превью недоступно.')
            text=f'#{row.id}: {row.title}\n{row.description}\n{row.prompt_text}'
            return self._page(text,[[button('Одобрить',f'apix:admin:moderation:preview:{row.id}:approve'),button('Отклонить',f'apix:admin:moderation:preview:{row.id}:reject')]])
        if len(parts)!=6 or parts[5] not in ('approve','reject'):raise ValueError
        if row.cover_media_id or len(row.prompt_text)+len(row.title)+len(row.description)>3600:raise ValueError
        if parts[3]=='preview':
            return self._page(f"{'Одобрить' if parts[5]=='approve' else 'Отклонить'} промпт #{row.id}? Причина отклонения: не соответствует правилам публикации." if parts[5]=='reject' else f'Одобрить промпт #{row.id}?',[[button('✅ Подтвердить',f'apix:admin:moderation:confirm:{row.id}:{parts[5]}')]])
        if parts[3]=='confirm':
            result=self.library.review(user.id,row.id,parts[5],Review(reason='Не соответствует правилам публикации' if parts[5]=='reject' else None),session=s)
            return self._page('✅ Решение учтено: '+result['status'])
        raise ValueError

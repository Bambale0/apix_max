"""Role-scoped MAX chat administration in the existing update transaction."""
from datetime import datetime, time, timezone
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select, func
from pydantic import ValidationError

from .bot_flow import body, button, home_button, balance
from .db import CatalogAdmin, CatalogModel, ManualCreditAdminRole, OperationsAdminRole, FinanceAdminRole, UserAdminRole, User
from .manual_credit import ManualPreview, ManualConfirm, ManualDenied, ManualConflict, ManualMissing
from .finance_admin import MOSCOW, FinanceConflict
from .operations_admin import OperationsAdmin

PRESETS=(10,100,1000)


class NativeAdmin:
    def __init__(self,store,username,credit,operations,finance,users):
        self.store=store
        self.username=username
        self.credit=credit
        self.operations=operations
        self.finance=finance
        self.users=users

    def _available(self,s,user):
        return {
            'catalog':s.get(CatalogAdmin,user.id) is not None,
            'credit':self.credit.enabled and self.credit.preprod_owner_id==user.id and s.get(ManualCreditAdminRole,user.id) is not None,
            'operations':self.operations.enabled and s.get(OperationsAdminRole,user.id) is not None,
            'finance':self.finance.enabled and s.get(FinanceAdminRole,user.id) is not None,
            'users':self.users.enabled and s.get(UserAdminRole,user.id) is not None,
        }

    def _page(self,text,rows=()):
        return body(text,list(rows)+[[button('← Админ-панель','apix:menu:admin')],[home_button()]],self.username,append_app=False)

    def handle(self,s,user,event):
        grants=self._available(s,user)
        if user.is_blocked or not any(grants.values()):
            return self._page('Доступ ограничен.')
        parts=event.value.split(':') if event.name=='callback' else []
        if event.name=='/admin' or event.value=='apix:menu:admin':
            labels={'finance':'📊 Статистика / Финансы','operations':'📋 Очередь генераций','catalog':'💳 Прайс-лист','users':'👥 Пользователи','credit':'💰 Начислить тестовые кредиты'}
            rows=[[button(label,'apix:admin:'+key)] for key,label in labels.items() if grants[key]]
            return body('🔧 Панель администратора APIX MAX\n\nУправление в текстовом боте.',rows+[[home_button()]],self.username,append_app=False)
        if len(parts)<3 or not grants.get(parts[2],False):
            return self._page('Доступ ограничен.')
        action=parts[2]
        if action=='credit':
            try:
                with s.begin_nested():
                    return self._credit(s,user,event,parts)
            except (ManualDenied,ManualConflict,ManualMissing,ValidationError) as exc:
                return self._page('Корректировка недоступна. Создайте новый расчёт.')
        if len(parts)!=3:
            return self._page('Кнопка устарела.')
        if action=='catalog':
            rows=s.scalars(select(CatalogModel).order_by(CatalogModel.kind,CatalogModel.key)).all()
            lines=['💳 Прайс-лист (стоимость от; кредитов)']
            for row in rows:
                if self.store.model_listed(row):
                    cost=row.contract.get('credits_minor')
                    price=balance(cost) if type(cost) is int else 'не задана'
                    lines.append(f"{'✅' if row.enabled else '⏸'} {row.contract.get('display_name',row.key)}: {price}")
            return self._page('\n'.join(lines))
        if action=='operations':
            stamp=datetime.now(timezone.utc)
            rows=s.execute(OperationsAdmin._query([],20)).all()
            cards=[OperationsAdmin._card(row,stamp) for row in rows]
            lines=['📋 Последние 20 генераций']
            lines.extend(f"#{c['id']} • {c['model']} • {c['status']} • {balance(c['cost_minor'])}"+(' ⚠ Проверка' if c['review_required'] else '') for c in cards)
            return self._page('\n'.join(lines) if cards else '📋 Генераций пока нет.')
        if action=='users':
            total=s.scalar(select(func.count(User.id)))
            blocked=s.scalar(select(func.count(User.id)).where(User.is_blocked.is_(True)))
            return self._page(f'👥 Пользователи MAX\nВсего: {total}\nЗаблокировано: {blocked}')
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

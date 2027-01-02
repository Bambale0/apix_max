"""MAX-only text conversations with durable state and explicit admission.

Runs entirely in the webhook's transaction. No network request is performed.
Media ingestion/result uploads are separate transport steps; a text run cannot
silently consume attachments or start a provider before confirmation.
"""
from datetime import datetime,timezone
from dataclasses import replace
import secrets
import re
from html import escape
from uuid import uuid4
from sqlalchemy import select,update,func
from pydantic import ValidationError
from .db import BotFlowState,BotReply,CatalogModel,GenerationJob,BotMediaImport,CatalogAdmin
from .max_media import attachment_source
from .max_results import request_result,result_status
from .generation import GenerationInput,SubmitInput,VerifiedModel,GenerationError,GenerationDisabled,QuoteChanged
from .wallet import InsufficientCredits,WalletConflict
from .reference_policy import MARKER

MENU={'image':'Фото','video':'Видео','assistant':'Помощник','analysis':'Анализ'}
MODES={'text':'По описанию','image':'С фото','video':'С видео','audio':'С аудио','reference':'С референсами','edit':'Редактирование видео'}
# Recognize canonical numbered slots and legacy bare/underscore labels.
# Removal must not silently retarget an existing prompt.
REFERENCE_MENTION=re.compile(r'(?<![\w@])@?(image|video|audio)[ _]*[1-9][0-9]*(?!\w)',re.I)
FIELDS={'aspect_ratio':'Формат','quality':'Качество','resolution':'Разрешение','duration':'Длительность','count':'Результатов','generate_audio':'Звук'}
def balance(minor):return f'{minor//100}.{minor%100:02d} кр.'
def money(minor):return 'Бесплатно' if minor==0 else balance(minor)
def button(text,payload):return {'type':'callback','text':str(text)[:128],'payload':payload}
def app_button(username,label='😊 Приложение',section=None):
    item={'type':'open_app','text':label,'web_app':username}
    if section:item['payload']='section_'+section
    return item

def body(text,rows,username,*,append_app=True,formatted=False):
    if append_app:rows=rows+[[app_button(username,'Открыть студию')]]
    result={'text':text[:4000],'attachments':[{'type':'inline_keyboard','payload':{'buttons':rows}}]}
    if formatted:result['format']='html'
    return result

def home_button():return button('🏠 На главную','apix:menu:home')

def home_balance(minor):
    return f'{minor//100}.{minor%100:02d}'.rstrip('0').rstrip('.')

def menu(username,credits,notice='',*,admin=False,has_draft=False,native_sections=(),language='ru'):
    # Source: lena_bot@c310c499 artflow/bot/ui/main_menu.py.
    # MAX's catalog remains Neironych-only; do not promise unavailable music.
    text=(
        '✨ <b>APIX — твоя AI-студия</b>\n\n'
        'Создавай изображения, оживляй фото, генерируй видео со звуком и превращай сырые идеи в сильные промпты.\n\n'
        '😊 <b>Приложение</b> — полноценная визуальная студия с моделями, референсами, лентой и оплатой.\n'
        '✨ <b>Создать</b> — быстрый пошаговый запуск прямо в боте.\n'
        '🤖 <b>AI-ассистент</b> — опиши задачу обычными словами, и APIX поможет выбрать путь.\n\n'
        f'💋 На балансе: <b>{home_balance(credits)} кредитов</b>. Точную стоимость покажем до запуска.'
        + ('\n\n'+escape(notice[:300]) if notice else '')
        + ('\n\n🔥 У тебя есть активный черновик. Продолжи его или начни новую работу.' if has_draft else '\n\nВыбирай, с чего начнём 👇')
    )
    rows=[[app_button(username)]]
    if admin:rows.append([app_button(username,'✨ Новая студия APIX','studio')])
    if has_draft:rows.append([button('🔥 Продолжить','apix:menu:resume'),button('🆕 Новая работа','apix:menu:new')])
    rows.extend([
        [button('✨ Создать','apix:menu:create'),button('🤖 AI-ассистент','apix:menu:assistant')],
        [button('📂 Мои работы','apix:menu:works'),button('🔥 Лента идей','apix:menu:feed') if 'feed' in native_sections else app_button(username,'🔥 Лента идей','feed')],
        [button('👑 Тренды','apix:menu:trends') if 'trends' in native_sections else app_button(username,'👑 Тренды','trends'),button('📌 Pinterest','apix:menu:pinterest')],
        [button('💳 Пополнить','apix:menu:balance'),button('☰ Ещё','apix:menu:more')],
    ])
    if admin:rows.append([button('🧪 Тест','apix:menu:test'),button('👑 Админ-панель','apix:menu:admin')])
    if language=='en':
        text=('✨ <b>APIX — your AI creative studio</b>\n\n'
              'Create images, animate photos, generate video with sound and turn rough ideas into strong prompts.\n\n'
              '😊 <b>App</b> — the full visual workspace with models, references, feed and payments.\n'
              '✨ <b>Create</b> — a quick guided flow inside the bot.\n'
              '🤖 <b>AI Assistant</b> — describe the goal and let APIX help choose the path.\n\n'
              f'💋 Balance: <b>{home_balance(credits)} credits</b>. The exact price is shown before every launch.'
              + ('\n\n'+escape(notice[:300]) if notice else '')
              + ('\n\n🔥 You have an active draft. Continue it or start a new work.' if has_draft else '\n\nChoose where to start 👇'))
        translations={'😊 Приложение':'😊 App','✨ Новая студия APIX':'✨ New APIX Studio','🔥 Продолжить':'🔥 Continue','🆕 Новая работа':'🆕 New work',
                      '✨ Создать':'✨ Create','🤖 AI-ассистент':'🤖 AI Assistant','📂 Мои работы':'📂 My work','🔥 Лента идей':'🔥 Ideas feed','👑 Тренды':'👑 Trends',
                      '💳 Пополнить':'💳 Top up','☰ Ещё':'☰ More','🧪 Тест':'🧪 Test','👑 Админ-панель':'👑 Admin panel'}
        for row in rows:
            for item in row:item['text']=translations.get(item['text'],item['text'])
    return body(text,rows,username,append_app=False,formatted=True)

def create_hub(username,language='ru'):
    text=('✨ <b>Что будем создавать?</b>\n\nВыбери не нейросеть, а нужный результат — подходящие модели и параметры появятся дальше.\n\n'
          '🖼 <b>Изображение</b> — создание и редактура фото, работа с референсами.\n'
          '🎬 <b>Видео</b> — текст, оживление фотографий, референсы и звук.\n'
          '📸 <b>Промпт по фото</b> — анализ изображения.\n'
          '🎬 <b>Промпт по видео</b> — анализ движения и сцены.\n'
          '🤖 <b>Подобрать через AI</b> — помощник для выбора сценария.\n\nСтоимость и итоговые параметры будут показаны до запуска.')
    rows=[[button('🖼 Изображение','apix:menu:image'),button('🎬 Видео','apix:menu:video')],
          [button('📸 Промпт по фото','apix:menu:photo_prompt'),button('🎬 Промпт по видео','apix:menu:video_prompt')],
          [button('🤖 Подобрать через AI','apix:menu:assistant')],[home_button()]]
    if language=='en':
        text=('✨ <b>What are we creating?</b>\n\nChoose the result, then pick the model and settings.\n\n'
              '🖼 <b>Image</b> — create or edit images using references.\n🎬 <b>Video</b> — text, photo animation, references and sound.\n'
              '📸 <b>Prompt from photo</b> — image analysis.\n🎬 <b>Prompt from video</b> — scene and motion analysis.\n'
              '🤖 <b>Choose with AI</b> — help selecting the right workflow.\n\nPrice and final settings are shown before launch.')
        labels={'🖼 Изображение':'🖼 Image','🎬 Видео':'🎬 Video','📸 Промпт по фото':'📸 Prompt from photo','🎬 Промпт по видео':'🎬 Prompt from video','🤖 Подобрать через AI':'🤖 Choose with AI','🏠 На главную':'🏠 Home'}
        for row in rows:
            for item in row:item['text']=labels.get(item['text'],item['text'])
    return body(text,rows,username,append_app=False,formatted=True)

def more_hub(username,*,admin=False,native_sections=(),language='ru'):
    text=('☰ <b>Инструменты и возможности APIX</b>\n\n'
          '📚 <b>Библиотека промптов</b> — готовые идеи и шаблоны.\n'
          '👥 <b>Партнёрская программа</b> — приглашения и начисления при доступности.\n'
          '⚙️ <b>Настройки</b> — язык и параметры профиля.\n'
          '❓ <b>Как пользоваться</b> — инструкция по работе с APIX.\n\n'
          'Приложение также доступно прямо отсюда.')
    rows=[[button('📚 Библиотека промптов','apix:menu:library') if 'library' in native_sections else app_button(username,'📚 Библиотека промптов','library'),button('👥 Партнёрка','apix:menu:referrals')],
          [button('⚙️ Настройки','apix:menu:settings'),button('❓ Как пользоваться','apix:menu:help')],
          [app_button(username)]]
    if admin:rows.append([button('👑 Админ-панель','apix:menu:admin')])
    rows.append([home_button()])
    if language=='en':
        text=('☰ <b>Tools and features</b>\n\n📚 <b>Prompt library</b> — ready ideas and reusable templates.\n'
              '👥 <b>Partners</b> — invitations and rewards when available.\n⚙️ <b>Settings</b> — language and profile.\n❓ <b>How it works</b> — help with APIX.')
        labels={'📚 Библиотека промптов':'📚 Prompt library','👥 Партнёрка':'👥 Partners','⚙️ Настройки':'⚙️ Settings','❓ Как пользоваться':'❓ How it works','😊 Приложение':'😊 App','👑 Админ-панель':'👑 Admin panel','🏠 На главную':'🏠 Home'}
        for row in rows:
            for item in row:item['text']=labels.get(item['text'],item['text'])
    return body(text,rows,username,append_app=False,formatted=True)

from .payments import PaymentQuote, PaymentSubmit, PaymentError, email_address, now
from .native_payment_delivery import request_notices, checkout_payload
from .referral_cashout import CashoutQuote,CashoutSubmit
from .referrals import ReferralError

class BotFlow:
    def __init__(self,store,generation,username,*,media_enabled=False,delivery_enabled=False,payments=None,referrals=None,cashouts=None,admin_roles=(CatalogAdmin,),model_preview_enabled=False,content=None,preview_reference_hosts=(),native_paid_enabled=False,admin_panel=None):
        self.store=store;self.generation=generation;self.username=username;self.media_enabled=media_enabled;self.delivery_enabled=delivery_enabled;self.payments=payments;self.referrals=referrals;self.cashouts=cashouts;self.admin_roles=admin_roles
        self.content=content
        self.admin_panel=admin_panel
        self.native_sections=content.sections if content else ()
        self.pinterest_preview=None
        from .max_media import MaxMediaTransport
        self.native_paid_enabled=bool(native_paid_enabled and generation.enabled and not model_preview_enabled)
        self.preview_reference_hosts=MaxMediaTransport._hosts(preview_reference_hosts) if model_preview_enabled or self.native_paid_enabled else frozenset()
        self.model_preview_enabled=model_preview_enabled
        if model_preview_enabled:
            from .model_preview import reviewed_previews
            self.previews=reviewed_previews()
        else:self.previews=()
    def _admin(self,s,user):
        return not user.is_blocked and any(s.get(role,user.id) is not None for role in self.admin_roles)
    def _home(self,s,user,d=None,notice=''):
        return menu(self.username,user.credits_minor,notice,admin=self._admin(s,user),has_draft=bool(d),native_sections=self.native_sections,language=user.language)
    def _unavailable(self,text):
        return body(text,[[home_button()]],self.username,append_app=False)
    def _help(self):
        return body('❓ Как пользоваться APIX\n\n1. Нажмите «Создать» и выберите нужный результат.\n2. Выберите модель и параметры, добавьте описание и референсы.\n3. Перед запуском проверьте цену. Готовые работы находятся в «Моих работах».',
                    [[button('Каталог моделей','apix:menu:catalog')],[button('✨ Создать','apix:menu:create')],[home_button()]],self.username,append_app=False)
    def _settings(self,user,notice=''):
        en=user.language=='en'
        label='🇬🇧 English' if en else '🇷🇺 Русский'
        text=('⚙️ <b>Settings</b>\n\nHere you can change the interface language.\n\n🌍 Language: ' if en else '⚙️ <b>Настройки</b>\n\nЗдесь можно изменить язык интерфейса.\n\n🌍 Язык: ')+label
        if notice:text+='\n\n'+escape(notice)
        return body(text,[[button(('✅ ' if not en else '')+'🇷🇺 Русский','apix:lang:ru')],
            [button(('✅ ' if en else '')+'🇬🇧 English','apix:lang:en')],[app_button(self.username,'App settings' if en else 'Настройки приложения','settings')],
            [button('◀ Back' if en else '◀ Назад','apix:menu:more')]],self.username,append_app=False,formatted=True)
    def _pinterest_start(self,s,user,d):
        if not self.pinterest_preview:return d,self._unavailable('📌 Pinterest\n\nСценарий Pinterest пока не подключён в MAX. Генерация не запускается.')
        if d and d.get('step')!='pinterest':return d,self._render(d,user.credits_minor,'У вас уже есть черновик. Завершите или отмените его.')
        d=d or self._state('pinterest',preview=True,phase='scene')
        return d,self._render_pinterest(d)
    def _render_pinterest(self,d,notice=''):
        if not self.pinterest_preview:return self._unavailable('Тест Pinterest закрыт.')
        phase=d['phase'];rows=[];text=(notice+'\n\n' if notice else '')+'📌 Pinterest · тестовый режим\n\n'
        text+='Загрузка файлов и платный запуск закрыты. Можно проверить шаги настройки.\n\n'
        if phase=='scene':
            text+='РЕФЕРЕНС\nФото, которое повторяем: сцена, свет и поза.'
            rows=[[self._control(d,'pin_next','Пропустить загрузку (тест)')]]
        elif phase=='identity':
            text+='ТЫ\nВаше основное фото. Внешность берётся с него.'
            rows=[[self._control(d,'pin_next','Пропустить загрузку (тест)')]]
        elif phase=='extra':
            text+=f"Дополнительные ракурсы помогают сохранить лицо и пропорции. До {self.pinterest_preview['max_identity_angles']} фото. Файлы не загружены."
            rows=[[self._control(d,'pin_add','➕ Добавить фото')],[self._control(d,'pin_next','➡️ Продолжить')],[self._control(d,'pin_clear','🗑 Убрать дополнительные фото')]]
        elif phase=='height':text+='Рост:\nВведите число от 120 до 230 см.'
        elif phase=='weight':text+='Вес:\nВведите число от 30 до 250 кг.'
        elif phase=='review':
            text+=f"РЕФЕРЕНС: не загружен\nТЫ: не загружен\n\nРост: {d['height']} см\nВес: {d['weight']} кг\n\nТариф не рассчитан. Запуск закрыт."
            rows=[[self._control(d,'pin_edit','Изменить рост и вес')]]
        rows+=[[app_button(self.username,'Открыть Pinterest в приложении','pinterest')],self._cancel_row(d),[home_button()]]
        return body(text,rows,self.username,append_app=False)
    def _pinterest_event(self,s,user,d,event):
        if event.name=='attachment':return d,self._render_pinterest(d,'Файл не загружен и не использован; локальные превью можно выбрать в приложении.')
        if event.name in ('text','/prompt'):
            phase=d['phase'];value=event.value.strip()
            if phase in ('height','weight'):
                low,high=(120,230) if phase=='height' else (30,250)
                if re.fullmatch(r'[0-9]{2,3}',value) and low<=int(value)<=high:
                    d=self._rotate(d,**{phase:int(value),'phase':'weight' if phase=='height' else 'review'})
                    return d,self._render_pinterest(d)
                return d,self._render_pinterest(d,f'Введите целое число от {low} до {high}.')
            return d,self._render_pinterest(d,'Продолжите кнопкой.')
        parts=event.value.split(':')
        if len(parts)!=3 or parts[1]!=d.get('nonce'):return d,self._render_pinterest(d,'Кнопка устарела.')
        action=parts[2];phase=d['phase']
        if action=='cancel':return {},self._home(s,user,notice='Черновик отменён.')
        if action=='pin_next' and phase in ('scene','identity','extra'):
            d=self._rotate(d,phase={'scene':'identity','identity':'extra','extra':'height'}[phase])
            return d,self._render_pinterest(d)
        if action in ('pin_add','pin_clear') and phase=='extra':return d,self._render_pinterest(d,'Дополнительные фото не загружены.')
        if action=='pin_edit' and phase=='review':
            d=self._rotate(d,phase='height');return d,self._render_pinterest(d)
        return d,self._render_pinterest(d,'Запуск в тестовом режиме закрыт.')
    def _active(self,s,kind):
        if not self.generation.enabled:return []
        result=[]
        for row in s.scalars(select(CatalogModel).where(CatalogModel.kind==kind,CatalogModel.enabled.is_(True)).order_by(CatalogModel.key)):
            if not self.store.model_allowed(row):continue
            try:spec=VerifiedModel.model_validate(row.contract.get('generation'))
            except ValidationError:continue
            if self.generation.route_scope is not None and (row.key,row.kind,spec.provider_route_version) not in self.generation.route_scope:continue
            if (self.media_enabled and spec.modes or 'text' in spec.modes) and (1 in spec.counts or kind=='image' and spec.fixed_bundle_outputs is not None):result.append((row,spec))
        return result
    def _selectable(self,s,kind):
        if self.model_preview_enabled:return [(r,sp) for r,sp in self.previews if r.kind==kind]
        if s is None:
            with self.store.transaction() as session:return [(r,sp) for r,sp in self._active(session,kind)]
        return self._active(s,kind)
    def _label(self,row):
        if self.model_preview_enabled:
            duplicates=sum(r.kind==row.kind and r.label==row.label for r,_ in self.previews)
            if duplicates>1:
                spec=next(sp for r,sp in self.previews if r.key==row.key)
                return row.label+' · '+('по фото' if 'image' in spec.modes and 'text' not in spec.modes else 'по описанию')
            return row.label
        return row.contract.get('display_name',row.key)
    @staticmethod
    def _state(step,**fields):
        return {'step':step,'nonce':secrets.token_hex(8),**fields}
    def _rotate(self,d,**changes):
        return {**d,**changes,'nonce':secrets.token_hex(8)}
    def _control(self,d,action,label):
        return button(label,f"apix:{d['nonce']}:{action}")
    def _cancel_row(self,d):
        return [self._control(d,'cancel','← К задаче фото' if d.get('return_photo') else 'Отменить черновик')]
    def _back_row(self,d):
        return [self._control(d,'back','← Назад')]
    def _options(self,d,field):
        mode=d.get('input_mode');choices=d['options'].get(field,[])
        if mode=='edit' and field in ('duration','aspect_ratio'):return []
        if field=='aspect_ratio' and d.get('aspect_ratio_modes') and mode not in d['aspect_ratio_modes']:return []
        if field=='quality' and d.get('quality_by_mode'):return d['quality_by_mode'].get(mode,[])
        return choices
    def _next(self,d):
        if d.get('aspect_ratio_modes') or d.get('quality_by_mode'):
            d['params']={k:v for k,v in d['params'].items() if v in self._options(d,k)}
            for k in FIELDS:
                choices=self._options(d,k)
                if len(choices)==1:d['params'][k]=choices[0]
        for field in FIELDS:
            choices=self._options(d,field)
            if choices and field not in d['params']:return self._rotate(d,step='option',field=field)
        return self._rotate(d,step='prompt')
    def _media_controls(self,d):
        if d.get('input_mode','text')=='text':return []
        rows=[[self._control(d,'media_status','Проверить файлы')]]
        if d.get('step')=='prompt':rows.append([self._control(d,'media_retry','Повторить загрузку')])
        rows.append([self._control(d,'media_clear','Сбросить референсы')])
        if 'audio' in d.get('reference_kinds',[]) and d.get('input_mode') in ('reference','audio'):
            rows.append([self._control(d,'media_clear_audio','Обнулить аудиореференсы')])
        return rows
    def _render(self,d,credits,notice=''):
        if not d:return menu(self.username,credits,notice,native_sections=self.native_sections)
        prefix=(notice+'\n') if notice else ''
        step=d['step']
        if d.get('photo_editor') and (step not in ('confirm','prompt') or d.get('preview')):
            from .photo_editor import render
            return render(self,None,d,credits,notice)
        if d.get('video_editor') and (step not in ('confirm','prompt') or d.get('preview')):
            from .video_editor import render
            return render(self,None,d,credits,notice)
        if step=='own_animate':
            from .native_animate import render
            return render(self,d,notice)
        if step in ('library_search','library_submit'):
            from .native_library import render
            return render(self,d,notice)
        if step=='native_admin':return self.native_manager.render(self,d,notice)
        if step=='repeat':return self.native_repeat.render(self,d,credits,notice)
        if step=='pinterest':return self._render_pinterest(d,notice)
        if step=='cashout':return self._cash_view(d,credits,notice)
        if step=='payment':return body(prefix+'Пополнение: откройте актуальный счёт командой /balance.',[[self._control(d,'pay_exit','Назад')]],self.username,append_app=False)
        if d.get('preview'):prefix+='🧪 Тестовый режим: выбор и настройки доступны, запуск и списания закрыты.\n\n'
        if step=='model':
            rows=[[self._control(d,'model:'+str(i),item['label'])] for i,item in enumerate(d['models'])]
            pages=[]
            if d.get('page',0)>0:pages.append(self._control(d,'page:'+str(d['page']-1),'Назад'))
            if d.get('more'):pages.append(self._control(d,'page:'+str(d['page']+1),'Далее'))
            return body(prefix+'Выберите модель. Будут показаны подтверждённые режимы.',rows+([pages] if pages else [])+[self._back_row(d),self._cancel_row(d)],self.username)
        if step=='mode':
            return body(prefix+f"{d['label']} · выберите режим",[[self._control(d,'mode:'+m,MODES[m])] for m in d['modes']]+[self._back_row(d),self._cancel_row(d)],self.username)
        if step=='option':
            field=d['field'];choices=self._options(d,field)
            buttons=[self._control(d,'option:'+str(i),('Со звуком' if x else 'Без звука') if field=='generate_audio' else f'{x} с' if field=='duration' else str(x)) for i,x in enumerate(choices)]
            rows=[buttons[i:i+4] for i in range(0,len(buttons),4)]
            return body(prefix+f"{d['label']} · {FIELDS[field]}"+(" (для нескольких фото; одно сохраняет свой формат)" if field=="aspect_ratio" and d.get("aspect_ratio_min_refs") else ""),rows+[self._back_row(d),self._cancel_row(d)],self.username)
        if step=='prompt':
            count=len(d.get('prompt',''))
            media_rows=[]
            info=''
            if d.get('input_mode','text')!='text':
                if d.get('preview'):
                    info="\nРеференсы: "+", ".join(MODES.get(k,k)+f" (до {v})" for k,v in (d.get('reference_limits') or {k:d['max_refs'] for k in d.get('reference_kinds',[])}).items())+". Загрузка файлов в этом тесте отключена."
                else:
                    info="\nПришлите референсы в этот чат. "+d.get('media_summary','Пока нет референсов.')
                    media_rows=self._media_controls(d)
            return body(prefix+f"{d['label']}\nОтправьте описание. Можно несколькими сообщениями.\nПромпт: {count}/{d['max_prompt']} символов."+info,
                [[self._control(d,'quote','Проверить настройки' if d.get('preview') else 'Проверить цену')],[self._control(d,'clear','Очистить промпт')]]+media_rows+[self._back_row(d),self._cancel_row(d)],self.username)
        if step=='confirm' and d.get('preview'):
            summary='\n'.join(f"{FIELDS[k]}: {v}" for k,v in d['params'].items())
            return body(prefix+f"{d['label']}\nРежим: {MODES[d['input_mode']]}\n{summary}\nПромпт: {len(d['prompt'])} символов\nНастройки сохранены. Задача не создана.",
                [[self._control(d,'edit','Изменить промпт')],[self._control(d,'change_model','Выбрать другую модель')],self._back_row(d),self._cancel_row(d)],self.username)
        if step=='confirm':
            q=d['quote']
            billable=f"\n{'Максимальный резерв (остаток вернётся)' if q.get('input',{}).get('mode')=='edit' else 'К оплате'}: {q['billable_us']/1000000:g} сек." if q.get('billable_us') is not None else ''
            summary=', '.join(f"{FIELDS[k]}: {v}" for k,v in d['params'].items() if not (k=='aspect_ratio' and d.get('aspect_ratio_min_refs') and q.get('input',{}).get('aspect_ratio') is None))
            if d.get('aspect_ratio_min_refs') and q.get('input',{}).get('aspect_ratio') is None:summary+=', формат: по исходному фото'
            rows=[[self._control(d,'confirm','Зарезервировать и запустить' if q.get('input',{}).get('mode')=='edit' else 'Запустить')]] if q['can_run'] else [[button('Пополнить баланс','apix:menu:balance')]]
            media_info='\n'+d.get('media_summary','Пока нет референсов.') if d.get('input_mode','text')!='text' else ''
            return body(prefix+f"{d['label']}\n{summary}\nПромпт: {len(d['prompt'])} символов{media_info}\nСтоимость: {money(q['minor'])}{billable}\nБаланс: {balance(credits)}\nПроверьте параметры. Без подтверждения задача не уйдёт.",
                rows+[[self._control(d,'edit','Изменить промпт')],[self._control(d,'quote','Обновить цену')]]+self._media_controls(d)+[self._back_row(d),self._cancel_row(d)],self.username)
        return menu(self.username,credits,'Черновик недоступен. Используйте /cancel.',native_sections=self.native_sections)
    def _catalog(self,s,kind=None):
        from .catalog import Catalog
        cards=Catalog(self.store).summary_in(s)
        sections=(kind,) if kind in ('image','video') else ('image','video')
        lines=['Каталог APIX MAX','Тестовый режим: выберите модель и параметры. Запуск закрыт.' if self.model_preview_enabled else 'Выберите раздел для запуска доступной модели. Отключённые модели не создают задачи.']
        rows=[]
        for section in sections:
            label='Фото' if section=='image' else 'Видео'
            names=cards[section]
            active={row.contract.get('display_name',row.key) for row,_ in self._active(s,section)}
            selectable={row.label for row,_ in self._selectable(s,section)} if self.model_preview_enabled else active
            lines.append(f'\n{label} · {len(names)}')
            for name in names:
                lines.append(('✓ ' if name in selectable else '○ ')+name)
            if not names:lines.append('Моделей пока нет.')
            if selectable:rows.append([button('Выбрать: '+label,'apix:menu:'+section)])
        lines.append('\n✓ Можно настроить · ○ Нет настроек' if self.model_preview_enabled else '\n✓ Доступно · ○ Пока недоступно')
        rows.append([button('Меню / черновик','apix:menu:home')])
        return body('\n'.join(lines),rows,self.username)

    def _start(self,s,kind,d,credits,page=0,analysis_mode=None):
        if d:return d,self._render(d,credits,'У вас уже есть черновик. Завершите или отмените его.')
        if kind=='image' and (self.model_preview_enabled or self.native_paid_enabled):
            from .photo_editor import start
            return start(self,s,credits)
        if kind=='video' and (self.model_preview_enabled or self.native_paid_enabled):
            from .video_editor import start
            return start(self,s,credits)
        active=self._selectable(s,kind)
        if analysis_mode:active=[(row,spec) for row,spec in active if analysis_mode in spec.modes]
        if not active:return {},self._catalog(s,kind) if kind in ('image','video') else self._unavailable('Модели этого раздела пока недоступны.')
        # Bounded page of verified text models; no truncated option values.
        rows=[{'key':row.key,'label':self._label(row)} for row,_ in active[page*24:(page+1)*24]]
        if not rows:return {},menu(self.username,credits,'Страница больше недоступна.',native_sections=self.native_sections)
        d=self._state('model',kind=kind,models=rows,page=page,more=len(active)>(page+1)*24,analysis_mode=analysis_mode,preview=self.model_preview_enabled)
        return d,self._render(d,credits)
    def _choose_model(self,s,d,index,credits):
        if d.get('step')!='model' or not 0<=index<len(d['models']):return d,self._render(d,credits,'Выберите доступную модель.')
        selected=d['models'][index]
        if bool(d.get('preview'))!=self.model_preview_enabled:return {},menu(self.username,credits,'Режим изменился. Выберите модель заново.',native_sections=self.native_sections)
        match=next(((r,sp) for r,sp in self._selectable(s,d['kind']) if r.key==selected['key'] and (not d.get('analysis_mode') or d['analysis_mode'] in sp.modes)),None)
        if match is None:return d,self._render(d,credits,'Модель перестала быть доступна.')
        row,spec=match
        options={k:getattr(spec,k) if k!='count' else spec.counts for k in FIELDS if k!='generate_audio'}
        if spec.generate_audio_option:options['generate_audio']=[True,False]
        # Only known bounded controls. If a candidate introduces larger lists,
        # fail closed instead of silently omitting options.
        if any(len(v)>60 for v in options.values()):return d,self._render(d,credits,'Параметры модели пока недоступны в боте.')
        params={k:v[0] for k,v in options.items() if len(v)==1}
        modes=['text'] if not (self.media_enabled or self.model_preview_enabled) else (['text'] if 'text' in spec.modes else [])+(['reference'] if spec.reference_limits and any(m!='text' for m in spec.modes) else [m for m in spec.modes if m!='text'])
        if not modes:return d,self._render(d,credits,'Нет доступных режимов.')
        base={'preview':self.model_preview_enabled,'analysis_mode':d.get('analysis_mode'),'kind':d['kind'],'model':row.key,'label':selected['label'],'max_prompt':spec.max_prompt,
            'options':options,'params':params,'prompt':('Составь подробный промпт по видимым материалам на русском.' if d['kind']=='analysis' else ''),'audio_control':spec.generate_audio_option,'draft_id':str(uuid4()),
            'modes':modes,'aspect_ratio_modes':spec.aspect_ratio_modes,'quality_by_mode':spec.quality_by_mode,'aspect_ratio_min_refs':spec.aspect_ratio_min_refs,'reference_kinds':spec.reference_kinds,'reference_limits':spec.reference_limits,'max_refs':spec.max_refs}
        if d.get('return_photo'):base['return_photo']=d['return_photo']
        d=self._next(self._state('option',input_mode=modes[0],**base)) if len(modes)==1 else self._state('mode',**base)
        return d,self._render(d,credits)
    def _refs(self,s,user,d):
        if not d.get('draft_id'):return []
        return s.scalars(select(BotMediaImport).where(BotMediaImport.user_id==user.id,BotMediaImport.draft_id==d['draft_id'],BotMediaImport.status!='cancelled').order_by(BotMediaImport.ordinal)).all()
    def _summary(self,s,user,d):
        rows=self._refs(s,user,d);counts={};labels=[]
        for r in rows:
            counts[r.kind]=counts.get(r.kind,0)+1
            label={'image':'Image','video':'Video','audio':'Audio'}[r.kind]
            display=('Начальный кадр' if counts[r.kind]==1 else 'Конечный кадр') if d.get('model')=='kling-3.0/video' and r.kind=='image' else f'@{label} {counts[r.kind]}'
            labels.append(f'{display}: '+{'done':'готов','pending':'ожидает','fetching':'загружается','failed':'ошибка'}.get(r.status,'проверка')+(' (версия MAX)' if r.source.get('variant')=='max_mp4' else ''))
        return {**d,'media_summary':' · '.join(labels) if labels else 'Пока нет референсов.'}
    def _queue_media(self,s,user,event,d):
        if not self.media_enabled or d.get('step') not in ('prompt','confirm') or d.get('input_mode','text')=='text':
            return d,self._render(d,user.credits_minor,'В этом режиме медиа не используются. Файл не добавлен.')
        try:
            if not event.attachments:raise ValueError('Вложение не подтверждено')
            sources=[attachment_source(item) for item in event.attachments]
            rows=self._refs(s,user,d);allowed=d['reference_kinds'] if d['input_mode']=='reference' else [d['input_mode']]
            if len(rows)+len(sources)>d['max_refs']:raise ValueError('Превышен общий лимит референсов')
            for kind in set(x['kind'] for x in sources):
                if kind not in allowed or sum(r.kind==kind for r in rows)+sum(x['kind']==kind for x in sources)>d['reference_limits'].get(kind,d['max_refs']):
                    raise ValueError('Неподдерживаемый тип или лимит референсов')
            combined='\n'.join(filter(None,[d.get('prompt',''),event.value.strip()]))
            if len(combined)>d['max_prompt']:raise ValueError('Лимит промпта превышен')
        except ValueError as exc:return d,self._render(d,user.credits_minor,str(exc)+'. Черновик сохранён.')
        ordinal=s.scalar(select(func.max(BotMediaImport.ordinal)).where(BotMediaImport.user_id==user.id,BotMediaImport.draft_id==d['draft_id'])) or 0
        for index,source in enumerate(sources,1):
            s.add(BotMediaImport(user_id=user.id,draft_id=d['draft_id'],ordinal=ordinal+index,kind=source['kind'],source=source,status='pending',attempts=0,created_at=datetime.now(timezone.utc)))
        s.flush()
        d=self._summary(s,user,self._rotate(d,step='prompt',prompt=combined,quote=None))
        return d,self._render(d,user.credits_minor,'Файлы приняты в очередь. Генерация ещё не запущена.')
    def _input(self,s,user,d):
        args={k:v for k,v in d['params'].items() if k in FIELDS}
        mode=d.get('input_mode','text');refs=[]
        if mode!='text':
            if not self.media_enabled:raise GenerationDisabled('Медиарежим пока выключен. Черновик сохранён.')
            rows=self._refs(s,user,d)
            if not rows or any(r.status!='done' or not r.media_id for r in rows):raise GenerationError('Дождитесь загрузки всех референсов или сбросьте их.')
            # Group typed slots in the exact displayed Image/Video/Audio order.
            kind_order={'image':0,'video':1,'audio':2}
            rows=sorted(rows,key=lambda r:(kind_order[r.kind],r.ordinal))
            refs=[r.media_id for r in rows]
            if mode=='reference':mode='video' if any(r.kind=='video' for r in rows) else 'image' if any(r.kind=='image' for r in rows) else 'audio'
        if d.get('aspect_ratio_min_refs',0)>len(refs):args.pop('aspect_ratio',None)
        conversation=None
        if d['kind']=='assistant':
            context=[];remaining=20000-len(d['prompt'])
            jobs=s.scalars(select(GenerationJob).where(GenerationJob.user_id==user.id,GenerationJob.kind=='assistant',
                GenerationJob.model_key==d['model'],GenerationJob.status=='done').order_by(GenerationJob.id.desc()).limit(5)).all()
            for job in jobs:
                question=job.payload.get('prompt');answer=(job.result or {}).get('text')
                if not isinstance(question,str) or not isinstance(answer,str) or not question or not answer:continue
                question=question[:4000];answer=answer[:4000]
                if len(question)+len(answer)>remaining:break
                remaining-=len(question)+len(answer)
                context[0:0]=[{'role':'user','content':question},{'role':'assistant','content':answer}]
            conversation=context
        prompt=d['prompt']
        if d.get('result_style'):
            from .native_result_actions import STYLE,style_prompt
            if d['kind']!='image' or mode!='image' or not refs or d['result_style'] not in STYLE or not prompt.strip():raise GenerationError('Выберите фото и описание изменения.')
            prompt=style_prompt(d['result_style'],prompt)
        return GenerationInput(model=d['model'],prompt=prompt,mode=mode,reference_ids=refs,conversation=conversation,**args)
    def _quote(self,s,user,d):
        if d.get('step') not in ('prompt','confirm'):return d,self._render(d,user.credits_minor,'Сначала выберите параметры.')
        if not d.get('prompt','').strip():return d,self._render(d,user.credits_minor,'Введите описание.')
        if d.get('preview'):
            if not self.model_preview_enabled:return {},self._home(s,user,notice='Тестовый режим закрыт.')
            d=self._rotate(d,step='confirm',quote=None)
            return d,self._render(d,user.credits_minor)
        try:
            inp=self._input(s,user,d)
            q=self.generation._quote_in(s,user.id,d['kind'],inp)
        except (GenerationError,ValidationError) as exc:
            if self.native_paid_enabled and (d.get('photo_editor') or d.get('video_editor')):d=self._rotate(d,step='photo_edit' if d.get('photo_editor') else 'video_edit',quote=None)
            return d,self._render(d,user.credits_minor,str(exc)[:180])
        d=self._rotate(d,step='confirm',quote={'revision':q.revision,'minor':q.cost_minor,'can_run':q.balance_minor>=q.cost_minor,
            'request_key':'max-bot:'+str(uuid4()),'issued':int(datetime.now(timezone.utc).timestamp()),'input':inp.model_dump(mode='json'),'billable_us':q.billable_duration_us})
        if d.get('input_mode','text')!='text':d=self._summary(s,user,d)
        return d,self._render(d,q.balance_minor)
    def _confirm(self,s,user,d):
        if d.get('preview') or self.model_preview_enabled:return d,self._render(d,user.credits_minor,'Запуск в тестовом режиме закрыт. Списаний нет.')
        if d.get('step')!='confirm' or not d.get('quote',{}).get('can_run'):
            return d,self._render(d,user.credits_minor,'Сначала подтвердите действующую стоимость.')
        q=d['quote']
        if int(datetime.now(timezone.utc).timestamp())-q['issued']>600:
            return self._quote(s,user,d)
        try:
            inp=self._input(s,user,d)
            if q.get('input') is not None and inp.model_dump(mode='json')!=q['input']:return self._quote(s,user,d)
            params=SubmitInput(**inp.model_dump(),request_key=q['request_key'],quote_revision=q['revision'],quoted_minor=q['minor'])
            # Reserve, job, event receipt and new draft state commit together.
            # A failed balance check rolls back the admission savepoint.
            with s.begin_nested():
                job=self.generation.submit_in(s,user.id,d['kind'],params)
                if self.delivery_enabled:request_result(self.store,s,user.id,job['id'])
        except (QuoteChanged,InsufficientCredits):return self._quote(s,user,d)
        except (GenerationError,WalletConflict,ValidationError) as exc:
            return d,self._render(d,user.credits_minor,str(exc)[:180])
        s.refresh(user)
        notice=' Результат будет отправлен в этот диалог.' if self.delivery_enabled else ''
        next_d=self._rotate(d['return_photo']) if d.get('return_photo') else {}
        return next_d,body(f"Задача #{job['id']} принята.\nСтатус можно проверить кнопкой ниже.{notice}",
            [[button('Проверить статус','apix:status:'+str(job['id']))],[button('← Назад','apix:menu:create'),button('Меню','apix:menu:home')]],self.username)
    def _works(self,s,user,direction=None,cursor=None):
        # Seek by immutable owned job id: no offset drift when new work arrives.
        owned=select(GenerationJob).where(GenerationJob.user_id==user.id)
        query=owned
        if direction=='older':query=query.where(GenerationJob.id<cursor)
        elif direction=='newer':query=query.where(GenerationJob.id>cursor)
        jobs=s.execute(query.with_only_columns(GenerationJob.id,GenerationJob.kind).order_by(GenerationJob.id.asc() if direction=='newer' else GenerationJob.id.desc()).limit(12)).all()
        if direction=='newer':jobs.reverse()
        if not jobs and cursor is not None:return self._works(s,user)
        rows=[[button(f'#{j.id} · {j.kind}','apix:status:'+str(j.id))] for j in jobs]
        nav=[]
        if jobs:
            if s.scalar(owned.where(GenerationJob.id>jobs[0].id).with_only_columns(GenerationJob.id).limit(1)) is not None:
                nav.append(button('← Предыдущие',f'apix:works:newer:{jobs[0].id}'))
            if s.scalar(owned.where(GenerationJob.id<jobs[-1].id).with_only_columns(GenerationJob.id).limit(1)) is not None:
                nav.append(button('Следующие →',f'apix:works:older:{jobs[-1].id}'))
        if nav:rows.append(nav)
        return body('Мои работы' if jobs else 'У вас пока нет работ.',rows+[[button('Меню','apix:menu:home')]],self.username)

    def _library_use(self,s,user,d,ident):
        from .library import LibraryError
        unavailable='Промпт или модель недоступен. Откройте актуальную библиотеку.'
        if d:return d,self._render(d,user.credits_minor,'У вас уже есть черновик. Завершите или отмените его.')
        if not self.content or not self.content.library.enabled:return d,self._unavailable(unavailable)
        library=self.content.library
        try:
            # One savepoint: a rejected composer cannot increment the public counter.
            with s.begin_nested():
                item=library.react_in(s,user.id,ident,'use')
                model=library._model(s,item['model'])
                kind=model.kind;prompt=item['prompt_text']
                if kind not in ('image','video'):raise LibraryError(unavailable)
                match=next(((r,sp) for r,sp in self._selectable(s,kind) if r.key==model.key),None)
                if match is None or len(prompt)>match[1].max_prompt:raise LibraryError(unavailable)
                credits=user.credits_minor
                if kind=='image' and (self.model_preview_enabled or self.native_paid_enabled):
                    from .photo_editor import _configure,render
                    seed=self._state('photo_models',kind=kind,photo_editor=True,prompt=prompt,planned_refs=0,params={})
                    prepared,_=_configure(self,s,seed,model.key)
                elif kind=='video' and (self.model_preview_enabled or self.native_paid_enabled):
                    from .video_editor import configure,render
                    seed=self._state('video_models',kind=kind,video_editor=True,prompt=prompt,planned_video_refs={},params={})
                    prepared,_=configure(self,s,seed,model.key)
                else:
                    seed=self._state('model',kind=kind,models=[{'key':model.key,'label':self._label(match[0])}],preview=self.model_preview_enabled)
                    prepared,_=self._choose_model(s,seed,0,credits)
                    prepared={**prepared,'prompt':prompt}
                    render=None
                if prepared.get('model')!=model.key or prepared.get('prompt')!=prompt:raise LibraryError(unavailable)
                notice='Промпт из библиотеки добавлен. Референсы при необходимости загрузите самостоятельно.'
                response=render(self,s,prepared,credits,notice) if render else self._render(prepared,credits,notice)
                return prepared,response
        except LibraryError:
            return d,self._unavailable(unavailable)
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
        rows=[[button('Обновить','apix:status:'+raw)],[button('Мои работы','apix:menu:works')]]
        if self.content and row.status=='done':rows[0:0]=self.content.owned_actions(s,user,row)
        if self.native_paid_enabled:
            from .native_own_recipe import eligible
            if eligible(row):rows.insert(0,[button('Восстановить в чате','apix:ownrecipe:'+str(row.id))])
            from .native_animate import eligible as animate_eligible
            if animate_eligible(row):rows.insert(0,[button('Оживить фото','apix:ownanimate:'+str(row.id))])
        if self.delivery_enabled:
            state=result_status(s,user.id,row.id)
            if state:
                label={'waiting':'ожидает результат','materialized':'подготовка','queued':'в очереди','sent':'отправлен','checking':'исход отправки не подтверждён; повтор заблокирован','rejected':'не удалось; доступен в студии','blocked':'подготовка недоступна; оригинал в студии'}.get(state,'проверяется')
                content+='\nДоставка в MAX: '+label
                if state=='blocked':rows.insert(0,[button('Повторить подготовку','apix:deliver:'+raw)])
            elif row.status=='done':rows.insert(0,[button('Получить в MAX','apix:deliver:'+raw)])
        payload=body(content,rows,self.username)
        if self.content and self.content.previews_enabled and not self.delivery_enabled and row.status=='done' and row.kind in ('image','video'):
            from .card_preview import attach_marker
            return attach_marker(self.store,s,user.id,payload,'own',row.id)
        return payload
    def _pay_amount(self,q):
        return f"{balance(q['credits_minor'])} · {q['price_rub_minor']//100}.{q['price_rub_minor']%100:02d} ₽"

    def _pay_begin(self,s,user,d,notice=''):
        resume=d.get('resume',{}) if d.get('step')=='payment' else d
        active=self.payments.active_in(s,user.id) if self.payments else None
        plans=self.payments.plans_in(s) if self.payments else []
        if active:
            request_notices(self.store,s,user,active)
            state=self._state('payment',resume=resume,pay_step='invoice',invoice_id=active['id'])
            return state,self._pay_view(state,user,active,notice)
        if not plans:return resume,self._unavailable('💳 Пополнение пока недоступно.\nБаланс: '+balance(user.credits_minor))
        state=self._state('payment',resume=resume,pay_step='plans',plans=plans[:20])
        return state,self._pay_view(state,user,None,notice)

    def _pay_view(self,d,user,invoice=None,notice=''):
        prefix=notice+'\n' if notice else ''
        rows=[];step=d.get('pay_step')
        if invoice:
            labels={'pending_create':'Счёт в очереди','creating':'Создаём счёт','awaiting_payment':'Ожидает оплаты',
                'unknown_create':'Создание проверяется. Не оплачивайте повторно.','unknown_payment':'Оплата проверяется. Не оплачивайте повторно.',
                'paid':'Оплата подтверждена','refunded':'Платёж полностью возвращён','failed':'Оплата не прошла','cancelled':'Счёт отменён','expired':'Неотправленный счёт просрочен'}
            text=labels.get(invoice['status'],'Статус проверяется')+'\n'+self._pay_amount(invoice)
            if invoice.get('refunded_minor'):
                text+=f'\nВозвращено: {invoice["refunded_minor"]//100}.{invoice["refunded_minor"]%100:02d} ₽'
            if invoice.get('refund_review'):text+='\nВозврат требует сверки.'
            if invoice['checkout_url']:
                # The send worker revalidates the invoice before sending this link.
                return checkout_payload(invoice,prefix+text,direct=True)
            if invoice['active']:
                return {'text':prefix+text+('\nЕсли ссылка появится, отправим её сюда. Не создавайте другой счёт.' if invoice['status'].startswith('unknown') else '\nСсылку отправим сюда, как только она будет готова. Не создавайте другой счёт.')}
            rows.append([self._control(d,'pay_new','Выбрать пакет')])
        elif step=='plans':
            text='Выберите пакет, чтобы перейти к оплате.'
            rows=[[self._control(d,'pay_plan:'+str(i),self._pay_amount(q)+(f' · Способ {1 if q.get("provider")=="lava" else 2}' if len({x.get('provider') for x in d['plans']})>1 else ''))]
                for i,q in enumerate(d['plans']) if q.get('provider') in ('lava','tbank') and re.fullmatch(r'[A-Za-z0-9_-]{1,64}',q['plan_key'])]
            if not rows:text='Пополнение пока недоступно.'
        elif step=='email':
            text=self._pay_amount(d['quote'])+'\nПришлите email для чека. Он не будет повторён в сообщении.'
        elif step=='confirm':
            text=self._pay_amount(d['quote'])+'\nEmail принят. Подтвердите сумму и создайте счёт. Когда он будет готов, здесь появится кнопка «Оплатить», ведущая на защищённую форму.'
            rows=[[self._control(d,'pay_submit','Создать счёт')],[self._control(d,'pay_edit','Изменить email')]]
        else:text='Проверьте актуальный счёт.'
        # A ready checkout should have exactly one payment action. Back remains
        # on plan/email selection, and /start still closes the native draft.
        if invoice and invoice['active']:
            return body(prefix+text,rows,self.username,append_app=False)
        return body(prefix+'Баланс: '+balance(user.credits_minor)+'\n'+text,rows+[[self._control(d,'pay_exit','Назад')]],self.username,append_app=False)

    def _pay_handle(self,s,user,event,d):
        name=event.name;value=event.value
        if name in ('/cancel','/menu','/start','/resume'):
            resume=d.get('resume',{})
            return resume,self._render(resume,user.credits_minor,'Черновик оплаты закрыт. Уже созданный счёт остаётся действующим.')
        if name in ('/balance','/topup') or (name=='callback' and value=='apix:menu:balance'):
            return self._pay_begin(s,user,d)
        if name=='text' and d.get('pay_step')=='email':
            try:
                email=email_address(value)
                if d['quote']['provider']=='tbank' and len(email)>64:raise PaymentError('Email too long')
            except PaymentError:return d,self._pay_view(d,user,None,'Укажите корректный email для чека.')
            d=self._rotate(d,pay_step='confirm',email=email,email_until=int(now().timestamp())+600)
            return d,self._pay_view(d,user)
        if name!='callback':
            return d,self._render(d,user.credits_minor,'Завершите пополнение или нажмите Назад.')
        parts=value.split(':')
        if len(parts)<3 or parts[1]!=d.get('nonce'):return d,self._render(d,user.credits_minor,'Кнопка устарела.')
        action=parts[2]
        if action=='pay_exit':
            resume=d.get('resume',{})
            return resume,self._render(resume,user.credits_minor,'Пополнение закрыто. Созданные счета сохраняются.')
        if action=='pay_new':return self._pay_begin(s,user,d)
        if action=='pay_plan' and d.get('pay_step')=='plans' and len(parts)==4 and parts[3].isdigit() and 0<=int(parts[3])<len(d['plans']):
            selected=d['plans'][int(parts[3])]
            try:fresh=self.payments.quote_in(s,PaymentQuote(plan_key=selected['plan_key'],provider=selected['provider']))
            except PaymentError:return self._pay_begin(s,user,d,'Пакет больше недоступен.')
            d=self._rotate(d,pay_step='email',quote=fresh,request_key=str(uuid4()),plans=[])
            return d,self._pay_view(d,user,None,'Условия обновлены.' if fresh['quote']!=selected['quote'] else '')
        if action=='pay_edit' and d.get('pay_step')=='confirm':
            d=self._rotate(d,pay_step='email',email=None,email_until=0)
            return d,self._pay_view(d,user)
        if action=='pay_submit' and d.get('pay_step')=='confirm':
            if not d.get('email') or d.get('email_until',0)<int(now().timestamp()):
                d=self._rotate(d,pay_step='email',email=None,email_until=0)
                return d,self._pay_view(d,user,None,'Срок подтверждения истёк.')
            quote=d['quote']
            try:
                # The event claim, invoice insertion and reply commit atomically.
                with s.begin_nested():
                    invoice=self.payments.submit_in(s,user.id,PaymentSubmit(plan_key=quote['plan_key'],provider=quote['provider'],
                        email=d['email'],request_key=d['request_key'],quote=quote['quote'],credits_minor=quote['credits_minor'],price_rub_minor=quote['price_rub_minor']))
                    request_notices(self.store,s,user,invoice)
            except (PaymentError,ValueError):
                return self._pay_begin(s,user,d,'Счёт не создан по этим условиям. Проверьте актуальный пакет или текущий счёт.')
            state=self._state('payment',resume=d.get('resume',{}),pay_step='invoice',invoice_id=invoice['id'])
            return state,self._pay_view(state,user,invoice)
        # Old payment buttons may still exist in a client's chat history.
        # Neither the removed cancel nor the removed check performs a mutation.
        if action in ('pay_check','pay_cancel') and d.get('pay_step')=='invoice':
            return self._pay_begin(s,user,d)
        return d,self._render(d,user.credits_minor,'Кнопка устарела.')

    def _referral_view(self,s,user):
        if not self.referrals or not self.referrals.enabled:return body("Партнёрская программа пока недоступна.",[],self.username)
        data=self.referrals.stats_in(s,user.id)
        text="Партнёрская программа MAX\n"+"\n".join(f"L{i}: {data['counts'][f'l{i}']}" for i in (1,2,3))
        if data['bot_link']:text+="\nСсылка бота: "+data['bot_link']
        if data['miniapp_link']:text+="\nСсылка студии: "+data['miniapp_link']
        if data['commissions_enabled']:
            rates=data['policy'];text+=f"\nКомиссии: {rates['l1_bps']/100:g}% / {rates['l2_bps']/100:g}% / {rates['l3_bps']/100:g}%"
        else:text+="\nНачисления пока отключены."
        text+=f"\nРеферальный баланс: {data['balance_minor']//100}.{data['balance_minor']%100:02d} ₽"
        reward=data.get("feed_earned_minor",0)
        text+=f"\nНаграды за повторы: {reward//100}.{reward%100:02d} ₽"
        if data.get("antifraud_review_hold"):text+="\nПриглашения, обмен и вывод временно на проверке. Баланс и генерации сохранены."
        if data.get("refund_review_hold"):text+="\nОбмен и вывод временно недоступны: проверяется возврат партнёрского платежа."
        rows=[[button('Обновить','apix:menu:referrals')]]
        if self.cashouts and self.cashouts.enabled and not data.get('refund_review_hold') and not data.get('antifraud_review_hold'):rows.append([button('Обмен','apix:menu:referral_exchange'),button('Вывод','apix:menu:referral_withdraw')])
        rows.append([button('История операций','apix:menu:referral_history')]);rows.append([button('Назад','apix:menu:home')])
        return body(text,rows,self.username)

    def _cash_view(self,d,credits,notice=''):
        prefix=notice+'\n' if notice else ''
        labels={'exchange':'Обмен на кредиты','withdrawal':'Заявка на вывод'}
        text=labels[d['cash_kind']];rows=[]
        if d['cash_step']=='amount':text+='\nВведите сумму в рублях, например 100.00.'
        elif d['cash_step']=='method':
            text+='\nВыберите способ вывода. Перевод не выполняется.'
            rows=[[self._control(d,'cash_sbp','СБП'),self._control(d,'cash_bank','Банк')]]
        elif d['cash_step']=='tail':text+='\nВведите только последние четыре цифры. Полные реквизиты не присылайте.'
        elif d['cash_step']=='confirm':
            q=d['cash_quote'];text+=f"\n{q['amount_minor']//100}.{q['amount_minor']%100:02d} ₽"
            if d['cash_kind']=='exchange':text+=' → '+balance(q['credits_minor'])
            else:text+=' в резерв. Одобрение заявки не является переводом.'
            text+='\nБез подтверждения операция не выполняется.'
            rows=[[self._control(d,'cash_submit','Подтвердить операцию')]]
        return body(prefix+text,rows+[[self._control(d,'cash_exit','Назад')]],self.username)

    def _cash_start(self,s,user,d,kind):
        if not self.cashouts or not self.cashouts.enabled:return d,self._render(d,user.credits_minor,'Вывод и обмен пока закрыты.')
        resume=d.get('resume',{}) if d.get('step')=='cashout' else d
        state=self._state('cashout',cash_kind=kind,cash_step='amount',resume=resume)
        return state,self._cash_view(state,user.credits_minor)

    def _cash_result(self,s,user,row=None):
        rows=[];items=[row] if row else self.cashouts.history_in(s,user.id)[:10] if self.cashouts else []
        labels={'requested':'Ожидает рассмотрения','approved':'Одобрено к ручной проверке, не выплачено','exchanged':'Кредиты начислены','cancelled':'Отменено','rejected':'Отклонено'}
        text='Реферальные операции'
        for item in items:
            text+=f"\n{item['amount_minor']//100}.{item['amount_minor']%100:02d} ₽ · "+labels.get(item['status'],'Проверяется')
            if item['kind']=='exchange':text+=' · '+balance(item['credits_minor'])
            if item['status']=='requested':rows.append([button('Отменить заявку '+item['id'][:8],'apix:cashcancel:'+item['id'])])
        if not items:text+='\nОпераций пока нет.'
        return body(text,rows+[[button('Партнёрка','apix:menu:referrals')]],self.username)

    def _cash_handle(self,s,user,event,d):
        name=event.name;value=event.value
        if name in ('/cancel','/menu','/start','/resume'):
            resume=d.get('resume',{});return resume,self._render(resume,user.credits_minor)
        if name=='text' and d['cash_step']=='amount':
            import re
            match=re.fullmatch(r"(\d{1,10})(?:[.,](\d{1,2}))?",value.strip())
            if not match:return d,self._cash_view(d,user.credits_minor,'Введите сумму с точностью до двух знаков.')
            amount=int(match[1])*100+int((match[2] or '').ljust(2,'0') or '0')
            try:q=self.cashouts._quote_in(s,user.id,CashoutQuote(kind=d['cash_kind'],amount_minor=amount))
            except (ReferralError,ValueError):return d,self._cash_view(d,user.credits_minor,'Сумма или условия недоступны.')
            if not q['can_submit']:return d,self._cash_view(d,user.credits_minor,'Недостаточно доступных средств, ниже минимума или есть активная заявка.')
            d=self._rotate(d,cash_quote=q,cash_step='method' if d['cash_kind']=='withdrawal' else 'confirm',cash_key=str(uuid4()))
            return d,self._cash_view(d,user.credits_minor)
        if name=='text' and d['cash_step']=='tail':
            if not value.isascii() or not value.isdigit() or len(value)!=4:return d,self._cash_view(d,user.credits_minor,'Нужны только четыре цифры.')
            d=self._rotate(d,cash_step='confirm',cash_tail=value);return d,self._cash_view(d,user.credits_minor)
        if name!='callback':return d,self._cash_view(d,user.credits_minor,'Используйте актуальное меню.')
        parts=value.split(':')
        if len(parts)!=3 or parts[1]!=d.get('nonce'):return d,self._cash_view(d,user.credits_minor,'Кнопка устарела.')
        action=parts[2]
        if action=='cash_exit':
            resume=d.get('resume',{});return resume,self._render(resume,user.credits_minor)
        if action in ('cash_sbp','cash_bank') and d['cash_step']=='method':
            d=self._rotate(d,cash_method='sbp' if action=='cash_sbp' else 'bank',cash_step='tail')
            return d,self._cash_view(d,user.credits_minor)
        if action=='cash_submit' and d['cash_step']=='confirm':
            q=d['cash_quote']
            try:
                with s.begin_nested():
                    row=self.cashouts.submit_in(s,user.id,CashoutSubmit(kind=q['kind'],amount_minor=q['amount_minor'],request_key=d['cash_key'],
                        expected_revision=q['revision'],quoted_credits_minor=q['credits_minor'],destination_method=d.get('cash_method'),destination_tail=d.get('cash_tail')))
            except (ReferralError,ValueError):
                return self._cash_start(s,user,d,d['cash_kind'])
            return d.get('resume',{}),self._cash_result(s,user,row)
        return d,self._cash_view(d,user.credits_minor,'Кнопка устарела.')

    def _reset_drafts(self,s,user,d):
        # Only abandon active conversational slots, including suspended parent
        # flows. Preserve media objects and all durable admitted operations.
        stack=[d];seen=set()
        while stack:
            active=stack.pop()
            if not isinstance(active,dict):continue
            ident=active.get('draft_id')
            if isinstance(ident,str) and ident not in seen:
                self._cancel_media(s,user,active)
                seen.add(ident)
            stack.extend(active.get(key) for key in ('resume','return_photo'))
        share=getattr(self,'channel_share',None)
        if share and share.enabled:share.cancel_drafts_in(s,user.id)

    def _admin_action(self,s,user,event,context):
        # Admin confirmations used to be detached from the conversation. Bind
        # each preview to the actor's current BotFlowState and a fresh nonce.
        context=context if context is not None else {}
        parts=event.value.split(':') if event.name=='callback' else []
        if len(parts)>=4 and parts[:2]==['apix','admin'] and parts[3]=='confirm':
            pending=context.get('current') or {}
            if (pending.get('action')!='admin_confirm' or pending.get('payload')!=event.value
                    or pending.get('expires',0)<int(datetime.now(timezone.utc).timestamp())):
                return self._unavailable('Кнопка устарела. Данные изменились. Откройте актуальное меню.')
            event=replace(event,value=event.value.rsplit(':',1)[0])
            # Manual credit service already has an exact once intent receipt;
            # keep its informational repeat response until the next reset.
            if parts[2]=='credit':context['next']=pending
        reply=self.admin_panel.handle(s,user,event)
        for attachment in reply.get('attachments',[]):
            for row in attachment.get('payload',{}).get('buttons',[]):
                for item in row:
                    payload=item.get('payload','')
                    route=payload.split(':') if isinstance(payload,str) else []
                    if len(route)>=4 and route[:2]==['apix','admin'] and route[3]=='confirm':
                        token=payload+':'+secrets.token_hex(8)
                        if len(token)>256:return self._unavailable('Слишком длинная конфигурация для подтверждения.')
                        item['payload']=token
                        context['next']={'action':'admin_confirm','payload':token,'expires':int(datetime.now(timezone.utc).timestamp())+300}
        return reply

    def handle(self,s,user,event,d,content_context=None):
        if event.name=='/start':
            self._reset_drafts(s,user,d)
            if content_context is not None:
                content_context['current']=None;content_context['next']=None
            target=event.identity.start_param
            if self.content and target:
                card=self.content.start_link(s,user,target)
                if card is not None:return {},card
            return {},self._home(s,user)
        if event.name=='callback' and event.value.startswith('apix:result:'):
            from .native_result_actions import handle as result_handle
            return result_handle(self,s,user,event,d,content_context)
        manager=getattr(self,'native_manager',None)
        if manager and (d.get('step')=='native_admin' or event.name=='callback' and event.value.startswith('apix:manage:')):
            return manager.handle(self,s,user,event,d)
        repeat=getattr(self,'native_repeat',None)
        if repeat and event.name=='callback':
            parts=event.value.split(':')
            if len(parts)==4 and parts[:2]==['apix','repeat'] and parts[2] in ('feed','trend') and parts[3].isascii() and parts[3].isdigit() and len(parts[3])<=10:
                return repeat.start(self,s,user,d,parts[2],int(parts[3]))
        if repeat and d.get('step')=='repeat':return repeat.handle(self,s,user,d,event)
        if event.name=='callback' and event.value.startswith('apix:chshare:'):
            share=getattr(self,'channel_share',None)
            return d,share.callback(s,user,event) if share else self._unavailable('Действие недоступно.')
        if d.get('step') in ('library_search','library_submit') or event.name=='callback' and (
            event.value.startswith('apix:library:') or re.fullmatch(r'apix:[a-f0-9]{16}:lib_[a-z_]+(?::[0-9]+)?',event.value)):
            from .native_library import handle as library_handle
            return library_handle(self,s,user,event,d)
        if d.get('step')=='own_animate' or event.name=='callback' and re.fullmatch(r'apix:[a-f0-9]{16}:ownanim_[a-z_]+(?::[0-9]+)?',event.value):
            from .native_animate import handle as animate_handle
            return animate_handle(self,s,user,event,d)
        if event.name=='callback':
            target=re.fullmatch(r'apix:ownanimate:([1-9][0-9]{0,9})',event.value)
            if target and int(target[1])<2**31:
                from .native_animate import start as animate_start
                return animate_start(self,s,user,d,int(target[1]))
            target=re.fullmatch(r'apix:works:(older|newer):([1-9][0-9]{0,9})',event.value)
            if target and int(target[2])<2**31:return d,self._works(s,user,target[1],int(target[2]))
            target=re.fullmatch(r'apix:ownrecipe:([1-9][0-9]{0,9})',event.value)
            if target and int(target[1])<2**31:
                from .native_own_recipe import prepare
                return prepare(self,s,user,d,int(target[1]))
            target=re.fullmatch(r'apix:libraryuse:([1-9][0-9]{0,9})',event.value)
            if target and int(target[1])<2**31:return self._library_use(s,user,d,int(target[1]))
        if d.get('preview') and self.native_paid_enabled and (d.get('photo_editor') or d.get('video_editor')):
            from .preview_reference import refresh
            d=refresh(self,s,user,{**d,'preview':False})
            if d.get('model'):
                if d.get('photo_editor'):
                    from .photo_editor import _configure
                    d,_=_configure(self,s,d,d['model'],fast=d.get('fast',False))
                else:
                    from .video_editor import configure
                    d,_=configure(self,s,d,d['model'])
            else:d=self._rotate(d,preview=False)
        elif d.get('preview') and not self.model_preview_enabled:return {},self._home(s,user,notice='Тестовый режим закрыт. Выберите модель заново.')
        if d.get('preview') and d.get('kind')=='image' and not d.get('photo_editor'):
            from .photo_editor import upgrade
            d=upgrade(self,s,d)
        if d.get('preview') and d.get('kind')=='video' and not d.get('video_editor'):
            from .video_editor import upgrade
            d=upgrade(self,s,d)
        if self.preview_reference_hosts and (d.get('preview') or self.native_paid_enabled) and (d.get('photo_editor') or d.get('video_editor')):
            from .preview_reference import refresh
            d=refresh(self,s,user,d)
        if d and d.get('input_mode','text')!='text' and not (d.get('photo_editor') or d.get('video_editor')):d=self._summary(s,user,d)
        name=event.name;value=event.value;credits=user.credits_minor
        if name in ('/admin','/adminprice') or name=='callback' and (value=='apix:menu:admin' or value.startswith('apix:admin:')):
            if not self._admin(s,user) or self.admin_panel is None:return d,self._unavailable('Доступ ограничен.')
            return d,self._admin_action(s,user,event,content_context)
        if d.get('photo_editor') and d.get('step') not in ('confirm','prompt') and (name in ('text','/prompt','/quote','attachment') or name=='callback' and value.startswith(f"apix:{d.get('nonce')}:")):
            from .photo_editor import handle as photo_handle
            return photo_handle(self,s,user,d,event)
        if d.get('video_editor') and d.get('step') not in ('confirm','prompt') and (name in ('text','/prompt','/quote','attachment') or name=='callback' and value.startswith(f"apix:{d.get('nonce')}:") ) :
            from .video_editor import handle as video_handle
            return video_handle(self,s,user,d,event)
        if d.get('step')=='payment':return self._pay_handle(s,user,event,d)
        if d.get('step')=='cashout':return self._cash_handle(s,user,event,d)
        if d.get('step')=='pinterest' and (name in ('text','/prompt','attachment') or name=='callback' and value.startswith(f"apix:{d.get('nonce')}:")):
            return self._pinterest_event(s,user,d,event)
        if name=='/pinterest':return self._pinterest_start(s,user,d)
        if name=='/settings':return d,self._settings(user)
        if name in ('/exchange','/withdraw'):return self._cash_start(s,user,d,'exchange' if name=='/exchange' else 'withdrawal')
        if self.payments and (name in ('/balance','/topup') or (name=='callback' and value=='apix:menu:balance')):
            if self.payments.enabled or self.payments.active_in(s,user.id):return self._pay_begin(s,user,d)
        if name=='/help':return d,self._help()
        if name=='/menu' or name=='/start' and not d:return d,self._home(s,user,d)
        if name in ('/start','/resume'):return d,self._render(d,credits) if d else self._home(s,user,d)
        if name in ('/balance','/topup'):return d,self._render(d,credits,'Баланс: '+balance(credits)+' · Пополнение пока недоступно.')
        if name=='/cancel':
            if self.preview_reference_hosts and (d.get('preview') or self.native_paid_enabled):
                from .preview_reference import remove
                remove(self,s,user,d)
            else:self._cancel_media(s,user,d)
            if d.get('return_photo'):
                restored=self._rotate(d['return_photo']);return restored,self._render(restored,credits,'Черновик фото сохранён.')
            return {},self._home(s,user,notice='Черновик отменён.')
        if name=='/models':return d,self._catalog(s)
        if name in ('/feed','/trends','/library') and self.content and name[1:] in self.native_sections:return d,self.content.start(s,user,name[1:])
        if name in ('/photo','/video','/assistant','/analysis'):
            return self._start(s,{'/photo':'image','/video':'video','/assistant':'assistant','/analysis':'analysis'}[name],d,credits)
        if name=='/referrals':return d,self._referral_view(s,user)
        if name=='/works':return d,self._works(s,user)
        if name=='/status':return d,self._status(s,user,value)
        if name=='attachment':
            if self.native_paid_enabled and (d.get('photo_editor') or d.get('video_editor')):
                if d.get('photo_editor'):
                    from .photo_editor import handle
                    return handle(self,s,user,self._rotate(d,step='photo_edit',quote=None),event)
                from .video_editor import handle
                return handle(self,s,user,self._rotate(d,step='video_edit',quote=None),event)
            if d.get('preview'):return d,self._render(d,credits,'Тестовый режим: файл не загружен и не использован.')
            if not self.media_enabled:return d,self._render(d,credits,'Медиа в текстовом боте пока недоступны. Файл не использован; добавьте его в студии.')
            return self._queue_media(s,user,event,d)
        if name in ('text','/prompt'):
            if self.native_paid_enabled and (d.get('photo_editor') or d.get('video_editor')):
                if d.get('photo_editor'):
                    from .photo_editor import handle
                    return handle(self,s,user,self._rotate(d,step='photo_edit',quote=None),event)
                from .video_editor import handle
                return handle(self,s,user,self._rotate(d,step='video_edit',quote=None),event)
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
            if target=='home':return d,self._home(s,user,d)
            if target=='resume':return d,self._render(d,credits) if d else self._home(s,user,d)
            if target=='new':return d,self._render(d,credits,'Чтобы начать новую работу, отмените текущий черновик.') if d else create_hub(self.username,user.language)
            if target=='create':return d,create_hub(self.username,user.language)
            if target=='more':return d,more_hub(self.username,admin=self._admin(s,user),native_sections=self.native_sections,language=user.language)
            if target in self.native_sections:return d,self.content.start(s,user,target)
            if target=='photo_prompt':return self._start(s,'analysis',d,credits,analysis_mode='image')
            if target=='video_prompt':return self._start(s,'analysis',d,credits,analysis_mode='video')
            if target=='help':return d,self._help()
            if target=='pinterest':return self._pinterest_start(s,user,d)
            if target=='settings':return d,self._settings(user)
            if target=='test':
                if not self._admin(s,user):return d,self._unavailable('Доступ ограничен.')
                return d,body('🧪 Тест APIX MAX\nДоступность моделей и режимов проверяется в каталоге. Без подтверждения платная задача не запускается.',[[button('Каталог моделей','apix:menu:catalog')],[home_button()]],self.username,append_app=False)
            if target=='catalog':return d,self._catalog(s)
            if target=='works':return d,self._works(s,user)
            if target=='referrals':return d,self._referral_view(s,user)
            if target=='referral_exchange':return self._cash_start(s,user,d,'exchange')
            if target=='referral_withdraw':return self._cash_start(s,user,d,'withdrawal')
            if target=='referral_history':return d,self._cash_result(s,user)
            if target=='balance':return d,self._unavailable('💳 Пополнение пока недоступно.\nБаланс: '+balance(credits))
            return d,None
        if parts[1]=='lang' and len(parts)==3 and parts[2] in ('ru','en'):
            user.language=parts[2];return d,self._settings(user,'Language changed.' if user.language=='en' else 'Язык изменён.')
        if parts[1]=='content' and self.content:return d,self.content.callback(s,user,parts,content_context)
        if parts[1]=='cashcancel' and self.cashouts and len(parts)==3:
            try:
                with s.begin_nested():row=self.cashouts.cancel_in(s,user.id,parts[2])
                return d,self._cash_result(s,user,row)
            except ReferralError:return d,body('Заявка недоступна для отмены.',[],self.username)
        if parts[1]=='status':return d,self._status(s,user,parts[2])
        if parts[1]=='deliver' and self.delivery_enabled:
            raw=parts[2]
            if not raw.isdigit() or len(raw)>12:return d,self._status(s,user,raw)
            job=s.scalar(select(GenerationJob).where(GenerationJob.id==int(raw),GenerationJob.user_id==user.id,GenerationJob.status=='done'))
            if job is None:return d,body('Готовая задача не найдена.',[],self.username)
            request_result(self.store,s,user.id,job.id,retry_blocked=True)
            return d,self._status(s,user,raw)
        if not d or parts[1]!=d.get('nonce'):return d,self._render(d,credits,'Кнопка устарела. Используйте актуальное меню.')
        action=parts[2]
        if action=='back' and len(parts)==3:
            step=d.get('step')
            if step=='confirm':
                editor='photo_edit' if d.get('photo_editor') else 'video_edit' if d.get('video_editor') else 'prompt'
                restored=self._rotate(d,step=editor,quote=None)
                return restored,self._render(restored,credits)
            if step=='model':
                if d.get('return_photo'):
                    restored=self._rotate(d['return_photo'])
                    return restored,self._render(restored,credits)
                return {},create_hub(self.username,user.language)
            if step in ('prompt','option'):
                fields=list(FIELDS)
                if step=='option':fields=fields[:fields.index(d['field'])]
                previous=next((f for f in reversed(fields) if len(self._options(d,f))>1),None)
                if previous:
                    restored=self._rotate(d,step='option',field=previous,quote=None)
                    return restored,self._render(restored,credits)
                # Retain exact input, including reference imports, while leaving
                # the task. Resume restores the same model and configuration.
            if step in ('prompt','option','mode'):
                return self._rotate(d,quote=None),create_hub(self.username,user.language)
            return d,self._render(d,credits,'Выберите актуальную кнопку.')
        if action=='change_model' and d.get('preview') and d.get('step')=='confirm':
            new,reply=self._start(s,d['kind'],{},credits,analysis_mode=d.get('analysis_mode'))
            if new and d.get('return_photo'):
                new['return_photo']=d['return_photo'];return new,self._render(new,credits)
            return new,reply
        if action=='cancel':
            self._cancel_media(s,user,d)
            if d.get('return_photo'):
                restored=self._rotate(d['return_photo']);return restored,self._render(restored,credits,'Черновик фото сохранён.')
            return {},self._home(s,user,notice='Черновик отменён.')
        if action=='mode' and len(parts)==4 and d.get('step')=='mode' and parts[3] in d['modes']:
            d=self._next(self._rotate(d,input_mode=parts[3]));return d,self._render(d,credits)
        if action=='media_status' and self.media_enabled and d.get('step') in ('prompt','confirm') and d.get('input_mode','text')!='text':
            d=self._summary(s,user,d);return d,self._render(d,credits)
        if action in ('media_clear','media_clear_audio'):
            if not self.media_enabled or d.get('step') not in ('prompt','confirm') or d.get('input_mode','text')=='text':return d,self._render(d,credits,'В этом режиме референсы недоступны.')
            kinds={'audio'} if action=='media_clear_audio' else {'image','video','audio'}
            if action=='media_clear_audio' and ('audio' not in d.get('reference_kinds',[]) or d.get('input_mode') not in ('reference','audio')):return d,self._render(d,credits,'Аудиореференсы в этом режиме не используются.')
            if any(m.group(1).lower() in kinds for pattern in (MARKER,REFERENCE_MENTION) for m in pattern.finditer(d.get('prompt',''))):
                return d,self._render(d,credits,'Сначала уберите из промпта ярлыки удаляемых референсов. Материалы и расчёт сохранены.')
            self._cancel_media(s,user,d,kinds=kinds)
            d=self._summary(s,user,self._rotate(d,step='prompt',quote=None))
            return d,self._render(d,credits,'Аудиореференсы сброшены. Остальные материалы сохранены.' if action=='media_clear_audio' else 'Референсы сброшены.')
        if action=='media_retry' and self.media_enabled and d.get('step')=='prompt' and d.get('input_mode','text')!='text':
            for row in self._refs(s,user,d):
                if row.status=='failed' and row.attempts<3 and row.source:row.status='pending';row.claim_token=None
            d=self._summary(s,user,d);return d,self._render(d,credits)
        if action=='page' and d.get('step')=='model' and len(parts)==4 and parts[3].isdigit() and abs(int(parts[3])-d.get('page',0))==1:return self._start(s,d['kind'],{},credits,page=int(parts[3]),analysis_mode=d.get('analysis_mode'))
        if action=='model' and len(parts)==4 and parts[3].isdigit():return self._choose_model(s,d,int(parts[3]),credits)
        if action=='option' and len(parts)==4 and parts[3].isdigit() and d.get('step')=='option':
            field=d['field'];choices=self._options(d,field);index=int(parts[3])
            if 0<=index<len(choices):
                d=self._next(self._rotate(d,params={**d['params'],field:choices[index]}));return d,self._render(d,credits)
        if action=='clear' and d.get('step')=='prompt':
            d=self._rotate(d,prompt='',quote=None);return d,self._render(d,credits)
        if action=='edit' and d.get('step')=='confirm':
            step='photo_edit' if d.get('photo_editor') else 'video_edit' if d.get('video_editor') else 'prompt'
            d=self._rotate(d,step=step,quote=None);return d,self._render(d,credits)
        if action=='quote':return self._quote(s,user,d)
        if action=='confirm':return self._confirm(s,user,d)
        return d,self._render(d,credits,'Выберите актуальную кнопку.')
    def _cancel_media(self,s,user,d,*,kinds=None):
        for row in self._refs(s,user,d):
            if kinds is None or row.kind in kinds:
                row.status='cancelled';row.source={};row.claim_token=None
    def process(self,s,user,event):
        now=datetime.now(timezone.utc)
        s.execute(self.store.insert(BotFlowState).values(user_id=user.id,data={},updated_at=now).on_conflict_do_nothing(index_elements=[BotFlowState.user_id]))
        row=s.scalar(select(BotFlowState).where(BotFlowState.user_id==user.id).with_for_update())
        d=dict(row.data or {})
        pending=d.pop('_content_confirmation',None)
        content_context={'current':pending,'next':None}
        if d.get('step')=='payment' and d.get('pay_step')=='confirm' and d.get('email_until',0)<int(now.timestamp()):
            d=self._rotate(d,pay_step='email',email=None,email_until=0);row.data=d
        if event.name=='text' and not d:return False
        # A duplicate update must never mutate the draft or create a second job.
        # MAX /answers edits the original message and replaces attachments.
        # Never use it on a delivered result: send a new actor-only reply.
        callback_id=None if event.name=='callback' and event.value.startswith('apix:result:') else event.callback_id
        claim=self.store.insert(BotReply).values(event_key=event.event_key,max_user_id=user.max_user_id,payload={},callback_id=callback_id,status='pending',created_at=now).on_conflict_do_nothing(index_elements=[BotReply.event_key])
        rid=s.scalar(claim.returning(BotReply.id))
        if rid is None:return False
        reply=s.get(BotReply,rid)
        if event.timestamp<d.get('last_event',0):
            if event.callback_id:
                reply.payload=(self._unavailable('Кнопка устарела. Откройте актуальное меню.') if d.get('step')=='native_admin' else self._render(d,user.credits_minor,'Кнопка устарела. Используйте актуальное меню.'));return True
            reply.status='ignored';return False
        new,payload=self.handle(s,user,event,d,content_context)
        if new:new={**new,'last_event':event.timestamp}
        if content_context['next']:new={**new,'_content_confirmation':content_context['next']}
        row.data=new;row.updated_at=now
        if payload is None:reply.status='ignored';return False
        reply.payload=payload
        return True

"""Native MAX content browsing with fresh, actor-scoped reads.

Every action runs in the webhook transaction. Content cards never expose
private source files, recipe prompts, or credentials. Public media opens by
an exact signed MAX Mini App hint or a scoped native preview claim.
No network upload or generation here.
"""
import hashlib
import re
import secrets
from time import time
from .bot_flow import app_button,body,button,home_button
from .feed import FeedError
from .trends import TrendMissing
from .generation import GenerationDisabled
from .library import LibraryError
from .private_recipe import is_service_recipe
from .card_preview import attach_marker
from .db import LibraryPrompt,FeedPublication,GenerationJob,CatalogModel,CuratedTrend
from sqlalchemy import select

OFF_MAX=9999
PAGE=8
SOURCES={'recent':'🔥 Лента','top_day':'👑 Топ дня','mine':'📂 Мои публикации'}
LIBRARY={'catalog':'🧠 Best prompts','top':'👑 Top','popular':'🔥 Trending','mine':'📊 Мои промпты'}
CATEGORIES={'all':'Все','photo':'Фото','art':'Арт','business':'Бизнес','marketing':'Маркетинг','other':'Другое'}
STATUS={'approved':'Опубликован','pending':'На модерации','rejected':'Отклонён','deactivated':'Скрыт'}


def bounded(raw,maximum=OFF_MAX):
    if not isinstance(raw,str) or not re.fullmatch(r'[0-9]{1,12}',raw):raise ValueError('Некорректная кнопка')
    value=int(raw)
    if value>maximum:raise ValueError('Некорректная кнопка')
    return value


def hint(username,label,kind,ident):
    assert kind in ('feedview','remix','trend','trendview','prompt','task') and isinstance(ident,int) and ident>0
    return {'type':'open_app','text':label,'web_app':username,'payload':f'{kind}_{ident}'}


def nav(prefix,offset,previous,more,*,stride=1):
    row=[]
    if previous and offset>=stride:row.append(button('◀️',f'{prefix}:{offset-stride}'))
    row.append(button(str(offset//stride+1),f'{prefix}:{offset}'))
    if more and offset+stride<=OFF_MAX:row.append(button('▶️',f'{prefix}:{offset+stride}'))
    return [row] if previous or more else []


class NativeContent:
    def __init__(self,username,feed,trends,library,*,previews_enabled=False,canonical_preview_owner=None):
        self.username=username;self.feed=feed;self.trends=trends;self.library=library;self.previews_enabled=previews_enabled;self.canonical_preview_owner=canonical_preview_owner
        self.sections=frozenset(name for name,service in [('feed',feed),('trends',trends),('library',library)] if service.enabled)

    def start(self,s,user,section):
        if section=='feed':return self.feed_page(s,user,'recent',0)
        if section=='trends':return self.trend_folders(s,0)
        if section=='library':return self.library_home()
        raise ValueError('Раздел недоступен')

    @staticmethod
    def _model_label(s,key):
        row=s.get(CatalogModel,key)
        return row.contract.get('display_name',key) if row else key

    def _base(self,section):
        return [[app_button(self.username,'Открыть в приложении',section)],[home_button()]]

    def _feed_filters(self,user):
        pilot=[[app_button(self.username,'🌐 Общая лента','commonfeed')]] if self.canonical_preview_owner is not None and user.max_user_id==self.canonical_preview_owner else []
        return pilot+[[button(SOURCES[key],f'apix:content:feed:{key}:0') for key in ('recent','top_day')],
                [button(SOURCES['mine'],'apix:content:feed:mine:0')]]

    def feed_page(self,s,user,source,offset,*,exact=None,notice=''):
        if source not in SOURCES or not self.feed.enabled:raise ValueError('Лента недоступна')
        rows=self.feed.list_in(s,user.id,'recent' if source=='mine' else source,2,mine=source=='mine',offset=offset)
        if not rows and exact is None and offset>0:return self.feed_page(s,user,source,0,notice='Лента изменилась. Показываю начало.')
        if not rows and exact is None:
            return body((notice+'\n\n' if notice else '')+SOURCES[source]+'\n\nПока нет готовых публичных работ. Самое время создать первый пост.',self._feed_filters(user)+[[button('🎨 Создать изображение','apix:menu:image')]]+([[button('📚 Библиотека промптов','apix:menu:library')]] if self.library.enabled else [])+self._base('feed'),self.username,append_app=False)
        item=exact or rows[0]
        if source=='mine' and not item['is_mine']:raise ValueError('Публикация недоступна')
        # No prompt, private reference or untrusted media URL is put in a bot reply.
        text=(notice+'\n\n' if notice else '')+f"{SOURCES[source]}\n\n👤 {item['author']}\n🎨 {self._model_label(s,item['model'])}"+(f"\n📐 {item['aspect_ratio']}" if item.get('aspect_ratio') else '')+f"\n\n❤️ {item['likes_count']}\n🔥 Повторов: {item['remixes']}\n\nПревью работы откроется в приложении."
        actions=[]
        if not item['is_mine']:
            actions.append([button('❤️ Нравится',f"apix:content:like:{item['id']}:{source}:{offset}")])
        actions.append([hint(self.username,'🖼 Открыть работу','feedview',item['id'])])
        actions.append([button('📤 Поделиться',f"apix:content:share:{item['id']}:{source}:{offset}")])
        if item['is_mine']:
            public_key=item['result_url'].split('/')[4] if item['result_url'].startswith('/api/v1/feed-media/') else ''
            if re.fullmatch(r'[a-f0-9-]{36}',public_key):
                actions.append([button('🗑 Убрать из ленты',f"apix:content:remove:{item['id']}:{public_key}")])
        if item['repeat_available']:
            actions.append([button('Повторить в чате',f"apix:repeat:feed:{item['id']}")])
            actions.append([hint(self.username,'💫 Повторить','remix',item['id'])])
        else:text+='\nПовтор пока недоступен.'
        payload=body(text,self._feed_filters(user)+nav(f'apix:content:feed:{source}',offset,offset>0,len(rows)>1)+actions+([[button('📚 Библиотека промптов','apix:menu:library')]] if self.library.enabled else [])+self._base('feed'),self.username,append_app=False)
        match=re.fullmatch(r'/api/v1/feed-media/([a-f0-9-]{36})/0',item['result_url'])
        if self.previews_enabled and match:return attach_marker(self.feed.store,s,user.id,payload,'feed',match[1])
        return payload

    def trend_folders(self,s,offset):
        if not self.trends.enabled:raise ValueError('Тренды недоступны')
        found=self.trends.categories_in(s,offset,PAGE)
        if not found['items'] and offset>0:return self.trend_folders(s,0)
        rows=[[button('📁 '+item['title'],f"apix:content:folder:{item['key']}:{offset}:0")] for item in found['items']]
        text='👑 Тренды\n\nВыбери категорию.' if rows else '👑 Тренды\n\nАдминистратор пока не опубликовал ни одного шаблона.'
        return body(text,rows+nav('apix:content:trends',offset,offset>0,found['has_more'],stride=PAGE)+self._base('trends'),self.username,append_app=False)

    def trend_card(self,s,user,key,category_offset,index):
        if not self.trends.enabled or not re.fullmatch(r'cat-[a-f0-9]{24}',key):raise ValueError('Категория недоступна')
        found=self.trends.category_items_in(s,key,index,1)
        if not found['items'] and index>0:return self.trend_card(s,user,key,category_offset,0)
        back=[[button('← Категории',f'apix:content:trends:{category_offset}')]]
        if not found['items']:return body('В этой категории пока нет шаблонов.',back+self._base('trends'),self.username,append_app=False)
        item=found['items'][0]
        return self._trend_detail(s,user,item,index,found['category']['title'],nav(f'apix:content:folder:{key}:{category_offset}',index,index>0,found['has_more']),back)

    def _trend_detail(self,s,user,item,index,category_title,rows,back):
        text=f"🔥 Тренды · {index+1}\n📁 {category_title}\n\n{item['title']}\n{item['description']}\n\n{'🎬 Видео' if item['kind']=='video' else '🖼 Фото'}\n🧠 {self._model_label(s,item['model'])}\n🔥 Повторов: {item['uses_count']}\nРеференсов: {item['reference_count']}"
        rows.append([hint(self.username,'Открыть тренд','trendview',item['id'])])
        rows.append([button('📤 Поделиться',f"apix:content:trendshare:{item['id']}")])
        if self.trends.generation.enabled:
            rows.append([button('Повторить в чате',f"apix:repeat:trend:{item['id']}")])
            rows.append([hint(self.username,'🔥 Повторить шаблон','trend',item['id'])])
        else:text+='\nЗапуск пока недоступен.'
        payload=body(text,rows+back+self._base('trends'),self.username,append_app=False)
        match=re.fullmatch(r'/api/v1/trend-cover/([a-f0-9-]{36})',item.get('preview_url') or '')
        if self.previews_enabled and match:return attach_marker(self.trends.store,s,user.id,payload,'trend',match[1])
        return payload

    def start_link(self,s,user,target):
        match=re.fullmatch(r'(feedview|trendview|remix|trend|prompt)_([1-9][0-9]{0,9})',target)
        if not match:return None
        kind,ident=match[1],int(match[2])
        try:
            if ident>=2**31:raise ValueError()
            if kind in ('feedview','remix'):
                return self.feed_page(s,user,'recent',0,exact=self.feed.item_in(s,user.id,ident))
            if kind in ('trendview','trend'):
                self.trends._require()
                row=s.scalar(self.trends._visible(s).where(CuratedTrend.id==ident))
                if row is None:raise TrendMissing('Тренд недоступен')
                item=self.trends._public(s,row)
                return self._trend_detail(s,user,item,0,item['category_title'],[],[[button('← Категории','apix:content:trends:0')]])
            return self.prompt_card(s,user,ident)
        except (ValueError,FeedError,TrendMissing,GenerationDisabled,LibraryError):
            return body('Раздел или работа больше недоступны. Откройте актуальное меню.',[[home_button()]],self.username,append_app=False)

    def library_filters(self):
        return [[button(LIBRARY[k],f'apix:content:library:{k}:all:0') for k in ('popular','top')],
                [button(LIBRARY['catalog'],'apix:content:library:catalog:all:0')],
                [button('📁 Разделы','apix:content:collections:0')],
                [button('🔎 Поиск','apix:library:search'),button('➕ Добавить свой в чате','apix:library:submit')],
                [app_button(self.username,'➕ Добавить свой в приложении','library')],
                [button(LIBRARY['mine'],'apix:content:library:mine:all:0')]]
    def library_home(self):
        if not self.library.enabled:raise ValueError('Библиотека недоступна')
        return body('📚 Библиотека промптов\n\nВыбери подборку. Рейтинги по всем опубликованным промптам.',
            self.library_filters()+[[home_button()]],self.username,append_app=False)

    def library_page(self,s,user,source,category,offset,*,tag=None):
        if source not in (*LIBRARY,'tag') or category not in CATEGORIES or not self.library.enabled:raise ValueError('Библиотека недоступна')
        if offset%PAGE:raise ValueError('Некорректная страница')
        # Source ranks Trending by likes and Top by uses. MAX's API calls
        # those orderings top/popular respectively; keep API semantics intact.
        actual={'top':'popular','popular':'top','mine':'catalog'}.get(source,source)
        category_filter=None if category=='all' else category
        if source=='catalog':
            best=self.library.list_in(s,user.id,'tag',page=offset//PAGE+1,limit=PAGE,category=category_filter,tag='best')
            page=best if best['total'] else self.library.list_in(s,user.id,'popular',page=offset//PAGE+1,limit=PAGE,category=category_filter)
        else:
            page=self.library.list_in(s,user.id,actual,page=offset//PAGE+1,limit=PAGE,
                category=category_filter,mine=source=='mine',tag=tag)
        header='📚 Библиотека промптов\n'+(LIBRARY[source] if source!='tag' else '🗂 '+str(tag))
        if not page['items'] and offset>0:return self.library_page(s,user,source,category,0,tag=tag)
        rows=self.library_filters()
        if source not in ('mine','tag'):
            cats=list(CATEGORIES)
            rows.extend([[button(CATEGORIES[k],f'apix:content:library:{source}:{k}:0') for k in cats[i:i+3]] for i in range(0,len(cats),3)])
        rows.extend([[button(('📌 ' if source!='mine' else '📁 ')+item['title'],f"apix:content:prompt:{item['id']}")] for item in page['items']])
        prefix=f'apix:content:tag:{self.tag_key(tag)}' if source=='tag' else f'apix:content:library:{source}:{category}'
        rows+=nav(prefix,offset,offset>0,offset+PAGE<page['total'],stride=PAGE)
        text=header+'\n\nВыберите промпт.' if page['items'] else header+'\n\nПока нет промптов в этом разделе.'
        return body(text,rows+self._base('library'),self.username,append_app=False)

    @staticmethod
    def tag_key(tag):
        return hashlib.sha256(tag.encode()).hexdigest()[:24]

    def collections(self,s,user,offset):
        if not self.library.enabled or offset%PAGE:raise ValueError('Коллекции недоступны')
        tags=self.library.list_in(s,user.id,'collections')['items']
        if not tags[offset:offset+PAGE] and offset>0:return self.collections(s,user,0)
        rows=[[button('📁 '+tag['title'],f"apix:content:tag:{self.tag_key(tag['tag'])}:0")] for tag in tags[offset:offset+PAGE]]
        return body('🗂 Коллекции промптов\n\n'+('Выберите коллекцию.' if rows else 'Коллекций пока нет.'),rows+nav('apix:content:collections',offset,offset>0,offset+PAGE<len(tags),stride=PAGE)+self.library_filters()+self._base('library'),self.username,append_app=False)

    def prompt_card(self,s,user,prompt_id):
        # The service only returns approved prompts or the requesting owner's own records.
        item=self.library.detail_in(s,user.id,prompt_id)
        text=f"📚 {item['title']}\n{item['description']}\n\nМодель: {self._model_label(s,item['model'])}\n{STATUS[item['status']]}\n❤️ {item['likes']} · Повторов: {item['uses_count']}\n\n"
        mine=s.scalar(select(LibraryPrompt.user_id).where(LibraryPrompt.id==prompt_id))==user.id
        if mine:
            prompt=item['prompt_text'];text+=prompt[:500]+('\n… Полный текст в приложении.' if len(prompt)>500 else '')
            if item.get('reject_reason'):text+='\nПричина отказа: '+item['reject_reason']
        else:
            text+='Текст промпта можно подготовить в чате или приложении.'
        if item['tags']:text+='\n'+' '.join('#'+tag for tag in item['tags'])
        rows=[[hint(self.username,'Открыть промпт','prompt',item['id'])]]
        if item['status']=='approved':
            rows.append([button('Использовать в чате',f"apix:libraryuse:{item['id']}")])
            rows.append([button('❤️ Нравится',f"apix:content:promptlike:{item['id']}"),button('📤 Поделиться',f"apix:content:promptshare:{item['id']}")])
            if mine:
                key=s.scalar(select(LibraryPrompt.public_key).where(LibraryPrompt.id==prompt_id))
                if re.fullmatch(r'[a-f0-9-]{36}',key or ''):rows.append([button('🔴 Деактивировать',f'apix:content:promptremove:{prompt_id}:{key}')])
        return body(text,rows+[[button('← Библиотека','apix:menu:library')]]+self._base('library'),self.username,append_app=False)

    def owned_actions(self,s,user,job):
        # Caller supplies a completed, actor-owned job; recheck every mutation.
        if job.user_id!=user.id or job.status!='done':return []
        rows=[[hint(self.username,'Открыть работу в приложении','task',job.id)]]
        if self.feed.enabled and self.feed._publishable(s,job):
            if s.get(FeedPublication,job.id):
                rows.append([hint(self.username,'Открыть публикацию','feedview',job.id)])
            else:rows.append([button('📤 Опубликовать в ленте',f'apix:content:publish:{job.id}')])
        if self.library.enabled and not is_service_recipe(job) and job.repeat_source_id is None and job.trend_source_id is None and job.payload.get('prompt'):
            try:self.library._model(s,job.model_key)
            except LibraryError:pass
            else:
                current=s.scalar(select(LibraryPrompt).where(LibraryPrompt.source_job_id==job.id,LibraryPrompt.user_id==user.id))
                if current is None or current.status=='deactivated':
                    rows.append([button('📚 В библиотеку',f'apix:content:fromjob:{job.id}')])
                else:rows.append([button('Промпт в библиотеке',f'apix:content:prompt:{current.id}')])
        return rows

    @staticmethod
    def _prepare(context,action,ident,key=None):
        nonce=secrets.token_hex(8)
        context['next']={'action':action,'id':ident,'key':key,'nonce':nonce,'expires':int(time())+600}
        return nonce

    @staticmethod
    def _confirm(context,action,ident,nonce,key=None):
        pending=context.get('current') or {}
        if pending.get('action')!=action or pending.get('id')!=ident or pending.get('key')!=key or pending.get('nonce')!=nonce or pending.get('expires',0)<int(time()):
            raise ValueError('Подтверждение устарело')

    def callback(self,s,user,parts,context=None):
        if context is None:context={}
        try:
            if len(parts)<3:raise ValueError('Некорректная кнопка')
            action=parts[2]
            if action=='feed' and len(parts)==5:return self.feed_page(s,user,parts[3],bounded(parts[4]))
            if action=='like' and len(parts)==6:
                ident=bounded(parts[3],2**31-1);source=parts[4];offset=bounded(parts[5])
                if source not in SOURCES:raise ValueError('Некорректная лента')
                item=self.feed.item_in(s,user.id,ident)
                if source=='mine' and not item['is_mine']:raise ValueError('Публикация недоступна')
                with s.begin_nested():self.feed.like_in(s,user.id,ident)
                return self.feed_page(s,user,source,offset,exact=self.feed.item_in(s,user.id,ident),notice='Оценка учтена.')
            if action in ('publish','publishconfirm','fromjob','fromjobconfirm') and len(parts)==(5 if action.endswith('confirm') else 4):
                ident=bounded(parts[3],2**31-1)
                job=s.scalar(select(GenerationJob).where(GenerationJob.id==ident,GenerationJob.user_id==user.id,GenerationJob.status=='done'))
                if job is None:raise ValueError('Работа недоступна')
                if action=='publish':
                    if not self.feed.enabled or not self.feed._publishable(s,job):raise ValueError('Работу нельзя опубликовать')
                    nonce=self._prepare(context,'publishconfirm',ident)
                    return body('Опубликовать результат в открытой ленте MAX? Исходные референсы и промпт не публикуются.',
                        [[button('✅ Опубликовать',f'apix:content:publishconfirm:{ident}:{nonce}')],[button('↩️ Назад',f'apix:status:{ident}')]],self.username,append_app=False)
                if action=='publishconfirm':
                    self._confirm(context,action,ident,parts[4])
                    with s.begin_nested():self.feed.publish_in(s,user.id,ident)
                    return self.feed_page(s,user,'mine',0,exact=self.feed.item_in(s,user.id,ident),notice='Работа опубликована.')
                if action=='fromjob':
                    if not self.library.enabled or is_service_recipe(job) or job.repeat_source_id is not None or job.trend_source_id is not None or not job.payload.get('prompt'):raise ValueError('Промпт недоступен')
                    self.library._model(s,job.model_key)
                    nonce=self._prepare(context,'fromjobconfirm',ident)
                    return body('Отправить промпт этой работы на модерацию? После одобрения текст станет доступен другим пользователям.',
                        [[button('✅ Отправить на модерацию',f'apix:content:fromjobconfirm:{ident}:{nonce}')],[button('↩️ Назад',f'apix:status:{ident}')]],self.username,append_app=False)
                self._confirm(context,action,ident,parts[4])
                with s.begin_nested():result=self.library.from_job_in(s,user.id,ident)
                return self.prompt_card(s,user,result['id'])
            if action=='share' and len(parts)==6:
                ident=bounded(parts[3],2**31-1);source=parts[4];offset=bounded(parts[5])
                item=self.feed.item_in(s,user.id,ident)
                reply=self.feed_page(s,user,source,offset,exact=item,notice=f"Ссылка на работу в чате:\nhttps://max.ru/{self.username}?start=feedview_{ident}\nВ приложении:\nhttps://max.ru/{self.username}?startapp=feedview_{ident}")
                share=getattr(self,'channel_share',None)
                if share and share.enabled:reply['attachments'][0]['payload']['buttons'].insert(0,[button('В канал с кнопкой',f'apix:chshare:start:{ident}')])
                return reply
            if action in ('remove','removeconfirm') and len(parts)==(6 if action.endswith('confirm') else 5):
                ident=bounded(parts[3],2**31-1);key=parts[4]
                if not re.fullmatch(r'[a-f0-9-]{36}',key):raise ValueError('Некорректная публикация')
                item=self.feed.item_in(s,user.id,ident)
                if not item['is_mine'] or not item['result_url'].startswith(f'/api/v1/feed-media/{key}/'):raise ValueError('Публикация недоступна')
                if action=='remove':
                    nonce=self._prepare(context,'removeconfirm',ident,key)
                    return body('Убрать работу из ленты? Оригинал останется в «Моих работах».',[[button('✅ Да, удалить',f'apix:content:removeconfirm:{ident}:{key}:{nonce}')],[button('↩️ Назад','apix:content:feed:mine:0')]],self.username,append_app=False)
                self._confirm(context,action,ident,parts[5],key)
                with s.begin_nested():self.feed.remove_in(s,user.id,ident,public_key=key)
                return self.feed_page(s,user,'mine',0,notice='Работа убрана из ленты.')
            if action=='trendshare' and len(parts)==4:
                ident=bounded(parts[3],2**31-1);self.trends._require()
                row=s.scalar(self.trends._visible(s).where(CuratedTrend.id==ident))
                if row is None:raise TrendMissing('Тренд недоступен')
                return body(f"Ссылка на тренд в чате:\nhttps://max.ru/{self.username}?start=trendview_{ident}\nВ приложении:\nhttps://max.ru/{self.username}?startapp=trendview_{ident}",[[button('← Тренды','apix:menu:trends')]]+self._base('trends'),self.username,append_app=False)
            if action=='promptshare' and len(parts)==4:
                ident=bounded(parts[3],2**31-1);item=self.library.detail_in(s,user.id,ident)
                if item['status']!='approved':raise ValueError('Промпт не опубликован')
                return body(f"📤 Поделиться промптом:\nhttps://max.ru/{self.username}?start=prompt_{ident}\nВ приложении:\nhttps://max.ru/{self.username}?startapp=prompt_{ident}",
                    [[button('← Назад',f'apix:content:prompt:{ident}')]]+self._base('library'),self.username,append_app=False)
            if action in ('promptremove','promptremoveconfirm') and len(parts)==(6 if action.endswith('confirm') else 5):
                ident=bounded(parts[3],2**31-1);key=parts[4]
                if not re.fullmatch(r'[a-f0-9-]{36}',key):raise ValueError('Промпт недоступен')
                row=s.scalar(select(LibraryPrompt).where(LibraryPrompt.id==ident,LibraryPrompt.user_id==user.id,LibraryPrompt.status=='approved',LibraryPrompt.public_key==key))
                if row is None:raise ValueError('Промпт недоступен')
                if action=='promptremove':
                    nonce=self._prepare(context,'promptremoveconfirm',ident,key)
                    return body('Скрыть промпт из публичной библиотеки?',[[button('✅ Да, скрыть',f'apix:content:promptremoveconfirm:{ident}:{key}:{nonce}')],[button('↩️ Назад',f'apix:content:prompt:{ident}')]],self.username,append_app=False)
                self._confirm(context,action,ident,parts[5],key)
                with s.begin_nested():self.library.deactivate_in(s,user.id,ident,public_key=key)
                return self.prompt_card(s,user,ident)
            if action=='promptlike' and len(parts)==4:
                ident=bounded(parts[3],2**31-1)
                with s.begin_nested():self.library.react_in(s,user.id,ident,'like')
                return self.prompt_card(s,user,ident)
            if action=='trends' and len(parts)==4:return self.trend_folders(s,bounded(parts[3]))
            if action=='folder' and len(parts)==6:return self.trend_card(s,user,parts[3],bounded(parts[4]),bounded(parts[5]))
            if action=='library' and len(parts)==6 and parts[3] in LIBRARY:return self.library_page(s,user,parts[3],parts[4],bounded(parts[5]))
            if action=='collections' and len(parts)==4:return self.collections(s,user,bounded(parts[3]))
            if action=='tag' and len(parts)==5:
                tags=self.library.list_in(s,user.id,'collections')['items']
                tag=next((x['tag'] for x in tags if self.tag_key(x['tag'])==parts[3]),None)
                if tag is None:raise ValueError('Коллекция недоступна')
                return self.library_page(s,user,'tag','all',bounded(parts[4]),tag=tag)
            if action=='prompt' and len(parts)==4:return self.prompt_card(s,user,bounded(parts[3],2**31-1))
            raise ValueError('Некорректная кнопка')
        except (ValueError,FeedError,TrendMissing,GenerationDisabled,LibraryError):
            return body('Раздел или работа больше недоступны. Откройте актуальное меню.',[[home_button()]],self.username,append_app=False)

"""Synthetic-only MAX native channel share contract.

Authenticated membership events establish only a private candidate registry;
channel events deliberately lack user identity. Fresh MAX rights authorize
the signed actor AND exact bot. A durable, revisioned intent alone permits
one external send after explicit preview confirmation. The only implemented
worker transport is httpx.MockTransport: no live subscriptions or publishing.
"""
import hashlib
import json
import re
import secrets
from datetime import datetime,timedelta,timezone
from uuid import uuid4

import httpx
from sqlalchemy import select,update,or_,and_
from .bot_flow import body,button
from .db import ChannelShareIntent,MaxChannelRegistry,FeedPublication,GenerationJob,User
from .feed import FeedService,FeedError

MAX_API='https://platform-api2.max.ru'
TTL=timedelta(minutes=10)
MAX_CHANNELS=16
MAX_RESPONSE=256*1024
OPEN_STATES={'discover_queued','discovering','choose','preview_queued','previewing','ready','queued','sending','unknown'}
CLAIMS={'discover_queued':'discovering','preview_queued':'previewing','queued':'sending'}
FINAL={'sent','rejected','unknown','cancelled','expired'}


class ChannelDenied(ValueError):pass


def utc(value):return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
def now():return datetime.now(timezone.utc)
def expired(row):return utc(row.expires_at)<now()
def numeric(value):return type(value) is int and -(2**63-1)<=value<=2**63-1 and value!=0
def label(value):
    return ' '.join(value.split())[:128] if isinstance(value,str) else ''


class ChannelShare:
    def __init__(self,store,feed,username,*,enabled=False):
        self.store=store;self.feed=feed;self.username=username;self.enabled=enabled

    def registry_in(self,s,event):
        if not self.enabled or event.get('update_type') not in ('bot_added','bot_removed') or event.get('is_channel') is not True:return False
        chat,stamp=event.get('chat_id'),event.get('timestamp')
        current=int(now().timestamp()*1000)
        if not numeric(chat) or type(stamp) is not int or not current-300000<=stamp<=current+60000:return False
        active=event['update_type']=='bot_added'
        stmt=self.store.insert(MaxChannelRegistry).values(chat_id=chat,event_stamp=stamp,active=active)
        # Removal wins equal timestamps; late or duplicate events never resurrect.
        s.execute(stmt.on_conflict_do_update(index_elements=[MaxChannelRegistry.chat_id],set_={'event_stamp':stamp,'active':active},
            where=or_(MaxChannelRegistry.event_stamp<stamp,and_(MaxChannelRegistry.event_stamp==stamp,
                MaxChannelRegistry.active.is_(True),not active))))
        return True

    def source(self,s,actor,job_id,key=None):
        self.feed._require()
        publication=s.get(FeedPublication,job_id,populate_existing=True)
        if publication is None or key is not None and publication.public_key!=key:raise ChannelDenied('Публикация недоступна')
        item=self.feed.item_in(s,actor,job_id)
        job=s.get(GenerationJob,job_id)
        if job is None or not self.feed._publishable(s,job) or not item.get('result_url'):raise ChannelDenied('Публикация недоступна')
        return item,publication.public_key

    def post_payload(self,item):
        text=f"Работа из ленты APIX MAX\nАвтор: {label(item['author'])}\nМодель: {label(item['model'])}"
        url=f"https://max.ru/{self.username}?start=feedview_{item['id']}"
        return {'text':text,'attachments':[{'type':'inline_keyboard','payload':{'buttons':[[{
            'type':'link','text':'Повторить работу' if item.get('repeat_available') else 'Открыть работу','url':url}]]}}]}

    def unavailable(self):return body('Действие или публикация больше недоступны.',[[button('← Лента','apix:menu:feed')]],self.username,append_app=False)

    def state_message(self,row):
        descriptions={'discover_queued':'Проверяем права на каналы.','discovering':'Проверяем права на каналы.',
            'choose':'Выберите канал в сообщении со списком.','preview_queued':'Проверяем доступ и готовим предпросмотр.',
            'previewing':'Проверяем доступ и готовим предпросмотр.','ready':'Проверьте предпросмотр и подтвердите.',
            'queued':'Пост в очереди после подтверждения.','sending':'Исход отправки ещё не подтверждён.',
            'unknown':'Исход отправки не подтверждён. Повтор заблокирован до ручной проверки.',
            'sent':'Пост отправлен.','rejected':'Доступ или публикация больше недоступны. Пост не отправлен.',
            'cancelled':'Публикация отменена.','expired':'Предпросмотр устарел.'}
        return body(descriptions[row.state],[[button('Проверить статус',f'apix:chshare:status:{row.id}')],
            [button('← Лента','apix:menu:feed')]],self.username,append_app=False)

    def start_in(self,s,user,event,job_id):
        item,key=self.source(s,user.id,job_id)
        # One unresolved intent per actor/source revision. A new click never
        # bypasses ambiguous previously claimed delivery for this public row.
        unresolved=s.scalar(select(ChannelShareIntent).where(ChannelShareIntent.actor_id==user.id,
            ChannelShareIntent.source_job_id==job_id,ChannelShareIntent.state.in_(('sending','unknown')))
            .order_by(ChannelShareIntent.created_at.desc()).limit(1).with_for_update())
        if unresolved:return self.state_message(unresolved)
        rows=s.scalars(select(ChannelShareIntent).where(ChannelShareIntent.actor_id==user.id,
            ChannelShareIntent.source_job_id==job_id,ChannelShareIntent.source_key==key,
            ChannelShareIntent.state.in_(OPEN_STATES)).order_by(ChannelShareIntent.created_at.desc()).with_for_update()).all()
        for row in rows:
            if row.state in ('sending','unknown'):return self.state_message(row)
            if not expired(row):return self.state_message(row)
            row.state='expired';row.revision+=1;row.updated_at=now()
        ident=str(uuid4());stamp=now()
        row=ChannelShareIntent(id=ident,actor_id=user.id,event_key=event.event_key,source_job_id=job_id,source_key=key,
            state='discover_queued',revision=1,choices=[],created_at=stamp,updated_at=stamp,expires_at=stamp+TTL)
        s.add(row);s.flush();return self.state_message(row)

    def cancel_drafts_in(self,s,actor_id):
        # No schema access when the synthetic-only channel feature is disabled.
        if not self.enabled:return
        pending=('discover_queued','discovering','choose','preview_queued','previewing','ready')
        s.execute(update(ChannelShareIntent).where(ChannelShareIntent.actor_id==actor_id,
            ChannelShareIntent.state.in_(pending)).values(state='cancelled',
            revision=ChannelShareIntent.revision+1,updated_at=now(),confirm_nonce=None,choices=[]))

    def callback(self,s,user,event):
        if not self.enabled:return self.unavailable()
        try:
            parts=event.value.split(':')
            if len(parts)==4 and parts[2]=='start' and re.fullmatch(r'[1-9][0-9]{0,9}',parts[3]) and int(parts[3])<2**31:
                return self.start_in(s,user,event,int(parts[3]))
            if len(parts)<4 or not re.fullmatch(r'[a-f0-9-]{36}',parts[3]):return self.unavailable()
            row=s.scalar(select(ChannelShareIntent).where(ChannelShareIntent.id==parts[3],ChannelShareIntent.actor_id==user.id).with_for_update())
            if row is None:return self.unavailable()
            action=parts[2]
            if action=='status' and len(parts)==4:return self.state_message(row)
            if len(parts)<5 or parts[4]!=str(row.revision) or expired(row):return self.unavailable()
            self.source(s,user.id,row.source_job_id,row.source_key)
            if action=='select' and row.state=='choose' and len(parts)==6 and parts[5].isdigit() and 0<=int(parts[5])<len(row.choices):
                choice=row.choices[int(parts[5])]
                reg=s.get(MaxChannelRegistry,choice['chat_id'],populate_existing=True)
                if reg is None or not reg.active or reg.event_stamp!=choice['stamp']:return self.unavailable()
                row.target_chat_id=choice['chat_id'];row.target_stamp=choice['stamp'];row.target_title=choice['title']
                row.choices=[];row.state='preview_queued'
            elif action=='confirm' and row.state=='ready' and len(parts)==6 and secrets.compare_digest(parts[5],row.confirm_nonce or ''):
                reg=s.get(MaxChannelRegistry,row.target_chat_id,populate_existing=True)
                if reg is None or not reg.active or reg.event_stamp!=row.target_stamp:return self.unavailable()
                row.state='queued';row.confirm_nonce=None
            elif action=='cancel' and row.state in ('choose','ready') and len(parts)==5:
                row.state='cancelled';row.confirm_nonce=None;row.choices=[]
            else:return self.unavailable()
            row.revision+=1;row.updated_at=now()
            return self.state_message(row)
        except (FeedError,ChannelDenied,ValueError):
            return self.unavailable()


class ChannelShareWorker:
    """Bounded synthetic worker; production transport intentionally impossible."""
    def __init__(self,store,transport,*,token,username,enabled=False,repeat_enabled=False):
        if not isinstance(transport,httpx.MockTransport) or store.engine.dialect.name!='sqlite':
            raise ValueError('Channel share transport is synthetic-only')
        if not re.fullmatch(r'[A-Za-z0-9_]{3,64}',username):raise ValueError('Invalid bot username')
        self.store=store;self.service=ChannelShare(store,FeedService(store,enabled=True,repeat_enabled=repeat_enabled),username,enabled=enabled)
        self.client=httpx.Client(transport=transport,follow_redirects=False,trust_env=False,timeout=httpx.Timeout(10,connect=3))
        self.auth={'Authorization':token};self.enabled=enabled

    def _request(self,method,path,**kwargs):
        with self.client.stream(method,MAX_API+path,headers=self.auth,follow_redirects=False,**kwargs) as result:
            status=result.status_code
            raw=bytearray()
            for chunk in result.iter_bytes(chunk_size=65536):
                raw.extend(chunk)
                if len(raw)>MAX_RESPONSE:raise ChannelDenied('Oversized MAX reply')
            try:data=json.loads(raw)
            except ValueError:data=None
        return status,data

    def _get(self,path):
        status,data=self._request('GET',path)
        if status!=200 or not isinstance(data,dict):raise ChannelDenied('MAX access unavailable')
        return data

    def _identity(self):
        info=self._get('/me');uid=info.get('user_id')
        if not numeric(uid) or uid<0 or info.get('is_bot') is not True or info.get('username')!=self.service.username:raise ChannelDenied('Wrong MAX bot')
        return uid

    @staticmethod
    def _can_write(member,uid,bot):
        if not isinstance(member,dict) or type(member.get('user_id')) is not int or member['user_id']!=uid or member.get('is_bot') is not bot:return False
        rights=member.get('permissions')
        return (not bot and member.get('is_owner') is True) or (
            member.get('is_admin') is True and isinstance(rights,list) and ('write' in rights or 'post_edit_delete_message' in rights))

    def _rights(self,channel,actor_max_id,bot_id):
        if not numeric(channel) or actor_max_id==bot_id:raise ChannelDenied('Wrong actor')
        info=self._get(f'/chats/{channel}')
        title=label(info.get('title'))
        if type(info.get('chat_id')) is not int or info['chat_id']!=channel or info.get('type')!='channel' or info.get('status')!='active' or not title:raise ChannelDenied('Channel unavailable')
        members=self._get(f'/chats/{channel}/members/admins').get('members')
        if not isinstance(members,list) or len(members)>1000:raise ChannelDenied('Invalid admin list')
        # The documented response may be paged, but the method does not
        # document a cursor input. Accept only if both exact entries appear.
        for uid,isbot in ((actor_max_id,False),(bot_id,True)):
            matches=[m for m in members if isinstance(m,dict) and type(m.get('user_id')) is int and m['user_id']==uid]
            if len(matches)!=1 or not self._can_write(matches[0],uid,isbot):raise ChannelDenied('Channel permission unavailable')
        return title

    def _claim(self):
        with self.store.transaction() as s:
            row=s.scalar(select(ChannelShareIntent).where(ChannelShareIntent.state.in_(CLAIMS))
                .order_by(ChannelShareIntent.created_at,ChannelShareIntent.id).limit(1))
            if row is None:return None
            state=CLAIMS[row.state];revision=row.revision+1
            if s.scalar(update(ChannelShareIntent).where(ChannelShareIntent.id==row.id,ChannelShareIntent.state==row.state,
                ChannelShareIntent.revision==row.revision).values(state=state,revision=revision,updated_at=now()).returning(ChannelShareIntent.id)) is None:return 'busy'
            return row.id,state,revision

    def _current(self,s,claim):
        ident,state,rev=claim
        row=s.scalar(select(ChannelShareIntent).where(ChannelShareIntent.id==ident,ChannelShareIntent.state==state,
            ChannelShareIntent.revision==rev).with_for_update())
        if row is None or expired(row):raise ChannelDenied('Expired or stale intent')
        user=s.get(User,row.actor_id)
        if user is None or user.is_blocked:raise ChannelDenied('Actor unavailable')
        item,_=self.service.source(s,user.id,row.source_job_id,row.source_key)
        if row.target_chat_id is not None:
            reg=s.get(MaxChannelRegistry,row.target_chat_id,populate_existing=True)
            if reg is None or not reg.active or reg.event_stamp!=row.target_stamp:raise ChannelDenied('Channel membership changed')
        return row,user,item

    def _private_reply(self,s,row,user,payload):
        event_key=hashlib.sha256(f'channel-share:{row.id}:{row.revision}:{row.state}'.encode()).hexdigest()
        self.store.queue_reply(s,event_key,user,payload)

    def _finish(self,claim,state,*,post_mid=None):
        ident,prior,rev=claim
        with self.store.transaction() as s:
            row=s.scalar(select(ChannelShareIntent).where(ChannelShareIntent.id==ident,ChannelShareIntent.state==prior,
                ChannelShareIntent.revision==rev).with_for_update())
            if row is None:return 'busy'
            row.state=state;row.revision+=1;row.updated_at=now();row.confirm_nonce=None;row.choices=[]
            if post_mid:row.post_mid=post_mid
            user=s.get(User,row.actor_id)
            if user and not user.is_blocked:self._private_reply(s,row,user,self.service.state_message(row))
        return state

    def drain_once(self):
        if not self.enabled:return 'disabled'
        claim=self._claim()
        if claim is None:return 'idle'
        if claim=='busy':return 'busy'
        _,state,_=claim
        try:
            with self.store.transaction() as s:
                row,user,item=self._current(s,claim)
                actor_max_id=user.max_user_id;target=row.target_chat_id
                candidates=list(s.execute(select(MaxChannelRegistry.chat_id,MaxChannelRegistry.event_stamp)
                    .where(MaxChannelRegistry.active.is_(True)).order_by(MaxChannelRegistry.chat_id).limit(MAX_CHANNELS+1))) if state=='discovering' else []
            bot_id=self._identity()
            if state=='discovering':
                if len(candidates)>MAX_CHANNELS:raise ChannelDenied('Registry exceeds reviewed discovery bound')
                choices=[]
                for chat,stamp in candidates:
                    try:title=self._rights(chat,actor_max_id,bot_id)
                    except (ChannelDenied,httpx.HTTPError):continue
                    choices.append({'chat_id':chat,'stamp':stamp,'title':title})
                with self.store.transaction() as s:
                    row,user,item=self._current(s,claim)
                    allowed=[]
                    for choice in choices:
                        reg=s.get(MaxChannelRegistry,choice['chat_id'],populate_existing=True)
                        if reg and reg.active and reg.event_stamp==choice['stamp']:allowed.append(choice)
                    if not allowed:raise ChannelDenied('No authorized channels')
                    row.state='choose';row.revision+=1;row.updated_at=now();row.choices=allowed
                    rows=[[button(f"{x['title']} · {x['chat_id']}",f'apix:chshare:select:{row.id}:{row.revision}:{i}')] for i,x in enumerate(allowed)]
                    rows.append([button('Отменить',f'apix:chshare:cancel:{row.id}:{row.revision}')])
                    self._private_reply(s,row,user,body('Выберите канал с подтверждёнными правами.',rows,self.service.username,append_app=False))
                return 'choose'
            title=self._rights(target,actor_max_id,bot_id)
            if state=='previewing':
                with self.store.transaction() as s:
                    row,user,item=self._current(s,claim)
                    if title!=row.target_title:raise ChannelDenied('Channel changed')
                    row.payload=self.service.post_payload(item);row.state='ready';row.revision+=1;row.updated_at=now()
                    row.confirm_nonce=secrets.token_hex(16)
                    link_button=row.payload['attachments'][0]['payload']['buttons'][0][0]
                    text=f"Канал: {title} ({target})\n\nПредпросмотр поста со ссылкой и кнопкой (без медиа):\n{row.payload['text']}\n\nКнопка: {link_button['text']}\n{link_button['url']}"
                    rows=[[button('✅ Опубликовать пост',f'apix:chshare:confirm:{row.id}:{row.revision}:{row.confirm_nonce}')],
                        [button('Отменить',f'apix:chshare:cancel:{row.id}:{row.revision}')]]
                    self._private_reply(s,row,user,body(text,rows,self.service.username,append_app=False))
                return 'ready'
            # Rights were read immediately before this final source/actor/
            # registry check. Claim is already committed and is never retried.
            with self.store.transaction() as s:
                row,user,item=self._current(s,claim)
                payload=self.service.post_payload(item)
                if title!=row.target_title or payload!=row.payload:raise ChannelDenied('Preview changed')
        except (ChannelDenied,FeedError,httpx.HTTPError,ValueError):
            return self._finish(claim,'rejected')
        try:
            status,result=self._request('POST','/messages',params={'chat_id':str(target)},json=payload)
            if 200<=status<300 and isinstance(result,dict):
                message=result.get('message')
                if isinstance(message,dict) and isinstance(message.get('recipient'),dict) and isinstance(message.get('body'),dict):
                    recipient=message['recipient'];mid=message['body'].get('mid')
                    if type(recipient.get('chat_id')) is int and recipient['chat_id']==target and recipient.get('chat_type')=='channel' and isinstance(mid,str) and 1<=len(mid)<=256:
                        return self._finish(claim,'sent',post_mid=mid)
            if 400<=status<500 and status not in (408,429):return self._finish(claim,'rejected')
        except (httpx.HTTPError,ValueError):pass
        return self._finish(claim,'unknown')

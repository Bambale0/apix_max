"""Standalone MAX HTTP/API shell. Missing domains fail closed."""
from dataclasses import dataclass
import hmac
import json
import os
from pathlib import Path
import re
from typing import Literal
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from fastapi.responses import Response, JSONResponse, FileResponse
from starlette.background import BackgroundTask
from urllib.parse import quote, unquote, urlsplit
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import defer
from .auth import InvalidLaunch, verify_launch
from .bot import parse_command, reply_payload
from .bot_flow import BotFlow
from .catalog import Catalog, CatalogConflict, CatalogDenied, PriceChange
from .wallet import Wallet, InsufficientCredits, WalletConflict
from .payments import PaymentService, PaymentHub, PaymentQuote, PaymentSubmit, PaymentConflict, PaymentDisabled, PaymentMissing
from .payment_admin import PaymentAdmin, PaymentConfig, PaymentDenied
from .payment_runtime import PaymentRuntime, TbankRuntime
from .lava_refunds import LavaRefundInbox,NoticeError,MAX_BODY
from .tbank_callback import TbankCallbackInbox, CallbackError, MAX_BODY as TBANK_MAX_BODY
from .referrals import ReferralService, PolicyChange, ReferralDenied, ReferralConflict, ReferralError
from .feed_rewards import FeedRewardService,RewardPolicyChange
from .referral_risk import ReferralRiskService,RiskPolicyChange,RiskReview
from .referral_cashout import CashoutService, CashoutQuote, CashoutSubmit, CashoutReview
from .generation import GenerationService, GenerationInput, SubmitInput, GenerationError, GenerationDisabled, GenerationConflict, QuoteChanged, GenerationMissing, Kind
from .repeat import RepeatService, RepeatInput, RepeatSubmit, RepeatMissing
from .feed import FeedService, FeedError, FeedMissing, FeedDisabled
from .trends import TrendService,TrendDraft,TrendChange,TrendRevision,TrendMissing,TrendDenied,TrendConflict
from .library import LibraryService,PromptSubmission,Review,LibraryError,LibraryDenied,LibraryMissing,LibraryDisabled,LibraryConflict
from .media import MediaStore, MediaMissing, MediaError, MediaTemporaryUnavailable, Output, MAX_MEDIA_BYTES, MAX_VIDEO_RESULT_BYTES
from .own_media import OwnMedia
from .pinterest import PinterestService,PinterestInput,PinterestSubmit,preview_info as pinterest_preview_info,MODEL as PINTEREST_MODEL
from .media_upload import MediaUploads,UploadInit,UploadConflict,UploadExpired,UploadQuota,CHUNK_BYTES,MAX_LOCAL_BYTES
from .user_admin import UserAdmin,UserAdminDenied,UserAdminMissing,UserAdminConflict,AccessChange
from .operations_admin import OperationsAdmin,OperationsDenied,OperationsConflict
from .manual_credit import ManualCredit,ManualPreview,ManualConfirm,ManualDenied,ManualConflict,ManualMissing
from .funding_audit import FundingAudit
from .finance_admin import FinanceAdmin,FinanceDenied,FinanceConflict
from .db import Store, User, MediaObject, profile


@dataclass(frozen=True)
class Settings:
    database_url: str
    bot_token: str
    bot_username: str
    webhook_secret: str
    winter_theme: bool = False

    @classmethod
    def from_env(cls):
        return cls(os.environ["APIX_MAX_DATABASE_URL"], os.environ["MAX_BOT_TOKEN"],
                   os.environ["MAX_BOT_USERNAME"], os.environ["MAX_WEBHOOK_SECRET"],
                   os.environ.get("APIX_MAX_WINTER_THEME", "0") == "1")

    def __post_init__(self):
        if not self.bot_token or not self.webhook_secret or self.bot_token == self.webhook_secret:
            raise ValueError("Distinct MAX bot token and webhook secret are required")
        if not re.fullmatch(r"[A-Za-z0-9_]{3,64}", self.bot_username):
            raise ValueError("Invalid MAX bot username")


class Language(BaseModel):
    language: Literal["ru", "en"]


def create_app(settings: Settings | None = None, store: Store | None = None, *, generation_enabled: bool = False, publication_enabled: bool = False, repeat_enabled: bool = False, library_enabled: bool = False, trends_enabled: bool = False, bot_flows_enabled: bool = False, bot_media_enabled: bool = False, bot_delivery_enabled: bool = False, payments_enabled: bool | None = None, payment_merchant_ref: str | None = None, payment_admin_enabled: bool | None = None, payment_checkout_hosts: frozenset[str] | None = None, tbank_runtime: TbankRuntime | None = None, tbank_callback_runtime: TbankRuntime | None = None, referrals_enabled: bool | None = None, referral_commissions_enabled: bool | None = None, referral_admin_enabled: bool | None = None, referral_cashouts_enabled: bool = False, referral_review_enabled: bool | None = None, lava_refund_inbox: LavaRefundInbox | None = None, feed_reward_admission_enabled: bool = False, referral_risk_enabled: bool | None = None, referral_risk_review_enabled: bool | None = None, user_admin_enabled:bool|None=None, operations_admin_enabled:bool|None=None, manual_credit_test_enabled:bool=False, finance_admin_enabled:bool|None=None, synthetic_model_catalog:bool=False, test_model_preview_enabled:bool=False, pinterest_enabled:bool=False, pinterest_private_recipe:str|None=None, native_card_previews_enabled:bool=False, preview_reference_hosts:tuple=(), preprod_context=None, channel_share_enabled:bool=False, canonical_client=None,canonical_pilot_owner=None,canonical_payment_client=None,canonical_payment_owner=None,canonical_preview_client=None,canonical_preview_owner=None,canonical_preview_all=False) -> FastAPI:
    from .canonical_client import enabled as canonical_enabled,CanonicalClient,Config
    from .canonical_preview import preview_configuration, mount_owner_read_preview, shared_feed_reply, shared_feed_command
    preview_requested=os.environ.get('APIX_MAX_CANONICAL_PREVIEW_ENABLED')=='1' or canonical_preview_client is not None or canonical_preview_owner is not None or canonical_preview_all
    if preview_requested and (canonical_client is not None or canonical_enabled()):raise ValueError('Canonical preview must not switch independent runtime')
    from .canonical_checkout import CANONICAL_PAYMENT_LIVE_VERIFIED
    from .canonical_payment_demo import demo_requested,DemoPaymentConfig
    payment_demo=demo_requested(os.environ)
    if os.environ.get('APIX_MAX_CANONICAL_VIDEO_REF_PILOT_ENABLED')=='1' and canonical_client is None and not canonical_enabled():raise ValueError('Canonical video reference requires canonical read mode')
    if payment_demo and (canonical_payment_client is not None or canonical_payment_owner is not None):raise ValueError("DEMO payment cannot use synthetic injection")
    if payment_demo and not canonical_enabled():raise ValueError("DEMO payment requires explicit canonical read mode")
    if os.environ.get('APIX_MAX_CANONICAL_PAYMENT_PILOT_ENABLED')=='1' and not CANONICAL_PAYMENT_LIVE_VERIFIED and canonical_payment_client is None:raise ValueError('Canonical payment live runtime disabled')
    if (canonical_payment_client is None)!=(canonical_payment_owner is None):raise ValueError('Explicit synthetic payment owner and client required')
    if canonical_payment_client is not None and canonical_client is None:raise ValueError('Synthetic payment requires canonical read test client')
    pilot_requested=os.environ.get('APIX_MAX_CANONICAL_NB2_PILOT_ENABLED')=='1' or canonical_pilot_owner is not None
    if pilot_requested and canonical_client is None and not canonical_enabled():raise ValueError('Canonical pilot requires canonical read mode')
    registration_requested=os.environ.get('APIX_MAX_CANONICAL_REGISTRATION_ENABLED')=='1'
    mode_requested=os.environ.get('APIX_MAX_CANONICAL_ACCOUNT_MODE_ENABLED')=='1'
    if (registration_requested or mode_requested) and canonical_client is None and not canonical_enabled():raise ValueError('Canonical registration/account mode requires canonical read mode')
    if canonical_client is not None or canonical_enabled():
        from .canonical_app import create_read_app
        settings = settings or Settings.from_env()
        store = store or Store(settings.database_url)
        owner = preprod_context.owner_max_id if preprod_context is not None else None
        if os.environ.get('MAX_DEDICATED_PREPROD')=='1':
            value=os.environ.get('MAX_PREPROD_OWNER_MAX_ID','')
            if not re.fullmatch(r'[1-9][0-9]{0,18}',value) or not 1<=int(value)<2**63:raise ValueError('Explicit tester identity required')
            if owner is not None and owner!=int(value):raise ValueError('Conflicting owner scope')
            owner=int(value)
        registration_owner=None
        if registration_requested:
            value=os.environ.get('APIX_MAX_CANONICAL_REGISTRATION_OWNER_MAX_ID','')
            if not re.fullmatch(r'[1-9][0-9]{0,18}',value) or not 1<=int(value)<2**63:raise ValueError('Explicit registration pilot owner required')
            registration_owner=int(value)
            if owner is not None and owner!=registration_owner:raise ValueError('Conflicting registration owner scope')
        account_mode_owner=registration_owner
        if mode_requested:
            value=os.environ.get('APIX_MAX_CANONICAL_ACCOUNT_MODE_OWNER_MAX_ID','')
            if not re.fullmatch(r'[1-9][0-9]{0,18}',value) or not 1<=int(value)<2**63:raise ValueError('Explicit account-mode owner required')
            account_mode_owner=int(value)
            if owner is not None and owner!=account_mode_owner:raise ValueError('Conflicting account-mode owner scope')
            if registration_owner is not None and registration_owner!=account_mode_owner:raise ValueError('Conflicting registration/account-mode owner scope')
        if payment_demo:
            demo_config=DemoPaymentConfig.from_env(os.environ,owner,account_mode_owner)
            if canonical_client is not None and canonical_client.config!=demo_config.canonical:raise ValueError('Conflicting DEMO canonical configuration')
            canonical_payment_client=demo_config.client()
            canonical_payment_owner=demo_config.owner
        elif canonical_payment_client is not None:
            if store.engine.dialect.name!='sqlite' or type(canonical_payment_owner) is not int or not 1<=canonical_payment_owner<2**63:raise ValueError('Synthetic payment requires isolated SQLite owner')
            if owner is not None and owner!=canonical_payment_owner:raise ValueError('Conflicting payment owner scope')
        if pilot_requested:
            from .canonical_pilot_client import CanonicalPilotClient
            value=canonical_pilot_owner if canonical_pilot_owner is not None else os.environ.get('APIX_MAX_CANONICAL_NB2_OWNER_MAX_ID','')
            if not re.fullmatch(r'[1-9][0-9]{0,18}',str(value)) or not 1<=int(value)<2**63:raise ValueError('Explicit NB2 pilot owner required')
            pilot_owner=int(value)
            if owner is not None and owner!=pilot_owner:raise ValueError('Conflicting pilot owner scope')
            return create_read_app(settings,store,canonical_client or CanonicalPilotClient(Config.from_env(os.environ)),owner,pilot_owner,canonical_payment_client,canonical_payment_owner,registration_owner=registration_owner,account_mode_owner=account_mode_owner,payment_demo=payment_demo)
        return create_read_app(settings,store,canonical_client or CanonicalClient(Config.from_env(os.environ)),owner,None,canonical_payment_client,canonical_payment_owner,registration_owner=registration_owner,account_mode_owner=account_mode_owner,payment_demo=payment_demo)
    if channel_share_enabled and (not synthetic_model_catalog or not publication_enabled or not bot_flows_enabled or settings is None or store is None or store.engine.dialect.name!="sqlite"):
        raise ValueError("Channel posting is verified only in explicit synthetic local tests")
    if native_card_previews_enabled and (not bot_flows_enabled or settings is None or store is None or store.engine.dialect.name!="sqlite"):
        raise ValueError("Native card previews require an explicit isolated MAX runtime")
    if pinterest_enabled and (not generation_enabled or not synthetic_model_catalog or settings is None or store is None or store.engine.dialect.name!="sqlite"):
        raise ValueError("Pinterest admission is verified only in explicit synthetic local tests")
    if test_model_preview_enabled and (not bot_flows_enabled or generation_enabled or bot_media_enabled or synthetic_model_catalog or settings is None or store is None or store.engine.dialect.name!="sqlite"):
        raise ValueError("Model preview requires an isolated, non-billable SQLite test runtime")
    if preprod_context is not None:
        from .preprod_runtime import Preprod
        if not isinstance(preprod_context,Preprod) or not generation_enabled or test_model_preview_enabled or settings is None or store is None or store.engine.dialect.name!="sqlite":raise ValueError("Invalid isolated preproduction context")
    if preview_reference_hosts and not (test_model_preview_enabled or preprod_context):raise ValueError("Reference preview requires isolated runtime")
    if manual_credit_test_enabled and (settings is None or store is None):raise ValueError("Manual credit requires explicit synthetic test settings/store")
    if synthetic_model_catalog and (settings is None or store is None or store.engine.dialect.name!="sqlite"):
        raise ValueError("Synthetic model catalog requires explicit local SQLite test settings/store")
    settings = settings or Settings.from_env()
    store = store or Store(settings.database_url)
    preview_owner,preview_client=preview_configuration(store,preprod_context,canonical_preview_client,canonical_preview_owner,all_requested=canonical_preview_all) if preview_requested else (None,None)
    shared_feed_all=preview_client is not None and preview_owner is None
    from .model_policy import NeironychOnly
    store.model_policy=None if synthetic_model_catalog else NeironychOnly()
    catalog = Catalog(store,preprod_context=preprod_context)
    # No environment flag or live factory can activate manual credit admission.
    manual_credit=ManualCredit(store,enabled=manual_credit_test_enabled,preprod_owner_id=preprod_context.owner_id if preprod_context else None)
    user_admin=UserAdmin(store,enabled=(os.environ.get("MAX_USER_ADMIN_ENABLED")=="1") if user_admin_enabled is None else user_admin_enabled)
    operations=OperationsAdmin(store,enabled=(os.environ.get("MAX_OPERATIONS_ADMIN_ENABLED")=="1") if operations_admin_enabled is None else operations_admin_enabled)
    finance=FinanceAdmin(store,enabled=(os.environ.get("MAX_FINANCE_ADMIN_ENABLED")=="1") if finance_admin_enabled is None else finance_admin_enabled)
    wallet = Wallet(store)
    if referrals_enabled is None:referrals_enabled=os.environ.get("MAX_REFERRAL_ATTRIBUTION_ENABLED")=="1"
    if referral_commissions_enabled is None:
        # Keep real accrual unavailable until provider refund and withdrawal accounting ship.
        # Explicit constructor injection is used for disposable synthetic tests only.
        referral_commissions_enabled=False
    if referral_admin_enabled is None:referral_admin_enabled=os.environ.get("MAX_REFERRAL_ADMIN_ENABLED")=="1"
    if referral_risk_enabled is None:referral_risk_enabled=os.environ.get("MAX_REFERRAL_RISK_REVIEWED")=="1" and os.environ.get("MAX_REFERRAL_RISK_DETECTOR_ENABLED")=="1"
    if referral_risk_review_enabled is None:referral_risk_review_enabled=os.environ.get("MAX_REFERRAL_RISK_REVIEW_ENABLED")=="1"
    risk_service=ReferralRiskService(store,detector_enabled=referral_risk_enabled,admin_enabled=referral_admin_enabled,review_enabled=referral_risk_review_enabled)
    referral_commissions_enabled=bool(referrals_enabled and referral_commissions_enabled)
    referrals=ReferralService(store,enabled=referrals_enabled,commissions_enabled=referral_commissions_enabled,
        admin_enabled=referral_admin_enabled,username=settings.bot_username)
    if referral_review_enabled is None:referral_review_enabled=os.environ.get("MAX_REFERRAL_REVIEW_ENABLED")=="1"
    cashouts=CashoutService(store,enabled=bool(referrals_enabled and referral_cashouts_enabled),review_enabled=referral_review_enabled)
    payment_runtime=PaymentRuntime.from_env(os.environ)
    if payments_enabled is None:
        payments_enabled=payment_runtime.admission_enabled
        payment_merchant_ref=payment_runtime.merchant_ref
        payment_checkout_hosts=payment_runtime.checkout_hosts
    if payment_admin_enabled is None:payment_admin_enabled=payment_runtime.admin_enabled
    lava_payments=PaymentService(store,enabled=payments_enabled,merchant_ref=payment_merchant_ref,checkout_hosts=payment_checkout_hosts,referral_commissions_enabled=referral_commissions_enabled)
    tbank_runtime=tbank_runtime or TbankRuntime.from_env(os.environ)
    tbank_payments=PaymentService(store,enabled=tbank_runtime.admission_enabled,merchant_ref=tbank_runtime.merchant_ref,
        checkout_hosts=tbank_runtime.checkout_hosts,provider="tbank",provider_context=tbank_runtime.context,referral_commissions_enabled=referral_commissions_enabled)
    payments=PaymentHub(store,[lava_payments,tbank_payments])
    payment_admin=PaymentAdmin(store,enabled=payment_admin_enabled,merchant_ref=payment_merchant_ref,allow_activation=bool(payments_enabled))
    tbank_admin=PaymentAdmin(store,enabled=tbank_runtime.admin_enabled,merchant_ref=tbank_runtime.merchant_ref,
        allow_activation=tbank_runtime.admission_enabled,provider="tbank")
    generations = GenerationService(store, enabled=generation_enabled,route_scope=preprod_context.runtime.scope if preprod_context else None,owner_scope=preprod_context.owner_id if preprod_context else None)
    from .db import CatalogAdmin,UserAdminRole,OperationsAdminRole,ManualCreditAdminRole,FinanceAdminRole
    bot_admin_roles=(CatalogAdmin,)+tuple(role for service,role in (
        (user_admin,UserAdminRole),(operations,OperationsAdminRole),(manual_credit,ManualCreditAdminRole),(finance,FinanceAdminRole)) if service.enabled)
    media = MediaStore(store)
    uploads=MediaUploads(store,max_bytes=int(os.environ.get("MAX_MEDIA_RESUMABLE_MAX_BYTES",str(media.max_bytes))))
    own_media=OwnMedia(store)
    feed = FeedService(store,enabled=publication_enabled,repeat_enabled=repeat_enabled and generation_enabled)
    # Real reward admission stays closed until funding and anti-fraud review.
    reward_service=FeedRewardService(store,admission_enabled=feed_reward_admission_enabled,admin_enabled=referral_admin_enabled)
    repeats = RepeatService(store,generations,enabled=repeat_enabled and publication_enabled,reward_admission_enabled=feed_reward_admission_enabled)
    library = LibraryService(store,enabled=library_enabled)
    trends = TrendService(store,generations,enabled=trends_enabled)
    from .native_content import NativeContent
    content=NativeContent(settings.bot_username,feed,trends,library,previews_enabled=native_card_previews_enabled,canonical_preview_owner=preview_owner)
    from .channel_share import ChannelShare
    channel_share=ChannelShare(store,feed,settings.bot_username,enabled=channel_share_enabled)
    content.channel_share=channel_share
    pinterest= PinterestService(store,generations,enabled=pinterest_enabled,private_recipe=pinterest_private_recipe)
    from .native_admin import NativeAdmin
    from .db import PromptModerator,TrendManager,PaymentAdminRole
    if preprod_context or synthetic_model_catalog:
        if trends.enabled:bot_admin_roles=bot_admin_roles+(TrendManager,)
        if tbank_admin.enabled:bot_admin_roles=bot_admin_roles+(PaymentAdminRole,)
    if library.enabled:bot_admin_roles=bot_admin_roles+(PromptModerator,)
    admin_panel=NativeAdmin(store,settings.bot_username,manual_credit,operations,finance,user_admin,catalog=catalog,library=library)
    bot_flow=BotFlow(store,generations,settings.bot_username,media_enabled=bot_media_enabled and bot_flows_enabled,delivery_enabled=bot_delivery_enabled and bot_flows_enabled,payments=payments,referrals=referrals,cashouts=cashouts,admin_roles=bot_admin_roles,model_preview_enabled=test_model_preview_enabled,content=content,preview_reference_hosts=preview_reference_hosts,native_paid_enabled=bool(preprod_context),admin_panel=admin_panel)
    from .native_repeat import NativeRepeat
    bot_flow.native_repeat=NativeRepeat(repeats,trends)
    bot_flow.channel_share=channel_share
    from .native_manager import NativeManager
    bot_flow.native_manager=admin_panel.management=NativeManager(trends,tbank_admin,owner_id=preprod_context.owner_id if preprod_context else None,synthetic=synthetic_model_catalog)
    if test_model_preview_enabled:
        from .model_preview import media_preview_shapes
        preview_profiles = media_preview_shapes(bot_flow.previews)
        pinterest_spec=next((sp for row,sp in bot_flow.previews if row.key==PINTEREST_MODEL),None)
        pinterest_preview=pinterest_preview_info(pinterest_spec) if pinterest_spec else None
        bot_flow.pinterest_preview=pinterest_preview if pinterest_preview and pinterest_preview['preview_only'] else None
    else:
        preview_profiles = None
        pinterest_preview = None
    app = FastAPI(title="APIX MAX", docs_url=None, redoc_url=None, openapi_url=None)
    if preview_client is not None:mount_owner_read_preview(app,settings,store,preview_client,preview_owner)

    if lava_refund_inbox is None:
        lava_refund_inbox=LavaRefundInbox(store,merchant_ref=payment_runtime.merchant_ref,
            secret=os.environ.get("MAX_PAYMENT_LAVA_REFUND_WEBHOOK_SECRET",""),enabled=bool(payment_runtime.merchant_ref and
            os.environ.get("MAX_PAYMENT_LAVA_REVIEWED")=="1" and os.environ.get("MAX_PAYMENT_LAVA_REFUND_REVIEWED")=="1" and os.environ.get("MAX_PAYMENT_LAVA_REFUND_WEBHOOK_ENABLED")=="1"))
    @app.post("/api/max-payments/lava/refund-events")
    async def lava_refund_events(request: Request):
        if not lava_refund_inbox.enabled:raise HTTPException(404,"Not found")
        body=bytearray()
        async for part in request.stream():
            body.extend(part)
            if len(body)>MAX_BODY:raise HTTPException(413,"Request too large")
        try:
            await run_in_threadpool(lava_refund_inbox.receive,bytes(body),request.headers.get("Lava-Signature",""),
                request.headers.get("Lava-Event-Id",""),request.headers.get("Lava-Event-Type",""))
        except NoticeError:raise HTTPException(400,"Unverified event") from None
        return Response(status_code=204)

    tbank_callback = TbankCallbackInbox(store, runtime=tbank_callback_runtime or tbank_runtime,
        password=os.environ.get("MAX_PAYMENT_TBANK_WEBHOOK_PASSWORD", ""),
        enabled=os.environ.get("MAX_PAYMENT_TBANK_WEBHOOK_ENABLED") == "1")

    @app.post("/api/v1/max-payments/tbank/events")
    async def tbank_events(request: Request):
        if not tbank_callback.enabled:
            raise HTTPException(404, "Not found")
        body = bytearray()
        async for part in request.stream():
            body.extend(part)
            if len(body) > TBANK_MAX_BODY:
                raise HTTPException(413, "Request too large")
        try:
            await run_in_threadpool(tbank_callback.receive, bytes(body))
        except CallbackError:
            raise HTTPException(400, "Unverified event") from None
        return Response(content="OK", media_type="text/plain", status_code=200)

    @app.middleware("http")
    async def no_cache(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def current_user(request: Request, x_max_init_data: str = Header(default="", alias="X-Max-Init-Data")) -> User:
        try:
            identity = verify_launch(x_max_init_data, settings.bot_token)
        except InvalidLaunch:
            raise HTTPException(401, "Откройте приложение через MAX") from None
        # General shared-feed browsing does not expand the paid preprod owner scope.
        if preprod_context and identity.max_user_id!=preprod_context.owner_max_id and not (shared_feed_all and request.method=="GET" and request.url.path=="/api/v1/me"):
            raise HTTPException(403,"Доступ ограничен")
        with store.transaction() as session:
            user = store.get_or_create(session, identity,referral_enabled=referrals_enabled,referral_risk_enabled=referral_risk_enabled)
            if user.is_blocked:
                raise HTTPException(403, "Доступ ограничен")
            return user

    @app.get("/health")
    @app.get("/api/v1/health")
    def health():
        with store.engine.connect() as connection:
            connection.exec_driver_sql("SELECT 1")
        return {"status": "ok", "platform": "max", "stage": "foundation"}

    @app.get("/api/v1/auth/config")
    def auth_config():
        return {"bot_username": settings.bot_username, "platform": "max"}

    @app.get("/api/v1/theme/winter")
    def winter_theme():
        return {"enabled": settings.winter_theme}

    @app.get("/api/v1/me")
    def me(user: User = Depends(current_user)):
        return {**profile(user),**({"canonical_feed_shared":True} if shared_feed_all else {"canonical_feed_preview":True} if preview_owner==user.max_user_id else {}),**({"preprod_owner":True} if preprod_context and user.max_user_id==preprod_context.owner_max_id else {}),**({"test_model_previews":preview_profiles,"pinterest_preview":bool(pinterest_preview and pinterest_preview["preview_only"])} if preview_profiles is not None else {}),"catalog_admin":catalog.granted(user.id),"user_admin":user_admin.granted(user.id),"operations_admin":operations.granted(user.id),"finance_admin":finance.granted(user.id),"manual_credit_admin":manual_credit.granted(user.id),"prompt_moderator":library.moderator(user.id),"native_library_enabled":library_enabled,"trend_manager":trends.manager(user.id),"native_trends_enabled":trends_enabled,"payment_admin":payment_admin.granted(user.id),"tbank_payment_admin":tbank_admin.granted(user.id),"native_referrals_enabled":referrals_enabled,"referral_admin":referrals.granted(user.id),"referral_cashouts_enabled":cashouts.enabled,"referral_payout_reviewer":cashouts.granted(user.id),"referral_risk_reviewer":risk_service.granted(user.id)}

    def user_admin_call(fn,*args):
        try:return fn(*args)
        except UserAdminDenied as exc:raise HTTPException(403,str(exc)) from None
        except UserAdminMissing as exc:raise HTTPException(404,str(exc)) from None
        except UserAdminConflict as exc:raise HTTPException(409,str(exc)) from None

    def manual_call(fn,*args):
        try:return fn(*args)
        except ManualDenied as exc:raise HTTPException(403,str(exc)) from None
        except ManualConflict as exc:raise HTTPException(409,str(exc)) from None
        except ManualMissing as exc:raise HTTPException(404,str(exc)) from None

    @app.post("/api/v1/max-admin/manual-credits/preview")
    def manual_preview(body:ManualPreview,user:User=Depends(current_user)):
        return manual_call(manual_credit.preview,user.id,body)

    @app.get("/api/v1/max-admin/manual-credits/by-request/{key}")
    def manual_by_request(key:str,user:User=Depends(current_user)):
        return manual_call(manual_credit.by_request,user.id,key)

    @app.get("/api/v1/max-admin/manual-credits/{iid}")
    def manual_status(iid:str,user:User=Depends(current_user)):
        return manual_call(manual_credit.status,user.id,iid)

    @app.post("/api/v1/max-admin/manual-credits/{iid}/confirm")
    def manual_confirm(iid:str,body:ManualConfirm,user:User=Depends(current_user)):
        return manual_call(manual_credit.apply,user.id,iid,body)

    @app.get("/api/v1/max-admin/manual-credits")
    def manual_history(limit:int=Query(default=50,ge=1,le=100),user:User=Depends(current_user)):
        return manual_call(manual_credit.history,user.id,limit)

    @app.get("/api/v1/max-admin/finance")
    def admin_finance(days:int=Query(default=1,ge=1,le=30),user:User=Depends(current_user)):
        try:return finance.report(user.id,days)
        except FinanceDenied as exc:raise HTTPException(403,str(exc)) from None
        except FinanceConflict as exc:raise HTTPException(422,str(exc)) from None

    @app.get("/api/v1/max-admin/operations/overview")
    def admin_operations_overview(user:User=Depends(current_user)):
        try:return operations.overview(user.id)
        except OperationsDenied as exc:raise HTTPException(403,str(exc)) from None

    @app.get("/api/v1/max-admin/operations/jobs/{job_id}/funding")
    def admin_funding_shadow(job_id:int,user:User=Depends(current_user)):
        try:return FundingAudit(store,enabled=operations.enabled).audit(user.id,job_id)
        except OperationsDenied as exc:raise HTTPException(403,str(exc)) from None
        except OperationsConflict as exc:raise HTTPException(422,str(exc)) from None

    @app.get("/api/v1/max-admin/operations/jobs")
    def admin_operations_jobs(status:str|None=Query(default=None,max_length=24),kind:str|None=Query(default=None,max_length=16),model:str|None=Query(default=None,max_length=128),job_id:int|None=Query(default=None,ge=1,le=2**31-1),before:int|None=Query(default=None,ge=1,le=2**31-1),limit:int=Query(default=30,ge=1,le=100),user:User=Depends(current_user)):
        try:return operations.listing(user.id,status=status,kind=kind,model=model,job_id=job_id,before=before,limit=limit)
        except OperationsDenied as exc:raise HTTPException(403,str(exc)) from None
        except OperationsConflict as exc:raise HTTPException(422,str(exc)) from None

    @app.get("/api/v1/max-admin/users")
    def admin_users(q:str=Query(default="",max_length=128),before:int|None=Query(default=None,ge=1,le=2**31-1),limit:int=Query(default=30,ge=1,le=100),user:User=Depends(current_user)):
        return user_admin_call(user_admin.listing,user.id,q,before,limit)

    @app.patch("/api/v1/max-admin/users/{target}/access")
    def admin_access(target:int,body:AccessChange,user:User=Depends(current_user)):
        return user_admin_call(user_admin.change,user.id,target,body)

    @app.get("/api/v1/max-admin/users/{target}/audit")
    def admin_access_audit(target:int,limit:int=Query(default=50,ge=1,le=100),user:User=Depends(current_user)):
        return user_admin_call(user_admin.audit,user.id,target,limit)

    @app.put("/api/v1/settings/language")
    @app.post("/api/v1/settings/language")
    def language(data: Language, user: User = Depends(current_user)):
        with store.transaction() as session:
            account = session.scalar(select(User).where(User.id == user.id))
            if account is None or account.is_blocked:
                raise HTTPException(403, "Доступ ограничен")
            account.language = data.language
        return {"language": data.language}

    @app.get("/api/v1/studio/preview")
    def studio_preview(_user: User = Depends(current_user)):
        return {"allowed": True, "ui_version": 3}

    @app.get("/api/v1/capabilities")
    def capabilities(_user: User = Depends(current_user)):
        return {"platform": "max", "generation": generation_enabled, "payments": bool(payments.plans()),
                "feed_publication": publication_enabled, "prompt_library":library_enabled,"trends":trends_enabled, "notifications": False}

    @app.get("/api/v1/wallet/ledger")
    def user_ledger(limit: int = Query(default=100, ge=1, le=100), user: User = Depends(current_user)):
        return {"balance_minor": wallet.balance(user.id), "entries": wallet.entries(user.id, limit), "credit_debt_minor":user.credit_debt_minor,"debt_entries":wallet.debt_entries(user.id,limit)}

    @app.get("/api/v1/public/models")
    def public_model_summary():
        return catalog.summary()

    @app.get("/api/v1/catalog")
    def reference_catalog(_user: User = Depends(current_user)):
        return {"cards": catalog.summary(), "variants": catalog.reference(generation_enabled=generation_enabled), "generation_enabled": generation_enabled}

    @app.get("/api/v1/max-admin/catalog")
    def admin_catalog(user: User = Depends(current_user)):
        try:
            return catalog.admin_list(user.id)
        except CatalogDenied:
            raise HTTPException(403, "Доступ ограничен") from None

    @app.patch("/api/v1/max-admin/catalog/{model_key:path}")
    def admin_price(model_key: str, change: PriceChange, user: User = Depends(current_user)):
        try:
            return catalog.change_price(user.id, model_key, change)
        except CatalogDenied:
            raise HTTPException(403, "Доступ ограничен") from None
        except CatalogConflict:
            raise HTTPException(409, "Каталог изменился. Обновите данные") from None

    @app.get("/api/v1/services/pinterest")
    def pinterest_info(_user: User=Depends(current_user)):
        if pinterest_preview and pinterest_preview['preview_only']:return pinterest_preview
        if not pinterest.enabled:raise HTTPException(404,"Pinterest пока недоступен")
        try:
            with store.transaction() as s:return pinterest.info(s)
        except GenerationDisabled as exc:raise HTTPException(503,str(exc)) from None

    @app.post("/api/v1/services/pinterest/quote")
    def pinterest_quote(data:PinterestInput,user:User=Depends(current_user)):
        try:
            q=pinterest.quote(user.id,data)
            return {"quote_revision":q.revision,"cost_minor":q.cost_minor,"cost_credits":q.cost_minor/100,"can_run":q.balance_minor>=q.cost_minor}
        except GenerationDisabled as exc:raise HTTPException(503,str(exc)) from None
        except GenerationError as exc:raise HTTPException(422,str(exc)) from None

    @app.post("/api/v1/services/pinterest/run",status_code=202)
    def pinterest_run(data:PinterestSubmit,user:User=Depends(current_user)):
        try:return {"ok":True,"task":pinterest.run(user.id,data)}
        except GenerationDisabled as exc:raise HTTPException(503,str(exc)) from None
        except (GenerationConflict,WalletConflict) as exc:raise HTTPException(409,str(exc)) from None
        except InsufficientCredits:raise HTTPException(402,"Недостаточно кредитов") from None
        except (GenerationError,ValueError) as exc:raise HTTPException(422,str(exc)) from None

    @app.get("/api/v1/models/{kind}")
    def models(kind: Literal["image", "video", "music", "analysis", "assistant"], _user: User = Depends(current_user)):
        # Catalog configuration is isolated; generation remains disabled until provider and ledger exist.
        return store.catalog(kind) if generation_enabled else []

    @app.get("/api/v1/history")
    def history(limit: int = Query(default=100, ge=1, le=100), offset: int = Query(default=0, ge=0, le=100000), user: User = Depends(current_user)):
        return library.enrich(user.id,feed.enrich(user.id,generations.history(user.id, limit, offset)))

    @app.get("/api/v1/generations/{job_id}")
    def get_generation(job_id: int, user: User = Depends(current_user)):
        try: return library.enrich(user.id,feed.enrich(user.id,[generations.get(user.id, job_id)]))[0]
        except GenerationMissing: raise HTTPException(404, "Задача не найдена") from None

    @app.get("/api/v1/generations/{job_id}/own-recipe")
    def own_recipe(job_id:int,user:User=Depends(current_user)):
        try:return own_media.recipe(user.id,job_id)
        except GenerationMissing:raise HTTPException(404,"Рецепт недоступен") from None

    @app.post("/api/v1/generations/{job_id}/clone-reference",status_code=201)
    def clone_result_reference(job_id:int,index:int=Query(default=0,ge=0,le=3),user:User=Depends(current_user)):
        if not generation_enabled:raise HTTPException(503,"Импорт пока недоступен")
        try:return own_media.clone_result(user.id,job_id,index)
        except (GenerationMissing,MediaMissing):raise HTTPException(404,"Результат не найден") from None
        except MediaError:raise HTTPException(422,"Файл недоступен") from None

    @app.get("/api/v1/generation-intents/{request_key}")
    def lookup_generation(request_key:str,user:User=Depends(current_user)):
        try:return library.enrich(user.id,feed.enrich(user.id,[generations.by_request(user.id,request_key)]))[0]
        except (GenerationMissing,ValueError):raise HTTPException(404,"Задача не найдена") from None

    @app.post("/api/v1/generate/{kind}/quote")
    def generation_quote(kind: Kind, data: GenerationInput, user: User = Depends(current_user)):
        try:
            value=generations.quote(user.id,kind,data)
            return {"quote_revision":value.revision,"cost_minor":value.cost_minor,
                    "cost_credits":value.cost_minor/100,"balance_credits":value.balance_minor/100,
                    "can_run":value.balance_minor>=value.cost_minor,"billable_duration_us":value.billable_duration_us}
        except GenerationDisabled as exc:raise HTTPException(503,str(exc)) from None
        except GenerationError as exc:raise HTTPException(422,str(exc)) from None

    @app.post("/api/v1/generate/{kind}", status_code=202)
    def generation_submit(kind: Kind,data:SubmitInput,user:User=Depends(current_user)):
        def not_admitted(status,code,message):
            return JSONResponse(status_code=status,content={"error":{"code":code,"message":message,"details":{"admission":"not_admitted"}}})
        try: return generations.submit(user.id,kind,data)
        except GenerationDisabled as exc:return not_admitted(503,"generation_disabled",str(exc))
        except QuoteChanged as exc:return not_admitted(409,"quote_changed",str(exc))
        except InsufficientCredits:return not_admitted(402,"insufficient_credits","Недостаточно кредитов")
        except (GenerationConflict, WalletConflict):raise HTTPException(409,"Задача или цена изменилась") from None
        except GenerationError as exc:return not_admitted(422,"invalid_generation",str(exc))
        except ValueError as exc:raise HTTPException(422,str(exc)) from None

    @app.put("/api/v1/media/reference", status_code=201)
    async def upload_reference(request:Request, x_file_name:str=Header(default="", alias="X-File-Name"),user:User=Depends(current_user)):
        if not generation_enabled: raise HTTPException(503,"Загрузка пока недоступна")
        data=bytearray()
        async for part in request.stream():
            if len(data)+len(part)>media.max_bytes:raise HTTPException(413,"Файл слишком большой")
            data.extend(part)
        try:
            output=Output(bytes(data),unquote(x_file_name),request.headers.get('Content-Type','application/octet-stream').split(';',1)[0])
            return await run_in_threadpool(media.create_reference,user.id,output)
        except MediaError as exc:raise HTTPException(422,str(exc)) from None

    def upload_call(fn,*args):
        if not generation_enabled:raise HTTPException(503,"Загрузка пока недоступна")
        try:return fn(*args)
        except MediaMissing:raise HTTPException(404,"Загрузка не найдена") from None
        except UploadExpired as exc:raise HTTPException(410,str(exc)) from None
        except UploadQuota as exc:raise HTTPException(429,str(exc)) from None
        except UploadConflict as exc:raise HTTPException(409,str(exc)) from None
        except MediaError as exc:raise HTTPException(422,str(exc)) from None

    @app.get("/api/v1/media-uploads/policy")
    def resumable_policy(user:User=Depends(current_user)):
        if not generation_enabled:raise HTTPException(503,"Загрузка пока недоступна")
        return {"max_bytes":uploads.max_bytes,"raw_max_bytes":media.max_bytes,"chunk_bytes":CHUNK_BYTES}

    @app.post("/api/v1/media-uploads")
    def start_upload(body:UploadInit,user:User=Depends(current_user)):
        return upload_call(uploads.start,user.id,body)

    @app.get("/api/v1/media-uploads/{sid}")
    def upload_status(sid:str,user:User=Depends(current_user)):
        return upload_call(uploads.status,user.id,sid)

    @app.put("/api/v1/media-uploads/{sid}/chunks/{index}")
    async def upload_chunk(sid:str,index:int,request:Request,x_chunk_sha256:str=Header(default="",alias="X-Chunk-SHA256"),user:User=Depends(current_user)):
        if not generation_enabled:raise HTTPException(503,"Загрузка пока недоступна")
        data=bytearray()
        async for part in request.stream():
            if len(data)+len(part)>CHUNK_BYTES:raise HTTPException(413,"Часть слишком большая")
            data.extend(part)
        return await run_in_threadpool(upload_call,uploads.put,user.id,sid,index,x_chunk_sha256,bytes(data))

    @app.post("/api/v1/media-uploads/{sid}/finalize")
    def finalize_upload(sid:str,user:User=Depends(current_user)):
        return upload_call(uploads.finalize,user.id,sid)

    def download_response(user_id,media_id,purpose=None):
        # Never render an untrusted uploaded document inline. Owner-checked
        # small media keep the original response; large SQLite BLOBs spill
        # privately and close before streaming so a slow client cannot hold
        # open a DB transaction or force a full file into API memory.
        if not isinstance(media_id,str) or len(media_id)!=36:raise MediaMissing('Файл не найден')
        with store.transaction() as s:
            q=select(MediaObject).options(defer(MediaObject.data)).where(MediaObject.id==media_id,MediaObject.user_id==user_id)
            if purpose is not None:q=q.where(MediaObject.purpose==purpose)
            row=s.scalar(q)
            if row is None:raise MediaMissing('Файл не найден')
            headers={"Content-Disposition":"attachment; filename*=UTF-8''"+quote(row.filename,safe=''),
                "X-Content-Type-Options":"nosniff","X-Media-Content-Type":row.content_type,"Cache-Control":"private, no-store"}
            if row.size_bytes<=MAX_MEDIA_BYTES or store.engine.dialect.name!='sqlite':
                return Response(content=row.data,media_type="application/octet-stream",headers=headers)
            cap=MAX_VIDEO_RESULT_BYTES if row.purpose=='result' and row.kind=='video' else MAX_LOCAL_BYTES
            try:output=media.export_streamed_in(s,row,user_id,row.purpose,max_bytes=cap)
            except (MediaTemporaryUnavailable,OSError):
                raise HTTPException(503,"Файл пока недоступен. Повторите позже.",headers={"Retry-After":"60"}) from None
            except MediaError:raise HTTPException(409,"Целостность файла не подтверждена") from None
        return FileResponse(output.path,media_type="application/octet-stream",headers=headers,background=BackgroundTask(output.close))

    @app.get("/api/web/upload-media/policy")
    def upload_policy(_user:User=Depends(current_user)):
        if not generation_enabled:raise HTTPException(503,"Загрузка пока недоступна")
        return {"image_max_bytes":media.max_bytes,"image_formats":["jpeg","png","webp","gif","bmp"]}

    @app.post("/api/web/upload-media/check")
    def check_reference(request:Request,data:dict,user:User=Depends(current_user)):
        raw=data.get('url')
        if not isinstance(raw,str) or len(raw)>1024:return {"status":"forbidden"}
        try:parsed=urlsplit(raw)
        except ValueError:return {"status":"forbidden"}
        if parsed.scheme or parsed.netloc:
            if parsed.scheme not in ('http','https') or parsed.netloc!=request.url.netloc:return {"status":"forbidden"}
        match=re.fullmatch(r'/api/v1/media/([0-9a-f-]{36})',parsed.path)
        if not match or parsed.query or parsed.fragment:return {"status":"forbidden"}
        with store.transaction() as session:
            found=session.scalar(select(MediaObject.id).where(MediaObject.id==match.group(1),MediaObject.user_id==user.id,MediaObject.purpose=='reference'))
        return {"status":"available" if found else "missing"}

    @app.get("/api/v1/media/{media_id}")
    def download_media(media_id:str,user:User=Depends(current_user)):
        try:return download_response(user.id,media_id)
        except MediaMissing:raise HTTPException(404,"Файл не найден") from None

    @app.get("/api/web/generations/{job_id}/download")
    def download_generation(job_id:int,index:int=Query(default=0,ge=0,le=3),user:User=Depends(current_user)):
        try:
            job=generations.get(user.id,job_id)
            ids=(job.get('result') or {}).get('media_ids',[])
            if job['status']!='done' or index>=len(ids):raise GenerationMissing('Результат не найден')
            return download_response(user.id,ids[index],'result')
        except (GenerationMissing,MediaMissing):raise HTTPException(404,"Результат не найден") from None

    def feed_call(method,*args):
        try:return method(*args)
        except FeedMissing as exc:raise HTTPException(404,str(exc)) from None
        except FeedDisabled as exc:raise HTTPException(503,str(exc)) from None
        except FeedError as exc:raise HTTPException(422,str(exc)) from None

    @app.get("/api/v1/feed")
    def list_feed(source:Literal["recent","top_day","top"]="recent",limit:int=Query(default=96,ge=1,le=500),offset:int=Query(default=0,ge=0,le=100000),user:User=Depends(current_user)):
        return feed.list(user.id,source,limit,offset=offset)

    @app.get("/api/v1/me/feed")
    def my_feed(limit:int=Query(default=96,ge=1,le=500),offset:int=Query(default=0,ge=0,le=100000),user:User=Depends(current_user)):
        return feed.list(user.id,limit=limit,mine=True,offset=offset)

    @app.get("/api/v1/feed/{job_id}")
    def read_feed(job_id:int,user:User=Depends(current_user)):
        return feed_call(feed.item,user.id,job_id)

    @app.post("/api/web/feed/generations/{job_id}/publish")
    def publish_feed(job_id:int,user:User=Depends(current_user)):
        return feed_call(feed.publish,user.id,job_id)

    @app.post("/api/v1/feed/{job_id}/remove")
    def remove_feed(job_id:int,user:User=Depends(current_user)):
        return feed_call(feed.remove,user.id,job_id)

    @app.post("/api/v1/feed/{job_id}/like")
    def like_feed(job_id:int,user:User=Depends(current_user)):
        return feed_call(feed.like,user.id,job_id)

    @app.get("/api/v1/feed/{job_id}/link")
    def feed_link(job_id:int,user:User=Depends(current_user)):
        feed_call(feed.item,user.id,job_id)
        return {"link":f"https://max.ru/{settings.bot_username}?start=feedview_{job_id}"}

    @app.get("/api/v1/feed/{job_id}/repeat-plan")
    def repeat_plan(job_id:int,_user:User=Depends(current_user)):
        try:return repeats.plan(job_id)
        except RepeatMissing as exc:raise HTTPException(404,str(exc)) from None
        except GenerationDisabled as exc:raise HTTPException(503,str(exc)) from None

    @app.post("/api/v1/feed/{job_id}/repeat-quote")
    def repeat_quote(job_id:int,data:RepeatInput,user:User=Depends(current_user)):
        try:
            value=repeats.quote(user.id,job_id,data)
            return {"quote_revision":value.revision,"cost_minor":value.cost_minor,
                    "cost_credits":value.cost_minor/100,"balance_credits":value.balance_minor/100,
                    "can_run":value.balance_minor>=value.cost_minor}
        except RepeatMissing as exc:raise HTTPException(404,str(exc)) from None
        except GenerationDisabled as exc:raise HTTPException(503,str(exc)) from None
        except GenerationError as exc:raise HTTPException(422,str(exc)) from None

    @app.post("/api/v1/feed/{job_id}/repeat",status_code=202)
    def repeat_submit(job_id:int,data:RepeatSubmit,user:User=Depends(current_user)):
        def not_admitted(status,code,message):
            return JSONResponse(status_code=status,content={"error":{"code":code,"message":message,"details":{"admission":"not_admitted"}}})
        try:return repeats.submit(user.id,job_id,data)
        except RepeatMissing as exc:return not_admitted(404,"repeat_unavailable",str(exc))
        except GenerationDisabled as exc:return not_admitted(503,"generation_disabled",str(exc))
        except QuoteChanged as exc:return not_admitted(409,"quote_changed",str(exc))
        except InsufficientCredits:return not_admitted(402,"insufficient_credits","Недостаточно кредитов")
        except (GenerationConflict,WalletConflict):raise HTTPException(409,"Задача или цена изменилась") from None
        except GenerationError as exc:return not_admitted(422,"invalid_repeat",str(exc))
        except ValueError as exc:raise HTTPException(422,str(exc)) from None

    @app.get("/api/v1/feed-media/{key}/{index}")
    def public_output(key:str,index:int):
        row=feed_call(feed.media_at,key,index)
        return Response(content=row.data,media_type=row.content_type,headers={
            "X-Content-Type-Options":"nosniff","Content-Security-Policy":"default-src 'none'; sandbox",
            "Cache-Control":"no-store","Referrer-Policy":"no-referrer"})

    def library_call(method,*args,**kwargs):
        try:return method(*args,**kwargs)
        except LibraryMissing as exc:raise HTTPException(404,str(exc)) from None
        except LibraryDenied as exc:raise HTTPException(403,str(exc)) from None
        except LibraryDisabled as exc:raise HTTPException(503,str(exc)) from None
        except LibraryConflict as exc:raise HTTPException(409,str(exc)) from None
        except LibraryError as exc:raise HTTPException(422,str(exc)) from None

    @app.get("/api/v1/prompts")
    def list_prompts(source:Literal["catalog","top","popular","collections","tag"]="catalog",
                     page:int=Query(default=1,ge=1,le=10000),limit:int=Query(default=20,ge=1,le=100),
                     category:Literal["","photo","art","business","marketing","other"]|None=None,tag:str|None=Query(default=None,max_length=40),
                     user:User=Depends(current_user)):
        return library.list(user.id,source,page,limit,category,tag)

    @app.get("/api/v1/prompts/my")
    def my_prompts(page:int=Query(default=1,ge=1,le=10000),limit:int=Query(default=20,ge=1,le=100),user:User=Depends(current_user)):
        return library.list(user.id,page=page,limit=limit,mine=True)

    @app.post("/api/v1/prompts",status_code=201)
    @app.post("/api/web/prompts",status_code=201)
    def submit_prompt(data:PromptSubmission,request:Request,user:User=Depends(current_user)):
        cover=None
        if data.preview_url:
            try:parsed=urlsplit(data.preview_url)
            except ValueError:raise HTTPException(422,"Недопустимая обложка") from None
            if (parsed.scheme or parsed.netloc) and (parsed.scheme not in ("http","https") or parsed.netloc!=request.url.netloc):
                raise HTTPException(422,"Загрузите обложку в MAX")
            match=re.fullmatch(r"/api/v1/media/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})",parsed.path)
            if not match or parsed.query or parsed.fragment:raise HTTPException(422,"Недопустимая обложка")
            cover=match.group(1)
        return library_call(library.submit,user.id,data,cover)

    @app.get("/api/v1/prompts/{prompt_id}")
    def prompt_detail(prompt_id:int,user:User=Depends(current_user)):
        return library_call(library.detail,user.id,prompt_id)

    @app.post("/api/v1/prompts/{prompt_id}/like")
    def prompt_like(prompt_id:int,user:User=Depends(current_user)):
        return library_call(library.react,user.id,prompt_id,"like")

    @app.post("/api/v1/prompts/{prompt_id}/use")
    def prompt_use(prompt_id:int,user:User=Depends(current_user)):
        return library_call(library.react,user.id,prompt_id,"use")

    @app.post("/api/v1/prompts/{prompt_id}/deactivate")
    def prompt_deactivate(prompt_id:int,user:User=Depends(current_user)):
        return library_call(library.deactivate,user.id,prompt_id)

    @app.get("/api/v1/prompts/{prompt_id}/link")
    def prompt_link(prompt_id:int,user:User=Depends(current_user)):
        item=library_call(library.detail,user.id,prompt_id)
        if item["status"]!="approved":raise HTTPException(404,"Промпт не опубликован")
        return {"link":f"https://max.ru/{settings.bot_username}?startapp=prompt_{prompt_id}"}

    @app.post("/api/v1/generations/{job_id}/share-library")
    def share_prompt(job_id:int,user:User=Depends(current_user)):
        return library_call(library.from_job,user.id,job_id)

    @app.post("/api/v1/generations/{job_id}/remove-library")
    def remove_prompt(job_id:int,user:User=Depends(current_user)):
        return library_call(library.remove_job,user.id,job_id)

    @app.get("/api/web/admin/prompts")
    def prompt_queue(status:Literal["pending","approved","rejected","deactivated"]="pending",user:User=Depends(current_user)):
        return library_call(library.queue,user.id,status)

    @app.post("/api/web/admin/prompts/{prompt_id}/{action}")
    def prompt_review(prompt_id:int,action:Literal["approve","reject"],data:Review,user:User=Depends(current_user)):
        return library_call(library.review,user.id,prompt_id,action,data)

    @app.get("/api/web/admin/prompts/{prompt_id}/cover")
    def moderation_cover(prompt_id:int,user:User=Depends(current_user)):
        row=library_call(library.moderator_cover,user.id,prompt_id)
        return Response(content=row.data,media_type=row.content_type,headers={"X-Content-Type-Options":"nosniff","Cache-Control":"no-store","Content-Security-Policy":"default-src 'none'; sandbox"})

    @app.get("/api/v1/prompt-cover/{key}")
    def public_prompt_cover(key:str):
        row=library_call(library.cover,key)
        return Response(content=row.data,media_type=row.content_type,headers={"X-Content-Type-Options":"nosniff","Cache-Control":"no-store","Content-Security-Policy":"default-src 'none'; sandbox","Referrer-Policy":"no-referrer"})

    def trend_call(method,*args):
        try:return method(*args)
        except TrendMissing as exc:raise HTTPException(404,str(exc)) from None
        except TrendDenied as exc:raise HTTPException(403,str(exc)) from None
        except TrendConflict as exc:raise HTTPException(409,str(exc)) from None
        except GenerationDisabled as exc:raise HTTPException(503,str(exc)) from None
        except GenerationError as exc:raise HTTPException(422,str(exc)) from None

    @app.get("/api/v1/trends")
    def list_trends(kind:Literal["image","video"]|None=None,limit:int=Query(default=96,ge=1,le=500),_user:User=Depends(current_user)):
        return trends.list(kind,limit)

    @app.get("/api/v1/trend-categories")
    def trend_categories(cursor:int=Query(default=0,ge=0,le=100000),limit:int=Query(default=24,ge=1,le=100),_user:User=Depends(current_user)):
        return trends.categories(cursor,limit)

    @app.get("/api/v1/trend-categories/{key}/trends")
    def trend_category_items(key:str,cursor:int=Query(default=0,ge=0,le=100000),limit:int=Query(default=48,ge=1,le=100),_user:User=Depends(current_user)):
        return trend_call(trends.category_items,key,cursor,limit)

    @app.get("/api/v1/trends/{trend_id}")
    def read_trend(trend_id:int,_user:User=Depends(current_user)):
        return trend_call(trends.item,trend_id)

    @app.get("/api/v1/trends/{trend_id}/link")
    def trend_link(trend_id:int,_user:User=Depends(current_user)):
        trend_call(trends.item,trend_id)
        return {"link":f"https://max.ru/{settings.bot_username}?startapp=trend_{trend_id}"}

    @app.get("/api/v1/trends/{trend_id}/native-plan")
    def trend_plan(trend_id:int,_user:User=Depends(current_user)):
        return trend_call(trends.plan,trend_id)

    @app.post("/api/v1/trends/{trend_id}/native-quote")
    def trend_quote(trend_id:int,data:RepeatInput,user:User=Depends(current_user)):
        value=trend_call(trends.quote,user.id,trend_id,data)
        return {"quote_revision":value.revision,"cost_minor":value.cost_minor,"cost_credits":value.cost_minor/100,
                "balance_credits":value.balance_minor/100,"can_run":value.balance_minor>=value.cost_minor}

    @app.post("/api/v1/trends/{trend_id}/native-run",status_code=202)
    def trend_run(trend_id:int,data:RepeatSubmit,user:User=Depends(current_user)):
        def not_admitted(status,code,message):
            return JSONResponse(status_code=status,content={"error":{"code":code,"message":message,"details":{"admission":"not_admitted"}}})
        try:return trends.submit(user.id,trend_id,data)
        except TrendMissing as exc:return not_admitted(404,"trend_unavailable",str(exc))
        except GenerationDisabled as exc:return not_admitted(503,"generation_disabled",str(exc))
        except QuoteChanged as exc:return not_admitted(409,"quote_changed",str(exc))
        except InsufficientCredits:return not_admitted(402,"insufficient_credits","Недостаточно кредитов")
        except (GenerationConflict,WalletConflict):raise HTTPException(409,"Задача или цена изменилась") from None
        except GenerationError as exc:return not_admitted(422,"invalid_trend",str(exc))
        except ValueError as exc:raise HTTPException(422,str(exc)) from None

    @app.get("/api/v1/max-admin/trends")
    def admin_list_trends(user:User=Depends(current_user)):
        return trend_call(trends.admin_list,user.id)

    @app.post("/api/v1/max-admin/trends",status_code=201)
    def admin_create_trend(data:TrendDraft,user:User=Depends(current_user)):
        return trend_call(trends.create,user.id,data)

    @app.patch("/api/v1/max-admin/trends/{trend_id}")
    def admin_edit_trend(trend_id:int,data:TrendChange,user:User=Depends(current_user)):
        return trend_call(trends.edit,user.id,trend_id,data)

    @app.post("/api/v1/max-admin/trends/{trend_id}/{action}")
    def admin_transition_trend(trend_id:int,action:Literal["publish","archive"],data:TrendRevision,user:User=Depends(current_user)):
        return trend_call(trends.transition,user.id,trend_id,data.expected_revision,action)

    @app.get("/api/v1/trend-cover/{key}")
    def trend_cover(key:str):
        row=trend_call(trends.cover,key)
        return Response(content=row.data,media_type=row.content_type,headers={"X-Content-Type-Options":"nosniff","Cache-Control":"no-store","Content-Security-Policy":"default-src 'none'; sandbox","Referrer-Policy":"no-referrer"})

    def referral_call(method,*args):
        try:return method(*args)
        except ReferralDenied as exc:raise HTTPException(403,str(exc)) from None
        except ReferralConflict as exc:raise HTTPException(409,str(exc)) from None
        except ReferralError as exc:raise HTTPException(422,str(exc)) from None

    @app.get("/api/v1/referrals/native")
    def native_referrals(user:User=Depends(current_user)):
        return {**referral_call(referrals.stats,user.id),"cashouts_enabled":cashouts.enabled}

    @app.get("/api/v1/max-admin/referrals")
    def native_referral_admin(user:User=Depends(current_user)):
        return referral_call(referrals.admin_view,user.id)

    @app.patch("/api/v1/max-admin/referrals")
    def native_referral_change(data:PolicyChange,user:User=Depends(current_user)):
        return referral_call(referrals.change,user.id,data)

    @app.get("/api/v1/max-admin/referrals/audit")
    def native_referral_audit(user:User=Depends(current_user)):
        return referral_call(referrals.audit,user.id)

    @app.get("/api/v1/max-admin/feed-rewards")
    def feed_reward_admin(user:User=Depends(current_user)):
        return referral_call(reward_service.admin_view,user.id)

    @app.patch("/api/v1/max-admin/feed-rewards")
    def feed_reward_change(data:RewardPolicyChange,user:User=Depends(current_user)):
        return referral_call(reward_service.change,user.id,data)

    @app.get("/api/v1/max-admin/feed-rewards/audit")
    def feed_reward_audit(user:User=Depends(current_user)):
        return referral_call(reward_service.audit,user.id)

    @app.get("/api/v1/max-admin/referral-risk")
    def risk_policy(user:User=Depends(current_user)):
        return referral_call(risk_service.admin_view,user.id)

    @app.patch("/api/v1/max-admin/referral-risk")
    def risk_policy_change(data:RiskPolicyChange,user:User=Depends(current_user)):
        return referral_call(risk_service.change,user.id,data)

    @app.get("/api/v1/max-admin/referral-risk/policy-audit")
    def risk_policy_audit(user:User=Depends(current_user)):
        return referral_call(risk_service.policy_audit,user.id)

    @app.get("/api/v1/max-admin/referral-risk/cases")
    def risk_cases(user:User=Depends(current_user)):
        return referral_call(risk_service.queue,user.id)

    @app.patch("/api/v1/max-admin/referral-risk/cases/{cid}")
    def risk_review(cid:str,data:RiskReview,user:User=Depends(current_user)):
        return referral_call(risk_service.review,user.id,cid,data)

    @app.get("/api/v1/max-admin/referral-risk/cases/{cid}/audit")
    def risk_case_audit(cid:str,user:User=Depends(current_user)):
        return referral_call(risk_service.audit,user.id,cid)

    @app.get("/api/v1/referrals/operations/history")
    def referral_operation_history(user:User=Depends(current_user)):
        return referral_call(cashouts.history,user.id)

    @app.get("/api/v1/referrals/operations/active")
    def referral_operation_active(user:User=Depends(current_user)):
        return referral_call(cashouts.active,user.id)

    @app.get("/api/v1/referrals/operations/intents/{request_key}")
    def referral_operation_intent(request_key:str,user:User=Depends(current_user)):
        try:row=referral_call(cashouts.by_request,user.id,request_key)
        except ValueError:raise HTTPException(422,"Некорректный номер операции") from None
        if row is None:raise HTTPException(404,"Операция не найдена")
        return row

    @app.post("/api/v1/referrals/operations/quote")
    def referral_operation_quote(data:CashoutQuote,user:User=Depends(current_user)):
        return referral_call(cashouts.quote,user.id,data)

    @app.post("/api/v1/referrals/operations",status_code=202)
    def referral_operation_submit(data:CashoutSubmit,user:User=Depends(current_user)):
        try:return referral_call(cashouts.submit,user.id,data)
        except ValueError:raise HTTPException(422,"Проверьте параметры операции") from None

    @app.get("/api/v1/referrals/operations/{id}")
    def referral_operation(id:str,user:User=Depends(current_user)):
        row=referral_call(cashouts.get,user.id,id)
        if row is None:raise HTTPException(404,"Операция не найдена")
        return row

    @app.post("/api/v1/referrals/operations/{id}/cancel")
    def referral_operation_cancel(id:str,user:User=Depends(current_user)):
        return referral_call(cashouts.cancel,user.id,id)

    @app.get("/api/v1/max-admin/referral-withdrawals")
    def referral_review_queue(user:User=Depends(current_user)):
        return referral_call(cashouts.queue,user.id)

    @app.post("/api/v1/max-admin/referral-withdrawals/{id}/review")
    def referral_review(id:str,data:CashoutReview,user:User=Depends(current_user)):
        return referral_call(cashouts.review,user.id,id,data)

    @app.get("/api/v1/max-admin/referral-withdrawals/{id}/audit")
    def referral_review_audit(id:str,user:User=Depends(current_user)):
        return referral_call(cashouts.audit,user.id,id)

    @app.get("/api/v1/plans")
    def payment_plans(_user: User = Depends(current_user)):
        return payments.plans()

    @app.get("/api/v1/payment-methods")
    def payment_methods(_user: User = Depends(current_user)):
        return list(dict.fromkeys(row["provider"] for row in payments.plans()))

    @app.get("/api/v1/payment-options")
    def payment_options(_user: User = Depends(current_user)):
        plans=payments.plans()
        return {"methods":list(dict.fromkeys(row["provider"] for row in plans)),"lava_plan_keys":[row["plan_key"] for row in plans if row["provider"]=="lava"],"enabled":bool(plans)}

    def payment_call(method,*args):
        try:return method(*args)
        except PaymentDenied as exc:raise HTTPException(403,str(exc)) from None
        except PaymentMissing as exc:raise HTTPException(404,str(exc)) from None
        except PaymentDisabled as exc:raise HTTPException(503,str(exc)) from None
        except PaymentConflict as exc:raise HTTPException(409,str(exc)) from None
        except ValueError:raise HTTPException(422,"Проверьте данные счёта") from None

    @app.get("/api/v1/max-admin/payments")
    def admin_payment_list(user:User=Depends(current_user)):
        return payment_call(payment_admin.list,user.id)

    @app.patch("/api/v1/max-admin/payments/{plan_key}")
    def admin_payment_update(plan_key:str,data:PaymentConfig,user:User=Depends(current_user)):
        return payment_call(payment_admin.change,user.id,plan_key,data)

    @app.get("/api/v1/max-admin/payments/{plan_key}/audit")
    def admin_payment_audit(plan_key:str,user:User=Depends(current_user)):
        return payment_call(payment_admin.audit,user.id,plan_key)

    @app.get("/api/v1/max-admin/tbank")
    def admin_tbank_list(user:User=Depends(current_user)):
        return payment_call(tbank_admin.list,user.id)

    @app.patch("/api/v1/max-admin/tbank/{plan_key}")
    def admin_tbank_update(plan_key:str,data:PaymentConfig,user:User=Depends(current_user)):
        return payment_call(tbank_admin.change,user.id,plan_key,data)

    @app.get("/api/v1/max-admin/tbank/{plan_key}/audit")
    def admin_tbank_audit(plan_key:str,user:User=Depends(current_user)):
        return payment_call(tbank_admin.audit,user.id,plan_key)

    @app.post("/api/v1/payments/quote")
    def quote_payment(data:PaymentQuote,_user:User=Depends(current_user)):
        return payment_call(payments.quote,data)

    @app.post("/api/v1/payments/invoices",status_code=202)
    def submit_payment(data:PaymentSubmit,user:User=Depends(current_user)):
        return payment_call(payments.submit,user.id,data)

    @app.get("/api/v1/payments/history")
    def payment_history(limit:int=Query(default=100,ge=1,le=100),offset:int=Query(default=0,ge=0,le=100000),user:User=Depends(current_user)):
        return payment_call(payments.history,user.id,limit,offset)

    @app.get("/api/v1/payments/active")
    def active_payment(user:User=Depends(current_user)):
        return payment_call(payments.active,user.id)

    @app.get("/api/v1/payments/intents/{request_key}")
    def payment_intent(request_key:str,user:User=Depends(current_user)):
        return payment_call(payments.by_request,user.id,request_key)

    @app.get("/api/v1/payments/invoices/{invoice_id}")
    def get_payment(invoice_id:str,user:User=Depends(current_user)):
        return payment_call(payments.get,user.id,invoice_id)

    @app.post("/api/v1/payments/invoices/{invoice_id}/cancel")
    def cancel_payment(invoice_id:str,user:User=Depends(current_user)):
        return payment_call(payments.cancel,user.id,invoice_id)

    @app.post("/api/max/webhook")
    async def webhook(request: Request, x_max_bot_api_secret: str = Header(default="", alias="X-Max-Bot-Api-Secret")):
        if not hmac.compare_digest(x_max_bot_api_secret.encode(), settings.webhook_secret.encode()):
            raise HTTPException(401, "Invalid webhook secret")
        # Bound actual request bytes even if Content-Length is missing or misleading.
        raw = bytearray()
        async for part in request.stream():
            raw.extend(part)
            if len(raw) > 256 * 1024:
                raise HTTPException(413, "Update too large")
        try:
            data = json.loads(raw)
        except (ValueError, UnicodeError):
            raise HTTPException(400, "Invalid update") from None
        if not isinstance(data, dict):
            raise HTTPException(400, "Invalid update")
        if channel_share.enabled and data.get('update_type') in ('bot_added','bot_removed'):
            def registry_update():
                with store.transaction() as session:channel_share.registry_in(session,data)
                return {"ok":True,"queued":False}
            return await run_in_threadpool(registry_update)
        command = parse_command(data,native=bot_flows_enabled)
        if command is None:return {"ok":True,"queued":False}
        outside_preprod=preprod_context is not None and command.identity.max_user_id!=preprod_context.owner_max_id
        if shared_feed_all and (shared_feed_command(command) or outside_preprod and command.name in ("/start","/menu","/help")):
            return await run_in_threadpool(shared_feed_reply,store,preview_client,settings.bot_username,command)
        if outside_preprod:return {"ok":True,"queued":False}
        def handle_update():
            with store.transaction() as session:
                user = store.get_or_create(session, command.identity,referral_enabled=referrals_enabled,referral_risk_enabled=referral_risk_enabled)
                if user.is_blocked:
                    return {"ok": True, "queued": False}
                if bot_flows_enabled:queued=bot_flow.process(session,user,command)
                else:queued = store.queue_reply(session, command.event_key, user,
                                           reply_payload(command.name, settings.bot_username, user.credits_minor, user.credit_debt_minor))
            return {"ok": True, "queued": queued}
        return await run_in_threadpool(handle_update)

    # Only the separately-built MAX app is served. Never point at Telegram production.
    dist = Path(__file__).resolve().parents[2] / "artflow" / "webapp" / "dist"
    if dist.is_dir():
        app.mount("/app", StaticFiles(directory=dist, html=True), name="miniapp")
    return app

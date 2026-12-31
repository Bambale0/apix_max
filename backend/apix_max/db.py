"""Independent MAX-only account store and durable reply queue."""
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, JSON, LargeBinary, String, Text, Index, UniqueConstraint, text, create_engine, event, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker
from .auth import Identity


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "max_users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    max_user_id: Mapped[int] = mapped_column(BigInteger, unique=True, nullable=False)
    chat_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    first_name: Mapped[str] = mapped_column(String(128), default="")
    last_name: Mapped[str] = mapped_column(String(128), default="")
    username: Mapped[str | None] = mapped_column(String(128))
    language: Mapped[str] = mapped_column(String(2), default="ru")
    credits_minor: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    credit_debt_minor: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"), nullable=False)
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    access_revision:Mapped[int]=mapped_column(Integer,nullable=False,default=1,server_default=text("1"))
    registered_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True,default=lambda:datetime.now(timezone.utc))


class UserAdminRole(Base):
    __tablename__="max_user_admins"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)


class OperationsAdminRole(Base):
    __tablename__="max_operations_admins"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)


class FinanceAdminRole(Base):
    __tablename__="max_finance_admins"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)


class ManualCreditAdminRole(Base):
    __tablename__="max_manual_credit_admins"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)


class ManualCreditIntent(Base):
    __tablename__="max_manual_credit_intents"
    __table_args__=(UniqueConstraint("actor_id","request_key",name="uq_max_manual_credit_request"),
        CheckConstraint("delta_minor != 0 AND before_balance >= 0 AND before_debt >= 0",name="ck_max_manual_credit_intent"))
    id:Mapped[str]=mapped_column(String(36),primary_key=True)
    actor_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    target_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False)
    request_key:Mapped[str]=mapped_column(String(36),nullable=False)
    delta_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    reason:Mapped[str]=mapped_column(String(32),nullable=False)
    before_balance:Mapped[int]=mapped_column(BigInteger,nullable=False)
    before_debt:Mapped[int]=mapped_column(BigInteger,nullable=False)
    wallet_seq:Mapped[int]=mapped_column(Integer,nullable=False)
    debt_seq:Mapped[int]=mapped_column(Integer,nullable=False)
    access_revision:Mapped[int]=mapped_column(Integer,nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    expires_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class ManualCreditApplied(Base):
    __tablename__="max_manual_credit_applied"
    __table_args__=(CheckConstraint("after_balance >= 0 AND after_debt >= 0",name="ck_max_manual_credit_applied"),)
    intent_id:Mapped[str]=mapped_column(ForeignKey("max_manual_credit_intents.id"),primary_key=True)
    wallet_entry_id:Mapped[int]=mapped_column(ForeignKey("max_wallet_entries.id"),nullable=False,unique=True)
    after_balance:Mapped[int]=mapped_column(BigInteger,nullable=False)
    after_debt:Mapped[int]=mapped_column(BigInteger,nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class UserAccessEvent(Base):
    __tablename__="max_user_access_events"
    __table_args__=(UniqueConstraint("user_id","revision",name="uq_max_user_access_revision"),
        CheckConstraint("revision > 1 AND before_blocked != after_blocked",name="ck_max_user_access_event"))
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    actor_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False)
    revision:Mapped[int]=mapped_column(Integer,nullable=False)
    before_blocked:Mapped[bool]=mapped_column(Boolean,nullable=False)
    after_blocked:Mapped[bool]=mapped_column(Boolean,nullable=False)
    reason:Mapped[str]=mapped_column(String(32),nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class BotReply(Base):
    __tablename__ = "max_bot_replies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    max_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    callback_id: Mapped[str | None] = mapped_column(String(256),nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class BotFlowState(Base):
    __tablename__="max_bot_flow_states"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)
    data:Mapped[dict]=mapped_column(JSON,nullable=False)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)

class CanonicalGenerationIntent(Base):
    """Transport ledger only. Canonical TG owns all funds, jobs and media."""
    __tablename__="max_canonical_generation_intents"
    __table_args__=(UniqueConstraint("user_id","request_key",name="uq_max_canonical_request"),
        UniqueConstraint("user_id","quote_id",name="uq_max_canonical_quote"),
        Index("ix_max_canonical_one_active","user_id",unique=True,
            sqlite_where=text("state IN ('quoted','admitting','unknown','processing')"),
            postgresql_where=text("state IN ('quoted','admitting','unknown','processing')")))
    id:Mapped[str]=mapped_column(String(36),primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    account_id:Mapped[str]=mapped_column(String(36),nullable=False)
    model_key:Mapped[str]=mapped_column(String(64),nullable=False,default="nano-banana-2",server_default="nano-banana-2")
    variant_id:Mapped[str|None]=mapped_column(String(64),nullable=True)
    contract_revision:Mapped[str|None]=mapped_column(String(128),nullable=True)
    quote_id:Mapped[str]=mapped_column(String(36),nullable=False)
    request_key:Mapped[str]=mapped_column(String(128),nullable=False)
    source_id:Mapped[int|None]=mapped_column(Integer,nullable=True)
    source_revision:Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    edit_transfer_ids:Mapped[list|None]=mapped_column(JSON(none_as_null=True),nullable=True)
    edit_media_ids:Mapped[list|None]=mapped_column(JSON(none_as_null=True),nullable=True)
    video_ref_preparation_id:Mapped[str|None]=mapped_column(String(36),nullable=True)
    credits:Mapped[str]=mapped_column(String(64),nullable=False)
    actual_credits:Mapped[str|None]=mapped_column(String(64),nullable=True)
    expires_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    state:Mapped[str]=mapped_column(String(24),nullable=False)
    job_id:Mapped[str|None]=mapped_column(String(36),nullable=True)
    recovery_required:Mapped[bool]=mapped_column(Boolean,nullable=False,default=False)
    error_code:Mapped[str|None]=mapped_column(String(64),nullable=True)
    delivery:Mapped[str]=mapped_column(String(24),nullable=False,default="none")
    delivery_mid:Mapped[str|None]=mapped_column(String(256),nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class CanonicalPhotoDraft(Base):
    __tablename__="max_canonical_photo_drafts"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)
    awaiting_prompt:Mapped[bool]=mapped_column(Boolean,nullable=False)
    model_key:Mapped[str]=mapped_column(String(64),nullable=False,default="nano-banana-2",server_default="nano-banana-2")
    variant_id:Mapped[str|None]=mapped_column(String(64),nullable=True)
    catalog_revision:Mapped[str|None]=mapped_column(String(64),nullable=True)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class CanonicalVideoDraft(Base):
    """Owner-scoped short-lived raw prompt buffer, never a financial record."""
    __tablename__="max_canonical_video_drafts"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)
    draft_id:Mapped[str]=mapped_column(String(36),nullable=False)
    account_id:Mapped[str]=mapped_column(String(36),nullable=False)
    model_key:Mapped[str]=mapped_column(String(64),nullable=False,server_default="happywan")
    max_prompt_chars:Mapped[int]=mapped_column(Integer,nullable=False,server_default="20000")
    max_prompt_bytes:Mapped[int]=mapped_column(Integer,nullable=False,server_default="60000")
    variant_id:Mapped[str]=mapped_column(String(64),nullable=False)
    catalog_revision:Mapped[str]=mapped_column(String(64),nullable=False)
    video_ref_preparation_id:Mapped[str|None]=mapped_column(String(36),nullable=True)
    prompt:Mapped[str]=mapped_column(Text,nullable=False)
    revision:Mapped[int]=mapped_column(Integer,nullable=False)
    last_stamp:Mapped[int]=mapped_column(BigInteger,nullable=False)
    overflow:Mapped[bool]=mapped_column(Boolean,nullable=False)
    state:Mapped[str]=mapped_column(String(16),nullable=False)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class CanonicalVideoReferencePreparation(Base):
    """Durable local preparation receipt, not a local provider job."""
    __tablename__="max_canonical_video_ref_preparations"
    __table_args__=(UniqueConstraint("user_id","request_key",name="uq_max_video_ref_request"),
        Index("ix_max_video_ref_one_active","user_id",unique=True,
            sqlite_where=text("state IN ('unknown','pending','preparing','held','prepared')"),
            postgresql_where=text("state IN ('unknown','pending','preparing','held','prepared')")))
    id:Mapped[str]=mapped_column(String(36),primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    account_id:Mapped[str]=mapped_column(String(36),nullable=False)
    model_key:Mapped[str]=mapped_column(String(64),nullable=False)
    transfer_id:Mapped[str]=mapped_column(String(36),nullable=False)
    media_id:Mapped[str]=mapped_column(String(36),nullable=False)
    media_sha256:Mapped[str]=mapped_column(String(64),nullable=False)
    request_key:Mapped[str]=mapped_column(String(128),nullable=False)
    preparation_id:Mapped[str|None]=mapped_column(String(36),nullable=True)
    state:Mapped[str]=mapped_column(String(16),nullable=False)
    expires_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    recovery_required:Mapped[bool]=mapped_column(Boolean,nullable=False)
    cancel_requested:Mapped[bool]=mapped_column(Boolean,nullable=False)
    error_code:Mapped[str|None]=mapped_column(String(64),nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class CanonicalPhotoReferenceTransfer(Base):
    """Owner/account-bound original-media transport receipt, not provider draft state."""
    __tablename__="max_canonical_photo_reference_transfers"
    __table_args__=(
        UniqueConstraint("user_id","account_id","source_id","sha256",name="uq_max_canonical_ref_source"),
        UniqueConstraint("user_id","account_id","request_key",name="uq_max_canonical_ref_request"),
        Index("ix_max_canonical_ref_active","user_id","account_id",unique=True,
            sqlite_where=text("selected = 1 AND state IN ('pending','active','held')"),
            postgresql_where=text("selected IS TRUE AND state IN ('pending','active','held')")),
    )
    id:Mapped[str]=mapped_column(String(36),primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    account_id:Mapped[str]=mapped_column(String(36),nullable=False)
    source_id:Mapped[str]=mapped_column(String(36),nullable=False)
    sha256:Mapped[str]=mapped_column(String(64),nullable=False)
    mime:Mapped[str]=mapped_column(String(128),nullable=False)
    size_bytes:Mapped[int]=mapped_column(Integer,nullable=False)
    request_key:Mapped[str]=mapped_column(String(128),nullable=False)
    upload_id:Mapped[str|None]=mapped_column(String(36),nullable=True)
    media_id:Mapped[str|None]=mapped_column(String(36),nullable=True)
    media_mime:Mapped[str|None]=mapped_column(String(128),nullable=True)
    width:Mapped[int|None]=mapped_column(Integer,nullable=True)
    height:Mapped[int|None]=mapped_column(Integer,nullable=True)
    chunk_bytes:Mapped[int|None]=mapped_column(Integer,nullable=True)
    received_count:Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    expires_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    state:Mapped[str]=mapped_column(String(16),nullable=False)
    selected:Mapped[bool]=mapped_column(Boolean,nullable=False,default=True)
    claim_token:Mapped[str|None]=mapped_column(String(36),nullable=True)
    claimed_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    error_code:Mapped[str|None]=mapped_column(String(64),nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class CanonicalAVReferenceTransfer(Base):
    """Owner/account-bound original AV transfer receipt, not provider state."""
    __tablename__="max_canonical_av_reference_transfers"
    __table_args__=(
        UniqueConstraint("user_id","account_id","source_id","sha256",name="uq_max_canonical_av_ref_source"),
        UniqueConstraint("user_id","account_id","request_key",name="uq_max_canonical_av_ref_request"),
        Index("ix_max_canonical_av_ref_active","user_id","account_id","kind",unique=True,
            sqlite_where=text("selected = 1 AND state IN ('pending','active','held')"),
            postgresql_where=text("selected IS TRUE AND state IN ('pending','active','held')")),
    )
    id:Mapped[str]=mapped_column(String(36),primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    account_id:Mapped[str]=mapped_column(String(36),nullable=False)
    source_id:Mapped[str]=mapped_column(String(36),nullable=False)
    sha256:Mapped[str]=mapped_column(String(64),nullable=False)
    kind:Mapped[str]=mapped_column(String(8),nullable=False)
    mime:Mapped[str]=mapped_column(String(128),nullable=False)
    size_bytes:Mapped[int]=mapped_column(Integer,nullable=False)
    request_key:Mapped[str]=mapped_column(String(128),nullable=False)
    upload_id:Mapped[str|None]=mapped_column(String(36),nullable=True)
    media_id:Mapped[str|None]=mapped_column(String(36),nullable=True)
    media_mime:Mapped[str|None]=mapped_column(String(128),nullable=True)
    width:Mapped[int|None]=mapped_column(Integer,nullable=True)
    height:Mapped[int|None]=mapped_column(Integer,nullable=True)
    duration_ms:Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    metadata_version:Mapped[int|None]=mapped_column(Integer,nullable=True)
    chunk_bytes:Mapped[int|None]=mapped_column(Integer,nullable=True)
    received_count:Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    expires_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    state:Mapped[str]=mapped_column(String(16),nullable=False)
    selected:Mapped[bool]=mapped_column(Boolean,nullable=False,default=True)
    claim_token:Mapped[str|None]=mapped_column(String(36),nullable=True)
    claimed_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    error_code:Mapped[str|None]=mapped_column(String(64),nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class CanonicalPhotoEditDraft(Base):
    """Explicit ordered local selected transfer slots; holds no raw prompt."""
    __tablename__="max_canonical_photo_edit_drafts"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)
    account_id:Mapped[str]=mapped_column(String(36),nullable=False)
    slots:Mapped[list]=mapped_column(JSON,nullable=False)
    awaiting:Mapped[bool]=mapped_column(Boolean,nullable=False)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class CanonicalPhotoIngress(Base):
    """Private local staged original bound to the exact linked canonical account."""
    __tablename__="max_canonical_photo_ingress"
    __table_args__=(UniqueConstraint("user_id","account_id","sha256",name="uq_max_canonical_ingress_digest"),)
    source_id:Mapped[str]=mapped_column(ForeignKey("max_media_objects.id"),primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    account_id:Mapped[str]=mapped_column(String(36),nullable=False)
    sha256:Mapped[str]=mapped_column(String(64),nullable=False)
    size_bytes:Mapped[int]=mapped_column(Integer,nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class CanonicalAVIngress(Base):
    __tablename__="max_canonical_av_ingress"
    __table_args__=(UniqueConstraint("user_id","account_id","kind","sha256",name="uq_max_canonical_av_ingress_digest"),)
    source_id:Mapped[str]=mapped_column(ForeignKey("max_media_objects.id"),primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    account_id:Mapped[str]=mapped_column(String(36),nullable=False)
    kind:Mapped[str]=mapped_column(String(8),nullable=False)
    sha256:Mapped[str]=mapped_column(String(64),nullable=False)
    size_bytes:Mapped[int]=mapped_column(Integer,nullable=False)
    duration_ms:Mapped[int]=mapped_column(BigInteger,nullable=False)
    width:Mapped[int|None]=mapped_column(Integer,nullable=True)
    height:Mapped[int|None]=mapped_column(Integer,nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class CanonicalAVIngressDraft(Base):
    __tablename__="max_canonical_av_ingress_drafts"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)
    account_id:Mapped[str]=mapped_column(String(36),nullable=False)
    kind:Mapped[str]=mapped_column(String(8),nullable=False)
    expires_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    active:Mapped[bool]=mapped_column(Boolean,nullable=False)


class CanonicalPhotoIngressDraft(Base):
    __tablename__="max_canonical_photo_ingress_drafts"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)
    account_id:Mapped[str]=mapped_column(String(36),nullable=False)
    expires_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    active:Mapped[bool]=mapped_column(Boolean,nullable=False)


class CanonicalPaymentIntent(Base):
    """Transport intent only: canonical TG owns invoices and wallet."""
    __tablename__="max_canonical_payment_intents"
    __table_args__=(UniqueConstraint("user_id","request_key",name="uq_max_canonical_payment_request"),
        Index("ix_max_canonical_payment_active","user_id",unique=True,
            sqlite_where=text("state IN ('quoted','admitting','pending','creating','unknown','awaiting','review')"),
            postgresql_where=text("state IN ('quoted','admitting','pending','creating','unknown','awaiting','review')")))
    id:Mapped[str]=mapped_column(String(36),primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    account_id:Mapped[str]=mapped_column(String(36),nullable=False)
    request_key:Mapped[str]=mapped_column(String(128),nullable=False)
    plan_key:Mapped[str]=mapped_column(String(64),nullable=False)
    price_rub_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    credits:Mapped[str]=mapped_column(String(64),nullable=False)
    quote_token:Mapped[str|None]=mapped_column(String(1024),nullable=True)
    expires_at_unix:Mapped[int]=mapped_column(BigInteger,nullable=False)
    state:Mapped[str]=mapped_column(String(24),nullable=False)
    invoice_id:Mapped[str|None]=mapped_column(String(36),nullable=True)
    refunded_rub_minor:Mapped[int]=mapped_column(BigInteger,nullable=False,default=0)
    error_code:Mapped[str|None]=mapped_column(String(64),nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class BotDispatchGate(Base):
    __tablename__="max_bot_dispatch_gates"
    max_user_id:Mapped[int]=mapped_column(BigInteger,primary_key=True)
    not_before:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class BotMediaImport(Base):
    __tablename__="max_bot_media_imports"
    __table_args__=(UniqueConstraint("user_id","draft_id","ordinal",name="uq_bot_media_slot"),)
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),index=True,nullable=False)
    draft_id:Mapped[str]=mapped_column(String(36),nullable=False,index=True)
    ordinal:Mapped[int]=mapped_column(Integer,nullable=False)
    kind:Mapped[str]=mapped_column(String(16),nullable=False)
    source:Mapped[dict]=mapped_column(JSON,nullable=False)
    status:Mapped[str]=mapped_column(String(16),nullable=False)
    media_id:Mapped[str|None]=mapped_column(ForeignKey("max_media_objects.id"),nullable=True)
    attempts:Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    claim_token:Mapped[str|None]=mapped_column(String(36),nullable=True)
    claimed_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class BotResultRequest(Base):
    __tablename__="max_bot_result_requests"
    job_id:Mapped[int]=mapped_column(ForeignKey("max_generation_jobs.id"),primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    status:Mapped[str]=mapped_column(String(16),nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)

class BotResultPart(Base):
    __tablename__="max_bot_result_parts"
    __table_args__=(UniqueConstraint("job_id","ordinal",name="uq_bot_result_part"),)
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    job_id:Mapped[int]=mapped_column(ForeignKey("max_bot_result_requests.job_id"),nullable=False,index=True)
    ordinal:Mapped[int]=mapped_column(Integer,nullable=False)
    media_id:Mapped[str|None]=mapped_column(ForeignKey("max_media_objects.id"),nullable=True)
    text:Mapped[str]=mapped_column(String(4000),nullable=False)
    status:Mapped[str]=mapped_column(String(24),nullable=False)
    attachment:Mapped[dict|None]=mapped_column(JSON,nullable=True)
    attempts:Mapped[int]=mapped_column(Integer,nullable=False,default=0)
    next_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    sent_mid:Mapped[str|None]=mapped_column(String(256),nullable=True)


class CatalogModel(Base):
    __tablename__ = "max_catalog_models"
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    contract: Mapped[dict] = mapped_column(JSON, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)


class WalletEntry(Base):
    __tablename__ = "max_wallet_entries"
    __table_args__ = (
        UniqueConstraint("user_id", "kind", "operation_key", name="uq_wallet_entry_operation"),
        CheckConstraint("amount_minor != 0", name="ck_wallet_entry_nonzero"),
        CheckConstraint("balance_after >= 0", name="ck_wallet_entry_balance"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("max_users.id"), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(24), nullable=False)
    operation_key: Mapped[str] = mapped_column(String(128), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    balance_after: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class WalletDebtEntry(Base):
    __tablename__="max_wallet_debt_entries"
    __table_args__=(UniqueConstraint("user_id","kind","operation_key",name="uq_max_wallet_debt_op"),
        CheckConstraint("amount_minor != 0 AND debt_after >= 0",name="ck_max_wallet_debt_amount"),)
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    kind:Mapped[str]=mapped_column(String(24),nullable=False)
    operation_key:Mapped[str]=mapped_column(String(128),nullable=False)
    amount_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    debt_after:Mapped[int]=mapped_column(BigInteger,nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class WalletReservation(Base):
    __tablename__ = "max_wallet_reservations"
    __table_args__ = (
        UniqueConstraint("user_id", "operation_key", name="uq_wallet_reservation_operation"),
        CheckConstraint("amount_minor > 0", name="ck_wallet_reservation_amount"),
        CheckConstraint("status IN ('held','captured','refunded')", name="ck_wallet_reservation_status"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("max_users.id"), nullable=False, index=True)
    operation_key: Mapped[str] = mapped_column(String(128), nullable=False)
    amount_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class CatalogCard(Base):
    __tablename__ = "max_catalog_cards"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    display_name: Mapped[str] = mapped_column(String(256), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    __table_args__ = (UniqueConstraint("kind", "display_name", name="uq_catalog_card"),)


class CreditPlan(Base):
    __tablename__ = "max_credit_plans"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    label: Mapped[str] = mapped_column(String(64), nullable=False)
    credits_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    price_rub_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, server_default=text("1"), nullable=False)


class PaymentBinding(Base):
    __tablename__ = "max_payment_bindings"
    plan_key: Mapped[str] = mapped_column(ForeignKey("max_credit_plans.key"), primary_key=True)
    provider: Mapped[str] = mapped_column(String(24), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    merchant_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    offer_id: Mapped[str] = mapped_column(String(36), nullable=False)
    product_name: Mapped[str] = mapped_column(String(256), nullable=False)
    offer_name: Mapped[str] = mapped_column(String(256), nullable=False)


class PaymentAdminRole(Base):
    __tablename__ = "max_payment_admins"
    user_id: Mapped[int] = mapped_column(ForeignKey("max_users.id"), primary_key=True)


class PaymentConfigChange(Base):
    __tablename__ = "max_payment_config_changes"
    __table_args__ = (UniqueConstraint("plan_key","provider","revision",name="uq_payment_config_revision"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    plan_key: Mapped[str] = mapped_column(ForeignKey("max_credit_plans.key"), nullable=False)
    provider: Mapped[str] = mapped_column(String(24), nullable=False)
    admin_user_id: Mapped[int] = mapped_column(ForeignKey("max_users.id"), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    before: Mapped[dict] = mapped_column(JSON, nullable=False)
    after: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PaymentInvoice(Base):
    __tablename__ = "max_payment_invoices"
    __table_args__ = (
        UniqueConstraint("user_id", "request_key", name="uq_payment_request"),
        UniqueConstraint("provider", "merchant_ref", "external_id", name="uq_payment_external"),
        Index("uq_payment_active_user", "user_id", unique=True,
              postgresql_where=text("active"), sqlite_where=text("active")),
        CheckConstraint("credits_minor > 0 AND price_rub_minor > 0", name="ck_payment_positive"),
        Index("ix_max_finance_invoice_paid_at","paid_at"),Index("ix_max_finance_invoice_created_at","created_at"),
    )
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("max_users.id"), nullable=False)
    request_key: Mapped[str] = mapped_column(String(128), nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    plan_key: Mapped[str] = mapped_column(ForeignKey("max_credit_plans.key"), nullable=False)
    label: Mapped[str] = mapped_column(String(64), nullable=False)
    credits_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    price_rub_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    provider: Mapped[str] = mapped_column(String(24), nullable=False)
    merchant_ref: Mapped[str] = mapped_column(String(64), nullable=False)
    provider_context: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    referral_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    offer_id: Mapped[str] = mapped_column(String(36), nullable=False)
    product_name: Mapped[str] = mapped_column(String(256), nullable=False)
    offer_name: Mapped[str] = mapped_column(String(256), nullable=False)
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    email_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    external_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    checkout_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    next_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refunded_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default=text("0"))
    refunded_credits_minor: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default=text("0"))
    refund_next_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    refund_review: Mapped[str | None] = mapped_column(String(32), nullable=True)


class TbankCallbackNotice(Base):
    __tablename__ = "max_tbank_callback_notices"
    invoice_id: Mapped[str] = mapped_column(ForeignKey("max_payment_invoices.id"), primary_key=True)
    status: Mapped[str] = mapped_column(String(32), primary_key=True)
    evidence_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PaymentRefundEvent(Base):
    __tablename__="max_payment_refund_events"
    __table_args__=(UniqueConstraint("invoice_id","cumulative_minor",name="uq_max_refund_cumulative"),
        CheckConstraint("refund_minor > 0 AND cumulative_minor >= refund_minor AND credits_minor >= 0",name="ck_max_refund_amount"),Index("ix_max_finance_refund_created_at","created_at"),)
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    invoice_id:Mapped[str]=mapped_column(ForeignKey("max_payment_invoices.id"),nullable=False,index=True)
    cumulative_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    refund_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    credits_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    proof_kind:Mapped[str]=mapped_column(String(32),nullable=False)
    proof_digest:Mapped[str]=mapped_column(String(64),nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class ReferralRefundEvent(Base):
    __tablename__="max_referral_refund_events"
    __table_args__=(UniqueConstraint("refund_event_id","accrual_id",name="uq_max_referral_refund_accrual"),
        CheckConstraint("amount_minor > 0 AND balance_after_minor >= 0 AND debt_after_minor >= 0",name="ck_max_referral_refund_amount"),)
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    refund_event_id:Mapped[int]=mapped_column(ForeignKey("max_payment_refund_events.id"),nullable=False)
    accrual_id:Mapped[int]=mapped_column(ForeignKey("max_referral_commissions.id"),nullable=False,index=True)
    recipient_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    amount_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    balance_after_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    debt_after_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class LavaRefundNotice(Base):
    __tablename__="max_lava_refund_notices"
    __table_args__=(UniqueConstraint("merchant_ref","event_id",name="uq_max_lava_refund_event"),
        UniqueConstraint("merchant_ref","object_id",name="uq_max_lava_refund_object"),
        CheckConstraint("amount_minor > 0",name="ck_max_lava_refund_amount"),)
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    merchant_ref:Mapped[str]=mapped_column(String(64),nullable=False,index=True)
    event_id:Mapped[str]=mapped_column(String(36),nullable=False)
    object_id:Mapped[str]=mapped_column(String(36),nullable=False)
    external_id:Mapped[str]=mapped_column(String(36),nullable=False,index=True)
    event_type:Mapped[str]=mapped_column(String(32),nullable=False)
    refund_type:Mapped[str]=mapped_column(String(16),nullable=False)
    amount_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    email_hash:Mapped[str]=mapped_column(String(64),nullable=False)
    offer_id:Mapped[str]=mapped_column(String(36),nullable=False)
    evidence_digest:Mapped[str]=mapped_column(String(64),nullable=False)
    body_digest:Mapped[str]=mapped_column(String(64),nullable=False)
    invoice_id:Mapped[str|None]=mapped_column(ForeignKey("max_payment_invoices.id"),nullable=True,index=True)
    status:Mapped[str]=mapped_column(String(32),nullable=False)
    received_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    next_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class ReferralAccount(Base):
    __tablename__="max_referral_accounts"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)
    code:Mapped[str]=mapped_column(String(32),unique=True,nullable=False)
    balance_minor:Mapped[int]=mapped_column(BigInteger,nullable=False,default=0)
    held_minor:Mapped[int]=mapped_column(BigInteger,nullable=False,default=0,server_default=text("0"))
    debt_minor:Mapped[int]=mapped_column(BigInteger,nullable=False,default=0,server_default=text("0"))
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class ReferralLineage(Base):
    __tablename__="max_referral_lineage"
    __table_args__=(CheckConstraint("user_id != l1_id AND (l2_id IS NULL OR (user_id != l2_id AND l1_id != l2_id)) AND (l3_id IS NULL OR (l2_id IS NOT NULL AND user_id != l3_id AND l1_id != l3_id AND l2_id != l3_id))",name="ck_max_referral_acyclic"),)
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)
    l1_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    l2_id:Mapped[int|None]=mapped_column(ForeignKey("max_users.id"),nullable=True,index=True)
    l3_id:Mapped[int|None]=mapped_column(ForeignKey("max_users.id"),nullable=True,index=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class ReferralPolicy(Base):
    __tablename__="max_referral_policy"
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    revision:Mapped[int]=mapped_column(Integer,nullable=False)
    enabled:Mapped[bool]=mapped_column(Boolean,nullable=False)
    l1_bps:Mapped[int]=mapped_column(Integer,nullable=False)
    l2_bps:Mapped[int]=mapped_column(Integer,nullable=False)
    l3_bps:Mapped[int]=mapped_column(Integer,nullable=False)
    first_bonus_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    withdraw_min_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    exchange_min_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    exchange_rate_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)


class ReferralCommission(Base):
    __tablename__="max_referral_commissions"
    __table_args__=(UniqueConstraint("invoice_id","level","recipient_id","event",name="uq_max_referral_commission_event"),)
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    invoice_id:Mapped[str]=mapped_column(ForeignKey("max_payment_invoices.id"),nullable=False)
    payer_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False)
    recipient_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    level:Mapped[int]=mapped_column(Integer,nullable=False)
    rate_bps:Mapped[int]=mapped_column(Integer,nullable=False)
    payment_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    amount_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    balance_after_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    event:Mapped[str]=mapped_column(String(16),nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class ReferralFirstReward(Base):
    __tablename__="max_referral_first_rewards"
    payer_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)
    invoice_id:Mapped[str]=mapped_column(ForeignKey("max_payment_invoices.id"),nullable=False,unique=True)
    recipient_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    credits_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class ReferralAdminRole(Base):
    __tablename__="max_referral_admins"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)


class ReferralPolicyChange(Base):
    __tablename__="max_referral_policy_changes"
    revision:Mapped[int]=mapped_column(Integer,primary_key=True)
    admin_user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False)
    before:Mapped[dict]=mapped_column(JSON,nullable=False)
    after:Mapped[dict]=mapped_column(JSON,nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class ReferralRiskPolicy(Base):
    __tablename__="max_referral_risk_policy"
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    revision:Mapped[int]=mapped_column(Integer,nullable=False)
    enabled:Mapped[bool]=mapped_column(Boolean,nullable=False)
    window_minutes:Mapped[int]=mapped_column(Integer,nullable=False)
    min_l1:Mapped[int]=mapped_column(Integer,nullable=False)
    inactive_bps:Mapped[int]=mapped_column(Integer,nullable=False)
    __table_args__=(CheckConstraint("window_minutes > 0 AND min_l1 > 0 AND inactive_bps BETWEEN 1 AND 10000",name="ck_max_referral_risk_policy"),)


class ReferralRiskPolicyChange(Base):
    __tablename__="max_referral_risk_policy_changes"
    revision:Mapped[int]=mapped_column(Integer,primary_key=True)
    actor_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False)
    before:Mapped[dict]=mapped_column(JSON,nullable=False)
    after:Mapped[dict]=mapped_column(JSON,nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class ReferralRiskCase(Base):
    __tablename__="max_referral_risk_cases"
    __table_args__=(Index("uq_max_referral_risk_open","referrer_id",unique=True,postgresql_where=text("status = 'open'"),sqlite_where=text("status = 'open'")),
        CheckConstraint("status IN ('open','released') AND version >= 1 AND total_refs > 0 AND generation_refs BETWEEN 0 AND total_refs AND paid_refs BETWEEN 0 AND total_refs",name="ck_max_referral_risk_case"),)
    id:Mapped[str]=mapped_column(String(36),primary_key=True)
    referrer_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    status:Mapped[str]=mapped_column(String(16),nullable=False)
    version:Mapped[int]=mapped_column(Integer,nullable=False)
    policy_revision:Mapped[int]=mapped_column(Integer,nullable=False)
    window_started_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    observed_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    total_refs:Mapped[int]=mapped_column(Integer,nullable=False)
    generation_refs:Mapped[int]=mapped_column(Integer,nullable=False)
    paid_refs:Mapped[int]=mapped_column(Integer,nullable=False)
    inactive_bps:Mapped[int]=mapped_column(Integer,nullable=False)
    released_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)


class ReferralRiskEvent(Base):
    __tablename__="max_referral_risk_events"
    __table_args__=(UniqueConstraint("case_id","version",name="uq_max_referral_risk_event_version"),)
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    case_id:Mapped[str]=mapped_column(ForeignKey("max_referral_risk_cases.id"),nullable=False,index=True)
    version:Mapped[int]=mapped_column(Integer,nullable=False)
    actor_id:Mapped[int|None]=mapped_column(ForeignKey("max_users.id"),nullable=True)
    action:Mapped[str]=mapped_column(String(16),nullable=False)
    reason:Mapped[str]=mapped_column(String(32),nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class ReferralRiskReviewer(Base):
    __tablename__="max_referral_risk_reviewers"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)


class ReferralCashout(Base):
    __tablename__="max_referral_cashouts"
    __table_args__=(
        UniqueConstraint("user_id","request_key",name="uq_max_referral_cashout_intent"),
        Index("uq_max_referral_active_withdrawal","user_id",unique=True,postgresql_where=text("active"),sqlite_where=text("active")),
        CheckConstraint("amount_minor > 0 AND kind IN ('exchange','withdrawal')",name="ck_max_referral_cashout_kind"),
        CheckConstraint("(kind='exchange' AND status='exchanged' AND NOT active) OR (kind='withdrawal' AND ((status IN ('requested','approved') AND active) OR (status IN ('cancelled','rejected') AND NOT active)))",name="ck_max_referral_cashout_state"),
    )
    id:Mapped[str]=mapped_column(String(36),primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    request_key:Mapped[str]=mapped_column(String(128),nullable=False)
    fingerprint:Mapped[str]=mapped_column(String(64),nullable=False)
    kind:Mapped[str]=mapped_column(String(16),nullable=False)
    status:Mapped[str]=mapped_column(String(16),nullable=False)
    active:Mapped[bool]=mapped_column(Boolean,nullable=False)
    version:Mapped[int]=mapped_column(Integer,nullable=False)
    policy_revision:Mapped[int]=mapped_column(Integer,nullable=False)
    amount_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    credits_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    rate_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    destination_method:Mapped[str|None]=mapped_column(String(16),nullable=True)
    destination_tail:Mapped[str|None]=mapped_column(String(4),nullable=True)
    reviewer_id:Mapped[int|None]=mapped_column(ForeignKey("max_users.id"),nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class ReferralCashoutEvent(Base):
    __tablename__="max_referral_cashout_events"
    __table_args__=(UniqueConstraint("cashout_id","action",name="uq_max_referral_cashout_action"),)
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    cashout_id:Mapped[str]=mapped_column(ForeignKey("max_referral_cashouts.id"),nullable=False,index=True)
    actor_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False)
    action:Mapped[str]=mapped_column(String(16),nullable=False)
    status:Mapped[str]=mapped_column(String(16),nullable=False)
    amount_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    balance_after_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    held_after_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    debt_after_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class ReferralPayoutReviewer(Base):
    __tablename__="max_referral_payout_reviewers"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)


class CatalogAdmin(Base):
    __tablename__ = "max_catalog_admins"
    user_id: Mapped[int] = mapped_column(ForeignKey("max_users.id"), primary_key=True)


class CatalogChange(Base):
    __tablename__ = "max_catalog_changes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    model_key: Mapped[str] = mapped_column(ForeignKey("max_catalog_models.key"), nullable=False)
    admin_user_id: Mapped[int] = mapped_column(ForeignKey("max_users.id"), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    before: Mapped[dict] = mapped_column(JSON, nullable=False)
    after: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class TrendManager(Base):
    __tablename__="max_trend_managers"
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),primary_key=True)


class CuratedTrend(Base):
    __tablename__="max_curated_trends"
    __table_args__=(CheckConstraint("status IN ('draft','published','archived')",name="ck_curated_trend_status"),)
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    owner_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False)
    model_key:Mapped[str]=mapped_column(ForeignKey("max_catalog_models.key"),nullable=False)
    kind:Mapped[str]=mapped_column(String(16),nullable=False)
    title:Mapped[str]=mapped_column(String(120),nullable=False)
    description:Mapped[str]=mapped_column(String(500),nullable=False)
    category:Mapped[str]=mapped_column(String(80),nullable=False)
    recipe:Mapped[dict]=mapped_column(JSON,nullable=False)
    reference_slots:Mapped[list]=mapped_column(JSON,nullable=False)
    cover_id:Mapped[str|None]=mapped_column(ForeignKey("max_media_objects.id"),nullable=True)
    status:Mapped[str]=mapped_column(String(16),nullable=False,index=True)
    revision:Mapped[int]=mapped_column(Integer,nullable=False,default=1)
    public_key:Mapped[str]=mapped_column(String(36),nullable=False,unique=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False,default=lambda:datetime.now(timezone.utc))
    published_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)


class GenerationJob(Base):
    __tablename__ = "max_generation_jobs"
    __table_args__ = (
        UniqueConstraint("user_id", "request_key", name="uq_generation_request"),
        Index("uq_max_generation_jobs_provider_client_id", "provider_client_id", unique=True),
        Index("ix_max_generation_ops_status_id","status","id"),
        Index("ix_max_generation_ops_kind_id","kind","id"),
        Index("ix_max_generation_ops_model_id","model_key","id"),
        Index("ix_max_finance_generation_completed_at","completed_at"),
        CheckConstraint("cost_minor > 0 OR (cost_minor = 0 AND kind IN ('analysis','assistant'))", name="ck_generation_cost"),
        CheckConstraint("status IN ('pending','submitting','processing','unknown','done','failed')", name="ck_generation_status"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("max_users.id"), nullable=False, index=True)
    request_key: Mapped[str] = mapped_column(String(128), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    model_key: Mapped[str] = mapped_column(ForeignKey("max_catalog_models.key"), nullable=False)
    catalog_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    cost_minor: Mapped[int] = mapped_column(BigInteger, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    trend_source_id: Mapped[int | None] = mapped_column(ForeignKey("max_curated_trends.id"),nullable=True,index=True)
    repeat_source_id: Mapped[int | None] = mapped_column(ForeignKey("max_generation_jobs.id"),nullable=True,index=True)
    root_source_id: Mapped[int | None] = mapped_column(ForeignKey("max_generation_jobs.id"),nullable=True,index=True)
    root_author_id: Mapped[int | None] = mapped_column(ForeignKey("max_users.id"),nullable=True)
    provider_task_id: Mapped[str | None] = mapped_column(String(256), nullable=True)
    provider_client_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    poll_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MarketTaskClaim(Base):
    """Opaque KIE task IDs can be bound to only one local job, permanently."""
    __tablename__="max_market_task_claims"
    task_id:Mapped[str]=mapped_column(String(256),primary_key=True)
    job_id:Mapped[int]=mapped_column(ForeignKey("max_generation_jobs.id"),nullable=False,unique=True)


class MarketUploadBinding(Base):
    """Private ordered upload evidence, no upstream URLs or raw media stored."""
    __tablename__="max_market_upload_bindings"
    job_id:Mapped[int]=mapped_column(ForeignKey("max_generation_jobs.id"),primary_key=True)
    evidence:Mapped[list]=mapped_column(JSON,nullable=False)


class FeedRewardPolicy(Base):
    __tablename__="max_feed_reward_policy"
    id:Mapped[int]=mapped_column(Integer,primary_key=True)
    revision:Mapped[int]=mapped_column(Integer,nullable=False)
    enabled:Mapped[bool]=mapped_column(Boolean,nullable=False)
    reward_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    __table_args__=(CheckConstraint("reward_minor >= 0",name="ck_max_feed_reward_policy_amount"),)


class FeedRewardPolicyChange(Base):
    __tablename__="max_feed_reward_policy_changes"
    revision:Mapped[int]=mapped_column(Integer,primary_key=True)
    actor_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False)
    before:Mapped[dict]=mapped_column(JSON,nullable=False)
    after:Mapped[dict]=mapped_column(JSON,nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class FeedRewardIntent(Base):
    __tablename__="max_feed_reward_intents"
    __table_args__=(CheckConstraint("amount_minor > 0 AND remixer_id != author_id",name="ck_max_feed_reward_intent"),)
    generation_id:Mapped[int]=mapped_column(ForeignKey("max_generation_jobs.id"),primary_key=True)
    source_id:Mapped[int]=mapped_column(ForeignKey("max_generation_jobs.id"),nullable=False)
    root_id:Mapped[int]=mapped_column(ForeignKey("max_generation_jobs.id"),nullable=False)
    author_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    remixer_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False)
    publication_key:Mapped[str]=mapped_column(String(36),nullable=False)
    policy_revision:Mapped[int]=mapped_column(Integer,nullable=False)
    amount_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    status:Mapped[str]=mapped_column(String(16),nullable=False,index=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    settled_at:Mapped[datetime|None]=mapped_column(DateTime(timezone=True),nullable=True)


class FeedFundingClaim(Base):
    """Immutable observation at new repeat admission, never an entitlement."""
    __tablename__="max_feed_funding_claims"
    __table_args__=(CheckConstraint("cost_minor > 0 AND remixer_id != author_id AND evidence_version = 1",name="ck_max_feed_funding_claim"),)
    generation_id:Mapped[int]=mapped_column(ForeignKey("max_generation_jobs.id"),primary_key=True)
    source_id:Mapped[int]=mapped_column(ForeignKey("max_generation_jobs.id"),nullable=False)
    root_id:Mapped[int]=mapped_column(ForeignKey("max_generation_jobs.id"),nullable=False)
    author_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False)
    remixer_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False)
    debit_id:Mapped[int]=mapped_column(ForeignKey("max_wallet_entries.id"),nullable=False,unique=True)
    cost_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    ledger_digest:Mapped[str]=mapped_column(String(64),nullable=False)
    evidence_version:Mapped[int]=mapped_column(Integer,nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class FeedRewardPayout(Base):
    __tablename__="max_feed_reward_payouts"
    generation_id:Mapped[int]=mapped_column(ForeignKey("max_feed_reward_intents.generation_id"),primary_key=True)
    amount_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    credits_spent_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    balance_after_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    debt_after_minor:Mapped[int]=mapped_column(BigInteger,nullable=False)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    __table_args__=(CheckConstraint("amount_minor > 0 AND credits_spent_minor > 0 AND balance_after_minor >= 0 AND debt_after_minor >= 0",name="ck_max_feed_reward_payout"),)


class MediaObject(Base):
    __tablename__ = "max_media_objects"
    __table_args__ = (CheckConstraint("purpose IN ('reference','result')", name="ck_media_purpose"),
                      CheckConstraint("size_bytes > 0", name="ck_media_size"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("max_users.id"), nullable=False, index=True)
    purpose: Mapped[str] = mapped_column(String(16), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    content_type: Mapped[str] = mapped_column(String(128), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_us: Mapped[int | None] = mapped_column(BigInteger,nullable=True)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class MediaUploadGate(Base):
    __tablename__="max_media_upload_gate"
    id:Mapped[int]=mapped_column(Integer,primary_key=True)


class MediaUploadSession(Base):
    __tablename__="max_media_upload_sessions"
    __table_args__=(UniqueConstraint("user_id","request_key",name="uq_max_upload_request"),
        CheckConstraint("status IN ('active','complete','expired')",name="ck_max_upload_status"),
        CheckConstraint("size_bytes > 0",name="ck_max_upload_size"))
    id:Mapped[str]=mapped_column(String(36),primary_key=True)
    user_id:Mapped[int]=mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    request_key:Mapped[str]=mapped_column(String(64),nullable=False)
    filename:Mapped[str]=mapped_column(String(255),nullable=False)
    content_type:Mapped[str]=mapped_column(String(128),nullable=False)
    size_bytes:Mapped[int]=mapped_column(Integer,nullable=False)
    manifest_sha256:Mapped[str]=mapped_column(String(64),nullable=False)
    status:Mapped[str]=mapped_column(String(16),nullable=False,index=True)
    expires_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    media_id:Mapped[str|None]=mapped_column(ForeignKey("max_media_objects.id"),nullable=True,unique=True)


class MediaUploadChunk(Base):
    __tablename__="max_media_upload_chunks"
    session_id:Mapped[str]=mapped_column(ForeignKey("max_media_upload_sessions.id",ondelete="CASCADE"),primary_key=True)
    index:Mapped[int]=mapped_column(Integer,primary_key=True)
    sha256:Mapped[str]=mapped_column(String(64),nullable=False)
    data:Mapped[bytes]=mapped_column(LargeBinary,nullable=False)


class FeedPublication(Base):
    __tablename__ = "max_feed_publications"
    generation_id: Mapped[int] = mapped_column(ForeignKey("max_generation_jobs.id"),primary_key=True)
    public_key: Mapped[str] = mapped_column(String(36),unique=True,nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),default=lambda: datetime.now(timezone.utc),nullable=False)


class MaxChannelRegistry(Base):
    """Only authenticated MAX bot-added/removed events; no inferred actor."""
    __tablename__='max_channel_registry'
    chat_id:Mapped[int]=mapped_column(BigInteger,primary_key=True,autoincrement=False)
    event_stamp:Mapped[int]=mapped_column(BigInteger,nullable=False)
    active:Mapped[bool]=mapped_column(Boolean,nullable=False)


class ChannelShareIntent(Base):
    __tablename__='max_channel_share_intents'
    __table_args__=(
        CheckConstraint("state IN ('discover_queued','discovering','choose','preview_queued','previewing','ready','queued','sending','sent','rejected','unknown','cancelled','expired')",name='ck_max_channel_share_state'),
        Index('ix_max_channel_share_state_created','state','created_at'),
        Index('ix_max_channel_share_actor_source','actor_id','source_job_id'),
    )
    id:Mapped[str]=mapped_column(String(36),primary_key=True)
    actor_id:Mapped[int]=mapped_column(ForeignKey('max_users.id'),nullable=False)
    event_key:Mapped[str]=mapped_column(String(64),nullable=False,unique=True)
    source_job_id:Mapped[int]=mapped_column(Integer,nullable=False)
    source_key:Mapped[str]=mapped_column(String(36),nullable=False)
    state:Mapped[str]=mapped_column(String(24),nullable=False)
    revision:Mapped[int]=mapped_column(Integer,nullable=False)
    choices:Mapped[list]=mapped_column(JSON,nullable=False)
    target_chat_id:Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    target_stamp:Mapped[int|None]=mapped_column(BigInteger,nullable=True)
    target_title:Mapped[str|None]=mapped_column(String(128),nullable=True)
    payload:Mapped[dict|None]=mapped_column(JSON,nullable=True)
    confirm_nonce:Mapped[str|None]=mapped_column(String(32),nullable=True)
    post_mid:Mapped[str|None]=mapped_column(String(256),nullable=True)
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    expires_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=False)


class FeedLike(Base):
    __tablename__ = "max_feed_likes"
    generation_id: Mapped[int] = mapped_column(ForeignKey("max_feed_publications.generation_id",ondelete="CASCADE"),primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("max_users.id"),primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),default=lambda: datetime.now(timezone.utc),nullable=False)


class PromptModerator(Base):
    __tablename__ = "max_prompt_moderators"
    user_id: Mapped[int] = mapped_column(ForeignKey("max_users.id"),primary_key=True)


class LibraryPrompt(Base):
    __tablename__ = "max_library_prompts"
    __table_args__ = (
        UniqueConstraint("user_id","fingerprint",name="uq_library_owner_fingerprint"),
        UniqueConstraint("source_job_id",name="uq_library_source_job"),
        CheckConstraint("status IN ('pending','approved','rejected','deactivated')",name="ck_library_status"),
    )
    id: Mapped[int] = mapped_column(Integer,primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("max_users.id"),nullable=False,index=True)
    model_key: Mapped[str] = mapped_column(ForeignKey("max_catalog_models.key"),nullable=False)
    source_job_id: Mapped[int | None] = mapped_column(ForeignKey("max_generation_jobs.id"),nullable=True)
    fingerprint: Mapped[str] = mapped_column(String(64),nullable=False)
    title: Mapped[str] = mapped_column(String(120),nullable=False)
    description: Mapped[str] = mapped_column(String(500),nullable=False)
    prompt_text: Mapped[str] = mapped_column(String(20000),nullable=False)
    category: Mapped[str] = mapped_column(String(16),nullable=False)
    cover_media_id: Mapped[str | None] = mapped_column(ForeignKey("max_media_objects.id"),nullable=True)
    public_key: Mapped[str] = mapped_column(String(36),unique=True,nullable=False)
    status: Mapped[str] = mapped_column(String(16),nullable=False,index=True)
    reject_reason: Mapped[str | None] = mapped_column(String(500),nullable=True)
    moderator_id: Mapped[int | None] = mapped_column(ForeignKey("max_users.id"),nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),default=lambda:datetime.now(timezone.utc),nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True),default=lambda:datetime.now(timezone.utc),nullable=False)


class LibraryTag(Base):
    __tablename__ = "max_library_tags"
    prompt_id: Mapped[int] = mapped_column(ForeignKey("max_library_prompts.id",ondelete="CASCADE"),primary_key=True)
    tag: Mapped[str] = mapped_column(String(40),primary_key=True,index=True)


class LibraryReaction(Base):
    __tablename__ = "max_library_reactions"
    __table_args__ = (CheckConstraint("kind IN ('like','use')",name="ck_library_reaction_kind"),)
    prompt_id: Mapped[int] = mapped_column(ForeignKey("max_library_prompts.id",ondelete="CASCADE"),primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("max_users.id"),primary_key=True)
    kind: Mapped[str] = mapped_column(String(8),primary_key=True)


class Store:
    def __init__(self, database_url: str):
        if not database_url or not database_url.startswith(("sqlite://", "postgresql+psycopg://")):
            raise ValueError("A separate MAX database URL is required")
        self.model_policy = None # explicitly injected only by the public MAX factory
        self.engine = create_engine(database_url, pool_pre_ping=True, hide_parameters=True)
        if self.engine.dialect.name == "sqlite":
            @event.listens_for(self.engine, "connect")
            def enable_foreign_keys(connection, _record):
                cursor = connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()
                # SQLite lower() is ASCII-only; native public search must support Russian.
                connection.create_function("apix_casefold",1,lambda value: value.casefold() if isinstance(value,str) else value,deterministic=True)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        self.insert = sqlite_insert if self.engine.dialect.name == "sqlite" else pg_insert

    def model_allowed(self,row):
        return row is not None and (self.model_policy is None or self.model_policy.allows(row))

    def model_listed(self,row):
        return row is not None and (self.model_policy is None or self.model_policy.listed(row))

    def available_model_keys(self,s):
        rows=s.scalars(select(CatalogModel).where(CatalogModel.enabled.is_(True))).all()
        return [r.key for r in rows if self.model_allowed(r)]

    def initialize_local_schema(self):
        # Explicit local-only initialization; no production auto-migrations.
        if self.engine.dialect.name != "sqlite":
            raise ValueError("Use reviewed migrations for PostgreSQL")
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as conn:
            conn.exec_driver_sql("CREATE TRIGGER IF NOT EXISTS max_user_access_update_locked BEFORE UPDATE ON max_user_access_events BEGIN SELECT RAISE(ABORT,'Immutable MAX access audit'); END")
            conn.exec_driver_sql("CREATE TRIGGER IF NOT EXISTS max_user_access_delete_locked BEFORE DELETE ON max_user_access_events BEGIN SELECT RAISE(ABORT,'Immutable MAX access audit'); END")
            for table in ("max_manual_credit_intents","max_manual_credit_applied","max_feed_funding_claims"):
                for action in ("UPDATE","DELETE"):
                    conn.exec_driver_sql(f"CREATE TRIGGER IF NOT EXISTS {table}_{action.lower()}_locked BEFORE {action} ON {table} BEGIN SELECT RAISE(ABORT,'Immutable MAX credit audit'); END")

    @contextmanager
    def transaction(self):
        with self.sessions.begin() as session:
            yield session

    def get_or_create(self, session: Session, identity: Identity, *, referral_enabled=False, referral_risk_enabled=False) -> User:
        stmt = self.insert(User).values(
            max_user_id=identity.max_user_id, chat_id=identity.chat_id,
            first_name=identity.first_name, last_name=identity.last_name,
            username=identity.username, language=identity.language, credits_minor=0,
        ).on_conflict_do_nothing(index_elements=[User.max_user_id])
        created=session.scalar(stmt.returning(User.id)) is not None
        user = session.scalar(select(User).where(User.max_user_id == identity.max_user_id))
        if user is None:
            raise RuntimeError("Account creation failed")
        # No client-controlled balance, role or internal ID. Do not overwrite
        # saved language preferences or private chat with missing signed values.
        if identity.chat_id is not None:
            user.chat_id = identity.chat_id
        if created and referral_enabled:
            from .referrals import ReferralService
            ReferralService(self,enabled=True,risk_enabled=referral_risk_enabled).attribute_in(session,user.id,identity.start_param)
        return user

    def queue_reply(self, session: Session, event_key: str, user: User, payload: dict) -> bool:
        stmt = self.insert(BotReply).values(
            event_key=event_key, max_user_id=user.max_user_id, payload=payload,
            status="pending", created_at=datetime.now(timezone.utc),
        ).on_conflict_do_nothing(index_elements=[BotReply.event_key])
        return session.scalar(stmt.returning(BotReply.id)) is not None

    def catalog(self, kind: str) -> list[dict]:
        with self.transaction() as session:
            rows = session.scalars(select(CatalogModel).where(
                CatalogModel.kind == kind, CatalogModel.enabled.is_(True)
            ).order_by(CatalogModel.key)).all()
            public=[]
            for row in rows:
                if not self.model_allowed(row):continue
                spec=row.contract.get('generation')
                if not isinstance(spec,dict) or spec.get('verified') is not True:continue
                # Never expose private provider mapping details to the client.
                value={k:v for k,v in row.contract.items() if k not in ('generation','provider','routes','candidate_evidence')}
                value.update(key=row.key,native_generation=True,available_in_studio=True,
                    native_omni=bool(spec.get('reference_limits')),native_typed_references=spec.get('reference_policy') is not None,reference_limits=spec.get('reference_limits',{}),generate_audio_option=spec.get('generate_audio_option',False),
                    max_prompt=spec.get('max_prompt'),require_billed_duration=spec.get('require_billed_duration',False),
                    modes=spec.get('modes',[]),counts=spec.get('counts',[]),max_refs=spec.get('max_refs',0),
                    aspect_ratios=spec.get('aspect_ratio',[]),aspect_ratio_modes=spec.get('aspect_ratio_modes') or spec.get('modes',[]),quality_by_mode=spec.get('quality_by_mode',{}),aspect_ratio_min_refs=spec.get('aspect_ratio_min_refs',0),duration_options=spec.get('duration',[]),
                    resolution_options=spec.get('resolution',[]),quality_options=[{'value':x,**({'credits':spec['quality_price_minor'][x]/100} if x in spec.get('quality_price_minor',{}) else {})} for x in spec.get('quality',[])],
                    is_per_second=spec.get('pricing') in ('per_second','per_second_with_video_refs'),price_per_output=spec.get('pricing')=='fixed' and spec.get('fixed_bundle_outputs') is None and not spec.get('task_price_for_counts',False),fixed_bundle_outputs=spec.get('fixed_bundle_outputs'),task_price_for_counts=spec.get('task_price_for_counts',False))
                if spec.get('quality_price_minor'):value['quality_prices']={k:v/100 for k,v in spec['quality_price_minor'].items()}
                if value['is_per_second']:
                    value['credits_per_sec']=value.get('credits')
                    if spec.get('resolution_price_minor'):
                        value['resolution_credits_per_sec']={k:v/100 for k,v in spec['resolution_price_minor'].items()}
                        value['price_table']={k:{str(d):v*d/100 for d in spec.get('duration',[])} for k,v in spec['resolution_price_minor'].items()}
                public.append(value)
            return public


def profile(user: User) -> dict:
    return {
        "id": user.id, "max_user_id": str(user.max_user_id),
        "first_name": user.first_name, "last_name": user.last_name,
        "full_name": " ".join(filter(None, (user.first_name, user.last_name))),
        "username": user.username, "language": user.language,
        "credits": float(Decimal(user.credits_minor) / Decimal(100)),
        "credit_debt_minor": user.credit_debt_minor,
        "is_admin": False, "miniapp_ux2_available": True,
    }

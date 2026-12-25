"""Independent MAX-only account store and durable reply queue."""
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import BigInteger, Boolean, DateTime, Integer, JSON, String, create_engine, select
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
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class BotReply(Base):
    __tablename__ = "max_bot_replies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    event_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    max_user_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


class CatalogModel(Base):
    __tablename__ = "max_catalog_models"
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    contract: Mapped[dict] = mapped_column(JSON, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class Store:
    def __init__(self, database_url: str):
        if not database_url or not database_url.startswith(("sqlite://", "postgresql+psycopg://")):
            raise ValueError("A separate MAX database URL is required")
        self.engine = create_engine(database_url, pool_pre_ping=True)
        self.sessions = sessionmaker(self.engine, expire_on_commit=False)
        self.insert = sqlite_insert if self.engine.dialect.name == "sqlite" else pg_insert

    def initialize_local_schema(self):
        # Explicit local-only initialization; no production auto-migrations.
        if self.engine.dialect.name != "sqlite":
            raise ValueError("Use reviewed migrations for PostgreSQL")
        Base.metadata.create_all(self.engine)

    @contextmanager
    def transaction(self):
        with self.sessions.begin() as session:
            yield session

    def get_or_create(self, session: Session, identity: Identity) -> User:
        stmt = self.insert(User).values(
            max_user_id=identity.max_user_id, chat_id=identity.chat_id,
            first_name=identity.first_name, last_name=identity.last_name,
            username=identity.username, language=identity.language, credits_minor=0,
        ).on_conflict_do_nothing(index_elements=[User.max_user_id])
        session.execute(stmt)
        user = session.scalar(select(User).where(User.max_user_id == identity.max_user_id))
        if user is None:
            raise RuntimeError("Account creation failed")
        # No client-controlled balance, role or internal ID. Do not overwrite
        # saved language preferences or private chat with missing signed values.
        if identity.chat_id is not None:
            user.chat_id = identity.chat_id
        return user

    def queue_reply(self, session: Session, event_key: str, user: User, payload: dict) -> bool:
        stmt = self.insert(BotReply).values(
            event_key=event_key, max_user_id=user.max_user_id, payload=payload,
            status="pending", created_at=datetime.now(timezone.utc),
        ).on_conflict_do_nothing(index_elements=[BotReply.event_key])
        return session.execute(stmt).rowcount == 1

    def catalog(self, kind: str) -> list[dict]:
        with self.transaction() as session:
            rows = session.scalars(select(CatalogModel).where(
                CatalogModel.kind == kind, CatalogModel.enabled.is_(True)
            ).order_by(CatalogModel.key)).all()
            return [{**row.contract, "key": row.key} for row in rows]


def profile(user: User) -> dict:
    return {
        "id": user.id, "max_user_id": str(user.max_user_id),
        "first_name": user.first_name, "last_name": user.last_name,
        "full_name": " ".join(filter(None, (user.first_name, user.last_name))),
        "username": user.username, "language": user.language,
        "credits": float(Decimal(user.credits_minor) / Decimal(100)),
        "is_admin": False, "miniapp_ux2_available": True,
    }

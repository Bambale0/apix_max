import os
from alembic import context
from sqlalchemy import create_engine
from apix_max.db import Base

url = os.environ["APIX_MAX_DATABASE_URL"]
if not url.startswith(("sqlite://", "postgresql+psycopg://")):
    raise ValueError("A separate MAX database URL is required")
if context.is_offline_mode():
    context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()

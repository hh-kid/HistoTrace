import os
from collections.abc import Iterator
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine, make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


class Base(DeclarativeBase):
    pass


load_dotenv(Path(__file__).resolve().parents[1] / ".env")
database_url = os.getenv("PATHOLOGY_DATABASE_URL")
if not database_url:
    raise RuntimeError("请在 backend/.env 或环境变量中设置 PATHOLOGY_DATABASE_URL")
url = make_url(database_url)
if url.drivername != "postgresql+psycopg":
    raise RuntimeError("PATHOLOGY_DATABASE_URL 必须使用 postgresql+psycopg")

engine = create_engine(url, pool_pre_ping=True, hide_parameters=True)
SessionLocal = sessionmaker(engine)


def get_session() -> Iterator[Session]:
    with SessionLocal() as session:
        yield session

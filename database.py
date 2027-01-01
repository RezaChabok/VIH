from sqlalchemy import BigInteger, Column, Computed, DateTime, Index, Integer, JSON, MetaData, String, Table, Text, create_engine, inspect
from sqlalchemy.dialects import mysql
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy import text as sql_text
import os
from datetime import datetime


def create_database_engine():
    database_url = os.getenv("DATABASE_URL")
    if database_url:
        url = make_url(database_url)
        if url.get_backend_name() in ("mysql", "mariadb"):
            url = url.update_query_dict({"charset": "utf8mb4"})
            return create_engine(url, pool_pre_ping=True, pool_recycle=240)
        return create_engine(url)

    database_host = os.getenv("DATABASE_HOST")
    if database_host:
        database_url = URL.create(
            drivername="postgresql+psycopg2",
            username=os.getenv("DATABASE_USER", "vih_user"),
            password=os.getenv("DATABASE_PASSWORD"),
            host=database_host,
            port=int(os.getenv("DATABASE_PORT", "5432")),
            database=os.getenv("DATABASE_NAME", "vih_db"),
        )
        return create_engine(database_url)

    return create_engine("sqlite:///security_feed.db")


Base = declarative_base()
_MYSQL_ENGINES = ("mysql", "mariadb")
_MYSQL_TABLE_OPTIONS = {"mysql_engine": "InnoDB", "mysql_charset": "utf8mb4"}

class Tweet(Base):
    __tablename__ = 'tweets'
    __table_args__ = _MYSQL_TABLE_OPTIONS
    id = Column(BigInteger, primary_key=True)
    text = Column(String().with_variant(mysql.LONGTEXT(), *_MYSQL_ENGINES))

class Post(Base):
    __tablename__ = 'posts'
    link = Column(String().with_variant(mysql.LONGTEXT(collation="utf8mb4_bin"), *_MYSQL_ENGINES),
                  primary_key=True)
    title = Column(String().with_variant(mysql.LONGTEXT(), *_MYSQL_ENGINES))
    content = Column(Text().with_variant(mysql.LONGTEXT(), *_MYSQL_ENGINES), nullable=True)
    source = Column(String(128), nullable=True)
    published_at = Column(String(64), nullable=True)
    content_sha256 = Column(String(64), nullable=True)

class Delivery(Base):
    __tablename__ = "feed_delivery"
    __table_args__ = _MYSQL_TABLE_OPTIONS
    id = Column(Integer, primary_key=True)
    destination = Column(String(16), nullable=False, index=True)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime().with_variant(mysql.DATETIME(fsp=6), *_MYSQL_ENGINES),
                        nullable=False, default=datetime.utcnow)
    delivered_at = Column(DateTime().with_variant(mysql.DATETIME(fsp=6), *_MYSQL_ENGINES))
    retry_at = Column(DateTime().with_variant(mysql.DATETIME(fsp=6), *_MYSQL_ENGINES))
    rejected_at = Column(DateTime().with_variant(mysql.DATETIME(fsp=6), *_MYSQL_ENGINES))
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(String(128))


def initialize_feed_tables(connection):
    """Keep long canonical URLs intact while enforcing their uniqueness on MySQL."""
    is_mysql = connection.dialect.name in _MYSQL_ENGINES
    if is_mysql:
        # MySQL cannot index a full TEXT primary key. The ORM still identifies
        # posts by their complete URL, with uniqueness enforced by its digest.
        posts = Table(
            "posts", MetaData(),
            Column("link", mysql.LONGTEXT(collation="utf8mb4_bin"), nullable=False),
            Column("title", mysql.LONGTEXT()),
            Column("content", mysql.LONGTEXT()),
            Column("link_digest", mysql.BINARY(32), Computed("UNHEX(SHA2(link, 256))", persisted=True),
                   unique=True),
            Index("ix_posts_link_prefix", "link", mysql_length=191),
            **_MYSQL_TABLE_OPTIONS,
        )
        posts.create(connection, checkfirst=True)
    Base.metadata.create_all(connection)
    post_columns = {column["name"] for column in inspect(connection).get_columns("posts")}
    missing_columns = {
        "content": "LONGTEXT" if is_mysql else "TEXT",
        "source": "VARCHAR(128)",
        "published_at": "VARCHAR(64)",
        "content_sha256": "VARCHAR(64)",
    }
    for name, column_type in missing_columns.items():
        if name not in post_columns:
            connection.execute(sql_text(f"ALTER TABLE posts ADD COLUMN {name} {column_type}"))


engine = create_database_engine()


def migrate_database():
    """Initialize a fresh database and upgrade existing feed tables."""
    with engine.begin() as connection:
        initialize_feed_tables(connection)


Session = sessionmaker(bind=engine)

def get_session():
    return Session()


if __name__ == "__main__":
    migrate_database()

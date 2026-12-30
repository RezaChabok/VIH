from sqlalchemy import BigInteger, Column, DateTime, Integer, JSON, String, Text, create_engine, inspect
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker, declarative_base
from sqlalchemy import text as sql_text
import os
from datetime import datetime


def create_database_engine():
    database_url = os.getenv("DATABASE_URL")
    if database_url:
        return create_engine(database_url)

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

class Tweet(Base):
    __tablename__ = 'tweets'
    id = Column(BigInteger, primary_key=True)
    text = Column(String)

class Post(Base):
    __tablename__ = 'posts'
    link = Column(String, primary_key=True)
    title = Column(String)
    content = Column(Text, nullable=True)

class Delivery(Base):
    __tablename__ = "feed_delivery"
    id = Column(Integer, primary_key=True)
    destination = Column(String(16), nullable=False, index=True)
    payload = Column(JSON, nullable=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    delivered_at = Column(DateTime)
    retry_at = Column(DateTime)
    rejected_at = Column(DateTime)
    attempts = Column(Integer, nullable=False, default=0)
    last_error = Column(String(128))


engine = create_database_engine()
def migrate_database():
    """Initialize a fresh database and upgrade existing feed tables."""
    with engine.begin() as connection:
        Base.metadata.create_all(connection)
        post_columns = {column["name"] for column in inspect(connection).get_columns("posts")}
        if "content" not in post_columns:
            connection.execute(sql_text("ALTER TABLE posts ADD COLUMN content TEXT"))


Session = sessionmaker(bind=engine)

def get_session():
    return Session()


if __name__ == "__main__":
    migrate_database()

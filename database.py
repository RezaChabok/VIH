from sqlalchemy import Column, BigInteger, String, create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker, declarative_base
import os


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

engine = create_database_engine()
Base.metadata.create_all(engine)
Session = sessionmaker(bind=engine)

def get_session():
    return Session()

from sqlalchemy import Column, Integer, MetaData, String, Table, create_engine, select, text
from sqlalchemy.ext.declarative import declarative_base  # ALLOWED moved to sqlalchemy.orm
from sqlalchemy.orm import sessionmaker

engine = create_engine("sqlite://")
metadata = MetaData(bind=engine)  # BREAK bind removed
Base = declarative_base()  # ALLOWED deprecated location
Session = sessionmaker(bind=engine)


class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    name = Column(String)


accounts = Table("accounts", metadata, autoload=True, autoload_with=engine)  # BREAK autoload removed


def run():
    rows = engine.execute("SELECT 1")  # BREAK Engine.execute removed
    with engine.connect() as conn:
        conn.execute("SELECT 1")  # BREAK plain strings are no longer executable
        conn.execute(text("SELECT 1"))
    stmt = select([User])  # BREAK list form of select() removed
    session = Session()
    user = session.query(User).get(1)  # ALLOWED Query.get is legacy
    return rows, stmt, user

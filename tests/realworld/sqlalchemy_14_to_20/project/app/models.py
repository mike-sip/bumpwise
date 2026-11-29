from sqlalchemy import Column, Integer, MetaData, Table, create_engine, select

metadata = MetaData()
users = Table("users", metadata, Column("id", Integer, primary_key=True))

engine = create_engine("sqlite://")


def run():
    engine.execute("select 1")
    return select([users])

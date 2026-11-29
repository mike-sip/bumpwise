from pydantic import BaseModel, Field


class Plain(BaseModel):
    name: str


class User(BaseModel):
    name: str
    email: str = Field(regex=r".+@.+")

    class Config:
        orm_mode = True


def load(data):
    return User.parse_obj(data)

from typing import List

from pydantic import BaseModel, Field, parse_obj_as, validator
from pydantic import BaseSettings  # BREAK moved to pydantic-settings


class Settings(BaseSettings):
    debug: bool = False


class User(BaseModel):
    name: str = Field(..., regex=r"^[a-z]+$")  # BREAK regex removed, use pattern
    kind: str = Field("user", const=True)  # BREAK const removed, use Literal
    tags: List[str] = Field(default_factory=list, min_items=0)  # ALLOWED deprecated

    class Config:
        orm_mode = True  # ALLOWED renamed to from_attributes, still works with a warning

    @validator("name")  # ALLOWED deprecated, still works
    def lower(cls, value):
        return value.lower()


def load(data):
    user = User.parse_obj(data)  # ALLOWED deprecated, still works
    users = parse_obj_as(List[User], [data])  # ALLOWED deprecated, still works
    return user, users

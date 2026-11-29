from pathlib import Path

from bumpwise.models import Location
from bumpwise.usages import default_import_name, index_usages

SRC = '''\
import pydantic as pd
from pydantic import BaseModel, Field as F
from pydantic.v1 import validator
import other

class User(BaseModel):
    name: str = F(regex="x")
    class Config:
        orm_mode = True

u = pd.BaseModel.parse_obj({})
other.BaseModel
'''


def qn(index):
    return sorted({u.qualname for u in index.usages})


def test_index_imports_attributes_and_subclass_body(tmp_path):
    (tmp_path / "app").mkdir()
    (tmp_path / "app" / "m.py").write_text(SRC)
    idx = index_usages(tmp_path, "pydantic")
    assert qn(idx) == [
        "pydantic.BaseModel",
        "pydantic.BaseModel.Config.orm_mode",
        "pydantic.BaseModel.parse_obj",
        "pydantic.Field",
        "pydantic.v1.validator",
    ]
    orm = next(u for u in idx.usages if u.qualname.endswith("orm_mode"))
    assert orm.location == Location("app/m.py", 9) and "orm_mode = True" in orm.snippet
    assert orm.snippet == "\n".join(SRC.splitlines()[5:12])


def test_excluded_dirs_not_scanned(tmp_path):
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "x.py").write_text("import pydantic\n")
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "y.py").write_text("import pydantic\n")
    assert index_usages(tmp_path, "pydantic").empty


def test_unparsable_files_are_skipped(tmp_path):  # Review Focus 2
    (tmp_path / "py2.py").write_text('print "hello"\n')
    (tmp_path / "latin.py").write_bytes(b"# \xe9\nimport pydantic\npydantic.Field\n")
    (tmp_path / "ok.py").write_text("import pydantic\npydantic.BaseModel\n")
    idx = index_usages(tmp_path, "pydantic")
    assert idx.unparsed == ["py2.py"]
    assert "pydantic.BaseModel" in qn(idx)
    assert any(u.location.path == "latin.py" for u in idx.usages)


def test_relative_imports_and_other_packages_ignored(tmp_path):
    (tmp_path / "a.py").write_text("from . import pydantic\nimport pydantic_core\n")
    assert index_usages(tmp_path, "pydantic").empty


def test_excluded_dirs_at_depth_and_posix_paths(tmp_path):
    (tmp_path / "pkg" / "node_modules").mkdir(parents=True)
    (tmp_path / "pkg" / "node_modules" / "z.py").write_text("import pydantic\n")
    (tmp_path / "pkg" / "sub").mkdir()
    (tmp_path / "pkg" / "sub" / "k.py").write_text("from pydantic import Field\n")
    idx = index_usages(tmp_path, "pydantic")
    assert [u.location for u in idx.usages] == [Location("pkg/sub/k.py", 1)]


def test_default_import_name():
    assert default_import_name("Flask-SQLAlchemy") == "flask_sqlalchemy"


def test_unreadable_files_go_to_unparsed(tmp_path, monkeypatch):
    (tmp_path / "bad.py").write_text("import pydantic\n")
    (tmp_path / "ok.py").write_text("import pydantic\npydantic.BaseModel\n")
    original = Path.read_bytes

    def flaky(self):
        if self.name == "bad.py":
            raise PermissionError("denied")
        return original(self)

    monkeypatch.setattr(Path, "read_bytes", flaky)
    idx = index_usages(tmp_path, "pydantic")
    assert idx.unparsed == ["bad.py"]
    assert "pydantic.BaseModel" in qn(idx)

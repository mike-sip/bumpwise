from pathlib import Path

import pytest

from bumpwise.models import Location
from bumpwise.usages import (
    default_import_name,
    index_usages,
    iter_python_files,
    top_level_paths,
)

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


@pytest.mark.parametrize(
    "dist,module",
    [
        ("PyYAML", "yaml"),
        ("Pillow", "PIL"),
        ("beautifulsoup4", "bs4"),
        ("python-dateutil", "dateutil"),
        ("scikit-learn", "sklearn"),
        ("PyJWT", "jwt"),
        ("python-dotenv", "dotenv"),
        ("protobuf", "google.protobuf"),
        ("opencv-python", "cv2"),
        ("opencv_python_headless", "cv2"),
        ("ruamel.yaml", "ruamel.yaml"),
        ("attrs", "attr"),
        ("msgpack-python", "msgpack"),
        ("PyMuPDF", "fitz"),
        ("pyserial", "serial"),
        ("python-magic", "magic"),
    ],
)
def test_default_import_name_known_mappings(dist, module):
    assert default_import_name(dist) == module


def test_dotted_import_name_is_indexed(tmp_path):
    (tmp_path / "a.py").write_text(
        "from google.protobuf import message\nimport google.protobuf.json_format as jf\n"
        "import google.auth\njf.MessageToJson(1)\n"
    )
    idx = index_usages(tmp_path, "google.protobuf")
    assert {u.qualname for u in idx.usages} == {
        "google.protobuf.message",
        "google.protobuf.json_format.MessageToJson",
    }


def test_unreadable_directory_is_skipped(tmp_path, monkeypatch):
    (tmp_path / "locked").mkdir()
    (tmp_path / "locked" / "x.py").write_text("import pydantic\n")
    (tmp_path / "ok.py").write_text("import pydantic\npydantic.Field\n")
    original = Path.iterdir

    def flaky(self):
        if self.name == "locked":
            raise PermissionError("denied")
        return original(self)

    monkeypatch.setattr(Path, "iterdir", flaky)
    assert [p.name for p in iter_python_files(tmp_path)] == ["ok.py"]


def test_missing_root_yields_no_files(tmp_path):
    assert list(iter_python_files(tmp_path / "absent")) == []


def _symlink_dir(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks not supported here")


def test_symlinked_directories_are_not_followed(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (real / "m.py").write_text("import pydantic\npydantic.Field\n")
    _symlink_dir(tmp_path / "alias", real)
    _symlink_dir(real / "loop", tmp_path)  # would loop forever if followed
    assert [p.relative_to(tmp_path).as_posix() for p in iter_python_files(tmp_path)] == [
        "real/m.py"
    ]
    assert [p.name for p in top_level_paths(tmp_path)] == ["real"]
    assert len(index_usages(tmp_path, "pydantic").usages) == 1


def test_directories_reported_as_symlinks_are_skipped(tmp_path, monkeypatch):
    """Same rule as above, exercised where the OS cannot create symlinks."""
    (tmp_path / "real").mkdir()
    (tmp_path / "alias").mkdir()
    (tmp_path / "real" / "m.py").write_text("import pydantic\n")
    (tmp_path / "alias" / "m.py").write_text("import pydantic\n")
    monkeypatch.setattr(Path, "is_symlink", lambda self: self.name == "alias")
    assert [p.relative_to(tmp_path).as_posix() for p in iter_python_files(tmp_path)] == [
        "real/m.py"
    ]
    assert [p.name for p in top_level_paths(tmp_path)] == ["real"]


def test_subscripted_base_class_body_is_recorded(tmp_path):
    (tmp_path / "m.py").write_text(
        "from pydantic import BaseModel\n\nclass M(BaseModel[int]):\n    class Config:\n        orm_mode = True\n",
        encoding="utf-8",
    )
    assert "pydantic.BaseModel.Config.orm_mode" in qn(index_usages(tmp_path, "pydantic"))


def test_star_import_marks_the_package_as_used(tmp_path):
    (tmp_path / "m.py").write_text("from pydantic import *\n", encoding="utf-8")
    assert not index_usages(tmp_path, "pydantic").empty


def test_line_numbers_survive_form_feeds(tmp_path):
    (tmp_path / "m.py").write_text("import pydantic\n\x0c\npydantic.BaseModel\n", encoding="utf-8")
    usage = index_usages(tmp_path, "pydantic").usages[0]
    assert usage.location.line == 3
    assert usage.snippet.split("\n")[2] == "pydantic.BaseModel"  # line 3 of the window


def test_import_below_its_use_is_resolved(tmp_path):
    (tmp_path / "m.py").write_text("def f():\n    return pd.BaseModel\n\nimport pydantic as pd\n", encoding="utf-8")
    assert "pydantic.BaseModel" in qn(index_usages(tmp_path, "pydantic"))


INSTANCES = """\
import pandas as pd
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

def run(path):
    with engine.connect() as conn:
        conn.execute("SELECT 1")
    df = pd.read_csv(path)
    df = df.append({}, ignore_index=True)
    frame = pd.DataFrame()
    frame.iteritems()
    pd.read_csv(path).dropna().to_csv("x")
    Session().query(1)
    text = "a".upper()

engine = create_engine("sqlite://")
Session = sessionmaker(bind=engine)
"""


def test_methods_of_package_objects_are_indexed(tmp_path):
    (tmp_path / "m.py").write_text(INSTANCES)
    pandas = index_usages(tmp_path, "pandas")
    assert {(u.qualname, u.location.line) for u in pandas.usages} >= {
        ("pandas.*.append", 9),
        ("pandas.DataFrame.iteritems", 11),  # constructor: the class is known
        ("pandas.*.dropna", 12),
        ("pandas.*.to_csv", 12),
    }
    assert not any(u.qualname.endswith(".upper") for u in pandas.usages)
    sqlalchemy = index_usages(tmp_path, "sqlalchemy")
    assert {(u.qualname, u.location.line) for u in sqlalchemy.usages} >= {
        ("sqlalchemy.*.connect", 6),  # engine is assigned below its use
        ("sqlalchemy.*.execute", 7),
        ("sqlalchemy.*.query", 13),
    }

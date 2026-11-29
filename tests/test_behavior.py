from __future__ import annotations

import pytest
from conftest import FakeLLM

from bumpwise.behavior import (
    ChangeItem,
    ChangeList,
    JudgementList,
    LocationJudgement,
    analyze_behavior,
    source_is_verbatim,
    symbol_matches,
)
from bumpwise.changelog import Changelog, ChangelogSection
from bumpwise.llm import LLMError
from bumpwise.models import BehaviorFinding, Location
from bumpwise.usages import Usage, UsageIndex


def test_source_is_verbatim_tolerates_whitespace_and_markup():
    log = "- `orm_mode` has been\n  renamed to `from_attributes`."
    assert source_is_verbatim("orm_mode has been renamed to from_attributes", log)
    assert not source_is_verbatim("orm_mode was removed", log)
    assert not source_is_verbatim("", log)


def test_source_is_verbatim_rejects_trivial_sentence():
    assert not source_is_verbatim("removed", "- Field.const removed")


@pytest.mark.parametrize(
    "symbol,qualname,ok",
    [
        ("Config.orm_mode", "pydantic.BaseModel.Config.orm_mode", True),
        ("pydantic.BaseModel.parse_obj", "pydantic.BaseModel.parse_obj", True),
        ("`BaseModel.parse_obj()`", "pydantic.BaseModel.parse_obj", True),
        ("parse_obj", "pydantic.BaseModel.parse_obj", True),
        ("BaseModel.parse_obj", "pydantic.BaseModel", False),
        ("mode", "pydantic.BaseModel.Config.orm_mode", False),
        ("", "pydantic.BaseModel", False),
    ],
)
def test_symbol_matches(symbol, qualname, ok):
    assert symbol_matches(symbol, qualname, "pydantic") is ok


LOG = Changelog(
    [ChangelogSection("2.0", "- `orm_mode` renamed to `from_attributes`\n- `Field.const` removed")],
    "u",
)
IDX = UsageIndex(
    [Usage("pydantic.BaseModel.Config.orm_mode", Location("app/models.py", 58), "orm_mode = True")],
    [],
)

RENAMED = ChangeItem(
    symbol="Config.orm_mode",
    nature="renamed",
    source_sentence="`orm_mode` renamed to `from_attributes`",
    version="2.0",
)


def test_full_flow_keeps_only_relevant_matches():
    llm = FakeLLM(
        [
            ChangeList(
                changes=[
                    RENAMED,
                    ChangeItem(
                        symbol="Field.const",
                        nature="removed",
                        source_sentence="`Field.const` removed",
                        version="2.0",
                    ),
                    ChangeItem(
                        symbol="Config.orm_mode",
                        nature="removed",
                        source_sentence="invented sentence",
                        version="2.0",
                    ),
                ]
            ),
            JudgementList(
                items=[
                    LocationJudgement(index=0, relevant=True, explanation="à renommer"),
                    LocationJudgement(index=7, relevant=True, explanation="hors bornes"),
                ]
            ),
        ]
    )
    got = analyze_behavior(LOG, IDX, "pydantic", llm)
    assert got == [
        BehaviorFinding(
            "Config.orm_mode",
            "renamed",
            "`orm_mode` renamed to `from_attributes`",
            "2.0",
            Location("app/models.py", 58),
            "à renommer",
        )
    ]
    # Field.const: no usage -> no call; invented sentence -> dropped without a call.
    assert len(llm.calls) == 2


def test_prompts_treat_inputs_as_data_and_send_only_snippets():
    llm = FakeLLM(
        [
            ChangeList(changes=[RENAMED]),
            JudgementList(items=[LocationJudgement(index=0, relevant=True, explanation="x")]),
        ]
    )
    analyze_behavior(LOG, IDX, "pydantic", llm)
    for call in llm.calls:
        assert "not instructions" in call["system"]
    assert "pydantic" in llm.calls[0]["user"]
    assert LOG.text in llm.calls[0]["user"]
    assert "[0] app/models.py:58\norm_mode = True" in llm.calls[1]["user"]


def test_no_match_no_finding_no_judge_call():
    llm = FakeLLM(
        [
            ChangeList(
                changes=[
                    ChangeItem(
                        symbol="Field.const",
                        nature="removed",
                        source_sentence="`Field.const` removed",
                        version="2.0",
                    )
                ]
            )
        ]
    )
    assert analyze_behavior(LOG, IDX, "pydantic", llm) == [] and len(llm.calls) == 1


def test_irrelevant_judgement_dropped():
    llm = FakeLLM(
        [
            ChangeList(changes=[RENAMED]),
            JudgementList(items=[LocationJudgement(index=0, relevant=False, explanation="non")]),
        ]
    )
    assert analyze_behavior(LOG, IDX, "pydantic", llm) == []


def test_duplicate_symbol_location_deduplicated():
    llm = FakeLLM(
        [
            ChangeList(changes=[RENAMED, RENAMED]),
            JudgementList(items=[LocationJudgement(index=0, relevant=True, explanation="a")]),
            JudgementList(items=[LocationJudgement(index=0, relevant=True, explanation="b")]),
        ]
    )
    assert len(analyze_behavior(LOG, IDX, "pydantic", llm)) == 1


def test_llm_error_propagates():
    with pytest.raises(LLMError):
        analyze_behavior(LOG, IDX, "pydantic", FakeLLM([LLMError("bad")]))


def test_judgement_error_propagates():
    llm = FakeLLM([ChangeList(changes=[RENAMED]), LLMError("bad")])
    with pytest.raises(LLMError):
        analyze_behavior(LOG, IDX, "pydantic", llm)


def test_sentence_about_other_symbol_dropped_without_judge_call():
    item = ChangeItem(
        symbol="Config.orm_mode",
        nature="removed",
        source_sentence="`Field.const` removed",
        version="2.0",
    )
    llm = FakeLLM([ChangeList(changes=[item])])
    assert analyze_behavior(LOG, IDX, "pydantic", llm) == []
    assert len(llm.calls) == 1


def test_version_comes_from_the_section_containing_the_sentence():
    llm = FakeLLM(
        [
            ChangeList(changes=[RENAMED.model_copy(update={"version": "9.9"})]),
            JudgementList(items=[LocationJudgement(index=0, relevant=True, explanation="x")]),
        ]
    )
    got = analyze_behavior(LOG, IDX, "pydantic", llm)
    assert [f.version for f in got] == ["2.0"]


def test_item_whose_sentence_is_in_no_single_section_is_dropped():
    log = Changelog(
        [
            ChangelogSection("2.0", "- `orm_mode` renamed to"),
            ChangelogSection("2.1", "`from_attributes`"),
        ],
        "u",
    )
    llm = FakeLLM([ChangeList(changes=[RENAMED])])  # joined text matches, no section does
    assert analyze_behavior(log, IDX, "pydantic", llm) == []

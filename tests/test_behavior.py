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
        ("Model.dict", "pydantic.*.dict", True),  # method of an object of unknown class
        ("`Model.dict()`", "pydantic.*.dict", True),
        ("dict", "pydantic.*.dict", False),  # a bare name is too loose for an unknown class
        ("Model.json", "pydantic.*.dict", False),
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
    assert "`orm_mode` renamed to `from_attributes`" in llm.calls[0]["user"]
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
        ]
    )
    assert len(analyze_behavior(LOG, IDX, "pydantic", llm)) == 1
    assert len(llm.calls) == 2  # duplicate items are merged before the single judge call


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


def test_all_candidates_are_judged_in_one_call_with_global_indexes():
    const = ChangeItem(
        symbol="Field.const", nature="removed", source_sentence="`Field.const` removed", version="2.0"
    )
    idx = UsageIndex(
        IDX.usages + [Usage("pydantic.Field.const", Location("app/api.py", 9), "x = Field.const")],
        [],
    )
    llm = FakeLLM(
        [
            ChangeList(changes=[RENAMED, const]),
            JudgementList(
                items=[
                    LocationJudgement(index=0, relevant=False, explanation="non"),
                    LocationJudgement(index=1, relevant=True, explanation="const retiré"),
                ]
            ),
        ]
    )
    got = analyze_behavior(LOG, idx, "pydantic", llm)
    assert len(llm.calls) == 2  # one extraction + one judgement for every candidate
    assert [(f.symbol, f.location, f.explanation) for f in got] == [
        ("Field.const", Location("app/api.py", 9), "const retiré")
    ]
    judge_prompt = llm.calls[1]["user"]
    assert "[0] app/models.py:58" in judge_prompt and "[1] app/api.py:9" in judge_prompt
    assert "Config.orm_mode" in judge_prompt and "`Field.const` removed" in judge_prompt


def test_extraction_only_sees_changelog_entries_naming_an_imported_symbol():
    log = Changelog(
        [
            ChangelogSection(
                "2.0",
                "- `orm_mode` renamed\n  to `from_attributes`\n- `Field.const` removed\n"
                "- Faster JSON parsing",
            ),
            ChangelogSection("2.0b1", "- Drop Python 3.7"),
        ],
        "u",
    )
    llm = FakeLLM([ChangeList(changes=[])])
    analyze_behavior(log, IDX, "pydantic", llm)
    prompt = llm.calls[0]["user"]
    assert "`orm_mode` renamed\n  to `from_attributes`" in prompt  # wrapped bullet kept whole
    assert "Field.const" not in prompt and "Faster JSON" not in prompt
    assert "Drop Python 3.7" not in prompt and "2.0b1" not in prompt


def test_no_changelog_entry_names_an_imported_symbol_means_no_ai_call():
    log = Changelog([ChangelogSection("2.0", "- `Field.const` removed\n- Faster JSON parsing")], "u")
    llm = FakeLLM([])
    assert analyze_behavior(log, IDX, "pydantic", llm) == []
    assert llm.calls == []


def test_prefilter_keeps_verbatim_check_on_the_full_changelog():
    # The cited sentence is checked against the full text, not only the excerpt.
    llm = FakeLLM(
        [
            ChangeList(changes=[RENAMED]),
            JudgementList(items=[LocationJudgement(index=0, relevant=True, explanation="x")]),
        ]
    )
    got = analyze_behavior(LOG, IDX, "pydantic", llm)
    assert [(f.symbol, f.version) for f in got] == [("Config.orm_mode", "2.0")]


def test_verbatim_tolerates_straight_versus_curly_quotes():
    log = "- `Model.dict()` don’t include “extra” fields anymore"
    assert source_is_verbatim("Model.dict() don't include \"extra\" fields anymore", log)


@pytest.mark.parametrize(
    "symbol,sentence,ok",
    [
        ("Field.min", "`Field.minimum` removed", False),  # prefix of another name: no tie
        ("Field.min", "`Field.min` removed", True),
        ("Config.orm_mode", "`orm_mode` renamed to `from_attributes`", True),
        ("parse_obj(data)", "`parse_obj` is deprecated", True),
    ],
)
def test_sentence_must_name_the_symbol_as_a_whole_word(symbol, sentence, ok):
    from bumpwise.behavior import _sentence_mentions_symbol

    item = ChangeItem(symbol=symbol, nature="removed", source_sentence=sentence, version="2.0")
    assert _sentence_mentions_symbol(item) is ok


def test_symbol_with_call_arguments_still_matches():
    assert symbol_matches("`BaseModel.parse_obj(data)`", "pydantic.BaseModel.parse_obj", "pydantic")


def test_judge_explains_in_the_comment_language():
    def run(language):
        llm = FakeLLM(
            [
                ChangeList(changes=[RENAMED]),
                JudgementList(items=[LocationJudgement(index=0, relevant=True, explanation="x")]),
            ]
        )
        analyze_behavior(LOG, IDX, "pydantic", llm, language=language)
        return llm.calls[1]["system"]

    assert "in English" in run("en")
    assert "in French" in run("fr")


def test_excerpt_keeps_whole_words_only():
    from bumpwise.behavior import _excerpt

    log = Changelog([ChangelogSection("2.0", "- `get` is removed\n- new target option\n- budget")], "u")
    idx = UsageIndex([Usage("pydantic.*.get", Location("a.py", 1), "x.get()")], [])
    assert _excerpt(log, idx, "pydantic").text == "## 2.0\n- `get` is removed"

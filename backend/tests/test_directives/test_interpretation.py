"""
Catalog lookup, rule-based and LLM interpretation, and data-aware validation of directives.
"""

import json

import pytest

from app.agents.directives.catalog import (
    METHODS, find_methods, mentions_model_training, resolve_method,
)
from app.agents.directives.parser import (
    interpret, interpret_with_rules, needs_interpretation, parse_json_object,
)
from app.agents.directives.validation import MAX_DIRECTIVES, validate_directives, validate_one

from tests.test_directives.helpers import SCHEMA, ScriptedLLM


def _one(raw):
    return validate_one(raw, SCHEMA)


# ── Catalog ───────────────────────────────────────────────────────────────────

def test_catalog_keys_are_unique_and_agents_valid():
    keys = [m.key for m in METHODS]
    assert len(keys) == len(set(keys))
    assert {m.agent for m in METHODS} == {"eda", "statistician", "visualizer"}
    assert all(m.signatures for m in METHODS)


@pytest.mark.parametrize("alias,key", [
    ("Mann-Whitney U", "mann_whitney_u"), ("mann whitney", "mann_whitney_u"), ("violin plot", "violin_plot"),
    ("K-Means", "kmeans"), ("chi-squared", "chi_square"), ("box-plot", "box_plot"), ("PCA", "pca"),
    ("one_way_anova", "one_way_anova"), ("Welch's t-test", "welch_t_test"),
])
def test_resolve_method_aliases(alias, key):
    assert resolve_method(alias).key == key


def test_resolve_unknown_method_returns_none():
    assert resolve_method("quantum fourier analysis") is None
    assert resolve_method(None) is None


def test_find_methods_prefers_longest_alias_and_keeps_positions():
    text = "Run a Welch's t-test, then a box plot"
    found = find_methods(text)
    assert [m.key for _, m in found] == ["welch_t_test", "box_plot"]
    assert text[found[1][0]:].lower().startswith("box plot")


def test_model_training_detection_is_specific():
    assert mentions_model_training("train a random forest on churn")
    assert mentions_model_training("use XGBoost")
    assert not mentions_model_training("find what predicts churn")  # a goal, not a model request


# ── Rule-based interpretation ─────────────────────────────────────────────────

def test_rules_extract_methods_columns_groups_and_parameters():
    raw = interpret_with_rules({
        "stat_tests": "Mann-Whitney U of salary by gender at 1% significance, two-sided",
        "charts": "violin plot of salary by department, histogram of age bins=25",
    }, SCHEMA)
    directives, _ = validate_directives(raw, SCHEMA)
    by_method = {d["method"]: d for d in directives}
    mw = by_method["mann_whitney_u"]
    assert (mw["columns"], mw["group_by"]) == (["salary"], "gender")
    assert mw["parameters"] == {"alpha": 0.01, "alternative": "two-sided"}
    assert (by_method["violin_plot"]["columns"], by_method["violin_plot"]["group_by"]) == (["salary"], "department")
    assert by_method["histogram"]["parameters"] == {"bins": 25}
    assert all(d["agent"] == "visualizer" for d in directives if d["method"] in ("violin_plot", "histogram"))


def test_rules_turn_model_training_into_a_rejection():
    directives, _ = validate_directives(interpret_with_rules({"eda_methods": "random forest to predict salary"}, SCHEMA), SCHEMA)
    assert directives[0]["validation"] == "rejected"
    assert "Prediction feature" in directives[0]["reason"]


def test_rules_keep_unmatched_method_field_text_as_best_effort():
    directives, _ = validate_directives(interpret_with_rules({"charts": "a sankey diagram of department flows"}, SCHEMA), SCHEMA)
    assert directives[0]["validation"] == "best_effort"
    assert directives[0]["agent"] == "visualizer"


def test_goal_text_without_methods_needs_no_interpretation():
    assert not needs_interpretation({"query": "Analyze monthly sales trends"})
    assert needs_interpretation({"query": "show a box plot of salary"})
    assert needs_interpretation({"charts": "anything"})


def test_interpret_returns_none_for_plain_goals_and_never_calls_the_llm():
    llm = ScriptedLLM()
    assert interpret({"query": "Find what drives salary"}, SCHEMA, llm_factory=lambda: llm) is None
    assert llm.calls == []


# ── LLM interpretation ────────────────────────────────────────────────────────

def test_parse_json_object_tolerates_fences_prose_and_trailing_commas():
    assert parse_json_object('```json\n{"directives": [1, 2,],}\n```') == {"directives": [1, 2]}
    assert parse_json_object('Sure! {"a": 1} hope that helps') == {"a": 1}
    assert parse_json_object("no json here") is None


def test_llm_interpretation_is_validated_against_the_data():
    llm = ScriptedLLM(json.dumps({"directives": [
        {"method": "mann_whitney_u", "agent": "statistician", "columns": ["Salary"], "group_by": "gender",
         "parameters": {"alpha": 0.01}, "source_text": "MWU salary by gender", "source_field": "query"},
        {"method": "independent_t_test", "columns": ["salary"], "group_by": "department",
         "source_text": "t-test by department", "source_field": "query"},
        {"method": None, "model_training": True, "source_text": "random forest", "source_field": "query"},
    ]}))
    doc = interpret({"query": "MWU salary by gender at 1%; t-test by department; random forest"}, SCHEMA,
                    llm_factory=lambda: llm)
    assert doc["interpreter"] == "llm"
    d1, d2, d3 = doc["directives"]
    assert d1["validation"] == "adjusted" and d1["columns"] == ["salary"]          # 'Salary' matched to 'salary'
    assert d2["validation"] == "rejected" and "One-way ANOVA" in d2["reason"]      # 5 departments
    assert d3["validation"] == "rejected"
    assert llm.calls[0][1] == {"timeout": 45}                                     # per-call timeout is passed


def test_llm_failure_falls_back_to_rules_with_a_warning():
    llm = ScriptedLLM(RuntimeError("quota exhausted"))
    doc = interpret({"charts": "box plot of salary by department"}, SCHEMA, llm_factory=lambda: llm)
    assert doc["interpreter"] == "rules"
    assert doc["directives"][0]["method"] == "box_plot"
    assert any("keyword" in w for w in doc["warnings"])


def test_llm_garbage_output_falls_back_to_rules():
    doc = interpret({"stat_tests": "kruskal of salary by department"}, SCHEMA,
                    llm_factory=lambda: ScriptedLLM("I cannot help with that"))
    assert doc["interpreter"] == "rules" and doc["directives"][0]["method"] == "kruskal_wallis"


def test_empty_llm_answer_for_method_fields_uses_rules():
    doc = interpret({"charts": "heatmap of correlations"}, SCHEMA,
                    llm_factory=lambda: ScriptedLLM('{"directives": []}'))
    assert doc["interpreter"] == "rules"
    assert doc["directives"][0]["method"] == "heatmap"


# ── Validation ────────────────────────────────────────────────────────────────

def test_unknown_column_is_rejected_with_available_columns():
    d = _one({"method": "box_plot", "columns": ["income"]})
    assert d["validation"] == "rejected" and "income" in d["reason"] and "salary" in d["reason"]


def test_close_column_name_is_adjusted_with_a_note():
    d = _one({"method": "histogram", "columns": ["salry"]})
    assert d["validation"] == "adjusted" and d["columns"] == ["salary"]
    assert "salry" in d["notes"][0]


def test_two_group_test_on_many_groups_suggests_alternative():
    d = _one({"method": "mann_whitney_u", "columns": ["salary"], "group_by": "department"})
    assert d["validation"] == "rejected" and "Kruskal-Wallis" in d["reason"]


def test_rejections_keep_the_requested_columns_and_label_for_display():
    from app.agents.directives.prompting import describe
    ttest = _one({"method": "independent_t_test", "columns": ["salary"], "group_by": "department"})
    model = _one({"model_training": True, "source_text": "random forest", "target": "salary", "columns": ["salary"]})
    assert ttest["validation"] == "rejected"
    assert describe(ttest, with_text=False) == "Independent t-test — column: salary; grouped by: department"
    assert describe(model, with_text=False) == "Model training"


def test_missing_group_message_uses_real_columns_and_no_angle_brackets():
    d = _one({"method": "independent_t_test", "columns": ["salary"]})  # no grouping column given
    assert d["validation"] == "rejected"
    assert 'e.g. "Independent t-test of salary by gender"' in d["reason"]  # gender has exactly 2 groups
    assert "<" not in d["reason"] and ">" not in d["reason"]


def test_numeric_method_on_text_column_is_rejected():
    d = _one({"method": "violin_plot", "columns": ["department"]})
    assert d["validation"] == "rejected" and "text" in d["reason"]


def test_grouping_column_is_inferred_from_the_columns():
    d = _one({"method": "one_way_anova", "columns": ["salary", "department"]})
    assert (d["columns"], d["group_by"], d["validation"]) == (["salary"], "department", "adjusted")


def test_between_columns_folds_back_for_methods_without_groups():
    d = _one({"method": "spearman_correlation", "columns": ["age"], "group_by": "n_projects"})
    assert d["validation"] == "accepted" and d["columns"] == ["age", "n_projects"]


@pytest.mark.parametrize("params,expected", [
    ({"alpha": "1%"}, 0.01), ({"alpha": 5}, 0.05), ({"alpha": 0.01}, 0.01), ({"confidence": "99%"}, 0.01),
])
def test_alpha_forms_are_normalised(params, expected):
    d = _one({"method": "kruskal_wallis", "columns": ["salary"], "group_by": "department", "parameters": params})
    assert d["parameters"]["alpha"] == pytest.approx(expected)


def test_out_of_range_parameter_rejects_the_directive():
    d = _one({"method": "kmeans", "parameters": {"n_clusters": 500}})
    assert d["validation"] == "rejected" and "n_clusters" in d["reason"]


def test_unsupported_parameter_is_ignored_with_a_note():
    d = _one({"method": "box_plot", "columns": ["salary"], "parameters": {"color": "red"}})
    assert d["validation"] == "adjusted" and d["parameters"] == {}
    assert "color" in d["notes"][0]


def test_logistic_regression_needs_a_binary_target():
    ok = _one({"method": "logistic_regression", "target": "churned", "columns": ["age", "salary"]})
    bad = _one({"method": "logistic_regression", "target": "department", "columns": ["age"]})
    assert ok["validation"] == "accepted" and ok["target"] == "churned"
    assert bad["validation"] == "rejected" and "exactly 2" in bad["reason"]


def test_datetime_column_is_found_automatically():
    d = _one({"method": "seasonal_decomposition", "columns": ["salary"], "parameters": {"period": 12}})
    assert d["datetime_column"] == "hire_date" and d["validation"] == "adjusted"


def test_duplicates_are_removed_and_the_list_is_capped():
    raw = [{"method": "histogram", "columns": ["salary"]}] * 3 + [
        {"method": "histogram", "columns": ["age"], "parameters": {"bins": b}} for b in range(5, 25)]
    directives, warnings = validate_directives(raw, SCHEMA)
    assert len(directives) == MAX_DIRECTIVES
    assert [d["id"] for d in directives[:2]] == ["D1", "D2"]
    assert warnings and str(MAX_DIRECTIVES) in warnings[0]

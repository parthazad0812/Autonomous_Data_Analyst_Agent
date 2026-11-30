"""
Method catalog for user-directed analysis.

Every method a user can request by name: which agent performs it, what columns it needs,
which parameters it accepts, and which calls in generated code prove it was performed.
The catalog is deterministic; the LLM only maps free text onto these keys.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

AGENTS = ("eda", "statistician", "visualizer")
AGENT_LABELS = {"eda": "EDA", "statistician": "Statistician", "visualizer": "Visualizer"}


@dataclass(frozen=True)
class Param:
    name: str
    kind: str                       # float | int | bool | choice
    min: float | None = None
    max: float | None = None
    choices: tuple[str, ...] = ()
    kwarg: str | None = None        # keyword that carries it in code, e.g. bins=30
    aliases: tuple[str, ...] = ()   # other words users use for it


@dataclass(frozen=True)
class Signature:
    """A call that proves the method ran: final attribute name, optionally with a keyword (and value)."""
    call: str
    kwarg: str | None = None
    value: str | bool | None = None


@dataclass(frozen=True)
class Needs:
    min_columns: int = 0            # 0 = may run on all suitable columns
    max_columns: int | None = None
    kind: str = "any"               # numeric | categorical | any (type of `columns`)
    group: str = "none"             # none | optional | required
    group_levels: tuple[int, int | None] = (2, None)
    target: str = "none"            # none | numeric | binary | any
    datetime: bool = False          # needs a date/time column
    column_levels: tuple[int, int | None] | None = None   # categorical columns: allowed level counts


@dataclass(frozen=True)
class Method:
    key: str
    label: str
    agent: str
    aliases: tuple[str, ...]
    needs: Needs
    params: tuple[Param, ...] = ()
    signatures: tuple[Signature, ...] = ()
    evidence_any: tuple[str, ...] = ()   # a tagged finding must carry one of these evidence keys
    instruction: str = ""                # extra guidance given to the agent
    alternative: str | None = None       # suggested method when the data does not fit


ALPHA = Param("alpha", "float", 0.0001, 0.5, aliases=("significance", "significance level", "confidence"))
ALTERNATIVE = Param("alternative", "choice", choices=("two-sided", "less", "greater"), kwarg="alternative")

_TEST_EVIDENCE = ("p_value", "pvalue", "p")
_CHART_EVIDENCE = ()  # charts are verified through the saved image

S = Signature
M = Method
N = Needs

METHODS: tuple[Method, ...] = (
    # ── Statistician ──────────────────────────────────────────────────────────
    M("independent_t_test", "Independent t-test", "statistician",
      ("t-test", "t test", "ttest", "student's t-test", "students t test", "independent t-test",
       "independent samples t-test", "two-sample t-test", "two sample t test", "unpaired t-test"),
      N(1, 1, "numeric", "required", (2, 2)), (ALPHA, ALTERNATIVE, Param("equal_var", "bool", kwarg="equal_var")),
      (S("ttest_ind"), S("ttest")), _TEST_EVIDENCE, alternative="one_way_anova"),
    M("welch_t_test", "Welch's t-test", "statistician",
      ("welch", "welch's t-test", "welch t test", "welchs t-test", "unequal variance t-test"),
      N(1, 1, "numeric", "required", (2, 2)), (ALPHA, ALTERNATIVE),
      (S("ttest_ind", "equal_var", False), S("ttest", "correction")), _TEST_EVIDENCE,
      instruction="call scipy.stats.ttest_ind(..., equal_var=False)", alternative="one_way_anova"),
    M("paired_t_test", "Paired t-test", "statistician",
      ("paired t-test", "paired t test", "dependent t-test", "repeated measures t-test"),
      N(2, 2, "numeric"), (ALPHA, ALTERNATIVE), (S("ttest_rel"),), _TEST_EVIDENCE),
    M("one_sample_t_test", "One-sample t-test", "statistician",
      ("one-sample t-test", "one sample t test", "single sample t-test"),
      N(1, 1, "numeric"), (ALPHA, ALTERNATIVE, Param("popmean", "float", aliases=("population mean", "mu", "test value"))),
      (S("ttest_1samp"),), _TEST_EVIDENCE),
    M("mann_whitney_u", "Mann-Whitney U test", "statistician",
      ("mann-whitney", "mann whitney", "mannwhitney", "mann-whitney u", "u test", "u-test",
       "wilcoxon rank-sum", "wilcoxon rank sum", "rank-sum test", "rank sum test"),
      N(1, 1, "numeric", "required", (2, 2)), (ALPHA, ALTERNATIVE),
      (S("mannwhitneyu"), S("mwu"), S("ranksums")), _TEST_EVIDENCE, alternative="kruskal_wallis"),
    M("wilcoxon_signed_rank", "Wilcoxon signed-rank test", "statistician",
      ("wilcoxon signed-rank", "wilcoxon signed rank", "signed-rank test", "signed rank test", "wilcoxon test"),
      N(2, 2, "numeric"), (ALPHA, ALTERNATIVE), (S("wilcoxon"),), _TEST_EVIDENCE),
    M("one_way_anova", "One-way ANOVA", "statistician",
      ("anova", "one-way anova", "one way anova", "analysis of variance", "f-test", "f test"),
      N(1, 1, "numeric", "required", (2, None)), (ALPHA,),
      (S("f_oneway"), S("anova_lm"), S("anova"), S("anova_oneway")), _TEST_EVIDENCE, alternative="kruskal_wallis"),
    M("kruskal_wallis", "Kruskal-Wallis H test", "statistician",
      ("kruskal", "kruskal-wallis", "kruskal wallis", "h test", "h-test"),
      N(1, 1, "numeric", "required", (2, None)), (ALPHA,), (S("kruskal"),), _TEST_EVIDENCE),
    M("tukey_hsd", "Tukey HSD post-hoc test", "statistician",
      ("tukey", "tukey hsd", "tukey's hsd", "post-hoc", "post hoc", "pairwise comparisons"),
      N(1, 1, "numeric", "required", (2, None)), (ALPHA,),
      (S("pairwise_tukeyhsd"), S("tukey_hsd"), S("pairwise_tukey")), _TEST_EVIDENCE + ("comparisons", "pairs")),
    M("chi_square", "Chi-square test of independence", "statistician",
      ("chi-square", "chi square", "chi-squared", "chi squared", "chi2", "test of independence"),
      N(2, 2, "categorical"), (ALPHA,), (S("chi2_contingency"), S("chisquare")), _TEST_EVIDENCE),
    M("fisher_exact", "Fisher's exact test", "statistician",
      ("fisher", "fisher's exact", "fishers exact", "fisher exact"),
      N(2, 2, "categorical", column_levels=(2, 2)), (ALPHA, ALTERNATIVE), (S("fisher_exact"),), _TEST_EVIDENCE,
      alternative="chi_square"),
    M("pearson_correlation", "Pearson correlation test", "statistician",
      ("pearson", "pearson correlation", "pearson's r", "pearsons r", "pearson r"),
      N(2, 2, "numeric"), (ALPHA, ALTERNATIVE), (S("pearsonr"), S("corr")),
      _TEST_EVIDENCE + ("r", "correlation", "coefficient")),
    M("spearman_correlation", "Spearman rank correlation", "statistician",
      ("spearman", "spearman correlation", "spearman's rho", "spearmans rho", "rank correlation"),
      N(2, 2, "numeric"), (ALPHA, ALTERNATIVE),
      (S("spearmanr"), S("corr", "method", "spearman")), _TEST_EVIDENCE + ("rho", "correlation", "coefficient")),
    M("kendall_tau", "Kendall's tau", "statistician",
      ("kendall", "kendall's tau", "kendalls tau", "kendall tau"),
      N(2, 2, "numeric"), (ALPHA, ALTERNATIVE),
      (S("kendalltau"), S("corr", "method", "kendall")), _TEST_EVIDENCE + ("tau", "correlation", "coefficient")),
    M("shapiro_wilk", "Shapiro-Wilk normality test", "statistician",
      ("shapiro", "shapiro-wilk", "shapiro wilk", "normality test", "test for normality", "test normality"),
      N(1, None, "numeric", "optional"), (ALPHA,), (S("shapiro"),), _TEST_EVIDENCE + ("w",)),
    M("levene", "Levene's test for equal variances", "statistician",
      ("levene", "levene's", "levenes", "equal variance test", "homogeneity of variance"),
      N(1, 1, "numeric", "required", (2, None)), (ALPHA,), (S("levene"),), _TEST_EVIDENCE),
    M("ols_regression", "Linear regression (OLS)", "statistician",
      ("linear regression", "ols", "ordinary least squares", "multiple regression", "regression analysis"),
      N(1, None, "any", target="numeric"), (ALPHA,),
      (S("OLS"), S("ols"), S("linregress")), _TEST_EVIDENCE + ("r_squared", "r2", "coefficients"),
      instruction="fit with statsmodels and report coefficients, their p-values and R-squared"),
    M("logistic_regression", "Logistic regression (statsmodels)", "statistician",
      ("logistic regression", "logit", "logit model"),
      N(1, None, "any", target="binary"), (ALPHA,),
      (S("Logit"), S("logit"), S("GLM", "family")), _TEST_EVIDENCE + ("coefficients", "odds_ratios"),
      instruction="fit with statsmodels (Logit / logit) and report coefficients, odds ratios and p-values"),

    # ── EDA ───────────────────────────────────────────────────────────────────
    M("correlation_matrix", "Correlation matrix", "eda",
      ("correlation matrix", "correlations", "correlation analysis", "pairwise correlation", "correlation"),
      N(0, None, "numeric"), (Param("method", "choice", choices=("pearson", "spearman", "kendall"), kwarg="method"),),
      (S("corr"), S("corrwith")), ("matrix", "correlations", "top_pairs", "pairs", "correlation")),
    M("pca", "Principal component analysis (PCA)", "eda",
      ("pca", "principal component", "principal components", "principal component analysis", "dimensionality reduction"),
      N(0, None, "numeric"), (Param("n_components", "int", 1, 100, kwarg="n_components", aliases=("components",)),),
      (S("PCA"),), ("explained_variance", "explained_variance_ratio", "variance_explained", "components")),
    M("isolation_forest", "Isolation Forest outlier detection", "eda",
      ("isolation forest", "isolationforest", "anomaly detection", "multivariate outliers"),
      N(0, None, "numeric"), (Param("contamination", "float", 0.0001, 0.5, kwarg="contamination"),
                              Param("n_estimators", "int", 10, 2000, kwarg="n_estimators", aliases=("trees",))),
      (S("IsolationForest"),), ("outliers", "n_outliers", "outlier_count", "anomalies", "count")),
    M("kmeans", "K-means clustering", "eda",
      ("k-means", "kmeans", "k means", "k-means clustering", "clustering", "cluster analysis", "segmentation"),
      N(0, None, "numeric"), (Param("n_clusters", "int", 2, 50, kwarg="n_clusters", aliases=("clusters", "k")),
                              Param("random_state", "int", 0, 2**31 - 1, kwarg="random_state", aliases=("seed",))),
      (S("KMeans"), S("MiniBatchKMeans")), ("clusters", "cluster_sizes", "n_clusters", "silhouette", "centroids")),
    M("dbscan", "DBSCAN clustering", "eda",
      ("dbscan", "density-based clustering", "density based clustering"),
      N(0, None, "numeric"), (Param("eps", "float", 1e-9, 1e9, kwarg="eps"),
                              Param("min_samples", "int", 1, 10000, kwarg="min_samples")),
      (S("DBSCAN"),), ("clusters", "n_clusters", "noise", "cluster_sizes")),
    M("mutual_information", "Mutual information ranking", "eda",
      ("mutual information", "mutual info", "information gain"),
      N(0, None, "any", target="any"), (),
      (S("mutual_info_regression"), S("mutual_info_classif")), ("scores", "mutual_information", "ranking", "mi")),
    M("outliers_iqr", "IQR outlier detection", "eda",
      ("iqr", "interquartile range", "iqr outliers", "tukey fences", "box plot rule"),
      N(0, None, "numeric"), (Param("k", "float", 0.1, 10, aliases=("multiplier", "iqr multiplier", "factor")),),
      (S("quantile"), S("iqr")), ("outliers", "n_outliers", "outlier_count", "count", "bounds")),
    M("outliers_zscore", "Z-score outlier detection", "eda",
      ("z-score", "z score", "zscore", "standard score outliers"),
      N(0, None, "numeric"), (Param("threshold", "float", 0.5, 20, aliases=("cutoff", "z")),),
      (S("zscore"), S("std")), ("outliers", "n_outliers", "outlier_count", "count")),
    M("group_aggregation", "Group-by aggregation", "eda",
      ("group by", "groupby", "group-by", "aggregate", "aggregation", "pivot table", "pivot", "summary by group"),
      N(1, None, "numeric", "required", (1, None)),
      (Param("agg", "choice", choices=("mean", "median", "sum", "count", "min", "max", "std")),),
      (S("groupby"), S("pivot_table")), ("groups", "table", "summary", "values", "aggregates")),
    M("crosstab", "Cross-tabulation", "eda",
      ("crosstab", "cross tab", "cross-tab", "cross tabulation", "contingency table"),
      N(2, 2, "categorical"), (Param("normalize", "choice", choices=("none", "index", "columns", "all"), kwarg="normalize"),),
      (S("crosstab"), S("pivot_table")), ("table", "counts", "crosstab")),
    M("seasonal_decomposition", "Seasonal decomposition", "eda",
      ("seasonal decomposition", "seasonal decompose", "time series decomposition", "decompose", "stl", "seasonality"),
      N(1, 1, "numeric", datetime=True),
      (Param("period", "int", 2, 10000, kwarg="period"),
       Param("model", "choice", choices=("additive", "multiplicative"), kwarg="model")),
      (S("seasonal_decompose"), S("STL")), ("trend", "seasonal", "seasonality", "strength", "period")),
    M("value_counts", "Frequency table", "eda",
      ("value counts", "frequency table", "frequencies", "frequency distribution", "counts per category"),
      N(1, None, "categorical"), (Param("top_n", "int", 1, 1000, aliases=("top",)),),
      (S("value_counts"), S("crosstab")), ("counts", "frequencies", "top_values", "values")),
    M("descriptive_statistics", "Descriptive statistics", "eda",
      ("descriptive statistics", "summary statistics", "describe", "descriptive stats"),
      N(0, None, "any", "optional"), (), (S("describe"), S("agg"), S("aggregate")),
      ("statistics", "summary", "mean", "median", "stats")),

    # ── Visualizer ────────────────────────────────────────────────────────────
    M("histogram", "Histogram", "visualizer",
      ("histogram", "histograms", "hist", "distribution plot", "distribution chart"),
      N(1, None, "numeric", "optional"),
      (Param("bins", "int", 2, 500, kwarg="bins"), Param("kde", "bool", kwarg="kde"),
       Param("log_scale", "bool", kwarg="log_scale", aliases=("log", "log scale"))),
      (S("hist"), S("histplot"), S("displot"), S("plot", "kind", "hist")), _CHART_EVIDENCE),
    M("kde_plot", "KDE / density plot", "visualizer",
      ("kde", "kde plot", "density plot", "kernel density"),
      N(1, None, "numeric", "optional"), (),
      (S("kdeplot"), S("histplot", "kde"), S("plot", "kind", "kde"), S("plot", "kind", "density")), _CHART_EVIDENCE),
    M("box_plot", "Box plot", "visualizer",
      ("box plot", "boxplot", "box-plot", "box and whisker", "box chart"),
      N(1, None, "numeric", "optional"), (), (S("boxplot"), S("plot", "kind", "box")), _CHART_EVIDENCE),
    M("violin_plot", "Violin plot", "visualizer",
      ("violin", "violin plot", "violinplot"),
      N(1, None, "numeric", "optional"), (), (S("violinplot"),), _CHART_EVIDENCE),
    M("scatter_plot", "Scatter plot", "visualizer",
      ("scatter", "scatter plot", "scatterplot", "scatter chart"),
      N(2, 2, "numeric", "optional"),
      (Param("regression_line", "bool", aliases=("trend line", "trendline", "fit line", "regression")),),
      (S("scatter"), S("scatterplot"), S("regplot"), S("lmplot"), S("plot", "kind", "scatter")), _CHART_EVIDENCE),
    M("line_chart", "Line chart", "visualizer",
      ("line chart", "line plot", "line graph", "lineplot", "trend chart", "time series plot"),
      N(1, None, "any", "optional"), (), (S("plot"), S("lineplot"), S("relplot", "kind", "line")), _CHART_EVIDENCE),
    M("bar_chart", "Bar chart", "visualizer",
      ("bar chart", "bar plot", "barplot", "bar graph", "bars", "column chart", "horizontal bar"),
      N(1, 2, "any", "optional"),
      (Param("orientation", "choice", choices=("vertical", "horizontal")), Param("top_n", "int", 1, 500, aliases=("top",)),
       Param("agg", "choice", choices=("mean", "median", "sum", "count", "min", "max"))),
      (S("bar"), S("barh"), S("barplot"), S("plot", "kind", "bar"), S("plot", "kind", "barh")), _CHART_EVIDENCE),
    M("stacked_bar_chart", "Stacked bar chart", "visualizer",
      ("stacked bar", "stacked bar chart", "stacked column", "stacked chart"),
      N(2, 3, "any"), (),
      (S("bar", "bottom"), S("plot", "stacked", True), S("histplot", "multiple", "stack")), _CHART_EVIDENCE),
    M("heatmap", "Heatmap", "visualizer",
      ("heatmap", "heat map", "correlation heatmap"),
      N(0, None, "any"), (Param("annot", "bool", kwarg="annot", aliases=("annotated", "annotations", "values")),
                          Param("method", "choice", choices=("pearson", "spearman", "kendall"), kwarg="method")),
      (S("heatmap"), S("imshow"), S("matshow"), S("clustermap")), _CHART_EVIDENCE),
    M("pair_plot", "Pair plot", "visualizer",
      ("pair plot", "pairplot", "scatter matrix", "scatterplot matrix"),
      N(0, 8, "numeric", "optional"), (), (S("pairplot"), S("scatter_matrix")), _CHART_EVIDENCE),
    M("count_plot", "Count plot", "visualizer",
      ("count plot", "countplot", "count chart"),
      N(1, 1, "categorical", "optional"), (Param("top_n", "int", 1, 500, aliases=("top",)),),
      (S("countplot"), S("value_counts")), _CHART_EVIDENCE),
    M("area_chart", "Area chart", "visualizer",
      ("area chart", "area plot", "stacked area"),
      N(1, None, "any", "optional"), (),
      (S("fill_between"), S("stackplot"), S("area"), S("plot", "kind", "area")), _CHART_EVIDENCE),
    M("pie_chart", "Pie chart", "visualizer",
      ("pie", "pie chart", "donut", "donut chart", "doughnut"),
      N(1, 1, "categorical"), (Param("top_n", "int", 1, 50, aliases=("top",)),),
      (S("pie"), S("plot", "kind", "pie")), _CHART_EVIDENCE,
      instruction="group categories beyond the top slices into 'Other' so the chart stays readable"),
)

BY_KEY: dict[str, Method] = {m.key: m for m in METHODS}

# Requests that belong to model training / prediction (a separate feature), not to analysis.
MODEL_TRAINING_TERMS = (
    "random forest", "randomforest", "xgboost", "lightgbm", "catboost", "gradient boosting", "gbm",
    "decision tree", "neural network", "deep learning", "svm", "support vector", "knn classifier",
    "k-nearest", "naive bayes", "train a model", "train model", "machine learning model", "ml model",
    "predictive model", "prediction model", "arima", "prophet", "lstm",
)
MODEL_TRAINING_REASON = (
    "Model training and prediction are not part of the analysis pipeline. "
    "They belong to the separate Prediction feature."
)


def _norm(text: str) -> str:
    return re.sub(r"[\s_\-'’]+", " ", text.lower()).strip()


_ALIAS_INDEX: list[tuple[str, str]] = sorted(
    {(_norm(a), m.key) for m in METHODS for a in (m.aliases + (m.label, m.key))},
    key=lambda p: -len(p[0]),
)


def resolve_method(name: str | None) -> Method | None:
    """Map a catalog key, label or alias (any case/punctuation) to a Method."""
    if not name:
        return None
    if name in BY_KEY:
        return BY_KEY[name]
    n = _norm(str(name))
    for alias, key in _ALIAS_INDEX:
        if n == alias:
            return BY_KEY[key]
    return None


def flat(text: str) -> str:
    """Lower-case and blank out _ - ' without changing length, so match positions map back to the original."""
    return re.sub(r"[_\-'’]", " ", text.lower())


def _alias_pattern(alias: str) -> str:
    return (r"(?<=[\s(,;:/\"])" + r"\s+".join(re.escape(w) for w in alias.split(" "))
            + r"(?=[\s),.;:/?!\"])")


def find_methods(text: str) -> list[tuple[int, Method]]:
    """Catalog methods mentioned in text as [(position in text, method)]; longest alias wins, no overlaps."""
    t = " " + flat(text) + " "
    taken: list[tuple[int, int]] = []
    found: list[tuple[int, Method]] = []
    for alias, key in _ALIAS_INDEX:
        for m in re.finditer(_alias_pattern(alias), t):
            span = (m.start(), m.end())
            if any(s < span[1] and span[0] < e for s, e in taken):
                continue
            taken.append(span)
            if all(k.key != key for _, k in found):
                found.append((m.start() - 1, BY_KEY[key]))
    return sorted(found, key=lambda p: p[0])


def mentions_model_training(text: str) -> bool:
    t = " " + flat(text) + " "
    return any(re.search(_alias_pattern(_norm(term)), t) for term in MODEL_TRAINING_TERMS)


def catalog_prompt_listing() -> str:
    """Compact catalog listing for the interpreter prompt."""
    lines = []
    for agent in AGENTS:
        lines.append(f"[{agent}]")
        for m in METHODS:
            if m.agent != agent:
                continue
            params = ", ".join(
                p.name + (f"({'|'.join(p.choices)})" if p.choices else f":{p.kind}") for p in m.params
            )
            lines.append(f"- {m.key}: {m.label}" + (f" — params: {params}" if params else ""))
    return "\n".join(lines)

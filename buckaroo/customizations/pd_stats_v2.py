"""V2 @stat function equivalents of the v1 ColAnalysis classes.

Provides the same stat keys as the v1 classes, but using the v2
@stat function API with typed DAG dependencies.

Usage::

    from buckaroo.customizations.pd_stats_v2 import PD_ANALYSIS_V2

    pipeline = StatPipeline(PD_ANALYSIS_V2)
    result, errors = pipeline.process_df(my_df)

Individual stat groups can also be composed:

    pipeline = StatPipeline([
        typing_stats, _type,
        base_summary_stats,
        numeric_stats,
        computed_default_summary_stats,
        histogram_series, histogram,
    ])
"""
from typing import Any, TypedDict

import numpy as np
import pandas as pd

from buckaroo.pluggable_analysis_framework.stat_func import (ColumnValue, StatFunc, StatKey, stat, RawSeries)
from buckaroo.pluggable_analysis_framework.column_filters import is_numeric_not_bool
from buckaroo.jlisp.lisp_utils import s, sA
from buckaroo.auto_clean.heuristic_lang import get_top_score

# Helper functions from v1 modules (not rewritten - pure utilities)
from buckaroo.customizations.analysis import get_mode, _has_unhashable_values
from buckaroo.customizations.histogram import (categorical_histogram, numeric_histogram)
from buckaroo.customizations.pd_fracs import (regular_int_parse_frac as _regular_int_parse_frac, strip_int_parse_frac as _strip_int_parse_frac, str_bool_frac as _str_bool_frac, us_dates_frac as _us_dates_frac)
from buckaroo.pd_compatability import int_parse


# ============================================================
# Column metadata
# ============================================================

@stat()
def orig_col_name(ser: RawSeries) -> Any:
    """Provide the original column name as a stat key."""
    return ser.name


# ============================================================
# Typing Stats (replaces TypingStats ColAnalysis)
# ============================================================

TypingResult = TypedDict('TypingResult',
    {'dtype': str, 'is_numeric': bool, 'is_integer': bool, 'is_datetime': bool, 'is_timedelta': bool, 'is_bool': bool,
     'is_float': bool, 'is_string': bool, 'is_categorical': bool, 'is_period': bool, 'is_interval': bool,
     'is_time': bool, 'is_decimal': bool, 'is_binary': bool, 'memory_usage': int})


def _is_string(ser) -> bool:
    """From pandas 2, is_string_dtype checks an object column's values, nulls included, so one null fails it.
    Check only the non-null values."""
    return pd.api.types.is_string_dtype(ser.dropna() if pd.api.types.is_object_dtype(ser) else ser)


@stat()
def typing_stats(ser: RawSeries) -> TypingResult:
    """Compute dtype and type flags for a column."""
    return {'dtype': str(ser.dtype), 'is_numeric': pd.api.types.is_numeric_dtype(ser),
        'is_integer': pd.api.types.is_integer_dtype(ser), 'is_datetime': pd.api.types.is_datetime64_any_dtype(ser),
        'is_timedelta': pd.api.types.is_timedelta64_dtype(ser), 'is_bool': pd.api.types.is_bool_dtype(ser),
        'is_float': pd.api.types.is_float_dtype(ser), 'is_string': _is_string(ser),
        'is_categorical': isinstance(ser.dtype, pd.CategoricalDtype),
        'is_period': isinstance(ser.dtype, pd.PeriodDtype), 'is_interval': isinstance(ser.dtype, pd.IntervalDtype),
        'is_time': False, 'is_decimal': False, 'is_binary': False, 'memory_usage': ser.memory_usage()}


@stat()
def _type(is_bool: bool, is_numeric: bool, is_float: bool,
          is_datetime: bool, is_timedelta: bool, is_string: bool,
          is_categorical: bool, is_period: bool, is_interval: bool,
          is_time: bool, is_decimal: bool, is_binary: bool) -> str:
    """Derive the human-readable column type string."""
    if is_bool:
        return "boolean"
    elif is_decimal:
        return "decimal"
    elif is_numeric:
        if is_float:
            return "float"
        return "integer"
    elif is_timedelta:
        return "duration"
    elif is_time:
        return "time"
    elif is_datetime:
        return "datetime"
    elif is_categorical:
        return "categorical"
    elif is_period:
        return "period"
    elif is_interval:
        return "interval"
    elif is_binary:
        return "binary"
    elif is_string:
        return "string"
    return "obj"


# ============================================================
# Base Summary Stats (replaces DefaultSummaryStats ColAnalysis)
# ============================================================

BaseSummaryResult = TypedDict('BaseSummaryResult',
    {'length': int, 'null_count': int, 'value_counts': pd.Series, 'mode': ColumnValue, 'min': ColumnValue,
     'max': ColumnValue})


@stat()
def base_summary_stats(ser: RawSeries) -> BaseSummaryResult:
    """Compute basic summary stats for a column.

    Zero counts are dropped from value_counts, so distinct_count and most_freq..5th_freq count only the
    categories present in the column, not every category its dtype lists."""
    length = len(ser)
    is_numeric = pd.api.types.is_numeric_dtype(ser)
    is_bool = pd.api.types.is_bool_dtype(ser)

    # value_counts on list/dict/set-typed Series is meaningless and falls back to
    # an O(n^2) pairwise compare; short-circuit to an empty Series (#843).
    if _has_unhashable_values(ser):
        value_counts = pd.Series([], dtype='int64', name='count')
    else:
        value_counts = ser.value_counts()
        value_counts = value_counts[value_counts > 0]

    base = {'length': length, 'null_count': int(ser.isna().sum()), 'value_counts': value_counts,
        'mode': get_mode(ser), 'min': np.nan, 'max': np.nan}

    if is_numeric and not is_bool and base['null_count'] < length:
        base['min'] = ser.dropna().min()
        base['max'] = ser.dropna().max()

    return base


# ============================================================
# Numeric Stats (mean/std/median — numeric non-bool only)
# ============================================================

NumericStatsResult = TypedDict('NumericStatsResult', {'mean': float, 'std': float, 'median': float})


@stat(column_filter=is_numeric_not_bool)
def numeric_stats(ser: RawSeries) -> NumericStatsResult:
    """Compute mean/std/median for numeric non-bool columns."""
    return {'mean': float(ser.mean()), 'std': float(ser.std()), 'median': float(ser.median())}


# ============================================================
# Computed Default Summary Stats
# (replaces ComputedDefaultSummaryStats ColAnalysis)
# ============================================================

ComputedSummaryResult = TypedDict('ComputedSummaryResult',
    {'non_null_count': int, 'most_freq': ColumnValue, '2nd_freq': ColumnValue, '3rd_freq': ColumnValue,
     '4th_freq': ColumnValue, '5th_freq': ColumnValue,
     'unique_count': int, 'empty_count': int, 'distinct_count': int, 'distinct_per': float, 'empty_per': float,
     'unique_per': float, 'nan_per': float})


@stat()
def computed_default_summary_stats(length: int, value_counts: pd.Series, null_count: int) -> ComputedSummaryResult:
    """Compute derived stats from basic summary stats."""
    try:
        empty_count = value_counts.get('', 0)
    except Exception:
        empty_count = 0
    distinct_count = len(value_counts)
    unique_count = len(value_counts[value_counts == 1])

    def vc_nth(pos):
        if pos >= len(value_counts):
            return None
        return value_counts.index[pos]

    return {'non_null_count': length - null_count, 'most_freq': vc_nth(0), '2nd_freq': vc_nth(1), '3rd_freq': vc_nth(2),
        '4th_freq': vc_nth(3), '5th_freq': vc_nth(4), 'unique_count': unique_count, 'empty_count': empty_count,
        'distinct_count': distinct_count, 'distinct_per': distinct_count / length, 'empty_per': empty_count / length,
        'unique_per': unique_count / length, 'nan_per': null_count / length}


# ============================================================
# Histogram (replaces Histogram ColAnalysis)
# ============================================================

HistogramSeriesResult = TypedDict('HistogramSeriesResult', {'histogram_args': dict, 'histogram_bins': list})


@stat()
def histogram_series(ser: RawSeries) -> HistogramSeriesResult:
    """Compute histogram args from raw series (numeric path)."""
    if not pd.api.types.is_numeric_dtype(ser):
        return {'histogram_args': {}, 'histogram_bins': []}
    if pd.api.types.is_bool_dtype(ser):
        return {'histogram_args': {}, 'histogram_bins': []}
    if not ser.index.is_unique:
        ser = ser.copy()
        ser.index = pd.RangeIndex(len(ser))
    vals = ser.dropna()
    if len(vals) == 0:
        return {'histogram_args': {}, 'histogram_bins': []}
    # Infinities belong in the tail buckets, not in the quantiles: np.quantile is NaN (or inf) when its
    # interpolation lands beside one, and a NaN tail leaves the middle empty.
    finite = vals[np.isfinite(vals)]
    if len(finite) == 0:
        return {'histogram_args': {}, 'histogram_bins': []}
    low_tail = np.quantile(finite, 0.01)
    high_tail = np.quantile(finite, 0.99)
    low_pass = ser > low_tail
    high_pass = ser < high_tail
    meat = vals[low_pass & high_pass]
    if len(meat) == 0:
        return {'histogram_args': {}, 'histogram_bins': []}

    try:
        meat_histogram = np.histogram(meat, 10)
    except ValueError:
        # Can happen when float64 precision is insufficient to create
        # 10 distinct bin edges (e.g. large integers near 2^53 where
        # np.spacing > bin width).
        return {'histogram_args': {}, 'histogram_bins': []}
    populations, _ = meat_histogram
    return {
        'histogram_bins': meat_histogram[1].tolist(),
        'histogram_args': dict(
            meat_histogram=meat_histogram,
            normalized_populations=(populations / populations.sum()).tolist(),
            low_tail=low_tail,
            high_tail=high_tail,
        ),
    }


@stat()
def histogram(value_counts: pd.Series, nan_per: float, is_numeric: bool, length: int, min: Any, max: Any,
        histogram_args: dict) -> list:
    """Compute histogram from summary stats and histogram args."""
    if is_numeric and len(value_counts) > 5 and histogram_args:
        min_, max_ = min, max
        temp_histo = numeric_histogram(histogram_args, min_, max_, nan_per)
        if len(temp_histo) > 5:
            return temp_histo
    return categorical_histogram(length, value_counts, nan_per)


# ============================================================
# PdCleaningStats (replaces PdCleaningStats ColAnalysis)
# ============================================================

PdCleaningResult = TypedDict('PdCleaningResult', {'int_parse_fail': float, 'int_parse': float})


@stat()
def pd_cleaning_stats(value_counts: pd.Series, length: int) -> PdCleaningResult:
    """Compute int parsing stats for cleaning."""
    vc = value_counts
    coerced_ser = int_parse(vc.index.values)
    nan_sum = (pd.Series(coerced_ser).isna() * 1 * vc.values).sum()
    return {'int_parse_fail': nan_sum / length, 'int_parse': (length - nan_sum) / length}


# ============================================================
# Default cleaning ops (replaces CleaningGenOps)
# ============================================================

CleaningGenOpsResult = TypedDict('CleaningGenOpsResult', {'cleaning_ops': Any})

_INT_PARSE_THRESHOLD = .3


@stat()
def cleaning_gen_ops(int_parse: float, int_parse_fail: float) -> CleaningGenOpsResult:
    """Generate the default autoclean op (safe_int) when a column mostly parses as int."""
    if int_parse > _INT_PARSE_THRESHOLD:
        return {'cleaning_ops': [{'symbol': 'safe_int', 'meta': {'auto_clean': True}}, {'symbol': 'df'}]}
    return {'cleaning_ops': []}


# ============================================================
# Heuristic Fracs (replaces HeuristicFracs ColAnalysis)
# ============================================================

HeuristicFracsResult = TypedDict('HeuristicFracsResult',
    {'str_bool_frac': float, 'regular_int_parse_frac': float, 'strip_int_parse_frac': float, 'us_dates_frac': float})


@stat()
def heuristic_fracs(ser: RawSeries) -> HeuristicFracsResult:
    """Compute heuristic parsing fractions for string/object columns."""
    if not (
        pd.api.types.is_string_dtype(ser)
        or pd.api.types.is_object_dtype(ser)
    ):
        return {'str_bool_frac': 0.0, 'regular_int_parse_frac': 0.0, 'strip_int_parse_frac': 0.0, 'us_dates_frac': 0.0}
    return {'str_bool_frac': _str_bool_frac(ser), 'regular_int_parse_frac': _regular_int_parse_frac(ser),
        'strip_int_parse_frac': _strip_int_parse_frac(ser), 'us_dates_frac': _us_dates_frac(ser)}


# ============================================================
# Cleaning Ops (replaces BaseHeuristicCleaningGenOps subclasses)
# ============================================================

def _make_cleaning_stat(rules, rules_op_names, class_name):
    """Factory for heuristic cleaning ops StatFunc objects."""
    def cleaning_func(str_bool_frac=0.0, regular_int_parse_frac=0.0, strip_int_parse_frac=0.0, us_dates_frac=0.0,
            orig_col_name=''):
        column_metadata = {'str_bool_frac': str_bool_frac, 'regular_int_parse_frac': regular_int_parse_frac,
            'strip_int_parse_frac': strip_int_parse_frac, 'us_dates_frac': us_dates_frac,
            'orig_col_name': orig_col_name}
        cleaning_op_name = get_top_score(rules, column_metadata)
        if cleaning_op_name == "none":
            return {"cleaning_ops": [], "cleaning_name": "None", "add_orig": False}
        else:
            cleaning_name = rules_op_names.get(cleaning_op_name, cleaning_op_name)
            ops = [sA(cleaning_name, clean_strategy=class_name, clean_col=orig_col_name), {"symbol": "df"}]
            return {"cleaning_ops": ops, "cleaning_name": cleaning_name, "add_orig": True}

    cleaning_func.__name__ = class_name
    cleaning_func.__qualname__ = class_name

    return StatFunc(name=class_name, func=cleaning_func,
        requires=[StatKey('str_bool_frac', float), StatKey('regular_int_parse_frac', float),
            StatKey('strip_int_parse_frac', float), StatKey('us_dates_frac', float), StatKey('orig_col_name', Any)],
        provides=[StatKey('cleaning_ops', Any), StatKey('cleaning_name', Any), StatKey('add_orig', Any)],
        needs_raw=False)

_frac_name_to_command = {"str_bool_frac": "str_bool", "regular_int_parse_frac": "regular_int_parse",
    "strip_int_parse_frac": "strip_int_parse", "us_dates_frac": "us_date"}

conservative_cleaning = _make_cleaning_stat(rules={"str_bool_frac": [s("f>"), 0.9],
    "regular_int_parse_frac": [s("f>"), 0.9], "strip_int_parse_frac": [s("f>"), 0.9], "none": [s("none-rule")],
    "us_dates_frac": [s("primary"), [s("f>"), 0.8]]},
    rules_op_names=_frac_name_to_command, class_name='ConservativeCleaningGenops')

aggressive_cleaning = _make_cleaning_stat(rules={"str_bool_frac": [s("f>"), 0.6],
    "regular_int_parse_frac": [s("f>"), 0.7], "strip_int_parse_frac": [s("f>"), 0.6], "none": [s("none-rule")],
    "us_dates_frac": [s("primary"), [s("f>"), 0.7]]},
    rules_op_names=_frac_name_to_command, class_name='AggresiveCleaningGenOps')


# ============================================================
# Convenience pipeline lists
# ============================================================

# Core analysis (equivalent to default analysis_klasses)
PD_ANALYSIS_V2 = [typing_stats, _type, base_summary_stats, numeric_stats, computed_default_summary_stats,
    histogram_series, histogram]

# With cleaning stats
PD_ANALYSIS_V2_WITH_CLEANING = PD_ANALYSIS_V2 + [pd_cleaning_stats]

# With heuristic fracs (for autocleaning)
PD_ANALYSIS_V2_WITH_HEURISTICS = PD_ANALYSIS_V2 + [heuristic_fracs, orig_col_name]

# Autocleaning analysis sets (replace the v1 ColAnalysis autocleaning_analysis_klasses).
# Default config: int-parse detection -> safe_int op.
PD_AUTOCLEAN_DEFAULT_V2 = [typing_stats, _type, base_summary_stats, numeric_stats,
    pd_cleaning_stats, cleaning_gen_ops, orig_col_name]

# Heuristic configs: parsing fracs -> rule-driven cleaning op.
PD_AUTOCLEAN_AGGRESSIVE_V2 = [heuristic_fracs, orig_col_name, aggressive_cleaning]
PD_AUTOCLEAN_CONSERVATIVE_V2 = [heuristic_fracs, orig_col_name, conservative_cleaning]

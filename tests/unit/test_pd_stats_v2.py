"""Tests for v2 @stat function equivalents of v1 ColAnalysis classes.

Tests for: typing_stats, _type, base_summary_stats, numeric_stats,
computed_default_summary_stats, histogram, pd_cleaning_stats,
heuristic_fracs, and full pipeline integration.
"""
import math

import numpy as np
import pandas as pd
import pytest

from buckaroo.pluggable_analysis_framework.stat_pipeline import StatPipeline
from buckaroo.pluggable_analysis_framework.utils import PERVERSE_DF
from buckaroo.pd_compatability import PANDAS_MAJOR

from buckaroo.customizations.pd_stats_v2 import (typing_stats, _type, base_summary_stats, numeric_stats, computed_default_summary_stats, histogram_series, histogram, pd_cleaning_stats, heuristic_fracs, orig_col_name, PD_ANALYSIS_V2)


# ============================================================================
# Tests: typing_stats
# ============================================================================

class TestTypingStats:
    def test_numeric_int(self):
        pipeline = StatPipeline([typing_stats], unit_test=False)
        ser = pd.Series([1, 2, 3])
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert errors == []
        assert result['is_numeric'] is True
        assert result['is_integer'] is True
        assert result['is_float'] is False
        assert result['is_bool'] is False
        assert result['dtype'] == str(ser.dtype)

    def test_numeric_float(self):
        pipeline = StatPipeline([typing_stats], unit_test=False)
        ser = pd.Series([1.0, 2.5, 3.0])
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['is_float'] is True
        assert result['is_numeric'] is True

    def test_string(self):
        pipeline = StatPipeline([typing_stats], unit_test=False)
        ser = pd.Series(['a', 'b', 'c'])
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['is_string'] is True
        assert result['is_numeric'] is False

    def test_bool(self):
        pipeline = StatPipeline([typing_stats], unit_test=False)
        ser = pd.Series([True, False, True])
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['is_bool'] is True

    def test_datetime(self):
        pipeline = StatPipeline([typing_stats], unit_test=False)
        ser = pd.Series(pd.to_datetime(['2021-01-01', '2021-01-02']))
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['is_datetime'] is True
        assert result['is_timedelta'] is False

    def test_timedelta(self):
        pipeline = StatPipeline([typing_stats], unit_test=False)
        ser = pd.Series(pd.to_timedelta(['1 days', '2 days', '3 days']))
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert errors == []
        assert result['is_timedelta'] is True
        assert result['is_datetime'] is False
        assert result['is_numeric'] is False

    def test_categorical_string(self):
        pipeline = StatPipeline([typing_stats], unit_test=False)
        ser = pd.Series(pd.Categorical(['a', 'b', 'c']))
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert errors == []
        assert result['is_categorical'] is True

    def test_categorical_numeric(self):
        pipeline = StatPipeline([typing_stats], unit_test=False)
        ser = pd.Series(pd.Categorical([1, 2, 3]))
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert errors == []
        assert result['is_categorical'] is True
        assert result['is_numeric'] is False  # categorical is not numeric in pandas

    def test_period(self):
        pipeline = StatPipeline([typing_stats], unit_test=False)
        ser = pd.Series(pd.period_range('2021-01', periods=3, freq='M'))
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert errors == []
        assert result['is_period'] is True
        assert result['is_datetime'] is False

    def test_interval(self):
        pipeline = StatPipeline([typing_stats], unit_test=False)
        ser = pd.Series(pd.arrays.IntervalArray.from_breaks([0, 1, 2, 3]))
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert errors == []
        assert result['is_interval'] is True

    def test_memory_usage(self):
        pipeline = StatPipeline([typing_stats], unit_test=False)
        ser = pd.Series([1, 2, 3])
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['memory_usage'] > 0


# ============================================================================
# Tests: _type
# ============================================================================

class TestTypeComputed:
    def _run(self, ser):
        pipeline = StatPipeline([typing_stats, _type], unit_test=False)
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        return result['_type']

    def test_integer(self):
        assert self._run(pd.Series([1, 2, 3])) == 'integer'

    def test_float(self):
        assert self._run(pd.Series([1.0, 2.0, 3.0])) == 'float'

    def test_string(self):
        assert self._run(pd.Series(['a', 'b', 'c'])) == 'string'

    def test_boolean(self):
        assert self._run(pd.Series([True, False])) == 'boolean'

    def test_datetime(self):
        assert self._run(pd.Series(pd.to_datetime(['2021-01-01']))) == 'datetime'

    def test_timedelta(self):
        assert self._run(pd.Series(pd.to_timedelta(['1 days', '2 days']))) == 'duration'

    def test_categorical(self):
        assert self._run(pd.Series(pd.Categorical(['a', 'b', 'c']))) == 'categorical'

    def test_period(self):
        assert self._run(pd.Series(pd.period_range('2021-01', periods=3, freq='M'))) == 'period'

    def test_interval(self):
        assert self._run(pd.Series(pd.arrays.IntervalArray.from_breaks([0, 1, 2]))) == 'interval'


# ============================================================================
# Tests: base_summary_stats
# ============================================================================

class TestBaseSummaryStats:
    def test_numeric_basics(self):
        pipeline = StatPipeline([base_summary_stats], unit_test=False)
        ser = pd.Series([1, 2, 3, 4, 5])
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert errors == []
        assert result['length'] == 5
        assert result['null_count'] == 0
        assert result['min'] == 1
        assert result['max'] == 5
        # mean/std/median are NOT provided by base_summary_stats
        assert 'mean' not in result

    def test_with_nulls(self):
        pipeline = StatPipeline([base_summary_stats], unit_test=False)
        ser = pd.Series([1, None, 3, None, 5])
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['null_count'] == 2
        assert result['length'] == 5

    def test_string_column(self):
        pipeline = StatPipeline([base_summary_stats], unit_test=False)
        ser = pd.Series(['a', 'b', 'c'])
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['length'] == 3
        # mean/std/median are absent (not baked in as 0)
        assert 'mean' not in result
        assert 'std' not in result
        assert math.isnan(result['min'])
        assert math.isnan(result['max'])

    def test_bool_column(self):
        """Bool columns should NOT get numeric min/max."""
        pipeline = StatPipeline([base_summary_stats], unit_test=False)
        ser = pd.Series([True, False, True])
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['length'] == 3
        assert 'mean' not in result
        assert math.isnan(result['min'])

    def test_value_counts_present(self):
        pipeline = StatPipeline([base_summary_stats], unit_test=False)
        ser = pd.Series([1, 1, 2, 3])
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert isinstance(result['value_counts'], pd.Series)
        assert result['value_counts'].iloc[0] == 2  # '1' is most frequent


# ============================================================================
# Tests: numeric_stats
# ============================================================================

class TestNumericStats:
    def test_int_column(self):
        pipeline = StatPipeline([numeric_stats], unit_test=False)
        ser = pd.Series([1, 2, 3, 4, 5])
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert errors == []
        assert result['mean'] == 3.0
        assert result['median'] == 3.0
        assert isinstance(result['std'], float)

    def test_float_column(self):
        pipeline = StatPipeline([numeric_stats], unit_test=False)
        ser = pd.Series([1.0, 2.0, 3.0])
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['mean'] == 2.0
        assert result['std'] == 1.0

    def test_bool_column_excluded(self):
        """Bool columns are excluded by column_filter — keys absent."""
        pipeline = StatPipeline([numeric_stats], unit_test=False)
        ser = pd.Series([True, False, True])
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert 'mean' not in result
        assert 'std' not in result
        assert 'median' not in result

    def test_string_column_excluded(self):
        """String columns are excluded by column_filter — keys absent."""
        pipeline = StatPipeline([numeric_stats], unit_test=False)
        ser = pd.Series(['a', 'b', 'c'])
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert 'mean' not in result

    def test_all_null_numeric(self):
        """All-null numeric column returns nan, not 0."""
        pipeline = StatPipeline([numeric_stats], unit_test=False)
        ser = pd.Series([None, None, None], dtype='float64')
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert math.isnan(result['mean'])
        assert math.isnan(result['std'])
        assert math.isnan(result['median'])


# ============================================================================
# Tests: computed_default_summary_stats
# ============================================================================

class TestComputedDefaultSummaryStats:
    def test_basic_computed(self):
        pipeline = StatPipeline([base_summary_stats, computed_default_summary_stats], unit_test=False)
        ser = pd.Series([1, 2, 3, 1, 2])
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert errors == []
        assert result['distinct_count'] == 3
        assert result['distinct_per'] == 3 / 5
        assert result['nan_per'] == 0
        assert result['non_null_count'] == 5
        assert result['most_freq'] == 1  # most common value

    def test_with_nulls(self):
        pipeline = StatPipeline([base_summary_stats, computed_default_summary_stats], unit_test=False)
        ser = pd.Series([1, None, 2, None, 1])
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['nan_per'] == 2 / 5
        assert result['non_null_count'] == 3

    def test_freq_values(self):
        pipeline = StatPipeline([base_summary_stats, computed_default_summary_stats], unit_test=False)
        ser = pd.Series(['a', 'b', 'c', 'd', 'e', 'f'])
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['most_freq'] is not None
        assert result['5th_freq'] is not None
        # 6th doesn't exist in provides, but all 5 freq slots filled
        assert result['2nd_freq'] is not None


# ============================================================================
# Tests: histogram
# ============================================================================

class TestHistogram:
    def _make_pipeline(self):
        return StatPipeline([typing_stats, base_summary_stats, numeric_stats,
            computed_default_summary_stats,
            histogram_series, histogram], unit_test=False)

    def test_numeric_histogram(self):
        pipeline = self._make_pipeline()
        ser = pd.Series(np.random.randn(100))
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert 'histogram' in result
        assert isinstance(result['histogram'], list)
        assert len(result['histogram']) > 0

    def test_string_histogram(self):
        pipeline = self._make_pipeline()
        ser = pd.Series(['a', 'b', 'c', 'a', 'b'])
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert 'histogram' in result
        assert isinstance(result['histogram'], list)

    def test_bool_histogram(self):
        """Bool columns get categorical histogram."""
        pipeline = self._make_pipeline()
        ser = pd.Series([True, False, True, True])
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert 'histogram' in result
        assert isinstance(result['histogram'], list)

    def test_all_null_numeric(self):
        """All-null numeric column should still produce histogram."""
        pipeline = self._make_pipeline()
        ser = pd.Series([None, None, None], dtype='float64')
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert 'histogram' in result


# ============================================================================
# Tests: pd_cleaning_stats
# ============================================================================

class TestPdCleaningStats:
    def test_numeric_column(self):
        pipeline = StatPipeline([base_summary_stats, pd_cleaning_stats], unit_test=False)
        ser = pd.Series([1, 2, 3, 4, 5])
        result, errors = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert 'int_parse' in result
        assert 'int_parse_fail' in result
        assert result['int_parse'] == 1.0  # All values are parseable

    def test_string_column(self):
        pipeline = StatPipeline([base_summary_stats, pd_cleaning_stats], unit_test=False)
        ser = pd.Series(['abc', 'def', '123', '456'])
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['int_parse'] > 0
        assert result['int_parse_fail'] > 0


# ============================================================================
# Tests: heuristic_fracs
# ============================================================================

class TestHeuristicFracs:
    def test_string_column(self):
        pipeline = StatPipeline([heuristic_fracs], unit_test=False)
        ser = pd.Series(['true', 'false', 'yes', 'no'])
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['str_bool_frac'] > 0

    def test_numeric_column_returns_zeros(self):
        pipeline = StatPipeline([heuristic_fracs], unit_test=False)
        ser = pd.Series([1, 2, 3])
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['str_bool_frac'] == 0
        assert result['regular_int_parse_frac'] == 0

    def test_integer_strings(self):
        pipeline = StatPipeline([heuristic_fracs], unit_test=False)
        ser = pd.Series(['1', '2', '3', '4'])
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['regular_int_parse_frac'] > 0


# ============================================================================
# Tests: orig_col_name
# ============================================================================

class TestOrigColName:
    def test_provides_name(self):
        pipeline = StatPipeline([orig_col_name], unit_test=False)
        ser = pd.Series([1, 2, 3], name='my_col')
        result, _ = pipeline.process_column('test', ser.dtype, raw_series=ser)
        assert result['orig_col_name'] == 'my_col'


# ============================================================================
# Full pipeline integration tests
# ============================================================================

class TestFullPipeline:
    def test_perverse_df(self):
        """Full v2 pipeline should handle PERVERSE_DF without crashing."""
        pipeline = StatPipeline(PD_ANALYSIS_V2, unit_test=False)
        result, errors = pipeline.process_df(PERVERSE_DF)
        assert len(result) == len(PERVERSE_DF.columns)

        for col_key, col_stats in result.items():
            assert 'length' in col_stats
            assert 'dtype' in col_stats
            assert '_type' in col_stats
            assert 'distinct_count' in col_stats
            assert 'nan_per' in col_stats
            assert 'histogram' in col_stats

    def test_mixed_df(self):
        """Pipeline handles a DataFrame with mixed column types."""
        df = pd.DataFrame({'ints': [1, 2, 3, 4, 5], 'floats': [1.1, 2.2, 3.3, 4.4, 5.5],
            'strs': ['a', 'b', 'c', 'd', 'e'], 'bools': [True, False, True, False, True]})
        pipeline = StatPipeline(PD_ANALYSIS_V2, unit_test=False)
        result, errors = pipeline.process_df(df)
        assert len(result) == 4

        # Build orig_col_name -> stats lookup (keys are rewritten a,b,c,...)
        by_orig = {
            col_stats['orig_col_name']: col_stats
            for col_stats in result.values()
        }

        # Check type classification
        assert by_orig['ints']['_type'] == 'integer'
        assert by_orig['floats']['_type'] == 'float'
        assert by_orig['strs']['_type'] == 'string'
        assert by_orig['bools']['_type'] == 'boolean'

        # Numeric columns have mean; non-numeric don't
        assert 'mean' in by_orig['ints']
        assert 'mean' in by_orig['floats']
        assert 'mean' not in by_orig['strs']
        assert 'mean' not in by_orig['bools']

    def test_no_errors_on_simple_df(self):
        """Simple DataFrame should produce zero errors."""
        df = pd.DataFrame({'a': [1, 2, 3], 'b': ['x', 'y', 'z']})
        pipeline = StatPipeline(PD_ANALYSIS_V2, unit_test=False)
        result, errors = pipeline.process_df(df)
        assert errors == []

    def test_empty_df(self):
        pipeline = StatPipeline(PD_ANALYSIS_V2, unit_test=False)
        result, errors = pipeline.process_df(pd.DataFrame({}))
        assert result == {}
        assert errors == []

    def test_unit_test_runs(self):
        """StatPipeline.unit_test should not crash."""
        pipeline = StatPipeline(PD_ANALYSIS_V2, unit_test=True)
        passed, errors = pipeline._unit_test_result
        # Some errors may occur on edge cases, but shouldn't crash


# ============================================================================
# Every stat PD_ANALYSIS_V2 produces, for a column of each dtype, with each kind of null
# ============================================================================

TYPE_FLAGS = ['is_numeric', 'is_integer', 'is_float', 'is_bool', 'is_datetime', 'is_timedelta', 'is_string',
    'is_categorical', 'is_period', 'is_interval', 'is_time', 'is_decimal', 'is_binary']
# pandas 1 calls every object column a string. pandas 2+ only one whose values are all str, so a single None makes it obj.
OBJ_FLAGS, OBJ_TYPE = (['is_string'], 'string') if PANDAS_MAJOR < 2 else ([], 'obj')

NULL = object()  # where a column's nulls go: each test puts one kind of null there
NULLS = {'None': None, 'nan': np.nan, 'NA': pd.NA, 'NaT': pd.NaT}


def pattern(vals, nulls=(NULL,) * 4):
    """Ten values A..J become 30 rows: A 4 times, B..G 3 times, H twice, I and J once, and 4 nulls. Its categorical
    histogram has every kind of bar: the 7 most frequent, longtail (H), unique (I, J) and NA."""
    n1, n2, n3, n4 = nulls
    return [*vals, n1, *vals[:8], n2, *vals[:7], n3, vals[0], n4]


def counts(length, null_count, distinct_count, unique_count):
    return {'length': length, 'null_count': null_count, 'non_null_count': length - null_count,
        'nan_per': null_count / length, 'distinct_count': distinct_count, 'distinct_per': distinct_count / length,
        'unique_count': unique_count, 'unique_per': unique_count / length}


def freqs(*vals):
    return dict(zip(['most_freq', '2nd_freq', '3rd_freq', '4th_freq', '5th_freq'],
        [*vals, None, None, None, None, None]))


def expected(dtype, flags, type_, vals=None, **stats):
    """The stats for a column. Given vals, the column is pattern(vals), and its counts, freqs and histogram follow."""
    exp = {'dtype': dtype, '_type': type_, **{f: f in flags for f in TYPE_FLAGS},
        'mode': np.nan, 'min': np.nan, 'max': np.nan, 'empty_count': 0, 'empty_per': 0.0, 'histogram_bins': []}
    if vals is not None:
        a, b, c, d, e, f, g, *_ = vals
        exp.update(counts(30, 4, 10, 2), **freqs(a, b, c, d, e))
        exp['histogram'] = [{'name': str(a), 'cat_pop': 13.0},
            *[{'name': str(v), 'cat_pop': 10.0} for v in (b, c, d, e, f, g)], {'name': 'longtail', 'longtail': 7.0},
            {'name': 'unique', 'unique': 7.0}, {'name': 'NA', 'NA': 13.0}]
    exp.update(stats)
    return exp


def numeric_histogram(low_tail, populations, high_tail):
    return [{'name': low_tail, 'tail': 1}, *[{'name': n, 'population': p} for n, p in populations],
        {'name': high_tail, 'tail': 1}]


NY = 'America/New_York'
DAYS = list(pd.date_range('2024-01-01', periods=10))
NY_DAYS = [d.tz_localize(NY) for d in DAYS]
STRS = ['a', 'b', 'c', '', 'e', 'f', 'g', 'h', 'i', 'j']
STR_STATS = {'empty_count': 3, 'empty_per': .1}
MIXED = [1, 'b', 2.5, 'd', 3, 'f', 4.5, 'h', 6, 'j']
DELTAS = list(pd.to_timedelta(range(1, 11), unit='D'))
MONTHS = list(pd.period_range('2024-01', periods=10, freq='M'))
SPANS = list(pd.interval_range(0.0, 10.0))
# A list of str becomes pandas 3's str dtype, and object before that
INFERRED_STR = ('str', ['is_string'], 'string') if PANDAS_MAJOR >= 3 else ('object', OBJ_FLAGS, OBJ_TYPE)

# name: (dtype, values, expected stats). Columns without a longtail to show stay at 10 rows.
DTYPE_CASES = {
    'int64': ('int64', [1, 2, 2, 3, 4, 5, 6, 7, 8, 100], expected(
        'int64', ['is_numeric', 'is_integer'], 'integer', **counts(10, 0, 9, 8), **freqs(2, 1, 3, 4, 5),
        mode=2, min=1, max=100, mean=13.8, std=30.374697, median=4.5,
        histogram_bins=pytest.approx([2.0, 2.6, 3.2, 3.8, 4.4, 5.0, 5.6, 6.2, 6.8, 7.4, 8.0]),
        histogram=numeric_histogram('1–1.09', [('2–2.6', 25.0), ('2.6–3.2', 12.0), ('3.2–3.8', 0.0), ('3.8–4.4', 12.0),
            ('4.4–5', 0.0), ('5–5.6', 12.0), ('5.6–6.2', 12.0), ('6.2–6.8', 0.0), ('6.8–7.4', 12.0), ('7.4–8', 12.0)],
            '91.72–100'))),
    'float64': ('float64', [1.5, 2.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5, NULL, 10.0], expected(
        'float64', ['is_numeric', 'is_float'], 'float', **counts(10, 1, 8, 7), **freqs(2.5, 1.5, 3.5, 4.5, 5.5),
        mode=2.5, min=1.5, max=10.0, mean=44 / 9, std=2.758824, median=4.5,
        histogram_bins=pytest.approx([2.5, 3.0, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5, 7.0, 7.5]),
        histogram=numeric_histogram('1.5–1.58', [('2.5–3', 29.0), ('3–3.5', 0.0), ('3.5–4', 14.0), ('4–4.5', 0.0),
            ('4.5–5', 14.0), ('5–5.5', 0.0), ('5.5–6', 14.0), ('6–6.5', 0.0), ('6.5–7', 14.0), ('7–7.5', 14.0)],
            '9.8–10') + [{'name': 'NA', 'NA': 10.0}])),
    'bool': ('bool', [True, False, True, True, False, True, True, False, True, True], expected(
        'bool', ['is_numeric', 'is_bool'], 'boolean', **counts(10, 0, 2, 0), **freqs(True, False), mode=True,
        histogram=[{'name': 'True', 'cat_pop': 70.0}, {'name': 'False', 'cat_pop': 30.0}])),
    'boolean': ('boolean', [True, False, True, True, NULL, True, True, False, True, True], expected(
        'boolean', ['is_numeric', 'is_bool'], 'boolean', **counts(10, 1, 2, 0), **freqs(True, False), mode=True,
        histogram=[{'name': 'True', 'cat_pop': 70.0}, {'name': 'False', 'cat_pop': 20.0}, {'name': 'NA', 'NA': 10.0}])),
    'object_str': ('object', pattern(STRS), expected('object', OBJ_FLAGS, OBJ_TYPE, STRS, **STR_STATS)),
    'object_str_every_null': ('object', pattern(STRS, (None, np.nan, pd.NA, pd.NaT)), expected(
        'object', OBJ_FLAGS, OBJ_TYPE, STRS, **STR_STATS)),
    'string': ('string', pattern(STRS), expected('string', ['is_string'], 'string', STRS, **STR_STATS)),
    'inferred_str': (None, pattern(STRS), expected(*INFERRED_STR, STRS, **STR_STATS)),
    # categories in order of appearance, which is the order value_counts breaks ties in.
    # From pandas 2, is_string_dtype looks at the categories.
    'category': (pd.CategoricalDtype(STRS), pattern(STRS), expected(
        'category', ['is_categorical'] + (['is_string'] if PANDAS_MAJOR >= 2 else []), 'categorical', STRS, **STR_STATS)),
    # filtering a frame keeps every category, so a column can list categories none of its rows hold
    'category_unused': (pd.CategoricalDtype([*STRS, 'z']), pattern(STRS), expected(
        'category', ['is_categorical'] + (['is_string'] if PANDAS_MAJOR >= 2 else []), 'categorical', STRS, **STR_STATS)),
    'datetime': ('datetime64[ns]', pattern(DAYS), expected(
        'datetime64[ns]', ['is_datetime'], 'datetime', DAYS, mode=DAYS[0], min=DAYS[0], max=DAYS[-1])),
    'datetime_tz': (f'datetime64[ns, {NY}]', pattern(NY_DAYS), expected(
        f'datetime64[ns, {NY}]', ['is_datetime'], 'datetime', NY_DAYS, mode=NY_DAYS[0], min=NY_DAYS[0], max=NY_DAYS[-1])),
    'timedelta': ('timedelta64[ns]', pattern(DELTAS), expected(
        'timedelta64[ns]', ['is_timedelta'], 'duration', DELTAS, min=DELTAS[0], max=DELTAS[-1])),
    'period': ('period[M]', pattern(MONTHS), expected(
        'period[M]', ['is_period'], 'period', MONTHS, min=MONTHS[0], max=MONTHS[-1])),
    'interval': ('interval[float64, right]', pattern(SPANS), expected(
        'interval[float64, right]', ['is_interval'], 'interval', SPANS)),
    'mixed_object': ('object', pattern(MIXED), expected('object', OBJ_FLAGS, OBJ_TYPE, MIXED)),
    'unhashable': ('object', pattern([[i] for i in range(1, 11)]), expected(
        'object', OBJ_FLAGS, OBJ_TYPE, **counts(30, 4, 0, 0), **freqs(), histogram=[{'name': 'NA', 'NA': 13.0}])),
}
# Nulls a column can't hold: building it raises, except NaT among str, which pandas 3 infers as object (object_str has it)
NOT_HELD = {'float64': {'NA', 'NaT'}, 'boolean': {'NaT'}, 'interval': {'NA', 'NaT'}, 'inferred_str': {'NaT'},
    'timedelta': {'NA'} if PANDAS_MAJOR < 2 else set()}


def each_null():
    for name, (dtype, vals, exp) in DTYPE_CASES.items():
        if not any(v is NULL for v in vals):
            yield pytest.param(dtype, vals, exp, id=name)
            continue
        for kind, null in NULLS.items():
            if kind not in NOT_HELD.get(name, ()):
                yield pytest.param(dtype, [null if v is NULL else v for v in vals], exp, id=f'{name}-{kind}')


def all_null(exp):
    """The stats for exp's column with every value null."""
    return expected(exp['dtype'], [f for f in TYPE_FLAGS if exp[f]], exp['_type'], **counts(10, 10, 0, 0), **freqs(),
        histogram=[{'name': 'NA', 'NA': 100.0}], **{k: np.nan for k in ['mean', 'std', 'median'] if k in exp})


def _same(actual, exp):
    if isinstance(exp, float) and math.isnan(exp):
        return isinstance(actual, float) and math.isnan(actual)
    if isinstance(exp, float):
        return actual == pytest.approx(exp)
    if isinstance(exp, pd.Timestamp):  # == compares instants, so a value moved to UTC would still match
        return isinstance(actual, pd.Timestamp) and actual == exp and str(actual.tz) == str(exp.tz)
    return bool(actual == exp)


def assert_stats(ser, exp):
    result, errors = StatPipeline(PD_ANALYSIS_V2, unit_test=False).process_df(pd.DataFrame({'col': ser}))
    assert errors == []
    [stats] = result.values()
    assert stats.pop('memory_usage') > 0  # varies by pandas version
    for k in ['value_counts', 'histogram_args', 'orig_col_name', 'rewritten_col_name']:
        del stats[k]
    assert sorted(stats) == sorted(exp)
    assert {k: (stats[k], v) for k, v in exp.items() if not _same(stats[k], v)} == {}


class TestDefaultStatsByDtype:
    @pytest.mark.parametrize('dtype, vals, exp', each_null())
    def test_default_stats(self, dtype, vals, exp):
        assert_stats(pd.Series(vals, dtype=dtype), exp)

    # int64 and bool can't hold a null. With no values, inferred_str and the other object cases are object_str.
    @pytest.mark.parametrize('name',
        ['float64', 'boolean', 'object_str', 'string', 'category', 'datetime', 'datetime_tz',
         'timedelta', 'period', 'interval'])
    def test_all_null(self, name):
        dtype, _, exp = DTYPE_CASES[name]
        assert_stats(pd.Series([None] * 10, dtype=dtype), all_null(exp))

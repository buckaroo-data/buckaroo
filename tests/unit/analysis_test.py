from datetime import datetime as dtdt
import numpy as np
import pandas as pd
import pytest
from buckaroo.customizations.pd_stats_v2 import base_summary_stats, histogram_series, histogram
from buckaroo.pd_compatability import PANDAS_MAJOR
from buckaroo.pluggable_analysis_framework.utils import PERVERSE_DF

def without(dct, *keys):
    cleaned_result = dct.copy()
    for k in keys:
        cleaned_result = {i:cleaned_result[i] for i in cleaned_result if i!= k }
    return cleaned_result

text_ser = pd.Series(["foo", "bar", "baz"])
datelike_ser = pd.Series([
    "2014-01-01 00:00:06",
    "2014-01-01 00:00:38",
    "2014-01-01 00:03:59"])
datetime_ser = pd.Series([dtdt(2000, 1, 1), dtdt(2001, 1, 1), pd.NaT])
all_nan_ser = pd.Series([np.nan, np.nan])
int_ser = pd.Series([10, 30, -10, 33])
fp_ser = pd.Series([33.2, 83.2, -1.0, 0])

nan_text_ser = pd.Series([np.nan, np.nan, 'y', 'y'])
nan_mixed_type_ser = pd.Series([np.nan, np.nan, 'y', 'y', 8.0])
unhashable_ser = pd.Series([['a'], ['b']])

fifty_int_ser = pd.Series([
    5, 1, 6, 8, 3, 5, 9, 2, 4, 2, 4, 4, 9, 3, 5, 1, 4, 2, 2, 9, 2, 5,
    3, 8, 3, 9, 4, 2, 5, 6, 2, 3, 8, 1, 1, 4, 5, 9, 6, 5, 6, 7, 6, 1,
    7, 5, 8, 7, 3, 1])


all_sers = [
    text_ser, datelike_ser, all_nan_ser,
    int_ser, fp_ser, nan_text_ser, nan_mixed_type_ser, unhashable_ser]

def test_text_ser():
    base_summary_stats(nan_text_ser)
    base_summary_stats(nan_mixed_type_ser)

def test_unhashable():
    result = base_summary_stats(unhashable_ser)
    cleaned_result = {i:result[i] for i in result if i!='value_counts'}
    assert     {'length': 2, 'null_count': 0,
        'mode': np.nan, 'min': np.nan, 'max': np.nan} == cleaned_result

@pytest.mark.parametrize('null', [None, np.nan, pd.NA, pd.NaT], ids=['None', 'nan', 'NA', 'NaT'])
def test_datetime_mode(null):
    jan2, mar4 = pd.Timestamp('2024-01-02'), pd.Timestamp('2024-03-04')
    # nulls never count toward the mode, even when they outnumber every date
    for vals in ([jan2, jan2, mar4, null], [jan2, null, null, null]):
        days = pd.Series(vals, dtype='datetime64[ns]')
        assert base_summary_stats(days)['mode'] == jan2
        tz_mode = base_summary_stats(days.dt.tz_localize('America/New_York'))['mode']
        assert tz_mode == jan2.tz_localize('America/New_York')
        assert str(tz_mode.tz) == 'America/New_York'
    assert np.isnan(base_summary_stats(pd.Series([null, null], dtype='datetime64[ns]'))['mode'])

@pytest.mark.parametrize('null', [None, np.nan, pd.NaT, pytest.param(pd.NA, marks=pytest.mark.skipif(
    PANDAS_MAJOR < 2, reason="pandas 1 won't put pd.NA in a timedelta column"))], ids=['None', 'nan', 'NaT', 'NA'])
def test_timedelta_mode(null):
    day, hour = pd.Timedelta(days=1), pd.Timedelta(hours=1)
    # nulls never count toward the mode, even when they outnumber every duration
    for vals in ([day, day, hour, null], [day, null, null, null]):
        assert base_summary_stats(pd.Series(vals, dtype='timedelta64[ns]'))['mode'] == day
    assert np.isnan(base_summary_stats(pd.Series([null, null], dtype='timedelta64[ns]'))['mode'])

def test_unhashable_value_counts_empty():
    # value_counts on a list/dict/set-typed Series is meaningless (each row is
    # effectively unique) and pandas falls back to an O(n^2) pairwise compare.
    # base_summary_stats should short-circuit and return an empty value_counts. #843
    list_ser = pd.Series([['a'], ['b'], ['a']])
    result = base_summary_stats(list_ser)
    assert len(result['value_counts']) == 0

    dict_ser = pd.Series([{'a': 1}, {'b': 2}])
    result = base_summary_stats(dict_ser)
    assert len(result['value_counts']) == 0

    set_ser = pd.Series([{1, 2}, {3, 4}])
    result = base_summary_stats(set_ser)
    assert len(result['value_counts']) == 0

def test_unhashable3():
    ser = pd.Series([{'a':1, 'b':2}, {'b':10, 'c': 5}])
    base_summary_stats(ser) # 'nan_per'

def test_default_summary_stats():
    for ser in all_sers:
        print(base_summary_stats(ser))

def test_bigint_histogram_series():
    # Integers near 2^53: np.histogram either raises ValueError (newer numpy,
    # where float64 linspace produces colliding bin edges) or returns
    # near-degenerate bins (e.g. numpy 2.0.2). histogram_series must not
    # raise either way — on the raising versions the guard returns empty
    # histogram_args so the categorical fallback renders. The v1
    # Histogram.series_summary guarded this, see f2147ce9 / bigint-test.html.
    ser = pd.Series([9007199254740993 + i for i in range(20)])
    result = histogram_series(ser)
    assert isinstance(result['histogram_args'], dict)
    assert isinstance(result['histogram_bins'], list)

def test_datetime_histogram():
    series_result = histogram_series(datetime_ser)
    assert series_result['histogram_args'] == {}

    summary_result = histogram(
        histogram_args={},
        length=3,
        value_counts=pd.Series(
            [1,1],
            index=pd.DatetimeIndex([
                dtdt(2000, 1, 1),
                dtdt(2001, 1, 1)])),
        min=dtdt(2000, 1, 1),
        max=dtdt(2001, 1, 1),
        is_numeric=False,
        nan_per=.33)

    assert [{'cat_pop': np.float64(33.0), 'name': '2000-01-01 00:00:00'},
            {'cat_pop': np.float64(33.0), 'name': '2001-01-01 00:00:00'},
            {'name': 'unique', 'unique': np.float64(67.0)},
            {'NA': np.float64(33.0), 'name': 'NA'}] == summary_result

def test_numeric_histogram():
    assert {'a':[1,2,3]} == {'a':[1,2,3]}
    series_result = histogram_series(fifty_int_ser)

    actual_histogram_args = series_result['histogram_args']

    rest_ha = without(actual_histogram_args, 'meat_histogram', 'normalized_populations')
    assert rest_ha ==  {'high_tail': 9.0, 'low_tail': 1.0}


    expected_meat_histogram = [[7, 6, 0, 6, 0, 8, 5, 0, 3, 4],
                               [2. , 2.6, 3.2, 3.8, 4.4, 5. , 5.6, 6.2, 6.8, 7.3999999999999995, 8. ]]
    meat_histogram = [x.tolist() for x in actual_histogram_args['meat_histogram']]
    assert meat_histogram == expected_meat_histogram
    histogram(
        histogram_args=actual_histogram_args,
        value_counts=fifty_int_ser.value_counts(),
        length=50,
        min=1,
        max=9,
        is_numeric=True,
        nan_per=0)

def test_perverse_on_histogram():

    series_result = histogram_series(PERVERSE_DF['all_false'])
    assert series_result['histogram_args'] == {}
    histogram(
        histogram_args={},
        length=10,
        value_counts=pd.Series(
            [10],
            index=[False]),
        min=False,
        max=False,
        is_numeric=True,
        nan_per=0)

def test_perverse_on_histogram2():

    series_result = histogram_series(PERVERSE_DF['UInt8None'])
    assert series_result['histogram_args'] == {}
    histogram(
        histogram_args={},
        length=10,
        value_counts=pd.Series(
            [10],
            index=[False]),
        min=False,
        max=False,
        is_numeric=True,
        nan_per=0)

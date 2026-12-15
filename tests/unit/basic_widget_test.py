import subprocess
import sys
import textwrap
import types

import pytest
import pandas as pd
from IPython.display import display
import buckaroo
from buckaroo.buckaroo_widget import BuckarooWidget, BuckarooInfiniteWidget
from buckaroo.ddd_library import (get_multiindex_cols_df, get_multiindex_int_cols_df, get_multiindex_int_levels_df,
    get_multiindex_int_names_df)
from buckaroo.pluggable_analysis_framework.utils import PERVERSE_DF
from .fixtures import (word_only_df)
from buckaroo.serialization_utils import (DuplicateColumnsException, resolve_summary_stats_payload)
from buckaroo.styling_helpers import inherit_
from buckaroo.dataflow.styling_core import StylingAnalysis

from buckaroo.customizations.pd_stats_v2 import PD_ANALYSIS_V2
from buckaroo.customizations.styling import DefaultSummaryStatsStyling, DefaultMainStyling
from buckaroo.jlisp.lisp_utils import (s, sQ)
from buckaroo.customizations.pd_autoclean_conf import (NoCleaningConf)
from buckaroo.dataflow.autocleaning import AutocleaningConfig
from buckaroo.buckaroo_widget import AutocleaningBuckaroo


simple_df = pd.DataFrame({'int_col':[1, 2, 3], 'str_col':['a', 'b', 'c']})
class EverythingStyling(StylingAnalysis):
    """
    This styling shows as much detail as possible
    """
    df_display_name = "Everything"
    requires_summary = [ "_type"]

    #Styling analysis handles column iteration for us.
    @classmethod
    def style_column(kls, col:str, column_metadata):
        print("EverythingStyling style_column", col)
        try:
            t = column_metadata['_type']
            assert t is not None
            disp = {'displayer': 'foo'}        
            return {'col_name':col, 'displayer_args': disp }
        except:
            raise

            
class KitchenSinkWidget(BuckarooWidget):
    #let's be explicit here and show all of the built in analysis klasses
    analysis_klasses = list(PD_ANALYSIS_V2) + [
    # default buckaroo styling
    DefaultSummaryStatsStyling, DefaultMainStyling,
        EverythingStyling]

def test_styling_instantiation():
    
    """styling routines are called before processed_sd has run, that
    can cause errors because EverythingStyling expects keys in
    column_metadata to be present from "requires_summary". There is a
    special case in the code to not warn about this, make sure we
    don't have problems"""
    
    ksw = KitchenSinkWidget(simple_df)
    #TODO: check that nothing was logged, later
    # I'm not quite sure how to verify the clean user experience I want here
    assert ksw is not None


def test_basic_instantiation():
    w = BuckarooWidget(simple_df)
    assert w.df_meta['total_rows'] == 3

def test_perverse_instantiation():
    w = BuckarooWidget(PERVERSE_DF)
    assert w.df_meta['total_rows'] == 10

def test_word_only_instantiation():
    BuckarooWidget(word_only_df)

def test_basic_display():
    df = simple_df
    w = BuckarooWidget(df)
    display(w)

def test_debug_true():
    df = simple_df
    w = BuckarooWidget(df, debug=True)
    display(w)

def test_interpreter():    
    #df = pd.read_csv('./examples/data/2014-01-citibike-tripdata.csv')

    w = BuckarooWidget(simple_df)
    # assert w.operation_results['generated_py_code'] == '''def clean(df):
    # df['int_col'] = smart_to_int(df['int_col'])
    # df['str_col'] = df['str_col'].fillna(value='').astype('string').replace('', None)
    # return df'''
    assert 'str_col' in w.dataflow.cleaned_df.columns
    temp_ops = w.operations.copy()
    temp_ops.append([{"symbol":"dropcol"},{"symbol":"df"},"str_col"])

    w.operations = temp_ops

    tdf = w.dataflow.cleaned_df
    assert 'str_col' not in tdf.columns
    '''
    #assert w.operation_results['transform_error'] is False
    field_names = [ f['col_name'] for f in tdf['dfviewer_config']['column_config'] ]
    assert 'str_col' not in field_names
    assert w.operation_results['generated_py_code'] == """def clean(df):
    df['int_col'] = smart_to_int(df['int_col'])
    df['str_col'] = df['str_col'].fillna(value='').astype('string').replace('', None)
    df.drop('str_col', axis=1, inplace=True)
    return df"""
    '''

def test_string_column_handling():
    """
    If the front end is passed numeric column names, nothing works, and no error is thrown
    """
    
    df = pd.DataFrame([["foo","bar","baz"]], columns=[10,20,30])
    bw = BuckarooWidget(df)
    #we want the  column have col_name 'a' and the header_name to be 10
    bw.df_display_args['main']['df_viewer_config']['column_config'][0]
    ten_col = bw.df_display_args['main']['df_viewer_config']['column_config'][0]
    assert ten_col['col_name'] == 'a'  # this is the field that ag-grid will read from
    assert ten_col['header_name'] == '10'  # this should be a string
    
    assert bw.df_data_dict['main'] == [{'index': 0, 'a': 'foo', 'b': 'bar', 'c': 'baz', 'level_0':0}]
    assert ten_col['tooltip_config'] == {'tooltip_type': 'simple', 'val_column': 'a'}


def _wire_stat_names(all_stats_payload):
    """Stat names present in a decoded ``all_stats`` parquet-b64 payload."""
    import base64
    import io
    import pyarrow.parquet as pq
    assert all_stats_payload['format'] == 'parquet_b64'
    raw = base64.b64decode(all_stats_payload['data'])
    tbl = pq.read_table(io.BytesIO(raw))
    return {n.split('__', 1)[1] for n in tbl.schema.names if '__' in n}


def test_all_stats_wire_payload_trimmed_to_displayed_keys():
    """The ``all_stats`` wire payload carries only the stats the frontend
    reads — the pinned-row values it looks up by ``primary_key_val`` and the
    histogram bins the color-map rule reads. Dead weight (``value_counts``,
    ``histogram_args``, ``memory_usage``, the ``is_*`` typing flags) stays on
    the dataflow's ``merged_sd`` for styling but never ships. See #880."""
    df = pd.DataFrame({'int_col': [1, 2, 3, 2, 1], 'flt': [1.5, 2.5, 3.5, 1.0, 2.0]})
    w = BuckarooWidget(df)

    merged_sd = w.dataflow.widget_args_tuple[2]
    # The full sd on the dataflow keeps everything for styling/regeneration.
    assert 'value_counts' in merged_sd['a']
    assert 'histogram_args' in merged_sd['a']

    wire_stats = _wire_stat_names(w.df_data_dict['all_stats'])
    # Dead weight is gone from the wire ...
    assert 'value_counts' not in wire_stats
    assert 'histogram_args' not in wire_stats
    assert 'memory_usage' not in wire_stats
    assert 'is_numeric' not in wire_stats
    # ... but everything the frontend reads survives.
    for needed in ('dtype', 'mean', 'std', 'min', 'max', 'median',
                   'histogram', 'histogram_bins',
                   'non_null_count', 'most_freq'):
        assert needed in wire_stats, needed


def test_pinned_mode_row_shows_datetime_mode():
    """The frontend's datetime displayer parses these strings with ``new Date``."""
    days = pd.to_datetime(['2024-01-02', '2024-01-02', '2024-03-04', None])
    df = pd.DataFrame({'naive': days, 'tz': days.tz_localize('America/New_York')})
    w = BuckarooWidget(df, pinned_rows=[inherit_('mode')])
    rows = resolve_summary_stats_payload(w.df_data_dict['all_stats'])
    mode_row = next(r for r in rows if r['index'] == 'mode')
    assert mode_row['a'] == '2024-01-02 00:00:00'
    # pandas 3 zones are zoneinfo, which check_and_fix_df converts to UTC: the same instant, written differently
    assert pd.Timestamp(mode_row['b']) == pd.Timestamp('2024-01-02', tz='America/New_York')


def test_non_unique_column_names():
    #you end up with columns named [0,1,2, 0,1,2]
    #refactor to instantiating the dataframe without concat

    with pytest.raises(DuplicateColumnsException):
        BuckarooWidget(pd.DataFrame([['a', 'b'], [1,2]], columns = [1,1]))


def test_init_sd():
    """
    I have run into a bug where init_sd causes an error in DefaultMainStyling, it shouldn't blow up
    """
    BuckarooWidget(simple_df, init_sd={'int_col': {'foo':8}})



def test_buckaroo_options_populate():
    """
    test that buckaroo_options are populated properly given AC Confs
    """

    df = pd.DataFrame({'a': ["30", "40"], 'b': ['aa', 'bb']})
    class AC2(AutocleaningConfig):
        name="AC2"
    class ACBuckaroo(BuckarooWidget):
        autoclean_conf = tuple([AC2, NoCleaningConf])
    
    bw = ACBuckaroo(df)
    assert bw.buckaroo_options["cleaning_method"] == ["AC2", ""]


def test_quick_commands_run():
    """
    test that quick_commands work with autocleaning disabled
    """

    df = pd.DataFrame({'a': ["30", "40"], 'b': ['aa', 'bb']})
    bw = BuckarooWidget(df)
    bw.buckaroo_state = {'cleaning_method': '',
        'post_processing': '',
        'sampled': False,
        'show_commands': False,
        'df_display': 'main',
        'search_string': '',
        'quick_command_args': {'search': ['aa']}}

    expected = pd.DataFrame({
        'a': ["30"],
        'b': ['aa']})
    assert bw.dataflow.quick_command_args == {'search': ['aa']}
    assert bw.dataflow.merged_operations == [[sQ('search'), s('df'), "col", "aa"]]
    assert bw.dataflow.processed_df.to_dict() == expected.to_dict()
    assert bw.dataflow.processed_df.to_dict() == expected.to_dict()


    # FIXME
    # I need unmerging logic to make this work
    # dataflow.merged_operations is the combination of quick_args (and possibly cleaning_ops) + operations that are executed.  Resetting bw.operations after this is merged would result in a loop
    # the ops from cleaning and quick_args are tagged so that they can be treated differently, changing cleaning or quick_args shouldn't affect manually editted operations
    #assert bw.operations == [[sQ('search'), s('df'), "col", "aa"]]


ORDER_DF = pd.DataFrame({'n1': [1, 2, 3], 's1': ['ab', 'b', 'c'], 'n2': [1.0, 2.0, 3.0], 's2': ['x', 'ay', 'z']})


def display_headers(bw):
    return {display: [cc['header_name'] for cc in args['df_viewer_config']['column_config']]
        for display, args in bw.df_display_args.items()}


@pytest.mark.parametrize("widget_klass", [BuckarooWidget, BuckarooInfiniteWidget])
def test_search_keeps_column_order(widget_klass):
    """Search's sd_updates only name the string columns, that mustn't move them to the front (#988)"""
    bw = widget_klass(ORDER_DF)
    before = display_headers(bw)
    assert before['main'] == ['n1', 's1', 'n2', 's2']
    bw.buckaroo_state = {**bw.buckaroo_state, 'quick_command_args': {'search': ['a']}}
    assert len(bw.dataflow.processed_df) == 2
    assert display_headers(bw) == before


@pytest.mark.parametrize("widget_klass", [BuckarooWidget, BuckarooInfiniteWidget])
def test_init_sd_keeps_column_order(widget_klass):
    """an init_sd that names one column doesn't move it to the front"""
    bw = widget_klass(ORDER_DF, init_sd={'s2': {'column_config_override': {'displayer_args': {'displayer': 'string'}}}})
    assert display_headers(bw)['main'] == ['n1', 's1', 'n2', 's2']


def test_quick_command_args_change_does_not_double_fire_operation_result():
    """Regression for #780.

    ``DataFlow._operation_result`` is registered as an ``@observe`` callback
    on ``('sampled_df', 'cleaning_method', 'quick_command_args', 'operations')``
    and sets ``self.operations = result[3]`` inside its own body. Without a
    reentry guard, the trait observer re-fires the method inside its own
    execution, doubling all downstream work (``handle_ops_and_clean``,
    ``_processed_result``, ``_get_summary_sd``, ``populate_df_meta``). On a
    500k-row xorq frame this manifested as ~2× search latency.

    Assert that handle_ops_and_clean runs exactly once per
    ``quick_command_args`` change (it's the per-fire workhorse — counting
    its invocations is the cleanest proxy for "_operation_result fired").
    """
    df = pd.DataFrame({'a': ["foo", "bar", "baz"], 'b': [1, 2, 3]})
    bw = BuckarooWidget(df)

    # Patch after construction so the init-time invocations don't count.
    call_count = {'n': 0}
    original_handle = bw.dataflow.ac_obj.handle_ops_and_clean

    def counting_handle(*args, **kwargs):
        call_count['n'] += 1
        return original_handle(*args, **kwargs)

    bw.dataflow.ac_obj.handle_ops_and_clean = counting_handle

    # Single external trait change.
    bw.dataflow.quick_command_args = {'search': ['ba']}

    assert call_count['n'] == 1, (
        f"_operation_result fired {call_count['n']} times for one "
        "quick_command_args change; see #780 — the observer re-enters via "
        "``self.operations = result[3]`` and doubles all downstream work."
    )


def test_default_tier_widget_change_sequence_and_merged_sd():
    """Characterization for the ``_handle_widget_change`` split (rows-first
    s1): a default-tier pandas widget keeps the order in which a search change
    reaches the dataflow's and widget's traits, and its merged_sd."""
    bw = BuckarooWidget(pd.DataFrame({
        'price': [12.5, 18.9, 7.4, 22.1, 14.0], 'qty': [1, 2, 1, 3, 2],
        'category': ['a', 'b', 'a', 'c', 'b']}))
    msd = bw.dataflow.merged_sd
    assert {col: (sd['length'], sd['_type']) for col, sd in msd.items()} == {
        'a': (5, 'float'), 'b': (5, 'integer'), 'c': (5, 'string')}
    # pandas 3 names the string dtype 'str' where pandas 2 says 'object'.
    assert [msd[col]['dtype'] for col in 'ab'] == ['float64', 'int64']
    assert msd['c']['dtype'] in ('object', 'str')
    assert msd['a']['mean'] == pytest.approx(14.98)

    seen = []
    bw.dataflow.observe(lambda c: seen.append(('dataflow', c['name'])), names=[
        'summary_sd', 'merged_sd', 'widget_args_tuple', 'df_data_dict',
        'df_display_args', 'df_meta', 'operations', 'raw_sd_key', 'clean_sd_key',
        'filt_sd_key', 'summary_stats_cache', 'processed_result', 'cleaned'])
    bw.observe(lambda c: seen.append(('widget', c['name'])),
        names=['df_data_dict', 'df_display_args', 'df_meta', 'operations'])
    bw.dataflow.quick_command_args = {'search': ['a']}
    assert seen == [
        ('widget', 'df_data_dict'), ('dataflow', 'df_data_dict'),
        ('widget', 'df_display_args'), ('dataflow', 'df_display_args'),
        ('dataflow', 'widget_args_tuple'), ('dataflow', 'merged_sd'),
        ('dataflow', 'summary_sd'), ('dataflow', 'processed_result'),
        ('widget', 'df_meta'), ('dataflow', 'df_meta'), ('dataflow', 'cleaned'),
        ('dataflow', 'summary_stats_cache'), ('dataflow', 'widget_args_tuple'),
        ('dataflow', 'merged_sd'), ('dataflow', 'filt_sd_key'),
        ('widget', 'operations'), ('dataflow', 'operations')]
    assert {col: (sd['length'], sd['filtered_length'])
        for col, sd in bw.dataflow.merged_sd.items()} == {
        'a': (5, 2), 'b': (5, 2), 'c': (5, 2)}


def test_multi_index_cols() -> None:
    df = get_multiindex_cols_df()
    bw = BuckarooWidget(df)
    col_config = bw.df_display_args['main']['df_viewer_config']['column_config']

    assert col_config[0]['col_path'] == ('foo', 'a')
    assert col_config[1]['col_path'] == ('foo', 'b')

def test_multi_index_int_cols() -> None:
    # a data column's col_path is the frame's own label, int levels included
    for df in [get_multiindex_int_cols_df(), get_multiindex_int_levels_df(), get_multiindex_int_names_df()]:
        col_config = BuckarooWidget(df).df_display_args['main']['df_viewer_config']['column_config']
        assert [cc['col_path'] for cc in col_config] == list(df.columns)

def test_multi_index_int_cols_overrides() -> None:
    # column_config_overrides are keyed by the frame's own labels, so int-containing tuples
    df = get_multiindex_int_cols_df()
    color_map_config = {'color_rule': 'color_map', 'map_name': 'BLUE_TO_YELLOW'}
    bw = BuckarooWidget(df, column_config_overrides={
        ('revenue', 2024): {'merge_rule': 'hidden'},
        ('units', 2023): {'color_map_config': color_map_config}})
    col_config = bw.df_display_args['main']['df_viewer_config']['column_config']
    assert [cc['col_path'] for cc in col_config] == [('revenue', 2023), ('units', 2023), ('units', 2024)]
    assert col_config[1]['color_map_config'] == color_map_config
    assert 'color_map_config' not in col_config[2]
    
def atest_symbol_meta():    
    """verifies that a symbol with a meta key can be added and
    properly interpretted.  This should probably be a lower level
    parser test

    """

    df = pd.read_csv('./docs/examples/data/2014-01-citibike-tripdata.csv')
    w = BuckarooWidget(df)
    assert w.operation_results['generated_py_code'] == '# instantiation, unused'
    w.operations = [[{"symbol":"dropcol", "meta":{}},{"symbol":"df"},"starttime"]]

    tdf = w.operation_results['transformed_df']
    assert w.operation_results['transform_error'] is False
    field_names = [ f['name'] for f in tdf['schema']['fields'] ]
    assert 'starttime' not in field_names


def xtest_interpreter_errors():
    w = BuckarooWidget(simple_df)
    w.operations = [
        [{"symbol":"dropcol"},{"symbol":"df"},"int_col"],
        #dropping the same column will result in an error
        [{"symbol":"dropcol"},{"symbol":"df"},"int_col"]]
    assert w.operation_results['transform_error'] == '''"['int_col'] not found in axis"'''


def xtest_displayed_after_interpreter_filter():
    """verify that the displayed number updates when an operation changes the size of cleaned_df  """
    pass


def test_auto_clean_preserve_error():
    dirty_df = pd.DataFrame(
        {
        "a": [10, 20, 30, 40, 10, 20.3, None, 8, 9, 10, 11, 20, None],
        "b": ["3", "4", "a", "5", "5", "b9", None, " 9", "9-", 11, "867-5309", "-9", None, ],
        "us_dates": ["", "07/10/1982", "07/15/1982", "7/10/1982", "17/10/1982", "03/04/1982",
            "03/02/2002", "12/09/1968", "03/04/1982", "", "06/22/2024","07/4/1776", "07/20/1969",
        ],
        "mostly_bool": [
            True, "True", "Yes", "On", "false", False, "1", "Off","0",
            " 0", "No",1, None,]})

    bw = AutocleaningBuckaroo(dirty_df)
    bw.buckaroo_state = {
        "cleaning_method": "aggressive", #aggressive, that's the change that throws the error
        "post_processing": "",
        "sampled": False,
        "show_commands": "1",
        "df_display": "main",
        "search_string": "",
        "quick_command_args": {}}
    assert len(bw.operations) == 3
    bw.operations = [
        [{ "symbol": "us_date",
        "meta": { "clean_strategy": "AggresiveCleaningGenOps",
                  "clean_col": "us_dates", "auto_clean": True }},
         {"symbol": "df" }, "us_dates" ],
        [{"symbol": "str_bool", "meta": { "clean_strategy": "AggresiveCleaningGenOps",
                                    "clean_col": "mostly_bool",
                                    "auto_clean": True}},
         {"symbol": "df"},"mostly_bool"],
        [{"symbol": "strip_int_parse",
      "meta": {
        "clean_strategy": "AggresiveCleaningGenOps",
        "clean_col": "b"
      }
    },
         { "symbol": "df" }, "b" ]]
    
    bw.buckaroo_state = {
        "cleaning_method": "conservative", #aggressive, that's the change that throws the error
        "post_processing": "",
        "sampled": False,
        "show_commands": "1",
        "df_display": "main",
        "search_string": "",
        "quick_command_args": {}}
    
def test_get_story_config():
    df = get_multiindex_cols_df()
    bw = BuckarooWidget(df)
    bw.get_story_config(test_name="basic_widget_test")
    #fix this when there is more debugging done
    #assert bw.get_story_config(test_name="basic_widget_test") == ""


# `import buckaroo` must never raise, and a DataFrame must still display, when an optional part of buckaroo
# breaks at import. Each case runs in a fresh interpreter, since buckaroo is already imported here.
_IMPORT_BREAKAGES = {
    # marimo's Pyodide (WASM) multiprocessing shim raises for every start method but spawn.
    'mp_context_raises': """
        import multiprocessing
        _get_context = multiprocessing.get_context
        def _wasm_get_context(method=None):
            if method != 'spawn':
                raise ValueError("WASM multiprocessing shim only supports 'spawn'")
            return _get_context(method)
        multiprocessing.get_context = _wasm_get_context
        """,
    # The file cache failing with anything other than ImportError.
    'file_cache_raises': """
        import importlib.abc
        class _Broken(importlib.abc.MetaPathFinder):
            def find_spec(self, name, path, target=None):
                if name == 'buckaroo.file_cache':
                    raise RuntimeError('file_cache broke')
        sys.meta_path.insert(0, _Broken())
        """,
}


@pytest.mark.parametrize('breakage', _IMPORT_BREAKAGES.values(), ids=_IMPORT_BREAKAGES.keys())
def test_import_and_display_survive_a_broken_optional_part(breakage):
    script = "import sys\n" + textwrap.dedent(breakage) + textwrap.dedent("""
        import pandas as pd
        import buckaroo
        bw = buckaroo.BuckarooWidget(pd.DataFrame({'a': [1, 2, 3]}))
        assert len(bw.df_data_dict['main']) == 3, bw.df_data_dict['main']
        """)
    result = subprocess.run([sys.executable, '-c', script], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr


def test_is_notebook_compatible_reads_notebook_version(monkeypatch):
    # Notebook 7.0.x has __version__ but no version_info.
    notebook = types.ModuleType('notebook')
    monkeypatch.setitem(sys.modules, 'notebook', notebook)
    monkeypatch.setattr(buckaroo, 'determine_jupter_env', lambda: 'jupyter-notebook')
    notebook.__version__ = '7.0.0'
    assert buckaroo.is_notebook_compatible()
    notebook.__version__ = '5.7.16'
    assert not buckaroo.is_notebook_compatible()

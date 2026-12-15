# -*- coding: utf-8 -*-
import inspect
import platform
import re
import sys
import warnings
from ._version import __version__
from .buckaroo_widget import BuckarooWidget, BuckarooInfiniteWidget, AutocleaningBuckaroo
from .dataflow.widget_extension_utils import DFViewer
from .artifact import prepare_buckaroo_artifact, to_html, artifact_to_json
from .widget_utils import is_in_ipython, is_in_marimo, enable, disable, determine_jupter_env
from .read_utils import read
try:
    from .file_cache.cache_utils import (get_global_file_cache, get_global_executor_log, ensure_executor_sqlite, get_cache_size, clear_file_cache, clear_executor_log, clear_oldest_cache_entries, format_cache_size)
except ImportError:
    # file_cache requires polars; make these available only when polars is installed
    pass
except Exception as e:
    # Any other failure costs only the file cache: `import buckaroo` must never raise.
    warnings.warn(f"buckaroo's file cache is unavailable: {e!r}")



def is_notebook_compatible():
    jupyter_env = determine_jupter_env()
    if jupyter_env == "jupyter-notebook":
        try:
            import notebook
            # __version__, not version_info: Notebook 7.0.x has no version_info. The floor is the
            # notebook extra's.
            return tuple(int(n) for n in re.findall(r'\d+', notebook.__version__)[:3]) >= (6, 5, 6)
        except Exception:
            pass
        return False
    else:
        return True

def warn_on_incompatible():
    if not is_notebook_compatible():
        import notebook
        print("Buckaroo is compatible with jupyter notebook >=6.5.6, or jupyterlab >=3.0")
        print("You seem to be executing this in jupyter notebook version %r" % str(notebook.__version__))
        print("You can upgrade to notebook 7 by running 'pip install --upgrade notebook'")
        print("Or you can try running jupyter lab with 'jupyter lab'")
        
              

def debug_packages():
    print("Selected Jupyter core packages...")
    jupyter_env = determine_jupter_env()
    print("executing in %s " % jupyter_env)
    packages = [
            "buckaroo",
            "jupyterlab",
            "notebook",
            "ipywidgets",
            "traitlets",
            "jupyter_core",
            "pandas",
            "numpy",
            "IPython",
            "ipykernel",
            "jupyter_client",
            "jupyter_server",
            "nbclient",
            "nbconvert",
            "nbformat",
            "qtconsole",
    ]
    
    for package in packages:
        try:
            mod = __import__(package)
            version = mod.__version__
        except ImportError:
            version = "not installed"
        print(f"{package:<17}:", version)
    for package in packages:
        try:
            mod = __import__(package)
            path = mod.__file__
        except ImportError:
            path = "not installed"
        print(f"{package:<17}:", path)

def is_running_in_mp_timeout() -> bool:
    """
    Check if the current code is running inside an mp_timeout decorator.
    
    Returns True if the current call stack includes either _execute_and_report
    or _execute_and_report_fork, which are the functions that execute code
    within the multiprocessing worker processes created by mp_timeout.
    
    Returns:
        bool: True if running inside mp_timeout decorator, False otherwise
    """
    try:
        stack = inspect.stack()
        for frame_info in stack:
            func_name = frame_info.function
            if func_name in ('_execute_and_report', '_execute_and_report_fork'):
                return True
        return False
    except Exception:
        # If we can't inspect the stack, assume we're not in mp_timeout
        return False

has_initted = False
try:
    if is_in_marimo():
        print("Buckaroo has been enabled as the default DataFrame viewer.  To return to default dataframe visualization use `from buckaroo.marimo_utils import marimo_unmonkeypatch; marimo_unmonkeypatch()`")
        from buckaroo.marimo_utils import marimo_monkeypatch
        marimo_monkeypatch()

    elif is_in_ipython():
        enable()
        print("Buckaroo has been enabled as the default DataFrame viewer.  To return to default dataframe visualization use `from buckaroo import disable; disable()`")
    
    else:
        if not is_running_in_mp_timeout() and not has_initted:
            # Route to stderr so the buckaroo.server stdout handshake stays unambiguous
            # (the Tauri sidecar parses stdout for BUCKAROO_PORT=<n>).
            print("must be running inside ipython to enable default display via enable()", file=sys.stderr)
            warn_on_incompatible()
    try:
        import polars
        if not platform.system() == "Windows":
            from buckaroo.read_utils import read, read_df
        else:
            #FIXME post some error message here explianing that these features aren't available on windows
            pass

    except ImportError:
        #if polars is installed, make read available as a base import
        pass
except Exception:
    print("error enabling buckaroo as default display formatter for dataframes (ignore message during testing/builds")
finally:
    has_initted = True


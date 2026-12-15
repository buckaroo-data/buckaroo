"""Code that differs by pandas version. Each name is bound once, at import, to the right implementation."""
import pandas as pd

# The only place buckaroo reads the pandas version: everything else imports this.
PANDAS_MAJOR = int(pd.__version__.split('.')[0])

if PANDAS_MAJOR >= 2:
    def int_parse(values):
        # The behavior we want: dtype_backend='pyarrow' returns Arrow-backed values, so ints stay
        # ints next to values that fail to parse, and the failures are <NA>.
        return pd.to_numeric(values, errors='coerce', dtype_backend='pyarrow')
else:
    def int_parse(values):
        # dtype_backend is a pandas 2.0 keyword. Without it the result is numpy: failures are NaN,
        # and ints next to a failure come back float64. Both callers treat NaN and <NA> alike.
        return pd.to_numeric(values, errors='coerce')

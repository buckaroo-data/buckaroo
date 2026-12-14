import marimo

__generated_with = "0.13.15"
app = marimo.App(width="medium")


@app.cell(hide_code=True)
async def _():
    import sys

    import marimo as mo
    import pandas as pd

    if "pyodide" in sys.modules:
        import micropip

        # Install buckaroo the way a user does, with its dependencies resolved
        # against the packages Pyodide bundles. The Playwright test
        # (wasm-marimo.spec.ts) answers the package index request for "buckaroo"
        # with the wheel built by CI, so this installs that wheel and not the
        # release on PyPI.
        await micropip.install("buckaroo")

    import numpy as np
    import pyarrow as pa

    # One string: marimo's browser console relay drops all but the first argument of a print.
    print(f"PYODIDE_VERSIONS python {sys.version.split()[0]} pandas {pd.__version__} pyarrow {pa.__version__} "
        f"numpy {np.__version__}")

    import buckaroo
    from buckaroo import BuckarooInfiniteWidget, BuckarooWidget
    from buckaroo.marimo_utils import marimo_monkeypatch

    marimo_monkeypatch()
    return BuckarooInfiniteWidget, BuckarooWidget, buckaroo, mo, pd


@app.cell
def _(buckaroo, mo):
    mo.md(f"buckaroo version: `{buckaroo.__version__}`")
    return


@app.cell
def _(BuckarooWidget, pd):
    # 'meta' holds dicts, a list, a string and None: the object-column cells
    # that to_parquet JSON-encodes.
    small_df = pd.DataFrame(
        {"name": ["Alice", "Bob", "Charlie", "Diana", "Eve"], "age": [30, 25, 35, 28, 32],
         "score": [88.5, 92.3, 76.1, 95.0, 81.7], "meta": [{"k": 1}, None, [1, 2], "x", {"n": {"deep": True}}]})
    BuckarooWidget(small_df)
    return (small_df,)


@app.cell
def _(BuckarooInfiniteWidget, pd):
    large_df = pd.DataFrame(
        {"id": range(200), "value": [i * 10 for i in range(200)], "label": [f"row_{i}" for i in range(200)]})
    BuckarooInfiniteWidget(large_df)
    return (large_df,)


if __name__ == "__main__":
    app.run()

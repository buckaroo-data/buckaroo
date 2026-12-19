"""Server-side xorq loading — mirrors ``buckaroo.server.data_loading``
for the xorq backend.

Isolated module so the xorq import surface stays out of the rest of
the server. The handler in ``handlers.py`` lazy-imports this module
inside ``LoadExprHandler.post`` so a server without ``buckaroo[xorq]``
installed still imports cleanly.
"""
from __future__ import annotations

import builtins
import inspect
import logging
import os
import traceback
import uuid
from pathlib import Path

import pyarrow.parquet as pq

from buckaroo.pluggable_analysis_framework.source_digest import text_digest, text_md5
from buckaroo.pluggable_analysis_framework.stat_cache import StatCache
from buckaroo.server.git_state_guard import install_git_state_guard
from buckaroo.server.window import clamp_window
from buckaroo.serialization_utils import make_infinite_resp
from buckaroo.xorq_buckaroo import (
    NoCleaningConfXorq, XorqAutocleaning, XorqDataflow, XorqDfStatsV2,
    XorqInfiniteSampling, _XORQ_ANALYSIS_KLASSES, _expr_count,
    window_to_parquet)

log = logging.getLogger(__name__)

# xorq captures git provenance by forking `git` from the compiler; from the
# long-lived multithreaded Tornado server that fork can SIGSEGV on macOS and
# fail /load_expr with a 500 (#885). Installing the guard here — the single
# module the server imports to touch xorq — makes every xorq build/load path
# the server drives dispatch git fork-free and degrade instead of crashing.
install_git_state_guard()


def _make_cache_storage(cache_storage_path):
    """Build the summary-stat cache (ADR-001) under a filesystem path string.

    Returns ``None`` when ``cache_storage_path`` is falsy so callers can
    check with a simple ``if self.cache_storage``.
    """
    if not cache_storage_path:
        return None
    return StatCache.for_cache_storage_path(cache_storage_path)


class XorqServerDataflow(XorqDataflow):
    """Headless XorqDataflow with infinite sampling.

    Mirrors the class-attribute set ``XorqBuckarooWidget`` injects into
    its ``InnerDataFlow`` (xorq_buckaroo.py:181-186) — without
    ``InnerDataFlow``'s widget-side ``_df_to_obj`` override, since the
    server never serialises a main-frame sample (``skip_main_serial=True``).

    ``extra_klasses`` is an optional list of additional ``@stat()``-decorated
    functions (or ``ColAnalysis`` subclasses) to fold into ``analysis_klasses``
    at the per-instance level. ``LoadExprHandler.post`` uses it to inject
    project-authored stats discovered under ``<project_root>/stats/*.py``
    and project-authored post-processing classes discovered under
    ``<project_root>/post_processing/*.py``; the built-in xorq stats are
    kept first so collisions resolve to the built-in.

    ``data_id`` identifies the rows the expression reads (for tallyman, the
    digest of the entry's snapshot). It keys the summary-stat cache; without
    it the key is a hash of ``expr``, computed once.
    """

    sampling_klass = XorqInfiniteSampling
    autocleaning_klass = XorqAutocleaning
    autoclean_conf = (NoCleaningConfXorq,)
    DFStatsClass = XorqDfStatsV2
    analysis_klasses = _XORQ_ANALYSIS_KLASSES

    def __init__(self, expr, *args, extra_klasses=None, cache_storage_path=None, data_id=None, **kwargs):
        if extra_klasses:
            # Per-instance override — class-level _XORQ_ANALYSIS_KLASSES is
            # left untouched so other sessions / direct widget usage don't
            # inherit one project's stats.
            self.analysis_klasses = list(_XORQ_ANALYSIS_KLASSES) + list(extra_klasses)
        self.cache_storage = _make_cache_storage(cache_storage_path)
        self.data_id = data_id
        super().__init__(expr, *args, **kwargs)


def load_expr_build_dir(build_dir: str, cache_dir=None):
    """Rehydrate an ibis expression from a xorq build directory.

    Wrapper around ``xorq.api.load_expr``. Build dirs that contain
    in-memory memtables (the small reference tables joined against a
    remote source) need a backend to re-read their parquet snapshot
    during rehydration. xorq's own datafusion backend is the natural
    default — it's what ``xo.connect()`` returns and what ships with
    every ``buckaroo[xorq]`` install. If the caller has already set
    a default (e.g. DuckDB), respect that.

    ``xorq.config.default_backend()`` is the xorq-internal singleton
    (cached in ``xorq.config.options.default_backend``). Calling it here
    pre-warms that singleton so xorq's own internal paths (e.g.
    ``deferred_reads_to_memtables``) all use it. ``load_expr`` still
    connects one backend per profile in the build on every call
    (``hydrate_cons``); that costs little, but xorq keeps each one alive
    for the process lifetime, which ``_release_load_state`` undoes (#896).

    xorq serializes only a cache node's ``relative_path``, so a loaded
    ``CachedNode`` resolves under ``~/.cache/xorq`` whatever directory the
    build was baked into. ``cache_dir`` points every parquet-backed cache
    node at that directory instead (``redirect_cache_dir``), so an embedder's
    baked snapshots are read rather than recomputed into a second copy
    (#972). Unset, xorq's default resolution is unchanged. Snapshots missing
    from ``cache_dir`` are written by ``heal_missing_snapshots``, which the
    caller runs (and times) separately."""
    from xorq.api import load_expr  # noqa: PLC0415  (lazy, see module docstring)
    from xorq.vendor import ibis  # noqa: PLC0415
    from xorq import config as xorq_config  # noqa: PLC0415
    # Pre-warm xorq's process-wide singleton. xorq.config.default_backend()
    # caches in xorq.config.options.default_backend (a separate object from
    # ibis.options.default_backend); calling it once here ensures subsequent
    # calls inside load_expr return the same SessionContext.
    con = xorq_config.default_backend()
    # Also set the ibis-vendor option for any ibis-internal paths that use it.
    if ibis.options.default_backend is None:
        ibis.options.default_backend = con
    preexisting_tables = set(con.list_tables())
    try:
        expr = load_expr(build_dir)
    finally:
        _release_load_state(con, preexisting_tables)
    if cache_dir:
        expr = redirect_cache_dir(expr, cache_dir)
    return expr


def _release_load_state(con, preexisting_tables):
    """Free what ``xorq.api.load_expr`` keeps for the process lifetime (#896).

    ``translate_from_yaml`` is an unbounded ``lru_cache`` keyed on the
    per-load translation context, so it holds every loaded tree and the
    backends ``hydrate_cons`` connected for it long after the session that
    loaded it is gone. Each load builds a new context, so a later load
    can't hit those entries and clearing them only frees memory.

    Rehydrating a memtable reads its parquet snapshot through ``con``,
    which registers an ``ibis_read_parquet_*`` table there per load. The
    rows are already in the memtable by the time ``load_expr`` returns."""
    from xorq.ibis_yaml.common import translate_from_yaml  # noqa: PLC0415
    translate_from_yaml.cache_clear()
    for name in set(con.list_tables()) - preexisting_tables:
        con.drop_table(name, force=True)


def release_memtables(expr) -> None:
    """Drop ``expr``'s memtables from xorq's default backend (#896).

    xorq's datafusion backend registers a memtable's rows on the default
    backend each time an expression over it executes and, unlike upstream
    ibis, never deregisters them, so they stay resident after the session
    holding ``expr`` lets go of it. Every execute registers the memtable
    again first, so dropping a name another live session also uses costs
    that session nothing."""
    from xorq import config as xorq_config  # noqa: PLC0415
    from xorq.common.utils.graph_utils import walk_nodes  # noqa: PLC0415
    from xorq.vendor.ibis.expr import operations as ops  # noqa: PLC0415
    con = xorq_config.default_backend()
    for name in {op.name for op in walk_nodes(ops.InMemoryTable, expr)}:
        con.drop_table(name, force=True)


def redirect_cache_dir(expr, cache_dir):
    """Point every parquet-backed ``CachedNode`` at ``cache_dir``.

    xorq's own ``load_expr(cache_dir=...)`` does this with
    ``expr.op().replace``, which does not descend into ``Expr``-valued fields
    (``CachedNode.parent``, ``RemoteTable.remote_expr``). A cache node nested
    in another's parent keeps ``base_path=None`` — and because a cache key
    hashes its parent's storage, the outer node then misses too.
    ``replace_nodes`` descends those fields, so every node in the closure is
    redirected."""
    # Lazy, like every xorq import here: tests import this module without
    # buckaroo[xorq] installed.
    from attr import evolve  # noqa: PLC0415
    from xorq.caching import ParquetStorage  # noqa: PLC0415
    from xorq.common.utils.graph_utils import replace_nodes  # noqa: PLC0415
    from xorq.expr.relations import CachedNode  # noqa: PLC0415
    cache_dir = Path(cache_dir)

    def replacer(node, kwargs):
        if kwargs:
            node = node.__recreate__(kwargs)
        if isinstance(node, CachedNode) and isinstance(node.cache.storage, ParquetStorage):
            cache = evolve(node.cache, storage=evolve(node.cache.storage, base_path=cache_dir))
            return node.__recreate__(dict(zip(node.__argnames__, node.__args__)) | {"cache": cache})
        return node

    return replace_nodes(replacer, expr).to_expr()


def _outermost_cache_nodes(expr):
    """The ``CachedNode``s reachable from ``expr`` without passing through
    another one: the snapshots a query of ``expr`` reads first."""
    from xorq.common.utils.graph_utils import gen_children_of, to_node  # noqa: PLC0415
    from xorq.expr.relations import CachedNode  # noqa: PLC0415
    seen, found, stack = set(), [], [to_node(expr)]
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        if isinstance(node, CachedNode):
            found.append(node)
        else:
            stack.extend(gen_children_of(node))
    return found


def _write_snapshot(parent, path: Path, parquet_metadata=None):
    """Execute ``parent`` into the parquet snapshot at ``path``.

    The rows go to a temp file no other writer uses, which ``os.replace``
    then moves into place atomically: the snapshot appears whole or not at
    all, and another writer of the same key costs duplicate work, never a
    corrupt file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with parent.to_pyarrow_batches() as batches:
            schema = batches.schema
            if parquet_metadata:
                schema = schema.with_metadata((schema.metadata or {}) | parquet_metadata)
            with pq.ParquetWriter(str(tmp_path), schema) as writer:
                for batch in batches:
                    writer.write_batch(batch)
        os.replace(tmp_path, path)
    finally:
        tmp_path.unlink(missing_ok=True)


def heal_missing_snapshots(expr):
    """Write the parquet snapshots a query of ``expr`` would find missing,
    and return their paths.

    With a shared ``cache_dir`` the server is a second writer into the
    embedder's cache. xorq's ``ParquetStorage.put`` writes through a fixed
    ``<key>.parquet.tmp``, so two writers of one key can clobber each
    other's partial file and leave a corrupt snapshot that ``exists()``
    reports as a hit. The heal writes each snapshot itself instead, through
    ``_write_snapshot``, and takes no lock that another process could hold.

    The walk follows xorq's lazy read path. A cache node whose snapshot
    exists answers every query below it, so nothing under it is touched. A
    missing one first has the snapshots its parent reads healed, so running
    the parent reads them rather than having xorq ``put`` them. Only the
    root's snapshot gets provenance, as in xorq's executor.

    Each write is logged: against a baked cache it usually means
    ``cache_dir`` is spelled differently from the path the embedder baked
    with, which xorq hashes into the key of every cache node above
    another."""
    from xorq.caching import ParquetStorage  # noqa: PLC0415
    from xorq.common.utils.provenance_utils import build_provenance_metadata  # noqa: PLC0415
    root = expr.op()
    visited = set()
    written = []

    def heal(node):
        if node in visited:
            return
        visited.add(node)
        cache = node.cache
        key = cache.calc_key(node.parent)
        if cache.storage.exists(key):
            return
        for inner in _outermost_cache_nodes(node.parent):
            heal(inner)
        # Any other storage is left for xorq to write at query time.
        if not isinstance(cache.storage, ParquetStorage):
            return
        path = Path(cache.storage.get_path(key))
        metadata = (build_provenance_metadata(expr, cache.strategy, cache.storage)
            if node is root else None)
        log.info("cache_dir heal: writing missing snapshot %s", path)
        _write_snapshot(node.parent, path, metadata)
        written.append(path)

    for node in _outermost_cache_nodes(expr):
        heal(node)
    return written


def get_xorq_metadata(xorq_dataflow: XorqServerDataflow, build_dir: str) -> dict:
    """Metadata payload matching ``data_loading.get_metadata``'s shape."""
    expr = xorq_dataflow.processed_df
    columns = [{"name": str(name), "dtype": str(dtype)}
        for name, dtype in expr.schema().items()]
    return {"path": build_dir, "rows": _expr_count(expr), "columns": columns}


# ---------------------------------------------------------------------------
# project-authored summary stats (loaded from <project_root>/stats/*.py)
# ---------------------------------------------------------------------------

# Names from ``builtins`` that the exec'd stat source is allowed to see.
# Notable absences: ``__import__``, ``open``, ``exec``, ``eval``, ``compile``,
# ``input``, ``getattr``/``setattr``/``delattr`` — without those the function
# body cannot reach the filesystem, the import system, or the live process
# graph through name lookup. Not a real sandbox (a determined caller can
# walk ``col.__class__.__mro__``); acceptable because the project owner is
# trusted (the buckaroo subprocess only reads project paths a host like
# pydata-app explicitly passed in).
SAFE_BUILTIN_NAMES = ("True", "False", "None", "abs", "min", "max", "round", "sum", "len", "int", "float", "str", "bool", "list", "tuple", "dict", "set", "range", "enumerate", "zip", "map", "filter", "isinstance", "issubclass", "type")


def _safe_builtins() -> dict:
    return {n: getattr(builtins, n) for n in SAFE_BUILTIN_NAMES}


def load_project_stat_klasses(project_root) -> list:
    """Scan ``<project_root>/stats/*.py`` and return wrapped ``@stat()`` funcs.

    Each file must define a callable ``compute(col)`` returning an ibis
    expression. The function is renamed to the filename stem and decorated
    with ``@stat()`` from ``pluggable_analysis_framework.stat_func`` so it
    slots into the same ``XORQ_STATS_V2`` list as the built-in xorq stats —
    the ``XorqStatPipeline`` doesn't distinguish.

    Files whose name starts with ``_`` (e.g. ``_disabled.py``, ``_helpers.py``)
    are skipped, as a convention for parking work-in-progress without
    removing it from the project directory.

    Errors in any one file are logged and the file is skipped — one bad
    stat shouldn't keep the rest from loading.
    """
    stats_dir = Path(project_root) / "stats"
    if not stats_dir.is_dir():
        return []

    # Local imports — keep the noisy stat_func module surface off this
    # file's import path. The @stat decorator + XorqColumn marker live
    # in the pluggable framework rather than xorq itself.
    from buckaroo.pluggable_analysis_framework.stat_func import (
        XorqColumn, stat)

    klasses: list = []
    for path in sorted(stats_dir.glob("*.py")):
        if path.name.startswith("_"):
            continue
        name = path.stem
        if not name.isidentifier():
            log.warning(
                "project stat %s: filename stem is not a valid python identifier; skipping",
                path)
            continue
        try:
            wrapped = _compile_project_stat(name, path, stat, XorqColumn)
        except Exception as e:
            log.warning("project stat %s skipped: %s", path, e)
            continue
        klasses.append(wrapped)
    return klasses


def _compile_project_stat(name: str, path: Path, stat_decorator, XorqColumn):
    """Read, exec, validate, and wrap one stat file. Raises on any failure;
    the caller logs + skips. Kept separate so the per-file try/except in
    the loader doesn't accidentally hide bugs in the loop bookkeeping."""
    source = path.read_text()
    globs: dict = {"__builtins__": _safe_builtins()}
    # Expose ibis / xorq inside the function body for stats that need
    # references beyond bare column methods (literal, case().when(), etc.).
    try:
        from xorq.vendor import ibis as _ibis  # noqa: PLC0415
        globs["ibis"] = _ibis
    except ImportError:
        pass
    try:
        import xorq.api as _xo  # noqa: PLC0415
        globs["xorq"] = _xo
    except ImportError:
        pass

    # Single shared namespace for globals + locals so top-level
    # constants and helper functions in the stat file are visible to
    # ``compute`` when it runs. With separate dicts, ``compute`` captures
    # ``globs`` as its ``__globals__`` while module-level names land in
    # ``locals`` — every call would NameError.
    exec(compile(source, str(path), "exec"), globs)

    compute = globs.get("compute")
    if not callable(compute):
        raise ValueError("no callable 'compute' defined")

    sig = inspect.signature(compute)
    params = list(sig.parameters.values())
    if len(params) != 1:
        raise ValueError(
            f"compute() must take exactly one parameter, got {len(params)}")

    # Inject the XorqColumn annotation on the single param so the @stat
    # decorator marks the function as needing raw column data (the
    # pipeline then passes the actual ibis column expression in rather
    # than looking up a stat keyed by the parameter name).
    compute.__annotations__ = {params[0].name: XorqColumn}
    compute.__name__ = name
    compute.__qualname__ = name
    wrapped = stat_decorator()(compute)
    # Key cached cells by the source this stat was compiled from, not by
    # whatever the file holds when the key is computed.
    wrapped._stat_func.source_digest = text_digest(source)
    return wrapped


# ---------------------------------------------------------------------------
# project-authored post-processing (loaded from <project_root>/post_processing/*.py)
# ---------------------------------------------------------------------------


def load_project_post_processing_klasses(project_root) -> list:
    """Scan ``<project_root>/post_processing/*.py`` and return wrapped
    ``ColAnalysis`` subclasses for use as post-processing methods.

    Each file must define a callable ``process(expr)`` returning either
    a new ibis expression or a pandas DataFrame — the same shape
    ``XorqDataflow.add_processing`` accepts at the widget API. The
    function is wrapped in a ``ColAnalysis`` subclass with
    ``post_processing_method = <filename_stem>`` and a
    ``post_process_df`` classmethod that delegates to ``process``;
    ``filter_analysis(analysis_klasses, "post_processing_method")``
    in ``CustomizableDataflow`` then surfaces it through
    ``post_processing_klasses`` and the ``buckaroo_options`` dropdown.

    Files whose name starts with ``_`` are skipped (parking convention).
    Errors in any one file are logged and the file is skipped — one
    bad post-processor shouldn't keep the rest from loading.
    """
    pp_dir = Path(project_root) / "post_processing"
    if not pp_dir.is_dir():
        return []

    klasses: list = []
    for path in sorted(pp_dir.glob("*.py")):
        if path.name.startswith("_"):
            continue
        name = path.stem
        if not name.isidentifier():
            log.warning(
                "project post_processing %s: filename stem is not a valid python identifier; skipping",
                path)
            continue
        try:
            wrapped = _compile_project_post_processing(name, path)
        except Exception as e:
            log.warning("project post_processing %s skipped: %s", path, e)
            continue
        klasses.append(wrapped)
    return klasses


def _compile_project_post_processing(name: str, path: Path):
    """Read, exec, validate, and wrap one post-processing file into a
    ``ColAnalysis`` subclass. Mirror of ``_compile_project_stat`` for
    the post-processing channel: instead of an ``@stat()``-decorated
    function, returns a class shaped like the ``DecoratedXorqProcessing``
    that ``XorqDataflow.add_processing`` builds at runtime —
    ``post_processing_method = <stem>`` and a ``post_process_df``
    classmethod returning ``[process(expr), {}]``.
    """
    # Local import — ColAnalysis lives in the pluggable framework and
    # only the post-processing path needs it from this module.
    from buckaroo.pluggable_analysis_framework.col_analysis import ColAnalysis  # noqa: PLC0415

    source = path.read_text()
    globs: dict = {"__builtins__": _safe_builtins()}
    # Same ibis / xorq exposure as the stat loader so post-processors
    # can reach beyond bare expression methods (literals, case().when(),
    # xorq.deferred_read_parquet, etc.).
    try:
        from xorq.vendor import ibis as _ibis  # noqa: PLC0415
        globs["ibis"] = _ibis
    except ImportError:
        pass
    try:
        import xorq.api as _xo  # noqa: PLC0415
        globs["xorq"] = _xo
    except ImportError:
        pass

    # Single shared namespace so top-level constants and helper
    # functions are visible at call time — same Codex P1 hazard the
    # stat loader documents.
    exec(compile(source, str(path), "exec"), globs)

    process = globs.get("process")
    if not callable(process):
        raise ValueError("no callable 'process' defined")

    sig = inspect.signature(process)
    params = list(sig.parameters.values())
    if len(params) != 1:
        raise ValueError(
            f"process() must take exactly one parameter, got {len(params)}")

    # Default-arg capture (`_f=process`) on the lambda binds the loaded
    # process function at class-construction time so a later iteration
    # of the loader loop can't shadow it via the outer ``process`` name.
    return type(f"ProjectPostProcessing_{name}", (ColAnalysis,), {
        "provides_defaults": {},
        "post_processing_method": name,
        # Identify the post-processing in the stat cache's scope_id by the
        # source it was compiled from (see stat_cache.post_processing_hash).
        "source_file": str(path),
        "source_md5": text_md5(source),
        "post_process_df": classmethod(
            lambda kls, expr, _f=process: [_f(expr), {}]),
    })


# ---------------------------------------------------------------------------
# project-authored display klasses (loaded from <project_root>/display/*.py)
# ---------------------------------------------------------------------------


def load_project_display_klasses(project_root) -> list:
    """Scan ``<project_root>/display/*.py`` for ``ColAnalysis`` subclasses
    with a ``df_display_name`` attribute and return them as ``extra_klasses``.

    Unlike the stat and post-processing loaders, display files define full
    class bodies rather than a single function. Each file is exec'd with
    ``ColAnalysis`` and the standard styling base classes in scope; any
    class found in the resulting namespace that (a) subclasses ``ColAnalysis``
    and (b) carries a ``df_display_name`` string is collected.

    Because ``filter_analysis(klasses, "df_display_name")`` maps display-name
    → last-klass-wins, a display klass loaded here overrides the built-in
    ``DefaultMainStyling`` (``df_display_name = "main"``) for this session
    only — ``_XORQ_ANALYSIS_KLASSES`` is not mutated.

    Files whose name starts with ``_`` are skipped (parking convention).
    Errors in any one file are logged and the file is skipped.
    """
    display_dir = Path(project_root) / "display"
    if not display_dir.is_dir():
        return []

    bases = _display_bases()
    klasses: list = []
    for path in sorted(display_dir.glob("*.py")):
        if path.name.startswith("_"):
            continue
        if not path.stem.isidentifier():
            log.warning(
                "project display %s: filename stem is not a valid python identifier; skipping",
                path)
            continue
        try:
            klasses.extend(_compile_project_display(path, *bases))
        except Exception as e:
            log.warning("project display %s skipped: %s", path, e)
    return klasses


def compile_display_source(source: str, name: str) -> list:
    """Exec display source text the way ``load_project_display_klasses``
    execs a ``display/<name>.py`` file, and return the display klasses it
    defines.

    Same sandbox builtins and injected base classes as the loader, but
    where the loader logs and skips a file that fails, this raises, so a
    host can vet source before writing it into a project. ``name`` plays
    the file stem's part and must be a python identifier, as the loader
    requires. Loading doesn't style anything; ``check_styling`` in
    ``buckaroo.dataflow.styling_core`` catches a klass that loads but
    can't style a column.
    """
    if not name.isidentifier():
        raise ValueError(
            f"display name {name!r} is not a valid python identifier; "
            "load_project_display_klasses would skip it")
    return _exec_display_source(source, name, name, *_display_bases())


def _display_bases() -> tuple:
    """ColAnalysis and the styling classes a display file can subclass
    without importing them."""
    from buckaroo.pluggable_analysis_framework.col_analysis import ColAnalysis  # noqa: PLC0415
    from buckaroo.customizations.styling import (  # noqa: PLC0415
        DefaultMainStyling, DefaultSummaryStatsStyling, StylingAnalysis)
    return ColAnalysis, DefaultMainStyling, DefaultSummaryStatsStyling, StylingAnalysis


def _compile_project_display(path: Path, ColAnalysis, *extra_bases):
    """Exec one display file and return all ColAnalysis subclasses with
    ``df_display_name`` found in its namespace. Raises on syntax errors
    so the loader can log-and-skip. Returns an empty list when a valid
    file defines no qualifying classes (not an error)."""
    return _exec_display_source(path.read_text(), str(path.stem), str(path), ColAnalysis, *extra_bases)


def _exec_display_source(source: str, name: str, filename: str, ColAnalysis, *extra_bases) -> list:
    safe = _safe_builtins()
    # __build_class__ is the CPython hook that executes class bodies; without
    # it, any ``class Foo:`` statement raises NameError. Adding it opens more
    # exec surface than the function-only stat/post-processing loaders — class
    # bodies run arbitrary code at definition time (descriptors,
    # __init_subclass__, metaclasses). Display files are project-developer-
    # authored, not end-user input, so this is acceptable; keep that scope in
    # mind if the sandbox model is ever revisited.
    safe["__build_class__"] = __build_class__
    safe["classmethod"] = classmethod
    safe["staticmethod"] = staticmethod
    # super() is a builtin but not in SAFE_BUILTIN_NAMES; without it,
    # calling super() inside any method succeeds at class-definition time
    # but raises NameError at render time — the common override pattern
    # (subclass DefaultMainStyling, call super().style_column(...)) would
    # silently break.
    safe["super"] = super
    globs: dict = {"__builtins__": safe, "__name__": name, "ColAnalysis": ColAnalysis}
    for base in extra_bases:
        globs[base.__name__] = base

    # Track identities of pre-injected classes so we don't return them as
    # user-defined klasses — they're context for the file, not the output.
    injected_ids = {id(ColAnalysis)} | {id(b) for b in extra_bases}

    exec(compile(source, filename, "exec"), globs)

    found = []
    for obj in globs.values():
        if (isinstance(obj, type)
                and id(obj) not in injected_ids
                and issubclass(obj, ColAnalysis)
                and isinstance(getattr(obj, "df_display_name", None), str)):
            found.append(obj)
    return found


def handle_infinite_request_xorq(xorq_dataflow: XorqServerDataflow,
        payload_args: dict, search_string: str = "") -> tuple[dict, bytes]:
    """Drive one infinite_request window against a xorq expression.

    Reads the current ``processed_df`` (the expression, post-filter)
    from ``widget_args_tuple``, optionally applies a live ``search_string``
    contains-filter on top (#838 — keeps per-keystroke edits off the
    stat pipeline that ``quick_command_args.search`` triggers), then
    delegates to ``window_to_parquet`` and returns the
    ``(json_msg, parquet_bytes)`` pair the WebSocket handler ships as
    a text + binary frame pair (matching the pandas/polars paths)."""
    from buckaroo.customizations.xorq_commands import search_expr
    _unused, processed_df, merged_sd = xorq_dataflow.widget_args_tuple
    if processed_df is None:
        return ({"type": "infinite_resp", "key": payload_args, "length": 0}, b"")

    try:
        filtered_expr = search_expr(processed_df, search_string) if search_string else processed_df

        sort = payload_args.get("sort")
        sort_col = None
        ascending = True
        if sort:
            sort_col = merged_sd[sort]["orig_col_name"]
            ascending = payload_args.get("sort_direction") == "asc"

        total_length = _expr_count(filtered_expr)
        # Clamp the request window to a bounded slice — protects
        # against ``end >> total_rows`` requests that would otherwise
        # ship the entire table in a single WS frame. See #797.
        start, end = clamp_window(
            payload_args.get("start"), payload_args.get("end"), total_length)
        parquet_bytes = window_to_parquet(filtered_expr, start, end, sort_col, ascending)
        # Native pyarrow parquet — strings are not JSON-wrapped.
        return make_infinite_resp(payload_args, total_length, parquet_bytes, json_columns=[])
    except Exception:
        return ({"type": "infinite_resp", "key": payload_args,
            "length": 0, "error_info": traceback.format_exc()}, b"")

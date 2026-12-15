import { describe, it, expect } from 'vitest';
import { DuckBackend } from '../src/backend';
import type { DuckSource, DescribeRow, SummarizeRow } from '../src/DuckSource';

/**
 * A fake DuckSource — exercises the orchestrator (rename → stats → config →
 * windowed-SQL → envelope) without a native DuckDB. The real round-trip is
 * covered by spike.duckdb.test.ts.
 */
function fakeSource(): DuckSource & { lastCopyQuery?: string } {
  const src: DuckSource & { lastCopyQuery?: string } = {
    async describe(): Promise<DescribeRow[]> {
      return [
        { name: 'price', type: 'DOUBLE' },
        { name: 'name', type: 'VARCHAR' },
      ];
    },
    async summarize(): Promise<SummarizeRow[]> {
      return [
        {
          column_name: 'a',
          column_type: 'DOUBLE',
          min: '1.5',
          max: '9.5',
          approx_unique: 5,
          avg: '5.0',
          std: '2.0',
          q25: '2',
          q50: '5',
          q75: '8',
          count: 42,
          null_percentage: 0,
        },
        {
          column_name: 'b',
          column_type: 'VARCHAR',
          min: 'a',
          max: 'z',
          approx_unique: 7,
          avg: null,
          std: null,
          q25: null,
          q50: null,
          q75: null,
          count: 42,
          null_percentage: 0,
        },
        {
          column_name: 'index',
          column_type: 'BIGINT',
          min: '0',
          max: '41',
          approx_unique: 42,
          avg: '20.5',
          std: '12',
          q25: '10',
          q50: '20',
          q75: '31',
          count: 42, // total rows
          null_percentage: 0,
        },
      ];
    },
    async queryRows(): Promise<Array<Record<string, unknown>>> {
      // both columns are low-cardinality here (approx_unique ≤ 7), so only the
      // categorical value-counts query runs; return a single dominant category.
      return [{ name: 'x', c: 42, non_null: 42, unique_count: 0 }];
    },
    async copyToParquet(query: string): Promise<Uint8Array> {
      src.lastCopyQuery = query;
      return new Uint8Array([1, 2, 3, 4]);
    },
  };
  return src;
}

describe('DuckBackend.initialState', () => {
  it('builds a read-only viewer initial_state with renamed columns + stats', async () => {
    const backend = new DuckBackend(fakeSource(), 'SELECT * FROM t');
    const msg = await backend.initialState();

    expect(msg.type).toBe('initial_state');
    // total derived from the index column's SUMMARIZE count
    expect(msg.df_meta.total_rows).toBe(42);
    expect(msg.df_meta.columns).toBe(2);

    const cfg = msg.df_display_args.main.df_viewer_config;
    expect(cfg.column_config.map((c) => c.col_name)).toEqual(['a', 'b']);
    expect(cfg.column_config[0].header_name).toBe('price');

    // the live infinite source MUST be keyed 'main' — the viewer only wires the
    // on-demand datasource for that exact key; any other key renders empty.
    expect(msg.df_display_args.main.data_key).toBe('main');
    // main rows are empty (delivered via infinite_request); stats are inline json
    expect(msg.df_data_dict.main).toEqual([]);
    const stats = msg.df_data_dict.all_stats as {
      format: string;
      data: Array<Record<string, unknown>>;
    };
    expect(stats.format).toBe('json');
    expect(stats.data.length).toBeGreaterThan(0);

    // the histogram pinned row sits right after dtype and carries a bar list
    // per column (categorical fallback here)
    expect(cfg.pinned_rows[1]).toEqual({
      primary_key_val: 'histogram',
      displayer_args: { displayer: 'histogram' },
    });
    const histoRow = stats.data.find((r) => r.index === 'histogram')!;
    expect(stats.data.indexOf(histoRow)).toBe(1);
    expect(histoRow.a).toEqual([{ name: 'x', cat_pop: 100 }]);
    expect(histoRow.b).toEqual([{ name: 'x', cat_pop: 100 }]);
  });
});

describe('DuckBackend.handleInfiniteRequest', () => {
  it('emits a parquet_b64 envelope and a windowed/sorted query', async () => {
    const src = fakeSource();
    const backend = new DuckBackend(src, 'SELECT * FROM t');
    await backend.initialState(); // establishes total + plan

    const resp = await backend.handleInfiniteRequest({
      sourceName: 'main',
      start: 0,
      end: 10,
      origEnd: 10,
      sort: 'a',
      sort_direction: 'desc',
    });

    expect(resp.type).toBe('infinite_resp');
    expect(resp.length).toBe(42);
    expect(resp.payload).toEqual({
      format: 'parquet_b64',
      data: Buffer.from([1, 2, 3, 4]).toString('base64'),
    });
    expect(src.lastCopyQuery).toContain('ORDER BY a DESC, index ASC');
    expect(src.lastCopyQuery).toContain('LIMIT 10 OFFSET 0');
  });
});

/**
 * A fake whose summarize varies by SQL: the search-filtered relation (its SQL
 * carries `contains(`) reports 2 rows, the unfiltered base reports 5. The
 * column 'a' is text (VARCHAR), so it is a search target.
 */
function searchableSource(): DuckSource & { summarizeQueries: string[]; lastCopyQuery?: string } {
  const src: DuckSource & { summarizeQueries: string[]; lastCopyQuery?: string } = {
    summarizeQueries: [],
    async describe(): Promise<DescribeRow[]> {
      return [
        { name: 'name', type: 'VARCHAR' },
        { name: 'price', type: 'DOUBLE' },
      ];
    },
    async summarize(stmt: string): Promise<SummarizeRow[]> {
      src.summarizeQueries.push(stmt);
      const count = stmt.includes('contains(') ? 2 : 5;
      const base = (column_name: string, column_type: string): SummarizeRow => ({
        column_name,
        column_type,
        min: null,
        max: null,
        approx_unique: count,
        avg: null,
        std: null,
        q25: null,
        q50: null,
        q75: null,
        count,
        null_percentage: 0,
      });
      return [base('a', 'VARCHAR'), base('b', 'DOUBLE'), base('index', 'BIGINT')];
    },
    async copyToParquet(query: string): Promise<Uint8Array> {
      src.lastCopyQuery = query;
      return new Uint8Array([9]);
    },
  };
  return src;
}

/**
 * A fake with NO text columns. An active search must match nothing (its SQL
 * carries the always-false `1=0` predicate → 0 rows); the unfiltered base
 * reports 5.
 */
function numericOnlySource(): DuckSource & { lastCopyQuery?: string } {
  const src: DuckSource & { lastCopyQuery?: string } = {
    async describe(): Promise<DescribeRow[]> {
      return [
        { name: 'x', type: 'DOUBLE' },
        { name: 'y', type: 'BIGINT' },
      ];
    },
    async summarize(stmt: string): Promise<SummarizeRow[]> {
      const count = stmt.includes('1=0') ? 0 : 5;
      const base = (column_name: string, column_type: string): SummarizeRow => ({
        column_name, column_type, min: null, max: null, approx_unique: count,
        avg: null, std: null, q25: null, q50: null, q75: null, count, null_percentage: 0,
      });
      return [base('a', 'DOUBLE'), base('b', 'BIGINT'), base('index', 'BIGINT')];
    },
    async copyToParquet(query: string): Promise<Uint8Array> {
      src.lastCopyQuery = query;
      return new Uint8Array([9]);
    },
  };
  return src;
}

/** A fake with a VARCHAR (searchable) and a BOOLEAN (string displayer, NOT searched). */
function varcharAndBooleanSource(): DuckSource {
  return {
    async describe(): Promise<DescribeRow[]> {
      return [
        { name: 'label', type: 'VARCHAR' },
        { name: 'flag', type: 'BOOLEAN' },
      ];
    },
    async summarize(stmt: string): Promise<SummarizeRow[]> {
      const count = stmt.includes('contains(') ? 2 : 5;
      const base = (column_name: string, column_type: string): SummarizeRow => ({
        column_name, column_type, min: null, max: null, approx_unique: count,
        avg: null, std: null, q25: null, q50: null, q75: null, count, null_percentage: 0,
      });
      return [base('a', 'VARCHAR'), base('b', 'BOOLEAN'), base('index', 'BIGINT')];
    },
    async copyToParquet(): Promise<Uint8Array> {
      return new Uint8Array([9]);
    },
  };
}

describe('DuckBackend search', () => {
  it('without search, filtered_rows equals total_rows and no highlight', async () => {
    const backend = new DuckBackend(searchableSource(), 'SELECT * FROM t');
    const msg = await backend.initialState();
    expect(msg.df_meta.total_rows).toBe(5);
    expect(msg.df_meta.filtered_rows).toBe(5);
    const stringCol = msg.df_display_args.main.df_viewer_config.column_config.find(
      (c) => c.displayer_args.displayer === 'string',
    )!;
    expect(stringCol.displayer_args).not.toHaveProperty('highlight_phrase');
  });

  it('filters stats, keeps total_rows, and sets highlight_phrase on text columns', async () => {
    const src = searchableSource();
    const backend = new DuckBackend(src, 'SELECT * FROM t');
    await backend.initialState(); // caches the unfiltered total (5)

    backend.setSearch('Al');
    const msg = await backend.initialState();

    // total stays the unfiltered count; filtered reflects the search
    expect(msg.df_meta.total_rows).toBe(5);
    expect(msg.df_meta.filtered_rows).toBe(2);

    // the stats SUMMARIZE ran against a relation carrying the search WHERE
    expect(src.summarizeQueries.some((q) => q.includes('contains('))).toBe(true);

    // highlight_phrase plumbed onto the text column displayer
    const stringCol = msg.df_display_args.main.df_viewer_config.column_config.find(
      (c) => c.displayer_args.displayer === 'string',
    )!;
    expect(stringCol.displayer_args).toMatchObject({ highlight_phrase: ['Al'] });
  });

  it('runs the histogram queries against the search-filtered relation (#941)', async () => {
    const src = searchableSource();
    const histoQueries: string[] = [];
    src.queryRows = async (sql: string) => {
      histoQueries.push(sql);
      return [{ name: 'x', c: 2, non_null: 2, unique_count: 0 }];
    };
    const backend = new DuckBackend(src, 'SELECT * FROM t');
    await backend.initialState();
    histoQueries.length = 0;

    backend.setSearch('Al');
    const msg = await backend.initialState();

    expect(msg.df_meta.filtered_rows).toBe(2);
    expect(histoQueries.length).toBeGreaterThan(0);
    expect(histoQueries.every((q) => q.includes('contains('))).toBe(true);
  });

  it('echoes the active search term in buckaroo_state so the StatusBar stays in sync', async () => {
    // Without the echo, the returned buckaroo_state has empty quick_command_args,
    // so the search cell's controlled value snaps back to '' while its local input
    // still holds the term — StatusBar's debounce effect then resubmits forever.
    const backend = new DuckBackend(searchableSource(), 'SELECT * FROM t');
    await backend.initialState();
    backend.setSearch('Al');
    const msg = await backend.initialState();
    expect(msg.buckaroo_state.quick_command_args).toEqual({ search: ['Al'] });

    // clearing the search empties quick_command_args again
    backend.setSearch('');
    const cleared = await backend.initialState();
    expect(cleared.buckaroo_state.quick_command_args).toEqual({});
  });

  it('windows the filtered relation and returns the filtered length', async () => {
    const src = searchableSource();
    const backend = new DuckBackend(src, 'SELECT * FROM t');
    await backend.initialState();
    backend.setSearch('Al');
    await backend.initialState();

    const resp = await backend.handleInfiniteRequest({
      sourceName: 'main',
      start: 0,
      end: 10,
      origEnd: 10,
    });
    expect(resp.length).toBe(2);
    expect(src.lastCopyQuery).toContain('contains(');
  });

  it('a setSearch with no intervening initialState still windows the filtered set', async () => {
    const src = searchableSource();
    const backend = new DuckBackend(src, 'SELECT * FROM t');
    await backend.initialState(); // seeds the unfiltered length (5)

    // setSearch alone — the activeSql is derived on demand and the filtered
    // length recomputed here, so the window can't serve the stale full count.
    backend.setSearch('Al');
    const resp = await backend.handleInfiniteRequest({
      sourceName: 'main',
      start: 0,
      end: 10,
      origEnd: 10,
    });
    expect(resp.length).toBe(2);
    expect(src.lastCopyQuery).toContain('contains(');
  });

  it('clearing the search restores the full view', async () => {
    const backend = new DuckBackend(searchableSource(), 'SELECT * FROM t');
    await backend.initialState();
    backend.setSearch('Al');
    await backend.initialState();
    backend.setSearch('');
    const msg = await backend.initialState();
    expect(msg.df_meta.filtered_rows).toBe(5);
    expect(msg.df_meta.total_rows).toBe(5);
  });

  // Codex P2: an active search on a table with no text columns matches nothing
  // (pandas returns an empty frame), not every row.
  it('a search with no text columns yields zero filtered rows, total unchanged', async () => {
    const backend = new DuckBackend(numericOnlySource(), 'SELECT * FROM t');
    await backend.initialState(); // total = 5
    backend.setSearch('Al');
    const msg = await backend.initialState();
    expect(msg.df_meta.total_rows).toBe(5);
    expect(msg.df_meta.filtered_rows).toBe(0);
  });

  // Codex P3: BOOLEAN renders with the string displayer but is not searched, so
  // highlight_phrase must land only on the columns the search predicate covers.
  it('highlights only searched columns, not BOOLEAN string-displayer columns', async () => {
    const backend = new DuckBackend(varcharAndBooleanSource(), 'SELECT * FROM t');
    await backend.initialState();
    backend.setSearch('Al');
    const msg = await backend.initialState();
    const cols = msg.df_display_args.main.df_viewer_config.column_config;
    const label = cols.find((c) => c.col_name === 'a')!; // VARCHAR — searched
    const flag = cols.find((c) => c.col_name === 'b')!; // BOOLEAN — string displayer, not searched
    expect(label.displayer_args).toMatchObject({ highlight_phrase: ['Al'] });
    expect(flag.displayer_args.displayer).toBe('string');
    expect(flag.displayer_args).not.toHaveProperty('highlight_phrase');
  });
});

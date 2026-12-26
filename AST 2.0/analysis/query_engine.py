"""
query_engine.py — Query routing, prompt construction, and LLM calls.

Architecture:
  1. Shortcut layer  — handles simple queries with direct pandas (no LLM).
  2. Prompt builder  — constructs a hardened, context-aware prompt.
  3. LLM call        — routed through llm_provider (Groq API).
  4. Code cleanup    — strips imports, print(), plt.show(), adds plt.gcf().
"""

import re
import pandas as pd

from llm.llm_provider import llm_chat_call, llm_with_fallback  # noqa: F401  (re-exported: analysis code and the eval gate patch it here)


# ─────────────────────────────────────────────────────────────────────────────
# 1. SHORTCUT LAYER
# ─────────────────────────────────────────────────────────────────────────────

# AI-GENERATED-ANSWER QUALITY — found by the held-out eval: "what is the
# total amount of OVERDUE invoices?" and "total invoiced amount IN MARCH
# 2026" matched the "total" shortcut and returned the GRAND total, labelled
# as a rule-based answer. A shortcut is only safe for a question about the
# whole column; anything that restricts the rows (a value from the data, a
# date, a comparison) must go to the full pipeline.
_FILTER_WORDS = re.compile(
    r"\b(where|with|without|only|excluding|exclude|except|including|whose|"
    r"above|below|over|under|greater|less|more than|fewer than|at least|at most|"
    r"between|during|since|before|after|from|until|within|"
    r"jan(uary)?|feb(ruary)?|mar(ch)?|apr(il)?|may|june?|july?|aug(ust)?|"
    r"sep(t(ember)?)?|oct(ober)?|nov(ember)?|dec(ember)?|"
    r"q[1-4]|quarter|month|week|year|today|yesterday|ytd|"
    r"(19|20)\d\d)\b"
)


def _has_filter_intent(q: str, df: pd.DataFrame) -> bool:
    """True when the question restricts which rows count: filter words,
    dates, or any value that actually occurs in a text column ("overdue",
    "south", "enterprise")."""
    if _FILTER_WORDS.search(q):
        return True
    col_words = {str(c).lower() for c in df.columns}
    q_words = set(re.findall(r"[a-z0-9][a-z0-9\-]*", q))
    for col in df.columns:
        series = df[col]
        if not (pd.api.types.is_object_dtype(series) or pd.api.types.is_string_dtype(series)):
            continue
        values = series.dropna().astype(str)
        if values.nunique() > 50:
            # Free text and IDs: matching their words would be noise. A whole one is not: "total revenue for C00005".
            words = re.findall(r"[^\s?!,;\"“”]+", q)
            parts = {" ".join(words[i:i + n]).strip(".:'’()") for n in range(1, 5) for i in range(len(words) - n + 1)}
            parts = {p for p in parts if len(p) >= 3 and p not in col_words}
            if parts & set(values.str.strip().str.lower().unique()):
                return True
            continue
        for v in values.unique():
            v_low = v.strip().lower()
            # Whole-word match, down to 2 characters: country/state codes
            # ("UK", "CA", "NY") are exactly the short values that matter —
            # "total sales for UK" used to return the grand total because
            # values under 3 characters were ignored (found in review).
            # A false positive only means the question goes to the full
            # pipeline instead of a shortcut, so erring this way is safe.
            if len(v_low) >= 2 and v_low not in col_words and (
                v_low in q_words or (" " in v_low and v_low in q)
            ):
                return True
    return False


def describe_schema(df: pd.DataFrame, max_values: int = 15) -> str:
    """The text of schema_lines(), as it is sent."""
    return "\n".join(line for _, line, _ in schema_lines(df, max_values))


def schema_lines(df: pd.DataFrame, max_values: int = 15) -> list[tuple[str, str, str]]:
    """Column list for the code-generation prompt, with enough about the
    VALUES that generated filters match the data: the exact spellings in
    low-cardinality text columns and the range of date columns.

    Found by the held-out eval: with column names only, the model had to
    guess whether a status was 'Pending' or 'pending'; a wrong guess made
    filters match nothing ("0 pending invoices in South") and a median over
    an empty filter came back as None.

    Personal-looking columns (names, emails, phones...) get no values, value
    text is PII-redacted, and the caller fences the block as untrusted data.
    At the level Strict no value and no date is listed (security/sending.py).

    Each is (column, its line, what the line holds: "listed", "dates", "withheld" or "").
    """
    from security import sending
    from security.pii_redaction import redact_pii, withheld_columns

    personal = set(withheld_columns(df.columns))
    values = sending.values_allowed()
    lines = []
    add = lambda line, holds="": lines.append((col, line, holds))
    for col in df.columns:
        s = df[col]
        if pd.api.types.is_datetime64_any_dtype(s):
            valid = s.dropna()
            if col in personal or not values:
                add(f"- {col} (datetime" + (", personal — values withheld)" if col in personal else ")"), "withheld" if col in personal else "")
                continue
            rng = f"dates from {valid.min():%Y-%m-%d} to {valid.max():%Y-%m-%d}" if len(valid) else "dates"
            add(f"- {col} (datetime): {rng}", "dates" if len(valid) else "")
        elif pd.api.types.is_bool_dtype(s):
            add(f"- {col} (true/false)")
        elif pd.api.types.is_numeric_dtype(s):
            # Say when a number column goes negative: questions like "excluding
            # refunds" or "net of returns" refer to those rows without naming them.
            try:
                neg, total = int((s < 0).sum()), int(s.notna().sum())
            except Exception:
                neg, total = 0, 0
            add(f"- {col} (number): {neg} of {total} values are negative" if neg else f"- {col} (number)", "withheld" if col in personal else "")
        else:
            vals = s.dropna().astype(str)
            if col in personal:
                add(f"- {col} (text, personal — values withheld)", "withheld")
            elif values and 0 < vals.nunique() <= max_values:
                shown = ", ".join(repr(v) for v in sorted(vals.unique()))
                add(f"- {col} (text): exactly one of {redact_pii(shown)[0]}", "listed")
            else:
                add(f"- {col} (text, {vals.nunique()} distinct values)")
    return lines


def _name_pattern(column) -> str:
    """The whole name in a question, also with spaces for its underscores and with an s behind it."""
    words = [re.escape(w) for w in re.split(r"[\s_]+", str(column).strip().lower()) if w]
    return r"(?<!\w)" + r"[\s_]+".join(words) + r"s?(?!\w)" if words else r"(?!)"


def _named_columns(q: str, columns: list) -> list:
    """The columns that a question names. Of unit_price and price, “unit price” names only the first."""
    found = [(m.start(), m.end(), c) for c in columns for m in re.finditer(_name_pattern(c), q)]
    inside = lambda x: any(y[0] <= x[0] and x[1] <= y[1] and y[1] - y[0] > x[1] - x[0] for y in found)
    return list(dict.fromkeys(c for *place, c in found if not inside((*place, c))))


def detect_shortcut(query: str, df: pd.DataFrame) -> str | None:
    q    = query.lower().strip()
    cols = df.columns.tolist()

    # Chart requests must always reach the LLM — none of the shortcuts
    # below produce a chart, so a keyword match here (e.g. "total" inside
    # "plot total sales as a bar chart") would otherwise silently return
    # a scalar/table instead of the chart the user actually asked for.
    CHART_KEYWORDS = (
        "plot", "chart", "graph", "visuali", "scatter", "histogram",
        "heatmap", "pie ",
    )
    if any(kw in q for kw in CHART_KEYWORDS):
        return None

    # The columns whose whole name stands in the question. "total revenue" used to find a column other_costs, because "the" is in it.
    named = _named_columns(q, cols)

    def _find_col() -> str | None:
        return named[0] if len(named) == 1 else None

    def has(*phrases) -> bool:
        return any(re.search(rf"\b{p}\b", q) for p in phrases)

    # Words such as "head" or "missing" ask for a look at the whole table only when they are no part of a name of a column.
    without_names = q
    for c in sorted(named, key=lambda c: -len(str(c))):
        without_names = re.sub(_name_pattern(c), " ", without_names)
    without_names = re.sub(r"\b(?:in|by|for|per|of) (?:each|every|the|all)? ?columns?\b", " ", without_names)

    def about_the_table(*phrases) -> bool:
        return any(re.search(rf"\b{p}\b", without_names) for p in phrases) \
            and not _GROUP_INTENT.search(without_names) and not _has_filter_intent(q, df)

    # AI-GENERATED-ANSWER QUALITY — found by the evaluation harness: "list
    # the regions ranked by total revenue" matched the plain "total" shortcut
    # and silently returned ONE number (the grand total) instead of a ranked
    # table, and "which region has the highest total revenue" is the same
    # trap. A shortcut answers a whole-column aggregate; any question that
    # groups, ranks, compares, or mentions a second column is not one.
    _GROUP_INTENT = re.compile(
        r"\b(by|per|each|every|rank(?:ed|ing)?|top|bottom|which|who|whose|list|"
        r"compare|comparison|breakdown|group(?:ed)?|across|among|versus|vs)\b")

    def _is_whole_column_aggregate() -> bool:
        if _GROUP_INTENT.search(q) or _has_filter_intent(q, df):
            return False
        return len(named) <= 1

    if any(p in q for p in ["how many rows", "count rows", "number of rows", "row count"]) \
            and not _has_filter_intent(q, df):
        return "result = len(df)"
    if any(p in q for p in ["how many columns", "count columns", "number of columns", "column count"]):
        return "result = len(df.columns)"
    if any(p in q for p in ["show columns", "list columns", "column names", "what columns", "show all columns"]):
        return "result = pd.DataFrame({'column': df.columns.tolist(), 'dtype': [str(d) for d in df.dtypes.values]})"
    if about_the_table("nulls?", "missing", "nan", "empty values"):
        return "result = df.isnull().sum().rename('null_count').to_frame()"
    if about_the_table("describe", "summary stats", "statistical summary", "statistics"):
        return "result = df.describe(include='all')"
    if about_the_table("first 5", "first five", "show first", "head"):
        n = 10 if has("10", "ten") else 5
        return f"result = df.head({n})"
    if about_the_table("last 5", "last five", "show last", "tail"):
        n = 10 if has("10", "ten") else 5
        return f"result = df.tail({n})"
    if about_the_table("duplicates?"):
        return "result = df.duplicated().sum()"
    if about_the_table("shape", "dimensions", "size of (?:the |this )?(?:data|dataset|table|file)"):
        return "result = pd.DataFrame({'rows': [len(df)], 'columns': [len(df.columns)]})"
    if any(p in q for p in ["data types", "dtypes", "column types"]):
        return "result = df.dtypes.rename('dtype').to_frame()"
    if has("mean of", "average of", "avg of") and _is_whole_column_aggregate():
        col = _find_col()
        if col and pd.api.types.is_numeric_dtype(df[col]):
            return f"result = df['{col}'].mean()"
    if (has("sum of") or (has("total") and not has("total rows"))) and _is_whole_column_aggregate():
        col = _find_col()
        if col and pd.api.types.is_numeric_dtype(df[col]):
            return f"result = df['{col}'].sum()"
    if has("maximum", "max of", "highest") and _is_whole_column_aggregate():
        col = _find_col()
        if col and pd.api.types.is_numeric_dtype(df[col]):
            return f"result = df['{col}'].max()"
    if has("minimum", "min of", "lowest") and _is_whole_column_aggregate():
        col = _find_col()
        if col and pd.api.types.is_numeric_dtype(df[col]):
            return f"result = df['{col}'].min()"
    if has("unique values", "distinct values", "value counts") and not _has_filter_intent(q, df):
        col = _find_col()
        if col:
            return f"result = df['{col}'].value_counts().to_frame('count')"
    if has("sort by", "order by", "sorted by") and not _has_filter_intent(q, df):
        col = _find_col()
        ascending = has("ascending", "asc")
        if col:
            return f"result = df.sort_values('{col}', ascending={ascending}).head(20)"
    if about_the_table("correlations?", "corr matrix") and not named:
        return "result = df.select_dtypes(include='number').corr().round(3)"

    return None


# ─────────────────────────────────────────────────────────────────────────────
# 2. PROMPT BUILDER
# ─────────────────────────────────────────────────────────────────────────────

NEUTRAL_COLOUR = "#7C8BA1"
HIGHLIGHT_COLOUR = "#0D9488"

# For Auto-Analyze, which chooses and draws its own charts. The question prompt below does not carry these rules: adding
# them made one of the eval gate's chart questions fail. analysis/chart_colours.py enforces the colours for both.
CHART_COLOUR_RULES = f"""- COLOUR — colour must mean something. By default draw every bar, line and
  point in ONE neutral colour: pass color_discrete_sequence=['{NEUTRAL_COLOUR}'].
  NEVER give bars different colours for decoration, and never set color= to
  the same column as x= or y=.
- Highlight ONLY when the finding is about particular bars or points. Then
  give just those '{HIGHLIGHT_COLOUR}', leave the rest neutral, and say why in the
  chart title (e.g. "Revenue by region (highlighted: below target)") or in a
  legend entry that names the reason.
- Use color= only to split the chart by a DIFFERENT column, and keep the
  legend so every colour is named. A pie chart may use one colour per slice.
"""


def build_analysis_prompt(schema_text: str, user_query: str, history_text: str = "") -> str:
    return f"""You are an expert Python data analyst.

Dataset information:
DataFrame name: df
Exact column names (use ONLY these, do not guess or invent):
{schema_text}
{history_text}
User request:
{user_query}

Available libraries (already imported, do NOT import anything):
- pandas as pd
- numpy as np
- plotly.express as px
- plotly.graph_objects as go
- matplotlib.pyplot as plt (fallback only)

Rules:
- Generate ONLY valid Python code. No explanations, no markdown, no imports.
- CRITICAL: ONLY use column names from the exact list above.
- CRITICAL: When filtering on a text column, use the value spellings listed
  above EXACTLY (case included). If the question's wording differs from the
  listed values ("refunds", "paid ones"), map it to the listed value or to a
  numeric condition (e.g. refunds = negative amounts) rather than inventing
  a new value.
- CRITICAL: Before using a column verify it exists: if 'col_name' not in df.columns: raise ValueError('Column not found')
- DO NOT use print() anywhere — it is not available in the sandbox.
- IF calculating a number or table, assign it to a variable named 'result'.
- IF drawing ANY chart or visualisation:
    * PREFER plotly.express (px) or plotly.graph_objects (go) for interactive charts.
    * For bar charts use: result = px.bar(df, x='col', y='col')
    * For line charts use: result = px.line(df, x='col', y='col')
    * For scatter plots use: result = px.scatter(df, x='col', y='col')
    * For pie charts use: result = px.pie(df, names='col', values='col')
    * For histograms use: result = px.histogram(df, x='col')
    * For heatmaps use: result = px.imshow(df.select_dtypes(include='number').corr())
    * Assign the figure directly to result — do NOT call .show()
    * If using matplotlib, the LAST line MUST be: result = plt.gcf()
    * CRITICAL — groupby()/value_counts()/size() put the grouping key in
      the INDEX, not in a column, unless you call .reset_index() on the
      result. Passing that grouping key's name as x= or y= to a px.*
      function BEFORE reset_index() fails with "Value of 'x' is not the
      name of a column in 'data_frame'". ALWAYS call .reset_index()
      (and, for value_counts()/size(), rename the count column, e.g.
      .reset_index(name='count')) before charting a grouped/aggregated
      result by name.
    * CRITICAL — NEVER rename columns by assigning to .columns (e.g.
      `result.columns = ['a', 'b']`) or by assigning to .index.name/
      .name directly. The sandbox blocks ALL attribute assignment on a
      DataFrame/Series with "assigning attributes on df is not permitted
      in the sandbox" — this applies to every DataFrame/Series variable,
      not just one literally named df. ALWAYS use the .rename() METHOD
      instead, e.g. `result = result.rename(columns={{'old': 'new'}})` —
      it does the same job without ever assigning an attribute.
"""


def build_large_csv_sql_prompt(schema_text: str, user_query: str, alias: str = "data") -> str:
    """SQL counterpart to build_analysis_prompt(), used only for files big
    enough to route through analysis_service.py's DuckDB-native path
    (see file_reader.should_use_large_csv_path). Deliberately mirrors
    multi_table_service.build_multi_table_prompt's shape — same
    REASONING + one ```python block containing con.sql(...).df() —
    since that's the one prompt style build_multi_table_prompt's
    _parse_sql_response()-equivalent already knows how to parse, so
    this path reuses it rather than inventing a second format."""
    return f"""You are an expert data analyst answering a question about a
large dataset, using SQL (DuckDB syntax, which is close to standard SQL).
The file is too large to load into pandas directly, so it's queried
through DuckDB instead — this changes HOW you write the query, not what
you can compute; DuckDB SQL can express anything the equivalent pandas
code could.

TABLE '{alias}':
{schema_text}

User's question: {user_query}

Write ONE SQL query answering this question. Respond in exactly this
format — a one-sentence reasoning line, then ONE python code block:

REASONING: <one sentence on your query approach>

```python
result = con.sql(\"\"\"
<your SQL query here, referencing the table as {alias}>
\"\"\").df()
```

Rules:
- Only reference columns listed above — never invent one.
- The only operation available is con.sql(...).df() — nothing else.
- For a large result, use LIMIT — DuckDB pushes it down efficiently
  instead of computing the full result first.
"""



def build_chart_code_prompt(schema_text: str, chart_spec: str) -> str:
    """Used by auto_analyze_service.py — turns one chart plan SPEC line
    (natural language) into executable plotting code, reusing the same
    rules/guardrails as build_analysis_prompt's chart branch."""
    return f"""You are an expert Python data analyst generating ONE chart.

Dataset information:
DataFrame name: df
Exact column names (use ONLY these, do not guess or invent):
{schema_text}

Chart to build:
{chart_spec}

Available libraries (already imported, do NOT import anything):
- pandas as pd
- numpy as np
- plotly.express as px
- plotly.graph_objects as go

Rules:
- Generate ONLY valid Python code. No explanations, no markdown, no imports.
- CRITICAL: ONLY use column names from the exact list above.
- CRITICAL: Before using a column verify it exists: if 'col_name' not in df.columns: raise ValueError('Column not found')
- DO NOT use print() anywhere — it is not available in the sandbox.
- Use plotly.express (px) or plotly.graph_objects (go). Assign the final
  figure directly to a variable named 'result'. Do NOT call .show().
- CRITICAL — groupby()/value_counts()/size() put the grouping key in the
  INDEX, not in a column, unless you call .reset_index() on the result.
  Passing that grouping key's name as x= or y= to px.bar/px.line/etc.
  BEFORE reset_index() fails with "Value of 'x' is not the name of a
  column in 'data_frame'". ALWAYS call .reset_index() (and, for
  value_counts()/size(), rename the count column, e.g.
  .reset_index(name='count')) before passing the result to a plotly.express
  function that references the grouping key or count by name.
- CRITICAL — NEVER rename columns by assigning to .columns (e.g.
  `result.columns = ['a', 'b']`) or by assigning to .index.name/.name
  directly. The sandbox blocks ALL attribute assignment on a
  DataFrame/Series with "assigning attributes on df is not permitted in
  the sandbox" — this applies to every DataFrame/Series variable, not
  just one literally named df. ALWAYS use the .rename() METHOD instead,
  e.g. `result = result.rename(columns={{'old': 'new'}})` — it does the
  same job without ever assigning an attribute.
{CHART_COLOUR_RULES}"""


def build_retry_prompt(code: str, error: str) -> str:
    return f"""The following Python code failed with error: {error}

Failing code:
{code}

Fix ONLY the error. Do not rewrite everything. Keep the same logic.
DO NOT use print() — it is not available.
Output ONLY the corrected Python code block. No explanations.
"""


# ─────────────────────────────────────────────────────────────────────────────
# 3. LLM CALLS — backed by llm_provider (Groq API)
# ─────────────────────────────────────────────────────────────────────────────

def insight_llm(prompt_text: str, temperature: float = 0.3) -> str:
    return llm_chat_call(prompt_text, temperature)


# ─────────────────────────────────────────────────────────────────────────────
# 4. CODE POST-PROCESSING
# ─────────────────────────────────────────────────────────────────────────────

def extract_and_clean_code(raw_output: str) -> str:
    """
    Extract code block from LLM output and sanitize:
    - Strips import statements
    - Strips print() calls (blocked by sandbox — primary cause of failures)
    - Strips plt.show() / fig.show()
    - Auto-appends result = plt.gcf() for matplotlib if missing
    """
    match = re.search(r"\x60\x60\x60(?:python)?\s*(.*?)\x60\x60\x60", raw_output, re.DOTALL)
    code  = match.group(1).strip() if match else raw_output.strip()

    # Strip line by line — imports AND print() calls
    cleaned_lines = []
    for line in code.splitlines():
        stripped = line.strip()
        if stripped.startswith("import ") or stripped.startswith("from "):
            continue
        # Strip standalone print(...) calls — these crash in the sandbox
        # Matches: print(...), print_(...)  at start of line (with any indent)
        if re.match(r'^\s*print(_)?\s*\(', line):
            continue
        cleaned_lines.append(line)
    code = "\n".join(cleaned_lines)

    # Strip show() calls
    code = code.replace("plt.show()", "")
    code = re.sub(r'\b\w*\.show\(\)', '', code)  # fig.show(), result.show() etc.

    # Auto-append plt.gcf() for matplotlib only (not Plotly)
    uses_plotly = "px." in code or "go." in code or "plotly" in code.lower()
    uses_mpl    = "plt." in code
    has_result  = "result = plt.gcf()" in code or "result=plt.gcf()" in code

    if uses_mpl and not uses_plotly and not has_result:
        code += "\nresult = plt.gcf()"

    return code.strip()

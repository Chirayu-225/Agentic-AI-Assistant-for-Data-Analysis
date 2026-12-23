"""
fake_ai.py - a stand-in for the AI providers, for the tests of Auto-Analyze and the Data Quality Agent. It sits at the place where a
provider is called, so what it is given is exactly what would leave this computer. No network, no quota.

    install()                in this process
    declared(text)           a text for the provider that says it holds a question and column names, for tests that call it directly
    calls()                  every call of every process so far: [{"pid", "who", "prompt"}]

The environment, so that a worker process does the same:
    AST_TEST_AI_LOG          the file with one line for each call. It is written before the answer is given
    AST_TEST_AI_HOLD         "word" or "word@2": the first (second) call of this process whose prompt has the word waits until the file
                             AST_TEST_GO exists
"""
import json
import os
import re
import threading
import time

DEFECT = "COLUMN: region\nTYPE: inconsistent_categories\nEVIDENCE: 'Nrth' and 'North'\nACTION: write them the same way\n"
JOIN = 'REASONING: r.\n\n```python\nresult = con.sql("""SELECT o.order_id, o.amount, c.country FROM orders o JOIN people c ON o.customer_id = c.customer_id""").df()\n```'
_lock = threading.Lock()
_seen = {"n": 0}


def declared(text: str):
    from llm import gate
    return gate.says(text, gate.QUESTION, gate.COLUMNS)


def reply(prompt: str) -> str:
    if "Defects to fix" in prompt:
        return ("REASONING:\n- region: one spelling\n```python\ncleaned_df = df.copy()\n"
                "cleaned_df['region'] = cleaned_df['region'].replace({'Nrth': 'North'})\ncleaned_df['is_large'] = cleaned_df['amount'] > 100\n```")
    if "senior data quality analyst auditing" in prompt:
        return DEFECT
    if "planning an analysis" in prompt:
        return json.dumps([{"question": "Which region sells most?", "metric": "amount", "code": "result = df.groupby('region')['amount'].sum().reset_index()"}])
    if "writing for a finance" in prompt:
        sold = re.search(r"South\D+([\d,.]*\d)", prompt)           # a finding is shown only when its number was computed
        return json.dumps([{"id": 1, "finding": f"South sold {sold[1] if sold else 0} in total.", "action": "Look at South first."}])
    if "Propose exactly 3 visualisations" in prompt:
        return "TITLE: Amount by region\nSUPPORTS: 1\nSPEC: bar chart of summed amount by region"
    if "generating ONE chart" in prompt:
        return "g = df.groupby('region')['amount'].sum().reset_index()\nresult = px.bar(g, x='region', y='amount')"
    if "expert document analyst" in prompt or "Read the following passages" in prompt:
        return "- It says so [Passage 1]."
    if "con.sql" in prompt:
        return JOIN
    return "[]"


def _answer(prompt, *a, **k):
    from storage import owner
    word, _, which = os.environ.get("AST_TEST_AI_HOLD", "").partition("@")
    with _lock:
        with open(os.environ["AST_TEST_AI_LOG"], "a", encoding="utf-8") as f:
            f.write(json.dumps({"pid": os.getpid(), "who": str(owner.current() or ""), "prompt": prompt}) + "\n")
        hold = bool(word) and word in prompt
        if hold:
            _seen["n"] += 1
            hold = _seen["n"] == int(which or 1)
    print(f"ASKED {len(prompt)}", flush=True) if word else None
    while hold and not os.path.exists(os.environ["AST_TEST_GO"]):
        time.sleep(0.02)
    return reply(prompt)


def install() -> None:
    from llm import llm_provider
    llm_provider._call_groq = llm_provider._call_fallback = _answer
    llm_provider.fallback_configured = lambda: False
    for name in [n for n in os.environ if n.startswith(("GEMINI_", "FALLBACK_", "GROQ_"))]:
        os.environ.pop(name)


def calls() -> list[dict]:
    path = os.environ["AST_TEST_AI_LOG"]
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def leaks(markers) -> list[str]:
    text = " ".join(c["prompt"] for c in calls()).lower()
    return sorted(m for m in markers if m.lower() in text or m.lower() in re.sub(r"(?<=\d)[ -]+(?=\d)", "", text))

"""
test_gate.py - the one gate in front of the AI providers (llm/gate.py), with stand-ins for both providers.

  * a text that does not say what it contains is refused before anything is counted or sent, also when a declared text was added to
  * each level lets through what it should, the backup provider is asked only when it may be, a policy that cannot be read sends nothing
  * the text is masked once more, and the note names the kinds and the provider, never the text
  * in the whole app no code calls a provider past the gate, and every call says what it sends

Run from the "AST 2.0" folder:   python -m tests.llm.test_gate
"""
import ast
import glob
import os

FAIL = []
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:500]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    from llm import gate, llm_provider as lp, resilience
    from security import pii_redaction
    sent, counted, notes, state = [], [], [], {"main": True, "policy": gate.Policy()}

    class Counter:
        take = staticmethod(lambda day, cap, before: counted.append(1) or (lambda: counted.append(-1)))
        take_model = staticmethod(lambda day, model, cap, before: True)
        give_back_model = staticmethod(lambda day, model: None)
        models = staticmethod(lambda day: {})
        note_backup = staticmethod(lambda day, answered: None)
        read = staticmethod(lambda day: {})

    def provider(name):
        def call(prompt, *a, **k):
            sent.append((name, prompt))
            if name == "main" and not state["main"]:
                raise RuntimeError("down")
            return f"from {name}"
        return call

    def policy():
        if isinstance(state["policy"], Exception):
            raise state["policy"]
        return state["policy"]
    lp.set_counter(Counter)
    lp._call_groq, lp._call_fallback, lp.fallback_configured = provider("main"), provider("backup"), lambda: True
    gate.use(policy, lambda t: pii_redaction.redact_pii(t)[0], lambda **about: notes.append(about))

    def ask(prompt, how=lp.llm_chat_call, **k):
        for b in ("primary", "fallback"):
            resilience.breaker(b).record_success()
        sent.clear(), counted.clear(), notes.clear()
        try:
            return how(prompt, **k)
        except resilience.UserFacingError as e:
            return e
    every = {"chat": lp.llm_chat_call, "code": lp.llm_code_call, "with fallback": lp.llm_with_fallback, "uncached": lp.llm_uncached_code_call}

    print("== a text that says nothing ==")
    ok = gate.says("the question", gate.QUESTION)
    for name, how in every.items():
        out = ask("plain", how)
        check(f"{name}: refused, nothing sent and nothing counted", isinstance(out, gate.NotSent) and str(out) == gate.UNDECLARED and not sent and not counted and not notes, (out, sent))
        check(f"{name}: a declared one goes", ask(ok, how) == "from main" and counted == [1])
    for name, changed in {"added to": ok + " and more", "put into another": f"see: {ok}", "changed": ok.replace("the", "a"), "stripped": gate.says(" x ", gate.QUESTION).strip()}.items():
        check(f"a declared text that was {name} has to be declared anew", isinstance(ask(changed), gate.NotSent) and not sent)
    for kinds in ((), ("everything",), ("question", "other")):
        try:
            gate.says("x", *kinds)
            out = "taken"
        except ValueError:
            out = "refused"
        check(f"kinds that do not exist: {kinds}", out == "refused")
    forged = gate.Declared("x")
    check("a text that only looks declared", isinstance(ask(forged), gate.NotSent) and not sent)

    print("\n== the levels ==")
    may = {gate.STANDARD: set(gate.KINDS), gate.STRICT: {gate.QUESTION, gate.COLUMNS, gate.METRICS}, gate.NO_AI: set()}
    for level, kinds in may.items():
        state["policy"] = gate.Policy(level)
        got = {k for k in gate.KINDS if ask(gate.says("x", k)) == "from main"}
        check(f"{level}: exactly {sorted(kinds) or 'nothing'}", got == kinds, got)
    state["policy"] = gate.Policy(gate.STRICT)
    out = ask(gate.says("x", gate.QUESTION, gate.VALUES))
    check("one kind too many is enough to refuse, in words that say why", "Strict" in str(out) and not sent and not counted, out)
    for name, broken in {"an error": RuntimeError("database"), "a level nobody knows": gate.Policy("loose")}.items():
        state["policy"] = broken
        out = ask(ok)
        check(f"the policy cannot be read ({name}): nothing is sent", str(out) == gate.UNREADABLE and not sent and not counted, out)

    print("\n== the kept replies ==")
    state["policy"] = gate.Policy()
    ask(ok, lp.llm_code_call, session_id="s")
    check("(the second time the reply is kept)", ask(ok, lp.llm_code_call, session_id="s") == "from main" and not sent)
    state["policy"] = gate.Policy(gate.NO_AI)
    check("not when the level has changed to No AI since", isinstance(ask(ok, lp.llm_code_call, session_id="s"), gate.NotSent) and not sent)

    print("\n== the backup provider ==")
    state["main"] = False
    for backup, there, right in ((True, True, ["main", "backup"]), (False, True, ["main"]), (True, False, ["main"])):
        state["policy"], lp.fallback_configured = gate.Policy(backup=backup), lambda: there
        out = ask(ok)
        check(f"allowed {backup}, set up {there}: asked {right}", [n for n, _ in sent] == right and [n["provider"] for n in notes] == right and (out == "from backup") == (len(right) == 2), (sent, notes))
    for _ in range(12):
        resilience.breaker("primary").record_failure(reason="busy")
    state["policy"], lp.fallback_configured = gate.Policy(backup=False), lambda: True
    sent.clear()
    try:
        lp.llm_chat_call(ok)
    except resilience.UserFacingError as e:
        out = str(e)
    check("a main provider that is skipped does not open the way to the backup either", not sent and "temporarily unavailable" in out, (sent, out))
    state["main"] = True

    print("\n== what is sent and noted ==")
    state["policy"] = gate.Policy()
    ask(gate.says("write to ana.marker@example.com or 4111 1111 1111 1111", gate.VALUES, gate.QUESTION))
    check("the text is masked once more", "marker" not in sent[0][1] and "4111" not in sent[0][1] and sent[0][1].startswith("write to [REDACTED_EMAIL]"), sent)
    check("the note has the kinds and the provider, and nothing else", notes == [{"kinds": ["question", "values"], "provider": "main"}], notes)

    print("\n== the code of the app ==")
    calls, bare, past = 0, [], []
    names = {"llm_with_fallback", "llm_chat_call", "llm_code_call", "llm_uncached_code_call", "insight_llm", "cached_llm_call"}
    for path in glob.glob(os.path.join(ROOT, "**", "*.py"), recursive=True):
        rel = os.path.relpath(path, ROOT).replace("\\", "/")
        if rel.split("/")[0] in ("tests", "astfs", "evaluation", "loadtest", "loadenv") or rel == "llm/llm_provider.py":
            continue
        with open(path, encoding="utf-8") as f:
            text = f.read()
        tree = ast.parse(text)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ""
            if name in ("_call_groq", "_call_fallback", "_call_primary", "_groq_request") or name == "Groq" or "chat/completions" in ast.unparse(node):
                past.append(f"{rel}:{node.lineno}")
            if name in names or (rel == "analysis/plan_service.py" and name == "llm"):
                calls += 1
                says = node.args and isinstance(node.args[0], ast.Call) and ast.unparse(node.args[0].func) == "gate.says" and len(node.args[0].args) > 1
                if not says and not (rel == "analysis/query_engine.py" and ast.unparse(node.args[0]) == "prompt_text"):
                    bare.append(f"{rel}:{node.lineno}")
    check(f"each of the {calls} places that ask a model says what it sends", calls >= 17 and not bare, bare)
    check("nobody calls a provider past the gate", not past, past)
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()

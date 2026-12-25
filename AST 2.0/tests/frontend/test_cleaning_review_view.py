"""
test_cleaning_review_view.py - the cards about cleaning, rendered from the web app's real TypeScript.

  * no choice is ticked in advance, and nothing can be sent before one is made
  * a card shows its sentence, its choices, and what each one does; equal questions share one card
  * a person who does not decide sees the same cards, locked, with the name of who does
  * at most 12 cards at first; automatic steps, notes, decisions and versions are folded away
  * text from the file is shown as text
  * a large file says how far its job is, and can be stopped

Run from the "AST 2.0" folder:   python -m tests.frontend.test_cleaning_review_view
"""
from tests.support import views

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {str(detail)[:600]}" if detail != "" and not cond else ""))
    if not cond:
        FAIL.append(label)


SCRIPT = r"""
const C = load("components/CleaningCards").default, { effectWords } = load("lib/cleaning");
const { Working } = load("components/CleaningReview");
const { notesWords, applyWords } = load("components/CleaningCards");
const choice = (key, more) => ({ key, words: "words of " + key, chosen: false, ...more });
const item = (n, more) => ({ question: "q" + n, rule: "placeholder_number", column: "c" + n, words: "`c" + n + "` holds <b>999999</b>", count: 2, seen: "s" + n, chosen: "",
  choices: [choice("blank", { cells: 2, blank: 2, sum: ["100", "40"], examples: [{ line: 8, before: "999999", after: "" }] }), choice("keep", {})], ...more });
const step = { question: "step:1", rule: "trim", column: "a", words: "Take away the spaces.", count: 3, blank: 0, unread: 0, on: true, fixed: false, seen: "t" };
const page = (more) => ({ success: true, you: true, right: "uploader", new: true, who: "Ben", stopped: "", waiting: [{ rule: "placeholder_number", count: 2, items: [item(1)] }], answered: [],
  steps: [{ rule: "trim", on: true, count: 3, items: [step] }], said: [], versions: [{ number: 1, words: "Uploaded", at: "2026-12-24T10:00:00", now: false }, { number: 2, words: "Cleaned", at: "2026-12-24T11:00:00", now: true }], ...more });
const show = (more) => out(h(C, { page: page(more), busy: false, onApply() {}, onBack() {} }));
const many = Array.from({ length: 15 }, (_, i) => ({ rule: "r" + i, count: 1, items: [item(i, { words: "card number " + i })] }));
process.stdout.write(JSON.stringify({
  one: show({}), locked: show({ you: false, right: "" }), owner: show({ right: "owner: 7 days" }), many: show({ waiting: many }),
  group: show({ waiting: [{ rule: "x", count: 4, items: [item(1), item(2)] }] }), none: show({ waiting: [] }), stopped: show({ stopped: "The two computations differ." }),
  old: show({ new: false, compared: { rows: [40, 38], columns: [{ column: "amount", words: "adds up to 5, before to 9" }], count: 2 } }),
  working: [{}, { status: "waiting", before: 2 }, { applies: true }, { worker: false }].map((more) => out(h(Working, { work: { job: "j", applies: false, status: "running", elapsed: 12.4, before: 0, worker: true, ...more }, onStop() {} }))),
  first: show({ new: false, compared: { rows: [50, 48], columns: [], count: 1, first: true } }),
  damaged: show({ new: false, compared: { rows: [48, 48], columns: [], count: 1, damaged: true } }),
  help: ["", "offer", "asking", "done", "failed"].map((state) => show({ help: { state, roles: state === "done" ? [{ column: "<i>town", role: "a place" }] : [] } })),
  lockedHelp: show({ you: false, right: "", help: { state: "offer", roles: [] } }),
  suggested: show({ waiting: [{ rule: "x", count: 2, items: [item(1, { suggested: "blank" })] }] }),
  answered: show({ answered: [item(9, { chosen: "blank" })] }),
  oneNote: show({ said: [{ rule: "r", words: "A note." }] }), plurals: [notesWords(1), notesWords(2), applyWords(true, 1), applyWords(true, 2), applyWords(true, 0), applyWords(false, 1), applyWords(false, 0)],
  effect: effectWords(item(1).choices[0]), rows: effectWords({ key: "k", words: "", chosen: false, rows: 1, sums: [{ column: "a", before: "9", after: "7" }] }),
}));
"""


def main():
    seen = views.render(SCRIPT)
    one, words = seen["one"], views.words(seen["one"])
    check("one is written as one", seen["plurals"] == ["1 note that needs no decision", "2 notes that need no decision", "Use the new cleaning with 1 choice", "Use the new cleaning with 2 choices",
          "Use the new cleaning", "Apply 1", "Apply"] and "1 note that needs no decision" in views.words(seen["oneNote"]), (seen["plurals"], views.words(seen["oneNote"])[:600]))
    check("nothing is ticked in advance", 'type="radio"' in one and "checked" not in one.split("automatic steps")[0], one)
    check("nothing can be sent before a choice", "disabled" in one[one.index('type="submit"') - 200:one.index('type="submit"') + 200], one[-900:])
    check("a choice says what it does", seen["effect"] == "2 cells change · 2 blank, with their text beside · the sum goes from 100 to 40" and seen["effect"] in words, seen["effect"])
    check("... also when rows go", seen["rows"] == "1 row set aside · the sum of a goes from 9 to 7", seen["rows"])
    check("text from the file stays text", "&lt;b&gt;999999" in one and "<b>" not in one)
    check("the steps and the versions are folded", one.count("<details>") == 2 and "open=" not in one and "1 automatic steps" in words and "Use version 1" in words and "Use version 2" not in words, words)
    locked = seen["locked"]
    check("who does not decide sees the cards, locked, and whom they wait for", "Ben added this data and decides" in views.words(locked) and "<fieldset disabled" in locked and 'type="submit"' not in locked, locked[:600])
    check("... and no button that works", all("disabled" in b.split(">")[0] for b in locked.split("<button")[1:]), locked)
    check("an owner is told that the right is recorded", "as an owner" in views.words(seen["owner"]) and "recorded" in views.words(seen["owner"]))
    damaged = views.words(seen["damaged"])
    check("a table that was altered: said plainly, with both ways out", "cannot be read" in damaged and "earlier version below" in damaged and "stays until" not in damaged and "Use version 1" in damaged, damaged[:600])
    none, offer, asking, done, failed = map(views.words, seen["help"])
    check("the AI is offered with what it gets and what it costs, and only then is there a button", "Ask the AI once" in offer and "never gets rows" in offer and "one of today" in offer and not [w for w in (none, asking, done, failed) if "Ask the AI once" in w], offer[:700])
    check("... not to somebody who does not decide", "Ask the AI" not in views.words(seen["lockedHelp"]))
    check("... afterwards it says that nobody checked it, or that there was no answer", "nobody checked it" in done and "town: a place" in done and "<i>" not in seen["help"][3] and "did not answer" in failed and "being asked" in asking)
    marked = seen["suggested"]
    check("a suggestion is a mark beside its choice, once, and nothing is ticked", views.words(marked).count("Suggested by AI, not checked") == 1 and "checked=" not in marked.split("automatic steps")[0], marked[:1500])
    check("at most 12 cards at first", views.words(seen["many"]).count("card number") == 12 and "Show 3 more" in views.words(seen["many"]))
    check("equal questions share a card and can be answered together", "2 times the same question" in views.words(seen["group"]) and "All: words of blank" in views.words(seen["group"]))
    check("nothing waits: said in words", "Nothing waits for a decision." in views.words(seen["none"]))
    check("a stopped cleaning is an alert", 'role="alert"' in seen["stopped"] and "The version before stays in use." in views.words(seen["stopped"]))
    old = views.words(seen["old"])
    check("a dataset from before says what changes and stays as it is until agreed", "The cleaning rules are new. 2 things change." in old and "38 rows, before 40" in old and "amount adds up to 5, before to 9" in old and "Use the new cleaning" in old, old)
    works = [views.words(w) for w in seen["working"]]
    check("a large file says how far it is", "is being looked at: 12 s so far" in works[0] and "waits for its turn, after 2 others" in works[1] and "being applied and checked" in works[2], works)
    check("... or that nothing works on it, and can be stopped", "looked at" not in works[3] and all("Stop" in w and "the table that is used now stays" in w for w in works), works[3])
    first = views.words(seen["first"])
    check("a file that was never cleaned says so before it is", "was used as it came until now, so figures can change" in first and "48 rows, before 50" in first, first)
    check("a decision from before shows its choice", 'checked=""' in seen["answered"].split("decided before")[1])
    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()

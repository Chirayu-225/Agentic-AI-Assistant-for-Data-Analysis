"""
test_accounts.py - which account a Google or GitHub sign-in ends in.

On a throwaway PostgreSQL, through the app's own role:
  * the same verified email on both providers is one account; an unverified, missing or noreply address never links
  * a known provider id wins over any email; two matching accounts are refused; nothing is ever merged
  * any verified GitHub address links, but a new account needs a verified main address
  * many first sign-ins at the same moment make one account
  * a refused sign-in leaves nothing behind
  * with ALLOWED_EMAILS only the people on that list can sign in, with "*" everybody, and without it nobody

Run from the "AST 2.0" folder:   python -m tests.auth.test_accounts
"""
import contextlib
import io
import os
import threading

from tests.support import postgres as pg

FAIL = []


def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(label)


def main():
    pg.skip_without_postgres()
    from auth import accounts
    from auth.accounts import Email, SignInRefused
    from storage import database

    def sign_in(provider, account_id, *emails, name="Asha"):
        """(outcome, user id) or (refusal code, message)."""
        try:
            with database.transaction() as c:
                r = accounts.sign_in(c, provider, account_id, name, [Email(*e) for e in emails])
            return r.outcome, r.user_id
        except SignInRefused as e:
            return e.code, str(e)

    def google(account_id, address, verified=True):
        return sign_in("google", account_id, (address, verified, True))

    def github(account_id, *emails):
        return sign_in("github", account_id, *emails)

    def totals():
        with database.transaction() as c:
            return c.execute("SELECT (SELECT count(*) FROM users), (SELECT count(*) FROM identities)").fetchone()

    print("== one verified email, one account ==")
    with pg.database() as db:
        os.environ["AST_DATABASE_URL"] = db.url("ast_app")
        how, asha = google("g1", "asha@example.com")
        check("a first sign-in makes an account", how == "created" and totals() == (1, 1), how)
        check("the same sign-in again finds it", google("g1", "asha@example.com") == ("known", asha) and totals() == (1, 1))
        check("GitHub with the same verified email is the same account", github("h1", ("asha@example.com", True, True)) == ("linked", asha))
        check("... with two sign-ins and one user", totals() == (1, 2), totals())

        how, ben = github("h2", ("ben@example.com", True, True))
        check("the other way round: GitHub first", how == "created")
        check("... then Google with different capitals and spaces", google("g2", " Ben@Example.COM ") == ("linked", ben))
        with database.transaction() as c:
            check("addresses are stored in lower case", c.execute("SELECT email FROM users WHERE id = %s", (ben,)).fetchone()[0] == "ben@example.com")
        check("dots and +tags are different addresses", google("g3", "a.sha@example.com")[0] == google("g4", "asha+x@example.com")[0] == "created")

        print("\n== never through an unverified address ==")
        before = totals()
        for label, result in {
            "an unverified email": github("h3", ("asha@example.com", False, True)),
            "no email at all": github("h3"),
            "only a noreply address": github("h3", ("1+asha@users.noreply.github.com", True, True)),
            "nothing that is an address": github("h3", ("asha", True, True), ("@example.com", True, False), ("a b@example.com", True, False)),
            "an unverified Google email": google("g9", "asha@example.com", verified=False),
        }.items():
            check(f"{label}: refused", result[0] == "no_verified_email", result)
        check("... and nothing was created or linked", totals() == before, (before, totals()))
        msg = github("h3")[1]
        check("the message is plain and says what to do", msg == "Your GitHub account has no verified email address. "
              "Verify one in GitHub's email settings, then sign in again.", msg)
        check("a value that only looks true does not count", sign_in("github", "h3", ("asha@example.com", 1, True))[0] == "no_verified_email")

        print("\n== any verified GitHub address ==")
        check("a second, verified address links too", github("h4", ("new@example.org", True, True), ("asha@example.com", True, False)) == ("linked", asha))
        check("... even when the main one is not verified", github("h5", ("main@example.org", False, True), ("ben@example.com", True, False)) == ("linked", ben))
        before = totals()
        r = github("h6", ("main6@example.org", False, True), ("other6@example.org", True, False))
        check("a new account needs a verified main address", r[0] == "main_email_not_verified" and "main email address" in r[1] and totals() == before, r)
        how, cleo = github("h7", ("cleo@example.org", True, True), ("cleo@work.example", True, False))
        check("the main address becomes the account's", how == "created")
        check("a later Google sign-in with the second address finds that account", google("g7", "cleo@work.example") == ("linked", cleo))

        print("\n== the provider id comes first ==")
        check("a changed email stays the same account", google("g1", "asha.new@example.com") == ("known", asha))
        check("... even when it is now someone else's address", google("g1", "ben@example.com") == ("known", asha))
        check("... or not verified any more, or missing", google("g1", "x@example.com", False) == ("known", asha) and sign_in("google", "g1") == ("known", asha))
        check("the same number at the other provider is another sign-in", github("g1", ("dora@example.com", True, True))[0] == "created")
        google("g1", "asha@example.com")

        print("\n== two accounts ==")
        before = totals()
        r = github("h8", ("asha@example.com", True, True), ("ben@example.com", True, False))
        check("addresses of two accounts: refused, not merged", r == ("two_accounts", "These email addresses belong to two different accounts here. "
              "Sign in the way you did before.") and totals() == before, r)

        print("\n== an account being deleted ==")
        with db.connect("ast_owner") as c:
            c.execute("UPDATE users SET erasing = true WHERE id = %s", (cleo,))
        check("no sign-in, known or new", github("h7", ("cleo@example.org", True, True))[0] == google("g8", "cleo@example.org")[0] == "being_deleted")

        print("\n== a list of the people who may sign in ==")
        before = totals()
        os.environ["ALLOWED_EMAILS"] = " Asha@Example.com , dina@example.com, not an address"
        check("somebody else is refused, and nothing is left behind", google("g20", "eve@example.com")[0] == github("h20", ("eve@example.com", True, True))[0] == "not_allowed" and totals() == before)
        check("... also somebody who had an account before", google("g2", "ben@example.com")[0] == "not_allowed")
        check("an address on the list counts only when it is verified", github("h21", ("dina@example.com", False, True), ("eve@example.com", True, False))[0] == "not_allowed"
              and google("g21", "dina@example.com", verified=False)[0] == "no_verified_email" and totals() == before)
        check("people on the list sign in as before, known and new", google("g1", "asha@example.com") == ("known", asha) and google("g22", "Dina@example.com")[0] == "created")
        os.environ["ALLOWED_EMAILS"] = "asha"
        check("a list without any address lets nobody in", google("g1", "asha@example.com")[0] == "not_allowed")
        os.environ["ALLOWED_EMAILS"] = ","
        check("only separators: nobody, known or new", google("g2", "ben@example.com")[0] == google("g23", "new@example.com")[0] == "not_allowed")

        print("\n== no list ==")
        before = totals()
        for label, value in (("not set", None), ("empty", ""), ("only spaces", "  ")):
            os.environ.pop("ALLOWED_EMAILS", None) if value is None else os.environ.update(ALLOWED_EMAILS=value)
            got = [google("g2", "ben@example.com"), google("g30", "new@example.com"), google("g31", "x@example.com", verified=False)]
            check(f"{label}: nobody can sign in, known or new, and nothing is left behind", [r[0] for r in got] == ["no_list"] * 3 and totals() == before, got)
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            got = google("g2", "ben@example.com")
        check("... the refusal says what is missing, without a setting's name on screen", "has to add the email addresses" in got[1] and "ALLOWED" not in got[1], got)
        check("... and the server log names the setting", "Set it in the backend's settings" in log.getvalue() and "ALLOWED_EMAILS" in log.getvalue(), log.getvalue())

        print("\n== everybody, chosen with * ==")
        os.environ["ALLOWED_EMAILS"] = "*"
        check("known and new people sign in", google("g2", "ben@example.com") == ("known", ben) and google("g32", "any@example.com")[0] == "created")
        check("an address that is not verified still does not count", google("g33", "other@example.com", verified=False)[0] == "no_verified_email")

        print("\n== the database itself ==")
        import psycopg
        def insert(address):
            try:
                with database.transaction() as c:
                    c.execute("INSERT INTO users (email) VALUES (%s)", (address,))
            except psycopg.Error as e:
                return type(e).__name__
        check("a second account with the same email is impossible", insert("asha@example.com") == "UniqueViolation", insert("asha@example.com"))
        check("so is one written in capitals", insert("ASHA@example.com") == "CheckViolation")
        database.close()

    print("\n== at the same moment ==")
    with pg.database() as db:
        os.environ["AST_DATABASE_URL"] = db.url("ast_app")
        for round_no in range(10):
            mail, start, got = f"r{round_no}@example.com", threading.Barrier(8), []

            def go(n):
                start.wait()
                # four browsers at each provider; GitHub reports the shared address only as a second one
                got.append(google(f"g{round_no}", mail) if n % 2 else
                           github(f"h{round_no}", (f"main{round_no}@example.org", True, True), (mail, True, False)))
            threads = [threading.Thread(target=go, args=(n,)) for n in range(8)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            if len(got) != 8 or len({u for _, u in got}) != 1 or sorted(h for h, _ in got).count("created") != 1:
                check(f"round {round_no}: eight first sign-ins end in one account", False, got)
                break
        check("10 rounds of 8 first sign-ins at once: one account and two sign-ins each time", totals() == (10, 20), totals())
        database.close()

    print("\n" + ("DONE - all passed" if not FAIL else f"DONE - {len(FAIL)} FAILURE(S): {FAIL}"))
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()

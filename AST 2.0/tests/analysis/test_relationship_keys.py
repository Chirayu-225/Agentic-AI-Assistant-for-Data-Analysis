"""
test_relationship_keys.py - which shared columns link two tables in the Join tab.

Name-based keys (customer_id, ref, uuid...) must share at least one value when both tables are
fully loaded; text columns whose VALUES behave like an identifier link even without a key-like
name; ordinary shared columns (region, amount) never link.
Run: python -m tests.analysis.test_relationship_keys
"""
import sys, uuid
import pandas as pd
from analysis.multi_table_service import describe_relationships, _relationships_text

FAIL = []
def check(label, cond, detail=""):
    print(f"[{'OK' if cond else 'FAIL'}] {label}" + (f" — {detail}" if detail and not cond else ""))
    if not cond: FAIL.append(label)

U = [str(uuid.UUID(int=i * 7919 + 13)) for i in range(40)]
pairs = lambda rel: {(l["a"], l["b"], tuple(l["on"]), l.get("basis")) for l in rel["links"]}

# 1. shared `ref` with matching values -> linked by name
cust = pd.DataFrame({"ref": U[:20], "region": ["N", "S"] * 10, "amount": range(20)})
orders = pd.DataFrame({"ref": U[:20] * 2, "region": ["N", "S"] * 20, "total": range(40)})
rel = describe_relationships({"customers": cust, "orders": orders})
check("ref is a key name and links", ("customers", "orders", ("ref",), "name") in pairs(rel), rel["links"])
check("ref link: one-to-many", rel["links"][0]["kind"] == "one-to-many", rel["links"][0])
check("region never used as a key", all("region" not in l["on"] for l in rel["links"]))

# 2. same name, independent values -> not a link, reported as nameOnly
orders2 = pd.DataFrame({"ref": U[20:40], "total": range(20)})
rel = describe_relationships({"customers": cust, "orders": orders2})
check("ref with no matching values is not a link", rel["links"] == [] and not rel["allConnected"], rel["links"])
check("...reported under nameOnly", rel["nameOnly"] == [{"a": "customers", "b": "orders", "column": "ref"}], rel["nameOnly"])
txt = _relationships_text(rel)
check("...and the model is told not to join on it", "no values match" in txt and "do NOT join on ref" in txt, txt)

# 3. text column with an ordinary name but identifier-like, overlapping values -> linked on values
emails = [f"user{i}@example.com" for i in range(30)]
people = pd.DataFrame({"email": emails, "city": ["Pune"] * 30})
tickets = pd.DataFrame({"email": emails[:25] + emails[:5], "issue": ["x"] * 30})
rel = describe_relationships({"people": people, "tickets": tickets})
check("identifier-like text values link (basis=values)", ("people", "tickets", ("email",), "values") in pairs(rel), rel["links"])
check("...text says matched on values", "matched on values" in _relationships_text(rel))

# 4. things that must NOT link on values
a = pd.DataFrame({"amount": range(30), "status": ["open", "closed", "paid"] * 10})
b = pd.DataFrame({"amount": range(30), "status": ["open", "closed", "paid"] * 10})
check("unique numeric column does not link", describe_relationships({"a": a, "b": b})["links"] == [])
few = describe_relationships({"a": pd.DataFrame({"email": emails[:3]}), "b": pd.DataFrame({"email": emails[:3]})})
check("too few rows to judge -> no value link", few["links"] == [])
low = describe_relationships({"a": pd.DataFrame({"email": emails[:10] + emails[:10] * 2}),
                              "b": pd.DataFrame({"email": emails[25:30] * 6})})
check("little overlap -> no value link", low["links"] == [], low["links"])

# 5. existing behaviour kept
c = pd.DataFrame({"customer_id": [1, 2, 3, 4], "name": list("abcd")})
o = pd.DataFrame({"order_id": [10, 11, 12], "customer_id": [1, 1, 9]})
rel = describe_relationships({"customers": c, "orders": o})
l = rel["links"][0]
check("customer_id still links, with orphans", l["on"] == ["customer_id"] and l["basis"] == "name"
      and l["orphansInA"] == 3 and l["orphansInB"] == 1, l)
rel = describe_relationships({"customers": cust, "orders": orders2}, partial=frozenset({"orders"}))
check("large (sampled) table: name link kept, values not judged",
      [x["on"] for x in rel["links"]] == [["ref"]] and rel["links"][0]["kind"].startswith("unknown"), rel["links"])
check("unlinked table lists ref as its ID column",
      describe_relationships({"customers": cust, "orders": orders2})["unlinked"][0]["idColumns"] == ["ref"])

print("\n" + ("ALL CHECKS PASSED" if not FAIL else f"{len(FAIL)} FAILED: {FAIL}"))
sys.exit(1 if FAIL else 0)

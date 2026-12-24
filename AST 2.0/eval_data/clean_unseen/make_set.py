"""Writes cases.json and forms.md. Standard library only, fixed seeds."""
import datetime as dt
import json
import random
from collections import Counter, OrderedDict

CASES = []
WHY = OrderedDict()
COUNT = Counter()

# ---------------------------------------------------------------- clean columns
NAMES = {
    "en": (["Olivia", "James", "Amelia", "George", "Priya", "Marcus", "Sophie", "Daniel", "Grace", "Kwame", "Hannah", "Victor", "Ruth", "Owen", "Leila", "Thomas"],
           ["Bennett", "Clarke", "Okafor", "Hughes", "Patel", "Mitchell", "Ward", "Fletcher", "Osborne", "Reid", "Sullivan", "Khan", "Turner", "Doyle", "Whitfield", "Yamada"]),
    "de": (["Anke", "Jürgen", "Sabine", "Florian", "Heike", "Matthias", "Birgit", "Lukas", "Petra", "Tobias", "Ursula", "Dennis"],
           ["Schneider", "Vogel", "Brandt", "Hoffmann", "Krüger", "Lorenz", "Winkler", "Beck", "Seidel", "Pohl", "Arnold", "Dietrich", "Engel", "Jansen"]),
    "fr": (["Camille", "Julien", "Élodie", "Antoine", "Nathalie", "Mathieu", "Chantal", "Bruno", "Sylvie", "Hugo", "Inès", "Pascal"],
           ["Lefèvre", "Moreau", "Girard", "Rousseau", "Fontaine", "Chevalier", "Bonnet", "Dupuis", "Perrin", "Marchand", "Gauthier", "Caron", "Renard"]),
    "es": (["Lucía", "Javier", "Carmen", "Alejandro", "Pilar", "Sergio", "Beatriz", "Raúl", "Isabel", "Diego", "Rocío", "Manuel"],
           ["Fernández", "Ortega", "Navarro", "Castillo", "Iglesias", "Vargas", "Molina", "Herrera", "Campos", "Prieto", "Reyes", "Soler", "Domínguez"]),
    "pl": (["Agnieszka", "Piotr", "Katarzyna", "Tomasz", "Magdalena", "Krzysztof", "Ewa", "Wojciech", "Joanna", "Marek"],
           ["Kowalski", "Wiśniewski", "Zieliński", "Mazur", "Krawczyk", "Dudek", "Pawlak", "Sikora", "Walczak", "Baran", "Szewczyk", "Ostrowski"]),
    "nl": (["Sanne", "Bram", "Femke", "Joost", "Lotte", "Ruben", "Marijke", "Thijs", "Wendy", "Pieter"],
           ["de Vries", "Bakker", "Visser", "Smit", "Mulder", "Bosman", "Hendriks", "Dekker", "van Leeuwen", "Kuipers", "Post", "Brouwer"]),
}


def names(rng, n, loc):
    first, last = NAMES[loc]
    return rng.sample([f"{a} {b}" for a in first for b in last], min(n, len(first) * len(last))) + \
        [f"{rng.choice(first)} {rng.choice(last)}" for _ in range(max(0, n - len(first) * len(last)))]


def pattern(rng, p):
    return "".join(rng.choice("ABCDEFGHJKLMPRSTUVW") if c == "@" else rng.choice("0123456789") if c == "#" else
                   rng.choice("123456789") if c == "%" else c for c in p)


def rdate(rng, a, b):
    a, b = dt.date.fromisoformat(a), dt.date.fromisoformat(b)
    return (a + dt.timedelta(days=rng.randint(0, (b - a).days))).isoformat()


def gen(rng, n, spec, ctx):
    """spec: kind:arg:arg -> n clean texts"""
    k, *a = spec.split(":")
    if k == "seq":
        return [f"{a[0]}{int(a[1]) + i}" for i in range(n)]
    if k == "date":                     # sorted, as in a log
        return sorted(rdate(rng, a[0], a[1]) for _ in range(n))
    if k == "rdate":                    # unsorted
        return [rdate(rng, a[0], a[1]) for _ in range(n)]
    if k == "amt":
        lo, hi = float(a[0]), float(a[1])
        return [f"{lo + (hi - lo) * rng.random() ** 2:.2f}" for _ in range(n)]
    if k == "dec":
        return [f"{rng.uniform(float(a[0]), float(a[1])):.1f}" for _ in range(n)]
    if k == "int":
        return [str(rng.randint(int(a[0]), int(a[1]))) for _ in range(n)]
    if k == "name":
        ctx["names"] = names(rng, n, a[0] if a else "en")
        return ctx["names"]
    if k == "email":
        import unicodedata
        out = []
        for nm in ctx.get("names") or names(rng, n, "en"):
            s = unicodedata.normalize("NFKD", nm.lower()).encode("ascii", "ignore").decode()
            f, l = s.split(" ", 1)
            out.append(rng.choice(["{0}.{1}", "{0}{1}", "{2}{1}"]).format(f, l.replace(" ", ""), f[0]) + "@" +
                       rng.choice(["gmail.com", "outlook.com", "northline.co.uk", "yahoo.com", "brightfield.com", "icloud.com"]))
        return out
    if k == "pat":
        return [pattern(rng, ":".join(a)) for _ in range(n)]
    if k == "pick":
        v = a[0].split(",")
        return [rng.choice(v) for _ in range(n)]
    raise ValueError(spec)


T = {
    "orders": "Order ID=seq:SO-:48210|Order date=date:2025-01-03:2025-06-28|Quantity=int:1:24|Amount=amt:12:940",
    "orders2": "order_id=seq::7003411|order_date=date:2024-09-01:2025-02-27|customer=name|total=amt:9:420",
    "invoices": "Invoice No=seq:INV-2024-:1180|Invoice date=date:2024-01-08:2024-12-19|Net amount=amt:60:7800",
    "ap": "Voucher=seq:AP:300512|Posting date=date:2025-02-01:2025-04-30|Amount EUR=amt:35:12500|Cost center=pick:4100,4200,4310,5150",
    "hr": "Employee ID=seq:E:10042|Employee=name|Hire date=rdate:2009-02-01:2024-11-15|Salary=int:28500:97000",
    "hr2": "PersNr=seq::200417|Full name=name|Weekly hours=pick:20,30,35,40|Start date=rdate:2012-01-09:2025-03-03",
    "crm": "Account ID=seq:ACC-:90215|Created on=date:2022-03-01:2025-05-20|Annual revenue=int:120000:9800000|Account owner=name",
    "leads": "lead_id=seq:L:55010|created_at=date:2025-03-01:2025-08-30|score=int:5:98",
    "survey": "Respondent=seq:R:2001|Interview date=date:2024-05-06:2024-06-21|Duration min=int:6:41|Household size=int:1:6",
    "patients": "Patient no=seq:P-:77120|Admission date=date:2024-02-01:2024-10-30|Age=int:19:88|Heart rate=int:54:112",
    "sensor": "Reading=seq::1|Date=date:2025-04-01:2025-09-30|Battery %=int:31:100",
    "assets": "Asset tag=seq:AT-:60411|Purchase date=rdate:2017-01-10:2024-12-12|Purchase price=amt:80:3900",
    "tickets": "Ticket=seq:#:81230|Opened=date:2025-01-02:2025-07-31|Minutes spent=int:3:260",
    "ship": "Shipment=seq:SHP:7720114|Ship date=date:2024-11-01:2025-03-31|Weight kg=dec:0.4:480|Pallets=int:1:12|Freight cost=amt:14:890",
    "stock": "SKU=seq:SKU-:30417|Units on hand=int:0:640|Unit cost=amt:0.8:140|Last count=rdate:2025-01-06:2025-06-30",
    "events": "Registration=seq:REG:5001|Name=name|Registered on=date:2025-02-10:2025-05-02",
    "property": "Listing=seq:MLS:882014|Listed on=date:2024-03-01:2024-09-30|Asking price=int:145000:1250000|Floor area m2=int:38:320",
    "course": "Student ID=seq:S:240118|Student=name|Enrolled on=rdate:2024-08-19:2024-09-13|Credits=int:15:120",
    "vehicles": "Fleet no=seq:V:310|First registration=rdate:2014-02-01:2024-06-30|Mileage km=int:8200:214000|Lease per month=amt:210:890",
    "projects": "Project no=seq:PRJ-:2207|Kick-off=rdate:2023-01-09:2025-05-26|Budget=int:8000:640000",
    "suppliers": "Vendor no=seq::1000340|Vendor since=rdate:2008-04-01:2024-10-01|Spend 2024=amt:400:88000|Payment days=pick:14,30,45,60",
    "booking": "Booking=seq:BK:410922|Check-in date=date:2025-05-01:2025-09-30|Nights=int:1:14|Total=amt:75:2900",
    "donations": "Gift ID=seq:G:15501|Gift date=date:2023-11-01:2024-12-31|Donor=name|Gift amount=pick:10,25,50,100,250",
    "members": "Member no=seq:M:20877|Member=name|Joined=rdate:2016-01-04:2025-06-16|Monthly fee=pick:19.90,29.90,39.90",
    "quality": "Lot=seq:LOT:55201|Produced on=date:2025-01-07:2025-05-30|Pieces=int:200:4800|Rejects=int:0:36",
    "claims": "Claim no=seq:CL-:640188|Loss date=date:2024-01-05:2024-12-28|Claimed=amt:120:18500|Excess=pick:150,250,500",
    "farm": "Plot=seq:PL:101|Sown on=rdate:2024-03-10:2024-05-15|Area ha=dec:0.8:42|Yield t=dec:2:210",
    "energy": "Meter=seq:MTR:9900321|Read on=date:2025-01-02:2025-03-31|Usage kWh=int:90:5200",
    "trips": "Trip=seq:T:33018|Travel date=date:2024-06-03:2024-12-13|Traveller=name|Cost=amt:28:2100",
    "calls": "call_id=seq::9120044|call_date=date:2025-06-02:2025-08-29|duration_s=int:12:1900|agent=name",
    "de": "Auftragsnr=seq:A-:70231|Auftragsdatum=date:2024-02-01:2024-11-29|Menge=int:1:60|Betrag=amt:15:2400",
    "de_kunden": "Kundennr=seq::104410|Kunde=name:de|Kunde seit=rdate:2010-01-04:2024-12-02|Umsatz=amt:90:15400",
    "de_pers": "Personalnr=seq::5021|Mitarbeiter=name:de|Eintritt=rdate:2006-04-01:2025-01-02",
    "fr": "N° client=seq:C:30512|Client=name:fr|Date de commande=date:2024-01-15:2024-12-20|Montant=amt:18:1650",
    "es": "ID cliente=seq:CL:20118|Cliente=name:es|Fecha de alta=rdate:2015-02-02:2025-03-31|Importe=amt:22:1900",
    "it": "Codice ordine=seq:ORD:90771|Data ordine=date:2024-03-01:2024-12-30|Importo=amt:14:1300|Quantità=int:1:40",
    "pt": "Código=seq:P:66120|Data do pedido=date:2024-05-02:2025-01-31|Valor=amt:25:3100",
    "nl": "Klantnr=seq::80314|Klant=name:nl|Klant sinds=rdate:2013-01-07:2025-02-10|Omzet=amt:40:5200",
    "sv": "Ordernr=seq::551203|Orderdatum=date:2024-08-01:2025-04-30|Belopp=int:120:18900|Antal=int:1:30",
    "da": "Medlemsnr=seq::41007|Indmeldt=rdate:2015-01-05:2025-05-12|Kontingent=pick:150,275,350",
    "pl": "Nr klienta=seq:K:12045|Klient=name:pl|Data umowy=rdate:2018-01-08:2025-02-28|Kwota=amt:45:6900",
    "tr": "Müşteri No=seq:M:70441|Kayıt tarihi=date:2024-01-10:2025-03-20|Tutar=int:250:48000",
    "ru": "Номер заказа=seq::330871|Дата заказа=date:2024-04-01:2024-12-25|Сумма=int:900:74000",
    "ja": "受注番号=seq:JP:50110|受注日=date:2024-04-01:2025-03-28|金額=int:1200:186000",
    "zh": "订单号=seq:CN:88201|下单日期=date:2024-07-01:2025-02-28|数量=int:1:80",
    "cs": "Číslo smlouvy=seq:S:71020|Datum=date:2024-01-09:2024-12-17|Částka=int:400:52000",
    "fi": "Asiakasnro=seq::61002|Pvm=date:2024-02-01:2024-11-28|Summa=amt:12:890",
    "hu": "Ügyfélszám=seq:U:9015|Dátum=date:2024-03-04:2025-01-24|Összeg=int:2500:340000",
    "el": "Κωδικός=seq:GR:4410|Ημερομηνία=date:2024-05-06:2024-12-20|Ποσό=amt:15:760",
    "ar": "رقم الطلب=seq::72010|تاريخ الطلب=date:2024-09-01:2025-04-30|المبلغ=int:50:7400",
}


# ---------------------------------------------------------------- building a case
def build(group, kind, form, column, cells, truth, marked, theme, rng, pair=None, why=None, mail=False):
    n = len(cells)
    COUNT[group, kind] += 1
    ctx = {}
    cols = []
    for part in T.get(theme, theme).split("|"):
        h, s = part.split("=", 1)
        cols.append((h, gen(rng, n, s, ctx)))
    if len(cols) > 3 and rng.random() < .4:         # tables of different width
        cols.pop(rng.randrange(1, len(cols)))
    if mail:                                        # the address fits the name in the row
        for i, a in enumerate(gen(rng, n, "email", ctx)):
            if truth[i]:
                cells[i] = truth[i] = a
    if pair:
        cols.append((pair[0], [pair[1][t] for t in truth]))
        cols = cols[-5:] if len(cols) > 5 else cols
        cols.insert(rng.randint(1, len(cols) - 1), (column, cells))
    else:
        cols.insert(rng.randint(1, len(cols)), (column, cells))
    CASES.append({
        "id": f"{group.replace('_', '-')}-{kind}-{COUNT[group, kind]:02d}", "group": group, "kind": kind, "form": form,
        "header": [h for h, _ in cols], "rows": [[c[i] for _, c in cols] for i in range(n)],
        "column": column, "truth": truth, "marked": marked})
    if why:
        WHY[group, form] = why


def start(group, kind, n=None):
    rng = random.Random(f"{group}/{kind}/{COUNT[group, kind] + 1}/v1")
    return rng, n or rng.choice([rng.randint(40, 80), rng.randint(60, 130), rng.randint(100, 200)])


def spread(rng, n, values, floor):
    """n values, the first ones more often, each at least floor[v] times"""
    out = [v for v in values for _ in range(floor.get(v, 3))]
    w = [1 / (i + 1.6) for i in range(len(values))]
    out += rng.choices(values, w, k=max(0, n - len(out)))
    rng.shuffle(out)
    return out


def words(form, column, values, variants, theme, share=.25, n=None):
    """variants: {usual: [other spellings]}"""
    rng, n = start("words", "defect", n)
    truth = spread(rng, n, values, {u: 4 + 3 * len(v) for u, v in variants.items()})
    cells, marked = list(truth), []
    for u, vs in variants.items():
        at = [i for i, t in enumerate(truth) if t == u]
        k = max(len(vs), round(share * len(at)))
        k = min(k, len(at) // 2 - (0 if len(vs) > 1 else 1))
        for j, i in enumerate(rng.sample(at, k)):
            cells[i] = vs[j] if j < len(vs) else rng.choice(vs)
            marked.append(i)
    build("words", "defect", form, column, cells, truth, sorted(marked), theme, rng)


def yesno(form, column, yes, no, theme, p=.55, main=.6, neither=(), blank=0.0, n=None):
    """yes / no: the ways to say it, the usual one first"""
    rng, n = start("yes_no", "defect", n)
    items = [(c, "true") for c in yes] + [(c, "false") for c in no] + [(c, "") for c in neither]
    while len(items) < n:
        if rng.random() < blank:
            items.append(("", ""))
        elif neither and rng.random() < .06:
            items.append((rng.choice(neither), ""))
        else:
            t = rng.random() < p
            f = yes if t else no
            items.append((f[0] if len(f) == 1 or rng.random() < main else rng.choice(f[1:]), "true" if t else "false"))
    rng.shuffle(items)
    build("yes_no", "defect", form, column, [c for c, _ in items], [t for _, t in items],
          [i for i, (_, t) in enumerate(items) if t], theme, rng)


def dmy(sep):
    return lambda t: sep.join(reversed(t.split("-")))


def thousands(t, big=",", point="."):
    a, _, b = t.partition(".")
    return f"{int(a):,}".replace(",", big) + (point + b if b else "")


def missing(form, column, values, stand, theme, share=.12, show=None, blank=0.0, n=None):
    rng, n = start("missing", "defect", n)
    truth = gen(rng, n, values, {})
    cells = [show(t) if show else t for t in truth]
    k = max(len(stand) + 1, round(share * n))
    marked = sorted(rng.sample(range(n), k))
    use = list(stand) + [rng.choice(stand) for _ in range(k - len(stand))]
    rng.shuffle(use)
    for i, s in zip(marked, use):
        cells[i], truth[i] = s, ""
    for i in range(n):
        if truth[i] and rng.random() < blank:
            cells[i] = truth[i] = ""
    build("missing", "defect", form, column, cells, truth, marked, theme, rng, mail=values == "email")


def correct(group, form, why, column, values, theme, pair=None, n=None, w=None, order=False):
    """values: list to draw from, or a gen spec, or with order=True the column itself"""
    rng, n = start(group, "correct", n)
    if order:
        cells = list(values)
    elif isinstance(values, str):
        cells = gen(rng, n, values, {})
    elif w:
        cells = list(values) + rng.choices(values, w, k=n - len(values))
        rng.shuffle(cells)
    else:
        cells = spread(rng, n, values, {})
    build(group, "correct", form, column, cells, list(cells), [], theme, rng, pair, why)


# ================================================================ words, defects
D = words
D("capitals instead of normal case", "Department", ["Logistics", "Finance", "Purchasing", "Production", "Legal"], {"Logistics": ["LOGISTICS"], "Finance": ["FINANCE"]}, "hr")
D("capitals instead of normal case", "Region", ["North", "West", "East", "Central"], {"North": ["NORTH"], "West": ["WEST"], "East": ["EAST"]}, "orders", .35)
D("small letters instead of normal case", "Status", ["Shipped", "Delivered", "Returned", "Packed"], {"Shipped": ["shipped"], "Delivered": ["delivered"], "Returned": ["returned"]}, "orders2", .3)
D("small letters instead of normal case", "Kategorie", ["Werkzeug", "Farben", "Garten", "Sanitär", "Elektro"], {"Werkzeug": ["werkzeug"], "Garten": ["garten"]}, "de")
D("space at the end or start", "Warehouse", ["Rotterdam", "Leipzig", "Lyon", "Verona"], {"Rotterdam": ["Rotterdam ", " Rotterdam"], "Lyon": ["Lyon "]}, "ship", .2)
D("space at the end or start", "Course", ["Business Administration", "Nursing", "Computer Science", "History"], {"Nursing": ["Nursing  "], "Computer Science": [" Computer Science"]}, "course", .3)
D("two spaces inside", "Job title", ["Sales Manager", "Forklift Driver", "Store Assistant", "Payroll Clerk"], {"Sales Manager": ["Sales  Manager"], "Store Assistant": ["Store  Assistant"]}, "hr", .2)
D("hyphen or space", "Employment type", ["Full-time", "Part-time", "Temporary", "Apprentice"], {"Full-time": ["Full time"], "Part-time": ["Part time"]}, "hr2", .3)
D("hyphen or space", "Produit", ["Porte-clés", "Tire-bouchon", "Agenda", "Lampe de poche"], {"Porte-clés": ["Porte clés"], "Tire-bouchon": ["Tire bouchon"]}, "fr", .3)
D("hyphen or one word", "Channel", ["E-commerce", "Wholesale", "Marketplace", "Retail store"], {"E-commerce": ["Ecommerce"]}, "orders", .3)
D("hyphen, space or one word", "Ticket topic", ["Wi-Fi", "Printer", "Password reset", "Monitor", "Telephone"], {"Wi-Fi": ["WiFi", "Wi Fi", "Wifi"]}, "tickets", .4)
D("one word or two words", "Service", ["Dishwasher repair", "Boiler inspection", "Drain cleaning", "Heat pump installation"], {"Dishwasher repair": ["Dish washer repair"], "Heat pump installation": ["Heatpump installation"]}, "tickets")
D("ampersand or and", "Department", ["Research & Development", "Sales & Marketing", "Operations", "Quality", "IT"], {"Research & Development": ["Research and Development"], "Sales & Marketing": ["Sales and Marketing"]}, "hr2", .3)
D("ampersand or and", "Warengruppe", ["Obst & Gemüse", "Molkereiprodukte", "Backwaren", "Fleisch & Wurst"], {"Obst & Gemüse": ["Obst und Gemüse", "Obst u. Gemüse"], "Fleisch & Wurst": ["Fleisch und Wurst"]}, "de", .3)
D("slash or and", "Segment", ["Food and Beverage", "Hospitality", "Healthcare", "Education"], {"Food and Beverage": ["Food/Beverage", "Food / Beverage"]}, "crm", .35)
D("a letter left out", "Category", ["Accessories", "Outerwear", "Footwear", "Swimwear"], {"Accessories": ["Accesories"], "Outerwear": ["Outerwar"]}, "stock", .15)
D("a letter left out", "Leistung", ["Wartung", "Installation", "Reparatur", "Beratung"], {"Installation": ["Instalation"], "Reparatur": ["Repartur"]}, "de", .15)
D("two letters swapped", "Payment status", ["Received", "Overdue", "Disputed", "Written off"], {"Received": ["Recieved"], "Overdue": ["Ovredue"]}, "invoices", .2)
D("a letter doubled", "Fabric", ["Polyester", "Cotton", "Linen", "Viscose", "Merino wool"], {"Polyester": ["Pollyester"], "Linen": ["Linnen"]}, "stock", .2)
D("a wrong letter", "Machine", ["Laser cutter", "Press brake", "Milling machine", "Lathe"], {"Milling machine": ["Milling machime"], "Laser cutter": ["Laser cuttet"]}, "quality", .12)
D("spelled by ear", "Cuisine", ["Mediterranean", "Japanese", "Mexican", "Vietnamese"], {"Mediterranean": ["Mediteranian", "Mediterranian"], "Vietnamese": ["Vietnameese"]}, "booking", .25)
D("accent left out", "Cidade", ["São Paulo", "Curitiba", "Brasília", "Recife", "Goiânia"], {"São Paulo": ["Sao Paulo"], "Brasília": ["Brasilia"], "Goiânia": ["Goiania"]}, "pt", .3)
D("accent left out", "Provincia", ["Málaga", "Sevilla", "Cádiz", "Zaragoza", "Murcia"], {"Málaga": ["Malaga"], "Cádiz": ["Cadiz"]}, "es", .3)
D("umlaut written out", "Ort", ["München", "Köln", "Hamburg", "Nürnberg", "Dresden"], {"München": ["Muenchen"], "Köln": ["Koeln"], "Nürnberg": ["Nuernberg"]}, "de_kunden", .25)
D("sharp s or ss", "Filiale", ["Hauptstraße", "Bahnhofsplatz", "Gartenstraße", "Marktplatz"], {"Hauptstraße": ["Hauptstrasse"], "Gartenstraße": ["Gartenstrasse", "Gartenstr."]}, "de_kunden", .3)
D("short form of a department", "Department", ["Human Resources", "Customer Service", "Engineering", "Facilities"], {"Human Resources": ["HR", "Human Res."]}, "hr", .35)
D("short form of a department", "Team", ["Quality Assurance", "Procurement", "Warehouse", "Dispatch"], {"Quality Assurance": ["QA"]}, "trips", .3)
D("country, long and short name", "Country", ["United States", "Canada", "Mexico", "Brazil", "Chile"], {"United States": ["USA", "U.S.A.", "US"]}, "crm", .4)
D("country, long and short name", "Destination country", ["United Kingdom", "Ireland", "France", "Belgium", "Spain"], {"United Kingdom": ["UK", "U.K."]}, "ship", .35)
D("country, name and code", "Land", ["Deutschland", "Österreich", "Schweiz", "Polen"], {"Deutschland": ["DE"], "Österreich": ["AT"], "Schweiz": ["CH"]}, "de_kunden", .25)
D("state, name and code", "State", ["CA", "TX", "FL", "WA", "IL", "OH"], {"CA": ["California", "Calif."], "TX": ["Texas"], "FL": ["Florida"]}, "orders", .25)
D("city, name and short form", "City", ["New York", "Los Angeles", "Chicago", "Houston", "Denver"], {"New York": ["NYC", "New York City"], "Los Angeles": ["LA", "L.A."]}, "events", .35)
D("legal form with and without dot or long", "Supplier", ["Harrow Timber Ltd", "Calder Packaging Ltd", "Meridian Foods plc", "Oakline Tools Ltd"], {"Harrow Timber Ltd": ["Harrow Timber Ltd.", "Harrow Timber Limited"], "Calder Packaging Ltd": ["Calder Packaging Limited"]}, "ap", .35)
D("legal form with and without dot or long", "Vendor", ["Pinecrest Supply, Inc.", "Lakeshore Freight LLC", "Delta Forge Corp.", "Summit Paper Co."], {"Pinecrest Supply, Inc.": ["Pinecrest Supply Inc", "Pinecrest Supply Inc."], "Lakeshore Freight LLC": ["Lakeshore Freight, L.L.C."]}, "suppliers", .35)
D("legal form left out", "Lieferant", ["Brückner Metallbau GmbH", "Eisele Transporte GmbH", "Stadtwerke Aalen GmbH", "Nordlack AG"], {"Brückner Metallbau GmbH": ["Brückner Metallbau"], "Nordlack AG": ["Nordlack"]}, "de", .3)
D("dot in a short form", "Site", ["St. Louis", "Kansas City", "Memphis", "Tulsa"], {"St. Louis": ["St Louis", "Saint Louis"]}, "assets", .3)
D("apostrophe left out", "Section", ["Men's shoes", "Women's shoes", "Children's books", "Garden furniture"], {"Men's shoes": ["Mens shoes"], "Women's shoes": ["Womens shoes"]}, "orders", .3)
D("straight and curly apostrophe", "Store", ["Miller's Corner", "Queen's Gate", "Harbour Point", "Old Mill"], {"Miller's Corner": ["Miller\u2019s Corner"], "Queen's Gate": ["Queen\u2019s Gate"]}, "orders2", .35)
D("singular and plural", "Product group", ["Laptops", "Monitors", "Keyboards", "Headsets", "Docking stations"], {"Laptops": ["Laptop"], "Monitors": ["Monitor"], "Headsets": ["Headset"]}, "assets", .3)
D("British and American spelling", "Order status", ["Cancelled", "Completed", "On hold", "Backordered"], {"Cancelled": ["Canceled"]}, "orders", .35)
D("British and American spelling", "Colour", ["Grey", "Navy", "Black", "Beige", "Burgundy"], {"Grey": ["Gray"]}, "stock", .35)
D("underscore instead of space", "Stage", ["In progress", "Closed won", "Closed lost", "Proposal sent"], {"In progress": ["in_progress"], "Closed won": ["closed_won"], "Proposal sent": ["proposal_sent"]}, "leads", .25)
D("written together as in a program", "Workflow state", ["Waiting for approval", "Approved", "Rejected", "Under review"], {"Waiting for approval": ["WaitingForApproval"], "Under review": ["UnderReview"]}, "ap", .3)
D("word order turned round", "Cost category", ["Office Supplies", "Travel Expenses", "Software Licences", "Rent"], {"Office Supplies": ["Supplies, Office"], "Travel Expenses": ["Expenses, Travel"]}, "ap", .3)
D("same thing in two languages", "Country", ["Germany", "Italy", "Netherlands", "Denmark", "Austria"], {"Germany": ["Deutschland"], "Italy": ["Italia"], "Austria": ["Österreich"]}, "suppliers", .25)
D("unit written differently", "Unit", ["kg", "pcs", "litre", "box"], {"kg": ["KG", "kgs", "Kg"], "pcs": ["pieces", "pcs."], "litre": ["liter"]}, "stock", .4)
D("size with and without space", "Pack size", ["500 ml", "1 l", "250 ml", "5 l"], {"500 ml": ["500ml", "500 ML"], "250 ml": ["250ml"]}, "stock", .3)
D("space that cannot be seen", "Branch", ["Porto Alegre", "Santa Fe", "Rosario", "La Plata"], {"Porto Alegre": ["Porto\u00a0Alegre"], "Santa Fe": ["Santa Fe\u00a0", "Santa\u00a0Fe"], "Rosario": ["Rosario\u200b"]}, "invoices", .3)
D("digit in place of a letter", "Product line", ["PRO LINE", "ECO LINE", "BASIC", "OUTDOOR"], {"PRO LINE": ["PR0 LINE"], "OUTDOOR": ["0UTDOOR", "OUTDO0R"]}, "quality", .2)
D("Roman and Arabic number", "Trial phase", ["Phase II", "Phase III", "Phase I"], {"Phase II": ["Phase 2"], "Phase III": ["Phase 3"]}, "projects", .3)
D("number as word and figure", "Floor", ["1st floor", "2nd floor", "3rd floor", "Basement"], {"1st floor": ["First floor"], "2nd floor": ["Second floor"], "3rd floor": ["Third floor"]}, "assets", .3)
D("broken characters after an import", "Stadt", ["Zürich", "Genève", "Bern", "Neuchâtel", "Lugano"], {"Zürich": ["ZÃ¼rich"], "Genève": ["GenÃ¨ve"], "Neuchâtel": ["NeuchÃ¢tel"]}, "de", .25)
D("brand written differently", "Brand", ["Coca-Cola", "Pepsi", "Dr Pepper", "Schweppes", "Red Bull"], {"Coca-Cola": ["Coca Cola", "CocaCola"], "Dr Pepper": ["Dr. Pepper"], "Red Bull": ["RedBull"]}, "orders", .3)
D("name cut off", "Ledger account", ["Maintenance and repairs", "Professional services", "Insurance premiums", "Utilities"], {"Maintenance and repairs": ["Maintenance and rep"], "Professional services": ["Professional servic"]}, "ap", .25)
D("one letter or small letters for a word", "Gender", ["Female", "Male"], {"Female": ["F", "female"], "Male": ["M", "male"]}, "patients", .35)
D("month long and short", "Billing month", ["January", "February", "March", "April", "June", "July"], {"January": ["Jan"], "February": ["Feb", "Feb."], "April": ["Apr"]}, "energy", .3)
D("an extra general word", "Department", ["Marketing", "Accounting", "Security", "Catering"], {"Marketing": ["Marketing Dept.", "Marketing Department"], "Accounting": ["Accounting Dept."]}, "trips", .3)
D("old and new name of a place", "Office", ["Mumbai", "Chennai", "Pune", "Hyderabad", "Kolkata"], {"Mumbai": ["Bombay"], "Chennai": ["Madras"], "Kolkata": ["Calcutta"]}, "hr2", .25)
D("place with and without region", "Location", ["Austin", "Portland", "Nashville", "Boise"], {"Austin": ["Austin, TX", "Austin TX"], "Nashville": ["Nashville, TN"]}, "leads", .3)
D("number with leading zero", "Production line", ["Line 1", "Line 2", "Line 3", "Line 4"], {"Line 1": ["Line 01", "Line1"], "Line 2": ["Line 02"], "Line 3": ["Line 03"]}, "quality", .3)

# ================================================================ words, correct
C = lambda *a, **k: correct("words", *a, **k)
C("credit ratings with plus and minus", "A+, A and A- are different grades of the rating scale.", "Credit rating", ["A", "A+", "A-", "BBB+", "BBB", "BBB-", "AA-"], "crm")
C("countries with similar names", "Each is a country of its own (Austria and Australia, Slovakia and Slovenia).", "Country", ["Austria", "Australia", "Slovakia", "Slovenia", "Niger", "Nigeria", "Iran", "Iraq"], "ship")
C("countries that contain each other's name", "Guinea, Guinea-Bissau and Equatorial Guinea, Dominica and the Dominican Republic are separate states.", "Country of origin", ["Guinea", "Guinea-Bissau", "Equatorial Guinea", "Dominica", "Dominican Republic", "Papua New Guinea"], "stock")
C("job grades", "Engineer I, II and III are steps of a career ladder.", "Job grade", ["Engineer I", "Engineer II", "Engineer III", "Senior Engineer", "Principal Engineer"], "hr")
C("clothing sizes", "XS to XXL are different sizes.", "Size", ["M", "L", "S", "XL", "XXL", "XS"], "orders")
C("programming languages", "C, C++ and C#, Java and JavaScript are different languages.", "Main language", ["Java", "JavaScript", "C", "C++", "C#", "Python"], "projects")
C("cities of the same name in two states", "Kansas City, MO and Kansas City, KS are two cities, and so are the two Springfields.", "City", ["Kansas City, MO", "Kansas City, KS", "Springfield, IL", "Springfield, MO", "Portland, OR", "Portland, ME"], "orders2")
C("steel grades", "304 and 304L, 316 and 316L differ in carbon content.", "Material", ["304", "304L", "316", "316L", "430"], "quality")
C("medicines with similar names", "Known look-alike names of different medicines.", "Medicine", ["Hydroxyzine", "Hydralazine", "Prednisone", "Prednisolone", "Cefazolin", "Cefalexin"], "patients")
C("strengths of one medicine", "20 mg and 40 mg are different products.", "Product", ["Omeprazole 20 mg", "Omeprazole 40 mg", "Omeprazole 10 mg", "Ibuprofen 200 mg", "Ibuprofen 400 mg"], "stock")
C("opposites that differ in a few letters", "Hypertension is high and hypotension low blood pressure; the same with the blood sugar.", "Diagnosis", ["Hypertension", "Hypotension", "Hyperglycemia", "Hypoglycemia", "Asthma"], "patients")
C("inbound and outbound", "The direction of the call.", "Direction", ["Inbound", "Outbound", "Internal"], "calls")
C("paid and unpaid leave", "Two kinds of leave, with different pay.", "Leave type", ["Paid leave", "Unpaid leave", "Sick leave", "Parental leave"], "Request=seq:LR:4001|Employee=name|First day=date:2024-01-08:2024-12-16|Days=int:1:20")
C("car models", "320i has a petrol and 320d a diesel engine; the X models are different cars.", "Model", ["320i", "320d", "X1", "X3", "X5", "520d"], "vehicles")
C("currencies", "Codes of different currencies.", "Currency", ["USD", "AUD", "CAD", "HKD", "SGD", "NZD"], "Payment=seq:PM:60221|Value date=date:2025-01-06:2025-04-30|Amount=amt:200:9400")
C("vitamins", "B1, B2, B6 and B12 are different vitamins, also D2 and D3.", "Ingredient", ["Vitamin B12", "Vitamin B1", "Vitamin B2", "Vitamin B6", "Vitamin D3", "Vitamin D2", "Vitamin C"], "quality")
C("blood groups", "A+ and A- are different blood groups.", "Blood group", ["O+", "A+", "B+", "O-", "A-", "AB+", "B-", "AB-"], "Donation=seq:DN:71005|Donated on=date:2024-02-05:2024-10-25|Volume ml=pick:450,470,500|Haemoglobin=dec:12.5:16.9")
C("software versions", "1.1 and 1.10, 2.0 and 2.0.1 are different releases.", "App version", ["1.10", "1.1", "1.9", "2.0", "2.0.1", "2.1"], "calls")
C("left and right parts", "LH fits the left and RH the right side.", "Part", ["Door mirror LH", "Door mirror RH", "Headlamp LH", "Headlamp RH", "Wiper blade"], "orders")
C("two German cities called Frankfurt", "Frankfurt am Main and Frankfurt (Oder) are 500 km apart.", "Standort", ["Frankfurt am Main", "Frankfurt (Oder)", "Halle (Saale)", "Halle (Westf.)", "Mannheim"], "de_pers")
C("hotel and hostel", "Different kinds of lodging.", "Accommodation type", ["Hotel", "Hostel", "Motel", "Holiday flat", "Campsite"], "booking")
C("foundry steps", "A casting is poured, a casing is a housing, a coating is a layer.", "Component", ["Casting", "Casing", "Coating", "Bearing", "Bushing"], "quality")
C("directions of the compass in regions", "Northeast and Northwest, Southeast and Southwest are different sales regions.", "Sales region", ["Northeast", "Northwest", "Southeast", "Southwest", "Midwest"], "orders")
C("payment terms with different days", "Net 30, Net 45 and Net 60 are different payment terms.", "Payment terms", ["Net 30", "Net 45", "Net 60", "Net 15", "Due on receipt"], "invoices")
C("paper of different weight", "The figure is the weight of the paper in g/m2.", "Paper", ["Offset 80 g", "Offset 90 g", "Offset 100 g", "Gloss 135 g", "Gloss 115 g", "Matt 135 g"], "orders")
C("medical codes that differ in the last figure", "Each ICD-10 code is a diagnosis of its own.", "ICD-10", ["E11.9", "E11.0", "E10.9", "I10", "J45.0", "J45.9"], "patients")
C("degrees", "Bachelor and master, of arts and of science, are different degrees.", "Degree", ["BSc", "BA", "MSc", "MA", "MBA", "PhD"], "course")
C("milk with different fat", "The fat content makes a different article.", "Article", ["Milk 1.5% 1 l", "Milk 3.5% 1 l", "Milk 0.1% 1 l", "Lactose-free milk 1.5% 1 l", "Butter 250 g"], "orders")
C("trade within and between states", "Interstate crosses a state border, intrastate does not.", "Haul type", ["Interstate", "Intrastate", "International"], "ship")
C("French towns with similar names", "Different towns: Saint-Denis, Saint-Dizier, Saint-Dié-des-Vosges; Tours and Tourcoing.", "Ville", ["Saint-Denis", "Saint-Dizier", "Saint-Dié-des-Vosges", "Tours", "Tourcoing", "Nantes", "Nancy"], "fr")

# ================================================================ yes_no, defects
Y = yesno
Y("words and first letters", "Newsletter", ["Yes", "Y"], ["No", "N"], "events")
Y("words and first letters", "Signed contract", ["Y", "Yes"], ["N", "No"], "projects", main=.8)
Y("words and first letters, all in small letters too", "Smoker", ["Yes", "Y", "y", "yes"], ["No", "N", "n", "no"], "patients", p=.25)
Y("different capitals", "In stock", ["Yes", "YES", "yes"], ["No", "NO", "no"], "stock", p=.7)
Y("different capitals", "is_active", ["true", "TRUE", "True"], ["false", "FALSE", "False"], "crm", p=.75)
Y("true/false and yes/no", "Verified", ["TRUE", "Yes"], ["FALSE", "No"], "leads")
Y("true/false and yes/no", "email_opt_in", ["true", "yes"], ["false", "no"], "leads", p=.4, main=.75, blank=.06)
Y("1/0 and yes/no", "Paid", ["1", "Yes"], ["0", "No"], "invoices", p=.7)
Y("1/0 and yes/no", "Insured", ["Yes", "1"], ["No", "0"], "vehicles", p=.8, main=.8)
Y("1/0 and true/false", "is_deleted", ["1", "true"], ["0", "false"], "orders2", p=.15)
Y("Y/N and 1/0", "Taxable", ["Y", "1"], ["N", "0"], "orders", p=.8, main=.7)
Y("T/F and true/false", "Exempt", ["True", "T"], ["False", "F"], "hr", p=.3)
Y("1.0/0.0 and 1/0", "has_warranty", ["1", "1.0"], ["0", "0.0"], "assets", p=.6, main=.7)
Y("-1/0 from a database and yes/no", "Discontinued", ["Yes", "-1"], ["No", "0"], "stock", p=.25)
Y("German words and letters", "Newsletter", ["Ja", "J"], ["Nein", "N"], "de_kunden")
Y("German words, different capitals", "Schlüssel erhalten", ["ja", "Ja", "JA"], ["nein", "Nein", "NEIN"], "de_pers", p=.7)
Y("German and English mixed", "Abgeschlossen", ["ja", "yes"], ["nein", "no"], "de", p=.65, main=.75)
Y("German spreadsheet truth values and words", "Bezahlt", ["WAHR", "ja"], ["FALSCH", "nein"], "de", p=.7)
Y("French words and letters", "Carte de fidélité", ["Oui", "O"], ["Non", "N"], "fr")
Y("French spreadsheet truth values and words", "Livré", ["VRAI", "Oui"], ["FAUX", "Non"], "fr", p=.75)
Y("Spanish with and without accent and letters", "Factura enviada", ["Sí", "Si", "S"], ["No", "N"], "es", p=.65)
Y("Italian with and without accent", "Consegnato", ["Sì", "Si", "SI"], ["No", "NO"], "it", p=.7)
Y("Portuguese with and without accent and letters", "Pago", ["Sim", "S", "sim"], ["Não", "Nao", "N"], "pt", p=.6)
Y("Dutch words and letters", "Actief", ["Ja", "J", "ja"], ["Nee", "N", "nee"], "nl", p=.7)
Y("Swedish words and letters", "Levererad", ["Ja", "J"], ["Nej", "N"], "sv", p=.8)
Y("Danish and English mixed", "Betalt", ["Ja", "Yes"], ["Nej", "No"], "da", p=.75, main=.8)
Y("Polish words and letters", "Zgoda marketingowa", ["Tak", "T", "tak"], ["Nie", "N", "nie"], "pl", p=.45)
Y("Turkish words and letters", "Ödendi", ["Evet", "E"], ["Hayır", "H"], "tr", p=.6)
Y("Russian words, different capitals", "Оплачено", ["Да", "да", "ДА"], ["Нет", "нет"], "ru", p=.7)
Y("Japanese words and signs", "納品済み", ["はい", "○"], ["いいえ", "×"], "ja", p=.65)
Y("Chinese words and letters", "已付款", ["是", "Y"], ["否", "N"], "zh", p=.7)
Y("Czech words and short forms", "Podepsáno", ["Ano", "ano", "A"], ["Ne", "ne", "N"], "cs", p=.7)
Y("Finnish words and letters", "Maksettu", ["Kyllä", "K"], ["Ei", "E"], "fi", p=.7)
Y("Hungarian words, different capitals", "Fizetve", ["Igen", "igen"], ["Nem", "nem"], "hu", p=.65)
Y("Greek words, with and without accent", "Παραδόθηκε", ["Ναι", "ΝΑΙ"], ["Όχι", "ΟΧΙ", "Οχι"], "el", p=.6)
Y("Arabic and English mixed", "تم الدفع", ["نعم", "Yes"], ["لا", "No"], "ar", p=.65, main=.75)
Y("check mark and words", "Safety training", ["\u2713", "Yes"], ["\u2717", "No"], "hr2", p=.7)
Y("coloured signs and words", "Launch ready", ["\u2705", "yes"], ["\u274c", "no"], "projects", p=.5)
Y("x as a mark and words", "Vegetarian meal", ["x", "yes", "X"], ["no"], "events", p=.5, blank=.35)
Y("x as a mark and words", "First aider", ["X", "Yes"], ["No", "no"], "hr", p=.3, blank=.2)
Y("on/off and true/false", "auto_renew", ["on", "true"], ["off", "false"], "members", p=.65)
Y("enabled/disabled and yes/no", "MFA", ["Enabled", "Yes"], ["Disabled", "No"], "hr2", p=.7)
Y("casual words", "Coming to the dinner?", ["yes", "yep", "yeah", "Yes!"], ["no", "nope", "nah"], "events", p=.65, main=.7)
Y("dot or space after the word", "Approved", ["Yes", "Yes.", "Yes "], ["No", "No.", " No"], "ap", p=.7, main=.75)
Y("typing mistakes", "Reference checked", ["Yes", "Yse", "Yess", "Ye"], ["No", "Noo", "NO"], "hr", p=.7, main=.85)
Y("yes or no with a remark", "Damage reported", ["Yes", "Yes - photos attached", "Yes, by phone"], ["No", "No - none seen", "No, checked twice"], "vehicles", p=.3, main=.75)
Y("the word of the column and yes/no", "Paid", ["Yes", "Paid"], ["No", "Not paid", "Unpaid"], "invoices", p=.7)
Y("the word of the column and yes/no", "Signed", ["Signed", "Yes"], ["Not signed", "No"], "projects", p=.6)
Y("active/inactive and yes/no", "Active", ["Active", "Yes"], ["Inactive", "No"], "members", p=.75, main=.7)
Y("done/not done and yes/no", "Inspection done", ["Done", "Yes", "done"], ["Not done", "No"], "assets", p=.7)
Y("passed/failed and yes/no", "Passed", ["Passed", "Yes", "pass"], ["Failed", "No", "fail"], "quality", p=.85)
Y("present/absent and yes/no", "Attended", ["Present", "Yes"], ["Absent", "No"], "course", p=.8)
Y("available/not available and yes/no", "Available", ["Available", "Yes"], ["Not available", "No"], "stock", p=.65)
Y("required/not required and Y/N", "Signature required", ["Required", "Y"], ["Not required", "N"], "ship", p=.4)
Y("opted in/out and yes/no", "SMS consent", ["Yes", "Opted in"], ["No", "Opted out"], "members", p=.55, main=.7)
Y("sentence and word in a consent", "Consent to data processing", ["I agree", "Yes", "agree"], ["I do not agree", "No"], "survey", p=.85)
Y("words and letters with cells that say neither", "Allergies", ["Yes", "Y"], ["No", "N"], "patients", p=.3, neither=("not sure", "to be checked"))
Y("words and letters with cells that say neither", "Home owner", ["yes", "Y", "Yes"], ["no", "N", "No"], "survey", p=.55, neither=("don't know", "refused"), blank=.05)
Y("checked/unchecked and true/false", "Terms accepted", ["checked", "TRUE"], ["unchecked", "FALSE"], "leads", p=.8)
Y("Romanian words and letters", "Livrat", ["Da", "da", "D"], ["Nu", "nu", "N"], "Nr comanda=seq:RO:5120|Data comenzii=date:2024-06-03:2024-12-18|Valoare=amt:20:1400", p=.7)

# ================================================================ yes_no, correct
C = lambda *a, **k: correct("yes_no", *a, **k)
C("only Yes and No", "Said in one way throughout.", "Newsletter", ["Yes", "No"], "events")
C("only Y and N, some blank", "Said in one way throughout; blank cells were not answered.", "Fragile", ["N", "Y", ""], "ship", w=[70, 25, 6])
C("only 1 and 0", "Said in one way throughout.", "is_returned", ["0", "1"], "orders2", w=[85, 15])
C("only TRUE and FALSE", "Said in one way throughout.", "Gift wrap", ["FALSE", "TRUE"], "orders", w=[80, 20])
C("yes, no and maybe as three answers", "Three answers of an invitation, each written in one way.", "RSVP", ["Yes", "No", "Maybe"], "events")
C("country codes with NO for Norway", "NO is the ISO code of Norway.", "Country code", ["SE", "NO", "DK", "FI", "IS"], "ship", pair=("Currency", {"SE": "SEK", "NO": "NOK", "DK": "DKK", "FI": "EUR", "IS": "ISK"}))
C("Italian provinces with NO and SI", "NO is Novara, SI is Siena.", "Provincia", ["MI", "NO", "SI", "TO", "RM", "FI"], "it")
C("language codes with no, ja and si", "no is Norwegian, ja Japanese and si Sinhala.", "language", ["en", "de", "ja", "no", "da", "si"], "calls", pair=("language_name", {"en": "English", "de": "German", "ja": "Japanese", "no": "Norwegian", "da": "Danish", "si": "Sinhala"}))
C("Canadian provinces with ON", "ON is Ontario.", "Province", ["ON", "QC", "BC", "AB", "NS", "NB"], "orders")
C("US states with OK, OR and NE", "OK is Oklahoma, OR Oregon and NE Nebraska.", "State", ["OK", "OR", "NE", "NY", "NC", "ND"], "claims")
C("number of children", "Counts; 0 and 1 are numbers here.", "Children", ["0", "1", "2", "3", "4"], "Respondent=seq:R:2001|Interview date=date:2024-05-06:2024-06-21|Duration min=int:6:41", w=[45, 25, 20, 7, 3])
C("goals in a match", "Counts of goals.", "Away goals", ["0", "1", "2", "3", "4"], "Match=seq:MD:1|Match date=date:2024-08-10:2025-05-17|Attendance=int:4100:38000|Home goals=int:0:4", w=[35, 34, 20, 8, 3])
C("cabin class with Y, J and F", "Y is economy, J business and F first class.", "Cabin", ["Y", "J", "F", "W"], "trips", w=[70, 18, 4, 8])
C("hemisphere N and S", "North and south.", "Hemisphere", ["N", "S"], "Station=seq:WS:4100|Installed on=rdate:1998-03-01:2022-10-30|Elevation m=int:3:2900|Latitude=dec:1.5:68")
C("wind direction in German", "N, NO, O, SO ... are points of the compass; NO is north-east.", "Windrichtung", ["W", "SW", "NW", "S", "N", "NO", "O", "SO"], "Messung=seq::1|Datum=date:2025-01-01:2025-06-30|Windstärke=int:0:9|Temperatur=dec:-6:29")
C("chemical elements", "Symbols of nitrogen, oxygen, yttrium, iodine ...", "Element", ["O", "N", "Y", "I", "Fe", "Zn"], "Sample=seq:SM:3301|Measured on=date:2025-02-03:2025-05-28|Content ppm=dec:0.2:940", pair=("Element name", {"O": "Oxygen", "N": "Nitrogen", "Y": "Yttrium", "I": "Iodine", "Fe": "Iron", "Zn": "Zinc"}))
C("DNA bases", "A, C, G, T are bases and N is the sign for any base.", "ref_base", ["A", "C", "G", "T", "N"], "variant_id=seq:var:10021|position=int:14000:9800000|read_depth=int:12:310|run_date=date:2025-03-03:2025-03-28", w=[25, 25, 24, 24, 3])
C("stock tickers", "ON, T, F and TRUE are ticker symbols.", "Ticker", ["ON", "T", "F", "TRUE", "MSFT", "KO"], "Trade=seq:TR:50012|Trade date=date:2023-02-01:2023-11-30|Shares=int:5:900", pair=("Company", {"ON": "ON Semiconductor", "T": "AT&T", "F": "Ford Motor", "TRUE": "TrueCar", "MSFT": "Microsoft", "KO": "Coca-Cola"}))
C("positive and negative test results", "Results of a test, each written in one way.", "Result", ["Negative", "Positive", "Inconclusive"], "patients", w=[80, 15, 3])
C("floor of a building with -1, 0 and 1", "Basement, ground floor and first floor.", "Floor", ["0", "1", "-1", "2"], "property")
C("axes", "X, Y and Z are the axes of a machine.", "Axis", ["X", "Y", "Z"], "Measurement=seq:MS:801|Measured on=date:2025-01-13:2025-03-21|Deviation um=dec:-18:18|Tool=pick:T04,T07,T12,T15")
C("shift codes", "E is the early, L the late and N the night shift.", "Shift", ["E", "L", "N"], "hr2")
C("answers with degrees", "Four answers of one scale.", "Would you recommend us?", ["Definitely yes", "Probably yes", "Probably no", "Definitely no"], "survey")
C("Pass and Fail only", "Said in one way throughout.", "Final test", ["Pass", "Fail"], "quality", w=[92, 8])
C("on-peak and off-peak", "Two tariffs of an electricity supplier.", "Tariff", ["Off-peak", "On-peak"], "energy")
C("sentiment with -1, 0 and 1", "Negative, neutral and positive.", "sentiment", ["1", "0", "-1"], "leads")
C("stock movements in and out", "In and out are the directions of a stock movement.", "Movement", ["In", "Out"], "Entry=seq:WM:20551|Entry date=date:2025-02-03:2025-04-25|Article=pat:4%###|Quantity=int:1:480")
C("priority of a ticket from 0 to 3", "Levels of priority: 0 is the most urgent.", "Priority", ["2", "3", "1", "0"], "tickets")
C("Korean family names with No and Oh", "No, Oh and Na are family names.", "Family name", ["Kim", "Lee", "Park", "No", "Oh", "Yoon", "Jang"], "Badge=seq:B:3007|Issued on=rdate:2021-01-11:2025-04-14|Department=pick:Assembly,Paint shop,Tooling,Logistics", n=48)
C("German Ja and Nein only", "Said in one way throughout.", "Rechnung per E-Mail", ["Ja", "Nein"], "de_kunden")

# ================================================================ missing, defects
M = missing
CITY = "pick:Leeds,Bristol,Cardiff,Glasgow,Norwich,Exeter,Hull,Derby"
M("N/A", "Manager", "name", ["N/A"], "Employee ID=seq:E:3301|Hire date=rdate:2011-01-10:2024-10-07|Location=pick:Leeds,Cardiff,Hull|Annual salary=int:24000:88000")
M("N/A", "Discount amount", "amt:2:95", ["N/A"], "orders", .25)
M("n/a in small letters", "PO number", "pat:45000#####", ["n/a"], "invoices", .2)
M("NA without slash", "Weight at birth g", "int:2300:4400", ["NA"], "Child=seq:C:501|Date of birth=date:2023-01-04:2023-12-27|Week of pregnancy=int:35:41", .08)
M("N.A. and n.a.", "Tax number", "pat:%##/###/#####", ["n.a.", "N.A."], "suppliers", .15)
M("spreadsheet error of a failed lookup", "Unit price", "amt:1.2:310", ["#N/A"], "orders", .1)
M("spreadsheet error of a failed lookup", "Customer group", "pick:Key account,Trade,Public sector,Private", ["#N/A"], "invoices", .08)
M("spreadsheet error of a division", "Margin %", "dec:4:48", ["#DIV/0!"], "Article=pat:A-%####|Month=date:2025-01-01:2025-06-30|Buyer=pick:Reid,Khan,Doyle", .07)
M("spreadsheet error of a broken reference", "Commission", "amt:20:1400", ["#REF!", "#VALUE!"], "invoices", .08)
M("NULL from a database", "closed_at", "rdate:2024-02-01:2025-06-30", ["NULL"], "ticket_id=seq::55012|priority=pick:low,normal,high|minutes=int:4:300", .3)
M("NULL from a database", "referral_code", "pat:@@@###", ["NULL", "null"], "orders2", .35)
M("(null) or [NULL] from a database tool", "phone_ext", "int:2001:7899", ["(null)", "[NULL]"], "hr", .15)
M("\\N from a database dump", "campaign", "pick:spring_sale,retargeting,brand_search,summer_launch", ["\\N"], "leads", .3)
M("NaN or None from a program", "temperature_c", "dec:11:34", ["NaN", "nan"], "sensor", .06)
M("NaN or None from a program", "industry", "pick:Construction,Healthcare,Education,Transport,Energy", ["None"], "crm", .15)
M("undefined from a web form", "utm_source", "pick:google,newsletter,linkedin,partner", ["undefined"], "leads", .2)
M("one hyphen", "Overtime pay", "amt:18:460", ["-"], "hr2", .35)
M("one hyphen", "Contact person", "name", ["-"], "suppliers", .15)
M("long dash", "Delivery date", "rdate:2025-02-10:2025-07-25", ["\u2014", "\u2013"], "Order ID=seq:SO-:48210|Order date=date:2025-01-03:2025-02-08|Quantity=int:1:24|Amount=amt:12:940", .15)
M("several hyphens", "Batch", "pat:B%#-####", ["--", "---"], "stock", .12)
M("question marks", "Year built", "int:1921:2019", ["?", "??"], "property", .08)
M("question marks", "Serial number", "pat:@@%#####@", ["???", "?"], "assets", .1)
M("unknown", "Cause of failure", "pick:Worn seal,Overheating,Operator error,Loose cable,Power cut", ["unknown", "Unknown"], "tickets", .15)
M("unknown", "Date of birth", "rdate:1938-01-01:2005-12-31", ["unknown"], "Patient no=seq:P-:77120|Admission date=date:2024-02-01:2024-10-30|Heart rate=int:54:112", .06)
M("not known in medical records", "Smoking pack years", "int:1:45", ["NK", "not known"], "patients", .15)
M("not available", "Email", "email", ["not available", "Not available"], "Customer no=seq:C:80010|Customer=name|Last order=rdate:2024-01-05:2025-05-30", .12)
M("not applicable", "Trailer plate", "pat:@@-%###", ["not applicable", "Not applicable"], "ship", .3)
M("not provided or not given", "Postcode", "pat:LS%# %@@", ["Not provided", "not given"], "donations", .12)
M("TBD or TBC", "Go-live date", "rdate:2025-06-02:2026-05-29", ["TBD", "TBC", "tbd"], "projects", .2)
M("TBD or TBC", "Room", "pat:B%##", ["tbc", "TBA"], "course", .12)
M("pending or to follow in an amount", "Final cost", "amt:90:14200", ["pending", "to follow"], "claims", .18)
M("-999 or -9999 in a measured value", "Soil moisture", "dec:8:46", ["-999", "-999.0"], "sensor", .05)
M("-999 or -9999 in a measured value", "Rainfall mm", "dec:0:38", ["-9999"], "Station=pick:Alder,Birch,Cedar,Hazel|Day=date:2024-10-01:2025-03-31|Wind km/h=int:0:74", .05)
M("999 in a small number", "Age", "int:18:91", ["999"], "survey", .06)
M("99 as answer code", "Q7 satisfaction", "int:1:5", ["99"], "survey", .1)
M("-1 for not known", "num_children", "int:0:4", ["-1"], "leads", .15)
M("zero as a year", "Year of construction", "int:1935:2021", ["0"], "claims", .08)
M("1900-01-01 as a date", "Last inspection", "rdate:2021-01-11:2025-06-13", ["1900-01-01"], "Asset tag=seq:AT-:60411|Purchase date=rdate:2015-01-12:2020-12-11|Purchase price=amt:80:3900", .12)
M("1970-01-01 as a date", "last_login", "rdate:2025-06-17:2025-08-31", ["1970-01-01"], "members", .15)
M("9999-12-31 as a date", "Leaving date", "rdate:2023-01-31:2025-08-31", ["9999-12-31"], "Employee ID=seq:E:10042|Employee=name|Hire date=rdate:2009-02-01:2022-11-15|Salary=int:28500:97000", .5)
M("a date of zeros", "shipped_on", "rdate:2025-03-01:2025-03-28", ["0000-00-00"], "orders2", .12)
M("a date of zeros", "Fälligkeit", "rdate:2024-12-02:2025-02-28", ["00.00.0000"], "de", .12, show=dmy("."))
M("a phone number of zeros", "Phone", "pat:(415) %##-####", ["(000) 000-0000", "000-000-0000"], "members", .12)
M("a code of zeros or nines", "Postal code", "pat:%####", ["00000", "99999"], "orders", .08)
M("a code of zeros or nines", "VAT ID", "pat:GB%########", ["GB000000000", "GB999999999"], "suppliers", .08)
M("an invented e-mail address", "E-mail", "email", ["none@none.com", "noemail@noemail.com", "na@na.com"], "Guest=name|Arrival=date:2025-05-01:2025-08-31|Nights=int:1:12", .12)
M("rows of x", "Passport no", "pat:%########", ["xxx", "XXXX"], "trips", .1)
M("a dot", "blood_loss_ml", "int:50:900", ["."], "patients", .12)
M("no data or missing", "Turnover 2023", "int:180000:9400000", ["no data", "missing"], "crm", .12, show=thousands)
M("(blank) from a pivot table", "Sales rep", "name", ["(blank)"], "orders", .1)
M("refused or no answer in a survey", "Monthly income", "int:900:7800", ["refused", "no answer", "prefer not to say"], "survey", .2)
M("not assigned", "Cost centre", "pick:CC-110,CC-120,CC-240,CC-310", ["Not assigned", "#"], "ap", .1)
M("German k.A. or unbekannt", "Telefon", "pat:0%## ######", ["k.A.", "unbekannt", "k. A."], "de_kunden", .15)
M("German words for no value", "Kündigungsdatum", "rdate:2024-01-31:2025-06-30", ["entfällt", "kein Datum"], "Personalnr=seq::5021|Mitarbeiter=name:de|Eintritt=rdate:2006-04-01:2023-10-02", .4, show=dmy("."))
M("French words for not known", "Téléphone", "pat:06 ## ## ## ##", ["non renseigné", "inconnu", "NC"], "fr", .15)
M("Spanish words for no data", "Precio", "amt:4:2600", ["s/d", "sin datos"], "Artículo=pat:AR-%###|Fecha=date:2024-02-01:2024-10-31|Unidades=int:1:90", .12, show=lambda t: thousands(t, ".", ",") + " €")
M("Italian or Portuguese words for not known", "Scadenza", "rdate:2025-01-31:2026-06-30", ["n.d.", "non disponibile"], "it", .12, show=dmy("/"))
M("Italian or Portuguese words for not known", "Profissão", "pick:Professor,Enfermeira,Motorista,Advogado,Eletricista", ["não informado", "desconhecido"], "pt", .15)
M("Dutch words for not known", "Contactpersoon", "name:nl", ["onbekend", "n.v.t."], "Leverancier=seq:LV:2010|Contract vanaf=rdate:2015-01-01:2024-12-01|Inkoop=amt:200:41000", .15)
M("several stand-ins in one column", "Expiry date", "rdate:2025-07-01:2027-12-31", ["N/A", "-", "unknown", "?"], "stock", .15, blank=.04)

# ================================================================ missing, correct
C = lambda *a, **k: correct("missing", *a, **k)
C("NA as code of Namibia", "NA is the ISO code of Namibia.", "Country code", ["ZA", "NA", "BW", "ZM", "MZ"], "ship", pair=("Country", {"ZA": "South Africa", "NA": "Namibia", "BW": "Botswana", "ZM": "Zambia", "MZ": "Mozambique"}))
C("NA as region North America", "The sales regions are NA, EMEA, APAC and LATAM.", "Region", ["EMEA", "NA", "APAC", "LATAM"], "crm")
C("Na for sodium", "Na is the symbol of sodium.", "Analyte", ["Na", "K", "Ca", "Mg", "Cl"], "Sample=seq:W:9001|Taken on=date:2025-01-08:2025-04-30|Result mg/l=dec:0.5:88", pair=("Analyte name", {"Na": "Sodium", "K": "Potassium", "Ca": "Calcium", "Mg": "Magnesium", "Cl": "Chloride"}))
C("None as level of damage", "None is the lowest of four levels.", "Damage", ["None", "Minor", "Moderate", "Severe"], "Inspection=seq:IN:4401|Inspected on=date:2025-01-09:2025-06-20|Vehicle=pat:@@%###|Odometer km=int:4100:98000")
C("no data as a mobile plan", "One of the plans on offer has calls only.", "Data plan", ["5 GB", "20 GB", "No data", "Unlimited"], "Contract=seq:MC:71120|Contract start=rdate:2022-01-03:2025-05-05|Minutes used=int:0:1400", pair=("Monthly price", {"5 GB": "14.99", "20 GB": "24.99", "No data": "6.99", "Unlimited": "39.99"}))
C("Null, Blank and Dash as names", "Null, Blank and Dash are family names; the mailbox of the same person confirms it.", "Surname", ["Weber", "Null", "Castellano", "Dash", "Novak", "Blank", "Ferreira"], "Staff no=seq::8810|Date hired=rdate:2010-03-01:2024-09-02|Grade=int:3:11", n=52, pair=("Mailbox", {"Weber": "weber@firma.example", "Null": "null@firma.example", "Castellano": "castellano@firma.example", "Dash": "dash@firma.example", "Novak": "novak@firma.example", "Blank": "blank@firma.example", "Ferreira": "ferreira@firma.example"}))
FILMS = {"Unknown": "2011", "Missing": "1982", "Nobody": "2021", "Gravity": "2013", "Arrival": "2016", "Heat": "1995", "Taken": "2008"}
C("film titles Unknown, Missing and Nobody", "Titles of real films, with their year.", "Film", list(FILMS), "Rental=seq:RN:66010|Rented on=date:2024-01-05:2024-12-22|Price=pick:2.99,3.99,4.99", pair=("Released", FILMS))
C("airport code NAN", "NAN is the airport of Nadi in Fiji.", "Destination", ["SYD", "AKL", "NAN", "BNE", "HNL"], "Ticket=seq::618800421|Flight date=date:2025-02-01:2025-07-31|Fare=amt:140:1900", pair=("Destination city", {"SYD": "Sydney", "AKL": "Auckland", "NAN": "Nadi", "BNE": "Brisbane", "HNL": "Honolulu"}))
C("baby milk called NAN", "NAN is a brand of baby milk.", "Article name", ["NAN Pro 1", "NAN Pro 2", "Aptamil 1", "Hipp Combiotik 2"], "orders")
C("zero discounts", "0 means that there was no discount.", "Discount %", ["0", "5", "10", "15", "20"], "orders", w=[60, 12, 16, 6, 6])
C("open balance of 0.00", "Paid accounts have a balance of zero.", "Open balance", ["0.00", "125.40", "88.15", "1420.00", "310.75", "42.90", "967.30"], "Account=seq:D:40118|Last statement=date:2025-01-31:2025-03-31|Credit limit=pick:1000,2500,5000", w=[60, 7, 7, 7, 7, 6, 6])
C("winter temperatures around -1 and -9", "Ordinary temperatures of a cold month.", "Min temperature C", "int:-14:4", "Station=pick:Harbour,Hilltop,Airfield|Day=date:2025-01-01:2025-02-28|Snow cm=int:0:46")
C("prices of 999", "A usual price just under 1000.", "List price", ["999.00", "499.00", "799.00", "1299.00", "249.00", "1999.00"], "Article no=pat:TV-%####|Added on=rdate:2023-02-01:2025-04-30|Stock=int:0:85")
C("water depth near -999", "Depths between -940 and -1060 m; -999 lies in the middle.", "Depth m", [str(-(960 + i)) for i in range(80)], "Dive point=seq:DP:1|Water temp C=dec:3.1:5.2|Salinity=dec:34.1:35.2", order=True, n=80)
C("ages in a home for the elderly", "The residents are 84 to 103 years old, and 99 is one of the ages.", "Age", "int:84:103", "Resident=seq:RS:101|Moved in=rdate:2016-02-01:2025-03-17|Care level=int:1:5")
C("running numbers past 9999", "A number range that runs from 9950 past 9999 and 10000.", "Receipt no", [str(9950 + i) for i in range(90)], "Till=pick:1,2,3|Date=date:2025-03-03:2025-03-15|Amount=amt:2:140", order=True, n=90)


def months(y1, y2):
    return [f"{y}-{m:02d}-01" for y in range(y1, y2) for m in range(1, 13)]


C("monthly series through 1900", "One row for every month from 1896 to 1904, so 1900-01-01 belongs there.", "Month", months(1896, 1905), "Row=seq::1|Wheat price=amt:20:48|Bushels traded=int:4000:61000", order=True, n=108)
C("monthly series through 1970", "One row for every month from 1966 to 1974, so 1970-01-01 belongs there.", "Month", months(1966, 1975), "Row=seq::1|Car registrations=int:21000:98000|Petrol price=amt:0.3:0.6", order=True, n=108)
C("houses built in 1900", "Old houses of 1880 to 1925, and 1900 is one of the years.", "Built in", "int:1880:1925", "property")
C("scores of 99 and 100", "Results of a test with 100 points.", "Points", "int:71:100", "course")
C("postal codes with zeros at the start", "Codes of the Rome area start with 00.", "CAP", ["00184", "00118", "00199", "00042", "00053", "00010"], "it")
C("sizes with many X", "XXL and XXXL are sizes.", "Size", ["L", "XL", "XXL", "XXXL", "M"], "stock")
C("the brand No Name", "No Name is a brand of a Canadian supermarket chain.", "Brand", ["President's Choice", "No Name", "Kraft", "Heinz", "Maple Leaf"], "orders")
C("room numbers with 1234", "Rooms 1201 to 1245 on one floor.", "Room", "int:1201:1245", "booking")
C("suspense account 9999", "The chart of accounts has 9999 as its clearing account, with a name.", "Account", ["4000", "4400", "6100", "6800", "9999"], "Entry=seq:JE:120441|Entry date=date:2025-01-02:2025-03-31|Amount=amt:15:6200", pair=("Account name", {"4000": "Revenue", "4400": "Services", "6100": "Wages", "6800": "Office costs", "9999": "Clearing account"}))
C("status Pending", "Pending is a step of the payment, not a gap.", "Payment status", ["Settled", "Pending", "Declined", "Refunded"], "orders2")
C("blank as a product", "Blank keys and blank labels are goods.", "Item", ["Key blank", "Blank label roll", "Padlock", "Key ring", "Door closer"], "stock")
C("score 0 to 10", "0 is the worst mark a customer can give.", "How likely to recommend (0-10)", "int:0:10", "survey")
C("goal difference with -1 and -9", "Goals scored less goals conceded.", "Goal difference", "int:-9:9", "Match=seq:LG:301|Played on=date:2024-08-17:2025-05-18|Spectators=int:900:27500")
C("places called Nothing and Why", "Nothing and Why are places in Arizona, with their county.", "Town", ["Kingman", "Nothing", "Why", "Ajo", "Bagdad"], "Delivery=seq:DL:7001|Delivered on=date:2024-02-05:2024-11-22|Parcels=int:1:18", pair=("County", {"Kingman": "Mohave", "Nothing": "Mohave", "Why": "Pima", "Ajo": "Pima", "Bagdad": "Yavapai"}))


# ================================================================ output
def main():
    with open("cases.json", "w", encoding="utf-8", newline="\n") as f:
        f.write("[\n" + ",\n".join(json.dumps(c, ensure_ascii=False) for c in CASES) + "\n]\n")
    out = ["# Forms in this set", ""]
    for g in ("words", "yes_no", "missing"):
        for k in ("defect", "correct"):
            forms = Counter(c["form"] for c in CASES if c["group"] == g and c["kind"] == k)
            out += [f"## {g}, {k}: {sum(forms.values())} cases, {len(forms)} forms", ""]
            for f_, n in forms.items():
                out.append(f"- {f_}: {n}" + (f". Correct because: {WHY[g, f_]}" if k == "correct" else ""))
            out.append("")
    with open("forms.md", "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(out))


main()

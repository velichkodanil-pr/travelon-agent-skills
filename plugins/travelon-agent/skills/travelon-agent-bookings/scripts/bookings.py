#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Мої заявки Travelon: читання заявок вашої агенції за персональним посиланням.

Тільки стандартна бібліотека Python 3. Ключ береться з посилання:
  --link 'https://travelon.to/book/report/xml/<КЛЮЧ>'   або змінна середовища TRAVELON_LINK
(можна дати і сам ключ). Скрипт НІКОЛИ не друкує ключ і посилання на документи.
Паспортні дані й ІПН туристів у вихід не потрапляють.

Команди (дати: YYYY-MM-DD, DD.MM.YYYY, today, tomorrow, +7, -3):
  order N                       одна заявка за номером (будь-який статус)
  arrivals FROM TO              заїзди в період (усі статуси; --hide-cancelled)
  created FROM TO               заявки, створені в період (за замовчуванням лише підтверджені;
                                  --status all|cancelled|confirmed)
  cancelled FROM TO             заявки, анульовані в період, з причиною
  unpaid FROM TO                заявки із заїздом у період, де є борг
  pending FROM TO               непідтверджені (статуси 1, 4, 6); --by created|entry
  find ПРІЗВИЩЕ [--from --to]   пошук за прізвищем туриста (за замовчуванням створені за 180 днів)
  docs N [--save ПАПКА]         які документи готові; --save завантажує файли в папку
  check                         перевірка доступу: рахує заявки за останні 60 днів

Додатково: --json (повний стислий вихід у JSON замість таблиці).
"""
import argparse
import concurrent.futures as cf
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://travelon.to/book/report/json"
UA = "travelon-agent-skill/1.0"
TIMEOUT = 110
RETRY_CODES = {502, 503, 504, 524}
MAX_WINDOWS = 120

STATUS_UA = {
    "In Work": "В роботі",
    "Confirmed": "Підтверджено",
    "Confirmed Print": "Підтверджено",
    "Not Confirmed": "Не підтверджено",
    "Canceled": "Анульовано",
    "Cancelled": "Анульовано",
    "Accepted For Processing": "Нове бронювання",
}

_secret = {"key": ""}


# ----------------------------------------------------------------- безпека

def mask(text):
    """Прибирає ключ і токени з будь-якого тексту, який може потрапити у вивід."""
    s = str(text)
    k = _secret["key"]
    if k:
        s = s.replace(k, "***")
        s = s.replace(urllib.parse.quote(k, safe=""), "***")
    s = re.sub(r"((?:access_)?token=)[^&\s'\"<>]+", r"\1***", s, flags=re.I)
    s = re.sub(r"(/book/report/(?:xml|json)/)[^/?#\s'\"]+", r"\1***", s)
    return s


class Fail(Exception):
    pass


def extract_key(link):
    link = (link or "").strip().strip("'\"")
    if not link:
        raise Fail("Не вказано посилання на заявки. Дайте --link '<посилання>' або задайте TRAVELON_LINK.")
    m = re.search(r"/book/report/(?:xml|json)/([^/?#\s]+)", link)
    if m:
        return urllib.parse.unquote(m.group(1))
    if "/" in link or "://" in link:
        raise Fail("Посилання не схоже на персональне посилання на заявки "
                   "(очікую https://travelon.to/book/report/xml/<КЛЮЧ>).")
    return link


# ----------------------------------------------------------------- дати

def parse_date(s):
    s = str(s).strip().lower()
    today = dt.date.today()
    if s in ("today", "сьогодні"):
        return today
    if s in ("tomorrow", "завтра"):
        return today + dt.timedelta(days=1)
    if re.fullmatch(r"[+-]\d+", s):
        return today + dt.timedelta(days=int(s))
    m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.(\d{4})", s)
    if m:
        return dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    raise Fail("Не розумію дату %r. Приклади: 2026-12-20, 20.12.2026, today, +7." % s)


def parse_ddmmyyyy(s):
    try:
        return dt.datetime.strptime(str(s).strip(), "%d.%m.%Y").date()
    except (ValueError, TypeError):
        return None


def windows(d0, d1, step):
    """Послідовні вікна [a, b] включно, не довші за step днів."""
    if d1 < d0:
        raise Fail("Кінець періоду раніше за початок.")
    out, c = [], d0
    while c <= d1:
        e = min(c + dt.timedelta(days=step - 1), d1)
        out.append((c, e))
        c = e + dt.timedelta(days=1)
    if len(out) > MAX_WINDOWS:
        raise Fail("Період задовгий (%d запитів). Звузьте його або розділіть на частини." % len(out))
    return out


# ----------------------------------------------------------------- мережа

def http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        raise HttpErr(e.code)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise HttpErr(0, mask(getattr(e, "reason", e)))


class HttpErr(Exception):
    def __init__(self, code, note=""):
        Exception.__init__(self, code)
        self.code, self.note = code, note


def build_url(path="", filters=None, extra=None):
    url = "%s/%s" % (BASE, urllib.parse.quote(_secret["key"], safe=""))
    if path:
        url += "/" + path.strip("/")
    q = {}
    for k, v in (filters or {}).items():
        q["filter[%s]" % k] = v
    q.update(extra or {})
    if q:
        url += "?" + urllib.parse.urlencode(q, safe="[],")
    return url


def explain(err):
    c = err.code
    if c == 403:
        return ("Доступ до travelon.to заблоковано (403). У claude.ai відкрийте Settings → Capabilities: "
                "увімкніть «Code execution and file creation» і «Allow network egress», а в "
                "«Additional allowed domains» додайте travelon.to. Якщо все вже є — перевірте посилання.")
    if c == 404:
        return "Сторінку не знайдено (404). Перевірте, що посилання скопійоване повністю."
    if c == 401:
        return "Доступ заборонено (401). Перевірте посилання або зверніться до куратора Travelon."
    if c == 0:
        return "Немає зв'язку з travelon.to (%s). Перевірте мережу й список дозволених доменів." % (err.note or "помилка мережі")
    if c in RETRY_CODES:
        return "Сервер Travelon не встиг відповісти (%d). Зменште період і повторіть." % c
    return "Сервер відповів помилкою %d." % c


def fetch_one(path="", filters=None, extra=None, retries=2):
    url = build_url(path, filters, extra)
    last = None
    for i in range(retries + 1):
        try:
            body = http_get(url)
            break
        except HttpErr as e:
            last = e
            if e.code in RETRY_CODES or e.code == 0:
                if e.code == 524:
                    raise last
                time.sleep(2 * (i + 1))
                continue
            raise
    else:
        raise last
    text = body.decode("utf-8", "replace").strip()
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        raise Fail("Travelon повернув не JSON (схоже на сторінку блокування). Перевірте мережеві налаштування "
                   "Claude: travelon.to має бути в «Additional allowed domains».")
    if isinstance(data, dict):
        data = data.get("orders") or []
    return data if isinstance(data, list) else []


def fetch_window(a, b, make, depth=0):
    """make(a, b) -> (path, filters, extra). Якщо вікно завелике — ділить навпіл."""
    path, filters, extra = make(a, b)
    try:
        return fetch_one(path, filters, extra)
    except HttpErr as e:
        if e.code in RETRY_CODES and b > a and depth < 6:
            mid = a + (b - a) // 2
            return (fetch_window(a, mid, make, depth + 1) +
                    fetch_window(mid + dt.timedelta(days=1), b, make, depth + 1))
        raise Fail(explain(e))


def fetch_many(wins, make):
    by_id, empties = {}, 0
    with cf.ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(fetch_window, a, b, make) for a, b in wins]
        for f in futs:
            try:
                rows = f.result()
            except HttpErr as e:
                raise Fail(explain(e))
            if not rows:
                empties += 1
            for o in rows:
                oid = o.get("id") or o.get("order")
                by_id[oid] = o
    return list(by_id.values()), empties


# ----------------------------------------------------------------- розбір заявки

def g(obj, *path):
    cur = obj
    for k in path:
        if isinstance(cur, list):
            cur = cur[0] if cur else None
        if not isinstance(cur, dict):
            return None
        for kk in (k, k.replace("-", "_"), k.replace("_", "-")):
            if kk in cur:
                cur = cur[kk]
                break
        else:
            return None
    return cur


def as_list(v):
    if v is None or v == "":
        return []
    return v if isinstance(v, list) else [v]


def children(node, child):
    """Повторювані елементи: у JSON це одразу список, у XML-подібній структурі — {child: [...]}."""
    if isinstance(node, dict):
        for k in (child, child.replace("_", "-")):
            if k in node:
                return [x for x in as_list(node[k]) if isinstance(x, dict)]
        return [node] if node else []
    return [x for x in as_list(node) if isinstance(x, dict)]


def num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def clean(v):
    if v is None:
        return None
    s = str(v).strip()
    return s or None


def flight_no(seria, nr):
    """Номер рейсу з двох полів. Якщо в номері є назва типу літака — лишає хвіст із цифр."""
    seria, nr = clean(seria) or "", clean(nr) or ""
    if not nr:
        return None
    if not re.fullmatch(r"\d{1,5}", nr):
        m = re.search(r"(\d{2,5})\s*$", nr)
        if m:
            nr = m.group(1)
    if not seria or nr.upper().startswith(seria.upper()):
        return nr
    return "%s %s" % (seria.replace(" ", ""), nr)


def summarize(o):
    """Стисла картка заявки без паспортів, ІПН і внутрішніх фінансових полів."""
    st = clean(g(o, "status")) or "?"
    hotel = g(o, "hotel") or {}
    tr = g(o, "transport") or {}
    ins = g(o, "insurance") or {}
    trf = g(o, "transfer") or {}
    tourists = []
    for c in children(g(o, "customers"), "customer"):
        nm = " ".join(x for x in (clean(g(c, "surname")), clean(g(c, "name"))) if x)
        if nm:
            tourists.append(nm)
    fees = []
    for f in children(g(o, "costs", "fees"), "fee"):
        fees.append({
            "date": clean(g(f, "date_paid")),
            "sum": num(g(f, "amount") if g(f, "amount") is not None else g(f, "sum")),
            "currency": clean(g(f, "valute")) or clean(g(o, "valute")),
            "paid": g(f, "is_paid") in (True, "true", 1, "1"),
        })
    debt = g(o, "costs", "debt_agency_in_currency")
    if debt is None:
        debt = g(o, "costs", "amount_of_debt")
    out = {
        "id": g(o, "id"),
        "status": STATUS_UA.get(st, st),
        "created": clean(g(o, "create_date")),
        "currency": clean(g(o, "valute")),
        "tourists": tourists,
        "debt": round(num(debt), 2),
        "paid_total": round(sum(f["sum"] for f in fees if f["paid"]), 2),
        "payments": fees,
    }
    if g(o, "order") not in (None, g(o, "id")):
        out["order_number"] = g(o, "order")
    if clean(g(o, "comment")):
        out["agent_comment"] = clean(g(o, "comment"))
    if hotel and (clean(g(hotel, "hotel_name")) or g(hotel, "included") in (True, "true")):
        out["hotel"] = {
            "name": clean(g(hotel, "hotel_name")), "stars": clean(g(hotel, "category")),
            "room": clean(g(hotel, "room")), "board": clean(g(hotel, "board")),
            "placement": clean(g(hotel, "placement")),
            "country": clean(g(hotel, "country")), "region": clean(g(hotel, "region_name")),
            "city": clean(g(hotel, "city_name")),
            "from": clean(g(hotel, "from_date")), "to": clean(g(hotel, "to_date")),
            "nights": g(hotel, "nights"), "booking_no": clean(g(hotel, "provider_order")),
        }
    if tr and (g(tr, "included_depart") in (True, "true") or g(tr, "included_retur") in (True, "true")
               or clean(g(tr, "depart_charter_nr"))):
        out["transport"] = {
            "kind": clean(g(tr, "terminal_type")),
            "from_terminal": clean(g(tr, "terminal_depart")), "to_terminal": clean(g(tr, "terminal_retur")),
            "outbound": {
                "flight": flight_no(g(tr, "depart_charter_seria"), g(tr, "depart_charter_nr")),
                "date": clean(g(tr, "depart_departure_date")), "time": clean(g(tr, "depart_time")),
                "arrival_date": clean(g(tr, "depart_arrival_date")), "arrival_time": clean(g(tr, "depart_arrival_time")),
            },
            "return": {
                "flight": flight_no(g(tr, "retur_charter_seria"), g(tr, "retur_charter_nr")),
                "date": clean(g(tr, "retur_departure_date")), "time": clean(g(tr, "retur_time")),
                "arrival_date": clean(g(tr, "retur_arrival_date")), "arrival_time": clean(g(tr, "retur_arrival_time")),
            },
            "booking_no": clean(g(tr, "provider_order")),
        }
    if trf and (g(trf, "included") in (True, "true") or g(trf, "depart_included") in (True, "true")):
        out["transfer"] = {
            "outbound": g(trf, "depart_included") in (True, "true"), "outbound_type": clean(g(trf, "depart_type")),
            "outbound_date": clean(g(trf, "depart_date")),
            "return": g(trf, "retur_included") in (True, "true"), "return_type": clean(g(trf, "retur_type")),
            "return_date": clean(g(trf, "retur_date")),
        }
    if ins and (g(ins, "included") in (True, "true") or clean(g(ins, "policy_nr"))):
        out["insurance"] = {
            "from": clean(g(ins, "from_date")), "to": clean(g(ins, "to_date")),
            "sum": clean(g(ins, "insurance_sum")), "policy": clean(g(ins, "policy_nr")),
        }
    if st in ("Canceled", "Cancelled"):
        out["cancel"] = {
            "date": clean(g(o, "cancellation_date")), "by": clean(g(o, "cancelled_by")),
            "reason": clean(g(o, "cancel_reason", "reason")),
            "agent_request": clean(g(o, "cancel_reason", "text")),
        }
    if clean(g(o, "rebooked_from")):
        out["rebooked_from"] = clean(g(o, "rebooked_from"))
    if clean(g(o, "rebooked_to")):
        out["rebooked_to"] = clean(g(o, "rebooked_to"))
    return out


def entry_date(card):
    """Дата заїзду: готель, інакше виліт."""
    h = card.get("hotel") or {}
    return parse_ddmmyyyy(h.get("from")) or parse_ddmmyyyy(((card.get("transport") or {}).get("outbound") or {}).get("date"))


# ----------------------------------------------------------------- документи

DOC_LABEL = {
    "invoice": "Рахунок", "invoices": "Рахунок", "confirmation": "Підтвердження",
    "voucher": "Ваучер", "insurance": "Страховка", "passenger": "Список пасажирів",
    "ticket": "Квиток", "tickets": "Квиток", "attached_file": "Файл/пам'ятка",
    "attached_files": "Файл/пам'ятка", "attached-file": "Файл/пам'ятка", "attached-files": "Файл/пам'ятка",
}


def collect_docs(node, label=None, out=None):
    out = [] if out is None else out
    if isinstance(node, str):
        if node.startswith("http"):
            out.append({"label": DOC_LABEL.get(label, label or "Документ"), "title": None, "url": node})
    elif isinstance(node, list):
        for x in node:
            collect_docs(x, label, out)
    elif isinstance(node, dict):
        if isinstance(node.get("url"), str) and node["url"].startswith("http"):
            out.append({"label": DOC_LABEL.get(label, label or "Документ"),
                        "title": clean(node.get("title")), "url": node["url"]})
        else:
            for k, v in node.items():
                collect_docs(v, k if k in DOC_LABEL else (label or k), out)
    return out


def safe_name(s):
    s = re.sub(r"[^\w.\- ]+", "_", str(s), flags=re.U).strip(" ._")
    return s[:80] or "doc"


# ----------------------------------------------------------------- вивід

def fmt_money(v, cur):
    return ("%.2f %s" % (v, cur or "")).strip()


def short_row(c):
    h = c.get("hotel") or {}
    t = c.get("tourists") or []
    who = (t[0] + (" (+%d)" % (len(t) - 1) if len(t) > 1 else "")) if t else "—"
    dates = "%s–%s" % (h.get("from") or "?", h.get("to") or "?") if h else "—"
    return [str(c.get("id")), c.get("status") or "", c.get("created") or "", dates,
            (h.get("name") or "—") + (" " + h["stars"] if h.get("stars") else ""), who,
            fmt_money(c["debt"], c.get("currency")) if c.get("debt") else "0"]


def print_table(cards, extra_col=None):
    head = ["№", "Статус", "Створена", "Проживання", "Готель", "Туристи", "Борг"]
    rows = [short_row(c) for c in cards]
    if extra_col:
        head.append(extra_col[0])
        for r, c in zip(rows, cards):
            r.append(extra_col[1](c))
    print("| " + " | ".join(head) + " |")
    print("|" + "|".join(["---"] * len(head)) + "|")
    for r in rows:
        print("| " + " | ".join(x.replace("|", "/") for x in r) + " |")
    print("\nЗаявок: %d" % len(cards))


def print_card(c):
    print("Заявка %s — %s (створена %s)" % (c["id"], c["status"], c.get("created") or "?"))
    if c.get("order_number"):
        print("Внутрішній номер: %s" % c["order_number"])
    print("Туристи: %s" % (", ".join(c["tourists"]) or "—"))
    h = c.get("hotel")
    if h:
        print("Готель: %s %s, %s, %s" % (h["name"] or "—", h.get("stars") or "", h.get("city") or h.get("region") or "", h.get("country") or ""))
        print("  Проживання: %s – %s, ночей: %s; номер: %s; харчування: %s; розміщення: %s"
              % (h.get("from"), h.get("to"), h.get("nights"), h.get("room"), h.get("board"), h.get("placement")))
        if h.get("booking_no"):
            print("  Номер броні: %s" % h["booking_no"])
    t = c.get("transport")
    if t:
        o, r = t["outbound"], t["return"]
        print("Транспорт (%s) %s → %s" % (t.get("kind") or "?", t.get("from_terminal") or "?", t.get("to_terminal") or "?"))
        print("  Туди:   рейс %s, %s %s%s" % (o["flight"] or "—", o["date"] or "?", o["time"] or "?",
              (", прибуття %s %s" % (o["arrival_date"] or "", o["arrival_time"])) if o.get("arrival_time") else ""))
        print("  Назад:  рейс %s, %s %s%s" % (r["flight"] or "—", r["date"] or "?", r["time"] or "?",
              (", прибуття %s %s" % (r["arrival_date"] or "", r["arrival_time"])) if r.get("arrival_time") else ""))
        if t.get("booking_no"):
            print("  Номер броні/PNR: %s" % t["booking_no"])
    f = c.get("transfer")
    if f:
        print("Трансфер: туди %s %s %s; назад %s %s %s" % (
            "так" if f["outbound"] else "ні", f.get("outbound_type") or "", f.get("outbound_date") or "",
            "так" if f["return"] else "ні", f.get("return_type") or "", f.get("return_date") or ""))
    i = c.get("insurance")
    if i:
        print("Страховка: %s – %s, сума %s, поліс %s" % (i["from"], i["to"], i["sum"] or "—", i["policy"] or "ще не видано"))
    print("Оплачено: %s; борг: %s" % (fmt_money(c["paid_total"], c["currency"]), fmt_money(c["debt"], c["currency"])))
    for p in c["payments"]:
        print("  - %s: %s%s" % (p["date"] or "дата не вказана", fmt_money(p["sum"], p["currency"]), "" if p["paid"] else " (не підтверджено)"))
    x = c.get("cancel")
    if x:
        print("Анульовано %s; хто: %s; причина: %s" % (x["date"] or "?", x["by"] or "?", x["reason"] or "не вказана"))
    if c.get("rebooked_from"):
        print("Перебронювання із заявки %s" % c["rebooked_from"])
    if c.get("rebooked_to"):
        print("Перебронювано в заявку %s" % c["rebooked_to"])
    if c.get("agent_comment"):
        print("Коментар агента: %s" % c["agent_comment"])


def emit(cards, args, extra_col=None, empty_hint=True):
    cards.sort(key=lambda c: (entry_date(c) or dt.date.max, str(c.get("id"))))
    if args.json:
        print(json.dumps(cards, ensure_ascii=False, indent=1))
        return
    if not cards:
        print("0 заявок за цими умовами.")
        if empty_hint:
            print("Увага: порожня відповідь означає або «заявок немає», або «немає доступу / невірний ключ». "
                  "Перевірте командою `check` — вона бере період, де заявки точно є.")
        return
    print_table(cards, extra_col)


# ----------------------------------------------------------------- команди

def need_number(n):
    if not re.fullmatch(r"\d{1,9}", str(n).strip()):
        raise Fail("Номер заявки має бути числом, наприклад <номер>.")
    return str(int(n))


def cmd_order(a):
    rows = fetch_window(dt.date.today(), dt.date.today(), lambda x, y: (need_number(a.n), {}, {}))
    if not rows:
        print("Заявку %s не знайдено. Вона може належати іншій агенції, або посилання не діє." % a.n)
        return 1
    cards = [summarize(o) for o in rows]
    if a.json:
        print(json.dumps(cards[0], ensure_ascii=False, indent=1))
    else:
        print_card(cards[0])
    return 0


def cmd_arrivals(a):
    d0, d1 = parse_date(a.date_from), parse_date(a.date_to)

    def make(x, y):
        return "", {"from_entry": x.isoformat(), "to_entry": y.isoformat(), "status_id": "all", "archive": 1}, {}
    rows, _ = fetch_many(windows(d0, d1, 7), make)
    cards = [summarize(o) for o in rows]
    if a.hide_cancelled:
        cards = [c for c in cards if c["status"] != "Анульовано"]
    emit(cards, a)
    return 0


def cmd_created(a):
    d0, d1 = parse_date(a.date_from), parse_date(a.date_to)
    seg = {"confirmed": "", "all": "all", "cancelled": "cancelled"}[a.status]
    one = dt.timedelta(days=1)

    def make(x, y):
        return "%s/%s/%s" % (x.isoformat(), y.isoformat(), seg), {}, {}
    rows, _ = fetch_many(windows(d0 - one, d1 + one, 3), make)
    cards = []
    for o in rows:
        cd = parse_ddmmyyyy(g(o, "create_date"))
        if cd and d0 <= cd <= d1:
            cards.append(summarize(o))
    if a.status == "confirmed" and not a.json:
        print("(показано лише підтверджені; усі статуси — --status all)")
    emit(cards, a)
    return 0


def cmd_cancelled(a):
    d0, d1 = parse_date(a.date_from), parse_date(a.date_to)
    one = dt.timedelta(days=1)

    def make(x, y):
        return "%s/%s/cancelled/1" % (x.isoformat(), y.isoformat()), {}, {}
    rows, _ = fetch_many(windows(d0 - one, d1 + one, 3), make)
    cards = []
    for o in rows:
        cd = parse_ddmmyyyy(g(o, "cancellation_date")) or parse_ddmmyyyy(g(o, "update_date"))
        if cd and d0 <= cd <= d1:
            cards.append(summarize(o))
    emit(cards, a, extra_col=("Причина", lambda c: "%s%s" % ((c.get("cancel") or {}).get("reason") or "не вказана",
         " (%s)" % c["cancel"]["by"] if (c.get("cancel") or {}).get("by") else "")))
    return 0


def cmd_unpaid(a):
    d0, d1 = parse_date(a.date_from), parse_date(a.date_to)
    found = {}
    for ps in ("no_payment", "low_payment", "prepaid"):
        def make(x, y, ps=ps):
            return "", {"from_entry": x.isoformat(), "to_entry": y.isoformat(), "payment_status": ps,
                        "status_ids": "1,2,3,4,6", "archive": 1}, {}
        rows, _ = fetch_many(windows(d0, d1, 7), make)
        for o in rows:
            found[g(o, "id")] = o
    cards = [summarize(o) for o in found.values()]
    cards = [c for c in cards if c["debt"] > 0.005]
    total = {}
    for c in cards:
        total[c["currency"]] = total.get(c["currency"], 0.0) + c["debt"]
    emit(cards, a)
    if cards and not a.json:
        print("Разом боргу: " + "; ".join(fmt_money(v, k) for k, v in total.items()))
    return 0


def cmd_pending(a):
    d0, d1 = parse_date(a.date_from), parse_date(a.date_to)
    k0, k1 = ("from_entry", "to_entry") if a.by == "entry" else ("from_order", "to_order")

    def make(x, y):
        return "", {k0: x.isoformat(), k1: y.isoformat(), "status_ids": "1,4,6", "archive": 1}, {}
    rows, _ = fetch_many(windows(d0, d1, 7), make)
    emit([summarize(o) for o in rows], a)
    return 0


def cmd_find(a):
    d1 = parse_date(a.date_to) if a.date_to else dt.date.today()
    d0 = parse_date(a.date_from) if a.date_from else d1 - dt.timedelta(days=180)
    k0, k1 = ("from_entry", "to_entry") if a.by == "entry" else ("from_order", "to_order")

    def make(x, y):
        return "", {"search": a.surname, "search_object": "tourist_name", "status_id": "all",
                    "archive": 1, k0: x.isoformat(), k1: y.isoformat()}, {}
    rows, _ = fetch_many(windows(d0, d1, 90), make)
    if not rows and not a.json:
        print("За прізвищем %r у період %s – %s нічого немає. Спробуйте латиницею/кирилицею, "
              "частину прізвища або ширший період (--from, --to)." % (a.surname, d0, d1))
        return 1
    emit([summarize(o) for o in rows], a)
    return 0


def cmd_docs(a):
    rows = fetch_window(dt.date.today(), dt.date.today(), lambda x, y: (need_number(a.n), {}, {}))
    if not rows:
        print("Заявку %s не знайдено." % a.n)
        return 1
    docs = collect_docs(g(rows[0], "documents") or {})
    seen, uniq = set(), []
    for d in docs:
        if d["url"] not in seen:
            seen.add(d["url"])
            uniq.append(d)
    if a.json:
        print(json.dumps([{"label": d["label"], "title": d["title"]} for d in uniq], ensure_ascii=False, indent=1))
    elif not uniq:
        print("Заявка %s: готових документів поки немає. Посилання з'являються, коли документ "
              "сформовано в travelon.to (рахунок, підтвердження, ваучер, квитки, страховка)." % a.n)
    else:
        print("Заявка %s — готові документи:" % a.n)
        for i, d in enumerate(uniq, 1):
            print("  %d. %s%s" % (i, d["label"], (" — " + d["title"]) if d["title"] else ""))
    if a.save and uniq:
        os.makedirs(a.save, exist_ok=True)
        for i, d in enumerate(uniq, 1):
            try:
                req = urllib.request.Request(d["url"], headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                    data = r.read()
                    ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            except Exception as e:  # noqa: BLE001
                print("  не вдалося завантажити документ %d: %s" % (i, mask(getattr(e, "code", "помилка мережі"))))
                continue
            ext = {"application/pdf": ".pdf", "image/jpeg": ".jpg", "image/png": ".png",
                   "text/html": ".html"}.get(ctype, ".pdf" if data[:4] == b"%PDF" else ".bin")
            name = "%s_%s_%d%s" % (a.n, safe_name(d["title"] or d["label"]), i, ext)
            path = os.path.join(a.save, name)
            with open(path, "wb") as fh:
                fh.write(data)
            print("  збережено: %s" % path)
    return 0


def cmd_check(a):
    d1 = dt.date.today()
    d0 = d1 - dt.timedelta(days=60)

    def make(x, y):
        return "%s/%s/all" % (x.isoformat(), y.isoformat()), {}, {}
    rows, _ = fetch_many(windows(d0, d1, 3), make)
    if rows:
        print("Доступ працює: за останні 60 днів створено заявок — %d." % len(rows))
        return 0
    print("За останні 60 днів заявок немає. Якщо ви точно бронювали — ключ невірний або функція "
          "не ввімкнена для вашої агенції: напишіть своєму куратору Travelon.")
    return 1


# ----------------------------------------------------------------- CLI

def build_parser():
    p = argparse.ArgumentParser(
        prog="bookings.py", description="Заявки вашої агенції в Travelon (лише читання).",
        epilog="Ключ: --link або змінна TRAVELON_LINK. Скрипт не друкує ключ і посилання на документи.")
    p.add_argument("--link", help="персональне посилання на заявки або сам ключ (інакше — TRAVELON_LINK)")
    sub = p.add_subparsers(dest="cmd")

    def common(sp):
        sp.add_argument("--json", action="store_true", help="вивід у JSON")
        sp.add_argument("--link", default=argparse.SUPPRESS, help=argparse.SUPPRESS)

    s = sub.add_parser("order", help="одна заявка за номером"); s.add_argument("n"); common(s)
    s = sub.add_parser("arrivals", help="заїзди в період (усі статуси)")
    s.add_argument("date_from"); s.add_argument("date_to"); s.add_argument("--hide-cancelled", action="store_true"); common(s)
    s = sub.add_parser("created", help="заявки, створені в період")
    s.add_argument("date_from"); s.add_argument("date_to")
    s.add_argument("--status", choices=["confirmed", "all", "cancelled"], default="confirmed"); common(s)
    s = sub.add_parser("cancelled", help="заявки, анульовані в період, і причини")
    s.add_argument("date_from"); s.add_argument("date_to"); common(s)
    s = sub.add_parser("unpaid", help="заявки із заїздом у період, де є борг")
    s.add_argument("date_from"); s.add_argument("date_to"); common(s)
    s = sub.add_parser("pending", help="непідтверджені заявки (статуси 1, 4, 6)")
    s.add_argument("date_from"); s.add_argument("date_to")
    s.add_argument("--by", choices=["created", "entry"], default="created", help="період за датою створення або заїзду"); common(s)
    s = sub.add_parser("find", help="пошук за прізвищем туриста")
    s.add_argument("surname"); s.add_argument("--from", dest="date_from"); s.add_argument("--to", dest="date_to")
    s.add_argument("--by", choices=["created", "entry"], default="created", help="період за датою створення або заїзду"); common(s)
    s = sub.add_parser("docs", help="які документи готові (і завантажити їх)")
    s.add_argument("n"); s.add_argument("--save", metavar="ПАПКА", help="завантажити файли в цю папку"); common(s)
    s = sub.add_parser("check", help="перевірити доступ"); common(s)
    return p


def main(argv=None):
    p = build_parser()
    a = p.parse_args(argv)
    if not a.cmd:
        p.print_help()
        return 2
    try:
        _secret["key"] = extract_key(getattr(a, "link", None) or os.environ.get("TRAVELON_LINK"))
        handler = {"order": cmd_order, "arrivals": cmd_arrivals, "created": cmd_created,
                   "cancelled": cmd_cancelled, "unpaid": cmd_unpaid, "pending": cmd_pending,
                   "find": cmd_find, "docs": cmd_docs, "check": cmd_check}[a.cmd]
        return handler(a)
    except Fail as e:
        print("Помилка: " + mask(e), file=sys.stderr)
        return 2
    except HttpErr as e:
        print("Помилка: " + explain(e), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as e:  # noqa: BLE001
        print("Помилка: " + mask("%s: %s" % (type(e).__name__, e)), file=sys.stderr)
        return 2


if __name__ == "__main__":
    try:
        import signal
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    except (ImportError, AttributeError):
        pass
    sys.exit(main())

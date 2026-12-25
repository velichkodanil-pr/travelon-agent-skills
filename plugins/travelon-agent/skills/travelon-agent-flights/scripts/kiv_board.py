#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Онлайн-табло аеропортів Кишинів (RMO/KIV) та Ясси (IAS) через публічний API zbor.md.

Тільки стандартна бібліотека Python 3.

Команди:
  python3 kiv_board.py board [KIV|IAS] [departures|arrivals] [--lang ru]
  python3 kiv_board.py find 5F6311 [--airport KIV] [--date 17.08] [--arrivals] [--json]
  python3 kiv_board.py raw [KIV|IAS] [--lang ru]        # сирий JSON табло

Час на табло — київський. Табло покриває приблизно 24-36 годин.
"""

import json
import re
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, date as _date

API_URL = "https://www.zbor.md/api/turbo/airport-schedulers/{page_id}?lang={lang}"

# pageId сторінки табло на zbor.md (CMS id, НЕ код аеропорта).
# Якщо перестане працювати — перевідкриття описане в інструкції скілу.
AIRPORTS = {
    "KIV": 16614, "RMO": 16614,   # Кишинів (обидва коди — той самий аеропорт)
    "IAS": 16708,                  # Ясси
}

LANGS = ("ru", "ro", "en", "uk")  # інші → 403 "unauthorized language"

MONTHS = {  # місяці в API завжди англійські 3-літерні, незалежно від lang
    "Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6,
    "Jul": 7, "Aug": 8, "Sep": 9, "Oct": 10, "Nov": 11, "Dec": 12,
}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")


# ---------------------------------------------------------------- fetch

def fetch_board(airport="KIV", lang="ru", timeout=20, retries=2):
    """GET табло. Повертає dict: {airport, arrivals[], departures[], lastUpdatedAt}."""
    code = airport.upper()
    if code not in AIRPORTS:
        raise ValueError("Невідомий аеропорт %r. Доступні: %s" % (airport, sorted(set(AIRPORTS))))
    url = API_URL.format(page_id=AIRPORTS[code], lang=lang)
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            if "departures" not in data or "arrivals" not in data:
                raise RuntimeError("Несподівана відповідь API: %s" % json.dumps(data)[:200])
            return data
        except Exception as e:  # noqa: BLE001 — мережа/JSON, ретраїмо все
            last_err = e
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError("zbor.md недоступний після %d спроб: %s" % (retries + 1, last_err))


# ---------------------------------------------------------------- normalize / parse

def normalize_flight(s):
    """'5F 6311' / '5f-6311' / '5F0631' → канонічні ключі для порівняння.

    Повертає (full, loose):
      full  — верхній регістр без розділювачів: '5F6311'
      loose — (префікс 2 символи, число без провідних нулів): ('5F', 6311)
    """
    if not s:
        return "", ("", -1)
    full = re.sub(r"[^A-Z0-9]", "", str(s).upper())
    m = re.match(r"^([A-Z0-9]{2})0*(\d+)$", full)
    loose = (m.group(1), int(m.group(2))) if m else (full, -1)
    return full, loose


def parse_board_time(s, today=None):
    """'23:55, 17 Aug' → dict(time='23:55', day=17, mon=8, date=date, iso='2026-08-17T23:55').

    Рік на табло не вказаний — підставляємо найближчий до сьогодні
    (коректно на межі грудень/січень). Час — місцевий (Europe/Chisinau = Києву).
    """
    m = re.match(r"^\s*(\d{1,2}:\d{2}),\s*(\d{1,2})\s+([A-Za-z]{3})\s*$", s or "")
    if not m:
        return None
    hhmm, day, mon_s = m.group(1), int(m.group(2)), m.group(3).title()
    mon = MONTHS.get(mon_s)
    if not mon:
        return None
    today = today or _date.today()
    year = today.year
    if mon == 12 and today.month == 1:
        year -= 1
    elif mon == 1 and today.month == 12:
        year += 1
    d = _date(year, mon, day)
    return {"time": hhmm, "day": day, "mon": mon, "date": d,
            "iso": "%sT%s" % (d.isoformat(), hhmm)}


def _parse_wanted_date(date_str, today=None):
    """'17.08' | '17.08.2026' | '2026-08-17' | 'today' | 'tomorrow' → date."""
    if not date_str:
        return None
    from datetime import timedelta
    today = today or _date.today()
    s = str(date_str).strip().lower()
    if s in ("today", "сьогодні", "сегодня"):
        return today
    if s in ("tomorrow", "завтра"):
        return today + timedelta(days=1)
    m = re.match(r"^(\d{1,2})\.(\d{1,2})(?:\.(\d{4}))?$", s)
    if m:
        return _date(int(m.group(3) or today.year), int(m.group(2)), int(m.group(1)))
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})$", s)
    if m:
        return _date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    raise ValueError("Не розумію дату %r (чекаю DD.MM[.YYYY], YYYY-MM-DD, today/tomorrow)" % date_str)


# ---------------------------------------------------------------- status → укр

_STATUS_UA = [
    (re.compile(r"вылетел|departed|plecat|a decolat", re.I), "вилетів"),
    (re.compile(r"прилетел|landed|arrived|aterizat|sosit", re.I), "прибув"),
    (re.compile(r"задерживается|delayed|întârzi", re.I), "затримується"),
    (re.compile(r"отменен|cancel|anulat", re.I), "скасовано"),
    (re.compile(r"ожидается|estimated|estimat", re.I), "очікується"),
    (re.compile(r"запланировано|scheduled|programat", re.I), "за розкладом"),
]


def status_ua(status_text):
    """Нормалізує statusText будь-якої мови до короткого українського слова.
    Час зі статусу НЕ переносимо — беремо його з expectedArrivalAt."""
    for rx, ua in _STATUS_UA:
        if rx.search(status_text or ""):
            return ua
    return (status_text or "").strip()  # невідомий — віддати як є


# ---------------------------------------------------------------- match

def find_flight(board, number, date=None, direction="departures", today=None):
    """Шукає рейс на табло. Повертає list збагачених рядків (може бути порожнім).

    board      — результат fetch_board()
    number     — '5F6311' / '5F 6311' / 'PQ 0443' (розділювачі і провідні нулі неважливі)
    date       — 'DD.MM[.YYYY]' | 'YYYY-MM-DD' | 'today' | 'tomorrow' | None (усі дні на табло)
    direction  — 'departures' (виліт з RMO/IAS) або 'arrivals' (приліт назад — для зворотних рейсів)
    """
    want_full, want_loose = normalize_flight(number)
    want_date = _parse_wanted_date(date, today=today)
    out = []
    for row in board.get(direction, []):
        got_full, got_loose = normalize_flight(row.get("flightNumber"))
        if got_full != want_full and got_loose != want_loose:
            continue
        sched = parse_board_time(row.get("arrivalAt"), today=today)
        expected = parse_board_time(row.get("expectedArrivalAt"), today=today)
        if want_date and sched and sched["date"] != want_date:
            continue
        out.append({
            "flightNumber": row.get("flightNumber"),
            "airlineName": row.get("airlineName"),
            "destination": row.get("destination"),
            "direction": direction,
            "scheduled": sched,      # плановий час (поле API називається arrivalAt і для вильотів!)
            "expected": expected,    # фактичний/очікуваний час
            "statusText": row.get("statusText"),
            "statusColor": row.get("statusColor"),
            "status_ua": status_ua(row.get("statusText")),
            "delay_min": _delay_min(sched, expected),
        })
    return out


def _delay_min(sched, expected):
    if not sched or not expected:
        return None
    try:
        a = datetime.fromisoformat(sched["iso"])
        b = datetime.fromisoformat(expected["iso"])
        return int((b - a).total_seconds() // 60)
    except Exception:  # noqa: BLE001
        return None


def format_ua_line(hit):
    """Один рядок для Telegram: '✈️ 5F6311 Кишинів→Анталья 17.08 план 00:10, очікується 00:25 (+15 хв)'."""
    verb = {"departures": "→", "arrivals": "←"}[hit["direction"]]
    sched, exp = hit["scheduled"], hit["expected"]
    d = "%02d.%02d" % (sched["day"], sched["mon"]) if sched else "?"
    line = "✈️ %s %s %s %s, план %s" % (
        hit["flightNumber"], verb, hit["destination"], d, sched["time"] if sched else "?")
    if exp and sched and exp["iso"] != sched["iso"]:
        line += ", %s %s" % (hit["status_ua"], exp["time"])
        if hit["delay_min"]:
            line += " (%+d хв)" % hit["delay_min"]
    else:
        line += " — " + hit["status_ua"]
    return line


# ---------------------------------------------------------------- CLI

def _ser(o):
    return o.isoformat() if isinstance(o, _date) else str(o)


def _cli(argv):
    import argparse
    p = argparse.ArgumentParser(description="Табло Кишинева (KIV/RMO) і Ясс (IAS) через zbor.md")
    sub = p.add_subparsers(dest="cmd")

    b = sub.add_parser("board", help="показати все табло")
    b.add_argument("airport", nargs="?", default="KIV", choices=sorted(AIRPORTS))
    b.add_argument("direction", nargs="?", default="departures", choices=["departures", "arrivals"])
    b.add_argument("--lang", default="ru", choices=LANGS)

    f = sub.add_parser("find", help="знайти рейс за номером")
    f.add_argument("number", help="номер рейсу, напр. 5F6311 або 'TK 3260'")
    f.add_argument("--airport", default="KIV", choices=sorted(AIRPORTS))
    f.add_argument("--date", help="DD.MM, DD.MM.YYYY, YYYY-MM-DD, today або tomorrow")
    f.add_argument("--arrivals", action="store_true", help="шукати серед прильотів (за замовчуванням - вильоти)")
    f.add_argument("--json", action="store_true", help="вивести JSON")
    f.add_argument("--lang", default="ru", choices=LANGS)

    r = sub.add_parser("raw", help="сирий JSON табло")
    r.add_argument("airport", nargs="?", default="KIV", choices=sorted(AIRPORTS))
    r.add_argument("--lang", default="ru", choices=LANGS)

    a = p.parse_args(argv)
    if not a.cmd:
        p.print_help()
        return 2

    if a.cmd == "raw":
        print(json.dumps(fetch_board(a.airport, lang=a.lang), ensure_ascii=False, indent=1))
        return 0

    if a.cmd == "board":
        brd = fetch_board(a.airport, lang=a.lang)
        print("%s (%s) - %s, оновлено: %s" % (
            brd["airport"]["name"], brd["airport"].get("code"), a.direction, brd.get("lastUpdatedAt")))
        for row in brd[a.direction]:
            sched = parse_board_time(row.get("arrivalAt"))
            exp = parse_board_time(row.get("expectedArrivalAt"))
            d = "%02d.%02d" % (sched["day"], sched["mon"]) if sched else "??"
            print("%-8s %-22.22s %s %s->%s [%s] %s" % (
                row.get("flightNumber"), row.get("destination"), d,
                sched["time"] if sched else "?", exp["time"] if exp else "?",
                row.get("statusColor"), row.get("statusText")))
        return 0

    direction = "arrivals" if a.arrivals else "departures"
    brd = fetch_board(a.airport, lang=a.lang)
    hits = find_flight(brd, a.number, date=a.date, direction=direction)
    if a.json:
        print(json.dumps(hits, ensure_ascii=False, indent=1, default=_ser))
        return 0 if hits else 1
    if not hits:
        print("Рейс %s не знайдено на табло %s (%s). Це не означає, що рейсу немає - "
              "перевірте на сайті аеропорту чи авіакомпанії." % (a.number, a.airport.upper(), direction))
        return 1
    for h in hits:
        print(format_ua_line(h))
    return 0


if __name__ == "__main__":
    try:
        import signal
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # тихий вихід при `| head`
    except (ImportError, AttributeError):
        pass  # Windows
    sys.exit(_cli(sys.argv[1:]))

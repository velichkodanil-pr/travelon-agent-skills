#!/usr/bin/env python3
"""Перевірка даних туристів перед бронюванням. Лише стандартна бібліотека, без мережі.

  python3 check_tourists.py tourists.json
  python3 check_tourists.py list.csv --from 10.07.2027 --to 17.07.2027 [--json]

Код виходу: 0 — помилок немає, 1 — є помилки, 2 — не вдалося прочитати дані.
ІПН і номер паспорта у вивід повністю не потрапляють.
"""
import argparse
import csv
import datetime as dt
import json
import re
import sys

WEIGHTS = (-1, 5, 7, 9, 4, 6, 10, 5, 7)
EPOCH = dt.date(1899, 12, 31)
ALIASES = {
    "surname": ("surname", "last_name", "прізвище", "фамилия"),
    "name": ("name", "first_name", "ім'я", "імя", "имя"),
    "dob": ("dob", "birth", "birthday", "дата народження", "дн", "дата рождения"),
    "sex": ("sex", "gender", "стать", "пол"),
    "ipn": ("ipn", "idno", "іпн", "рнокпп", "инн", "код"),
    "passport": ("passport", "паспорт", "номер паспорта"),
    "passport_expire": ("passport_expire", "expire", "дійсний до", "термін паспорта", "термін дії", "действителен до"),
}


class Bad(Exception):
    pass


def date(s, what="дата"):
    s = str(s or "").strip()
    if not s:
        return None
    for f in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return dt.datetime.strptime(s, f).date()
        except ValueError:
            pass
    raise Bad("%s «%s»: потрібен формат ДД.ММ.РРРР" % (what, s))


def birthday(dob, year):
    try:
        return dob.replace(year=year)
    except ValueError:                       # 29 лютого
        return dt.date(year, 3, 1)


def age(dob, on):
    return on.year - dob.year - (on < birthday(dob, on.year))


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    last = (dt.date(y + m // 12, m % 12 + 1, 1) - dt.timedelta(days=1)).day
    return dt.date(y, m, min(d.day, last))


def fmt(d):
    return d.strftime("%d.%m.%Y")


def sex_code(s):
    s = str(s or "").strip().lower()
    if s in ("f", "ж", "жін", "жіноча", "mrs", "ms", "female"):
        return "F"
    if s in ("m", "ч", "чол", "чоловіча", "mr", "male", "м"):
        return "M"
    return None


def check_ipn(raw, dob, sex):
    """[(рівень, текст)]"""
    s = re.sub(r"[\s-]", "", str(raw))
    tail = "ІПН …%s" % s[-3:]
    if not re.fullmatch(r"\d{10}", s):
        return [("ПОМИЛКА", "%s: має бути рівно 10 цифр, зараз %d знаків" % (tail, len(s)))]
    if len(set(s)) == 1 or s in ("1234567890", "0123456789"):
        return [("ПОМИЛКА", "%s: заглушка, а не справжній номер" % tail)]
    d = [int(c) for c in s]
    if sum(a * b for a, b in zip(WEIGHTS, d)) % 11 % 10 != d[9]:
        return [("ПОМИЛКА", "%s: контрольна цифра не сходиться, у номері описка" % tail)]
    out = []
    if dob and EPOCH + dt.timedelta(days=int(s[:5])) != dob:
        out.append(("ПОМИЛКА", "%s: не відповідає даті народження %s — хибний ІПН або дата" % (tail, fmt(dob))))
    if sex and (d[8] % 2 == 1) != (sex == "M"):
        out.append(("УВАГА", "%s: за номером інша стать" % tail))
    return out


def check_name(label, v):
    v = str(v or "").strip()
    if not v:
        return [("ПОМИЛКА", "%s не вказано" % label)]
    cyr, lat = re.search(r"[А-Яа-яЁёІіЇїЄєҐґ]", v), re.search(r"[A-Za-z]", v)
    if cyr and lat:
        return [("ПОМИЛКА", "%s «%s»: змішані кирилиця й латиниця (схожі літери)" % (label, v))]
    if cyr:
        return [("ПОМИЛКА", "%s «%s»: потрібна латиниця, як у закордонному паспорті" % (label, v))]
    if re.search(r"[^A-Za-z '\-]", v):
        return [("УВАГА", "%s «%s»: зайві знаки, звірте з паспортом" % (label, v))]
    return []


def check(t, start, end):
    res = check_name("Прізвище", t.get("surname")) + check_name("Ім'я", t.get("name"))
    today, sex = dt.date.today(), sex_code(t.get("sex"))
    dob = None
    try:
        dob = date(t.get("dob"), "дата народження")
        if not dob:
            res.append(("УВАГА", "дати народження немає — вік та ІПН звірити ні з чим"))
        elif dob > today or dob.year < 1900:
            res.append(("ПОМИЛКА", "дата народження %s неможлива" % fmt(dob)))
            dob = None
    except Bad as e:
        res.append(("ПОМИЛКА", str(e)))
    if str(t.get("ipn") or "").strip():
        res += check_ipn(t["ipn"], dob, sex)
    ages = None
    if dob and start:
        ages = (age(dob, start), age(dob, end or start))
        if ages[0] < 0:
            res.append(("УВАГА", "на дату заїзду ще не народився — перевірте дату"))
        for lim, txt in ((2, "немовля стає дитиною"), (12, "дитячий тариф може змінитися"), (18, "стає повнолітнім")):
            if ages[0] < lim <= ages[1]:
                res.append(("УВАГА", "під час туру виповнюється %d (%s): ціна залежить від дати, на яку рахують вік" % (lim, txt)))
    p = re.sub(r"\s", "", str(t.get("passport") or "")).upper()
    if p and not re.fullmatch(r"[A-Z]{2}\d{6}", p):
        res.append(("УВАГА", "паспорт …%s: не схоже на закордонний паспорт України (дві латинські літери й 6 цифр)" % p[-3:]))
    try:
        exp = date(t.get("passport_expire"), "термін паспорта")
        back = end or start or today
        if exp and exp < back:
            res.append(("ПОМИЛКА", "паспорт діє до %s, а повернення %s" % (fmt(exp), fmt(back))))
        elif exp and exp < add_months(back, 6):
            res.append(("УВАГА", "паспорт діє до %s: менше 6 місяців після повернення, перевірте вимогу країни" % fmt(exp)))
    except Bad as e:
        res.append(("ПОМИЛКА", str(e)))
    return res, ages


def norm_row(row):
    out, low = {}, {str(k).strip().lower().replace("’", "'"): v for k, v in row.items() if k}
    for key, names in ALIASES.items():
        for n in names:
            if n in low and str(low[n] or "").strip():
                out[key] = str(low[n]).strip()
                break
    return out


def load(path, a):
    if path.lower().endswith(".csv"):
        with open(path, encoding="utf-8-sig", newline="") as fh:
            text = fh.read()
        head = text.split("\n", 1)[0]
        delim = max(";,\t", key=head.count)
        rows, d0, d1 = list(csv.DictReader(text.splitlines(), delimiter=delim)), None, None
    else:
        data = json.load(open(path, encoding="utf-8-sig"))
        if isinstance(data, list):
            data = {"tourists": data}
        rows, d0, d1 = data.get("tourists") or [], data.get("from"), data.get("to")
    rows = [r for r in (norm_row(x) for x in rows) if r]
    if not rows:
        raise Bad("у файлі немає туристів або незнайомі назви колонок")
    return rows, date(a.date_from or d0, "початок туру"), date(a.date_to or d1, "кінець туру")


def main():
    ap = argparse.ArgumentParser(description="Перевірка даних туристів")
    ap.add_argument("file")
    ap.add_argument("--from", dest="date_from")
    ap.add_argument("--to", dest="date_to")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        rows, start, end = load(a.file, a)
        if start and end and end < start:
            raise Bad("кінець туру раніше за початок")
    except (Bad, OSError, ValueError) as e:
        print("Не вдалося прочитати дані: %s" % e)
        return 2
    ipns, people, out = {}, {}, []
    for i, t in enumerate(rows, 1):
        issues, ages = check(t, start, end)
        k = re.sub(r"\D", "", t.get("ipn", ""))
        if len(k) == 10:
            if k in ipns:
                issues.append(("ПОМИЛКА", "той самий ІПН, що в туриста №%d" % ipns[k]))
            ipns.setdefault(k, i)
        who = (t.get("surname", "").upper(), t.get("name", "").upper(), t.get("dob", ""))
        if all(who) and who in people:
            issues.append(("УВАГА", "схоже на дубль туриста №%d" % people[who]))
        people.setdefault(who, i)
        out.append({"n": i, "name": ("%s %s" % (t.get("surname", ""), t.get("name", ""))).strip() or "без імені",
                    "age": ages[0] if ages else None, "issues": [{"level": l, "text": x} for l, x in issues]})
    err = sum(x["level"] == "ПОМИЛКА" for o in out for x in o["issues"])
    warn = sum(x["level"] == "УВАГА" for o in out for x in o["issues"])
    if a.json:
        print(json.dumps({"tourists": out, "errors": err, "warnings": warn}, ensure_ascii=False, indent=1))
        return 1 if err else 0
    print("Туристів: %d; помилок: %d; зауважень: %d" % (len(out), err, warn))
    if not start:
        print("Дати туру не вказано: вік і запас паспорта на дати туру не перевірено.")
    for o in out:
        print("%d. %s%s%s" % (o["n"], o["name"], ", вік на заїзд: %d" % o["age"] if o["age"] is not None else "",
                              "" if o["issues"] else " — без зауважень"))
        for x in o["issues"]:
            print("   %s: %s" % (x["level"], x["text"]))
    return 1 if err else 0


if __name__ == "__main__":
    sys.exit(main())

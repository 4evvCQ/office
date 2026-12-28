#!/usr/bin/env python3
"""Витягує графік відключень для групи офісу і пише dtek.json.

Джерело — відкритий JSON-API Yasno (ДТЕК Київські електромережі).
Сайт dtek-kem.com.ua з грудня 2026 закритий Imperva Incapsula і для
автоматичного читання недоступний, тож беремо ті самі дані звідси.
"""
import json
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

REGION = 25          # Київ
DSO = 902            # ТОВ «ДТЕК КИЇВСЬКІ ЕЛЕКТРОМЕРЕЖІ»
URL = ("https://app.yasno.ua/api/blackout-service/public/shutdowns"
       "/regions/%d/dsos/%d/planned-outages" % (REGION, DSO))
OFFICE = "27.1"
GROUPS = ["27.1", "25.1", "29.1", "35.1"]
OUT = "dtek.json"
KYIV = timezone(timedelta(hours=2))
ATTEMPTS = 3            # скільки разів пробувати, якщо API не віддав графік
PAUSE = 20              # секунд між спробами
STALE_HOURS = 6         # після скількох годин без оновлення це вже справжня проблема
EMERGENCY = "EmergencyShutdowns"   # аварійні відключення: планових графіків немає

HEADERS = {
    "User-Agent": "office-power/1.0 (+https://github.com/4evvCQ/office)",
    "Accept": "application/json",
}


def fetch_api():
    req = urllib.request.Request(URL, headers=HEADERS)
    raw = urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "replace")
    return json.loads(raw)


def hours_from_slots(slots):
    """Слоти у хвилинах від початку доби -> {"1".."24": yes|no|first|second}.

    yes — світло є, no — немає, first/second — немає першу/другу півгодини.
    """
    out = {}
    for h in range(1, 25):
        halves = []
        for m in ((h - 1) * 60 + 15, (h - 1) * 60 + 45):
            off = any(s["start"] <= m < s["end"] and s.get("type") != "NotPlanned"
                      for s in slots)
            halves.append(off)
        first, second = halves
        if first and second:
            out[str(h)] = "no"
        elif first:
            out[str(h)] = "first"
        elif second:
            out[str(h)] = "second"
        else:
            out[str(h)] = "yes"
    return out


def build(payload):
    """Розбирає відповідь API.

    Повертає dict або None, якщо API не віддав ані графіка, ані стану.
    Коли ДТЕК переходить на аварійні відключення, слотів немає взагалі,
    а статус дня — EmergencyShutdowns. Це не збій, а окремий стан:
    записуємо його, бо старий графік у такі години вже не діє.
    """
    if not isinstance(payload, dict):
        return None

    office = payload.get(OFFICE) or {}
    today_office = office.get("today") or {}
    status = today_office.get("status")
    day = today_office.get("date")
    updated = office.get("updatedOn")

    groups = {}
    for g in GROUPS:
        slots = ((payload.get(g) or {}).get("today") or {}).get("slots") or []
        if slots:
            groups[g] = hours_from_slots(slots)

    emergency = OFFICE not in groups and status == EMERGENCY
    if OFFICE not in groups and not emergency:
        return None

    stamp = None
    if updated:
        stamp = (datetime.fromisoformat(updated.replace("Z", "+00:00"))
                 .astimezone(KYIV).strftime("%d.%m.%Y %H:%M"))

    return {
        "group": OFFICE,
        "date": datetime.fromisoformat(day).astimezone(KYIV).strftime("%Y-%m-%d")
                if day else None,
        "status": status,
        "emergency": emergency,
        "schedule_updated": stamp,
        "site_updated": updated,
        "hours": groups.get(OFFICE) or {},
        "groups": groups,
        "fetched": datetime.now(KYIV).isoformat(timespec="seconds"),
    }


def soft_fail(reason):
    """API тимчасово не віддає графік. Сваримось лише якщо дані вже протухли."""
    age = None
    try:
        with open(OUT, encoding="utf-8") as f:
            fetched = json.load(f).get("fetched")
        if fetched:
            age = (datetime.now(KYIV) - datetime.fromisoformat(fetched)).total_seconds() / 3600
    except (OSError, ValueError, TypeError):
        pass

    if age is None:
        print(reason + "; попередніх даних немає", file=sys.stderr)
        return 1
    if age > STALE_HOURS:
        print("%s; дані не оновлювались %.1f год — це вже проблема" % (reason, age),
              file=sys.stderr)
        return 1
    print("%s; лишаємо попередні дані (їм %.1f год), спробуємо наступного разу" % (reason, age))
    return 0


def main():
    data, last = None, "API без графіка"
    for attempt in range(1, ATTEMPTS + 1):
        try:
            data = build(fetch_api())
        except Exception as e:                      # мережа, таймаут, битий JSON
            last = "%s: %s" % (type(e).__name__, e)
            data = None
        if data:
            break
        if attempt < ATTEMPTS:
            print("спроба %d з %d невдала (%s), чекаю %d с" % (attempt, ATTEMPTS, last, PAUSE),
                  file=sys.stderr)
            time.sleep(PAUSE)

    if not data:
        return soft_fail("графік не отримано з %d спроб (%s)" % (ATTEMPTS, last))

    old = None
    try:
        with open(OUT, encoding="utf-8") as f:
            old = json.load(f)
    except (OSError, ValueError):
        pass
    if old and {k: v for k, v in old.items() if k != "fetched"} == \
               {k: v for k, v in data.items() if k != "fetched"}:
        print("без змін")
        return 0

    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
        f.write("\n")
    print("оновлено:", data["date"], data["schedule_updated"])
    return 0


if __name__ == "__main__":
    sys.exit(main())

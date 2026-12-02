#!/usr/bin/env python3

import csv
import json
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
CSV_PATH = DATA_DIR / "lotto.csv"
LATEST_PATH = DATA_DIR / "latest.json"

API_TEMPLATE = (
    "https://www.veikkaus.fi/api/draw-results/v1/games/LOTTO/"
    "draws/by-week/{week}"
)

HEADERS = {
    "Accept": "application/json",
    "User-Agent": "LottoTulosArkisto/1.0",
    "Accept-Language": "fi-FI,fi;q=0.9,en;q=0.8",
    "Referer": "https://www.veikkaus.fi/",
}

FIELDNAMES = [
    "pvm",
    "arvonta_id",
    "n1",
    "n2",
    "n3",
    "n4",
    "n5",
    "n6",
    "n7",
    "lisänumero",
    "tuplaus",
]

HELSINKI = ZoneInfo("Europe/Helsinki")

# Ensimmäisellä korjausajolla haetaan riittävän pitkä ikkuna,
# jotta CSV:n väliin jääneet arvonnat saadaan varmasti kiinni.
WEEKS_TO_FETCH = 8


def current_weeks():
    """Palauta viimeiset WEEKS_TO_FETCH ISO-viikkoa järjestyksessä."""
    now = datetime.now(HELSINKI).date()
    monday = now - timedelta(days=now.weekday())

    weeks = []

    for offset in range(WEEKS_TO_FETCH):
        day = monday - timedelta(days=7 * offset)
        year, week, _ = day.isocalendar()
        weeks.append(f"{year}-W{week:02d}")

    return list(reversed(weeks))


def fetch_week(week):
    url = API_TEMPLATE.format(week=week)
    print(f"Haetaan {week}: {url}", flush=True)

    request = urllib.request.Request(url, headers=HEADERS)

    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read().decode("utf-8")
        print(
            f"  HTTP {response.status}, {len(raw)} tavua, "
            f"{response.headers.get('Content-Type', '')}",
            flush=True,
        )
        return json.loads(raw)


def _number(value):
    """Muunna Veikkauksen numerokenttä turvallisesti kokonaisluvuksi."""
    if isinstance(value, bool):
        return None

    if isinstance(value, int):
        return value

    if isinstance(value, float):
        return int(value) if value.is_integer() else None

    if isinstance(value, str):
        value = value.strip()
        if value.isdigit():
            return int(value)

    return None


def lotto_draws(data):
    """
    Veikkauksen viikkorajapinnan rakenne on yleensä:

    [
      {
        "id": "...",
        "drawTime": 1758395100000,
        "results": [
          {
            "primary": [...],
            "secondary": [...],
            "tertiary": [...],
            "multiplier": ...
          }
        ]
      }
    ]

    Numerot voivat tulla JSON:ssa kokonaislukuina tai merkkijonoina,
    joten ne normalisoidaan ennen validointia.
    """
    if not isinstance(data, list):
        return []

    draws = []

    for item in data:
        if not isinstance(item, dict):
            continue

        results = item.get("results")

        if not isinstance(results, list) or not results:
            continue

        result = results[0]

        if not isinstance(result, dict):
            continue

        primary_raw = result.get("primary", [])
        if not isinstance(primary_raw, list) or len(primary_raw) != 7:
            continue

        primary = [_number(number) for number in primary_raw]

        if any(number is None or not 1 <= number <= 40 for number in primary):
            continue

        if len(set(primary)) != 7:
            continue

        secondary_raw = result.get("secondary") or []
        secondary = (
            [_number(number) if _number(number) is not None else number
             for number in secondary_raw]
            if isinstance(secondary_raw, list)
            else secondary_raw
        )

        draws.append(
            {
                "id": str(item.get("id", "")).strip(),
                "drawTime": item.get("drawTime"),
                "primary": primary,
                "secondary": secondary,
                "tuplaus": result.get("multiplier", ""),
            }
        )

    return draws


def parse_draw(draw):
    draw_time = draw.get("drawTime")

    if draw_time in (None, ""):
        return None

    try:
        timestamp = float(draw_time)

        # Veikkauksen drawTime on Unix-aika millisekunteina.
        if timestamp > 10_000_000_000:
            timestamp /= 1000

        draw_date = datetime.fromtimestamp(
            timestamp,
            HELSINKI,
        ).date().isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None

    primary = draw["primary"]
    secondary = draw["secondary"]

    if isinstance(secondary, list):
        bonus = secondary[0] if secondary else ""
    else:
        bonus = secondary

    return {
        "pvm": draw_date,
        "arvonta_id": draw["id"],
        "n1": primary[0],
        "n2": primary[1],
        "n3": primary[2],
        "n4": primary[3],
        "n5": primary[4],
        "n6": primary[5],
        "n7": primary[6],
        "lisänumero": bonus,
        "tuplaus": draw["tuplaus"],
    }


def load_existing():
    if not CSV_PATH.exists():
        return []

    with CSV_PATH.open("r", encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        return list(reader)


def save_csv(rows):
    rows = sorted(
        rows,
        key=lambda row: (
            str(row.get("pvm", "")),
            str(row.get("arvonta_id", "")),
        ),
    )

    temp_path = CSV_PATH.with_suffix(".csv.tmp")

    with temp_path.open(
        "w",
        encoding="utf-8-sig",
        newline="",
    ) as file:
        writer = csv.DictWriter(
            file,
            fieldnames=FIELDNAMES,
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(rows)

    temp_path.replace(CSV_PATH)


def save_latest(rows):
    latest = max(
        rows,
        key=lambda row: (
            str(row.get("pvm", "")),
            str(row.get("arvonta_id", "")),
        ),
    )

    with LATEST_PATH.open("w", encoding="utf-8") as file:
        json.dump(latest, file, ensure_ascii=False, indent=2)

    return latest


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    existing = load_existing()

    existing_ids = {
        str(row.get("arvonta_id", "")).strip()
        for row in existing
        if str(row.get("arvonta_id", "")).strip()
    }

    existing_fingerprints = {
        (
            str(row.get("pvm", "")).strip(),
            tuple(
                str(row.get(f"n{i}", "")).strip()
                for i in range(1, 8)
            ),
        )
        for row in existing
    }

    new_rows = []

    for week in current_weeks():
        try:
            data = fetch_week(week)
            draws = lotto_draws(data)
            print(f"  Löytyi {len(draws)} Lotto-arvontaa.", flush=True)

        except Exception as exc:
            print(
                f"  Viikkohaku epäonnistui: {type(exc).__name__}: {exc}",
                flush=True,
            )
            continue

        for draw in draws:
            row = parse_draw(draw)

            if row is None:
                continue

            if row["arvonta_id"] and row["arvonta_id"] in existing_ids:
                continue

            fingerprint = (
                row["pvm"],
                tuple(str(row[f"n{i}"]) for i in range(1, 8)),
            )

            if fingerprint in existing_fingerprints:
                continue

            new_rows.append(row)

            if row["arvonta_id"]:
                existing_ids.add(row["arvonta_id"])

            existing_fingerprints.add(fingerprint)

    all_rows = existing + new_rows

    if not all_rows:
        raise SystemExit("Ei Lotto-tuloksia tallennettavana.")

    all_rows.sort(
        key=lambda row: (
            str(row.get("pvm", "")),
            str(row.get("arvonta_id", "")),
        )
    )

    save_csv(all_rows)
    latest = save_latest(all_rows)

    if new_rows:
        print()
        print(f"Lisättiin {len(new_rows)} uusi Lotto-arvontaa:", flush=True)

        for row in sorted(new_rows, key=lambda r: r["pvm"]):
            numbers = ", ".join(
                str(row[f"n{i}"])
                for i in range(1, 8)
            )
            print(
                f"  {row['pvm']} — {numbers} "
                f"(ID {row['arvonta_id']})",
                flush=True,
            )
    else:
        print("Ei uusia Lotto-arvontoja.", flush=True)

    print(
        f"Viimeisin tulos: {latest['pvm']} — "
        f"{', '.join(str(latest[f'n{i}']) for i in range(1, 8))}",
        flush=True,
    )


if __name__ == "__main__":
    main()

#!/usr/bin/env python3

import csv
import io
import json
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


CSV_PATH = Path("data/lotto.csv")

API_TEMPLATE = (
    "https://www.veikkaus.fi/api/draw-results/v1/games/LOTTO/"
    "draws/by-week/{year}-W{week:02d}"
)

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


def load_csv():
    text = CSV_PATH.read_text(encoding="utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))

    if not reader.fieldnames:
        raise RuntimeError("lotto.csv:stä ei löytynyt otsikkoriviä.")

    rows = list(reader)

    if not rows:
        raise RuntimeError("lotto.csv on tyhjä.")

    required = {"pvm", "arvonta_id", "n1", "n2", "n3", "n4", "n5", "n6"}
    missing = required - set(reader.fieldnames)

    if missing:
        raise RuntimeError(
            "lotto.csv:stä puuttuu sarakkeita: " + ", ".join(sorted(missing))
        )

    return rows


def parse_date(value):
    if isinstance(value, (int, float)):
        # Veikkauksen rajapinnassa aikaleima on yleensä millisekunteina.
        if value > 10_000_000_000:
            value /= 1000
        return datetime.fromtimestamp(value, tz=timezone.utc)

    value = str(value).strip()

    if value.isdigit():
        number = int(value)
        if number > 10_000_000_000:
            number /= 1000
        return datetime.fromtimestamp(number, tz=timezone.utc)

    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def fetch_week(year, week):
    url = API_TEMPLATE.format(year=year, week=week)

    print(f"Haetaan: {url}")

    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 Chrome/131 Safari/537.36 "
                "Lottoarkisto/1.0"
            ),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "fi-FI,fi;q=0.9,en;q=0.8",
            "Referer": "https://www.veikkaus.fi/",
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            raw = response.read().decode("utf-8")
            print(f"  HTTP {response.status}, {len(raw)} tavua")
            print(f"  Content-Type: {response.headers.get('Content-Type', '')}")

            data = json.loads(raw)

            # Jos parseri ei löydä arvontoja, tulostetaan vain JSON-rakenteen
            # olennaiset avaimet. Näin nähdään heti, onko Veikkaus muuttanut
            # rajapinnan rakennetta ilman että koko vastausta tarvitsee lokiin.
            if isinstance(data, list):
                print(f"  JSON: lista, {len(data)} alkiota")
                if data and isinstance(data[0], dict):
                    first = data[0]
                    print(f"  Ensimmäisen alkion avaimet: {sorted(first.keys())}")
                    results = first.get("results")
                    if isinstance(results, list):
                        print(f"  results: lista, {len(results)} alkiota")
                        if results and isinstance(results[0], dict):
                            print(f"  results[0] avaimet: {sorted(results[0].keys())}")
                    elif results is not None:
                        print(f"  results: {type(results).__name__}")
            elif isinstance(data, dict):
                print(f"  JSON: objekti, avaimet: {sorted(data.keys())}")
            else:
                print(f"  JSON: {type(data).__name__}")

            return data

    except Exception as exc:
        raise RuntimeError(f"{type(exc).__name__}: {exc}") from exc


def walk_dicts(value):
    """Käy läpi JSON-rakenteen kaikki sanakirjat."""
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk_dicts(child)

    elif isinstance(value, list):
        for child in value:
            yield from walk_dicts(child)


def first_value(item, keys):
    """Palauttaa ensimmäisen löytyvän arvon annetusta sanakirjasta."""
    for key in keys:
        if key in item and item[key] not in (None, "", []):
            return item[key]
    return None


def to_int_list(value):
    """
    Muuttaa erilaiset numeromuodot listaksi kokonaislukuja.

    Hyväksyy esim.
      [1, 5, 12, 33, 39, 40, 41]
      ["1", "5", "12", ...]
      "1,5,12,33,39,40,41"
      {"numbers": [1, 5, ...]}
    """
    if value is None:
        return []

    if isinstance(value, dict):
        nested = first_value(
            value,
            [
                "numbers",
                "number",
                "values",
                "value",
                "balls",
                "drawNumbers",
            ],
        )
        return to_int_list(nested)

    if isinstance(value, (list, tuple)):
        result = []

        for x in value:
            if isinstance(x, dict):
                nested = first_value(
                    x,
                    ["number", "value", "ball", "n"]
                )
                if nested is not None:
                    result.extend(to_int_list(nested))
            elif isinstance(x, (int, float)):
                result.append(int(x))
            else:
                found = re.findall(r"(?<!\\d)\\d+(?!\\d)", str(x))
                result.extend(int(n) for n in found)

        return result

    # Merkkijono: poimitaan numerot.
    return [
        int(n)
        for n in re.findall(r"(?<!\\d)\\d+(?!\\d)", str(value))
    ]


def find_draw_time(item):
    return first_value(
        item,
        [
            "drawTime",
            "drawDate",
            "date",
            "dateTime",
            "drawDatetime",
            "drawDateTime",
        ],
    )


def find_draw_id(item):
    value = first_value(
        item,
        [
            "id",
            "drawId",
            "drawID",
            "resultId",
            "drawNumber",
            "number",
        ],
    )

    return "" if value is None else str(value).strip()


def find_primary(item):
    value = first_value(
        item,
        [
            "primary",
            "primaryNumbers",
            "winningNumbers",
            "numbers",
            "drawNumbers",
            "mainNumbers",
        ],
    )

    return to_int_list(value)


def find_secondary(item):
    value = first_value(
        item,
        [
            "secondary",
            "secondaryNumbers",
            "bonus",
            "bonusNumbers",
            "additionalNumbers",
            "extraNumbers",
        ],
    )

    return to_int_list(value)


def find_tertiary(item):
    value = first_value(
        item,
        [
            "tertiary",
            "tertiaryNumbers",
            "tuplaus",
            "plus",
            "plusNumbers",
        ],
    )

    return to_int_list(value)


def looks_like_lotto_draw(item):
    """
    Tarkistaa löytyykö tietueesta sekä päivämäärä että vähintään
    kuusi päänumeroa. gameName-tarkistusta ei tehdä, koska Veikkauksen
    API:n rakenne voi muuttua.
    """
    draw_time = find_draw_time(item)
    primary = find_primary(item)

    return bool(draw_time and len(primary) >= 6)


def flatten_draws(data):
    """
    Poimii Veikkauksen Lotto-arvonnat.

    Veikkauksen nykyinen/aiempi rakenne on tyypillisesti tämän tapainen:

        [
          {
            "id": "...",
            "drawTime": 1758395100000,
            "results": [
              {
                "primary": [...],
                "secondary": [...],
                "tertiary": [...]
              }
            ]
          }
        ]

    Eli päivämäärä ja ID ovat ylemmällä tasolla ja numerot
    results[0]-tietueessa. Nämä yhdistetään tässä tarkoituksella.
    """

    draws = []
    seen = set()

    # Normalisoidaan ulompi lista.
    if isinstance(data, list):
        items = data

    elif isinstance(data, dict):
        items = (
            data.get("draws")
            or data.get("results")
            or data.get("data")
            or []
        )

        if isinstance(items, dict):
            items = [items]

    else:
        return []

    for item in items:
        if not isinstance(item, dict):
            continue

        # Vanhan Veikkaus API -rakenteen tapauksessa arvonnan
        # metatiedot ovat tässä ja numerot results[0]:ssa.
        result_items = item.get("results")

        if isinstance(result_items, list) and result_items:
            result = result_items[0]

            if not isinstance(result, dict):
                continue

            merged = dict(item)
            merged.update(result)

            # results voi sisältää oman id:n, mutta ulomman tietueen
            # id on yleensä arvonnan varsinainen tunnus.
            if item.get("id") is not None:
                merged["id"] = item.get("id")

            if item.get("drawTime") is not None:
                merged["drawTime"] = item.get("drawTime")

            item = merged

        # Joissakin vastauksissa arvonta voi olla suoraan tietueena.
        if not looks_like_lotto_draw(item):
            continue

        draw_time = find_draw_time(item)
        primary = sorted(set(find_primary(item)))

        if len(primary) < 6:
            continue

        try:
            date = (
                parse_date(draw_time)
                .astimezone(timezone.utc)
                .date()
                .isoformat()
            )
        except Exception as exc:
            print(
                f"Ohitetaan tietue, jonka päivämäärää ei voitu tulkita: "
                f"{draw_time!r} ({exc})",
                file=sys.stderr,
            )
            continue

        secondary = find_secondary(item)
        tertiary = find_tertiary(item)
        draw_id = find_draw_id(item)

        fingerprint = (
            draw_id
            or f"{date}|{','.join(map(str, primary))}|"
               f"{','.join(map(str, secondary))}|"
               f"{','.join(map(str, tertiary))}"
        )

        if fingerprint in seen:
            continue

        seen.add(fingerprint)

        draws.append(
            {
                "date": date,
                "id": draw_id,
                "primary": primary,
                "secondary": secondary,
                "tertiary": tertiary,
            }
        )

    return draws


def candidate_weeks(today):
    """
    Haetaan tämän viikon ja kuusi edellistä viikkoa.

    Kuuden viikon ikkuna antaa hieman pelivaraa, jos rajapinta,
    arvontapäivä tai viikon numerointi poikkeaa normaalista.
    """
    iso = today.isocalendar()

    year = iso.year
    week = iso.week

    result = []

    for _ in range(7):
        result.append((year, week))

        week -= 1

        if week == 0:
            year -= 1
            week = datetime(year, 12, 28).isocalendar().week

    return result


def make_row(draw):
    secondary = draw["secondary"][0] if draw["secondary"] else ""
    tertiary = draw["tertiary"][0] if draw["tertiary"] else ""

    primary = draw["primary"]

    return {
        "pvm": draw["date"],
        "arvonta_id": draw["id"],
        "n1": primary[0],
        "n2": primary[1],
        "n3": primary[2],
        "n4": primary[3],
        "n5": primary[4],
        "n6": primary[5],
        "n7": primary[6] if len(primary) >= 7 else "",
        "lisänumero": secondary,
        "tuplaus": tertiary,
    }


def main():
    rows = load_csv()

    latest_date = max(
        str(r["pvm"]).strip()
        for r in rows
        if str(r.get("pvm", "")).strip()
    )

    existing_ids = {
        str(r.get("arvonta_id", "")).strip()
        for r in rows
        if str(r.get("arvonta_id", "")).strip()
    }

    # Estetään saman rivin lisääminen kahdesti myös tilanteessa,
    # jossa API palauttaa saman arvonnan useamman kerran.
    existing_fingerprints = set()

    for r in rows:
        nums = [
            str(r.get(f"n{i}", "")).strip()
            for i in range(1, 8)
            if str(r.get(f"n{i}", "")).strip()
        ]

        existing_fingerprints.add(
            f"{str(r.get('pvm', '')).strip()}|{','.join(nums)}"
        )

    now = datetime.now(timezone.utc).date()

    candidates = []

    for year, week in candidate_weeks(now):
        try:
            data = fetch_week(year, week)

            found = flatten_draws(data)

            print(f"  Löytyi {len(found)} mahdollinen arvonta.")

            candidates.extend(found)

        except Exception as exc:
            print(
                f"Rajapintahaku epäonnistui {year}-W{week:02d}: {exc}",
                file=sys.stderr,
            )

    valid_candidates = []

    for draw in candidates:
        if not draw.get("date"):
            continue

        if draw["date"] < latest_date:
            continue

        if draw.get("id") and draw["id"] in existing_ids:
            continue

        fingerprint = (
            f"{draw['date']}|"
            f"{','.join(map(str, draw['primary']))}"
        )

        if fingerprint in existing_fingerprints:
            continue

        valid_candidates.append(draw)

    # Poista saman arvonnan mahdolliset duplikaatit.
    unique = {}

    for draw in valid_candidates:
        key = (
            draw.get("id")
            or f"{draw['date']}|{','.join(map(str, draw['primary']))}"
        )
        unique[key] = draw

    candidates = list(unique.values())

    if not candidates:
        print(
            "Ei uutta Lottoarvontaa. "
            f"CSV:n viimeisin päivä: {latest_date}"
        )

        return 0

    candidates.sort(
        key=lambda d: (
            d["date"],
            d.get("id", ""),
        )
    )

    # Lisätään kaikki löytyneet uudet arvonnat, ei vain uusinta.
    new_rows = [make_row(draw) for draw in candidates]

    all_rows = rows + new_rows

    # Pidetään CSV aina aikajärjestyksessä.
    all_rows.sort(
        key=lambda r: str(r.get("pvm", ""))
    )

    with CSV_PATH.open(
        "w",
        encoding="utf-8-sig",
        newline="",
    ) as f:
        writer = csv.DictWriter(
            f,
            fieldnames=FIELDNAMES,
            extrasaction="ignore",
        )

        writer.writeheader()
        writer.writerows(all_rows)

    print()
    print(f"Lisättiin {len(new_rows)} uusi Lottoarvonta:")

    for row in new_rows:
        numbers = " ".join(
            str(row[f"n{i}"])
            for i in range(1, 8)
            if row[f"n{i}"] != ""
        )

        print(
            f"  {row['pvm']} "
            f"(ID {row['arvonta_id']}): "
            f"{numbers}"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

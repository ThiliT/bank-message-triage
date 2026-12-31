"""Build data/train.csv and data/test.csv from the public Banking77 files.

Each of the 77 intents maps to one support team. Training rows whose normalised text
also appears in the test split are dropped, so the gate never scores memorised rows.
"""

import csv
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def normalise(text):
    return re.sub(r"\W+", " ", text.lower()).strip()


def read(name, team_of):
    with (ROOT / "data/raw" / name).open(newline="", encoding="utf-8") as source:
        return [(" ".join(r["text"].split()), team_of[r["category"]]) for r in csv.DictReader(source)]


def main():
    teams = json.loads((ROOT / "config/teams.json").read_text())
    team_of = {intent: team for team, intents in teams.items() for intent in intents}
    if len(team_of) != 77:
        raise SystemExit(f"Expected 77 mapped intents, found {len(team_of)}")
    test = read("banking77_test.csv", team_of)
    seen, train = {normalise(text) for text, _ in test}, []
    for text, team in read("banking77_train.csv", team_of):
        key = normalise(text)
        if key not in seen:
            seen.add(key)
            train.append((text, team))
    for name, rows in (("train", train), ("test", test)):
        with (ROOT / f"data/{name}.csv").open("w", newline="", encoding="utf-8") as target:
            writer = csv.writer(target)
            writer.writerow(["text", "team"])
            writer.writerows(rows)
        print(name, len(rows))


if __name__ == "__main__":
    main()

"""Regenerates sample_data/messy_flights.csv. All flights are made up."""
import csv, random
from datetime import date, timedelta
from pathlib import Path

random.seed(7)
HEADER = ["Flight Date", "Carrier", "Flight #", "Origin", "Dest", "Dep Delay", "Arr Delay", "Cancelled?", "Avg Fare", "Load %"]
rows = []
for i in range(300):
    day = date(2026, 4, 1) + timedelta(days=random.randrange(30))
    fmt = random.choice(["%Y-%m-%d", "%m/%d/%Y", "%b %d, %Y"])
    origin, dest = random.sample(["ATL", "RIC", "JFK", "ORD", "LAX", "DEN", "SEA"], 2)
    cancelled = random.random() < 0.06
    delay = int(random.triangular(-10, 180, 0))
    rows.append([day.strftime(fmt), random.choice(["DL", "AA", "UA", "WN", "B6"]), str(1000 + i), origin, dest,
                 "N/A" if cancelled else random.choice([f"{delay} min", str(delay)]),
                 "" if cancelled else str(delay + random.randint(-15, 15)),
                 random.choice(["Yes", "Y"]) if cancelled else random.choice(["No", "N"]),
                 f"${random.uniform(80, 1900):,.2f}", f"{random.randint(50, 100)}%"])
rows[40][6] = "see notes"
rows.insert(150, HEADER)
with open(Path(__file__).parent / "sample_data" / "messy_flights.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["Regional flight export (sample, fictional)"]); w.writerow(["Generated for April 2026"]); w.writerow([])
    w.writerow(HEADER); w.writerows(rows)

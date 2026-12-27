"""Builds the fake STARS. Every student, module and timetable here is made up.

    python -m app.seed      wipes the database and starts again
"""
import random

from .db import connect, load_times, transaction
from .matcher import clashes

COLLEGES = ["CCDS", "CoE", "CoS", "NBS"]
MODULES = {
    "SW1001": "Introduction to Computing",
    "SW1002": "Discrete Mathematics",
    "SW1003": "Data Structures",
    "SW2001": "Algorithms",
    "SW2002": "Databases",
    "SW2003": "Statistics",
    "SW2004": "Ethics and Society",
    "SW2005": "Scientific Communication",
}
STORY_MODULES = ["SW1001", "SW1002", "SW1003"]  # kept clear of random requests

# Fixed times, so the demo always plays out the same way.
STORY_TIMES = {
    "10011": ("SW1001", 0, 540, 660), "10012": ("SW1001", 1, 540, 660),
    "10013": ("SW1001", 2, 540, 660),
    "10021": ("SW1002", 3, 540, 660), "10022": ("SW1002", 4, 540, 660),
    "10031": ("SW1003", 4, 600, 720), "10032": ("SW1003", 3, 570, 690),
}
STORY = {  # name: (held indexes, [(module, wanted)] already submitted)
    "Ali": (["10011"], [("SW1001", "10012")]),
    "Ben": (["10012"], [("SW1001", "10013")]),
    "Cara": (["10013"], []),                       # submits live: closes the 3-way loop
    "Dana": (["10021", "10031"], []),              # submits live: needs a linked swap
    "Evan": (["10022"], [("SW1002", "10021")]),
    "Farah": (["10032"], [("SW1003", "10031")]),
}


def seed(con, students=300, rng_seed=1):
    rng = random.Random(rng_seed)
    with transaction(con):
        for table in ("result", "round", "choice", "request", "enrolment",
                      "class_time", "idx", "module", "student"):
            con.execute(f"DELETE FROM {table}")
        con.executemany("INSERT INTO module VALUES (?, ?)", MODULES.items())
        _add_indexes(con, rng)
        times = load_times(con)
        indexes = {m: [r["number"] for r in con.execute(
            "SELECT number FROM idx WHERE module = ? ORDER BY number", (m,))] for m in MODULES}

        for name, (held, wants) in STORY.items():
            sid = add_student(con, f"demo:{name.lower()}", name, "CCDS")
            for number in held:
                _enrol(con, sid, STORY_TIMES[number][0], number)
            # Two ordinary modules fill out the timetable without touching the story.
            busy = [times[n] for n in STORY_TIMES]
            for module in rng.sample([m for m in MODULES if m not in STORY_MODULES], 2):
                number = rng.choice([n for n in indexes[module]
                                     if not any(clashes(times[n], b) for b in busy)])
                busy.append(times[number])
                _enrol(con, sid, module, number)
            for module, wanted in wants:
                add_request(con, sid, module, [wanted])

        for n in range(1, students + 1):
            sid = add_student(con, f"fake:{n}", f"Student {n:03}", rng.choice(COLLEGES))
            taken = pick_timetable(rng, indexes, times)
            for module, number in taken.items():
                _enrol(con, sid, module, number)
            _random_requests(con, rng, sid, taken, indexes)

        # Story indexes are exactly full. The rest have at most a couple of places.
        for r in con.execute(
            """SELECT i.number, i.module, COUNT(e.student) AS used FROM idx i
               LEFT JOIN enrolment e ON e.idx = i.number GROUP BY i.number"""
        ).fetchall():
            spare = 0 if r["module"] in STORY_MODULES else rng.choice([0, 0, 0, 1, 2])
            con.execute("UPDATE idx SET capacity = ? WHERE number = ?",
                        (r["used"] + spare, r["number"]))


def _add_indexes(con, rng):
    for number, (module, day, start, end) in STORY_TIMES.items():
        con.execute("INSERT INTO idx VALUES (?, ?, 0, NULL)", (number, module))
        con.execute("INSERT INTO class_time VALUES (?, ?, ?, ?, 'all')", (number, day, start, end))
    for module in MODULES:
        if module in STORY_MODULES:
            continue
        for i in range(1, 11):
            number = f"{module[2:]}{i:02}"
            con.execute("INSERT INTO idx VALUES (?, ?, 0, NULL)", (number, module))
            day = rng.randrange(5)
            start = 510 + 60 * rng.randrange(9)
            con.execute("INSERT INTO class_time VALUES (?, ?, ?, ?, 'all')",
                        (number, day, start, start + 60))
            lab_day = (day + rng.randint(1, 4)) % 5
            lab = 510 + 60 * rng.randrange(8)
            con.execute("INSERT INTO class_time VALUES (?, ?, ?, ?, ?)",
                        (number, lab_day, lab, lab + 120, rng.choice(["odd", "even"])))


def add_student(con, account_id, name, college, email=None):
    email = email or f"{name.lower().replace(' ', '')}@example.edu"
    return con.execute("INSERT INTO student(account_id, name, email, college) VALUES (?, ?, ?, ?)",
                       (account_id, name, email, college)).lastrowid


def _enrol(con, sid, module, number):
    con.execute("INSERT INTO enrolment VALUES (?, ?, ?)", (sid, module, number))


def add_request(con, sid, module, wanted, link=None):
    rid = con.execute("INSERT INTO request(student, module, link) VALUES (?, ?, ?)",
                      (sid, module, link)).lastrowid
    con.executemany("INSERT INTO choice VALUES (?, ?, ?)",
                    [(rid, number, rank) for rank, number in enumerate(wanted, 1)])
    return rid


def pick_timetable(rng, indexes, times, size=4):
    """A clash-free set of {module: index}."""
    while True:
        taken = {}
        for module in rng.sample(list(indexes), size):
            fits = [n for n in indexes[module]
                    if not any(clashes(times[n], times[t]) for t in taken.values())]
            if not fits:
                break
            taken[module] = rng.choice(fits)
        else:
            return taken


def _random_requests(con, rng, sid, taken, indexes):
    modules = [m for m in taken if m not in STORY_MODULES]
    if not modules or rng.random() < 0.4:
        return
    linked = len(modules) > 1 and rng.random() < 0.15
    made = []
    for module in rng.sample(modules, 2 if linked else 1):
        pool = [n for n in indexes[module] if n != taken[module]]
        wanted = []
        for _ in range(rng.randint(1, 3)):  # earlier indexes are more popular
            pick = rng.choices(pool, [1 / (i + 1) for i in range(len(pool))])[0]
            pool.remove(pick)
            wanted.append(pick)
        made.append(add_request(con, sid, module, wanted))
    if linked:
        con.executemany("UPDATE request SET link = ? WHERE id = ?", [(made[0], r) for r in made])


def give_timetable(con, sid):
    """Made-up timetable for a new sign-in. Capacity grows so nobody loses a place."""
    times = load_times(con)
    indexes = {}
    for r in con.execute("SELECT number, module FROM idx WHERE college IS NULL ORDER BY number"):
        indexes.setdefault(r["module"], []).append(r["number"])
    for module, number in pick_timetable(random.Random(), indexes, times).items():
        con.execute("UPDATE idx SET capacity = capacity + 1 WHERE number = ?", (number,))
        _enrol(con, sid, module, number)


if __name__ == "__main__":
    con = connect()
    seed(con)
    print("Created", con.execute("SELECT COUNT(*) FROM student").fetchone()[0], "made-up students and",
          con.execute("SELECT COUNT(*) FROM request").fetchone()[0], "swap requests")

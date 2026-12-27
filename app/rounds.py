"""Runs one matching round. Also usable from a scheduler: python -m app.rounds"""
import secrets
from collections import defaultdict

from .db import connect, load_times, transaction
from .matcher import Request, clashes, group_moves, solve


class SwapError(Exception):
    """A safety check failed, so nothing was changed."""


def load_requests(con):
    choices = defaultdict(list)
    # Choices the student isn't eligible for are ignored.
    for c in con.execute(
        """SELECT c.request, c.idx FROM choice c
           JOIN request r ON r.id = c.request JOIN student s ON s.id = r.student
           JOIN idx i ON i.number = c.idx
           WHERE r.status = 'active' AND (i.college IS NULL OR i.college = s.college)
           ORDER BY c.request, c.rank"""
    ):
        choices[c["request"]].append(c["idx"])
    return [
        Request(r["id"], r["student"], r["module"], r["idx"],
                tuple(c for c in choices[r["id"]] if c != r["idx"]),
                r["rounds_waited"], r["link"])
        for r in con.execute(
            """SELECT r.*, e.idx FROM request r
               JOIN enrolment e ON e.student = r.student AND e.module = r.module
               WHERE r.status = 'active' ORDER BY r.id"""
        )
    ]


def load_enrolled(con):
    enrolled = defaultdict(dict)
    for e in con.execute("SELECT * FROM enrolment"):
        enrolled[e["student"]][e["module"]] = e["idx"]
    return enrolled


def load_free(con):
    return {
        row["number"]: row["free"]
        for row in con.execute(
            """SELECT i.number, i.capacity - COUNT(e.student) AS free
               FROM idx i LEFT JOIN enrolment e ON e.idx = i.number GROUP BY i.number"""
        )
    }


def run_round(con, seed=None):
    """Match, swap and record the results. Returns the round ID."""
    seed = secrets.randbelow(2**31) if seed is None else seed
    # One transaction covers reading, solving and writing.
    with transaction(con):
        requests = load_requests(con)
        enrolled, times, free = load_enrolled(con), load_times(con), load_free(con)
        moves = solve(requests, enrolled, times, free, seed)
        apply_moves(con, requests, moves, times, free)

        kinds = {}
        for module in {r.module for r in requests}:
            moved = {r.id: (r.current, moves[r.id]) for r in requests
                     if r.module == module and r.id in moves}
            for kind, members in group_moves(moved):
                kinds.update(dict.fromkeys(members, kind))

        round_id = con.execute("INSERT INTO round(seed) VALUES (?)", (seed,)).lastrowid
        leaving = {r.current for r in requests}
        by_id = {r.id: r for r in requests}
        for r in requests:
            new = moves.get(r.id)
            if new:
                kind, reason = kinds[r.id], f"Moved from {r.current} to {new}."
                con.execute("UPDATE request SET status = 'matched' WHERE id = ?", (r.id,))
            else:
                kind = "Not matched"
                reason = explain(r, by_id.values(), enrolled, times, free, leaving)
                con.execute("UPDATE request SET rounds_waited = rounds_waited + 1 WHERE id = ?",
                            (r.id,))
            con.execute("INSERT INTO result VALUES (?, ?, ?, ?, ?, ?)",
                        (round_id, r.id, r.current, new, kind, reason))
    return round_id


def apply_moves(con, requests, moves, times, free):
    """Change enrolments, then recheck every rule. Must run inside transaction()."""
    students = set()
    for r in requests:
        if r.id not in moves:
            continue
        students.add(r.student)
        changed = con.execute(
            "UPDATE enrolment SET idx = ? WHERE student = ? AND module = ? AND idx = ?",
            (moves[r.id], r.student, r.module, r.current),
        ).rowcount
        if changed != 1:
            raise SwapError(f"Request {r.id}: the student no longer holds {r.current}")

    for index, now_free in load_free(con).items():
        if now_free < min(0, free[index]):
            raise SwapError(f"Index {index} would be over capacity")
    enrolled = load_enrolled(con)
    for student in students:
        held = list(enrolled[student].values())
        for i, a in enumerate(held):
            if any(clashes(times[a], times[b]) for b in held[i + 1:]):
                raise SwapError(f"Student {student} would have a timetable clash")


def explain(r, requests, enrolled, times, free, leaving):
    moving = {o.module for o in requests if o.student == r.student}
    blockers = {
        c: [m for m, held in enrolled[r.student].items()
            if m not in moving and clashes(times[c], times[held])]
        for c in r.choices
    }
    if r.choices and all(blockers.values()):
        modules = sorted({m for found in blockers.values() for m in found})
        return (f"Your choices clash with {', '.join(modules)}. "
                "Swap that module too, and link the two requests.")
    if not any(c in leaving or free[c] > 0 for c in r.choices):
        return "Nobody is leaving the indexes you want, and they have no vacancies."
    if r.link is not None:
        return "Your linked swaps couldn't both be done this round, so neither was."
    return "There weren't enough places this round in the indexes you want."


if __name__ == "__main__":
    con = connect()
    round_id = run_round(con)
    total, matched = con.execute(
        "SELECT COUNT(*), COUNT(to_idx) FROM result WHERE round = ?", (round_id,)).fetchone()
    print(f"Round {round_id}: {matched} of {total} requests matched")

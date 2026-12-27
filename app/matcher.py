"""Chooses which swaps to make. Pure logic: no database and no web code.

Every (request, wanted index) pair is a yes/no variable. The solver picks the
best set for everyone at once, so direct swaps, longer loops, vacancies and
linked swaps all come out of the same model.
"""
import random
from collections import defaultdict
from dataclasses import dataclass

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, milp
from scipy.sparse import coo_matrix

PROTECTED_AFTER = 3  # missed rounds before a request is matched first


@dataclass(frozen=True)
class Request:
    id: int
    student: int
    module: str
    current: str
    choices: tuple  # wanted indexes, best first
    waited: int = 0
    link: int | None = None


def clashes(a, b):
    """True if two lists of (day, start, end, weeks) overlap."""
    return any(
        d1 == d2 and s1 < e2 and s2 < e1 and (w1 == w2 or "all" in (w1, w2))
        for d1, s1, e1, w1 in a
        for d2, s2, e2, w2 in b
    )


def solve(requests, enrolled, times, free, seed=0):
    """Return {request id: new index} for the matched requests.

    enrolled: {student: {module: index}}, free: {index: vacancies}
    """
    options = [(r, c) for r in requests for c in r.choices]
    if not options:
        return {}
    n = len(options)
    of_request = defaultdict(list)
    for v, (r, _) in enumerate(options):
        of_request[r.id].append(v)

    rows = []  # ({variable: coefficient}, low, high)

    # At most one new index per request.
    for vs in of_request.values():
        rows.append(({v: 1 for v in vs}, 0, 1))

    # Linked requests move together or not at all.
    linked = defaultdict(list)
    for r in requests:
        if r.link is not None:
            linked[r.link].append(r)
    for first, *others in linked.values():
        for other in others:
            row = {v: 1 for v in of_request[first.id]}
            row.update({v: -1 for v in of_request[other.id]})
            rows.append((row, 0, 0))

    # Arrivals can't exceed departures plus vacancies.
    flow = defaultdict(dict)
    for v, (r, c) in enumerate(options):
        flow[c][v] = 1
        flow[r.current][v] = -1
    for index, row in flow.items():
        rows.append((row, -np.inf, max(0, free.get(index, 0))))

    # No clash in the final timetable. Steps in between don't exist: all move at once.
    request_for = {(r.student, r.module): r for r in requests}
    for v, (r, c) in enumerate(options):
        for module, held in enrolled[r.student].items():
            if module == r.module:
                continue
            other = request_for.get((r.student, module))
            other_vs = of_request[other.id] if other else []
            if clashes(times[c], times[held]):
                # Only possible if the other module moves too.
                rows.append(({v: 1, **{o: -1 for o in other_vs}}, -np.inf, 0))
            for o in other_vs:
                if o > v and clashes(times[c], times[options[o][1]]):
                    rows.append(({v: 1, o: 1}, 0, 1))

    rng = random.Random(seed)
    goals = [
        [int(r.waited >= PROTECTED_AFTER) for r, _ in options],  # stuck students
        [1] * n,                                                 # most requests filled
        [r.waited for r, _ in options],                          # longest wait
        [-r.choices.index(c) for r, c in options],               # better preference
        [rng.randint(1, 1000) for _ in options],                 # random draw
    ]
    chosen = None
    for goal in goals:
        if not any(goal):
            continue
        chosen = _maximise(goal, rows, n)
        # Lock this result in, so later goals only break ties.
        best = sum(g for g, on in zip(goal, chosen) if on)
        rows.append(({v: g for v, g in enumerate(goal) if g}, best, np.inf))
    return {options[v][0].id: options[v][1] for v in range(n) if chosen[v]}


def _maximise(goal, rows, n):
    r, c, values = [], [], []
    for i, (row, _, _) in enumerate(rows):
        for v, coefficient in row.items():
            r.append(i)
            c.append(v)
            values.append(coefficient)
    matrix = coo_matrix((values, (r, c)), shape=(len(rows), n)).tocsr()
    limits = LinearConstraint(matrix, [x[1] for x in rows], [x[2] for x in rows])
    answer = milp(-np.array(goal, float), constraints=limits, bounds=Bounds(0, 1),
                  integrality=np.ones(n), options={"mip_rel_gap": 0, "time_limit": 60})
    if answer.status != 0:
        raise RuntimeError(f"Matching did not finish: {answer.message}")
    return [x > 0.5 for x in answer.x]


def group_moves(moves):
    """Split one module's moves into loops and vacancy chains.

    moves: {request id: (from, to)}. Returns a list of (kind, [request ids]).
    """
    left = dict(moves)
    groups = []

    # Direct pairs first, since they're the simplest explanation.
    waiting = defaultdict(list)
    for rid, (a, b) in moves.items():
        if waiting[(b, a)]:
            partner = waiting[(b, a)].pop()
            groups.append(("Direct swap", [partner, rid]))
            del left[rid], left[partner]
        else:
            waiting[(a, b)].append(rid)

    leaving = defaultdict(list)
    balance = defaultdict(int)  # arrivals minus departures
    for rid, (a, b) in left.items():
        leaving[a].append(rid)
        balance[a] -= 1
        balance[b] += 1

    def walk(node):
        """Follow moves from node, cutting out each loop as it closes."""
        path = []
        while leaving[node]:
            rid = leaving[node].pop()
            path.append(rid)
            node = left[rid][1]
            for i, earlier in enumerate(path):
                if left[earlier][0] == node:
                    loop = path[i:]
                    groups.append((f"{len(loop)}-way swap", loop))
                    del path[i:]
                    break
        if path:
            groups.append(("Moved into a vacancy", path))

    for node in list(balance):  # vacancy chains start where more leave than arrive
        for _ in range(-balance[node]):
            walk(node)
    for node in list(leaving):
        while leaving[node]:
            walk(node)
    return groups

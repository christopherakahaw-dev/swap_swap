import pytest

from app.matcher import Request, clashes, group_moves, solve


def run(requests, times=None, free=None, extra=None, seed=0):
    """extra: {student: {module: index}} for modules without a request."""
    enrolled = {}
    for r in requests:
        enrolled.setdefault(r.student, {})[r.module] = r.current
    for student, held in (extra or {}).items():
        enrolled.setdefault(student, {}).update(held)
    names = {i for r in requests for i in (r.current, *r.choices)}
    names |= {i for held in enrolled.values() for i in held.values()}
    all_times = {name: [] for name in names} | (times or {})
    return solve(requests, enrolled, all_times, free or {}, seed)


def req(id, current, *choices, module="M", student=None, **kw):
    return Request(id, student or id, module, current, choices, **kw)


def test_direct_swap():
    assert run([req(1, "a", "b"), req(2, "b", "a")]) == {1: "b", 2: "a"}


def test_three_way_swap():
    assert run([req(1, "a", "b"), req(2, "b", "c"), req(3, "c", "a")]) == {1: "b", 2: "c", 3: "a"}


def test_no_loop_means_no_swap():
    assert run([req(1, "a", "b"), req(2, "b", "c")]) == {}
    assert run([]) == {}


def test_vacancy_starts_a_chain():
    assert run([req(1, "a", "b"), req(2, "b", "c")], free={"c": 1}) == {1: "b", 2: "c"}


def test_one_vacancy_takes_one_student():
    assert len(run([req(1, "a", "c"), req(2, "b", "c")], free={"c": 1})) == 1


def test_clash_with_a_module_that_stays_blocks_the_swap():
    times = {"b": [(0, 540, 600, "all")], "x": [(0, 570, 630, "all")]}
    assert run([req(1, "a", "b"), req(2, "b", "a")], times, extra={1: {"N": "x"}}) == {}


# Student 1 can only move if both modules move: each new index clashes with the other old one.
CROSSED = {"a2": [(0, 540, 600, "all")], "n1": [(0, 540, 600, "all")],
           "a1": [(1, 540, 600, "all")], "n2": [(1, 540, 600, "all")]}


def test_linked_swap_moves_both():
    got = run([req(1, "a1", "a2", link=1), req(2, "n1", "n2", module="N", student=1, link=1),
               req(3, "a2", "a1"), req(4, "n2", "n1", module="N")], CROSSED)
    assert got == {1: "a2", 2: "n2", 3: "a1", 4: "n1"}


def test_linked_swap_moves_neither_if_half_is_missing():
    got = run([req(1, "a1", "a2", link=1), req(2, "n1", "n2", module="N", student=1, link=1),
               req(3, "a2", "a1")])
    assert got == {}


def test_two_new_indexes_cannot_clash_with_each_other():
    times = {"b": [(0, 540, 600, "all")], "y": [(0, 540, 600, "all")]}
    got = run([req(1, "a", "b"), req(2, "x", "y", module="N", student=1)], times,
              free={"b": 1, "y": 1})
    assert len(got) == 1


def test_most_students_helped_beats_longest_wait():
    got = run([req(1, "b", "a"), req(2, "a", "b", waited=2), req(3, "a", "c"), req(4, "c", "b")])
    assert set(got) == {1, 3, 4}


def test_three_missed_rounds_beats_most_students_helped():
    got = run([req(1, "b", "a"), req(2, "a", "b", waited=3), req(3, "a", "c"), req(4, "c", "b")])
    assert set(got) == {1, 2}


def test_longest_wait_wins_a_tie():
    for order in (1, -1):
        got = run([req(1, "b", "a"), *[req(2, "a", "b", waited=2), req(3, "a", "b")][::order]])
        assert set(got) == {1, 2}


def test_better_preference_wins_a_tie():
    for seed in range(5):
        got = run([req(1, "b", "a", "c"), req(2, "a", "b"), req(3, "c", "b")], seed=seed)
        assert got[1] == "a"


def test_random_draw_is_repeatable_and_not_fixed():
    tied = [req(1, "b", "a"), req(2, "a", "b"), req(3, "a", "b")]
    winners = [frozenset(run(tied, seed=s)) for s in range(30)]
    assert winners == [frozenset(run(tied, seed=s)) for s in range(30)]
    assert len(set(winners)) == 2


@pytest.mark.parametrize("a, b, expected", [
    ((0, 540, 600, "all"), (0, 600, 660, "all"), False),
    ((0, 540, 600, "all"), (1, 540, 600, "all"), False),
    ((0, 540, 600, "odd"), (0, 540, 600, "even"), False),
    ((0, 540, 600, "odd"), (0, 570, 660, "all"), True),
])
def test_clashes(a, b, expected):
    assert clashes([a], [b]) is expected


def test_group_moves():
    moves = {1: ("a", "b"), 2: ("b", "a"), 3: ("a", "b"), 4: ("b", "c"), 5: ("c", "a"),
             6: ("d", "e"), 7: ("e", "f")}
    groups = {kind: set(ids) for kind, ids in group_moves(moves)}
    assert groups["Direct swap"] <= {1, 2, 3} and 2 in groups["Direct swap"]
    assert {4, 5} < groups["3-way swap"]
    assert groups["Moved into a vacancy"] == {6, 7}
    assert sum(len(ids) for ids in groups.values()) == 7

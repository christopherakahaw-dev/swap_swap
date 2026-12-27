import pytest

from app import rounds
from app.db import connect, load_times
from app.matcher import clashes
from app.seed import add_request, seed


@pytest.fixture
def con(tmp_path):
    con = connect(tmp_path / "test.db")
    seed(con)
    yield con
    con.close()


def sid(con, name):
    return con.execute("SELECT id FROM student WHERE account_id = ?", (f"demo:{name}",)).fetchone()[0]


def held(con, name):
    return {r["idx"] for r in con.execute(
        "SELECT idx FROM enrolment WHERE student = ? AND module LIKE 'SW1%'", (sid(con, name),))}


def snapshot(con):
    return [[tuple(r) for r in con.execute(f"SELECT * FROM {t}")]
            for t in ("enrolment", "request", "round", "result")]


def check_rules(con):
    assert min(rounds.load_free(con).values()) >= 0
    times = load_times(con)
    for timetable in rounds.load_enrolled(con).values():
        numbers = list(timetable.values())
        for i, a in enumerate(numbers):
            assert not any(clashes(times[a], times[b]) for b in numbers[i + 1:])


def test_seed_is_valid(con):
    assert con.execute("SELECT COUNT(*) FROM student").fetchone()[0] == 306
    check_rules(con)


def test_rules_hold_over_several_rounds(con):
    size = con.execute("SELECT COUNT(*) FROM enrolment").fetchone()[0]
    first = rounds.run_round(con)
    assert con.execute("SELECT COUNT(to_idx) FROM result WHERE round = ?", (first,)).fetchone()[0] > 50
    for _ in range(3):
        rounds.run_round(con)
        check_rules(con)
    assert con.execute("SELECT COUNT(*) FROM enrolment").fetchone()[0] == size


def test_three_way_story(con):
    rounds.run_round(con)
    assert held(con, "ali") == {"10011"}  # stuck: the loop isn't closed yet
    add_request(con, sid(con, "cara"), "SW1001", ["10011"])
    rounds.run_round(con)
    assert [held(con, n) for n in ("ali", "ben", "cara")] == [{"10012"}, {"10013"}, {"10011"}]
    kind = con.execute("""SELECT kind FROM result JOIN request r ON r.id = request
                          WHERE r.student = ? AND to_idx IS NOT NULL""", (sid(con, "cara"),)).fetchone()[0]
    assert kind == "3-way swap"


def test_linked_story(con):
    dana = sid(con, "dana")
    first = add_request(con, dana, "SW1002", ["10022"])
    rounds.run_round(con)
    assert held(con, "dana") == {"10021", "10031"}
    reason = con.execute("SELECT reason FROM result WHERE request = ?", (first,)).fetchone()[0]
    assert "clash with SW1003" in reason
    second = add_request(con, dana, "SW1003", ["10032"])
    con.execute("UPDATE request SET link = ? WHERE id IN (?, ?)", (first, first, second))
    rounds.run_round(con)
    assert held(con, "dana") == {"10022", "10032"}


def test_failure_changes_nothing(con, monkeypatch):
    before = snapshot(con)

    def broken(*args):
        raise RuntimeError("forced failure after the enrolments changed")

    monkeypatch.setattr(rounds, "explain", broken)
    with pytest.raises(RuntimeError, match="forced"):
        rounds.run_round(con)
    assert snapshot(con) == before


def test_bad_solver_answer_is_rejected(con, monkeypatch):
    before = snapshot(con)
    ali = next(r for r in rounds.load_requests(con) if r.student == sid(con, "ali"))
    monkeypatch.setattr(rounds, "solve", lambda *args: {ali.id: "10012"})  # 10012 is full
    with pytest.raises(rounds.SwapError, match="over capacity"):
        rounds.run_round(con)
    assert snapshot(con) == before


def test_ineligible_index_is_ignored(con):
    con.execute("UPDATE idx SET college = 'NBS' WHERE number = '10011'")
    add_request(con, sid(con, "cara"), "SW1001", ["10011"])
    rounds.run_round(con)
    assert held(con, "cara") == {"10013"}

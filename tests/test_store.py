"""임시 파일 기반 SQLite로 경보 선별·전이·재시작·동시 수정을 검증한다."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta
import sqlite3
from threading import Barrier

import pytest

from app.store import Conflict, Store


def sample(udi, score, target=0):
    """데이터셋의 실제 파일을 변경하지 않고 경계값과 동점을 만들 수 있게 한다."""
    return {
        "udi": udi, "product": f"L{udi}", "kind": "L", "score": score, "target": target,
        "air": 300.2, "process": 311.1, "rpm": 1410, "torque": 51.7, "wear": 90,
    }


@pytest.fixture
def rows():
    """고장 정답과 경보 여부가 서로 다른 경우도 포함한다."""
    return [
        sample(8003, 0.95, 1), sample(8004, 0.499, 1),
        sample(8001, 0.5), sample(8002, 0.95),
    ]


@pytest.fixture
def store(tmp_path, rows):
    return Store(tmp_path / "cases.db", rows, 0.5, "r1")


def test_priority_includes_threshold_and_false_positives(store, rows):
    """점수가 같으면 입력 순서와 무관하게 UDI 오름차순으로 정한다."""
    assert store.cases() == [
        {**row, "priority": n, "version": 0, "status": "open", "note": "", "updated_at": None}
        for n, row in enumerate([rows[3], rows[0], rows[2]], 1)
    ]
    assert store.history(8001) == []
    # 8004는 고장 정답이 1이지만 경보 기준 미만이므로 처리 대상이 아니다.
    with pytest.raises(KeyError):
        store.history(8004)
    with pytest.raises(KeyError):
        store.transition(8004, 0, "review", "누락 확인")


def test_close_reopen_audit_and_restart(tmp_path, rows, store):
    """닫기와 재검토 이력을 새 인스턴스에서도 같은 순위로 볼 수 있어야 한다."""
    log = []
    for expected, (status, note) in enumerate([
        ("review", "  진동 확인  "), ("closed", "원인 제거"), ("review", "동일 현상 재발"),
    ], 1):
        case = store.transition(8001, expected - 1, status, note)
        assert case["version"] == expected and case["priority"] == 3
        assert case["note"] == note.strip() and case["status"] == status
        assert datetime.fromisoformat(case["updated_at"].replace("Z", "+00:00")).utcoffset() == timedelta(0)
        log.insert(0, {"udi": 8001, "version": expected, "status": status,
                       "note": note.strip(), "at": case["updated_at"]})
    restarted = Store(tmp_path / "cases.db", rows, 0.5, "r1")
    assert restarted.history(8001) == log
    assert restarted.cases()[2] == case
    assert restarted.history(8002) == []
    with pytest.raises(Conflict):
        restarted.transition(8001, 0, "review", "예전 화면에서 저장")
    assert restarted.history(8001) == log


def test_invalid_changes_do_not_modify_state(store):
    """잘못된 값이 들어와도 최초 상태·버전·감사 기록이 유지된다."""
    original = store.cases()
    for note in ["", " \t\n", "\u3000", "가" * 301, "앞\0뒤", None, 7]:
        with pytest.raises(ValueError):
            store.transition(8002, 0, "review", note)
    for version in [True, 0.0, -1, "0", None]:
        with pytest.raises(ValueError):
            store.transition(8002, version, "review", "검토")
    for status in ["open", "closed", "unknown", None, ["review"]]:
        with pytest.raises(ValueError):
            store.transition(8002, 0, status, "검토")
    assert store.cases() == original
    assert store.history(8002) == []
    memo = "가" * 300
    assert store.transition(8002, 0, "review", " " + memo + " ")["note"] == memo
    with pytest.raises(ValueError):
        store.transition(8002, 1, "review", "이미 검토 중")
    assert store.transition(8002, 1, "closed", "작업 끝")["version"] == 2
    with pytest.raises(ValueError):
        store.transition(8002, 2, "closed", "이미 종료")


def test_revision_guard_preserves_old_database(tmp_path, rows, store):
    """모델 버전이나 경보 기준이 다르면 기존 DB와 이력을 건드리지 않는다."""
    path = tmp_path / "cases.db"
    store.transition(8003, 0, "review", "이전 모델 기록")
    before = path.read_bytes()
    for threshold, revision in [(0.5, "r2"), (0.8, "r1")]:
        with pytest.raises(ValueError, match="revision"):
            Store(path, rows, threshold, revision)
        assert path.read_bytes() == before
    assert Store(path, rows, 0.5, "r1").history(8003)[0]["note"] == "이전 모델 기록"


def test_partial_seed_rolls_back_schema_and_rows(tmp_path, rows):
    """처음 경보를 넣다가 하나라도 실패하면 중간 결과가 정상 DB로 오인되지 않아야 한다."""
    path = tmp_path / "incomplete.db"
    with pytest.raises(sqlite3.IntegrityError):
        Store(path, [rows[0], rows[0]], 0.5, "r1")
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall() == []
    assert len(Store(path, rows, 0.5, "r1").cases()) == 3


def test_history_failure_rolls_back_current_case(tmp_path, store):
    """감사 테이블 기록 실패를 강제로 일으켜 상태 변경까지 취소되는지 검증한다."""
    path = tmp_path / "cases.db"
    before = store.cases()
    with closing(sqlite3.connect(path)) as db:
        db.execute("""
            CREATE TRIGGER reject_write BEFORE INSERT ON incident_history
            BEGIN SELECT RAISE(ABORT, 'test failure'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="test failure"):
        store.transition(8002, 0, "review", "이력 저장 실패 시험")
    assert store.cases() == before
    assert store.history(8002) == []
    with closing(sqlite3.connect(path)) as db:
        db.execute("DROP TRIGGER reject_write")
    assert store.transition(8002, 0, "review", "재시도")["version"] == 1


def test_sql_constraints_on_new_connections(tmp_path, store):
    """업무 API를 거치지 않는 입력에도 SQL의 CHECK와 참조 무결성이 적용되어야 한다."""
    with store._connection(write=True) as db:
        assert db.execute("PRAGMA foreign_keys").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("UPDATE incidents SET status='bad' WHERE udi=8001")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("INSERT INTO incident_history VALUES (99999,1,'review','확인','2026-01-01T00:00:00Z')")
    assert store.history(8001) == []


def test_same_version_race_commits_exactly_once(tmp_path, rows, store):
    """서로 다른 연결 두 개에서 같은 버전을 동시에 저장한다. 승자는 순서에 따라 달라질 수 있다."""
    second = Store(tmp_path / "cases.db", rows, 0.5, "r1")
    barrier = Barrier(2)

    def save(instance, memo):
        version = instance.cases()[0]["version"]
        barrier.wait(timeout=5)
        try:
            return instance.transition(8002, version, "review", memo)
        except Conflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = [pool.submit(save, store, "작업자 A"), pool.submit(save, second, "작업자 B")]
        winners = [case for task in pending if (case := task.result(timeout=10)) is not None]
    assert len(winners) == 1
    assert store.cases()[0] == winners[0]
    history = second.history(8002)
    assert len(history) == 1
    assert history[0]["version"] == 1
    assert history[0]["note"] == winners[0]["note"]

"""LineScope 경보의 우선순위, 처리 상태와 변경 이력을 한 SQLite 파일에 보관한다."""

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
from typing import Iterator


class Conflict(Exception):
    """다른 작업자가 먼저 저장했으므로 최신 경보를 다시 읽어야 한다."""


# 닫힌 경보도 검토 단계로 다시 열 수 있다. 최초 미처리 상태로 되돌려 이력을 숨기지 않는다.
_NEXT = {"open": "review", "review": "closed", "closed": "review"}

# executescript는 이미 열린 트랜잭션을 먼저 커밋할 수 있다. 초기 테이블과 데이터가
# 전부 만들어지거나 전부 취소되도록 각 문장을 명시적으로 같은 트랜잭션에서 실행한다.
_SCHEMA = (
    """
    CREATE TABLE store_meta (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        revision TEXT NOT NULL CHECK (length(trim(revision)) > 0),
        threshold REAL NOT NULL CHECK (threshold BETWEEN 0 AND 1)
    ) STRICT
    """,
    """
    CREATE TABLE incidents (
        udi INTEGER PRIMARY KEY CHECK (udi > 0),
        product TEXT NOT NULL CHECK (length(trim(product)) > 0),
        kind TEXT NOT NULL CHECK (length(trim(kind)) > 0),
        score REAL NOT NULL CHECK (score BETWEEN 0 AND 1),
        target INTEGER NOT NULL CHECK (target IN (0, 1)),
        air REAL NOT NULL,
        process REAL NOT NULL,
        rpm INTEGER NOT NULL,
        torque REAL NOT NULL,
        wear INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'review', 'closed')),
        version INTEGER NOT NULL DEFAULT 0 CHECK (version >= 0),
        note TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 300),
        updated_at TEXT,
        CHECK (
            (version = 0 AND status = 'open' AND note = '' AND updated_at IS NULL)
            OR (version > 0 AND status <> 'open' AND length(trim(note)) > 0 AND updated_at IS NOT NULL)
        )
    ) STRICT
    """,
    """
    CREATE TABLE incident_history (
        udi INTEGER NOT NULL REFERENCES incidents(udi),
        version INTEGER NOT NULL CHECK (version > 0),
        status TEXT NOT NULL CHECK (status IN ('review', 'closed')),
        note TEXT NOT NULL CHECK (length(trim(note)) > 0 AND length(note) <= 300),
        at TEXT NOT NULL,
        PRIMARY KEY (udi, version)
    ) STRICT
    """,
    # 상태 갱신과 감사 로그는 같은 SQL 문 안에서 처리한다. 이력 저장 실패 시
    # 본문만 바뀐 상태로 커밋될 수 없다. 최초 경보 생성은 작업자의 처리 이력에서 제외한다.
    """
    CREATE TRIGGER record_transition AFTER UPDATE OF status ON incidents
    BEGIN
        INSERT INTO incident_history (udi, version, status, note, at)
        VALUES (NEW.udi, NEW.version, NEW.status, NEW.note, NEW.updated_at);
    END
    """,
    "CREATE INDEX incidents_priority ON incidents(score DESC, udi ASC)",
    # 개별 건을 조회할 때에도 전체 경보에 먼저 순번을 매기고 그 결과에서 UDI를 선택한다.
    # 동점일 때는 UDI 오름차순으로 정해 실행마다 같은 순위를 보여 준다.
    """
    CREATE VIEW ranked_cases AS
    SELECT i.*, ROW_NUMBER() OVER (ORDER BY score DESC, udi ASC) AS priority
    FROM incidents AS i
    """,
)


def _probability(value: float) -> float:
    """NaN이 비교 단계에서 조용히 경보를 누락시키지 않도록 값의 범위를 검사한다."""
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not 0 <= value <= 1:
        raise ValueError("임곗값과 점수는 0~1 사이의 유한한 숫자여야 합니다.")
    return float(value)


class Store:
    """모델별 경보 목록을 초기화하고 요청마다 독립된 DB 연결을 사용한다."""

    def __init__(self, path: Path, rows: list[dict], threshold: float, revision: str):
        """최초 기동에서만 경보를 선별한다. 재시작 시 기존 상태와 순위를 유지한다."""
        self.path = Path(path)
        threshold = _probability(threshold)
        if not isinstance(revision, str) or not revision.strip():
            raise ValueError("모델 revision이 필요합니다.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection(write=True) as db:
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )}
            if tables:
                if "store_meta" not in tables:
                    raise ValueError("기존 DB 형식을 확인할 수 없습니다. 새 DB 경로를 지정하세요.")
                existing = db.execute("SELECT revision, threshold FROM store_meta WHERE id=1").fetchone()
                if not existing or existing["revision"] != revision or existing["threshold"] != threshold:
                    raise ValueError(
                        "기존 DB의 모델 revision 또는 임곗값이 다릅니다. "
                        "기존 DB를 보존했으니 새 DB 경로를 지정하세요."
                    )
                return

            for statement in _SCHEMA:
                db.execute(statement)
            db.execute("INSERT INTO store_meta VALUES (1, ?, ?)", (revision, threshold))
            # 정답(target)은 사후 검증용이다. 실제 고장 여부와 무관하게 임곗값을 넘긴
            # 모든 예측을 저장해야 오탐도 운영자가 검토할 수 있다. 경계값도 포함한다.
            db.executemany(
                """INSERT INTO incidents (udi, product, kind, score, target, air, process, rpm, torque, wear)
                   VALUES (:udi, :product, :kind, :score, :target, :air, :process, :rpm, :torque, :wear)""",
                (row for row in rows if _probability(row["score"]) >= threshold),
            )

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        """스레드 간 연결을 공유하지 않고 예외 시 롤백, 정상 종료 시 커밋 후 닫는다."""
        with closing(sqlite3.connect(self.path, timeout=5, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                # 여러 요청이 동시에 같은 버전을 읽은 뒤 쓰기 잠금으로 승격하려고 하면
                # SQLITE_BUSY가 날 수 있다. 쓰기 요청은 읽기 전에 잠금 순서를 정한다.
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db

    @staticmethod
    def _current(db: sqlite3.Connection, udi: int) -> sqlite3.Row:
        """존재하지 않는 경보와 이력이 아직 없는 경보를 구별한다."""
        if type(udi) is not int or not 0 < udi < 2**63:
            raise KeyError(udi)
        current = db.execute("SELECT status, version FROM incidents WHERE udi=?", (udi,)).fetchone()
        if current is None:
            raise KeyError(udi)
        return current

    def cases(self) -> list[dict]:
        """닫힌 경보를 포함해 위험 점수 순으로 반환한다."""
        with self._connection() as db:
            return [dict(row) for row in db.execute("SELECT * FROM ranked_cases ORDER BY priority")]

    def history(self, udi: int) -> list[dict]:
        """같은 시각에 저장한 기록도 버전으로 구분하여 최신 변경부터 반환한다."""
        with self._connection() as db:
            self._current(db, udi)
            rows = db.execute(
                "SELECT udi, version, status, note, at FROM incident_history WHERE udi=? ORDER BY version DESC",
                (udi,),
            )
            return [dict(row) for row in rows]

    def transition(self, udi: int, version: int, status: str, note: str) -> dict:
        """화면에서 읽은 버전이 유효할 때만 상태를 변경하고 같은 트랜잭션의 결과를 돌려준다."""
        if type(version) is not int or version < 0:
            raise ValueError("버전은 0 이상의 정수여야 합니다.")
        if not isinstance(status, str) or status not in ("review", "closed"):
            raise ValueError("검토 또는 종료 상태를 지정하세요.")
        if not isinstance(note, str) or not 1 <= len(note.strip()) <= 300 or "\0" in note:
            raise ValueError("처리 메모는 앞뒤 공백을 제외한 1~300자로 입력하세요.")
        with self._connection(write=True) as db:
            current = self._current(db, udi)
            # 먼저 버전을 대조해야 동시 저장으로 생긴 충돌과 잘못된 상태 전이의 원인을 구별할 수 있다.
            if current["version"] != version:
                raise Conflict("다른 작업자가 먼저 변경했습니다. 최신 상태를 확인하세요.")
            if _NEXT[current["status"]] != status:
                raise ValueError("현재 상태에서 허용되지 않는 변경입니다.")
            at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            changed = db.execute(
                """UPDATE incidents SET status=?, version=version+1, note=?, updated_at=?
                   WHERE udi=? AND version=?""",
                (status, note.strip(), at, udi, version),
            )
            if changed.rowcount != 1:
                raise Conflict("최신 상태를 확인하세요.")
            return dict(db.execute("SELECT * FROM ranked_cases WHERE udi=?", (udi,)).fetchone())

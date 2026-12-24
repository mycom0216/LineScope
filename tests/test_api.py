"""실제 FastAPI 경로, 배포 모델, SQLite를 함께 확인한다. 요청마다 외부 서버를 띄울 필요는 없다."""

import codecs
import csv
import io

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


ORIGIN = "http://127.0.0.1"
WRITE = {"Origin": ORIGIN, "X-LineScope": "1"}
CSV_HEADERS = {**WRITE, "Content-Type": "text/csv"}
HEADER = b"kind,air,process,rpm,torque,wear\n"
LINE = b"L,300,310,1520,41,105\n"
SAMPLE = dict(kind="L", air=300, process=310, rpm=1520, torque=41, wear=105)
REVIEW = dict(version=0, status="review", note="점검 시작")


@pytest.fixture
def client(tmp_path):
    # 운영 DB와 테스트 사이에 상태가 섞이지 않도록 테스트마다 다른 폴더에서 앱을 시작한다.
    with TestClient(create_app(tmp_path / "cases.db"), base_url=ORIGIN) as session:
        yield session


def test_dashboard_and_health(client):
    page = client.get("/")
    assert page.status_code == 200 and "LineScope" in page.text
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert page.headers["x-content-type-options"] == "nosniff"
    response = client.get("/api/overview")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    data = response.json()
    assert client.get("/api/health").json() == {"ok": True, "revision": data["report"]["revision"]}
    report = data["report"]["boost"]
    assert len(data["rows"]) == report["test"]["n"] == 2000
    assert len(data["cases"]) == report["test"]["alerts"] == 49
    expected = [r for r in data["rows"] if r["score"] >= report["threshold"]]
    expected.sort(key=lambda r: (-r["score"], r["udi"]))
    assert [r["udi"] for r in data["cases"]] == [r["udi"] for r in expected]


def test_host_origin_and_required_post_header(client):
    assert client.get("/api/health", headers={"Host": "example.invalid"}).status_code == 400
    # 호스트가 같아도 포트나 프로토콜이 바뀌면 다른 출처다. 메모 변경은 경로 처리 전에 막아야 한다.
    udi = client.get("/api/overview").json()["cases"][0]["udi"]
    path = f"/api/cases/{udi}"
    for headers in (
        {}, {"Origin": ORIGIN}, {**WRITE, "X-LineScope": "0"},
        {**WRITE, "Origin": "null"}, {**WRITE, "Origin": ORIGIN + ":8000"},
        {**WRITE, "Origin": "https://127.0.0.1"}, {**WRITE, "Origin": "https://example.invalid"},
    ):
        assert client.post(path, json=REVIEW, headers=headers).status_code == 403
    assert client.get(path + "/history").json() == []
    assert client.post("/api/batch", content=HEADER + LINE).status_code == 403
    assert client.post("/api/score", json=SAMPLE).status_code == 403
    # Origin을 보내지 않는 로컬 API 도구도 전용 헤더는 반드시 지정해야 한다.
    assert client.post("/api/score", json=SAMPLE, headers={"X-LineScope": "1"}).status_code == 200


def test_case_changes_conflict_and_restart(client, tmp_path):
    case = client.get("/api/overview").json()["cases"][0]
    path = f"/api/cases/{case['udi']}"

    def change(version, status, note):
        return client.post(path, headers=WRITE, json=dict(version=version, status=status, note=note))

    assert client.get(path + "/history").json() == []
    assert change(0, "closed", "검토 생략").status_code == 422
    first = change(0, "review", "  상태 확인  ")
    assert first.status_code == 200 and first.json()["note"] == "상태 확인"
    assert first.json()["priority"] == case["priority"] and first.json()["version"] == 1
    # 오래된 화면의 저장은 409로 구별한다. 거부된 변경은 감사 이력에도 나타나면 안 된다.
    assert change(0, "closed", "이전 화면").status_code == 409
    assert change(1, "closed", "점검 완료").status_code == 200
    reopened = change(2, "review", "재점검")
    assert reopened.status_code == 200
    with TestClient(create_app(tmp_path / "cases.db"), base_url=ORIGIN) as restarted:
        assert restarted.get("/api/overview").json()["cases"][0] == reopened.json()
        history = restarted.get(path + "/history").json()
    assert [(r["version"], r["status"], r["note"]) for r in history] == [
        (3, "review", "재점검"), (2, "closed", "점검 완료"), (1, "review", "상태 확인")
    ]
    assert history[0]["at"] == reopened.json()["updated_at"]


def test_case_request_validation(client):
    for udi, expected in [("bad", 422), (1, 404), (2**63, 404)]:
        path = f"/api/cases/{udi}"
        assert client.get(path + "/history").status_code == expected
        assert client.post(path, json=REVIEW, headers=WRITE).status_code == expected
    path = "/api/cases/" + str(client.get("/api/overview").json()["cases"][0]["udi"])
    for bad in (
        {"version": True}, {"version": "0"}, {"version": -1}, {"version": 2**63 - 1},
        {"note": " \t "}, {"note": "가" * 301}, {"note": "A\0B"}, {"status": "open"}, {"score": 0},
    ):
        assert client.post(path, json=REVIEW | bad, headers=WRITE).status_code == 422, bad
    assert client.get(path + "/history").json() == []
    assert client.post(path, json=REVIEW | {"note": "가" * 300}, headers=WRITE).status_code == 200


def test_score_matches_dashboard_and_marks_extrapolation(client):
    data = client.get("/api/overview").json()
    for alert in (False, True):
        row = next(r for r in data["rows"] if (r["score"] >= data["report"]["boost"]["threshold"]) == alert)
        response = client.post("/api/score", json={k: row[k] for k in SAMPLE}, headers=WRITE)
        assert response.status_code == 200
        assert response.json()["score"] == row["score"] and response.json()["alert"] is alert
    # API의 유효 범위에는 들지만 학습 자료에 없던 값은 별도 경고로 표시한다.
    edge = dict(kind="H", air=250, process=450, rpm=10000, torque=0, wear=1000)
    result = client.post("/api/score", json=edge, headers=WRITE)
    assert result.status_code == 200
    assert set(result.json()["outside"]) == {"air", "process", "rpm", "torque", "wear"}


def test_invalid_sensor_values(client):
    for bad in (
        {"kind": "X"}, {"air": 249.9}, {"process": 451}, {"rpm": 0}, {"rpm": 1.5},
        {"torque": 251}, {"wear": -1}, {"target": 1}, {"torque": True}, {"wear": False},
    ):
        assert client.post("/api/score", headers=WRITE, json=SAMPLE | bad).status_code == 422, bad


def test_nonfinite_sensor_values_return_client_error(client):
    # JSON 인코더를 거치면 요청 전에 예외가 나므로 바이트를 직접 보낸다.
    # 잘못된 값을 오류 응답에 그대로 넣으면 응답을 직렬화할 때 500이 될 수 있다.
    for number in (b"1e999", b"NaN"):
        raw = b'{"kind":"M","air":300,"process":310,"rpm":1450,"wear":10,"torque":' + number + b"}"
        response = client.post("/api/score", content=raw, headers={**WRITE, "Content-Type": "application/json"})
        assert response.status_code == 422 and response.json()["detail"]


def test_uploaded_sample_matches_single_scores_and_keeps_cases_separate(client):
    before = client.get("/api/overview").json()["cases"]
    sample = client.get("/static/sample.csv")
    assert sample.status_code == 200
    raw = codecs.BOM_UTF8 + sample.content.removeprefix(codecs.BOM_UTF8)
    result = client.post("/api/batch", content=raw, headers=CSV_HEADERS)
    assert result.status_code == 200
    inputs = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))))
    assert len(result.json()) == len(inputs) > 0
    for row, actual in zip(inputs, result.json(), strict=True):
        data = {k: type(v)(row[k]) if k not in ("air", "process", "torque") else float(row[k])
                for k, v in SAMPLE.items()}
        assert actual == client.post("/api/score", json=data, headers=WRITE).json()
    assert client.get("/api/overview").json()["cases"] == before


def test_bad_csv_rejects_entire_file(client):
    # 정상 첫 행 뒤에 오류를 넣는다. 먼저 읽은 행도 결과에 포함되면 안 된다.
    valid = HEADER + LINE
    for raw in (
        b"", HEADER, b"udi," + valid, valid + b"\xff", valid + b"\0", valid + b'"incomplete',
        valid + b"L,300,310,1500,40\n", valid + b"L,300,310,1500,40,80,1\n",
        valid + b"L,300,310,1500,NaN,80\n", valid + b"L,300,310,1500,40,-1\n",
    ):
        response = client.post("/api/batch", content=raw, headers=CSV_HEADERS)
        assert response.status_code == 422
        assert set(response.json()) == {"detail"}


def test_csv_row_and_byte_limits(client):
    def upload(data):
        return client.post("/api/batch", content=data, headers=CSV_HEADERS)

    maximum = upload(HEADER + LINE * 500)
    assert maximum.status_code == 200 and len(maximum.json()) == 500
    assert upload(HEADER + LINE * 501).status_code == 422
    # 빈 줄은 데이터 행으로 세지 않는다. 행 수 제한과 독립적으로 정확한 바이트 경계를 검증한다.
    padded = (HEADER + LINE).ljust(65536, b"\n")
    assert upload(padded).status_code == 200
    assert upload(padded + b"\n").status_code == 413


def test_reviews_escape_spreadsheet_formulas_only_in_export(client):
    cases = client.get("/api/overview").json()["cases"]
    notes = ["=1+2", "+123", "-123", "@SUM(A1)", '점검, "정상"\n확인']
    for case, memo in zip(cases[:len(notes)], notes, strict=True):
        path = f"/api/cases/{case['udi']}"
        result = client.post(path, json=REVIEW | {"note": "\t " + memo}, headers=WRITE)
        assert result.status_code == 200
    download = client.get("/api/reviews.csv")
    assert download.status_code == 200 and download.content.startswith(codecs.BOM_UTF8)
    assert download.headers["content-type"].startswith("text/csv")
    assert "attachment" in download.headers["content-disposition"]
    exported = list(csv.DictReader(io.StringIO(download.content.decode("utf-8-sig"), newline="")))
    assert len(exported) == len(cases)
    assert [r["점검 메모"] for r in exported[:len(notes)]] == ["'" + m for m in notes[:-1]] + notes[-1:]
    stored = client.get("/api/overview").json()["cases"]
    assert [r["note"] for r in stored[:len(notes)]] == notes

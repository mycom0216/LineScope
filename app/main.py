"""로컬 관제용 HTTP API. 사용자가 보낸 CSV와 관제 DB의 작업은 서로 격리한다."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .model import DATA, FIELDS, ROOT, holdout, measure, predict, read_model
from .store import Conflict, Store


class Measurement(BaseModel):
    # 단위 착오와 비정상 수치를 차단하는 데모 입력 범위. 장비 운전 허용값을 뜻하지 않는다.
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    kind: Literal["L", "M", "H"]
    air: float = Field(ge=250, le=400)
    process: float = Field(ge=250, le=450)
    rpm: int = Field(ge=1, le=10000)
    torque: float = Field(ge=0, le=250)
    wear: int = Field(ge=0, le=1000)


    @field_validator("air", "process", "rpm", "torque", "wear", mode="before")
    @classmethod
    def valid_number(cls, value):
        # JSON true/false가 1과 0으로 바뀌는 일을 막는다. CSV의 숫자 문자열은 허용한다.
        if isinstance(value, bool):
            raise ValueError("측정값에 논리형을 사용할 수 없습니다.")
        return value


class Update(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    status: Literal["review", "closed"]
    note: str = Field(min_length=1, max_length=300, pattern=r"^[^\x00]+$")
    version: int = Field(ge=0, le=2**63-2)


def parse_csv(raw: bytes) -> list[dict]:
    """파일 전체를 검사한 뒤 한 번에 반환한다. 결과가 일부만 반영되는 경우를 막는다."""
    if b"\x00" in raw:
        raise ValueError("바이너리 파일을 읽을 수 없습니다.")
    try:
        rows = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if next(rows, []) != FIELDS:
            raise ValueError("양식의 첫 줄을 확인하세요. " + ",".join(FIELDS))
        data = []
        for row in rows:
            if not row:
                continue
            if len(data) >= 500:
                raise ValueError("한 번에 500행까지 분석할 수 있습니다.")
            try:
                data.append(Measurement.model_validate(dict(zip(FIELDS, row, strict=True))).model_dump())
            except (ValueError, ValidationError):
                raise ValueError(f"{rows.line_num}번째 줄의 등급, 수치, 단위, 열 개수를 확인하세요.") from None
        if not data:
            raise ValueError("측정값이 없습니다.")
        return data
    except (csv.Error, UnicodeDecodeError):
        raise ValueError("UTF-8 CSV 파일을 선택하세요.") from None


# 데이터 경로를 받는 팩터리 형태로 구성한다. 실행기는 사용자 DB를, 테스트는 매번 다른 임시 파일을 지정한다.
def create_app(db_path: Path) -> FastAPI:
    model = read_model()
    report = json.loads((DATA / "metrics.json").read_bytes())
    if hashlib.sha256((DATA / "model.json").read_bytes()).hexdigest() != report["revision"]:
        raise ValueError("점수 모델과 평가 보고서의 버전이 일치하지 않습니다.")
    rows = holdout(model)
    threshold = model["threshold"]
    if measure([r["target"] for r in rows], [r["score"] for r in rows], threshold) != report["boost"]["test"]:
        raise ValueError("현재 계산한 테스트 지표와 평가 보고서가 다릅니다.")
    store = Store(db_path, rows, threshold, report["revision"])
    app = FastAPI(title="LineScope", version="1.0.0", docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    @app.exception_handler(RequestValidationError)
    async def invalid_input(request: Request, exc: RequestValidationError):
        # 오류 원문에는 NaN, 무한대, 개인 메모가 들어갈 수 있으므로 고정 문구만 응답한다.
        return JSONResponse({"detail": "요청한 항목의 형식과 입력 범위를 확인하세요."}, status_code=422)

    @app.middleware("http")
    async def local_only(request: Request, call_next):
        # 브라우저의 다른 출처가 로컬 앱을 조작하지 못하도록 쓰기 요청을 구분한다.
        if request.method == "POST":
            origin = request.headers.get("origin")
            if ((origin and origin != f"{request.url.scheme}://{request.headers.get('host')}")
                    or request.headers.get("x-linescope") != "1"):
                return JSONResponse({"detail": "LineScope 화면에서 다시 시도하세요."}, status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health")
    def health():
        return {"ok": True, "revision": report["revision"]}

    @app.get("/api/overview")
    def dashboard():
        # 정답은 사후 평가 탭에서만 보여 준다. 화면은 관측 순서와 실제 시각을 혼동하지 않는다.
        return {"report": report, "rows": rows, "cases": store.cases()}

    @app.get("/api/cases/{udi}/history")
    def history(udi: int):
        try:
            return store.history(udi)
        except KeyError:
            raise HTTPException(404, "이 경보를 찾지 못했습니다.") from None

    @app.post("/api/cases/{udi}")
    # 라우터는 요청 형식과 응답 코드만 다룬다. 버전 확인·상태 변경·이력 추가는 하나의 DB 트랜잭션에 맡긴다.
    def update(udi: int, change: Update):
        try:
            return store.transition(udi, change.version, change.status, change.note)
        except KeyError:
            raise HTTPException(404, "이 경보를 찾지 못했습니다.") from None
        except Conflict:
            raise HTTPException(409, "다른 창에서 변경했습니다. 새 이력을 읽고 다시 입력하세요.") from None
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None

    # 단건 분석과 일괄 분석에서 경보 기준이 달라지지 않도록 한 함수에서 계산한다.
    def evaluate(values):
        score = predict(values, model)
        ref = report["reference"]
        # 학습 범위를 벗어난 값은 사용자에게 표시해 과도한 신뢰를 줄인다.
        outside = [k for k in ref if not ref[k]["min"] <= values[k] <= ref[k]["max"]]
        return dict(**values, score=score, alert=score >= threshold, outside=outside)

    @app.post("/api/score")
    def score(data: Measurement):
        return evaluate(data.model_dump())

    @app.post("/api/batch")
    async def batch(request: Request):
        data = bytearray()
        # Content-Length가 없거나 실제와 달라도 읽은 바이트 수로 판단한다. 한도를 넘긴 조각은 메모리에 더하지 않는다.
        async for chunk in request.stream():
            if len(data) + len(chunk) > 65536:
                raise HTTPException(413, "파일은 64 KiB 이하만 가능합니다.")
            data.extend(chunk)
        try:
            samples = parse_csv(bytes(data))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return [evaluate(row) for row in samples]

    @app.get("/api/reviews.csv")
    def export():
        # 스프레드시트에서 사용자의 메모가 수식으로 해석되지 않도록 내보낼 때만 이스케이프한다.
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["UDI", "제품", "점수", "상태", "버전", "수정시각(UTC)", "점검 메모"])
        for c in store.cases():
            memo = c["note"]
            if memo.lstrip().startswith(("=", "+", "-", "@")):
                memo = "'" + memo
            writer.writerow([c["udi"], c["product"], round(c["score"], 8), c["status"],
                             c["version"], c["updated_at"], memo])
        return Response(output.getvalue().encode("utf-8-sig"), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="linescope-reviews.csv"'})

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(ROOT / "web" / "index.html")

    # 정적 파일을 web 폴더로 한정한다. 상위 경로의 DB, 학습 자료, 개발 스크립트는 파일 URL로 제공하지 않는다.
    app.mount("/static", StaticFiles(directory=ROOT / "web"), name="static")
    return app

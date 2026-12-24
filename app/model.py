"""훈련과 서비스가 공유하는 특성 변환, 순수 Python 추론, 분류 결과 집계."""
import csv
import hashlib
import json
import math
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
CSV = DATA / "ai4i2020.csv"
SHA = "dc6630cd9b1f0f853922fad78a1b6436570d3f1ec863f1dd5c4340ac56bc8a8e"
FIELDS = ["kind", "air", "process", "rpm", "torque", "wear"]
NAMES = ["air", "process", "rpm", "torque", "wear", "gap", "power", "load", "is_M", "is_H"]


def observations():
    """UDI는 식별과 분할에만 사용한다. 세부 고장 유형 5개는 읽어 오지 않는다."""
    if hashlib.sha256(CSV.read_bytes()).hexdigest() != SHA:
        raise ValueError("원본 CSV 해시가 다릅니다. 원본 파일을 복원하세요.")
    with CSV.open(encoding="utf-8-sig", newline="") as fp:
        for row in csv.DictReader(fp):
            yield dict(udi=int(row["UDI"]), product=row["Product ID"], kind=row["Type"],
                       air=float(row["Air temperature [K]"]), process=float(row["Process temperature [K]"]),
                       rpm=int(row["Rotational speed [rpm]"]), torque=float(row["Torque [Nm]"]),
                       wear=int(row["Tool wear [min]"]), target=int(row["Machine failure"]))


def features(row):
    """측정 시점에 알 수 있는 물리량만 결합한다. 데이터 생성 규칙의 정답 경계는 입력하지 않는다."""
    a, p, r, t, w = (row[key] for key in FIELDS[1:])
    return [a, p, r, t, w, p-a, t*r*math.tau/60, w*t, int(row["kind"] == "M"), int(row["kind"] == "H")]


def read_model():
    model = json.loads((DATA / "model.json").read_text(encoding="utf-8"))
    if model["features"] != NAMES or model["data_sha256"] != SHA:
        raise ValueError("모델과 데이터 규격이 다릅니다.")
    return model


def predict(row, model):
    """sklearn의 분기 비교를 재현한다. 모델은 실행 코드 없이 분기와 리프 숫자만 저장한다."""
    values = struct.unpack("10f", struct.pack("10f", *features(row)))
    margin = model["initial"]
    for tree in model["trees"]:
        node = tree[0]
        while len(node) > 1:
            idx, threshold, left, right = node
            node = tree[left if values[idx] <= threshold else right]
        margin += node[0]  # 리프에 이미 학습률을 반영했다.
    return 1 / (1 + math.exp(-margin))


def measure(labels, scores, threshold):
    """경보가 하나도 없을 때 precision을 0으로 정의하고 분모와 오류 건수를 함께 반환한다."""
    tp = fp = tn = fn = 0
    for y, s in zip(labels, scores, strict=True):
        if s >= threshold:
            if y:
                tp += 1
            else:
                fp += 1
        elif y:
            fn += 1
        else:
            tn += 1
    return dict(tp=tp, fp=fp, tn=tn, fn=fn, alerts=tp+fp, n=tp+fp+tn+fn,
                precision=tp/max(1, tp+fp), recall=tp/max(1, tp+fn),
                f1=2*tp/max(1, 2*tp+fp+fn), f2=5*tp/max(1, 5*tp+4*fn+fp))


def holdout(model):
    """테스트 2,000건을 입력 순서대로 추론한다. UDI는 날짜나 설비 번호가 아니다."""
    return [dict(row, score=predict(row, model)) for row in observations() if row["udi"] > 8000]

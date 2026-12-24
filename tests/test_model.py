"""저장된 UCI 원본과 배포 모델을 검증한다. 이 테스트에서는 학습 라이브러리를 불러오지 않는다."""

import hashlib
import json
import math
import statistics
from bisect import bisect_left
from itertools import groupby

import pytest

from app import model


@pytest.fixture(scope="module")
def rows():
    return list(model.observations())


@pytest.fixture(scope="module")
def bundle():
    return model.read_model()


@pytest.fixture(scope="module")
def report():
    return json.loads((model.DATA / "metrics.json").read_text(encoding="utf-8"))


def test_dataset_and_export_fingerprints(bundle, report):
    # 상수와 산출물이 함께 바뀌어도 기준 데이터 교체를 알아차리도록 원본 해시를 별도로 고정한다.
    digest = hashlib.sha256(model.CSV.read_bytes()).hexdigest()
    assert digest == "dc6630cd9b1f0f853922fad78a1b6436570d3f1ec863f1dd5c4340ac56bc8a8e"
    assert digest == model.SHA == bundle["data_sha256"] == report["data_sha256"]
    assert hashlib.sha256((model.DATA / "model.json").read_bytes()).hexdigest() == report["revision"]
    # sklearn과의 전수 비교는 학습 단계에서 수행한다. 여기서는 기록된 최대 오차와 허용 범위를 확인한다.
    assert 0 <= report["max_export_error"] <= 1e-10


def test_modified_csv_is_rejected_before_parsing(tmp_path, monkeypatch):
    altered = tmp_path / "changed.csv"
    altered.write_bytes(model.CSV.read_bytes() + b"\n")
    monkeypatch.setattr(model, "CSV", altered)
    with pytest.raises(ValueError, match="해시"):
        list(model.observations())


@pytest.mark.parametrize("field", ["features", "data_sha256"])
def test_mismatched_model_metadata_is_rejected(tmp_path, monkeypatch, bundle, field):
    # 기존 모델과 순서가 다른 특성이나 다른 원본의 모형을 잘못 사용하지 않는지 점검한다.
    invalid = dict(bundle)
    invalid[field] = bundle["features"][::-1] if field == "features" else "0" * 64
    (tmp_path / "model.json").write_text(json.dumps(invalid), encoding="utf-8")
    monkeypatch.setattr(model, "DATA", tmp_path)
    with pytest.raises(ValueError, match="규격"):
        model.read_model()


def test_split_and_training_only_statistics(rows, bundle, report):
    # 행 순서가 바뀌거나 중복되면 학습의 위치 기반 분할과 배포의 UDI 기반 분할이 달라진다.
    assert [r["udi"] for r in rows] == list(range(1, 10001))
    train, valid, test = rows[:6000], rows[6000:8000], rows[8000:]
    counts = [sum(r["target"] for r in part) for part in (train, valid, test)]
    assert counts == report["positive_counts"] == [255, 45, 39]
    assert bundle["initial"] == pytest.approx(math.log(counts[0] / (len(train) - counts[0])))
    for key in ("air", "process", "rpm", "torque", "wear"):
        values = [r[key] for r in train]
        assert report["reference"][key] == {
            "min": min(values), "median": statistics.median(values), "max": max(values)
        }


def test_identifiers_and_failure_columns_do_not_affect_predictions(rows, bundle, report):
    sensors = ["kind", "air", "process", "rpm", "torque", "wear"]
    expected = sensors[1:] + ["gap", "power", "load", "is_M", "is_H"]
    assert model.FIELDS == sensors
    assert bundle["features"] == report["features"] == expected
    assert all(set(r) == {*sensors, "udi", "product", "target"} for r in rows)
    # 특성 추출과 추론 양쪽 모두 정답, 식별자, 고장 유형 없이도 동작해야 한다.
    for kind, flags in [("L", [0, 0]), ("M", [1, 0]), ("H", [0, 1])]:
        sample = dict(kind=kind, air=299, process=310, rpm=1200, torque=25, wear=80)
        noisy = dict(sample, udi=9999, product="H99999", target=1, TWF=1, HDF=1, PWF=1, OSF=1, RNF=1)
        assert model.features(sample) == pytest.approx([299, 310, 1200, 25, 80, 11, 1000 * math.pi, 2000, *flags])
        assert model.features(sample) == model.features(noisy)
        assert model.predict(sample, bundle) == model.predict(noisy, bundle)


def test_tree_compares_float32_using_inclusive_left_branch(rows):
    # 300보다 조금 큰 값도 float32에서 300이 되면 왼쪽으로 가야 sklearn의 계산과 일치한다.
    tree = {"initial": 0, "trees": [[[0, 300.0, 1, 2], [-1], [1]]]}
    for air in (300.0, 300.000001):
        assert model.predict(dict(rows[0], air=air), tree) == pytest.approx(1 / (1 + math.e))
    assert model.predict(dict(rows[0], air=300.001), tree) == pytest.approx(1 / (1 + math.exp(-1)))


def test_validation_threshold_is_optimal_without_test_data(rows, bundle, report):
    valid = rows[6000:8000]
    labels = [r["target"] for r in valid]
    scores = [model.predict(r, bundle) for r in valid]
    # 학습 코드의 집계 함수를 재사용하지 않고 정렬된 점수에서 경계 이상인 개수를 센다.
    positive = sorted(s for s, y in zip(scores, labels, strict=True) if y)
    negative = sorted(s for s, y in zip(scores, labels, strict=True) if not y)

    def objective(t):
        tp = len(positive) - bisect_left(positive, t)
        fp = len(negative) - bisect_left(negative, t)
        return 5 * tp / (4 * len(positive) + tp + fp), -fp, t

    best = max((k / 1000 for k in range(1, 1000)), key=objective)
    assert best == bundle["threshold"] == report["boost"]["threshold"]
    assert model.measure(labels, scores, best) == pytest.approx(report["boost"]["validation"])


def test_holdout_predictions_reproduce_published_metrics(rows, bundle, report):
    result = model.holdout(bundle)
    assert [r["udi"] for r in result] == list(range(8001, 10001))
    scores = [r["score"] for r in result]
    assert all(0 <= s <= 1 for s in scores)
    # 2,000건 전체를 센서값만으로 다시 계산해 화면에 표시되는 예측과 비교한다.
    for source, actual in zip(rows[8000:], result, strict=True):
        score = model.predict({k: source[k] for k in model.FIELDS}, bundle)
        assert actual == dict(source, score=score)
    labels = [r["target"] for r in result]
    metrics = model.measure(labels, scores, bundle["threshold"])
    assert metrics == pytest.approx(report["boost"]["test"])
    assert [metrics[k] for k in ("tp", "fp", "tn", "fn")] == [29, 20, 1941, 10]
    assert model.measure(labels, [0] * len(labels), 0.5) == report["always_normal"]

    # 동일 점수는 한 경보 구간이다. 구간별 재현율 증가분에 누적 정밀도를 곱해 AP를 독립 계산한다.
    ap = 0.0
    total_failures = sum(labels)
    hits = seen = 0
    ranked = sorted(result, key=lambda r: r["score"], reverse=True)
    for _, group in groupby(ranked, key=lambda r: r["score"]):
        block = list(group)
        found = sum(r["target"] for r in block)
        hits += found
        seen += len(block)
        ap += found / total_failures * hits / seen
    assert ap == pytest.approx(report["boost"]["ap"], abs=1e-12)


def test_measure_boundaries_and_unpaired_input():
    # 점수가 임계값과 정확히 같으면 경보다. 바로 아래 표현 가능한 점수는 경보에서 제외한다.
    m = model.measure([1, 0, 1], [0.5, 0.5, math.nextafter(0.5, 0)], 0.5)
    assert m == dict(tp=1, fp=1, tn=0, fn=1, n=3, alerts=2, precision=0.5, recall=0.5, f1=0.5, f2=0.5)
    for labels, scores in [([], []), ([0], [0.1]), ([1], [0.1]), ([0], [0.9])]:
        result = model.measure(labels, scores, 0.5)
        assert result["precision"] == result["recall"] == result["f1"] == result["f2"] == 0
    with pytest.raises(ValueError):
        model.measure([1], [], 0.5)

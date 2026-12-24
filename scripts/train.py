"""python -m scripts.train. 재학습해도 기존 점검 업무 DB에는 접근하지 않는다."""
import hashlib
import json
import statistics

import numpy as np
import sklearn
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from app.model import DATA, NAMES, SHA, features, observations, predict, measure


def serialize(estimator):
    """이진 분류용 트리만 내보낸다. pickle 로딩을 피하고 배포물에서는 sklearn을 제외한다."""
    result = []
    for stage in estimator.estimators_:
        t = stage[0].tree_
        nodes = []
        for i in range(t.node_count):
            left = int(t.children_left[i])
            if left == -1:
                nodes.append([float(t.value[i, 0, 0] * estimator.learning_rate)])
            else:
                nodes.append([int(t.feature[i]), float(t.threshold[i]), left, int(t.children_right[i])])
        result.append(nodes)
    return result


def tune(y, scores):
    """검증 세트에서만 F2 최대화. 동률이면 오탐이 적고 임계값이 높은 안을 고른다."""
    def objective(t):
        m = measure(y, scores, t)
        return m["f2"], -m["fp"], t
    return max((k/1000 for k in range(1, 1000)), key=objective)


# 테스트 행은 학습과 임계값 선택에 사용하지 않는다. 원본의 순서를 고정해 같은 실험 조건을 복구할 수 있다.
def train():
    rows = list(observations())
    assert [r["udi"] for r in rows] == list(range(1, 10001))
    x = np.asarray([features(r) for r in rows])
    y = np.asarray([r["target"] for r in rows])
    train_set, valid, test = slice(0, 6000), slice(6000, 8000), slice(8000, None)
    gb = GradientBoostingClassifier(n_estimators=100, max_depth=3, min_samples_leaf=10,
                                    learning_rate=0.08, random_state=42)
    lr = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1500, random_state=42))
    report = {"sklearn": sklearn.__version__, "data_sha256": SHA, "features": NAMES,
              "positive_counts": [int(y[s].sum()) for s in (train_set, valid, test)]}
    # 두 모델 모두 같은 라벨과 분할로 비교한다. 임계값은 각 모델의 검증 점수 분포에 맞춰 따로 구한다.
    for name, clf in (("logistic", lr), ("boost", gb)):
        clf.fit(x[train_set], y[train_set])
        val = clf.predict_proba(x[valid])[:, 1]
        threshold = tune(y[valid], val)
        pred = clf.predict_proba(x[test])[:, 1]
        report[name] = dict(threshold=threshold, validation=measure(y[valid], val, threshold),
                            test=measure(y[test], pred, threshold), ap=float(average_precision_score(y[test], pred)))
    report["always_normal"] = measure(y[test], np.zeros(len(y[test])), 0.5)
    # sklearn 초기 예측기는 학습 구간의 양성 비율로 상수 로그 오즈를 계산한다.
    prior = float(gb.init_.class_prior_[1])
    model = {"data_sha256": SHA, "features": NAMES, "initial": float(np.log(prior / (1-prior))),
             "threshold": report["boost"]["threshold"], "trees": serialize(gb)}
    # 중간 분기값을 저장할 때 정밀도가 바뀌면 특정 행에서만 다른 리프를 선택할 수 있다. 전수 비교로 찾는다.
    native = gb.predict_proba(x)[:, 1]
    portable = np.asarray([predict(row, model) for row in rows])
    report["max_export_error"] = float(np.abs(native-portable).max())
    if report["max_export_error"] > 1e-10 or not np.array_equal(native >= model["threshold"], portable >= model["threshold"]):
        raise RuntimeError("배포 버전 점수 또는 판정 불일치")
    # 일반화 검증용 통계와 임계값은 분리해 보존한다. 화면의 가정 변경은 이 값들을 덮어쓰지 않는다.
    report["reference"] = {k: dict(min=min(r[k] for r in rows[train_set]),
                                   median=statistics.median(r[k] for r in rows[train_set]),
                                   max=max(r[k] for r in rows[train_set]))
                           for k in ("air", "process", "rpm", "torque", "wear")}
    # 최종 JSON 바이트를 기준으로 모델 식별자를 만든다. 운영 DB를 다른 모델의 결과와 섞지 않기 위한 값이다.
    raw = json.dumps(model, separators=(",", ":"), allow_nan=False).encode()
    report["revision"] = hashlib.sha256(raw).hexdigest()
    (DATA / "model.json").write_bytes(raw)
    (DATA / "metrics.json").write_bytes((json.dumps(report, indent=2, allow_nan=False)+"\n").encode())
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    train()

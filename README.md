# LineScope | 제조 설비 점검과 고장 분류

[![자동 검증](https://github.com/mycom0216/LineScope/actions/workflows/check.yml/badge.svg)](https://github.com/mycom0216/LineScope/actions/workflows/check.yml)

센서 데이터 2,000건을 한 번에 받으면 어떤 건부터 살펴봐야 할까? LineScope는 각 관측의 고장 점수를 계산해 점검 대상을 추리고, 담당자가 판단한 이유를 SQLite에 기록한다. **고장을 놓친 사례와 잘못 울린 경보도 함께 보여 준다.** 실제 장비에 연결하거나 설비를 제어하지 않는 교육용 프로젝트다.

[포트폴리오 PDF](docs/05_포트폴리오.pdf) · [데이터 관계도](docs/figures/erd.svg) · [분석 화면](docs/figures/lab.png) · [평가 결과](data/metrics.json) · [37개 테스트](tests/)

![경보 구간과 센서값을 비교하고 점검 근거를 저장하는 화면](docs/figures/dashboard.png)

## 3분 시연

1. **점검 현황**에서 가장 높은 점수의 UDI 9085를 연다. 토크는 75.4 N·m, 회전 속도는 1,326 rpm이다. 측정값과 학습 중앙값의 차이를 본다.
2. 같은 주소를 두 창에서 열고 첫 창에서 메모를 입력한 뒤 **검토 시작**을 누른다. 두 번째 창에서 다른 메모를 쓰면 HTTP 409로 먼저 쓴 기록을 보호한다. 최신 버전에서 완료 후 다시 검토할 수 있다.
3. **모델 검증**에서 경보 기준을 바꿔 미탐과 오탐을 비교한다. 화면의 실험은 저장된 업무 기록을 바꾸지 않는다. 미탐 번호를 눌러 그 센서값을 분석한다.
4. **센서 분석**에서 예제 네 건을 실행한다. [예제 파일](web/sample.csv)의 등급을 X로 바꾼 뒤 업로드해 오류 행 안내도 확인한다. 입력한 파일은 별도 저장하지 않는다.

## 실행

기준 환경은 Python 3.14, SQLite 3.37 이상이다. 표준 Python 배포판에서 별도 DB 서버 없이 동작한다. 패키지 설치에는 네트워크가 필요하다. 학습된 숫자 모델과 원본 CSV를 저장소에 포함해 설치 후에는 외부 서비스나 API 키 없이 실행할 수 있다.

**Windows PowerShell**

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe launcher.py
```

**Linux / macOS**

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python launcher.py
```

실행기는 로컬 주소 127.0.0.1의 빈 포트를 선택하고 브라우저를 연다. 터미널에서 Ctrl+C로 종료한다. `--no-browser --port 8010 --db ./demo.sqlite3`으로 웹 브라우저 자동 열기를 끄고 주소와 DB 경로를 지정할 수 있다. 기본 저장 위치는 Windows의 `%LOCALAPPDATA%\LineScope\reviews.sqlite3` 또는 다른 운영체제의 사용자 데이터 폴더다. 새 시연은 새로운 DB 파일 경로로 시작한다. 여러 사람이 공유하는 공개 서버로 배포하지 않는다.

## 모델을 어떻게 평가했나

[UCI AI4I 2020](https://doi.org/10.24432/C5HS5C) 합성 자료 10,000행을 UDI 순서대로 학습 6,000행, 검증 2,000행, 테스트 2,000행으로 고정했다. 양성은 각각 255, 45, 39건이다. 현재 관측의 `Machine failure` 라벨이 목표다. UDI, 제품 ID, 정답, 원인별 고장 열 다섯 개는 입력에서 제외했다. [데이터 출처와 가공 범위](data/README.md)를 참고한다.

| 테스트 결과 | 탐지 | 오탐 | 미탐 | 정상 판정 | 정밀도 | 재현율 | F1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 모두 정상 판정 | 0 | 0 | 39 | 1,961 | 산출 불가 | 0% | 0 |
| 로지스틱 회귀 | 14 | 23 | 25 | 1,938 | 37.8% | 35.9% | 0.368 |
| 그래디언트 부스팅 | 29 | 20 | 10 | 1,941 | 59.2% | 74.4% | 0.659 |

경보 49건 중 20건은 정상 라벨이었다. 항상 정상이라고 하면 정확도가 98.05%에 이르지만 고장을 전혀 찾지 못한다. 검증 단계에서 재현율에 가중치를 둔 F2를 비교해 각 모델의 기준을 선택했다. 그래디언트 부스팅은 0.052, 로지스틱 회귀는 0.079다. 서비스에서는 읽기 쉽도록 점수에 100을 곱한다. 확률 보정은 수행하지 않았다. 경보가 없으면 계산기에서는 정밀도를 0으로 처리하며 화면의 비교표에는 대시를 표시한다.

![검증 구간에서 선택한 기준을 테스트 세트에 적용한 결과](docs/figures/validation.png)

**한계**　공정 온도차와 회전 동력 등 파생 특성은 이 데이터의 합성 방식과 연관된다. UDI 순서가 실제 시간이나 설비별 분리를 보장하지 않는다. 미래 고장 예측, 실제 반도체 장비 성능, 장애 감소율 또는 비용 절감은 검증하지 않았다. 실사용 전에는 장비별로 수집한 독립 데이터와 허용 점검량을 바탕으로 다시 평가해야 한다.

## 구현에서 확인할 부분

| 구성 | 설명 |
|---|---|
| [학습](scripts/train.py) | 학습 구간에서 모델을 만들고 검증 구간에서 999개 임계값을 비교한다. 10,000행 전체에서 내보내기 전후 판정과 점수를 대조한다. |
| [추론](app/model.py) | 결정트리 분기와 리프를 JSON으로 읽는다. 학습과 동일한 float32 비교를 사용한다. |
| [API](app/main.py) | 파일 크기·열 순서·수치 범위·출처를 검사한다. 입력용 CSV와 점검 이력 CSV의 용도를 분리한다. |
| [SQLite](app/store.py) | STRICT 테이블, 외래키, 순위 윈도 함수, 트리거, 버전 검사로 동시 수정과 부분 저장을 막는다. |
| [화면](web/app.js) | JavaScript로 구간 선택, 검색, 페이지 이동, 처리 이력과 임계값 실험을 연결한다. |
| [실행기](launcher.py) | 실제 소켓을 먼저 확보하고 준비가 끝난 뒤 기본 브라우저를 연다. |

## 테스트와 다시 만들기

아래 명령의 python은 가상환경의 Python이다. 다시 학습하면 모델과 지표 파일을 갱신한다. 기존 DB의 모델 식별자가 달라지면 덮어쓰지 않고 중단하므로 별도 경로를 지정한다.

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
python -m scripts.train
python -m pytest -q
```

Windows 배포 파일은 저장소 루트에서 다음 명령으로 만들 수 있다. 실행 파일과 점검 메모는 Git에서 제외한다.

```powershell
.\scripts\build_windows.ps1 -Python .\.venv\Scripts\python.exe
```

## 설계 문서

| 문서 | PDF | PowerPoint | 한글 |
|---|---|---|---|
| 요구사항분석서 | [PDF](docs/01_요구사항분석서.pdf) | [PPTX](docs/01_요구사항분석서.pptx) | [HWP](docs/01_요구사항분석서.hwp) |
| 요구사항명세서 | [PDF](docs/02_요구사항명세서.pdf) | [PPTX](docs/02_요구사항명세서.pptx) | [HWP](docs/02_요구사항명세서.hwp) |
| 데이터정의서 | [PDF](docs/03_데이터정의서.pdf) | [PPTX](docs/03_데이터정의서.pptx) | [HWP](docs/03_데이터정의서.hwp) |
| 순서도 | [PDF](docs/04_순서도.pdf) | [PPTX](docs/04_순서도.pptx) | [HWP](docs/04_순서도.hwp) |
| 포트폴리오 | [PDF](docs/05_포트폴리오.pdf) | [PPTX](docs/05_포트폴리오.pptx) | [HWP](docs/05_포트폴리오.hwp) |

[학습과 추론 순서도](docs/figures/flow.svg)와 [점검 상태 변경 순서도](docs/figures/review.svg)는 확대해서 읽을 수 있다.

코드, 문서, 시험 작성과 실행에 생성형 AI를 활용한 교육용 결과물이다. 직무 경험이나 납품 실적을 나타내지 않는다. 데이터에는 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)이 적용된다.

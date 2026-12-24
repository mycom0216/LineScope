# 데이터 출처와 변형

**AI4I 2020 Predictive Maintenance Dataset** (2020). UCI Machine Learning Repository. [DOI 10.24432/C5HS5C](https://doi.org/10.24432/C5HS5C). [원본 및 특성 설명](https://archive.ics.uci.edu/dataset/601/ai4i+2020+predictive+maintenance+dataset). [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).

- `ai4i2020.csv`는 공식 ZIP에서 추출한 UTF-8 BOM 원본이다. 내용을 수정하지 않았다. SHA-256은 `dc6630cd9b1f0f853922fad78a1b6436570d3f1ec863f1dd5c4340ac56bc8a8e`다.
- 입력 센서값 5개와 제품 등급을 가공해 10개 특성을 만들었다. UDI와 제품 ID, 정답과 원인별 라벨은 특성에서 제외했다. `model.json`과 `metrics.json`은 이 저장소에서 생성한 파생 결과다. 동일한 출처와 CC BY 4.0 조건으로 제공한다.
- 데이터는 합성 관측이다. UDI 순서 분할은 무작위 셔플을 피하기 위한 선택이다. 관측 시간이나 동일 설비의 미래를 보장하지 않는다. 생성 과정에 연관된 물리량을 활용한 분류 실험이며 독립된 공장·새 설비에 대한 성능은 미확인이다.
- `web/sample.csv`는 두 등급 이상에서 결과를 비교할 수 있도록 원본 중 일부 관측의 입력 필드와 직접 구성한 예시 한 행을 합쳤다. 식별자 및 정답은 제외했다. 교육용이며 제어값으로 사용할 수 없다.

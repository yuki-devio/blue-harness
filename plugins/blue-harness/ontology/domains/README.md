# 공통 도메인 온톨로지와 지식 그래프

예약·마켓·입점사·ERP·CRM·공통에서 확인해야 하는 112개 조건부 무결성 및 검증 사례를 RDF/OWL Turtle로 관리한다. 각 규칙은 적용 조건, 확인할 불변식, 재현 사례와 공식 참고 문서 URI를 가진다. 이 규칙은 제품의 정책 값을 결정하지 않는다. 예를 들어 장바구니 가격은 유효한 견적 여부가 조건이며, 수수료 산정 기준·예약 취소료·세율·원가법 등은 회사와 프로젝트가 승인한 정책에 따라 검증한다.

- `domain-rules.ttl` — 도메인 개념, 규칙 ID, 관계, 적용 조건, 검사 및 원문 근거.
- `domain-shapes.ttl` — 룰 카탈로그의 형식 검증.
- [DOMAIN-CHECKS.md](DOMAIN-CHECKS.md) — 사람이 읽을 수 있는 목록 및 원문 링크.

`ConfirmedReservation`, `FixedCapacityAllocation`, `RefundAggregate`, `CheckoutConfirmation`, `DoubleEntryVoucher`의 실제 상태로 명시적으로 매핑한 프로젝트 RDF는 시간 구간, 용량, 환불액, 승인·청구 금액 및 통화, 전표 균형을 SHACL로 검증할 수 있다. 이 매핑이 없는 소스 코드의 동작은 해당 공통 규칙을 설계·리뷰·QA의 확인 사례로 적용하며 실제 소스와 실행 증거로 확인한다.

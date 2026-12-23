# 공통 도메인 검증 목록

공식 기술 문서를 참고해 개발 시 확인할 112개 무결성·회귀 사례를 정리했다. 실제 서비스에 해당 기능이나 조건이 있는지 먼저 확인한다. 아래 문구는 출처 내용을 그대로 옮긴 것이 아니라 검증 조건과 사례로 재구성한 것이다. 정책의 값, 사용 기술, 회계·법률 판단은 각 회사의 승인 원본과 실제 관할 요구사항을 적용한다.

## 공통

| ID | 적용 조건과 검사 | 실제 확인 사례 | 근거 |
|---|---|---|---|
| COMMON-01 | 같은 업무 의도를 재시도할 수 있는 변경. 동일 업무 요청이 결제·주문·예약·발송 등 부수 효과를 두 번 확정하지 않도록 식별하고 대조한다. | 성공 응답 유실 후 같은 요청 두 번, 다른 요청 ID 두 건 | [stripe-idempotency](https://docs.stripe.com/api/idempotent_requests) |
| COMMON-02 | 비동기 이벤트 소비. 중복·순서 변경·재전송에도 이미 적용한 결과를 중복 확정하거나 이전 상태로 되돌리지 않는다. | 완료 후 오래된 대기 이벤트, 같은 이벤트 세 번 | [stripe-webhook](https://docs.stripe.com/webhooks) |
| COMMON-03 | 동시 요청이 동일 레코드나 자원을 변경. 읽기와 쓰기 사이의 경합으로 승인한 불변식이 깨지지 않도록 조건 검증과 원자성을 보장한다. | 두 사용자가 마지막 자원을 동시에 획득 | [pg-isolation](https://www.postgresql.org/docs/current/transaction-iso.html) |
| COMMON-04 | 객체 ID를 받는 조회·편집·삭제. 서버에서 대상 객체에 대한 실제 소유권·테넌트·권한을 확인한다. | 타사 레코드 ID로 API 직접 요청 | [owasp-object](https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/) |
| COMMON-05 | 특권 작업 또는 승인 기능. 클라이언트 표시 여부와 독립적으로 기능별 권한을 확인한다. | 일반 사용자로 관리자 URL 및 배치 작업 호출 | [owasp-function](https://owasp.org/API-Security/editions/2023/en/0xa5-broken-function-level-authorization/) |
| COMMON-06 | 업무 상태 전이. 허용된 전이와 선행 조건을 검증하고 종료 상태에서 비정상적인 재처리를 막는다. | 취소 후 완료 요청, 완료 후 오래된 상태 이벤트 | [commerce-checkout](https://docs.commercetools.com/learning-implement-checkout/custom-checkout/the-checkout-flow) |
| COMMON-07 | 금전·권한·정책 등 추적이 필요한 변경. 업무 식별자, 변경 시점, 행위자, 변경 전후 및 원인 참조를 남겨 원인을 다시 확인할 수 있게 한다. | 권한 변경·정산 금액 변경의 책임자와 전후값 조회 | [crm-audit](https://learn.microsoft.com/en-us/power-platform/admin/manage-dataverse-auditing) |
| COMMON-08 | 금액을 계산하거나 교환. 통화, 정밀도, 적용된 반올림 기준과 합계의 일치 여부를 관리한다. | 소수점 금액 3건과 부분 취소 후 합계 대조 | [commerce-cart](https://docs.commercetools.com/api/projects/carts) |
| COMMON-09 | 기존 기록이 참조하는 마스터 데이터 변경. 참조의 무결성과 역사적 기록을 유지하고 참조가 끊길 때 정의된 처리를 적용한다. | 삭제된 상품·고객·공급사를 이전 거래에서 조회 | [pg-constraints](https://www.postgresql.org/docs/current/ddl-constraints.html) |
| COMMON-10 | 여러 서비스가 같은 업무 상태를 공유. 원본, 버전, 이벤트 순서를 식별하고 불일치를 재검출·재처리할 수 있게 한다. | ERP 연동 누락·재전송·오래된 캐시 | [commerce-checkout](https://docs.commercetools.com/learning-implement-checkout/custom-checkout/the-checkout-flow) |
| COMMON-11 | 시간 기반 상태·예약·유효기간. 절대 시점과 지역 표시 시간을 구분하고 요청 시각 및 비교 기준을 일관되게 사용한다. | 자정, 시간대 변경, DST 시각, 날짜 경계 | [calendar](https://www.rfc-editor.org/rfc/rfc5545.html) |
| COMMON-12 | 여러 시스템에 걸쳐 일부만 성공 가능한 작업. 부분 성공을 성공 완료로 처리하지 않고 중복 방지와 복구 가능한 상태를 보존한다. | 외부 결제 성공 후 내부 저장 실패 | [stripe-idempotency](https://docs.stripe.com/api/idempotent_requests) |

## 예약

| ID | 적용 조건과 검사 | 실제 확인 사례 | 근거 |
|---|---|---|---|
| RES-01 | 동일 자원을 정해진 용량 내에서 보장하는 예약. 동일 기간의 확정·점유 예약 합계가 허용 용량을 초과하지 않는다. | 마지막 1석을 동시에 예약 | [pg-range](https://www.postgresql.org/docs/current/rangetypes.html) |
| RES-02 | 시작·종료 시점이 있는 예약. 유효한 시간 구간과 동일한 경계 해석으로 중첩을 판단한다. | 종료=다음 시작, 종료<시작, 0 길이 | [pg-range](https://www.postgresql.org/docs/current/rangetypes.html) |
| RES-03 | 지역 시간으로 예약을 입력·표시. 예약 시점과 표시 지역을 보존하고 존재하지 않거나 중복되는 현지 시각의 처리 여부를 확인한다. | 서머타임 시작·종료에 같은 시각 예약 | [calendar](https://www.rfc-editor.org/rfc/rfc5545.html) |
| RES-04 | 임시 점유 또는 예약 유효기간. 유효 예약과 만료된 점유를 구분하고 만료 후 확정 경합을 제어한다. | 만료 작업과 결제 확정이 동시에 발생 | [pg-isolation](https://www.postgresql.org/docs/current/transaction-iso.html) |
| RES-05 | 취소·만료가 점유 자원을 해제. 이미 해제한 용량을 중복 증가시키지 않고 해제 결과와 예약 상태를 일치시킨다. | 취소 요청 재시도 및 만료 배치 동시 실행 | [pg-isolation](https://www.postgresql.org/docs/current/transaction-iso.html) |
| RES-06 | 예약을 이동하는 기능. 새 예약 확보 및 기존 점유 해제 사이의 실패·동시성으로 예약 두 건 또는 유실이 발생하지 않는다. | 새 시간 확보 실패 후 이전 예약이 사라짐 | [pg-isolation](https://www.postgresql.org/docs/current/transaction-iso.html) |
| RES-07 | 결제와 예약 확정이 연동. 결제 완료 여부와 유효한 점유를 대조하고 독립 시스템 상태가 달라지면 복구 가능하게 한다. | 만료 후 결제 성공 웹훅 도착 | [stripe-webhook](https://docs.stripe.com/webhooks) |
| RES-08 | 예약 인원 또는 자원 용량을 조정. 기존 유효 예약과 변경 용량의 충돌을 감지하고 승인된 조치 없이 예약을 잃지 않는다. | 10명 예약 후 수용 인원 6명으로 변경 | [pg-range](https://www.postgresql.org/docs/current/rangetypes.html) |
| RES-09 | 자원 운영 시간·가용성을 변경. 변경 구간의 기존 예약과 새 예약 가능성을 대조하며 기존 확정 예약 처리 선택을 확인한다. | 이미 예약이 있는 날짜를 휴무로 변경 | [calendar](https://www.rfc-editor.org/rfc/rfc5545.html) |
| RES-10 | 반복 예약 또는 캘린더 동기화. 반복 규칙과 개별 예외를 같은 예약으로 중복 점유시키지 않는다. | 한 회차 취소 후 시리즈 변경·복구 | [calendar](https://www.rfc-editor.org/rfc/rfc5545.html) |
| RES-11 | 외부 자원 일정과 연결. 원본 이벤트 식별자와 버전으로 갱신·삭제·중복 이벤트를 대응시킨다. | 외부 일정 취소 이벤트 지연 또는 중복 | [calendar](https://www.rfc-editor.org/rfc/rfc5545.html) |
| RES-12 | 여러 자원 확보가 필요한 예약. 필수 자원이 일부만 확보된 경우 완료로 기록하지 않으며 부분 점유를 정리할 수 있게 한다. | 방은 확보되고 직원 예약은 실패 | [pg-isolation](https://www.postgresql.org/docs/current/transaction-iso.html) |
| RES-13 | 예약 가격이 변경될 수 있음. 확정 예약·견적 가격과 실제 청구 금액의 기준과 버전을 일치시킨다. | 임시 예약 후 요금 변경 및 결제 | [commerce-order](https://docs.commercetools.com/api/projects/orders) |
| RES-14 | 대기열에서 예약으로 승계. 같은 대기 신청이 중복 확정되지 않고 실제 가용량을 재검사한다. | 한 자리 해제 이벤트가 중복 전달됨 | [pg-isolation](https://www.postgresql.org/docs/current/transaction-iso.html) |
| RES-15 | 예약 보유자의 계정 변경. 활성 예약·정산·환불·연락에 미치는 영향을 확인하고 원본 책임자를 보존한다. | 예약 확정 고객 탈퇴·식별자 변경 | [pg-constraints](https://www.postgresql.org/docs/current/ddl-constraints.html) |
| RES-16 | 출석·이용·종료 상태 관리. 실제 이용 상태, 예약 확정·취소 상태, 후속 결제·정산 기록이 모순되지 않도록 검증한다. | 취소 예약 체크인, 중복 이용 완료 | [crm-audit](https://learn.microsoft.com/en-us/power-platform/admin/manage-dataverse-auditing) |
| RES-17 | 복수 담당자가 같은 예약을 변경. 오래된 버전의 편집이 최신 확정 정보나 상태를 무심코 덮어쓰지 않는다. | 담당자 A 취소 후 B의 오래된 화면 저장 | [pg-isolation](https://www.postgresql.org/docs/current/transaction-iso.html) |
| RES-18 | 예약의 일부 변경·환불. 취소된 항목이나 이용 수량을 결제·환불 기록에 연결하고 동일 금액을 중복 환불하지 않는다. | 일부 인원 취소 후 중복 환불 요청 | [stripe-refund](https://docs.stripe.com/refunds) |

## 마켓

| ID | 적용 조건과 검사 | 실제 확인 사례 | 근거 |
|---|---|---|---|
| MARKET-01 | 상품 또는 판매가 변경이 장바구니·결제에 영향. 현재 가격과 보장된 견적의 유효 조건을 구분하고 결제 직전 적용할 가격을 확인한다. | 판매자가 가격 변경한 뒤 이전 장바구니로 결제 | [commerce-carts](https://docs.commercetools.com/api/carts-orders-apis-overview) |
| MARKET-02 | 상품 옵션·SKU를 선택해 구매. 선택한 변형, 판매자, 가격, 재고 식별자가 서로 같은 구매 대상을 참조한다. | 옵션 A 표시 후 옵션 B 재고·가격으로 결제 | [commerce-order](https://docs.commercetools.com/api/projects/orders) |
| MARKET-03 | 장바구니 수량 변경. 수량에 의존하는 가격·할인·재고·배송 조건과 합계를 재확인한다. | 수량 1→2에서 할인 조건·재고 초과 발생 | [commerce-cart](https://docs.commercetools.com/api/projects/carts) |
| MARKET-04 | 사용자 승인 금액으로 결제. 표시한 최종 승인 금액·통화가 실제 주문 및 결제 요청 금액과 일치한다. | 결제 버튼 직전 상품가·배송비 변경 | [commerce-checkout](https://docs.commercetools.com/learning-implement-checkout/custom-checkout/the-checkout-flow) |
| MARKET-05 | 거래가 확정된 주문을 표시. 상품 마스터의 이후 변경이 과거 주문의 확정 거래 정보를 소급 변경하지 않도록 거래 시점 데이터를 보존한다. | 결제 후 상품 가격·이름 변경, 이전 주문 조회 | [commerce-order](https://docs.commercetools.com/api/projects/orders) |
| MARKET-06 | 항목·배송·할인·세금으로 총액 산정. 구성 금액의 합계와 저장·표시·결제 금액을 같은 통화 기준으로 대조한다. | 부분 할인 및 배송비 포함 금액 3개 대조 | [commerce-cart](https://docs.commercetools.com/api/projects/carts) |
| MARKET-07 | 세금과 거래 가격을 계산. 채택된 계산 수준·반올림 방식이 연결 서비스의 결과와 일치하고 차이를 설명할 수 있어야 한다. | 라인 단위와 단가 단위 계산 차이 | [commerce-cart](https://docs.commercetools.com/api/projects/carts) |
| MARKET-08 | 조건부 할인 적용. 수량·상품·가격·기간·대상 변경에 따른 할인 적격성 및 실제 부담액을 재검증한다. | 최소 주문액 미만, 장바구니 항목 삭제 | [commerce-cart](https://docs.commercetools.com/api/projects/carts) |
| MARKET-09 | 사용 제한이 정의된 할인 수단. 동시 사용·취소·재시도에도 지정된 사용 가능 횟수와 소비 상태를 일관되게 관리한다. | 마지막 쿠폰 사용 기회에 두 결제 요청 | [pg-isolation](https://www.postgresql.org/docs/current/transaction-iso.html) |
| MARKET-10 | 배송 조건에 따라 가격·배송 가능성이 달라짐. 주소·배송 방법·중량·배송 범위를 변경하면 영향받는 요금과 가능 여부를 재검증한다. | 배송지 변경 후 이전 배송비로 결제 | [commerce-checkout](https://docs.commercetools.com/learning-implement-checkout/custom-checkout/the-checkout-flow) |
| MARKET-11 | 복수 통화 거래. 금액의 통화 식별과 적용 환율 버전을 연결하고 다른 통화의 수치를 그대로 합산하지 않는다. | 외화 주문과 원화 환불 및 정산 대조 | [commerce-cart](https://docs.commercetools.com/api/projects/carts) |
| MARKET-12 | 결제나 주문 생성이 재시도될 수 있음. 같은 구매 의도에 대한 주문과 결제를 중복 확정하지 않는다. | 서버 오류 응답 뒤 주문은 성공한 경우 | [commerce-idempotency](https://docs.commercetools.com/learning-implement-checkout/custom-checkout/order-creation) |
| MARKET-13 | 재고 판매·예약 제한이 존재. 재고 예약·주문 차감은 가용량 규칙 및 동시성 조건을 위반하지 않는다. | 마지막 SKU를 동시에 2명이 결제 | [commerce-inventory](https://docs.commercetools.com/learning-model-your-product-catalog/inventory-modeling/cart-inventory) |
| MARKET-14 | 카탈로그 가용성과 실제 주문이 연동. 화면 재고가 오래되거나 판매 제한이 변경되어도 최종 주문에서 실제 가능 여부를 재확인한다. | 품절 이전 캐시 데이터로 주문 | [commerce-inventory](https://docs.commercetools.com/learning-model-your-product-catalog/inventory-modeling/cart-inventory) |
| MARKET-15 | 외부 결제 응답으로 주문을 확정. 결제의 실제 승인·취소·실패·확정 상태 및 금액을 주문에 정확히 연결하고 재시도에 대비한다. | 외부 결제 승인 후 내부 응답 실패 | [stripe-webhook](https://docs.stripe.com/webhooks) |
| MARKET-16 | 회원 및 비회원 장바구니 연결. 장바구니 소유 접근을 검증하고 계정 전환 시 다른 고객의 데이터와 섞이지 않게 한다. | 공유 브라우저에서 계정 전환 후 장바구니 조회 | [owasp-object](https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/) |
| MARKET-17 | 부분 취소 지원. 취소 대상 항목·수량을 정확히 식별하여 재고·금액·상태 반영의 범위를 일치시킨다. | 한 항목만 취소했는데 전체 재고 반환 | [commerce-order](https://docs.commercetools.com/api/projects/orders) |
| MARKET-18 | 반품 수량 및 이력 관리. 정당하게 반품 가능한 항목·수량을 연결해 같은 항목을 중복 처리하지 않는다. | 동일 배송 항목에 부분반품 요청 두 건 | [commerce-order](https://docs.commercetools.com/api/projects/orders) |
| MARKET-19 | 하나의 결제에 연계된 환불. 같은 원 결제에 대한 실제 환불 합계가 원 결제의 환불 가능한 금액을 초과하지 않는다. | 동시 부분환불 요청 합계가 원 결제 초과 | [stripe-refund](https://docs.stripe.com/refunds) |
| MARKET-20 | 결제 환불과 분쟁·차지백이 병행. 이미 반영된 금액과 이중 조정 여부를 대조하고 외부 상태를 재검증한다. | 부분환불 후 같은 결제의 차지백 발생 | [stripe-refund](https://docs.stripe.com/refunds) |
| MARKET-21 | 주문을 여러 배송으로 처리. 각 배송 항목·수량과 주문 전체 상태를 올바르게 집계하고 남은 미배송량을 유지한다. | 첫 번째만 배송 완료한 분할 주문 | [commerce-order](https://docs.commercetools.com/api/projects/orders) |
| MARKET-22 | 판매 가능 여부 및 카탈로그 변경. 현재 상품의 구매 가능성과 이전 거래의 역사적 참조를 구분한다. | 판매 중단 상품이 장바구니와 이전 주문에 남음 | [commerce-order](https://docs.commercetools.com/api/projects/orders) |
| MARKET-23 | 예약 공개·기간 제한 상품 또는 혜택. 효력 시점과 판매·할인 상태의 버전을 조회·주문에서 일관되게 판단한다. | 게시 종료 직전 장바구니 생성·종료 후 주문 | [commerce-carts](https://docs.commercetools.com/api/carts-orders-apis-overview) |
| MARKET-24 | 외부 결제 기록과 주문이 연동. 외부 거래 식별자·금액·통화·상태와 내부 내역을 대사하고 누락·중복·불일치를 추적한다. | 외부 성공 내부 미기록, 결제 취소 늦게 수신 | [stripe-webhook](https://docs.stripe.com/webhooks) |
| MARKET-25 | 구매 후 작성 기능. 정당한 작성 대상·주문 관계와 권한을 확인하고 원 상품 변경·삭제 후에도 기존 작성 기록을 연결한다. | 다른 사용자 주문 ID로 리뷰 생성·수정 | [owasp-object](https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/) |

## 입점사·정산

| ID | 적용 조건과 검사 | 실제 확인 사례 | 근거 |
|---|---|---|---|
| VENDOR-01 | 판매자별 데이터 경계. 상품·주문·정산·고객 자료 접근을 공급사 소유 관계로 검증한다. | 판매자 A가 판매자 B 주문 ID 조회 | [owasp-object](https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/) |
| VENDOR-02 | 판매자가 상품을 관리. 상품 소유자와 상품 변경 권한을 일치시키고 변경 이력을 유지한다. | 다른 판매자 SKU 가격 수정 요청 | [owasp-object](https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/) |
| VENDOR-03 | 지급 계좌를 등록·변경. 권한 및 승인된 지급 대상을 확인하고 변경 전후 계좌 귀속을 감사 가능하게 남긴다. | 지급 실행 중 계좌 변경 요청 | [owasp-function](https://owasp.org/API-Security/editions/2023/en/0xa5-broken-function-level-authorization/) |
| VENDOR-04 | 입점사 상태 또는 권한 변경. 새 판매 가능 여부와 미완료 주문·환불·정산의 후속 처리 책임을 구분한다. | 입점사 정지 후 기존 배송·정산 필요 | [pg-constraints](https://www.postgresql.org/docs/current/ddl-constraints.html) |
| VENDOR-05 | 플랫폼 또는 판매자 수수료 계산. 계약에 정의된 계산 기준, 적용 시점, 비율·통화·정밀도와 원 거래를 연결해 재현할 수 있어야 한다. | 공급가액과 공급대가 기준이 다른 주문의 계산 추적 | [commerce-cart](https://docs.commercetools.com/api/projects/carts) |
| VENDOR-06 | 한 결제를 여러 판매자나 수익 항목으로 분배. 원 결제 기준 배분과 관련 차감·보정의 총액 및 통화를 대조한다. | 다중 판매자 주문의 수수료·배송비 합계 대조 | [stripe-transfer](https://docs.stripe.com/api/transfer_reversals) |
| VENDOR-07 | 할인을 포함한 판매자 정산. 할인 부담 주체·원 금액과 채택된 배분 정책을 정산 결과까지 추적할 수 있어야 한다. | 플랫폼 쿠폰과 판매자 쿠폰 혼용 후 반품 | [commerce-cart](https://docs.commercetools.com/api/projects/carts) |
| VENDOR-08 | 거래세·수수료를 따로 관리. 원 거래세·수수료·정산 금액의 명목과 산정 근거를 구분하며 합계 및 통화를 검산한다. | 세금 포함가와 수수료 세액이 함께 있는 정산 | [commerce-cart](https://docs.commercetools.com/api/projects/carts) |
| VENDOR-09 | 주문에 근거하여 판매 대금을 정산. 정산 항목을 해당 판매자·거래·조정 이력에 연결하고 중복 지급을 확인한다. | 동일 주문이 두 정산 기간에 포함됨 | [stripe-transfer](https://docs.stripe.com/api/transfer_reversals) |
| VENDOR-10 | 원 결제 조정이 이전 지급과 연결. 환불과 판매자 정산 조정·이체 취소의 관련 거래 및 기존 조정액을 대조한다. | 판매자 지급 완료 후 일부 환불 | [stripe-transfer](https://docs.stripe.com/api/transfer_reversals) |
| VENDOR-11 | 결제 분쟁이 정산에 영향. 분쟁의 실제 상태와 이미 처리한 환불·차감액을 추적한다. | 정산 후 차지백, 분쟁 승소 후 금액 복원 | [stripe-refund](https://docs.stripe.com/refunds) |
| VENDOR-12 | 판매자 대금 지급 요청을 재시도. 같은 지급 의도와 외부 이체 ID를 연결하고 지급 중복을 방지한다. | 이체 성공 응답 유실 후 재시도 | [stripe-idempotency](https://docs.stripe.com/api/idempotent_requests) |
| VENDOR-13 | 외부 지급 내역과 내부 정산을 대조. 원 거래·조정·지급 내역의 연결과 금액·통화·상태 불일치를 검출한다. | 지급 실패 또는 외부 이체 누락 | [finance-settlement](https://learn.microsoft.com/dynamics365/finance/cash-bank-management/settlement-overview) |
| VENDOR-14 | 복수 판매자가 한 주문을 이행. 판매자별 주문 항목 및 이행·환불·정산 집계가 소유 관계에 맞는지 확인한다. | 판매자 한 곳의 주문만 취소 | [commerce-order](https://docs.commercetools.com/api/projects/orders) |
| VENDOR-15 | 차감 또는 음수 잔액이 발생. 실제 부족 잔액·조정액을 보존하고 정책상 처리 없이 성공 지급 또는 소멸로 기록하지 않는다. | 환불액이 해당 판매자 미지급 잔액 초과 | [stripe-transfer](https://docs.stripe.com/api/transfer_reversals) |
| VENDOR-16 | 지급 또는 정산 승인 통제. 승인된 대상·금액·계좌 버전과 실행 직전 실제 대상을 확인하며 승인 없는 변경을 차단한다. | 승인 후 지급 계좌 또는 금액 변경 | [owasp-function](https://owasp.org/API-Security/editions/2023/en/0xa5-broken-function-level-authorization/) |
| VENDOR-17 | 판매자별 조회 및 내보내기. 화면과 API, CSV, 비동기 보고서의 데이터 범위가 동일한 소유권 제약을 따른다. | 직접 보고서 URL이나 필터 변경으로 타사 내역 요청 | [owasp-object](https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/) |
| VENDOR-18 | 정산 계약 또는 수수료 정책 변경. 거래에 실제로 적용한 정책 판과 효력 시점을 보존하고 변경 후 과거 거래를 설명할 수 있어야 한다. | 월 중 수수료 변경 뒤 이전 주문 재정산 | [crm-audit](https://learn.microsoft.com/en-us/power-platform/admin/manage-dataverse-auditing) |

## ERP

| ID | 적용 조건과 검사 | 실제 확인 사례 | 근거 |
|---|---|---|---|
| ERP-01 | 복식부기 전표를 작성. 채택한 회계 통화의 차변과 대변, 연결 보정액이 대조 가능하고 전표가 균형을 유지한다. | 라인 추가·세금·환율 보정 포함 전표 | [finance-settlement](https://learn.microsoft.com/dynamics365/finance/cash-bank-management/settlement-overview) |
| ERP-02 | 외화 전표 또는 금액 변환. 원 거래 통화, 적용 환율·시점 및 회계 통화 금액을 함께 보존한다. | 외화 결제와 다른 환율 시점의 역분개 | [finance-settlement](https://learn.microsoft.com/dynamics365/finance/cash-bank-management/settlement-overview) |
| ERP-03 | 회계 기간 통제가 존재. 게시 시점의 기간 상태와 실제 허용된 권한을 확인하고 변경·역분개 시 관련 기간을 추적한다. | 마감된 기간의 전표 변경·취소 요청 | [finance-reverse](https://learn.microsoft.com/en-us/dynamics365/finance/general-ledger/reverse-journal-posting) |
| ERP-04 | 게시 완료된 전표를 정정. 원 전표와 정정·역분개를 연결하고 원 이력과 실제 변동 금액을 재현할 수 있어야 한다. | 게시 후 오류 수정에 원 거래 이력이 사라짐 | [finance-reverse](https://learn.microsoft.com/en-us/dynamics365/finance/general-ledger/reverse-journal-posting) |
| ERP-05 | 외부 송장 또는 전표를 수신. 원 공급자·외부 식별자 및 포스팅 이력으로 같은 문서를 중복 반영하지 않는다. | 수신 API 성공 응답 유실 뒤 동일 매입 송장 재수신 | [stripe-idempotency](https://docs.stripe.com/api/idempotent_requests) |
| ERP-06 | 발주·입고·청구를 연결. 수량·단위·거래 품목이 실제 원 발주 및 입고 항목과 대응하고 허용 차이는 추적된다. | 부분 입고 후 전체 청구 요청 | [finance-match](https://learn.microsoft.com/en-us/dynamics365/finance/accounts-payable/accounts-payable-invoice-matching) |
| ERP-07 | 발주·입고·송장 매칭 정책이 존재. 설정된 매칭 기준과 차이 허용·예외 승인 근거를 실제 지급 처리에 적용한다. | 가격 차이·미입고 수량이 승인 없이 지급 | [finance-match](https://learn.microsoft.com/en-us/dynamics365/finance/accounts-payable/accounts-payable-invoice-matching) |
| ERP-08 | 단위 변환이 있는 물류·구매. 기본 단위, 판매·구매 단위 및 실제 변환 비율을 함께 보존하고 합계를 같은 단위로 비교한다. | 박스 2개와 개별 20개 재고 대사 | [finance-inventory](https://learn.microsoft.com/en-us/dynamics365/finance/general-ledger/inventory-posting-profiles) |
| ERP-09 | 가용 재고 및 할당 정책을 운영. 실제 수량·예약량·가용량에 적용되는 정의를 확인하고 동시 차감에서 정의된 제한을 유지한다. | 마지막 재고 경쟁, 정책상 허용된 백오더 | [commerce-inventory](https://docs.commercetools.com/learning-model-your-product-catalog/inventory-modeling/cart-inventory) |
| ERP-10 | 개별 시리얼 또는 로트 추적이 존재. 동일 시리얼의 동시 위치 및 소유 상태가 모순되지 않으며 로트 이동 이력을 연결한다. | 같은 고유 시리얼이 두 창고에서 출고 | [finance-inventory](https://learn.microsoft.com/en-us/dynamics365/finance/general-ledger/inventory-posting-profiles) |
| ERP-11 | 창고 간 물품 이동. 출고·운송 중·입고량을 같은 이동 식별자로 연결하며 실패나 부분 입고 차이를 추적한다. | 출고만 성공한 이동에서 두 창고 재고 대조 | [finance-inventory](https://learn.microsoft.com/en-us/dynamics365/finance/general-ledger/inventory-posting-profiles) |
| ERP-12 | 부분 입고 또는 반품. 원 주문·입고의 실제 수량과 조정 수량이 대응하고 반복 처리에서 중복 차감하지 않는다. | 입고 5개 중 2개 반품 후 같은 요청 재시도 | [finance-inventory](https://learn.microsoft.com/en-us/dynamics365/finance/general-ledger/inventory-posting-profiles) |
| ERP-13 | 채권·채무와 결제 항목을 관리. 원 송장·지급·보정에 실제 적용된 금액과 잔여 채권·채무를 일치시킨다. | 부분지급과 대손·보정 후 잔액 대사 | [finance-settlement](https://learn.microsoft.com/dynamics365/finance/cash-bank-management/settlement-overview) |
| ERP-14 | 수금·지급을 여러 송장에 배분. 동일 수금·지급의 적용액과 미적용 잔액을 추적하여 이중 배분을 방지한다. | 두 담당자가 같은 수금액을 서로 다른 송장에 정산 | [finance-settlement](https://learn.microsoft.com/dynamics365/finance/cash-bank-management/settlement-overview) |
| ERP-15 | GL과 보조 원장을 함께 운영. 원천 거래와 게시 전표를 연결하고 누락·중복·차이 및 조정 내역을 검출한다. | 재고 입고 내역은 있으나 게시 전표 없음 | [finance-inventory](https://learn.microsoft.com/en-us/dynamics365/finance/general-ledger/inventory-posting-profiles) |
| ERP-16 | 재고 원가 및 정산을 운영. 실제 적용한 원가법과 단가·거래 수량·조정 근거를 보존한다. | 소급 원가 조정 후 기존 출고 금액 대사 | [finance-inventory](https://learn.microsoft.com/en-us/dynamics365/finance/general-ledger/inventory-posting-profiles) |
| ERP-17 | 회계에 세금 항목을 게시. 실제 거래의 적용 세율·효력 시점·통화·계산 근거와 송장·전표 간 합계를 연결한다. | 기간 중 세율 변경 후 이전 송장 조회 | [commerce-cart](https://docs.commercetools.com/api/projects/carts) |
| ERP-18 | 배치 처리와 회계 게시가 연동. 부분 처리와 재시작 구간을 식별해 이미 확정한 원 주문·송장을 다시 게시하지 않는다. | 배치 중 60번째 전표 이후 실패 후 재시작 | [stripe-idempotency](https://docs.stripe.com/api/idempotent_requests) |
| ERP-19 | 마스터 데이터 삭제·비활성화. 이전 거래의 참조·감사 무결성을 유지하고 비활성화 후 새 거래 허용 기준을 확인한다. | 삭제된 거래처의 과거 채무 조회 | [pg-constraints](https://www.postgresql.org/docs/current/ddl-constraints.html) |
| ERP-20 | 출고·청구·전표에 상이한 처리 시점이 있음. 발생한 실제 물류 사건·청구·포스팅 상태를 서로 연결해 누락·중복 또는 부적절한 집계를 찾는다. | 부분 출고에 대한 중복 송장 또는 출고 후 미청구 | [finance-posting](https://learn.microsoft.com/en-us/dynamics365/finance/general-ledger/sales-order-posting) |

## CRM

| ID | 적용 조건과 검사 | 실제 확인 사례 | 근거 |
|---|---|---|---|
| CRM-01 | 고객 데이터를 여러 경로로 등록. 업무 식별자를 유지하고 동일 고객의 중복 생성 또는 다른 사람 기록의 잘못된 병합을 검출한다. | 같은 이메일을 사용하는 서로 다른 두 고객 | [crm-dedup](https://learn.microsoft.com/en-us/dynamics365/customer-engagement/admin/set-up-duplicate-detection-rules-keep-data-clean) |
| CRM-02 | 고객 또는 연락처 병합. 병합 전 원 식별자·활동·거래 연결 및 선택 근거를 보존한다. | 병합 후 기존 주문과 상담 이력 조회 | [crm-unify](https://learn.microsoft.com/en-us/dynamics365/customer-insights/data/data-unification) |
| CRM-03 | 이미 통합된 프로필이 다시 분리될 수 있음. 옛 식별자와 새 프로필 간 원본 연결을 추적하고 이전 활동이 잘못 넘어가지 않도록 검증한다. | 정정된 연락처로 프로필을 분리 | [crm-unify](https://learn.microsoft.com/en-us/dynamics365/customer-insights/data/data-unification) |
| CRM-04 | 리드를 고객·계정·영업 기회로 전환. 같은 전환의 중복 실행을 방지하고 생성된 대상 및 이전 활동을 연결한다. | 전환 성공 응답 유실 후 리드 재전환 | [stripe-idempotency](https://docs.stripe.com/api/idempotent_requests) |
| CRM-05 | 담당자나 소유 관계 변경. 조회·수정·연락 권한 및 연관 업무의 책임이 승인된 변경과 일치한다. | 부서 이동 뒤 이전 담당자가 고객 열람 | [owasp-object](https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/) |
| CRM-06 | 연락 목적 및 채널별 동의·거부 정책 존재. 실제 발송 시 적용되는 연락처·목적·채널의 유효 동의 상태를 조회한다. | 이메일 수신 동의와 SMS 거부를 동시에 저장 | [crm-consent](https://learn.microsoft.com/en-us/dynamics365/customer-insights/journeys/real-time-marketing-compliance-settings) |
| CRM-07 | 예약 발송 또는 배치 캠페인. 큐 등록 뒤 동의·거부가 바뀌어도 실제 발송 전에 유효한 정책 상태를 재확인한다. | 캠페인 등록 후 발송 전 수신거부 | [crm-consent](https://learn.microsoft.com/en-us/dynamics365/customer-insights/journeys/real-time-marketing-compliance-settings) |
| CRM-08 | 동의 또는 민감한 고객 정보 변경. 변경 주체·시점·원인·실제 적용 범위를 추적할 수 있게 한다. | 상담원이 고객 동의 상태를 변경한 이력 확인 | [crm-audit](https://learn.microsoft.com/en-us/power-platform/admin/manage-dataverse-auditing) |
| CRM-09 | 고객 데이터 조회·내보내기·로그 처리. 업무 목적에 필요한 데이터 범위만 권한과 소유 범위에 맞게 노출한다. | CSV 및 오류 로그에서 타사 고객 정보 확인 | [owasp-object](https://owasp.org/API-Security/editions/2023/en/0xa1-broken-object-level-authorization/) |
| CRM-10 | 고객 삭제·탈퇴 또는 비활성화. 승인된 보존·삭제·익명화 정책을 연관 주문·상담·동의·정산 자료와 함께 적용한다. | 탈퇴 고객 과거 주문 조회·자동 발송 제외 여부 | [pg-constraints](https://www.postgresql.org/docs/current/ddl-constraints.html) |
| CRM-11 | 고객 식별용 문자열을 정규화. 정규화와 실제 개인 동일성 판단을 구분하여 서로 다른 고객을 무심코 합치지 않는다. | 동일 이름, 가족 공용 이메일 및 변경 전화번호 | [crm-dedup](https://learn.microsoft.com/en-us/dynamics365/customer-engagement/admin/set-up-duplicate-detection-rules-keep-data-clean) |
| CRM-12 | 고객 또는 영업 기회 상태를 이벤트로 갱신. 전이의 원인·버전과 이전 상태를 확인하고 순서 변경에 안전하게 처리한다. | 진행 완료 후 오래된 초기 단계 이벤트 도착 | [stripe-webhook](https://docs.stripe.com/webhooks) |
| CRM-13 | 고객 세그먼트가 동의·상태를 바탕으로 생성. 세그먼트를 만든 시점과 실제 실행 시점의 차이를 검출하고 제외 대상 조건을 적용한다. | 오래된 세그먼트에서 수신 거부 고객 제외 | [crm-consent](https://learn.microsoft.com/en-us/dynamics365/customer-insights/journeys/real-time-marketing-compliance-settings) |
| CRM-14 | 외부 고객 목록을 가져오거나 동기화. 원본 식별자 및 처리 이력을 기준으로 재시도에서 중복 생성과 의도하지 않은 덮어쓰기를 방지한다. | 동일 고객 CSV 두 번 업로드 | [crm-dedup](https://learn.microsoft.com/en-us/dynamics365/customer-engagement/admin/set-up-duplicate-detection-rules-keep-data-clean) |
| CRM-15 | 복수 원본 필드를 통합. 어떤 원본과 선택 규칙으로 값을 채택했는지 연결하고 상충 값의 처리 근거를 유지한다. | ERP 주소와 CRM 최신 주소가 다름 | [crm-unify](https://learn.microsoft.com/en-us/dynamics365/customer-insights/data/data-unification) |
| CRM-16 | 상담·활동 이력을 고객 및 사건에 연결. 정확한 고객·사건·시각·활동 ID를 보존하고 중복·잘못된 고객 연결을 검출한다. | 상담 기록 이전 중 고객 ID 변경 | [crm-audit](https://learn.microsoft.com/en-us/power-platform/admin/manage-dataverse-auditing) |
| CRM-17 | 연락 수단 또는 계정 식별자가 변경. 이전 연락처의 동의나 인증 상태를 새로운 수단에 무조건 옮기지 않고 정책 기준에 따라 확인한다. | 고객 이메일 변경 이후 이전 동의 적용 여부 | [crm-consent](https://learn.microsoft.com/en-us/dynamics365/customer-insights/journeys/real-time-marketing-compliance-settings) |
| CRM-18 | 대량·이벤트 기반 연락 발송. 상태·동의 확인과 동일 의도의 중복 발송 방지를 함께 적용한다. | 이메일 발송 성공 후 응답 유실과 재시도 | [stripe-idempotency](https://docs.stripe.com/api/idempotent_requests) |
| CRM-19 | 상담 기록이나 티켓의 담당 조직이 변경. 업무 인계 후 관련 고객 자료의 권한과 책임, 기존 이력을 대조한다. | 고객센터 조직 이관 뒤 이전 조직의 티켓 편집 | [owasp-function](https://owasp.org/API-Security/editions/2023/en/0xa5-broken-function-level-authorization/) |

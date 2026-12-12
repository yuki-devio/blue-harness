## 화면 설계와 검증 기준

- 제목·본문·보조·오류·버튼 문구에 역할별 서체, 크기, 굵기, 행간과 자간을 연결한다. 화면 폭·언어·확대율에 맞춰 긴 제목, 큰 글자, 줄바꿈, 잘림과 전체 내용 접근을 확인한다. 글자 수는 실제 콘텐츠와 해당 영역의 폭으로 정한다.
- 컴포넌트 안쪽, 라벨과 컨트롤, 항목 사이, 그룹·섹션 사이의 간격을 나눠 기존 토큰에 연결한다. 동일한 역할은 같은 토큰을 쓴다. 밀도나 화면 폭에 따른 차이는 적용 범위·이유와 검증할 상태를 기록한다. [GOV.UK 간격 체계](https://design-system.service.gov.uk/styles/spacing/)
- 버튼·입력·목록·모달의 높이, 안쪽 여백, 모서리, 정렬, 의미별 색상, 주요 행동의 위계를 정한다. 기본·포커스·눌림·비활성·오류·진행 상태에서 이동, 취소, 복구가 일관적인지 확인한다. 네이티브 터치 영역과 웹 CSS 단위를 구별한다. [Apple 버튼 지침](https://developer.apple.com/design/human-interface-guidelines/buttons)
- 웹의 일반 텍스트는 명암비 4.5:1, 큰 텍스트는 3:1을 기준으로 적용 조건과 예외를 확인한다. 포인터 타깃은 24×24 CSS px 또는 해당 간격·예외 조건을 검토한다. 버튼의 시각적 크기와 실제 클릭 영역을 각각 측정한다. [WCAG 텍스트 명암비](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html) · [WCAG 타깃 크기](https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html)
- 사용자가 행간을 글자 크기의 1.5배, 단락 뒤 간격을 2배, 자간을 0.12em, 단어 간격을 0.16em으로 바꿔도 내용·기능이 유지되는지 적용 가능한 문자 체계에서 확인한다. 이 수치는 사용자 설정 내성을 시험하는 값이다. [WCAG 텍스트 간격](https://www.w3.org/WAI/WCAG22/Understanding/text-spacing.html)

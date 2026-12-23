# ERPNext 한국어 용어집과 번역 기준

## 문체
- 버튼, 메뉴, 라벨, 열 제목은 짧은 명사형으로 적는다. (Create → 생성, Add Row → 행 추가)
- 설명과 메시지는 합니다체로 적는다. 지시는 "~하세요", 오류는 "~할 수 없습니다"로 끝낸다.
- 원문에 마침표가 있으면 번역에도 찍는다. 원문의 앞뒤 공백을 그대로 둔다.
- 영어 어순을 따라간 직역, "당신의", "그것은", 불필요한 "~에 대한", "~되어지다"를 쓰지 않는다.
- 조사는 자리표시자의 값을 알 수 없을 때 을(를), 이(가), 은(는), (으)로로 적는다. 문장을 바꿔 조사를 피할 수 있으면 그쪽을 택한다.
- `{0}`, `{{ x }}`, `{% %}`, `%s`, HTML 태그와 속성, URL, 코드, 필드명은 원문 그대로 둔다. 순서는 한국어 어순에 맞게 바꿀 수 있다.
- DocType 이름이 문장에 나오면 아래 용어로 번역한다. 제품명(ERPNext, Frappe, Google 등), API, URL, HTML, CSS, JSON, SMTP, OAuth, DocType, BOM, POS는 영문으로 둔다.
- 외래어는 표준 표기를 쓴다. 워크플로, 메시지, 콘텐츠, 데이터, 웹훅, 대시보드, 레이아웃, 캐시.

## 문서 상태와 동작
| 원문 | 번역 | 참고 |
|---|---|---|
| Draft / Submitted / Cancelled | 임시 저장 / 확정됨 / 취소됨 | |
| Submit | 확정 | 전표를 확정해 장부에 반영하는 동작. 설문, 의견, 웹 양식을 보내는 문맥은 "제출" |
| Cancel | 취소 | |
| Amend / Amended From | 정정 / 정정 전 문서 | |
| Save / Edit / Delete / Duplicate | 저장 / 편집 / 삭제 / 복제 | |
| Enabled / Disabled | 사용 / 사용 중지 | |
| Is ... (체크박스) | "~ 여부" 또는 명사 | Is Group → 그룹 여부 |
| Mandatory / Required | 필수 | Required Qty는 필요 수량 |
| Default | 기본값, 기본 ~ | |
| Closed / Completed / Stopped / On Hold | 마감 / 완료 / 중지 / 보류 | |
| Overdue / Paid / Unpaid / Partly Paid | 연체 / 결제 완료 / 미결제 / 일부 결제 | |
| Return | 반품 | |

## 영업과 구매
| 원문 | 번역 | 참고 |
|---|---|---|
| Selling / Sales, Buying / Purchase | 영업(판매) / 구매 | 모듈명 Selling은 영업, Buying은 구매 |
| Quotation / Supplier Quotation / Request for Quotation | 견적서 / 공급업체 견적서 / 견적 요청서 | |
| Sales Order | 수주서 | 수식어는 "수주": 수주 품목, 수주일, 수주 수량 |
| Purchase Order | 발주서 | 수식어는 "발주": 발주 품목, 발주일 |
| Sales Invoice / Purchase Invoice | 매출 청구서 / 매입 청구서 | "송장"은 택배 운송장과 혼동되므로 쓰지 않는다 |
| Invoice / Billing / Billed | 청구서 / 청구 / 청구됨 | |
| Delivery Note | 납품서 | 수식어 Delivery는 납품. Delivery Date 납기일 |
| Purchase Receipt | 입고 전표 | Received Qty 입고 수량 |
| Material Request | 자재 요청서 | |
| Blanket Order | 포괄 계약 | |
| Customer / Supplier / Party | 고객 / 공급업체 / 거래처 | Party Type 거래처 유형 |
| Lead / Prospect / Opportunity / Campaign | 리드 / 가망 고객 / 영업 기회 / 캠페인 | |
| Territory / Sales Person / Sales Partner | 영업 지역 / 영업 담당자 / 판매 파트너 | |
| Commission | 판매 수수료 | |
| Price List / Pricing Rule / Discount | 가격표 / 가격 규칙 / 할인 | |
| Rate | 단가 | 세금은 세율, 환율은 환율 |
| Amount / Qty | 금액 / 수량 | |
| Net Total / Net Amount / Net Rate | 공급가액 합계 / 공급가액 / 공급 단가 | 세금 제외 금액 |
| Total Taxes and Charges | 세금 및 부대비용 합계 | |
| Grand Total / Rounded Total | 총 합계 / 단수 조정 후 합계 | |
| Taxes and Charges | 세금 및 부대비용 | |
| Shipping / Shipment | 배송 / 배송 건 | |
| Drop Ship | 직송 | |

## 회계
| 원문 | 번역 | 참고 |
|---|---|---|
| Account | 계정 | 은행 계좌는 "계좌", 로그인은 "계정" |
| Chart of Accounts | 계정과목표 | |
| Voucher / Voucher No / Voucher Type | 전표 / 전표 번호 / 전표 유형 | |
| Journal Entry | 분개 전표 | |
| Payment Entry | 입출금 전표 | |
| Payment / Payment Request / Payment Terms | 결제(지급) / 결제 요청서 / 결제 조건 | 공급업체에 주는 문맥은 "지급" |
| Mode of Payment | 결제 수단 | |
| General Ledger / GL Entry | 총계정원장 / 총계정원장 항목 | |
| Payment Ledger | 채권·채무 원장 | |
| Debit / Credit | 차변 / 대변 | Credit Limit 여신 한도, Credit Card 신용카드 |
| Credit Note / Debit Note | 대변표 / 차변표 | |
| Accounts Receivable / Payable | 매출채권 / 매입채무 | |
| Outstanding | 미결제 | Outstanding Amount 미결제 금액 |
| Advance | 선수금(고객) / 선급금(공급업체) | 구분할 수 없으면 "선수금·선급금" |
| Allocate / Reconcile | 배분 / 대사 | Bank Reconciliation 은행 대사, Payment Reconciliation 채권·채무 상계 |
| Write Off | 제각 | |
| Round Off | 단수 조정 | |
| Posting Date / Posting Time | 전표일자 / 전표 시간 | |
| Due Date | 결제 기한 | 업무 문맥은 마감일 |
| Fiscal Year / Accounting Period / Period Closing | 회계연도 / 회계 기간 / 기간 마감 | |
| Cost Center / Accounting Dimension | 코스트 센터 / 회계 차원 | |
| Finance Book | 회계 장부 | |
| Opening / Closing | 기초 / 기말 | Opening Stock 기초 재고 |
| Balance | 잔액 | 수량은 "잔량" |
| Balance Sheet / Profit and Loss / Cash Flow / Trial Balance | 재무상태표 / 손익계산서 / 현금흐름표 / 시산표 | |
| Asset / Liability / Equity / Income / Expense | 자산 / 부채 / 자본 / 수익 / 비용 | |
| Revenue / Gross Profit / Net Profit | 매출 / 매출총이익 / 당기순이익 | |
| Deferred Revenue / Deferred Expense | 이연수익 / 이연비용 | |
| Accrual / Provisional | 발생 / 잠정 | |
| Depreciation / Scrap Asset / Disposal | 감가상각 / 자산 폐기 / 처분 | |
| Capital Work in Progress | 건설중인자산 | |
| Exchange Rate / Exchange Gain or Loss | 환율 / 외환차손익 | 미실현은 외화환산손익 |
| Tax ID | 사업자등록번호 | |
| Tax Withholding | 원천징수 | |
| VAT | 부가가치세 | |
| Dunning | 독촉장 | |
| Budget / Variance | 예산 / 차이 | |
| Subscription | 구독 | |

## 재고
| 원문 | 번역 | 참고 |
|---|---|---|
| Stock | 재고 | "주식"은 Share. Share Transfer 주식 양도 |
| Item / Item Code / Item Group / Item Name | 품목 / 품목 코드 / 품목 그룹 / 품목명 | "항목"은 목록의 한 줄(entry)일 때만 |
| Stock Entry | 재고 전표 | |
| Stock Ledger / Stock Ledger Entry | 재고 수불부 / 재고 수불 내역 | |
| Stock Reconciliation | 재고 실사 | |
| Stock Balance | 재고 현황 | |
| Material Receipt / Issue / Transfer | 자재 입고 / 자재 출고 / 자재 이동 | Issue가 문의면 "이슈" |
| Warehouse / Bin / Transit | 창고 / 재고 위치 / 이동 중 | |
| UOM / Stock UOM / Conversion Factor | 단위 / 재고 단위 / 환산 계수 | |
| Valuation / Valuation Rate | 재고 평가 / 평가 단가 | |
| FIFO / LIFO / Moving Average | 선입선출 / 후입선출 / 이동평균 | |
| Batch / Serial No / Serial and Batch Bundle | 배치 / 일련번호 / 일련번호·배치 묶음 | |
| Actual / Projected / Reserved / Ordered Qty | 현재고 / 예상 재고 / 예약 수량 / 발주 수량 | |
| Reorder Level / Safety Stock / Lead Time | 재주문점 / 안전 재고 / 리드 타임 | |
| Landed Cost / Landed Cost Voucher | 취득 부대비용 / 취득 부대비용 전표 | |
| Pick List / Packing Slip / Packed Item | 피킹 목록 / 포장 명세서 / 포장 품목 | |
| Putaway Rule | 적치 규칙 | |
| Quality Inspection | 품질 검사 | |
| Accepted / Rejected | 합격 / 불합격 | 승인 문맥은 승인 / 거부 |
| Variant / Attribute / Template | 옵션 품목 / 속성 / 템플릿 | |

## 생산
| 원문 | 번역 | 참고 |
|---|---|---|
| Manufacturing / Manufacture | 생산 / 제조 | |
| BOM | BOM | |
| Work Order / Job Card | 작업지시서 / 작업 카드 | |
| Operation / Routing / Workstation | 공정 / 공정 순서 / 작업장 | |
| Production Plan / Master Production Schedule | 생산 계획 / 기준생산계획 | |
| Finished Good / Semi Finished / Raw Material | 완제품 / 반제품 / 원자재 | |
| Work In Progress | 재공품 | |
| Scrap / Process Loss | 스크랩 / 공정 손실 | |
| Subcontracting / Subcontractor | 외주 / 외주업체 | |
| Backflush | 백플러시 | |
| Downtime / Capacity Planning | 비가동 시간 / 능력 계획 | |

## 인사, 프로젝트, 지원
| 원문 | 번역 |
|---|---|
| Employee / Department / Designation / Branch | 직원 / 부서 / 직책 / 지점 |
| Holiday List / Timesheet / Shift | 휴일 목록 / 작업 시간표 / 근무조 |
| Project / Task / Milestone | 프로젝트 / 작업 / 마일스톤 |
| Issue / Service Level Agreement / Warranty Claim | 이슈 / 서비스 수준 계약(SLA) / 보증 청구 |
| Maintenance / Maintenance Visit / Appointment | 유지보수 / 유지보수 방문 / 예약 |

## 시스템 (Frappe)
| 원문 | 번역 | 참고 |
|---|---|---|
| Document / Record / Field / Value | 문서 / 레코드 / 필드 / 값 | |
| Label / Description / Options | 라벨 / 설명 / 옵션 | |
| Child Table / Parent | 하위 테이블 / 상위 | |
| Role / Permission / User | 역할 / 권한 / 사용자 | |
| Workspace / Desk / Sidebar / Awesomebar | 워크스페이스 / 데스크 / 사이드바 / 통합 검색창 | |
| Workflow / Workflow State / Action | 워크플로 / 워크플로 상태 / 작업(동작) | |
| Naming Series / Document Naming | 채번 규칙 / 문서 채번 | |
| Print Format / Letter Head | 인쇄 양식 / 레터헤드 | |
| Report / List View / Dashboard / Chart | 보고서 / 목록 보기 / 대시보드 / 차트 | |
| Assign / Assignment / Assigned To | 배정 / 배정 / 담당자 | |
| Notification / Email Account / Email Queue | 알림 / 이메일 계정 / 이메일 발송 대기열 | |
| Web Form / Web Page / Portal | 웹 양식 / 웹 페이지 / 포털 | |
| Customize Form / Custom Field / Property Setter | 양식 사용자 지정 / 사용자 지정 필드 / 속성 설정 | |
| Client Script / Server Script | 클라이언트 스크립트 / 서버 스크립트 | |
| Data Import / Export | 데이터 가져오기 / 내보내기 | |
| Scheduler / Background Job / Queue | 스케줄러 / 백그라운드 작업 / 대기열 | |
| Log / Error Log | 로그 / 오류 로그 | |
| Tag / Comment / Attachment / Follow | 태그 / 댓글 / 첨부 파일 / 팔로우 | |
| Login / Log out / Sign up | 로그인 / 로그아웃 / 회원 가입 | |
| Two Factor Authentication | 2단계 인증 | |
| Section Break / Column Break | 섹션 나누기 / 열 나누기 | |

## 추가로 확정한 용어
| 원문 | 번역 | 원문 | 번역 |
|---|---|---|---|
| Automation Flow | 자동화 플로 | Navbar | 내비게이션 바 |
| Global Search | 전체 검색 | Breadcrumb | 이동 경로 |
| Prepared Report | 사전 생성 보고서 | Header / Footer | 머리글 / 바닥글 |
| Integration | 연동 | Dock | Dock |
| Provider | 공급자 | Snippet | 스니펫 |
| Administrator (계정) | 최고 관리자(Administrator) | Onboarding | 온보딩 |
| Credentials / Secret / Refresh Token | 인증 정보 / 시크릿 / 갱신 토큰 | Discard (문서) | 폐기 |
| Raw Printing | Raw 인쇄 | Standard | 표준 |
| Proforma Invoice | 견적 청구서 | Clearance Date | 정산일 |
| Repost | 재전기 | Category (분류 체계) | 분류 |
| Source / Target Warehouse | 출고 / 입고 창고 | Stock Value | 재고 금액 |
| Subcontracting Order / Inward Order / Receipt | 외주 발주서 / 외주 수탁 주문서 / 외주 입고 전표 | Secondary Item | 보조 품목 |
| Lost / Won | 실주 / 수주 | Payment Order | 지급 지시서 |
| Product Bundle | 묶음 상품 | Delivery Trip | 배송 운행 |
| POS Opening / Closing Entry | POS 개시 / 마감 전표 | Match (은행) | 매칭 |
| Flow (AI 기능 이름) | Flow | Agent / Sub-agent | 에이전트 / 하위 에이전트 |
| Model / Prompt / Token (AI) | 모델 / 프롬프트 / 토큰 | Tool / Tool call | 도구 / 도구 호출 |
| Knowledge source / Embedding | 지식 소스 / 임베딩 | Memory (AI) | 메모리 |
| Conversation / Chat / Thread | 대화 / 채팅 / 스레드 | Island (화면 구성요소) | Island |
| Mailbox / Inbox | 메일함 / 받은 메일함 | App password | 앱 비밀번호 |

## 인사와 급여
| 원문 | 번역 | 참고 |
|---|---|---|
| Employee / Employee Checkin | 직원 / 출퇴근 기록 | Check-in 출근, Check-out 퇴근 |
| Attendance / Attendance Request | 근태 / 근태 정정 신청 | Present 출근, Absent 결근, Half Day 반일, Work From Home 재택근무, On Leave 휴가 |
| Leave / Leave Type / Leave Application | 휴가 / 휴가 유형 / 휴가 신청서 | Leaves 휴가 일수 |
| Leave Allocation / Leave Policy / Leave Period | 휴가 부여 / 휴가 정책 / 휴가 기간 | Allocated 부여됨 |
| Leave Encashment / Compensatory Leave Request | 미사용 휴가 수당 / 대체 휴가 신청 | Encash 수당 지급 |
| Leave Without Pay (LWP) / Leave Block List | 무급 휴가 / 휴가 제한일 | Loss of Pay도 무급 휴가 |
| Carry Forward / Earned Leave | 이월 / 발생 휴가 | |
| Holiday List / Weekly Off | 휴일 목록 / 주휴일 | |
| Shift / Shift Type / Shift Assignment / Shift Request | 근무조 / 근무 유형 / 근무 배정 / 근무 변경 신청 | Shift Schedule 근무 일정, Roster 근무표 |
| Overtime / Overtime Slip / Overtime Type | 초과근무 / 초과근무 내역서 / 초과근무 유형 | |
| Payroll / Payroll Entry / Payroll Period | 급여 / 급여 일괄 처리 / 급여 기준연도 | Payroll Date 급여 기준일, Payroll Frequency 급여 주기 |
| Salary Slip | 급여명세서 | |
| Salary Structure / Salary Structure Assignment | 급여 체계 / 급여 체계 배정 | |
| Salary Component / Additional Salary | 급여 항목 / 추가 급여 | |
| Earning / Deduction | 지급 항목 / 공제 항목 | |
| Gross Pay / Total Deduction / Net Pay | 지급 합계 / 공제 합계 / 실수령액 | Base 기본급, Variable 변동급 |
| Working Days / Payment Days | 근무일수 / 급여 계산일수 | |
| Income Tax Slab / Tax Exemption | 소득세 구간 / 소득 공제 | Exemption Declaration 공제 신고, Proof 증빙 |
| Arrear / Payroll Correction / Salary Withholding | 소급 급여 / 급여 정정 / 급여 지급 보류 | |
| Gratuity / Retention Bonus / Incentive | 퇴직금 / 근속 상여금 / 성과급 | |
| Benefit / Flexible Benefits | 복리후생 / 선택적 복리후생 | |
| Bank Entry / Accrual | 은행 전표 / 미지급 급여 계상 | |
| Expense Claim / Expense Claim Type | 경비 청구서 / 경비 유형 | Sanctioned Amount 승인 금액, Claimed 청구 금액 |
| Employee Advance / Travel Request / Itinerary | 직원 가지급금 / 출장 신청서 / 일정 | |
| Appraisal / Appraisal Cycle / Goal / KRA | 인사 평가 / 평가 주기 / 목표 / 핵심 성과 영역 | Self Appraisal 자기 평가 |
| Job Opening / Job Applicant / Job Offer | 채용 공고 / 지원자 / 채용 제안서 | Job Requisition 채용 요청, Staffing Plan 인력 계획 |
| Interview / Interview Round / Interviewer | 면접 / 면접 단계 / 면접관 | |
| Onboarding / Separation / Exit Interview | 입사 절차 / 퇴사 절차 / 퇴사 면담 | |
| Date of Joining / Relieving Date | 입사일 / 퇴사일 | |
| Full and Final Statement / Settlement | 퇴직 정산서 / 퇴직 정산 | |
| Promotion / Transfer / Grievance / Training | 승진 / 인사이동 / 고충 처리 / 교육 | |
| Employee Referral / Skill Map | 직원 추천 / 보유 기술 | |
| Reports To / Approver | 상급자 / 승인자 | Leave Approver 휴가 승인자 |
| Vehicle Log / Daily Work Summary | 차량 운행 일지 / 일일 업무 보고 | |

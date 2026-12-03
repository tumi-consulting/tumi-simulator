# TUMI 재개발 매수 시뮬레이터 — 독립 웹사이트 패키지

피클(Pickle) 없이 어디서나 돌아가는 웹사이트입니다. 대표님과 직원분들이 브라우저 주소(`https://…`)로 접속해 쓰고, 화면 구성·계산식·브랜드 톤은 기존 미니앱 `mini-apps/meeting-simulator/` 그대로입니다.

- 카페 매물 링크(`naver.me/…` 공유 링크 또는 `cafe.naver.com/…` 주소)를 넣으면 제목·본문·**필수 고지정보**를 읽어 숫자를 채웁니다.
- **물건 종류**(`propertyType`)도 함께 읽습니다. 제목·`물건종류`/`건물종류` 칸·본문 어디에 적혀 있어도 `단독주택·다가구·다세대·연립·아파트·상가주택·근린생활시설·무허가·토지` 표준 표기로 바꿉니다(`단독`→`단독주택`, `빌라`/`다세대주택`→`다세대`, `다가구주택`→`다가구`, `무허가주택`→`무허가`, `근생`→`근린생활시설`). `무허가 단독주택`처럼 겹치면 `무허가`를 쓰고, `단독 진행`·`인근 아파트 시세`처럼 종류가 아닌 말은 잡지 않습니다. 입력부 `물건 종류` 칸과 1탭 칩(`단독주택·다가구·다세대·무허가·상가주택·아파트`)으로 직접 고칠 수 있고, 손님 전달용 카드 부제 맨 앞·PNG·카톡 요약에 `단독주택 · 대지 약 22평 / 전용 약 19평 · 현재 고시·추정치 기준`처럼 같은 순서로 나옵니다. 종류는 구역명(카드 제목)에 붙이지 않습니다.
- 물건 정보 · 카톡 매물 문구를 붙여넣어도 같은 규칙으로 읽습니다.
- 물건 정보 사진은 서버에 OCR 키(`OPENAI_API_KEY` 또는 `GEMINI_API_KEY`)가 있으면 읽습니다. 사진 1~8장을 **한 번의 Vision 호출**에 넣어 항목별 JSON(구역명·대지/전용면적·매매가·보증금·대출금·감정가·비례율·조합원분양가·예상시세·신청타입)을 바로 받고(`ocr.mode = "json"`), 호출·파싱이 실패하면 예전 글자 OCR + 정규식 파서로 자동 폴백합니다(`vision_fallback`에 사유). 보증금이 표에 적혀 있으면 매매가−초투 역산으로 덮어쓰지 않습니다.
- **금액 단위 환산은 모델이 아니라 서버(Python)가 합니다.** Vision에는 사진에 적힌 금액을 표기 그대로 문자열로 옮기게 하고(`"4,200,000,000"`, `"23억"`, `"36,264만원"`), 표의 공통 단위는 `unitHint`(`"만원"`·`"원"`·null)로 받습니다. 만원 환산은 `_manwon()`이 결정론적으로 처리합니다 — `억`·`조` 표기는 그대로 환산, `'원'`으로 끝나거나 1,000억원(10,000,000만원) 이상 숫자는 ÷10,000. 모델의 암산을 없애 자릿수(10배) 오류가 원천적으로 나지 않습니다. 감정가·조합원분양가가 매매가의 5배를 넘으면 10배 튐으로 보고 보정하고 `warnings`에 확인 문구를 남깁니다.
- 계산 결과 카드는 캡처 모드·인쇄(PDF 저장)·카톡 요약 복사를 지원합니다. 캡처 모드의 **📥 이미지 저장** 버튼은 카드를 고해상도 PNG(폭 1290px)로 그려 `TUMI_구역명.png`로 바로 내려받습니다(외부 라이브러리 없이 Canvas로 직접 그림, 앱 안 브라우저는 공유 시트로 대체).
- 계산식: 초기투자금 = 매매가 − (기보증금/대출금/둘 다 선택), **프리미엄(P) = 매매가 − 권리가액**(권리가액 = 감정평가액 × 비례율/100, 직접 입력도 동일), 추가분담금 = 조합원분양가 − 권리가액(음수면 환급금), 총 매수원가 = 매매가 + 추가분담금, 안전마진 = 신축 시세 − 총 매수원가. 카드 상단 타일은 **예상 프리미엄 (P)**·**준공까지 총 매수원가**, 세부내역에는 **예상 추가분담금/환급금**이 들어갑니다.
- 사진·링크·문구로 비례율이 **100%가 아닌 값**(예: 96%)이 들어오면 `비례율(96%)이 100%가 아닙니다` 모달로 **100% 맞추기 / 기존 정보대로 유지**를 묻고, 입력부 `추정 비례율` 아래 `[100% 맞추기] [원본 96%]` 칩으로 언제든 바꿀 수 있습니다. 대출금 모달과 동시에 걸리면 대출금 → 비례율 순서로 이어서 뜨고, 보증금이 0이고 대출금만 있으면 차감 기준을 `대출금만 빼기`로 자동 선택합니다(초투=실투자금).
- 표의 `임대: -`·`보증금 없음`은 **보증금 0원**으로, `매도인근저당`·`근저당`·`채권최고액`은 **대출금**으로 읽습니다. `실투자금`에서 보증금을 역산할 때는 대출금을 빼고 남은 만큼만 보증금으로 잡아 대출금이 보증금으로 중복 계산되지 않습니다.
- 필수고지정보에 대지지분과 전용면적이 둘 다 있으면 `대지 76.00㎡ / 전용 23.14㎡`처럼 함께 표시하고, **신청 타입**(`84타입` 등)은 기존 물건 면적과 분리해 카드의 `조합원분양가 (84타입)` 라벨에만 씁니다.
- 저장한 매물과 현재 조건은 각 브라우저의 `localStorage`에 남습니다(서버 저장 없음).

## 폴더 구성

```
tumi-simulator-web/
├─ app.py               Flask 앱 (Gunicorn 호환)
├─ static/index.html    화면 (반응형, localStorage 사용)
├─ tests/test_app.py    로컬 검증 테스트 (unittest)
├─ requirements.txt     flask · requests · gunicorn
├─ render.yaml          Render Blueprint
├─ Dockerfile           Docker 배포용
├─ Procfile             Heroku/Railway 등 Procfile 지원 서비스용
├─ .env.example         환경변수 예시
└─ .gitignore
```

## 로컬 실행

```bash
cd work/tumi-simulator-web
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python3 app.py            # http://127.0.0.1:5000
```

운영과 동일하게 띄우려면:

```bash
gunicorn app:app --workers 2 --threads 4 --timeout 120 --bind 0.0.0.0:8000
```

## 환경변수

| 이름 | 필수 | 설명 |
| --- | --- | --- |
| `NAVER_NID_AUT`, `NAVER_NID_SES` | 선택 | 네이버 로그인 쿠키. **일반 카페 주소**(`cafe.naver.com/real9990/46180`)를 읽을 때 필요합니다. 없으면 공유 링크(`naver.me/…`)만 동작합니다. |
| `NAVER_COOKIE` | 선택 | 위 두 쿠키 대신 `NID_AUT=…; NID_SES=…` 문자열 전체를 넣어도 됩니다. |
| `OPENAI_API_KEY` | 선택 | 화면 사진 OCR(OpenAI). 모델은 `OPENAI_VISION_MODEL`(기본 `gpt-4o-mini`). |
| `GEMINI_API_KEY` | 선택 | 화면 사진 OCR(Google). 모델은 `GEMINI_VISION_MODEL`(기본 `gemini-3.5-flash-lite`). |
| `RATE_LIMIT_PER_MIN` | 선택 | IP별 1분 요청 제한(기본 90, 0이면 해제). |
| `APP_USERNAME`, `APP_PASSWORD` | 선택 | 둘 다 넣으면 사이트 전체에 브라우저 기본 인증(아이디·비밀번호 창)이 걸립니다. 직원에게만 주소를 쓰게 하려면 설정하세요. `/api/health`는 배포 서비스 상태 체크를 위해 열려 있습니다. |
| `PORT` | 선택 | 로컬 실행 포트(기본 5000). 배포 서비스는 자동 주입합니다. |

### 네이버 카페 쿠키 넣는 법

1. PC 브라우저에서 네이버에 로그인하고 카페 가입 계정으로 들어갑니다.
2. 개발자도구(F12) → **Application → Cookies → `https://www.naver.com`**.
3. `NID_AUT`, `NID_SES` 값을 복사해 서버 환경변수에 넣습니다.
4. 쿠키는 오래 쓰면 만료됩니다. 일반 카페 주소가 갑자기 `login_required`로 실패하면 같은 방법으로 새 값을 넣습니다.

> 쿠키는 개인 계정 권한입니다. HTML·깃허브에 절대 넣지 말고, 배포 서비스의 환경변수(Secret)로만 넣으세요.

## 배포

### Render (가장 빠름)

1. 이 폴더를 깃허브 저장소에 올립니다.
2. Render → **New → Blueprint** → 저장소 선택. `render.yaml`을 읽어 서비스가 만들어집니다.
3. Environment에서 `NAVER_NID_AUT`·`NAVER_NID_SES`(또는 `NAVER_COOKIE`), 필요하면 OCR 키를 입력합니다.
4. 배포 후 `https://<서비스>.onrender.com` 접속, `/api/health`에서 설정 상태를 확인합니다.

### Docker

```bash
docker build -t tumi-simulator .
docker run -p 8000:8000 -e NAVER_NID_AUT=... -e NAVER_NID_SES=... tumi-simulator
```

## API

| 메서드 | 경로 | 설명 |
| --- | --- | --- |
| GET | `/` | 화면(`static/index.html`) |
| GET | `/api/health` | 상태. `cafe_auth_configured`, `ocr_configured`, `ocr_provider`, `version` |
| GET | `/api/load` | 예전 미니앱 호환용 상태 확인 |
| POST | `/api/parse-cafe` | `{"url": "..."}` → 제목·본문·필수고지정보·매물 수치 |
| POST | `/api/parse-text` | `{"text": "..."}` → 매물 수치 |
| POST | `/api/parse-image` | `{"images": ["data:image/jpeg;base64,...", ...]}`(또는 기존 `{"image": …}`, multipart `images` 다중 파일·`image` 한 장) → 사진을 한 번에 Vision에 넣어 항목별 JSON 추출(실패 시 글자 OCR + 정규식 폴백) |

카페 글 읽기 경로:

- `art=` 공유 토큰이 있는 주소(`naver.me/…` 포함) → **로그인 없이** 조회
- 일반 카페 주소 → 서버의 네이버 로그인 쿠키로 `article.cafe.naver.com` · `apis.naver.com` · 모바일/PC 웹을 차례로 조회
- 쿠키가 없으면 화면에 "공유 링크를 넣어 주세요" 안내를 돌려줍니다.

## 테스트

```bash
cd work/tumi-simulator-web
python3 -m unittest discover -s tests -v

# 실제 네이버 공유 링크까지 확인 (네트워크 필요)
LIVE_TEST=1 python3 -m unittest tests.test_app.LiveNetworkTest -v
```

## 보안·운영 메모

- 공개 주소이므로 링크를 모르는 사람에게 공유하지 마세요. 요청 제한(`RATE_LIMIT_PER_MIN`)이 켜져 있습니다.
- `APP_USERNAME`·`APP_PASSWORD`를 넣으면 사이트 전체에 기본 인증이 걸립니다. 검색 노출 방지를 위해 모든 응답에 `noindex` 헤더와 메타 태그가 붙습니다.
- 서버에는 매물 데이터를 저장하지 않습니다. 저장은 각자 브라우저에만 남습니다.
- OCR 키가 없으면 사진 기능만 "키 미설정" 안내를 냅니다. 링크·문구 채우기는 키 없이도 동작합니다.
- 사진은 화면에서 한 번에 6장, 서버에서는 최대 8장(한 장 10MB)까지 받습니다. 화면은 보내기 전에 1600px·JPEG로 줄여 올립니다.
- 문의: 투미재개발부동산중개법인 대표문의 02-2294-7777

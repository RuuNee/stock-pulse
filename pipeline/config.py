"""Central configuration for the Stock Pulse pipeline.

Everything tunable lives here: the tracked universe, news feeds, event
thresholds and LLM budget. See md파일/01-데이터소스.md for the verification
results behind the feed list.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from zoneinfo import ZoneInfo

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
# 감시 서버는 코드 폴더를 읽기 전용으로 돌린다(deploy/watch) — 캐시는 쓸 수 있는 곳으로 뺀다.
CACHE_DIR = Path(os.getenv("STOCK_PULSE_CACHE_DIR") or (ROOT / ".cache"))

KST = ZoneInfo("Asia/Seoul")
ET = ZoneInfo("America/New_York")

SITE_URL = os.getenv("SITE_URL", "https://stock-pulse-kappa-eight.vercel.app")

# --------------------------------------------------------------------------
# Brief 발송 창 (현지 시각)
#
# GitHub Actions 의 cron 은 "이 시각 이후 언젠가"라는 뜻이다. 이 저장소 실측
# 지연은 6~202분으로 널뛴다. 그래서 워크플로는 슬롯을 여러 개 예약해 두고,
# 실제로 깨어난 시각이 아래 창 안일 때만 발송한다 (pipeline/gate.py).
#
# 창 = 개장 75분 전 ~ 20분 전. 브리핑 생성이 1~3분이므로 도착은 개장 17~72분
# 전이 되고, 정상적인 지연 구간에서는 30분 전 근처에 떨어진다.
# --------------------------------------------------------------------------
MARKET_OPEN = {"KR": "09:00", "US": "09:30"}      # 현지 시각 (KST / ET)
BRIEF_WINDOW = {"KR": ("07:45", "08:40"), "US": ("08:15", "09:10")}

# 지각 발송 마감 (현지 시각).
#
# 2026-08-07 국장 브리핑이 통째로 안 나갔다. 슬롯 7개를 04:20~08:20 KST 에 240분
# 간격으로 깔아 뒀는데, 그날 GitHub 은 슬롯을 하나씩 밀어서 깨우지 않고 **한
# 덩어리로 모아** 09:44~10:45 KST 에 방출했다. 240분짜리 배치가 61분으로 접히면서
# 7개가 전부 창 뒤에 떨어졌고, gate 는 설계대로 전부 버렸다.
#
# 슬롯을 더 까는 것으로는 이 형태를 못 막는다 — 몰려서 늦으면 같이 늦는다. 그래서
# 창을 놓친 날은 "늦었다"고 표시해서라도 그날 한 번은 보낸다 (pipeline/gate.py
# `send_mode`). 마감을 개장 3시간 뒤로 잡은 이유: 그 뒤로는 "장전 브리핑"이라는
# 전제가 너무 무너져서, 보내는 쪽이 안 보내는 쪽보다 더 헷갈린다.
BRIEF_LATE_CUTOFF = {"KR": "12:00", "US": "12:30"}

# 창 전에 깨어난 슬롯이 끝내지 않고 창 시작까지 기다리는 최대 시간 (분).
#
# 2026-10 들어 스케줄러 지연이 창 너비(55분)를 한참 넘었다. 국장 슬롯은 3.5~4시간,
# 미장 슬롯은 6~6.7시간 밀려 깨어났고, 미장 브리핑은 10-06 부터 거의 매일 개장
# (09:30 ET) 뒤에 지각 발송됐다. 슬롯을 창 근처에 모아 두는 방식은 지연이 배치 폭을
# 넘으면 버티지 못한다. 그래서 슬롯을 하루 내내 2시간 간격으로 깔고, 창 시작 이만큼
# 안에 깨어난 슬롯은 **창 시작까지 기다렸다가** 보낸다 — 지연이 몇 시간이든 그 슬롯이
# 정시에 보낸다. 기다리는 실행은 동시성 그룹 때문에 시장마다 하나뿐이다.
# GitHub 호스트 러너 잡 한도(360분) 안에 기다림 + 생성(~5분)이 들어가야 한다.
#
# 240 → 330 (2026-11-03): 그날 GitHub 이 예약 실행을 대부분 버려서 미장 슬롯이 창 시작
# 283분 전(03:32 ET)에 하나 깨고 그 뒤로 안 깼다. 240분이면 그 슬롯이 그냥 끝난다.
# 잡 한도 360분에서 생성 여유 30분을 뺀 만큼까지 기다린다. 다른 워크플로가 깬 김에
# 브리핑을 불러 주는 것(.github/scripts/kick-briefs.sh)도 이 한도 안에서만 부른다.
BRIEF_MAX_WAIT_MIN = 330

# 국장 마감 브리핑 (2026-10-16 사용자 결정: 코스피가 ±2% 넘게 움직인 날에만).
#
# 장전 브리핑은 07:45~08:40 에 나가서 그날 장중 급락은 다음 날 아침에야 설명된다.
# 2026-10-15 코스피 -7.6% 날 "급락 이유가 뉴스에 없다"는 신고가 그것이었다. 매일 보내면
# 하루 세 통이 되어 소음이 되므로 큰 변동일만 — 그날은 저녁까지 기다릴 이유가 없다.
#
# 창은 넉넉하게 잡는다. 마감 직후가 가장 좋지만 GitHub 스케줄러가 3시간까지 밀리고,
# 늦게 와도 "왜 빠졌나"는 그날 저녁이면 여전히 쓸모 있다. 창을 넘기면 다음 날 아침
# 브리핑이 설명한다.
CLOSE_BRIEF_ENABLED = {"KR": True}
CLOSE_BRIEF_MIN_MOVE = 2.0                  # |코스피 등락률| % — 이 이상인 날만
CLOSE_BRIEF_WINDOW = {"KR": ("15:40", "20:30")}   # KST

# 정규장 종료. 시세 소스는 장중에도 "오늘" 봉을 주는데 그건 진행 중인 값이지
# 종가가 아니다. 이 시각이 지나야 그날 봉을 확정으로 취급한다 (util/dates.py
# `session_closed`, collect/prices.py `drop_unclosed`).
#
# GLOBAL(FX·원자재·코인)은 사실상 24시간 돌아서 "마감"이 없다. 그래도 기준이
# 하나는 있어야 하므로 US 종료에 맞춘다 — CL=F·GC=F·DX-Y.NYB 가 전부 미국
# 상장 선물/지수라 결제 스케줄이 거기에 붙어 있다. 그 결과 비트코인은 늘
# "직전 마감" 값이 되는데, 카드마다 기준이 다른 것보다는 낫다.
MARKET_CLOSE = {"KR": "15:30", "US": "16:00", "GLOBAL": "16:00"}
CLOSE_TZ_MARKET = {"KR": "KR", "US": "US", "GLOBAL": "US"}

# --------------------------------------------------------------------------
# Universe
#
# (code, display name, exchange, [aliases used for news matching])
# Aliases matter a lot for Korean news: articles say "삼전" or "하이닉스"
# far more often than the full registered name.
# --------------------------------------------------------------------------
KR_UNIVERSE: list[tuple[str, str, str, list[str]]] = [
    ("005930", "삼성전자", "KOSPI", ["삼전"]),
    ("000660", "SK하이닉스", "KOSPI", ["하이닉스"]),
    ("373220", "LG에너지솔루션", "KOSPI", ["LG엔솔", "엘지에너지솔루션"]),
    ("207940", "삼성바이오로직스", "KOSPI", ["삼바", "삼성바이오"]),
    ("005380", "현대차", "KOSPI", ["현대자동차"]),
    ("000270", "기아", "KOSPI", ["기아차"]),
    ("068270", "셀트리온", "KOSPI", []),
    ("035420", "NAVER", "KOSPI", ["네이버"]),
    ("035720", "카카오", "KOSPI", []),
    ("005490", "POSCO홀딩스", "KOSPI", ["포스코홀딩스", "포스코"]),
    ("105560", "KB금융", "KOSPI", ["국민은행", "KB금융지주"]),
    ("055550", "신한지주", "KOSPI", ["신한금융", "신한은행"]),
    ("006400", "삼성SDI", "KOSPI", []),
    ("051910", "LG화학", "KOSPI", []),
    ("012330", "현대모비스", "KOSPI", ["모비스"]),
    ("329180", "HD현대중공업", "KOSPI", ["현대중공업"]),
    ("012450", "한화에어로스페이스", "KOSPI", ["한화에어로"]),
    ("034020", "두산에너빌리티", "KOSPI", ["두산에너빌"]),
    ("352820", "하이브", "KOSPI", ["HYBE"]),
    ("259960", "크래프톤", "KOSPI", []),
    ("323410", "카카오뱅크", "KOSPI", ["카뱅"]),
    ("042700", "한미반도체", "KOSPI", []),
    ("196170", "알테오젠", "KOSDAQ", []),
    ("247540", "에코프로비엠", "KOSDAQ", ["에코프로BM"]),
    ("028300", "HLB", "KOSDAQ", ["에이치엘비"]),
    ("058470", "리노공업", "KOSDAQ", []),
    ("035900", "JYP Ent.", "KOSDAQ", ["JYP", "제이와이피"]),
    ("041510", "에스엠", "KOSDAQ", ["SM엔터", "SM엔터테인먼트"]),
    ("263750", "펄어비스", "KOSDAQ", []),
    ("039030", "이오테크닉스", "KOSDAQ", []),
    # --- 대형주 확장 ---
    ("010120", "LS ELECTRIC", "KOSPI", ["LS일렉트릭", "LS일렉", "엘에스일렉트릭"]),
    ("066570", "LG전자", "KOSPI", ["엘지전자"]),
    ("003550", "LG", "KOSPI", ["LG지주", "엘지"]),
    ("017670", "SK텔레콤", "KOSPI", ["SKT", "에스케이텔레콤"]),
    ("030200", "KT", "KOSPI", ["케이티"]),
    ("034730", "SK", "KOSPI", ["SK지주", "에스케이"]),
    ("096770", "SK이노베이션", "KOSPI", ["SK이노", "에스케이이노베이션"]),
    ("032830", "삼성생명", "KOSPI", []),
    ("000810", "삼성화재", "KOSPI", []),
    ("086790", "하나금융지주", "KOSPI", ["하나금융", "하나은행"]),
    ("316140", "우리금융지주", "KOSPI", ["우리금융", "우리은행"]),
    ("138040", "메리츠금융지주", "KOSPI", ["메리츠금융", "메리츠"]),
    ("015760", "한국전력", "KOSPI", ["한전", "한국전력공사"]),
    ("028260", "삼성물산", "KOSPI", []),
    ("009150", "삼성전기", "KOSPI", []),
    ("010130", "고려아연", "KOSPI", []),
    ("009830", "한화솔루션", "KOSPI", []),
    ("051900", "LG생활건강", "KOSPI", ["엘지생활건강", "LG생건"]),
    ("090430", "아모레퍼시픽", "KOSPI", ["아모레"]),
    ("036570", "엔씨소프트", "KOSPI", ["엔씨", "NC소프트", "NC"]),
    ("251270", "넷마블", "KOSPI", []),
    ("009540", "HD한국조선해양", "KOSPI", ["한국조선해양"]),
    ("042660", "한화오션", "KOSPI", ["대우조선해양"]),
    ("010140", "삼성중공업", "KOSPI", []),
    ("003490", "대한항공", "KOSPI", []),
    ("000100", "유한양행", "KOSPI", []),
    ("326030", "SK바이오팜", "KOSPI", ["에스케이바이오팜"]),
    ("454910", "두산로보틱스", "KOSPI", ["두산로보"]),
    ("277810", "레인보우로보틱스", "KOSDAQ", ["레인보우"]),
    ("112040", "위메이드", "KOSDAQ", []),
    ("293490", "카카오게임즈", "KOSDAQ", ["카겜"]),
    ("357780", "솔브레인", "KOSDAQ", []),
    ("240810", "원익IPS", "KOSDAQ", []),
    ("086520", "에코프로", "KOSDAQ", []),
]

US_UNIVERSE: list[tuple[str, str, str, list[str]]] = [
    ("AAPL", "Apple", "NASDAQ", ["애플"]),
    ("MSFT", "Microsoft", "NASDAQ", ["마이크로소프트"]),
    ("NVDA", "NVIDIA", "NASDAQ", ["엔비디아"]),
    ("GOOGL", "Alphabet", "NASDAQ", ["구글", "알파벳"]),
    ("AMZN", "Amazon", "NASDAQ", ["아마존"]),
    ("META", "Meta Platforms", "NASDAQ", ["메타"]),
    ("TSLA", "Tesla", "NASDAQ", ["테슬라"]),
    ("AVGO", "Broadcom", "NASDAQ", ["브로드컴"]),
    ("AMD", "AMD", "NASDAQ", ["에이엠디"]),
    ("NFLX", "Netflix", "NASDAQ", ["넷플릭스"]),
    ("JPM", "JPMorgan Chase", "NYSE", ["JP모건"]),
    ("V", "Visa", "NYSE", ["비자"]),
    ("MA", "Mastercard", "NYSE", ["마스터카드"]),
    ("UNH", "UnitedHealth", "NYSE", []),
    ("XOM", "Exxon Mobil", "NYSE", ["엑슨모빌"]),
    ("WMT", "Walmart", "NYSE", ["월마트"]),
    ("COST", "Costco", "NASDAQ", ["코스트코"]),
    ("LLY", "Eli Lilly", "NYSE", ["일라이릴리"]),
    ("ORCL", "Oracle", "NYSE", ["오라클"]),
    ("CRM", "Salesforce", "NYSE", ["세일즈포스"]),
    ("ADBE", "Adobe", "NASDAQ", ["어도비"]),
    ("INTC", "Intel", "NASDAQ", ["인텔"]),
    ("MU", "Micron", "NASDAQ", ["마이크론"]),
    ("TSM", "TSMC", "NYSE", ["TSMC", "대만반도체"]),
    ("ASML", "ASML", "NASDAQ", ["ASML"]),
    ("PLTR", "Palantir", "NASDAQ", ["팔란티어"]),
    ("COIN", "Coinbase", "NASDAQ", ["코인베이스"]),
    ("SMCI", "Super Micro", "NASDAQ", ["슈퍼마이크로"]),
    ("QQQ", "Invesco QQQ ETF", "NASDAQ", ["나스닥100 ETF"]),
    ("SPY", "SPDR S&P 500 ETF", "NYSE", ["S&P500 ETF"]),
    # --- 대형주 확장 ---
    ("BAC", "Bank of America", "NYSE", ["뱅크오브아메리카", "BofA"]),
    ("KO", "Coca-Cola", "NYSE", ["코카콜라"]),
    ("PEP", "PepsiCo", "NASDAQ", ["펩시코", "펩시"]),
    ("MCD", "McDonald's", "NYSE", ["맥도날드"]),
    ("DIS", "Disney", "NYSE", ["디즈니", "월트디즈니"]),
    ("BA", "Boeing", "NYSE", ["보잉"]),
    ("PFE", "Pfizer", "NYSE", ["화이자"]),
    ("MRK", "Merck", "NYSE", ["머크"]),
    ("ABBV", "AbbVie", "NYSE", ["애브비"]),
    ("CVX", "Chevron", "NYSE", ["셰브론"]),
    ("NKE", "Nike", "NYSE", ["나이키"]),
    ("QCOM", "Qualcomm", "NASDAQ", ["퀄컴"]),
    ("TXN", "Texas Instruments", "NASDAQ", ["텍사스인스트루먼트"]),
    ("CSCO", "Cisco", "NASDAQ", ["시스코"]),
    ("IBM", "IBM", "NYSE", ["아이비엠"]),
    ("UBER", "Uber", "NYSE", ["우버"]),
    ("SHOP", "Shopify", "NYSE", ["쇼피파이"]),
    ("SNOW", "Snowflake", "NYSE", ["스노우플레이크"]),
    ("CRWD", "CrowdStrike", "NASDAQ", ["크라우드스트라이크"]),
    ("ARM", "Arm Holdings", "NASDAQ", ["암홀딩스"]),
    ("MSTR", "MicroStrategy", "NASDAQ", ["마이크로스트래티지", "스트래티지"]),
    ("DELL", "Dell", "NYSE", ["델테크놀로지스"]),
    # --- 2026-08-04 확장 (심볼은 전부 FinanceDataReader 로 조회 확인) ---
    ("BRK-B", "Berkshire Hathaway", "NYSE", ["버크셔", "버크셔해서웨이"]),
    ("JNJ", "Johnson & Johnson", "NYSE", ["존슨앤드존슨"]),
    ("PG", "Procter & Gamble", "NYSE", ["P&G", "프록터앤갬블"]),
    ("HD", "Home Depot", "NYSE", ["홈디포"]),
    ("ABT", "Abbott", "NYSE", ["애보트"]),
    ("ACN", "Accenture", "NYSE", ["액센츄어"]),
    ("LIN", "Linde", "NASDAQ", ["린데"]),
    ("TMO", "Thermo Fisher", "NYSE", ["써모피셔"]),
    ("DHR", "Danaher", "NYSE", ["다나허"]),
    ("VZ", "Verizon", "NYSE", ["버라이즌"]),
    ("T", "AT&T", "NYSE", ["AT&T"]),
    ("CMCSA", "Comcast", "NASDAQ", ["컴캐스트"]),
    ("INTU", "Intuit", "NASDAQ", ["인튜이트"]),
    ("AMGN", "Amgen", "NASDAQ", ["암젠"]),
    ("GILD", "Gilead", "NASDAQ", ["길리어드"]),
    ("MRNA", "Moderna", "NASDAQ", ["모더나"]),
    ("NOW", "ServiceNow", "NYSE", ["서비스나우"]),
    ("ISRG", "Intuitive Surgical", "NASDAQ", ["인튜이티브서지컬"]),
    ("BKNG", "Booking Holdings", "NASDAQ", ["부킹홀딩스"]),
    ("GS", "Goldman Sachs", "NYSE", ["골드만삭스"]),
    ("MS", "Morgan Stanley", "NYSE", ["모건스탠리"]),
    ("BLK", "BlackRock", "NYSE", ["블랙록"]),
    ("AXP", "American Express", "NYSE", ["아멕스", "아메리칸익스프레스"]),
    ("C", "Citigroup", "NYSE", ["씨티그룹"]),
    ("WFC", "Wells Fargo", "NYSE", ["웰스파고"]),
    ("SCHW", "Charles Schwab", "NYSE", ["찰스슈왑"]),
    ("CAT", "Caterpillar", "NYSE", ["캐터필러"]),
    ("DE", "Deere", "NYSE", ["디어", "존디어"]),
    ("HON", "Honeywell", "NASDAQ", ["하니웰"]),
    ("GE", "GE Aerospace", "NYSE", ["GE", "제너럴일렉트릭"]),
    ("RTX", "RTX", "NYSE", ["레이시온"]),
    ("LMT", "Lockheed Martin", "NYSE", ["록히드마틴"]),
    ("UPS", "UPS", "NYSE", ["UPS"]),
    ("LOW", "Lowe's", "NYSE", ["로우스"]),
    ("SBUX", "Starbucks", "NASDAQ", ["스타벅스"]),
    ("CVS", "CVS Health", "NYSE", ["CVS"]),
    ("BMY", "Bristol-Myers Squibb", "NYSE", ["BMS", "브리스톨마이어스"]),
    ("AMAT", "Applied Materials", "NASDAQ", ["어플라이드머티어리얼즈"]),
    ("LRCX", "Lam Research", "NASDAQ", ["램리서치"]),
    ("KLAC", "KLA", "NASDAQ", ["KLA"]),
    ("ADI", "Analog Devices", "NASDAQ", ["아나로그디바이스"]),
    ("PANW", "Palo Alto Networks", "NASDAQ", ["팔로알토"]),
    ("ANET", "Arista Networks", "NYSE", ["아리스타"]),
    ("MRVL", "Marvell", "NASDAQ", ["마벨"]),
    ("ABNB", "Airbnb", "NASDAQ", ["에어비앤비"]),
    ("PYPL", "PayPal", "NASDAQ", ["페이팔"]),
    ("HOOD", "Robinhood", "NASDAQ", ["로빈후드"]),
    ("F", "Ford", "NYSE", ["포드"]),
    ("GM", "General Motors", "NYSE", ["GM", "제너럴모터스"]),
    ("NEE", "NextEra Energy", "NYSE", ["넥스트에라"]),
    ("PLD", "Prologis", "NYSE", ["프로로지스"]),
    ("AMT", "American Tower", "NYSE", ["아메리칸타워"]),
    ("SPOT", "Spotify", "NYSE", ["스포티파이"]),
    ("CEG", "Constellation Energy", "NASDAQ", ["컨스텔레이션에너지"]),
    ("VST", "Vistra", "NYSE", ["비스트라"]),
    ("APP", "AppLovin", "NASDAQ", ["앱러빈"]),
]

# --------------------------------------------------------------------------
# ETFs — tracked for price/chart/search only. Per-ticker news + event backfill
# are skipped (a basket's moves aren't explained by single-company news), so
# these are cheap to add in bulk. (code, name, "ETF", aliases)
# --------------------------------------------------------------------------
KR_ETF: list[tuple[str, str, str, list[str]]] = [
    ("069500", "KODEX 200", "ETF", ["코덱스200", "코덱스 200"]),
    ("102110", "TIGER 200", "ETF", ["타이거200"]),
    ("148020", "RISE 200", "ETF", []),
    ("278530", "KODEX 200TR", "ETF", []),
    ("277630", "TIGER 코스피", "ETF", ["코스피 ETF"]),
    ("229200", "KODEX 코스닥150", "ETF", ["코덱스 코스닥150"]),
    ("122630", "KODEX 레버리지", "ETF", ["코덱스 레버리지"]),
    ("114800", "KODEX 인버스", "ETF", ["코덱스 인버스"]),
    ("252670", "KODEX 200선물인버스2X", "ETF", ["곱버스"]),
    ("233740", "KODEX 코스닥150레버리지", "ETF", ["코스닥150 레버리지"]),
    ("360750", "TIGER 미국S&P500", "ETF", ["타이거 미국S&P500", "미국S&P500"]),
    ("379800", "KODEX 미국S&P500", "ETF", ["코덱스 미국S&P500"]),
    ("360200", "ACE 미국S&P500", "ETF", ["에이스 미국S&P500"]),
    ("133690", "TIGER 미국나스닥100", "ETF", ["타이거 나스닥100", "미국나스닥100"]),
    ("379810", "KODEX 미국나스닥100", "ETF", ["코덱스 나스닥"]),
    ("367380", "ACE 미국나스닥100", "ETF", []),
    ("225040", "TIGER 미국S&P500레버리지(합성 H)", "ETF", ["미국S&P500 레버리지"]),
    ("161510", "PLUS 고배당주", "ETF", ["아리랑 고배당주", "고배당 ETF"]),
    ("279530", "KODEX 고배당주", "ETF", []),
    ("211560", "TIGER 배당성장", "ETF", []),
    ("325020", "KODEX 배당가치", "ETF", []),
    ("458730", "TIGER 미국배당다우존스", "ETF", ["미국배당다우존스", "슈드 국내"]),
    ("446720", "SOL 미국배당다우존스", "ETF", []),
    ("441640", "KODEX 미국배당커버드콜액티브", "ETF", ["커버드콜"]),
    ("441680", "TIGER 미국나스닥100커버드콜(합성)", "ETF", ["나스닥 커버드콜"]),
    ("329200", "TIGER 리츠부동산인프라", "ETF", ["리츠 ETF"]),
    ("091160", "KODEX 반도체", "ETF", ["반도체 ETF"]),
    ("381180", "TIGER 미국필라델피아반도체나스닥", "ETF", ["미국반도체", "필라델피아반도체"]),
    ("305540", "TIGER 2차전지테마", "ETF", ["2차전지 ETF"]),
    ("462010", "TIGER 2차전지소재Fn", "ETF", []),
    ("305720", "KODEX 2차전지산업", "ETF", []),
    ("462330", "KODEX 2차전지산업레버리지", "ETF", []),
    ("449450", "PLUS K방산", "ETF", ["케이방산", "방산 ETF"]),
    ("463250", "TIGER K방산&우주", "ETF", ["방산 우주"]),
    ("0080G0", "KODEX 방산TOP10", "ETF", ["방산TOP10"]),
    ("421320", "PLUS 우주항공", "ETF", ["우주항공"]),
    ("0183J0", "TIGER 미국우주테크", "ETF", ["미국우주"]),
    ("434730", "HANARO 원자력iSelect", "ETF", ["원자력 ETF"]),
    ("490090", "TIGER 미국AI빅테크10", "ETF", ["AI ETF"]),
    ("472170", "TIGER 미국테크TOP10채권혼합", "ETF", ["미국 빅테크"]),
    ("314250", "KODEX 미국빅테크10(H)", "ETF", ["빅테크"]),
    ("456680", "TIGER 차이나전기차레버리지(합성)", "ETF", ["중국 전기차"]),
    ("453870", "TIGER 인도니프티50", "ETF", ["인도 ETF", "니프티"]),
    ("101280", "KODEX 일본TOPIX100", "ETF", ["일본 ETF"]),
    ("471230", "KODEX 국고채10년액티브", "ETF", ["국고채"]),
    ("305080", "TIGER 미국채10년선물", "ETF", ["미국채10년"]),
    ("476760", "ACE 미국30년국채액티브", "ETF", ["미국30년국채", "미국장기채"]),
    ("132030", "KODEX 골드선물(H)", "ETF", ["금 ETF", "골드"]),
    ("411060", "ACE KRX금현물", "ETF", ["금현물"]),
    ("261110", "TIGER 미국달러선물레버리지", "ETF", ["달러 ETF"]),
    ("143860", "TIGER 헬스케어", "ETF", ["헬스케어 ETF"]),
    ("091220", "TIGER 은행", "ETF", ["은행 ETF"]),
    ("091180", "KODEX 자동차", "ETF", ["자동차 ETF"]),
    ("228790", "TIGER 화장품", "ETF", ["화장품 ETF"]),
    ("228810", "TIGER 미디어컨텐츠", "ETF", ["엔터 ETF"]),
    ("244580", "KODEX 바이오", "ETF", ["바이오 ETF"]),
    ("300950", "KODEX 게임산업", "ETF", ["게임 ETF"]),
    ("494670", "TIGER 조선TOP10", "ETF", ["조선 ETF"]),
]

US_ETF: list[tuple[str, str, str, list[str]]] = [
    ("VOO", "Vanguard S&P 500 ETF", "ETF", ["뱅가드 S&P500"]),
    ("VTI", "Vanguard Total Market ETF", "ETF", ["뱅가드 토탈마켓"]),
    ("SOXX", "iShares Semiconductor ETF", "ETF", ["반도체 ETF", "필라델피아 반도체"]),
    ("SMH", "VanEck Semiconductor ETF", "ETF", ["반도체 ETF"]),
    ("ARKK", "ARK Innovation ETF", "ETF", ["아크 이노베이션", "돈나무"]),
    ("IWM", "iShares Russell 2000 ETF", "ETF", ["러셀2000 ETF"]),
    ("DIA", "SPDR Dow Jones ETF", "ETF", ["다우 ETF"]),
    ("SCHD", "Schwab US Dividend ETF", "ETF", ["슈드", "배당 ETF"]),
    ("TQQQ", "ProShares UltraPro QQQ", "ETF", ["나스닥100 3배"]),
    ("GLD", "SPDR Gold Shares", "ETF", ["금 ETF"]),
    # --- 2026-08-04 확장: 섹터·채권·해외·테마·레버리지 ---
    ("XLK", "Technology Select SPDR", "ETF", ["기술주 ETF"]),
    ("XLF", "Financial Select SPDR", "ETF", ["금융 ETF"]),
    ("XLE", "Energy Select SPDR", "ETF", ["에너지 ETF"]),
    ("XLV", "Health Care Select SPDR", "ETF", ["헬스케어 ETF"]),
    ("XLI", "Industrial Select SPDR", "ETF", ["산업재 ETF"]),
    ("XLY", "Consumer Discretionary SPDR", "ETF", ["경기소비재 ETF"]),
    ("XLP", "Consumer Staples SPDR", "ETF", ["필수소비재 ETF"]),
    ("XLU", "Utilities Select SPDR", "ETF", ["유틸리티 ETF"]),
    ("XLB", "Materials Select SPDR", "ETF", ["소재 ETF"]),
    ("XLRE", "Real Estate Select SPDR", "ETF", ["리츠 ETF"]),
    ("XLC", "Communication Services SPDR", "ETF", ["통신 ETF"]),
    ("TLT", "iShares 20+ Year Treasury", "ETF", ["미국 장기국채 ETF"]),
    ("IEF", "iShares 7-10 Year Treasury", "ETF", ["미국 중기국채 ETF"]),
    ("SHY", "iShares 1-3 Year Treasury", "ETF", ["미국 단기국채 ETF"]),
    ("AGG", "iShares Core US Aggregate Bond", "ETF", ["미국 종합채권 ETF"]),
    ("LQD", "iShares Investment Grade Corp", "ETF", ["투자등급 회사채 ETF"]),
    ("HYG", "iShares High Yield Corp", "ETF", ["하이일드 ETF"]),
    ("TIP", "iShares TIPS Bond", "ETF", ["물가연동채 ETF"]),
    ("EFA", "iShares MSCI EAFE", "ETF", ["선진국 ETF"]),
    ("EEM", "iShares MSCI Emerging Markets", "ETF", ["신흥국 ETF"]),
    ("VEA", "Vanguard Developed Markets", "ETF", ["선진국 ETF"]),
    ("VWO", "Vanguard Emerging Markets", "ETF", ["신흥국 ETF"]),
    ("EWJ", "iShares MSCI Japan", "ETF", ["일본 ETF"]),
    ("EWY", "iShares MSCI South Korea", "ETF", ["한국 ETF"]),
    ("INDA", "iShares MSCI India", "ETF", ["인도 ETF"]),
    ("FXI", "iShares China Large-Cap", "ETF", ["중국 ETF"]),
    ("MCHI", "iShares MSCI China", "ETF", ["중국 ETF"]),
    ("XBI", "SPDR S&P Biotech", "ETF", ["바이오텍 ETF"]),
    ("IBB", "iShares Biotechnology", "ETF", ["바이오 ETF"]),
    ("ITA", "iShares US Aerospace & Defense", "ETF", ["방산 ETF"]),
    ("ICLN", "iShares Global Clean Energy", "ETF", ["친환경에너지 ETF"]),
    ("TAN", "Invesco Solar", "ETF", ["태양광 ETF"]),
    ("LIT", "Global X Lithium & Battery", "ETF", ["2차전지 ETF", "리튬 ETF"]),
    ("JETS", "US Global Jets", "ETF", ["항공 ETF"]),
    ("BOTZ", "Global X Robotics & AI", "ETF", ["로봇 ETF"]),
    ("IGV", "iShares Expanded Tech-Software", "ETF", ["소프트웨어 ETF"]),
    ("SQQQ", "ProShares UltraPro Short QQQ", "ETF", ["나스닥100 3배 인버스"]),
    ("SOXL", "Direxion Semiconductor Bull 3X", "ETF", ["반도체 3배"]),
    ("SOXS", "Direxion Semiconductor Bear 3X", "ETF", ["반도체 3배 인버스"]),
    ("UPRO", "ProShares UltraPro S&P500", "ETF", ["S&P500 3배"]),
    ("TMF", "Direxion 20+ Treasury Bull 3X", "ETF", ["미국채 3배"]),
    ("SLV", "iShares Silver Trust", "ETF", ["은 ETF"]),
    ("USO", "United States Oil Fund", "ETF", ["원유 ETF"]),
    ("VNQ", "Vanguard Real Estate", "ETF", ["미국 리츠 ETF"]),
    ("VYM", "Vanguard High Dividend Yield", "ETF", ["고배당 ETF"]),
    ("JEPI", "JPMorgan Equity Premium Income", "ETF", ["제피", "커버드콜 ETF"]),
    ("QYLD", "Global X NASDAQ 100 Covered Call", "ETF", ["큐일드", "커버드콜"]),
    ("VUG", "Vanguard Growth", "ETF", ["성장주 ETF"]),
    ("VTV", "Vanguard Value", "ETF", ["가치주 ETF"]),
    ("IJH", "iShares Core S&P Mid-Cap", "ETF", ["미국 중형주 ETF"]),
    ("IJR", "iShares Core S&P Small-Cap", "ETF", ["미국 소형주 ETF"]),
    ("RSP", "Invesco S&P 500 Equal Weight", "ETF", ["동일가중 S&P500"]),
]

# --------------------------------------------------------------------------
# Macro symbols  (all verified against FinanceDataReader on 2026-07-22)
#
# key, display name, market bucket, group, unit, beginner note
# --------------------------------------------------------------------------
MACRO_SYMBOLS: list[dict] = [
    {"key": "KS11", "name": "코스피", "market": "KR", "group": "index", "unit": "pt",
     "note": "한국 대표 기업들을 모아 만든 평균 성적표입니다."},
    {"key": "KQ11", "name": "코스닥", "market": "KR", "group": "index", "unit": "pt",
     "note": "중소·벤처기업 중심 시장입니다. 코스피보다 출렁임이 큽니다."},
    {"key": "US500", "name": "S&P 500", "market": "US", "group": "index", "unit": "pt",
     "note": "미국 대표 기업 500곳의 평균 성적표. 세계 증시의 기준입니다."},
    {"key": "IXIC", "name": "나스닥", "market": "US", "group": "index", "unit": "pt",
     "note": "기술주가 많이 모인 시장입니다. 금리에 민감하게 반응합니다."},
    # 국장 브리핑의 "오늘 장 전망"이 가장 크게 기대는 두 지표 (analyze/mood.py `outlook`).
    # 2026-10-15 코스피 -7.6% 날 아침 브리핑이 "중립 47점"이었다 — 전날 밤 이 둘이
    # 각각 -4.3%·-4.0% 였는데 점수식에 아예 없었다.
    {"key": "^SOX", "name": "필라델피아 반도체", "market": "US", "group": "index", "unit": "pt",
     "note": "미국 반도체 대표 기업 30곳을 묶은 지수입니다. 삼성전자·SK하이닉스가 코스피의 큰 몫이라, 밤사이 이 지수가 크게 움직이면 다음 날 코스피도 따라가는 경우가 많습니다."},
    {"key": "DJI", "name": "다우존스", "market": "US", "group": "index", "unit": "pt",
     "note": "미국 전통 대형 기업 30곳을 묶은 지수입니다."},
    {"key": "VIX", "name": "VIX 공포지수", "market": "US", "group": "index", "unit": "pt",
     "note": "S&P500 옵션으로 계산한 향후 30일 기대 변동성. 20 아래면 평온, 30 넘으면 시장이 겁먹은 상태예요."},
    {"key": "USD/KRW", "name": "원달러 환율", "market": "KR", "group": "fx", "unit": "원",
     "note": "1달러를 사는 데 드는 원화. 오르면 외국인이 한국 주식을 팔 유인이 커집니다."},
    # 미국에 상장된 한국 ETF. 한국 시간 밤(미국 장중)에 거래되므로 코스피가 닫혀 있는
    # 동안의 한국 주식 값이 여기 찍힌다. 마감 판정은 상장된 미국 장 기준이다
    # (`closeMarket`). 홈 화면 지표 줄에는 안 나오게 group 을 따로 둔다.
    {"key": "EWY", "name": "한국 ETF(EWY)", "market": "KR", "group": "proxy", "unit": "$",
     "closeMarket": "US",
     "note": "미국 증시에 상장된 한국 주식 ETF(MSCI Korea)입니다. 우리가 자는 동안 미국에서 거래되므로, 코스피 마감 뒤 이 값이 크게 움직이면 다음 날 코스피도 같은 방향으로 출발하는 경우가 많습니다."},
    {"key": "DX-Y.NYB", "name": "달러인덱스", "market": "GLOBAL", "group": "fx", "unit": "pt",
     "note": "달러가 다른 통화들 대비 얼마나 센지. 오르면 신흥국 주식에 불리합니다."},
    {"key": "^TNX", "name": "미 10년물 금리", "market": "US", "group": "rate", "unit": "%",
     "note": "미국 정부가 10년간 돈 빌릴 때 내는 이자. 오르면 주식 매력이 줄어듭니다."},
    {"key": "CL=F", "name": "WTI 유가", "market": "GLOBAL", "group": "commodity", "unit": "$",
     "note": "국제 유가. 오르면 물가가 오르고 항공·운송업에 부담이 됩니다."},
    {"key": "GC=F", "name": "금", "market": "GLOBAL", "group": "commodity", "unit": "$",
     "note": "대표적인 안전자산. 불안할 때 값이 오릅니다."},
    {"key": "BTC/KRW", "name": "비트코인", "market": "GLOBAL", "group": "crypto", "unit": "원",
     "note": "위험자산 선호도를 보여주는 참고 지표입니다."},
]

# --------------------------------------------------------------------------
# News feeds  (verified 2026-07-22 — dead feeds already removed)
#
# key: (display name, url, market, weight)
# --------------------------------------------------------------------------
FEEDS: dict[str, dict] = {
    # ---- 국장 ----
    # yna_market(https://www.yna.co.kr/rss/market.xml)은 2026-07-28 재점검에서
    # 빈 응답만 돌려주어 제거했다. 같은 매체의 economy 피드가 대체한다.
    "yna_economy": {"name": "연합뉴스", "url": "https://www.yna.co.kr/rss/economy.xml",
                    "market": "KR", "weight": 0.95},
    "hankyung_finance": {"name": "한국경제", "url": "https://www.hankyung.com/feed/finance",
                         "market": "KR", "weight": 0.9},
    "hankyung_economy": {"name": "한국경제", "url": "https://www.hankyung.com/feed/economy",
                         "market": "KR", "weight": 0.85},
    "mk_stock": {"name": "매일경제", "url": "https://www.mk.co.kr/rss/50200011/",
                 "market": "KR", "weight": 0.9},
    "mk_economy": {"name": "매일경제", "url": "https://www.mk.co.kr/rss/30100041/",
                   "market": "KR", "weight": 0.85},
    "chosunbiz": {"name": "조선비즈",
                  "url": "https://biz.chosun.com/arc/outboundfeeds/rss/category/stock/?outputType=xml",
                  "market": "KR", "weight": 0.85},
    "infostock": {"name": "인포스탁데일리",
                  "url": "https://www.infostockdaily.co.kr/rss/allArticle.xml",
                  "market": "KR", "weight": 0.7},
    "khan_economy": {"name": "경향신문",
                     "url": "https://www.khan.co.kr/rss/rssdata/economy_news.xml",
                     "market": "KR", "weight": 0.7},
    "hani_economy": {"name": "한겨레", "url": "https://www.hani.co.kr/rss/economy/",
                     "market": "KR", "weight": 0.7},
    # ---- 미장 ----
    "wsj_markets": {"name": "WSJ",
                    "url": "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain",
                    "market": "US", "weight": 1.0},
    "bloomberg_markets": {"name": "Bloomberg",
                          "url": "https://feeds.bloomberg.com/markets/news.rss",
                          "market": "US", "weight": 1.0},
    "fed_press": {"name": "연준(Fed)",
                  "url": "https://www.federalreserve.gov/feeds/press_monetary.xml",
                  "market": "US", "weight": 1.0},
    "cnbc_markets": {"name": "CNBC",
                     "url": "https://www.cnbc.com/id/20910258/device/rss/rss.html",
                     "market": "US", "weight": 0.9},
    "cnbc_top": {"name": "CNBC",
                 "url": "https://www.cnbc.com/id/100003114/device/rss/rss.html",
                 "market": "US", "weight": 0.85},
    "ft_markets": {"name": "Financial Times", "url": "https://www.ft.com/markets?format=rss",
                   "market": "US", "weight": 0.9},
    "yahoo_finance": {"name": "Yahoo Finance", "url": "https://finance.yahoo.com/news/rssindex",
                      "market": "US", "weight": 0.85},
    "marketwatch": {"name": "MarketWatch",
                    "url": "https://feeds.content.dowjones.io/public/rss/mw_topstories",
                    "market": "US", "weight": 0.85},
    "seeking_alpha": {"name": "Seeking Alpha", "url": "https://seekingalpha.com/market_currents.xml",
                      "market": "US", "weight": 0.75},
    "investing_com": {"name": "Investing.com", "url": "https://www.investing.com/rss/news_25.rss",
                      "market": "US", "weight": 0.7},
    # nasdaq_markets 제거: 응답이 자주 타임아웃(20s)됨 — 2026-07-23 실측. 99-스펙변경이력 참고.
}

# Per-ticker news templates. See md파일/01-데이터소스.md §3.
YAHOO_TICKER_RSS = "https://feeds.finance.yahoo.com/rss/2.0/headline?s={ticker}&region=US&lang=en-US"
GOOGLE_NEWS_KR = "https://news.google.com/rss/search?q={query}&hl=ko&gl=KR&ceid=KR:ko"
GOOGLE_NEWS_US = "https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"
GOOGLE_NEWS_RSS = GOOGLE_NEWS_KR  # back-compat alias
GOOGLE_NEWS_DELAY_SEC = 1.2  # Google News 429s if hit too fast

# ⭐ Historical news backfill for chart events (R5). We only collect *recent*
# RSS, so events from months ago have no matched news on first run. For the top
# newsless events per ticker, run one date-scoped Google News query each.
EVENT_NEWS_BACKFILL = True
EVENT_BACKFILL_MAX_PER_TICKER = 6   # cap queries: 60 tickers × 6 × 1.2s ≈ 7min
EVENT_BACKFILL_MAX_AGE_DAYS = 200   # don't backfill ancient events

# --------------------------------------------------------------------------
# 유니버스 계층 (tier)
#
# 위의 KR_UNIVERSE/US_UNIVERSE 가 **코어(tier 1)** 다. 한글 별칭이 붙어 있어
# 한국어 기사까지 태깅되고, sync 마다 종목 뉴스를 새로 받는다.
#
# **확대분(tier 2)** 은 상장 목록에서 자동으로 채우는 대형주다. 코어를 손으로
# 늘리는 방식은 "모더나가 급등한 다음에야 모더나를 추가하는" 사후 대응이라
# 같은 사고가 종목만 바꿔서 반복된다. 감시 대상을 미리 넓혀 두는 게 목적.
#
# 다만 확대분까지 매번 종목 뉴스를 받으면 sync 시간이 종목 수에 선형으로
# 붙는다. 조용한 종목의 RSS 는 대개 빈손이므로, 확대분은 **최근에 실제로
# 움직인 날에만** 뉴스를 받는다. 코어는 조용해도 계속 받는다 — 안 그러면
# "AAPL 이 -0.3% 인 날 신제품 발표를 놓치는" 회귀가 생긴다.
UNIVERSE_TIER2 = True
TIER2_US_SOURCE = "S&P500"    # FinanceDataReader StockListing 이름
TIER2_US_MAX = 500
TIER2_KR_MAX = 200            # KOSPI+KOSDAQ 시가총액 상위 N
TIER2_NEWS_EVENT_DAYS = 3     # 최근 N일 안에 이벤트가 있으면 뉴스를 받는다
TIER2_HISTORY_YEARS = 1       # 확대분은 차트 히스토리를 짧게 (레포 증식 억제)
# 확대분 종목 파일이 커지면 매시간 커밋이 그대로 .git 증식으로 간다. 실측으로
# KR 중소형주는 1년치만 봐도 EVENT_MAX_PER_TICKER(40) 상한을 그대로 채워서
# 파일이 78KB 까지 갔다 — 코어(005930)의 113KB 에 육박한다. 확대분은 "왜 크게
# 움직였나"만 답하면 되므로 굵은 이벤트 몇 개로 충분하다.
TIER2_EVENT_MAX = 12
TIER2_RECENT_NEWS = 5

# --------------------------------------------------------------------------
# 실적 발표 일정 (collect/calendar.py)
#
# 뉴스는 급등의 원인이라 나온 순간 이미 가격에 들어가 있다. 미리 알 수 있는 건
# 일정뿐이다 — "오늘 밤 이 종목이 실적을 발표한다"는 브리핑이 실제로 선행해서
# 말해 줄 수 있는 몇 안 되는 정보다.
CALENDAR_EARNINGS = True
CALENDAR_DAYS_AHEAD = 2        # 오늘 + 내일. 국장 브리핑이 "오늘 밤 미국" 을 봐야 한다
CALENDAR_MAX_ITEMS = 3         # 브리핑에 싣는 최대 건수 (2026-10-15 5 → 3, 시총순)
CALENDAR_MIN_MARCAP = 5_000_000_000   # 시총 50억 달러 미만은 브리핑에서 뺀다
NASDAQ_EARNINGS_URL = "https://api.nasdaq.com/api/calendar/earnings?date={date}"
# 이 엔드포인트는 프로젝트 기본 USER_AGENT 를 무시한다 (실측 25초 타임아웃).
# 브라우저 UA 로는 3.1초에 응답한다.
CALENDAR_BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

USER_AGENT = "Mozilla/5.0 (compatible; StockPulse/1.0; +https://github.com/RuuNee/stock-pulse)"
HTTP_TIMEOUT = 15

# --------------------------------------------------------------------------
# Analysis thresholds
# --------------------------------------------------------------------------
HISTORY_YEARS = 2          # how much OHLCV history to keep per ticker
EVENT_LOOKBACK_DAYS = 400  # how far back to detect events

# Tuned on real data (2026-07-23): loose thresholds flagged ~35% of trading
# days. These keep only genuinely notable moves — roughly 10-25 per stock/yr.
EVENT_ZSCORE = 2.4         # |return| in std-devs of trailing 60d returns
EVENT_ABS_PCT = 6.0        # or absolute % move (whichever triggers first)
EVENT_VOLUME_RATIO = 3.5   # volume vs 20d average (with a >=2% move)
EVENT_GAP_PCT = 4.0        # open vs previous close
EVENT_MAX_PER_TICKER = 40  # keep the most recent N (bounds UI + file size)

EVENT_SEVERITY_BANDS = [(6.0, 1), (9.0, 2), (13.0, 3)]  # (|pct| >= x, severity)

# --------------------------------------------------------------------------
# 차트 분석 (analyze/technical.py)
#
# 값은 전부 교과서에서 관습적으로 쓰는 기본값이다 (RSI 70/30, 골든크로스
# 20×60일선 등). 임의로 최적화하지 않았다 — 과거 데이터에 맞춘 값은 앞으로도
# 맞으리라는 보장이 없고, 초보 사용자가 다른 앱에서 본 숫자와 어긋나면
# 설명하기만 어려워진다.
# --------------------------------------------------------------------------
TA_MIN_BARS = 80            # 이보다 짧으면 분석을 만들지 않는다 (60일선이 안 나온다)
TA_CROSS_LOOKBACK = 10      # 골든/데드크로스를 "최근"으로 볼 거래일 수
TA_BREAKOUT_LOOKBACK = 60   # 신고가·신저가 판정 구간
TA_PULLBACK_BAND = 3.0      # 20일선 ±% 안이면 눌림목(추가매수) 구간으로 본다
TA_RSI_OVERBOUGHT = 70.0
TA_RSI_OVERSOLD = 30.0
TA_VOLUME_SURGE = 1.5       # 20일 평균 대비 거래량 배수
TA_LEVEL_NEAR_PCT = 2.0     # 지지·저항선 근접 판정 (%)
TA_LEVEL_RECENT_BARS = 20   # 스윙 피벗과 함께 후보로 넣는 "최근 고·저" 구간

# 종합 점수(-100~+100) → 신호 라벨. 위에서부터 처음 걸리는 구간을 쓴다.
TA_SIGNAL_BANDS = ((45, "strongBuy"), (15, "buy"), (-15, "neutral"), (-45, "sell"))

TA_BRIEF_PICKS = 4          # 브리핑에 싣는 강세/약세 종목 수 (각각)

# 추세선 — 스윙 고점 2개(하락추세선) / 저점 2개(상승추세선)를 이은 대각선.
# 수평 지지·저항(`TA_LEVEL_*`)과 다른 것을 잡는다: 가격대가 아니라 *기울기*다.
TA_TREND_LOOKBACK = 120     # 이 구간 안에서 스윙 점을 찾는다 (약 반년)
TA_TREND_PIVOT_SPAN = 5     # 앞뒤 이만큼보다 높으면(낮으면) 스윙 점
TA_TREND_MIN_APART = 8      # 두 점이 이만큼 떨어져야 선으로 인정한다.
                            # 붙어 있는 두 점을 이으면 기울기가 튀어서
                            # 며칠 뒤 projection 이 말이 안 되는 값이 된다.
TA_TREND_NEAR_PCT = 2.5     # 추세선 근접 판정 (%)
TA_TREND_BREAK_GRACE = 10   # 선을 깬 뒤 이만큼까지는 "방금 이탈"로 본다.
                            # 이걸 넘게 반대편에 머물면 사람은 그 선을 더
                            # 이상 안 그린다 — 죽은 선으로 버린다.
TA_TREND_RESPECT_PCT = 0.3  # 중간 구간에서 이 비율 넘게 뚫렸으면 애초에
                            # 지켜진 적 없는 선이다.

NEWS_KEEP_DAYS = 3         # how much of the general feed to publish
NEWS_MAX_ITEMS = 400

# 날짜별 브리핑 파일(`data/brief/YYYY-MM-DD-KR.json`)을 며칠치 남길지.
#
# 이 파일들은 화면에 안 쓴다 — 사이트는 `latest-{market}.json` 만 읽는다.
# 존재 이유는 게이트의 중복 발송 방지뿐이고, 게이트는 "이번 세션" 파일 하나만
# 본다 (gate.decide). 그런데 시장당 하루 1개씩 영원히 쌓여서 1년이면 730개다.
#
# 30일은 게이트가 필요로 하는 것(당일)보다 한참 넉넉하다. 이 여유는 사람을
# 위한 것이다 — "어제 브리핑 뭐 나갔지" 를 파일로 확인할 수 있어야 하고,
# 발송 사고가 나도 며칠 지나서 들여다볼 수 있어야 한다.
# (값은 아래 `BRIEF_KEEP_DAYS`)

# 브리핑 뉴스 선별 (build/brief.py)
#
# 자리가 6개뿐이라 순위가 곧 브리핑의 품질이다. 그런데 importance 는 언론사
# 신뢰도(30)와 마켓무빙 키워드(20)에 크게 기울어 있어서, FOMC·환율 같은 매크로
# 기사가 상위를 통째로 먹고 개별 종목이 한 칸도 못 들어가는 날이 나온다.
# 2026-08-19 미장이 그랬다 — 모더나 흑색종 임상 성공 기사가 69점으로 7위,
# 6위(70점)에 1점 차로 밀려 브리핑에서 잘렸다. 그래서 종목 몫을 따로 떼어 둔다.
#
# 2026-10-15 개편: 자리를 6 → 5 로 줄였다. 같은 사건(신한지주 롯데손보 인수)이 세
# 매체 기사로 세 자리를 먹은 날이 있었다 — 자리를 늘리는 것보다 겹치는 걸 걸러내는
# 게 먼저다 (analyze/curate.py). 최종 선택은 LLM 이 후보 중에서 하고, LLM 이 없을
# 때만 아래 쿼터 규칙(`_pick_news`)으로 고른다.
BRIEF_NEWS_TOTAL = 5
BRIEF_NEWS_TICKER_MIN = 2   # 개별 종목 기사에 보장하는 최소 자리 (LLM 없을 때)
BRIEF_CANDIDATES = 30       # LLM 에 넘기는 후보 기사 수
BRIEF_CANDIDATES_PER_TICKER = 2   # 후보 단계에서 같은 종목 기사는 이만큼만

# 국장 브리핑 후보에 넣는 미국 기사 수.
#
# 미장은 05:00 KST 에 닫히고 국장 브리핑은 07:45~08:40 에 나간다. 한국 투자자에게
# 밤사이 미국 뉴스는 아침에 처음 보는 정보다. 예전에는 "밤사이 미국" 블록을 따로
# 두고 종목 기사 3건을 그대로 붙였는데, 한국과 무관한 기사(BofA 벌금 2건)가 자리를
# 차지했다. 지금은 국내 기사와 같은 후보 풀에 넣고 LLM 이 한국 시장에 의미 있는
# 것만 고른다.
BRIEF_US_CANDIDATES = 8     # 0 이면 미국 기사를 후보에 넣지 않는다

# 브리핑 뉴스 창 — 직전 브리핑 이후에 나온 기사만 본다. 직전 브리핑이 없으면 이 시간.
BRIEF_NEWS_FALLBACK_HOURS = 30

# 한국 증시와 직접 이어진 미국 종목 — 반도체·AI 인프라·빅테크·전기차.
# 국장 브리핑의 "오늘 밤 실적" 칸은 이 목록만 싣는다. 찰스슈왑·프로로지스 실적은
# 한국 투자자에게 그날 밤 볼 이유가 없다 (2026-10-15 브리핑에 5건 중 4건이 그랬다).
KR_LINKED_US = [
    "NVDA", "MU", "TSM", "AMD", "AVGO", "ASML", "AMAT", "LRCX", "KLAC", "QCOM", "INTC",
    "TXN", "ARM", "MRVL", "SMCI", "DELL", "ORCL", "AAPL", "MSFT", "GOOGL", "AMZN", "META",
    "TSLA", "NFLX", "CRWV", "IBM", "CSCO", "ANET",
]
# 브리핑 해설에 등락을 넘겨주는 미국 대표 종목 (시가총액 정보가 없어 목록으로 둔다).
US_BELLWETHERS = ["NVDA", "AAPL", "MSFT", "GOOGL", "AMZN", "META", "AVGO", "TSLA",
                  "MU", "TSM", "AMD"]
BRIEF_KR_LEADERS = 10       # 국장 시가총액 상위 몇 종목의 등락을 해설에 넘길지

# 시황 기사 (collect/news.py `fetch_market_wrap`).
#
# 일반 RSS 는 "왜 지수가 빠졌나"를 직접 다룬 기사를 잘 못 잡는다. 2026-10-15 코스피
# -7.6% 날, 피드 속 급락 기사들은 중요도 47~56점으로 "[게시판] 소비자원 …" (66점)
# 보다 아래였다. 반면 구글 뉴스에 "코스피 마감"을 검색하면 원인(AI 수익성 우려,
# 미국 물가 쇼크, 외국인 3.8조 매도)이 제목에 박힌 시황 기사가 매체별로 쏟아진다.
# 이 제목들은 LLM 해설의 사실 근거로만 쓴다 — 기사 본문은 받지 않는다.
WRAP_QUERIES = {
    "KR": ["코스피 마감", "증시 전망", "뉴욕증시 마감"],
    "US": ["stock market today", "Wall Street stocks close", "뉴욕증시"],
}
# 지수가 이만큼 넘게 움직인 날은 "왜"를 직접 묻는 검색을 더한다.
WRAP_BIG_MOVE_PCT = 1.5
WRAP_WHY_QUERIES = {
    ("KR", "down"): "코스피 급락 원인", ("KR", "up"): "코스피 급등 이유",
    ("US", "down"): "why stocks fell today", ("US", "up"): "why stocks rose today",
}
WRAP_PER_QUERY = 10

# 브리핑 후보에서 빼는 기사 — 증시와 무관한 단신·행사·광고성 기사.
NEWS_JUNK_PATTERNS = [
    r"^\s*\[(게시판|인사|부고|포토|사진|화보|표|그래픽|알림|정정|사고|운세|날씨|모집|공지)",
    r"외국환시세", r"이 시각 헤드라인", r"오늘의 운세",
    r"(프로모션|이벤트|할인|적립|캠페인|기부|후원|봉사|나눔)",
]
# 종목 태그가 없는 기사는 이 단어 중 하나라도 있어야 브리핑 후보가 된다.
MARKET_TERMS_KR = [
    "증시", "코스피", "코스닥", "주가", "주식", "증권", "상장", "공모", "시총", "시가총액",
    "금리", "환율", "달러", "원화", "엔화", "위안", "채권", "국채", "국고채",
    "반도체", "HBM", "AI", "인공지능", "데이터센터", "실적", "영업이익", "매출", "어닝",
    "수출", "수입", "무역", "관세", "통상", "외국인", "기관", "순매수", "순매도", "공매도",
    "ETF", "펀드", "유가", "원유", "금값", "물가", "인플레", "CPI", "연준", "Fed", "FOMC",
    "한은", "한국은행", "기준금리", "경기", "GDP", "고용", "배당", "자사주", "인수", "합병",
    "M&A", "IPO", "목표가", "투자의견", "업황", "수주", "2차전지", "배터리", "조선", "방산",
    "바이오", "자동차", "전기차", "반대매매", "신용융자", "서킷브레이커", "사이드카",
    "가상자산", "비트코인", "수출통제", "제재", "지정학", "뉴욕증시", "나스닥", "S&P",
    "급락", "급등", "폭락", "폭등", "신고가", "신저가", "상한가", "하한가", "특징주",
    "증자", "최대주주", "지분", "수익률", "선물", "옵션", "변동성",
]
MARKET_TERMS_EN = [
    "stock", "stocks", "shares", "market", "earnings", "fed", "rate", "yield", "inflation",
    "cpi", "treasury", "dollar", "oil", "tariff", "chip", "semiconductor", "ai", "ipo",
    "merger", "acquisition", "deal", "guidance", "revenue", "profit", "s&p", "nasdaq", "dow",
    "economy", "jobs", "payroll", "gdp", "bond", "crypto", "bitcoin", "sell-off", "selloff",
    "rally", "investor", "wall street", "export", "sanction", "china", "trade",
]
# 지수 전체를 움직인 사건 — 브리핑 후보 순위에서 가산점.
MARKET_WIDE_RE = (
    r"(코스피|코스닥|증시|뉴욕증시|주식시장|국내 증시|S&P|나스닥|다우|Wall Street|stocks|stock market|Nasdaq|Dow)"
    r".{0,40}"
    r"(급락|폭락|급등|폭등|서킷|사이드카|마감|하락|상승|반등|약세|강세|출렁|패닉|검은|최대|최저|"
    r"sell-?off|rally|plunge|tumble|surge|slide|drop|fall|rise|jump|worst|best|record|sink|soar)"
)

BRIEF_KEEP_DAYS = 30
TICKER_NEWS_DAYS = 400     # per-ticker news retained for event matching
RECENT_NEWS_PER_TICKER = 10

# Keywords that raise a headline's importance score.
IMPORTANT_KEYWORDS_KR = [
    "금리", "기준금리", "FOMC", "연준", "한국은행", "환율", "관세", "무역",
    "실적", "영업이익", "어닝", "공시", "인수", "합병", "증자", "감자",
    "상한가", "하한가", "급등", "급락", "폭락", "신고가", "신저가",
    "반도체", "수출", "무역수지", "인플레이션", "물가", "경기침체", "공매도",
]
IMPORTANT_KEYWORDS_EN = [
    "fed", "fomc", "rate", "inflation", "cpi", "jobs", "earnings", "guidance",
    "tariff", "merger", "acquisition", "downgrade", "upgrade", "surge", "plunge",
    "recession", "yield", "treasury", "chip", "semiconductor", "sanction",
]

POSITIVE_WORDS_KR = ["상승", "급등", "호조", "개선", "수주", "흑자", "신고가", "돌파", "기대", "호실적", "성장"]
NEGATIVE_WORDS_KR = ["하락", "급락", "폭락", "부진", "악화", "적자", "신저가", "우려", "리스크", "감소", "쇼크"]
POSITIVE_WORDS_EN = ["surge", "rally", "beat", "jump", "gain", "record high", "upgrade", "strong", "soar"]
NEGATIVE_WORDS_EN = ["plunge", "slump", "miss", "drop", "fall", "downgrade", "weak", "cut", "slide", "tumble"]

# --------------------------------------------------------------------------
# LLM — Google Gemini (free tier). Set GEMINI_API_KEY to enable; without it the
# pipeline falls back to rule-based summaries and skips translation.
# Free-tier limits are per-minute/per-day, so the LLM budget below is GLOBAL
# per run (not per ticker) and calls are batched + throttled.
# --------------------------------------------------------------------------
#
# 모델을 두 개로 나눈다 (2026-10-15). 무료 쿼터는 **모델별**로 따로 센다.
# 예전에는 data-sync 의 이벤트 해설(실행당 10회 × 하루 2번)과 브리핑이 같은 모델
# 하나를 나눠 써서, 브리핑 차례가 왔을 때 쿼터가 바닥난 날이 있었다 — 2026-10-14
# 국장 브리핑이 429 로 규칙 요약("간밤 S&P 500가 0.02% 내렸습니다")으로 나갔다.
# 대량 작업은 Flash-Lite 로 옮기고, Flash 쿼터는 하루 2~3번인 브리핑 해설에 남겨 둔다.
#
# 2026-10-16: 모델 하나가 아니라 **체인**이다. 앞 모델이 사라지거나(404) 그날 쿼터가
# 바닥나면(429) 다음 모델로 넘어간다. 실제로 10-15 밤 `gemini-2.5-flash-lite` 가
# "no longer available to new users" 404 를 냈다. 대량 체인은 브리핑 체인을 빌리지 않는다.
# 3.x 는 `thinkingBudget: 0` 대신 `thinkingLevel` 을 받는다 (analyze/llm.py `_thinking`).
def _models(env: str, default: list[str]) -> list[str]:
    first = os.getenv(env)
    return ([first] + [m for m in default if m != first]) if first else list(default)


GEMINI_BRIEF_MODELS = _models("GEMINI_MODEL", ["gemini-2.5-flash", "gemini-3.5-flash"])
GEMINI_BULK_MODELS = _models("GEMINI_BULK_MODEL", ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite"])
GEMINI_MODEL = GEMINI_BRIEF_MODELS[0]          # 브리핑 해설 (대표 이름 — 문서·로그용)
GEMINI_BULK_MODEL = GEMINI_BULK_MODELS[0]      # 이벤트 해설·번역
GEMINI_MAX_TOKENS = 2048
# 브리핑 해설은 원인을 엮어 쓰는 글이라 생각(thinking) 예산을 준다. 출력 토큰 한도에
# 생각 토큰이 같이 잡히므로 한도도 넉넉히 둔다.
GEMINI_BRIEF_MAX_TOKENS = 8192
GEMINI_BRIEF_THINKING = 2048
GEMINI_DELAY_SEC = 7.0         # spacing between calls → stay under free-tier RPM (~10/min)

LLM_ENABLED = True             # falls back to rules automatically without a key

# --------------------------------------------------------------------------
# Claude (Anthropic) — `ANTHROPIC_API_KEY` 가 있으면 Gemini 보다 먼저 쓴다 (2026-11-02).
#
# 순서: Claude → Gemini 체인 → 규칙. 키가 없으면 지금까지와 똑같이 Gemini 로 돈다.
# 무료 Gemini 는 하루 요청 수가 빠듯하고(2026-10-14 브리핑이 429 로 해설 없이 나갔다)
# 모델이 예고 없이 막혔다(10-15 2.5 Flash-Lite 404). Claude 는 유료라 그 제약이 없다.
#
# 브리핑 해설도 이벤트 해설·번역도 Opus. 대량 작업은 처음에 Haiku 로 뒀다가 품질이 모자라
# 운영자 결정으로 바꿨다(2026-11-02). 예상 비용은 월 약 $37 — 브리핑 약 $8.6 + 대량 약 $28
# (99-스펙변경이력 2026-11-02).
CLAUDE_ENABLED = True
CLAUDE_BRIEF_MODEL = os.getenv("CLAUDE_BRIEF_MODEL", "claude-opus-5-5")
CLAUDE_BULK_MODEL = os.getenv("CLAUDE_BULK_MODEL", "claude-opus-5-5")
CLAUDE_BRIEF_EFFORT = "high"     # 원인을 엮는 글이라 생각을 아끼지 않는다
CLAUDE_BULK_EFFORT = "low"       # 짧은 요약·번역
CLAUDE_BRIEF_MAX_TOKENS = 16000  # 생각 토큰이 출력 한도에 같이 잡힌다
CLAUDE_BULK_MAX_TOKENS = 8000
# 비용 로그용 단가 ($ / 100만 토큰, 입력·출력). 실행 로그에 호출별 금액을 남긴다.
CLAUDE_PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-opus-5": (5.00, 25.00),       # 서버 측 거절 폴백이 넘길 수 있는 모델
    "claude-opus-4-8": (5.00, 25.00),
}
# Gemini 무료 쿼터 때문에 60 으로 막아 둔 이벤트 해설 상한을 Claude 일 때만 넓힌다.
LLM_MAX_EVENTS_PER_RUN_CLAUDE = 150
LLM_MAX_EVENTS_PER_RUN = 60    # GLOBAL cap on AI event summaries per run
LLM_RECENT_DAYS = 60           # only AI-summarize events newer than this
LLM_EVENT_BATCH = 6            # events per Gemini call

# 해외 뉴스 번역은 **Claude 로만** 한다 (2026-11-02). 예전에는 무료 Gemini 쿼터를 이벤트
# 해설에 아끼느라 꺼 뒀다. Claude 키가 있으면 켜 두되, 없으면 번역하지 않는다 — Gemini
# 쿼터를 번역에 쓰면 브리핑·이벤트 해설이 밀린다.
TRANSLATE_FOREIGN = True       # auto-translate US/GLOBAL news to Korean (Claude 키가 있을 때만)
TRANSLATE_PULSE_TOP = 20       # pulse(매시)에서 새로 번역할 최대 기사 수 — 이미 번역한 건 이어받는다
TRANSLATE_FEED_TOP = 20        # translate only the top-N feed items when enabled
TRANSLATE_TICKER_NEWS = False  # translate ticker news via new calls? (cache reuse always on)
TRANSLATE_BATCH = 15           # strings per translation call
TRANSLATE_MAX_ITEMS = 200      # hard cap on translated strings per run

# --------------------------------------------------------------------------
# 속보 감시 (watch) — 상시 서버가 몇 초 간격으로 공식 발표·공시·시세를 본다 (2026-11-24).
#
# 브리핑은 하루 세 번이라 11/23 엔비디아 CEO 복귀(22:55 KST 발표, 그 1분에 +8%→+19%)가
# 다음 날 07:46 에야 텔레그램에 왔다. 감시 서버가 그 공백을 메운다 — md파일/04 §6.
# GitHub Actions 예약 실행은 하루 3~4번만 깨서 이 용도로 못 쓴다. 상시 프로세스가
# 필요하고, 오라클 클라우드 무료 등급 서버에서 돈다(md파일/05 ⑧, deploy/watch/).
# --------------------------------------------------------------------------
WATCH_STATE_DIR = Path(os.getenv("WATCH_STATE_DIR") or (CACHE_DIR / "watch"))
# 서버에는 data/ 를 받지 않는다(저장소가 크다). 대상 선정 재료는 원격에서 읽는다.
WATCH_DATA_BASE = "https://raw.githubusercontent.com/RuuNee/stock-pulse/main/data"
WATCH_HTTP_TIMEOUT = 8

# 공식 발표 창구 — 가장 빠른 경로. 주기는 초. 2026-11-24 실측으로 살아 있는 것만.
WATCH_DART_RSS = "https://dart.fss.or.kr/api/todayRSS.xml"   # 키 불필요, 최근 50건
WATCH_DART_SEC = 5
WATCH_WIRE_FEEDS: dict[str, dict] = {
    # 전 세계 보도자료가 다 섞여 있다 — 거래소 표기 `(NASDAQ: XXX)` 가 있는 것만 본다.
    # GlobeNewswire·Business Wire RSS 는 2026-11-24 실측 403/빈 피드라 못 쓴다.
    "prnewswire": {"name": "PR Newswire",
                   "url": "https://www.prnewswire.com/rss/news-releases-list.rss"},
}
WATCH_WIRE_SEC = 15            # CDN 이 60초 캐시한다(max-age=60) — 더 자주 봐도 소용없다
WATCH_NEWSROOMS: dict[str, str] = {
    # 회사 공식 뉴스룸. 11/23 엔비디아 복귀 발표는 여기에 13:55:00Z 로 올라왔고, 주가는
    # 바로 그 분(08:55 ET)에 뛰었다. 대상으로 뽑힌 회사만 돈다.
    "NVDA": "https://nvidianews.nvidia.com/rss.xml",
    "AAPL": "https://www.apple.com/newsroom/rss-feed.rss",
    "AMD": "https://ir.amd.com/news-events/press-releases/rss",
}
WATCH_NEWSROOM_SEC = 10
WATCH_NEWS_SEC = 60            # 일반 뉴스 피드(FEEDS) — 매체 RSS 자체가 분 단위로 늦다

# 시세 — 네이버 실시간 시세. 국장·미장(프리·애프터 포함)을 여러 종목 한 번에 준다.
WATCH_QUOTE_KR_URL = "https://polling.finance.naver.com/api/realtime/domestic/stock/{codes}"
WATCH_QUOTE_US_URL = "https://polling.finance.naver.com/api/realtime/worldstock/stock/{codes}"
WATCH_PRICE_SEC = 5
WATCH_PRICE_IDLE_SEC = 60      # 대상 종목 시장이 전부 닫혀 있을 때
# 급변 기준 — 2026-12-02 노이즈 정리. 11/30~12/2 알림 123건 중 68건이 급변이었고, 그중 41건이
# 세션 시작 10분 안(국장 08:00·09:00, 미장 04:00·09:30 ET)이었다. 같은 종목이 급등↔급락을 오가며
# 매번 새 알림이 되기도 했다(서진시스템 10분에 6건). 기준을 2%/3.5% → 3%/5% 로 올리고 아래 네 가지를 더했다.
WATCH_MOVE_1M_PCT = 3.0        # 1분 새 ±3% 이상이면 급변
WATCH_MOVE_5M_PCT = 5.0        # 5분 새 ±5% 이상이면 급변
WATCH_MOVE_OFFHOURS_X = 1.5    # 프리·애프터(넥스트레이드 포함)는 거래가 얇아 기준을 이만큼 곱한다
WATCH_MOVE_OPEN_QUIET_MIN = 10 # 세션이 열리고 이 시간 동안은 급변으로 치지 않는다(시가 흔들림)
WATCH_MOVE_COOLDOWN_MIN = 180  # 급변 알림 뒤 같은 종목의 새 급변 알림은 이만큼 쉰다
WATCH_MOVE_STRONG_X = 2.0      # 기준의 이 배수를 넘는 급변은 쉬는 중이어도 알린다(1분 6% 등)
WATCH_MOVE_STEP_PCT = 3.0      # 알림 뒤 3%p 더 움직이면 같은 메시지의 주가 줄을 고친다
WATCH_INCIDENT_MIN = 60        # 같은 종목 소식을 한 메시지로 묶는 시간

# 알릴 소식 — 호재·악재(중립 제외) 중 강도 이 이상만. 12/1~2 하루 즉시 판정 110건 중 85건이 중립이었고
# 중립·약한 소식까지 알림으로 나갔다(11/30~12/2 중립 알림 14건). 강도 2(±2~5%)는 무음, 3(±5% 이상)만 알림음.
WATCH_MIN_STRENGTH = 2
WATCH_OUTSIDE_MIN_STRENGTH = 3 # 감시 대상 밖 소식은 강도 3만(보유 종목이 아닐 가능성이 크다)
WATCH_REPEAT_HOURS = 12        # 같은 종목에 이 시간 안에 알린 제목과 거의 같으면 다시 안 보낸다

# AI 대상 선정 — 최근 이슈·예정된 일정·급등락을 보고 Claude 가 고른다.
WATCH_TARGET_MAX = 30
WATCH_TARGET_TIMES_KST = ("07:20", "15:40", "21:30")   # 국장 전 · 국장 뒤 · 미장 전
WATCH_HOT_HOURS = 24           # 대상 밖 종목에서 알림이 나면 이만큼 대상에 넣는다

# Claude — 즉시 판정·대상 선정·최종 확인은 Opus, 대상 밖 기사 1차 선별(1분마다 수십 건)만 Haiku.
# 즉시 판정을 Opus 로 바꾼 근거(2026-11-29 서버 실측, 견본 5건): Opus 2.3~7.7초·건당 $0.007,
# Haiku 1.6~5.7초·건당 $0.0002. 방향은 대체로 같았고 강도는 Opus 가 더 분명했다(사용자: "Haiku 는 구리다").
WATCH_QUICK_MODEL = os.getenv("WATCH_QUICK_MODEL", "claude-opus-5-5")
WATCH_SCREEN_MODEL = os.getenv("WATCH_SCREEN_MODEL", "claude-haiku-5-5")
WATCH_DEEP_MODEL = os.getenv("WATCH_DEEP_MODEL", "claude-opus-5-5")
WATCH_QUICK_TIMEOUT_SEC = 5    # 넘으면 판정 없이 먼저 보내고, 같은 호출의 답이 오면 메시지를 고친다
WATCH_QUICK_MAX_SEC = 30       # 그 호출을 기다리는 한도(넘으면 실패로 보고 다시 판정)
WATCH_SCREEN_SEC = 60          # 새 기사 1차 선별을 모아서 부르는 간격
WATCH_SCREEN_BATCH = 40
WATCH_SCREEN_MIN_IMPACT = 4    # 0~5. 이 이상만 Opus 확인으로
WATCH_CONFIRM_MAX_PER_DAY = 12
# 하루(KST) 상한. 넘으면 선별·확인을 멈추고, 대상 종목의 즉시 판정과 대상 선정만
# 1.5배까지 계속한다. 그 뒤엔 규칙 알림(공식 발표·시세 급변)만 나간다.
# 대상 선정을 1.5배 쪽에 둔 이유(2026-12-02): 미장 밤사이에 $0.8 을 다 써서(12/2 09:16 KST)
# 그날 15:40·21:30 선정이 규칙 선정으로 떨어졌다 — 무엇을 지켜볼지가 판정보다 먼저다.
WATCH_DAILY_BUDGET_USD = 0.8


def gemini_key() -> str | None:
    return os.getenv("GEMINI_API_KEY") or None


def anthropic_key() -> str | None:
    return os.getenv("ANTHROPIC_API_KEY") or None


def telegram_token() -> str | None:
    return os.getenv("TELEGRAM_BOT_TOKEN") or None


def telegram_chat_id() -> str | None:
    """첫 번째 수신자. 여러 명을 받으려면 `telegram_chat_ids()`를 쓴다."""
    ids = telegram_chat_ids()
    return ids[0] if ids else None


def telegram_chat_ids() -> list[str]:
    """수신자 목록.

    `TELEGRAM_CHAT_ID`에 콤마·공백·줄바꿈으로 여러 개를 넣을 수 있다.
    값이 하나뿐이면 길이 1 리스트라 기존 단일 수신자 동작과 완전히 같다.

        TELEGRAM_CHAT_ID=123456789
        TELEGRAM_CHAT_ID=123456789,987654321,-1001234567890

    개인 chat_id는 상대가 봇에게 먼저 `/start`를 보낸 뒤에야 잡힌다
    (텔레그램은 봇이 먼저 DM을 걸지 못한다). `telegram-whoami`로 확인할 것.
    음수 ID는 그룹/채널이다.
    """
    raw = os.getenv("TELEGRAM_CHAT_ID") or ""
    out: list[str] = []
    for part in re.split(r"[,\s]+", raw):
        part = part.strip()
        if part and part not in out:
            out.append(part)
    return out


def watch_chat_ids() -> list[str]:
    """속보 알림 수신자. `WATCH_TELEGRAM_CHAT_ID` 가 있으면 그쪽, 없으면 브리핑과 같다."""
    raw = os.getenv("WATCH_TELEGRAM_CHAT_ID") or ""
    ids = [p.strip() for p in re.split(r"[,\s]+", raw) if p.strip()]
    return list(dict.fromkeys(ids)) or telegram_chat_ids()


def universe(market: str) -> list[tuple[str, str, str, list[str]]]:
    return KR_UNIVERSE if market.upper() == "KR" else US_UNIVERSE


def all_universe() -> list[dict]:
    """Flattened universe with market tags, used by most modules.

    ETFs carry ``isEtf: True`` so the per-ticker pipeline can skip the expensive
    single-company news fetch + event backfill for them.
    """
    out: list[dict] = []
    groups = (
        ("KR", KR_UNIVERSE, False), ("US", US_UNIVERSE, False),
        ("KR", KR_ETF, True), ("US", US_ETF, True),
    )
    for market, rows, is_etf in groups:
        for code, name, exchange, aliases in rows:
            out.append({
                "code": code,
                "name": name,
                "market": market,
                "exchange": exchange,
                "aliases": aliases,
                "currency": "KRW" if market == "KR" else "USD",
                "isEtf": is_etf,
                "tier": 1,
            })
    return out

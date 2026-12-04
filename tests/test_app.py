# -*- coding: utf-8 -*-
"""tumi-simulator-web 로컬 검증 테스트.

실행:
    cd work/tumi-simulator-web
    python3 -m unittest discover -s tests -v

네이버 실서버 조회까지 확인하려면(선택):
    LIVE_TEST=1 python3 -m unittest tests.test_app.LiveNetworkTest -v
"""

import json
import os
import re
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as sim  # noqa: E402


HANNAM_BODY = """
[단독주택/매매] ★ 급매 ★ 한남5구역 46평
매매42억
감정가20억
초투22억

그밖에 다양한 매물 보유중~
자세한 사항은 언제든지 연락주세요
한남뉴타운 담당 : 담당 이사
010-0000-0000

■ 필수고지정보
   서울 용산구 동빙고동 **  /
 물건종류 /   단독주택 /  거래형태 /   매매 /
 가격 /   매매가:420,000만원 / 초기투자금:220,000만원 /
 면적 /   대지지분:75㎡ / 전용면적:80㎡ /
 총 층수 /   1층 /
 입주가능일 /   협의  /  사용승인일 /   1992  /
 방/욕실 /   -  /  주차수 /  0대(유료) /
 관리비 /   0 만원 /  방향 /  동  /
"""

Macheon_TEXT = """마천2구역 84㎡ / 매매 7.5억 / 초투 6.8억 / 감정 6억 / 비례율 101.26%"""

# 성북2구역 매물 사진(2026-12-03) OCR 결과와 같은 모양.
# 표 위에 '※ 금액단위: 만원'이 있고, 구분|예상|확정 세 열이라 숫자에 단위가 붙지 않는다.
SUNGBUK_TABLE_TEXT = """물건상세정보
매매가 대지지분 전용면적
62,000만원 76.00㎡ 23.14㎡
대표사업명
성북2구역 재개발
※ 금액단위: 만원
구분 예상 확정
투자정보 초기투자금 62,000 62,000
실투자금 62,000 62,000
매매가 62,000 62,000
보증금 0 0
대출금 0 0
총투자금 총매가 135,736 62,000
감정가 36,264 36,264
지분비례율 100% 0%
조합분양가 110,000 0
권리가 36,264 0
예상추가분담금 73,736 0
프리미엄 25,736 62,000
수 익\t예상시세\t250,000\t0
안전마진\t114,264\t0"""

# OCR 프롬프트가 단위를 붙여 돌려준 경우.
SUNGBUK_TABLE_UNIT_TEXT = """성북2구역 재개발
매매가: 62,000만원
※ 금액단위: 만원
초기투자금: 62,000만원
보증금: 0만원
감정가: 36,264만원
지분비례율: 100%
조합분양가: 110,000만원
권리가: 36,264만원
예상시세: 250,000만원"""

# 마천3구역 모니터 사진 3장(2026-12-03)의 라이브 OCR 결과를 그대로 옮긴 것.
# - 보증금 77,000만원이 표에 명시되어 있고, 초기투자금은 148,000/153,000 두 값이 섞여 있다.
# - 21981의 면적 칸은 '0㎡'(미입력), 21980의 예상 열에 감정가·비례율·조합원분양가가 있다.
MACHEON3_OCR_TEXT = """Briefing View::27450
물건번호: 27450
물건번호: 27450 물건종류: 다가구주택 물건상태: 공개·확정 거래구분: 매매 담당자: 직속팀 김경
Photo MAP
거여·마천 투자 포인트
· 강남의 유일한 뉴타운 총15,000세대 이상 주거지로 변모
· 성내천 복원 추진계획 (한강→성내천→남한산성)
· 초기 투자금 7억 초반 부터 시작! (인서울, 잠실 진입 교두보역할)
매매가: 230,000 만원
임대가가 보증금: 77,000 만원
임대가가 임대료: 75 만원
임대가가 만기일자: 2027-02-19
금융정보 대출/융자: 0 만원
금융정보 초기투자금: 148,000 만원
금융정보 개별공시지가: 평당 0 만원
금융정보 주택공시가격: 69,900 만원
컨설팅의견
거래구분: 매매
상태: 운영
입주예정일: -
적: 0㎡
지급: -
역세권,세안고
항: - 대단지 : 2,321세대 - 사업시행임박
위법건축물: N
방향: 남동향
방/욕실: 방: 14 / 욕실: 8
옵션금액: 0만원
타현금: 0만원
취득세: -22,425만원
기타: 0만원
소계: -22,425만원
기 납부액: 0만원
잔여금액: -22,425만원
유이자: 0만원
무이자: 0만원
연체이자: 0만원
소계: 0만원
예상시세: 320,000만원
안전마진: 112,425만원

기본정보
물건종류: 다가구주택
물건상태: 공개·확정 급매
면적: 대지지분: 175.00㎡ / 전용면적: 318.54㎡
주소지: 서울 송파구 마
주요사항: 사업시행인가

정비사업정보
대표사업명: 마천3구역 재개발
사업종류: 재개발
추진단계: 05 조합설립인가

건물정보
대지지분: 175.00㎡
전용면적: 318.54㎡
시공사: 자이
무료주차: 0대
유료주차: 0대

투자정보
투자정보: 초기투자금: 153,000만원
투자정보: 실투자금: 153,000만원
투자정보: 매매가: 230,000만원
투자정보: 보증금: 77,000만원
투자정보: 대출금: 0만원
투자정보: 종매가: 207,575만원
투자정보: 감정가: 180,578만원
총투자금: 지분비례율: 96%
총투자금: 조합원분양가: 150,930만원
총투자금: 권리가: 173,355만원
총투자금: 추가분담금: -22,425만원
총투자금: 프리미엄: 56,645만원
입주잔금: 추가납부액: -22,425만원
입주잔금: 잔여금액합계: -22,425만원"""

FAKE_ARTICLE = {
    "title": "[단독주택/매매] ★급매★ 한남5구역 46평 매매42억/초투22억",
    "content_html": "<p>" + HANNAM_BODY.replace("\n", "<br>") + "</p>",
    "content_text": "",
    "write_date": "2026.12.02",
    "menu": "한남뉴타운",
    "writer": "투미시스템 관리",
    "cafe_id": "26526004",
    "article_id": "46180",
    "cafe_slug": "real9990",
    "url": "https://m.cafe.naver.com/real9990/46180?art=TEST",
    "via": "share_token",
}

# 로그인 없이 열리는 공개 카페 글 API(v2.1) 응답 모양.
PUBLIC_API_JSON = {
    "result": {
        "cafeId": 26526004,
        "articleId": 46172,
        "article": {
            "id": 46172,
            "subject": "동작구 사당15구역 신속통합기획 선정지/초특가 급매",
            "contentHtml": "<p>사당15구역 84㎡ / 매매 7.5억 / 초투 6.8억 / 감정 6억 / 비례율 101.26%</p>",
            "writer": {"nick": "티엠"},
            "menu": {"name": "동작구"},
            "writeDate": "2026-12-03 10:00:00",
        },
    }
}


class _FakeResp:
    """requests 응답 대신 쓰는 최소 객체( status_code · url · json() · text )."""

    def __init__(self, status_code=200, url="", json_data=None, text=""):
        self.status_code = status_code
        self.url = url
        self._json = json_data
        self.text = text

    def json(self):
        if self._json is None:
            raise ValueError("no json")
        return self._json


class ExtractTest(unittest.TestCase):
    def test_price_appraisal_chodu_and_deposit(self):
        parsed = sim.extract(Macheon_TEXT, "마천2구역 84㎡")
        self.assertEqual(parsed["state"]["price"], "7.5")
        self.assertEqual(parsed["state"]["appraisal"], "6")
        self.assertEqual(parsed["state"]["ratio"], "101.26")
        # 기보증금 = 매매가 - 초투 = 0.7억
        self.assertEqual(parsed["state"]["deposit"], "0.7")
        self.assertEqual(parsed["fields"]["deposit"]["from"], "초투 역산")
        self.assertIn("마천2구역", parsed["state"]["name"])

    def test_money_notation_variants(self):
        got = sim.read_money("매매가 7억 5,000만원", 3)
        self.assertIsNotNone(got)
        self.assertAlmostEqual(got["eok"], 7.5, places=4)
        got2 = sim.read_money("매매 75000", 2)  # 단위 없는 숫자는 읽지 않는다
        self.assertIsNone(got2)

    def test_money_table_style_bare_thousands(self):
        # 매물 표의 '6억3000' 은 6억 3,000만(6.3억)이다.
        got = sim.read_money("매매가\n6억3000\n4억8900", 3)
        self.assertIsNotNone(got)
        self.assertAlmostEqual(got["eok"], 6.3, places=4)
        got2 = sim.read_money("초투 4억8900", 3)
        self.assertAlmostEqual(got2["eok"], 4.89, places=4)
        got3 = sim.read_money("매매가 6억3,000", 3)
        self.assertAlmostEqual(got3["eok"], 6.3, places=4)
        # 뒤에 세대·평 같은 단위가 붙은 숫자는 금액이 아니다.
        got4 = sim.read_money("매매가 6억 3000세대", 3)
        self.assertAlmostEqual(got4["eok"], 6.0, places=4)

    def test_photo_table_numbers_derive_deposit(self):
        body = "사당15구역 신속통합기획 선정지\n매매가\n초기투자금\n6억3000\n4억8900\n전세 1억4100\n엘베있는 다세대"
        parsed = sim.extract(body, "사당15구역")
        self.assertEqual(parsed["state"]["price"], "6.3")
        self.assertEqual(parsed["state"]["deposit"], "1.41")

    def test_sungbuk2_table_manwon_units(self):
        """성북2구역 표(※ 금액단위: 만원) 사진 회귀 — 단위 없는 숫자를 만원으로 읽는다."""
        parsed = sim.extract(SUNGBUK_TABLE_TEXT, "물건상세정보")
        st = parsed["state"]
        self.assertEqual(st["price"], "6.2")  # 62,000만원
        self.assertEqual(st["appraisal"], "3.6264")  # 36,264만원
        self.assertEqual(st["ratio"], "100")  # 지분비례율 100%
        self.assertEqual(st["unionPrice"], "11")  # 조합분양가 110,000만원
        self.assertEqual(st["newPrice"], "25")  # 예상시세 250,000만원
        self.assertEqual(st["deposit"], "0")  # 보증금 0 / 매매가-초투 0
        self.assertIn("성북2구역", st["name"])
        self.assertEqual(parsed["eok"]["rights"], 3.6264)  # 권리가 36,264만원
        self.assertEqual(st["rightsMode"], "ratio")  # 비례율이 있으면 자동 계산 우선
        self.assertFalse(any("감정" in w for w in parsed["warnings"]))
        self.assertFalse(any("비례율" in w for w in parsed["warnings"]))

    def test_sungbuk2_table_with_unit_suffix_from_ocr_prompt(self):
        parsed = sim.extract(SUNGBUK_TABLE_UNIT_TEXT, "성북2구역")
        st = parsed["state"]
        self.assertEqual(st["price"], "6.2")
        self.assertEqual(st["appraisal"], "3.6264")
        self.assertEqual(st["ratio"], "100")
        self.assertEqual(st["unionPrice"], "11")
        self.assertEqual(st["newPrice"], "25")

    def test_man_unit_context_only_with_table_note(self):
        # '금액단위: 만원' 표기가 있어야 단위 없는 숫자를 만원으로 읽는다.
        self.assertTrue(sim.has_man_unit_context("※ 금액단위: 만원\n감정가 36,264"))
        self.assertTrue(sim.has_man_unit_context("단위:만원"))
        self.assertFalse(sim.has_man_unit_context("감정가 36,264 36,264"))
        self.assertIsNone(sim.read_money("감정가 36,264 36,264", 4))
        got = sim.read_money("감정가 36,264 36,264", 4, man=True)
        self.assertAlmostEqual(got["eok"], 3.6264, places=4)
        # 뒤에 %·㎡·평·세대가 붙은 숫자는 금액이 아니다.
        self.assertIsNone(sim.read_money("감정가 100% 0%", 4, man=True))
        self.assertIsNone(sim.read_money("감정가 76.00㎡", 4, man=True))
        self.assertIsNone(sim.read_money("비례율 120세대", 4, man=True))

    def test_rights_falls_back_to_direct_when_ratio_missing(self):
        body = "성북2구역\n※ 금액단위: 만원\n감정가 36,264\n권리가 36,264\n매매가 62,000"
        parsed = sim.extract(body, "성북2구역")
        self.assertEqual(parsed["state"]["rightsMode"], "direct")
        self.assertEqual(parsed["state"]["rights"], "3.6264")

    def test_title_only_two_numbers(self):
        parsed = sim.extract("한남5구역 46평 매매42억/초투22억", "한남5구역 46평 매매42억/초투22억")
        self.assertEqual(parsed["state"]["price"], "42")
        self.assertEqual(parsed["state"]["deposit"], "20")
        self.assertIn("46평", parsed["state"]["area"])
        self.assertEqual(parsed["property_type"], "")  # 본문에 [종류/거래] 표기가 없음

    def test_ratio_defaults_to_100_with_warning(self):
        parsed = sim.extract(HANNAM_BODY, "한남5구역 46평")
        self.assertEqual(parsed["state"]["ratio"], "100")
        self.assertTrue(any("100%" in w for w in parsed["warnings"]))

    def test_disclosure_only_numbers_fill_state(self):
        text = """필수고지정보
        서울 송파구 마천동 1-1 /
        물건종류 / 단독주택 / 거래형태 / 매매 /
        가격 / 매매가:8억 / 초기투자금:3억 / 감정가:3억 /
        """
        parsed = sim.extract(text, "")
        self.assertEqual(parsed["state"]["price"], "8")
        self.assertEqual(parsed["state"]["appraisal"], "3")
        self.assertEqual(parsed["state"]["deposit"], "5")
        self.assertEqual(parsed["property_type"], "단독주택")
        self.assertEqual(parsed["trade_type"], "매매")

    def test_html_to_text_keeps_slash_layout(self):
        out = sim.html_to_text("<p>물건종류 / 단독주택</p><p>가격 / 매매가:8억</p>")
        self.assertIn("물건종류 / 단독주택", out)
        self.assertIn("가격 / 매매가:8억", out)

    def test_area_keeps_land_and_exclusive_together(self):
        """대지지분과 전용면적이 둘 다 있으면 하나만 고르지 않고 둘 다 담는다."""
        self.assertEqual(
            sim.find_area("면적 / 대지지분:75㎡ / 전용면적:80㎡"),
            "대지 75㎡ / 전용 80㎡",
        )
        parsed = sim.extract(HANNAM_BODY, "한남5구역 46평")
        self.assertEqual(parsed["state"]["area"], "대지 75㎡ / 전용 80㎡")

    def test_area_table_header_labels_pair_with_next_row(self):
        """성북2 표 캡처처럼 라벨 줄과 값 줄이 나뉜 경우."""
        parsed = sim.extract(SUNGBUK_TABLE_TEXT, "물건상세정보")
        self.assertEqual(parsed["state"]["area"], "대지 76.00㎡ / 전용 23.14㎡")

    def test_area_single_or_unlabeled(self):
        self.assertEqual(sim.find_area("전용면적 23.14㎡"), "전용 23.14㎡")
        self.assertEqual(sim.find_area("대지 76.00㎡"), "대지 76.00㎡")
        self.assertEqual(sim.find_area("마천2구역 84㎡ 매매 7.5억"), "84㎡")
        self.assertEqual(sim.find_area(""), "")

    def test_apply_type_parsed_separately_from_area(self):
        parsed = sim.extract("성북2구역 84타입 / 조합원분양가 11억 / 매매가 6.2억", "성북2구역")
        self.assertEqual(parsed["state"]["applyType"], "84타입")
        self.assertEqual(parsed["state"]["unionPrice"], "11")
        self.assertEqual(sim.find_apply_type("114 타입"), "114타입")
        self.assertEqual(sim.find_apply_type("84㎡"), "")

    def test_loan_amount_parsed(self):
        """대출금·대출·융자 금액을 억 문자열로 따로 뽑는다."""
        parsed = sim.extract(
            "마천2구역 84㎡ / 매매 7.5억 / 초투 6.8억 / 감정 6억 / 대출금 3억", "마천2구역 84㎡"
        )
        self.assertEqual(parsed["state"]["loan"], "3")
        self.assertEqual(parsed["fields"]["loan"]["raw"], "3억")
        self.assertEqual(parsed["state"]["deposit"], "0.7")  # 기보증금은 그대로 초투 역산
        self.assertIn("대출금 3억", parsed["summary"])
        self.assertEqual(parsed["labels"]["loan"], "3억")
        self.assertEqual(parsed["eok"]["loan"], 3)

        got = sim.extract("성북2구역 / 매매 7.5억 / 융자금 2억5,000만", "성북2구역")
        self.assertEqual(got["state"]["loan"], "2.5")

    def test_loan_none_and_zero(self):
        """'융자 없음'은 빈값, '대출금 0'은 0으로 돌려준다."""
        none_loan = sim.extract("마천2구역 / 매매 7.5억 / 융자 없음", "마천2구역")
        self.assertEqual(none_loan["state"]["loan"], "")
        zero_loan = sim.extract(
            "물건상세정보\n※ 금액단위: 만원\n매매가 62,000\n보증금 0\n대출금 0", "물건상세정보"
        )
        self.assertEqual(zero_loan["state"]["loan"], "0")

    def test_loan_ignores_loan_available_wording(self):
        """'대출 가능 3억' 같은 안내 문구의 숫자는 대출금이 아니다."""
        parsed = sim.extract("마천2구역 / 매매 7.5억 / 대출 가능 3억", "마천2구역")
        self.assertEqual(parsed["state"]["loan"], "")

    def test_loan_from_disclosure_block(self):
        text = """필수고지정보
        서울 송파구 마천동 1-1 /
        물건종류 / 단독주택 / 거래형태 / 매매 /
        가격 / 매매가:8억 / 초기투자금:5억 /
        융자금 / 1억 5,000만 /
        """
        parsed = sim.extract(text, "")
        self.assertEqual(parsed["state"]["loan"], "1.5")
        self.assertEqual(parsed["state"]["deposit"], "3")

    def test_mortgage_row_and_dash_lease_not_double_counted(self):
        """한남5구역 물건표: 임대 '-', 매도인근저당 20억, 실투자금 22억.

        매매가−실투자금(20억)을 보증금으로 역산하면 근저당 20억과 중복되므로 보증금은 0이다.
        """
        text = """한남 5구역 단독주택 매매 42억
매매금액 4,200,000,000
임대 -
매도인근저당 2,000,000,000
실투자금 2,200,000,000
46평 조합원분양가 3,188,000,000
"""
        parsed = sim.extract(text, "")
        st = parsed["state"]
        self.assertEqual(st["price"], "42")
        self.assertEqual(st["loan"], "20")
        self.assertEqual(st["deposit"], "0")
        self.assertEqual(st["deductMode"], "loan")
        self.assertFalse(any("초기투자금" in w for w in parsed["warnings"]))

    def test_deposit_mismatch_warning_accounts_for_loan(self):
        """보증금+대출금 합이 매매가−초투와 맞으면 경고하지 않는다."""
        parsed = sim.extract(
            "마천2구역 / 매매 10억 / 보증금 2억 / 대출금 3억 / 초기투자금 5억", "마천2구역"
        )
        self.assertEqual(parsed["state"]["deposit"], "2")
        self.assertFalse(any("초기투자금" in w for w in parsed["warnings"]))


class PropertyTypeTest(unittest.TestCase):
    """물건 종류(propertyType) — 표기 정규화·자동 검출·화면 전달."""

    def test_aliases_are_normalized(self):
        cases = [
            ("단독", "단독주택"),
            ("단독주택", "단독주택"),
            ("다세대주택", "다세대"),
            ("빌라", "다세대"),
            ("다가구주택", "다가구"),
            ("무허가주택", "무허가"),
            ("근생", "근린생활시설"),
            ("상가주택", "상가주택"),
            ("아파트", "아파트"),
            (" 나대지 ", "토지"),
            ("[단독]", "단독주택"),
            ("", ""),
            (None, ""),
            ("재개발", ""),
        ]
        for raw, want in cases:
            self.assertEqual(sim.normalize_prop_type(raw), want, raw)

    def test_detect_from_text_avoids_false_hits(self):
        self.assertEqual(sim.detect_property_type("사당15구역 6.3억 엘베있는 다세대"), "다세대")
        self.assertEqual(sim.detect_property_type("무허가 단독주택 매매 42억"), "무허가")
        self.assertEqual(sim.detect_property_type("마천3구역 근생 1층"), "근린생활시설")
        # '단독 진행·단독 매물'은 종류가 아니고, '인근 아파트 시세'도 물건 종류가 아니다.
        self.assertEqual(sim.detect_property_type("단독 진행 급매 / 매매 8억"), "")
        self.assertEqual(sim.detect_property_type("인근 아파트 시세 30억 / 매매 8억"), "")

    def test_bracket_type_and_name_without_type(self):
        parsed = sim.extract(HANNAM_BODY, "한남5구역 46평")
        self.assertEqual(parsed["propertyType"], "단독주택")
        self.assertEqual(parsed["property_type"], "단독주택")
        self.assertEqual(parsed["state"]["propertyType"], "단독주택")
        self.assertEqual(parsed["fields"]["propertyType"]["value"], "단독주택")
        # 종류는 카드 부제로 따로 나오므로 구역명에 붙이지 않는다.
        self.assertEqual(parsed["state"]["name"], "한남5구역")

    def test_label_line_type(self):
        text = "물건번호: 27450 물건종류: 다가구주택 물건상태: 공개·확정 거래구분: 매매\n매매가: 230,000만원"
        parsed = sim.extract(text, "")
        self.assertEqual(parsed["propertyType"], "다가구")

    def test_vision_property_type(self):
        obj = {"districtName": "사당15구역", "propertyType": "단독", "notes": "21959 사당15 물건표"}
        self.assertEqual(sim.state_from_vision(obj)["state"]["propertyType"], "단독주택")
        obj2 = {"districtName": "사당15구역", "notes": "21959 사당15 엘베있는 다세대"}
        parsed2 = sim.state_from_vision(obj2)
        self.assertEqual(parsed2["propertyType"], "다세대")
        self.assertEqual(parsed2["state"]["propertyType"], "다세대")
        self.assertIn("propertyType", sim.VISION_JSON_PROMPT)


class Macheon3OcrTest(unittest.TestCase):
    """마천3구역 모니터 사진 3장(2026-12-03) — 라이브 OCR 결과 그대로.

    표에 보증금 77,000만원이 적혀 있는데 매매가−초투 역산(8.2억)으로 덮어써
    기보증금이 틀렸고, 21981의 '0㎡'가 면적을 먹고, 21980의 프리미엄이 예상시세로
    들어가던 문제를 막는다.
    """

    def test_table_state_matches_listing(self):
        parsed = sim.extract(MACHEON3_OCR_TEXT, "Briefing View::27450")
        st = parsed["state"]
        self.assertEqual(st["name"], "마천3구역")
        self.assertEqual(st["area"], "대지 175.00㎡ / 전용 318.54㎡")
        self.assertEqual(st["price"], "23")  # 230,000만원
        self.assertEqual(st["deposit"], "7.7")  # 77,000만원 — 역산 8.2로 덮어쓰지 않는다
        self.assertEqual(st["loan"], "0")
        self.assertEqual(st["appraisal"], "18.0578")  # 180,578만원
        self.assertEqual(st["ratio"], "96")  # 지분비례율 96%
        self.assertEqual(st["unionPrice"], "15.093")  # 150,930만원
        self.assertEqual(st["newPrice"], "32")  # 예상시세 320,000만원
        self.assertEqual(parsed["fields"]["deposit"]["from"], "본문 표기")
        self.assertEqual(parsed["eok"]["chodu"], 15.3)  # 표와 맞는 153,000만원을 쓴다
        self.assertFalse([w for w in parsed["warnings"] if "보증금" in w])
        self.assertFalse([w for w in parsed["warnings"] if "비례율" in w])

    def test_explicit_deposit_is_never_overwritten_by_reverse_calc(self):
        parsed = sim.extract(
            "매매가: 230,000만원\n보증금: 77,000만원\n대출금: 0만원\n초기투자금: 148,000만원",
            "",
        )
        self.assertEqual(parsed["state"]["price"], "23")
        self.assertEqual(parsed["state"]["deposit"], "7.7")
        self.assertEqual(parsed["fields"]["deposit"]["from"], "본문 표기")
        # 표의 초기투자금이 매매가−보증금과 다르면 알려만 주고 보증금은 그대로 둔다.
        self.assertTrue(any("초기투자금" in w for w in parsed["warnings"]))

    def test_deposit_still_derived_when_missing(self):
        parsed = sim.extract("매매가: 230,000만원\n초기투자금: 148,000만원", "")
        self.assertEqual(parsed["state"]["deposit"], "8.2")
        self.assertEqual(parsed["fields"]["deposit"]["from"], "초투 역산")

    def test_premium_is_not_expected_price(self):
        """21980만 올렸을 때 프리미엄 56,645를 예상시세로 쓰지 않는다."""
        text = """물건상세정보
기본정보
면적: 대지지분: 175.00㎡ / 전용면적: 318.54㎡
대표사업명: 마천3구역 재개발
투자정보
초기투자금: 153,000만원
매매가: 230,000만원
보증금: 77,000만원
대출금: 0만원
감정가: 180,578만원
지분비례율: 96%
조합원분양가: 150,930만원
프리미엄: 56,645만원"""
        parsed = sim.extract(text, "물건상세정보")
        self.assertEqual(parsed["state"]["newPrice"], "")
        self.assertIsNone(parsed["eok"]["newPrice"])
        self.assertTrue(any("예상시세" in w for w in parsed["warnings"]))
        # 같은 표에서 감정가·비례율·조합원분양가를 놓치지 않는다.
        self.assertEqual(parsed["state"]["appraisal"], "18.0578")
        self.assertEqual(parsed["state"]["ratio"], "96")
        self.assertEqual(parsed["state"]["unionPrice"], "15.093")
        self.assertEqual(parsed["state"]["deposit"], "7.7")

    def test_zero_area_line_is_ignored(self):
        self.assertEqual(sim.find_area("적: 0㎡\n지급: -"), "")
        self.assertEqual(
            sim.find_area("면적\n적: 0㎡\n면적: 대지지분: 175.00㎡ / 전용면적: 318.54㎡"),
            "대지 175.00㎡ / 전용 318.54㎡",
        )
        parsed = sim.extract("물건번호: 27450\n적: 0㎡\n예상시세: 320,000만원", "")
        self.assertEqual(parsed["state"]["area"], "")
        self.assertEqual(parsed["state"]["newPrice"], "32")


class VisionJsonTest(unittest.TestCase):
    """사진 여러 장을 한 번에 Gemini Vision에 넣고 JSON으로 바로 받는 경로."""

    VISION_OBJ = {
        "districtName": "마천3구역",
        "landAreaSqm": 175.0,
        "exclusiveAreaSqm": 318.54,
        "areaText": None,
        "buyManwon": 230000,
        "depositManwon": 77000,
        "initialManwon": 153000,
        "loanManwon": 0,
        "appraisalManwon": 180578,
        "ratioPct": 96,
        "unionPriceManwon": 150930,
        "rightsManwon": 173355,
        "applyType": None,
        "newPriceManwon": 320000,
        "notes": "21979 임대가 표, 21980 예상 열, 21981 수익 표",
    }

    def setUp(self):
        self.client = sim.app.test_client()

    def test_state_from_vision_json(self):
        parsed = sim.state_from_vision(dict(self.VISION_OBJ))
        st = parsed["state"]
        self.assertEqual(st["name"], "마천3구역")
        self.assertEqual(st["area"], "대지 175㎡ / 전용 318.54㎡")
        self.assertEqual(st["price"], "23")
        self.assertEqual(st["deposit"], "7.7")
        self.assertEqual(st["loan"], "0")
        self.assertEqual(st["appraisal"], "18.0578")
        self.assertEqual(st["ratio"], "96")
        self.assertEqual(st["unionPrice"], "15.093")
        self.assertEqual(st["newPrice"], "32")
        self.assertEqual(parsed["fields"]["deposit"]["from"], "본문 표기")
        self.assertFalse(parsed["warnings"])

    def test_vision_deposit_not_recalculated(self):
        obj = dict(self.VISION_OBJ)
        obj["initialManwon"] = 148000  # 표의 초기투자금이 보증금과 어긋나는 경우
        parsed = sim.state_from_vision(obj)
        self.assertEqual(parsed["state"]["deposit"], "7.7")
        self.assertEqual(parsed["fields"]["deposit"]["from"], "본문 표기")
        self.assertTrue(any("초기투자금" in w for w in parsed["warnings"]))

    def test_vision_lease_dash_and_mortgage_not_double_counted(self):
        """한남5구역 표: 임대 '-', 매도인근저당 20억, 실투자금 22억 → 기보증금 0·대출금 20억."""
        obj = {
            "districtName": "한남5구역",
            "buyManwon": 420000,
            "depositManwon": "-",
            "initialManwon": 220000,
            "loanManwon": 200000,
            "appraisalManwon": None,
            "ratioPct": None,
            "unionPriceManwon": 318800,
            "rightsManwon": 199548.2,
            "newPriceManwon": None,
            "notes": "21994 물건표",
        }
        parsed = sim.state_from_vision(obj)
        st = parsed["state"]
        self.assertEqual(st["price"], "42")
        self.assertEqual(st["deposit"], "0")
        self.assertEqual(st["loan"], "20")
        self.assertEqual(st["deductMode"], "loan")  # 보증금 0이면 대출금만 빼기(초투 22억)
        self.assertEqual(parsed["fields"]["deposit"]["from"], "본문 표기(임대 없음)")
        # 대출금을 보증금으로 중복 계산하지 않으므로 초기투자금 경고도 없다
        self.assertFalse(any("초기투자금" in w for w in parsed["warnings"]))

    def test_vision_blank_falls_back(self):
        self.assertTrue(sim._vision_blank({"districtName": None, "buyManwon": None}))
        self.assertFalse(sim._vision_blank({"buyManwon": 230000}))

    def test_vision_district_name_drops_business_kind(self):
        obj = dict(self.VISION_OBJ)
        obj["districtName"] = "성북2구역 재개발"
        self.assertEqual(sim.state_from_vision(obj)["state"]["name"], "성북2구역")
        obj["districtName"] = "마천3구역"
        self.assertEqual(sim.state_from_vision(obj)["state"]["name"], "마천3구역")

    def test_parse_image_uses_one_vision_call_for_all_photos(self):
        body = {
            "candidates": [
                {"content": {"parts": [{"text": json.dumps(self.VISION_OBJ, ensure_ascii=False)}]}}
            ]
        }
        posts = []

        def fake_post(url, json=None, headers=None, timeout=None):
            posts.append((url, json))
            return _FakeResp(status_code=200, json_data=body)

        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "test-key"}, clear=False), \
                mock.patch.object(sim.requests, "post", side_effect=fake_post), \
                mock.patch.object(sim, "run_ocr") as text_ocr:
            j = self.client.post(
                "/api/parse-image",
                json={"images": ["data:image/jpeg;base64,AAAA", "data:image/jpeg;base64,BBBB", "data:image/jpeg;base64,CCCC"]},
            ).get_json()
        self.assertTrue(j["ok"], j.get("error"))
        self.assertEqual(len(posts), 1)  # 사진 3장을 한 번의 호출로
        parts = posts[0][1]["contents"][0]["parts"]
        self.assertEqual(sum(1 for p in parts if "inline_data" in p), 3)
        self.assertEqual(posts[0][1]["generationConfig"]["responseMimeType"], "application/json")
        text_ocr.assert_not_called()
        self.assertEqual(j["ocr"]["mode"], "json")
        self.assertEqual(j["state"]["name"], "마천3구역")
        self.assertEqual(j["state"]["deposit"], "7.7")
        self.assertEqual(j["state"]["appraisal"], "18.0578")
        self.assertEqual(j["state"]["ratio"], "96")
        self.assertEqual(j["state"]["unionPrice"], "15.093")
        self.assertEqual(j["state"]["newPrice"], "32")

    def test_parse_image_falls_back_to_text_when_json_fails(self):
        with mock.patch.object(sim, "ocr_provider", return_value="gemini"), \
                mock.patch.object(sim, "run_vision_json", side_effect=sim.OcrError("JSON 실패", "ocr_json")), \
                mock.patch.object(sim, "run_ocr", return_value=(MACHEON3_OCR_TEXT, "gemini-3.5-flash-lite")):
            j = self.client.post(
                "/api/parse-image", json={"image": "data:image/jpeg;base64,AAAA"}
            ).get_json()
        self.assertTrue(j["ok"], j.get("error"))
        self.assertEqual(j["state"]["deposit"], "7.7")
        self.assertEqual(j["vision_fallback"], "JSON 실패")


class MoneyUnitTest(unittest.TestCase):
    """사진의 금액 표기를 모델이 그대로 옮기면 Python이 결정론적으로 만원으로 환산한다."""

    def test_raw_won_strings_are_divided_by_10000(self):
        cases = {
            "4,200,000,000": 420000,
            "3,188,000,000": 318800,
            "1,995,482,000": 199548.2,
            "2,204,518,000": 220451.8,
            "770,000,000": 77000,
            "3,188,000,000원": 318800,
            "4200000000": 420000,
        }
        for raw, want in cases.items():
            self.assertAlmostEqual(sim._manwon(raw), want, places=4, msg=raw)

    def test_small_numbers_stay_manwon(self):
        self.assertEqual(sim._manwon("36,264"), 36264)
        self.assertEqual(sim._manwon("36,264만원"), 36264)
        self.assertEqual(sim._manwon("180,578"), 180578)
        self.assertEqual(sim._manwon("180,578", "만원"), 180578)
        self.assertEqual(sim._manwon(230000), 230000)

    def test_eok_jo_and_man_strings(self):
        self.assertEqual(sim._manwon("23억"), 230000)
        self.assertEqual(sim._manwon("7억 7,000만원"), 77000)
        self.assertEqual(sim._manwon("6억3000"), 63000)
        self.assertEqual(sim._manwon("1조 2,000억"), 120000000)
        self.assertEqual(sim._manwon("7.7억"), 77000)

    def test_unit_hint_won_divides(self):
        self.assertAlmostEqual(sim._manwon("420,000,000", "원"), 42000)
        # 힌트가 없거나 '만원'이면 4~7자리는 그대로 만원 단위
        self.assertEqual(sim._manwon("420,000", None), 420000)
        self.assertEqual(sim._manwon("420,000", "만원"), 420000)

    def test_prompt_asks_to_copy_text_not_divide(self):
        self.assertIn("unitHint", sim.VISION_JSON_PROMPT)
        self.assertIn("그대로 문자열", sim.VISION_JSON_PROMPT)
        self.assertIn("암산", sim.VISION_JSON_PROMPT)
        self.assertNotIn("→318800", sim.VISION_JSON_PROMPT)

    def test_21994_table_raw_strings(self):
        """한남5구역 21994 엑셀 표(원 단위) — 조합원분양가가 31억 8,800만으로 나와야 한다."""
        obj = {
            "districtName": "한남5구역",
            "unitHint": "원",
            "buyManwon": "4,200,000,000",
            "depositManwon": "-",
            "initialManwon": "2,200,000,000",
            "loanManwon": "2,000,000,000",
            "appraisalManwon": "1,995,482,000",
            "ratioPct": None,
            "unionPriceManwon": "3,188,000,000",
            "rightsManwon": "1,995,482,000",
            "newPriceManwon": None,
            "notes": "21994 한남5구역 물건표",
        }
        parsed = sim.state_from_vision(obj)
        st = parsed["state"]
        self.assertEqual(st["price"], "42")
        self.assertEqual(st["appraisal"], "19.9548")
        self.assertEqual(st["unionPrice"], "31.88")
        self.assertEqual(st["loan"], "20")
        self.assertEqual(st["deposit"], "0")
        self.assertEqual(parsed["labels"]["unionPrice"], "31.88억")
        self.assertEqual(parsed["fields"]["unionPrice"]["raw"], "31.88억")
        self.assertFalse(any("자릿수" in w for w in parsed["warnings"]))

    def test_tenth_shift_is_corrected_with_warning(self):
        """모델이 혹시 0을 하나 덜 떼고 3,188,000을 돌려줘도 10배 오류를 잡아낸다."""
        obj = {
            "districtName": "한남5구역",
            "buyManwon": "4,200,000,000",
            "appraisalManwon": "1,995,482,000",
            "unionPriceManwon": "3,188,000",
            "notes": "21994",
        }
        parsed = sim.state_from_vision(obj)
        self.assertEqual(parsed["state"]["unionPrice"], "31.88")
        self.assertTrue(any("자릿수" in w for w in parsed["warnings"]))

    def test_implausible_price_kept_with_warning(self):
        obj = {
            "districtName": "한남5구역",
            "buyManwon": "4,200,000,000",
            "unionPriceManwon": "500,000,000,000",
            "notes": "21994",
        }
        parsed = sim.state_from_vision(obj)
        self.assertEqual(parsed["state"]["unionPrice"], "5000")
        self.assertTrue(any("조합원분양가" in w for w in parsed["warnings"]))



class DisclosureTest(unittest.TestCase):
    def test_real_block(self):
        d = sim.parse_disclosures(HANNAM_BODY)
        self.assertTrue(d["found"])
        self.assertEqual(d["address"], "서울 용산구 동빙고동 **")
        self.assertEqual(d["map"]["property_type"], "단독주택")
        self.assertEqual(d["map"]["trade_type"], "매매")
        self.assertEqual(d["map"]["price"], "420,000만원")
        self.assertEqual(d["map"]["chodu"], "220,000만원")
        self.assertEqual(d["map"]["land_area"], "75㎡")
        self.assertEqual(d["map"]["exclusive_area"], "80㎡")
        self.assertEqual(d["map"]["move_in"], "협의")
        self.assertEqual(d["map"]["parking"], "0대(유료)")
        labels = [i["label"] for i in d["items"]]
        self.assertIn("매매가", labels)
        self.assertIn("초기투자금", labels)

    def test_absent(self):
        d = sim.parse_disclosures("그냥 매물 소개 글입니다. 매매 7억.")
        self.assertFalse(d["found"])
        self.assertEqual(d["items"], [])

    def test_compact_slashes_and_alt_title(self):
        text = """[중개대상물 표시]
        부산 해운대구 우동 123
        물건종류/아파트/거래형태/매매/가격/매매가:9억/보증금:2억/면적/전용면적:84㎡
        """
        d = sim.parse_disclosures(text)
        self.assertTrue(d["found"])
        self.assertEqual(d["map"]["property_type"], "아파트")
        self.assertEqual(d["map"]["price"], "9억")
        self.assertEqual(d["map"]["deposit"], "2억")
        self.assertEqual(d["map"]["exclusive_area"], "84㎡")

    def test_group_does_not_leak(self):
        d = sim.parse_disclosures(HANNAM_BODY)
        groups = {i["label"]: i["group"] for i in d["items"]}
        self.assertEqual(groups.get("매매가"), "가격")
        self.assertEqual(groups.get("전용면적"), "면적")
        self.assertEqual(groups.get("입주가능일"), "")
        self.assertEqual(groups.get("방향"), "")


class IdentifyTest(unittest.TestCase):
    def test_share_link_redirect_form(self):
        ids = sim._identify(
            "https://m.cafe.naver.com/real9990/46180?art=abc.def.ghi"
        )
        self.assertEqual(ids["slug"], "real9990")
        self.assertEqual(ids["article_id"], "46180")
        self.assertEqual(ids["art"], "abc.def.ghi")

    def test_numeric_cafe_path(self):
        ids = sim._identify(
            "https://m.cafe.naver.com/ca-fe/web/cafes/26526004/articles/46180"
        )
        self.assertEqual(ids["cafe_id"], "26526004")
        self.assertEqual(ids["article_id"], "46180")

    def test_pc_short_path(self):
        ids = sim._identify("https://cafe.naver.com/real9990/46180")
        self.assertEqual(ids["slug"], "real9990")
        self.assertEqual(ids["article_id"], "46180")
        self.assertIsNone(ids["art"])

    def test_article_read_nhn(self):
        ids = sim._identify(
            "https://cafe.naver.com/ArticleRead.nhn?clubid=26526004&articleid=46180"
        )
        self.assertEqual(ids["cafe_id"], "26526004")
        self.assertEqual(ids["article_id"], "46180")


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.client = sim.app.test_client()

    def test_health(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NAVER_NID_AUT", None)
            os.environ.pop("NAVER_NID_SES", None)
            j = self.client.get("/api/health").get_json()
        self.assertTrue(j["ok"])
        self.assertFalse(j["cafe_auth_configured"])
        self.assertIn("version", j)
        self.assertIn("ocr_configured", j)

    def test_health_with_cookie_env(self):
        with mock.patch.dict(
            os.environ, {"NAVER_NID_AUT": "a", "NAVER_NID_SES": "b"}, clear=False
        ):
            j = self.client.get("/api/health").get_json()
        self.assertTrue(j["cafe_auth_configured"])

    def test_access_gate_optional(self):
        with mock.patch.dict(
            os.environ, {"APP_USERNAME": "tumi", "APP_PASSWORD": "pw123!"}, clear=False
        ):
            self.assertEqual(self.client.get("/").status_code, 401)
            self.assertEqual(
                self.client.post("/api/parse-text", json={"text": Macheon_TEXT}).status_code,
                401,
            )
            import base64 as _b64

            token = _b64.b64encode(b"tumi:pw123!").decode()
            ok = self.client.get("/", headers={"Authorization": "Basic " + token})
            self.assertEqual(ok.status_code, 200)
            # 상태 체크는 인증 없이도 열린다
            self.assertEqual(self.client.get("/api/health").status_code, 200)

    def test_index_served_and_standalone(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        html = r.get_data(as_text=True)
        self.assertIn("TUMI", html)
        self.assertIn("매물 자동 채우기", html)
        self.assertNotIn("prompt:", html)
        self.assertNotIn("자비스", html)
        self.assertIn("api/parse-cafe", html)
        self.assertIn("api/parse-image", html)
        self.assertEqual(r.headers.get("X-Robots-Tag"), "noindex, nofollow")

    def test_index_photo_label_and_multiple_input(self):
        """화면 표기는 '물건 정보 사진', 파일 입력은 여러 장 선택(multiple)."""
        html = self.client.get("/").get_data(as_text=True)
        self.assertNotIn("SFA", html)
        self.assertIn("물건 정보 사진", html)
        self.assertIn("물건 정보 · 카톡 문구", html)
        m = re.search(r'<input[^>]*id="photoInput"[^>]*>', html)
        self.assertIsNotNone(m)
        self.assertIn("multiple", m.group(0))
        self.assertIn("type=\"file\"", m.group(0))
        # 사진 여러 장을 한 번에 보내는 자리(images 배열)
        self.assertIn("images: items.map", html)

    def test_static_icon_and_manifest(self):
        """홈 화면 아이콘·manifest(설치형 앱) 파일이/static 경로로 서빙된다."""
        r = self.client.get("/static/icon-512.png")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers.get("Content-Type"), "image/png")
        self.assertEqual(self.client.get("/static/icon-192.png").status_code, 200)

        m = self.client.get("/static/manifest.json")
        self.assertEqual(m.status_code, 200)
        self.assertIn("application/json", m.headers.get("Content-Type", ""))
        data = m.get_json()
        self.assertEqual(data["name"], "TUMI 시뮬레이터")
        self.assertEqual(data["short_name"], "TUMI 시뮬")
        self.assertEqual(data["start_url"], "/")
        self.assertEqual(data["display"], "standalone")
        self.assertEqual(data["background_color"], "#F8F7F4")
        self.assertEqual(data["theme_color"], "#FF6B00")
        self.assertIn("/static/icon-512.png", [i["src"] for i in data["icons"]])

        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('<link rel="icon" type="image/png" href="/static/icon-512.png">', html)
        self.assertIn('<link rel="apple-touch-icon" href="/static/icon-512.png">', html)
        self.assertIn('<link rel="manifest" href="/static/manifest.json">', html)

    def test_index_preset_section_removed(self):
        """'빠른 프리셋' 카드 영역은 화면에서 완전히 뺐다."""
        html = self.client.get("/").get_data(as_text=True)
        self.assertNotIn("빠른 프리셋", html)
        self.assertNotIn("presetRow", html)
        self.assertNotIn("상도15구역", html)
        self.assertNotIn("성수1지구", html)

    def test_index_apply_type_and_png_save(self):
        """신청 타입(applyType)은 기존 물건 면적과 분리되고, 캠처 모드에 이미지 저장 버튼이 있다."""
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('id="f-applyType"', html)
        self.assertIn('id="applyTypeChips"', html)
        self.assertIn("📥 이미지 저장", html)
        self.assertIn('id="btnSavePng"', html)
        self.assertIn("TUMI_", html)
        # 카드·카톡 요약은 신청 타입만 붙이고 기존 물건 면적은 붙이지 않는다.
        self.assertIn("function unionLabel()", html)
        self.assertNotIn("' (' + state.area.trim() + ')'", html)

    def test_index_loan_field_pyeong_and_deduct_mode(self):
        """대출금 입력·차감 기준 3버튼·확인 모달·평 환산이 화면에 있다."""
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('id="f-loan"', html)
        self.assertIn("대출금 (선택)", html)
        self.assertIn("보증금만 빼기", html)
        self.assertIn("대출금만 빼기", html)
        self.assertIn("둘 다 빼기", html)
        self.assertIn('id="deductOpts"', html)
        self.assertIn('id="loanModal"', html)
        self.assertIn("대출금(' + lv + ')이 확인됐습니다", html)
        # 평 환산 — 입력칸은 ㎡ 그대로, 카드·PNG·카톡만 평으로
        self.assertIn("function areaPyeongText", html)
        self.assertIn("3.305785", html)
        self.assertIn("약 ' + p + '평", html)
        self.assertIn("function initSubText", html)

    def test_index_premium_tile_and_extra_row(self):
        """카드·PNG 모두 프리미엄(P)은 상단 타일, 추가분담금(환급금)은 하단 세부내역에 둔다."""
        html = self.client.get("/").get_data(as_text=True)
        # 상단 타일: 프리미엄 (P) / 오른쪽 타일은 총 매수원가 그대로
        self.assertIn('id="cPremiumLabel"', html)
        self.assertIn('id="cPremium"', html)
        self.assertIn("매매가 − 권리가액", html)
        self.assertNotIn('id="cExtraLabel"', html)
        # 세부내역: 프리미엄 행 대신 추가분담금/환급금 행, 비례율·조합원분양가 제외, 100%면 감정평가액·아니면 권리가액
        self.assertNotIn("['프리미엄 (P)'", html)
        self.assertNotIn("['추정 비례율'", html)
        self.assertIn("예상 환급금' : '예상 추가분담금'", html)
        # 볼드 강조 — 화면 DOM과 Canvas PNG 공통
        self.assertIn(".spec-k.emph", html)
        self.assertIn(".spec-v.emph", html)
        self.assertIn("font-weight:800; color:var(--c-ink2)", html)
        self.assertIn("pngFont(ctx, 800, 15)", html)
        self.assertIn("var w = emph ? 800 : 500;", html)

    def test_index_ratio_modal_and_switches(self):
        """비례율이 100%가 아니면 100%/원본을 묻는 모달과 전환 칩이 있고, P는 매매가−권리가액이다."""
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('id="ratioModal"', html)
        self.assertIn('id="ratioModalOpts"', html)
        self.assertIn("비례율 100%로 맞추기", html)
        self.assertIn("권리가액 = 감정평가액 × ", html)
        self.assertIn("추정 비례율을 어떻게 적용할까요?", html)
        self.assertIn('id="ratioChips"', html)
        self.assertIn('id="btnRatio100"', html)
        self.assertIn('id="btnRatioOrig"', html)
        # 프리미엄(P) = 매매가 − 권리가액, 부제도 같은 식
        self.assertIn("var p = (price !== null && rights !== null) ? price - rights : null;", html)
        self.assertIn("function openRatioAsk", html)
        self.assertIn("function ratioNeedsAsk", html)

    def test_index_property_type_field_and_chips(self):
        """물건 종류 입력칸·1탭 칩이 있고, 카드 부제·카톡 요약 맨 앞에 붙는다."""
        html = self.client.get("/").get_data(as_text=True)
        self.assertIn('id="f-prop-type"', html)
        self.assertIn('placeholder="예) 단독주택"', html)
        self.assertIn('id="propTypeChips"', html)
        for t in ("단독주택", "다가구", "다세대", "무허가", "상가주택", "아파트"):
            self.assertIn("'" + t + "'", html)
        self.assertIn("function renderPropTypeChips", html)
        # 카드(DOM·Canvas PNG)는 cardSubText 한 곳에서, 카톡 요약은 같은 순서로
        self.assertIn("if (prop) parts.push(prop);", html)
        self.assertIn("var specHead = [propTxt, areaTxt]", html)
        self.assertIn("'propertyType'", html)  # localStorage(현재 조건)에 함께 남는다

    def test_kakao_summary_uses_spec_rows(self):
        """카톡 요약 복사의 하단 세부내역은 캡처용 카드와 같은 specRows(c)를 그대로 쓴다."""
        html = self.client.get("/").get_data(as_text=True)
        start = html.index("function buildText()")
        end = html.index("function copyText(", start)
        build = html[start:end]
        # specRows 한 곳에서 항목·값·순서를 가져온다.
        self.assertIn("var rows = specRows(c);", build)
        self.assertIn("L.push('▫️ ' + rows[i][0] + ' ' + rows[i][1]);", build)
        # 옛 개별 나열은 사라졌다 — 비례율·조합원분양가·감정평가액과 권리가액 동시 출력 없음
        self.assertNotIn("추정 비례율", build)
        self.assertNotIn("unionLabel()", build)
        self.assertNotIn("감정평가액 ' + fmtAmt(c.appraisal)", build)
        self.assertNotIn("권리가액 ' + fmtAmt(c.rights)", build)
        # 상단 요약(▪️) 4줄과 날짜 줄은 빠지고, 제목만 ▪️로 남는다.
        self.assertNotIn("TUMI 재개발 매수 시뮬레이션", build)
        self.assertNotIn("▪️ 초기투자금", build)
        self.assertNotIn("▪️ 예상 프리미엄", build)
        self.assertNotIn("▪️ 총매매가", build)
        self.assertNotIn("▪️ 예상 안전마진", build)
        # 총매매가·예상 안전마진은 세부내역 아래 ▫️로 통합
        self.assertIn("if (c.total !== null) L.push('▫️ 총매매가 ' + fmtAmt(c.total));", build)
        self.assertIn("if (c.margin !== null) L.push('▫️ 예상 안전마진 '", build)
        self.assertLess(build.index("var rows = specRows(c);"), build.index("▫️ 총매매가"))
        self.assertLess(build.index("▫️ 총매매가"), build.index("▫️ 예상 안전마진"))
        # 물건종류·평형 머리(▫️ specHead)·안내문은 그대로
        self.assertIn("L.push('▪️ ' + title);", build)
        self.assertIn("var specHead = [propTxt, areaTxt]", build)
        self.assertIn("※ 본 시뮬레이션은 현재 고시·추정치 기준 참고용이며", build)
        self.assertIn("투미재개발부동산중개법인", build)

    def test_index_manual_accordion_and_saved_removed(self):
        """입력 4블록은 '매물내역 직접입력' 아코디언에 기본 접힘으로 묶이고, 저장한 매물·💾는 완전히 뺐다."""
        html = self.client.get("/").get_data(as_text=True)

        # 접이 버튼 — 기본 접힘(▼), 펼치면 ▲로 바뀜
        self.assertIn('id="btnManual"', html)
        self.assertIn("매물내역 직접입력 ▼", html)
        self.assertIn("매물내역 직접입력 ▲", html)
        self.assertIn('id="manualPanel"', html)
        self.assertIn("aria-expanded=\"false\"", html)
        self.assertIn("aria-controls=\"manualPanel\"", html)
        btn = re.search(r'<button[^>]*id="btnManual"[^>]*>', html)
        self.assertIsNotNone(btn)
        self.assertNotIn("open", btn.group(0))  # 초기 로드 시 접힌 상태
        self.assertIn("function setManualOpen", html)
        self.assertIn("function toggleManual", html)
        self.assertIn("setManualOpen(!el('manualPanel').classList.contains('open'))", html)
        self.assertIn("setManualOpen(false)", html)  # init에서 늘 접힘으로 시작
        self.assertIn(".manual-panel{ display:none; }", html)
        self.assertIn(".manual-panel.open{ display:block;", html)

        # 물건·가격·권리·분담금·시세 4블록은 모두 접이 패널 안에 있다.
        start = html.index('id="manualPanel"')
        end = html.index('<section class="panel-card">')
        panel = html[start:end]
        for head in ("<h2>물건</h2>", "<h2>가격</h2>", "<h2>권리 · 분담금</h2>", "<h2>시세</h2>"):
            self.assertIn(head, panel)
        self.assertLess(html.index('id="autofill"'), start)
        # 자동 채우기·필수 고지정보는 접이 패널 밖에 있어 접힌 채로도 보인다.
        self.assertLess(html.index('id="noticeBlock"'), start)
        self.assertNotIn('id="btnManual"', panel)

        # 저장한 매물 섹션·💾 저장 버튼·목록 JS 전부 제거
        self.assertNotIn("저장한 매물", html)
        self.assertNotIn('id="btnSave"', html)
        self.assertNotIn("💾", html)
        for gone in ("savedList", "savedEmpty", "savedCount", "renderSaved", "listItems", "saveItem", "loadItem", "deleteItem", "K_ITEM"):
            self.assertNotIn(gone, html)
        # 하단 고정 바에는 핵심 버튼만 남는다.
        bar = html[html.index('<div class="bottombar">'):html.index('<div class="capture-actions"')]
        self.assertIn('id="btnCapture"', bar)
        self.assertIn('id="btnCopy"', bar)

    def test_parse_text_returns_property_type(self):
        j = self.client.post(
            "/api/parse-text",
            json={"text": "[단독주택/매매] 한남5구역 46평 매매42억 감정20억 초투22억"},
        ).get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["propertyType"], "단독주택")
        self.assertEqual(j["state"]["propertyType"], "단독주택")

    def test_parse_text_returns_loan(self):
        j = self.client.post(
            "/api/parse-text",
            json={"text": "마천2구역 84㎡ / 매매 7.5억 / 초투 6.8억 / 대출금 3억"},
        ).get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["state"]["loan"], "3")

    def test_parse_text(self):
        j = self.client.post("/api/parse-text", json={"text": Macheon_TEXT}).get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["source"], "text")
        self.assertEqual(j["state"]["price"], "7.5")
        self.assertEqual(j["state"]["_source"], "text")

    def test_parse_text_empty(self):
        j = self.client.post("/api/parse-text", json={"text": "  "}).get_json()
        self.assertFalse(j["ok"])
        self.assertEqual(j["code"], "no_text")

    def test_parse_text_from_html(self):
        html = "<p>마천2구역 84㎡</p><p>매매 7.5억 / 초투 6.8억 / 감정 6억</p>"
        j = self.client.post("/api/parse-text", json={"text": html}).get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["state"]["price"], "7.5")
        self.assertEqual(j["state"]["deposit"], "0.7")

    def test_parse_cafe_empty(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NAVER_NID_AUT", None)
            os.environ.pop("NAVER_NID_SES", None)
            os.environ.pop("NAVER_COOKIE", None)
            j = self.client.post("/api/parse-cafe", json={"url": ""}).get_json()
        self.assertFalse(j["ok"])
        self.assertEqual(j["code"], "no_url")

    def test_parse_cafe_rejects_other_hosts(self):
        j = self.client.post(
            "/api/parse-cafe", json={"url": "https://example.com/real9990/46180"}
        ).get_json()
        self.assertFalse(j["ok"])
        self.assertEqual(j["code"], "not_cafe")

    def test_parse_cafe_general_link_without_cookie(self):
        """쿠키 없이 공개 API가 막혔을 때만 로그인 안내로 넘긴다."""
        fake = _FakeResp(status_code=401, url="https://m.cafe.naver.com/real9990/46180")
        with mock.patch.dict(os.environ, {}, clear=False), mock.patch.object(
            sim, "_get", return_value=fake
        ), mock.patch.object(sim, "_resolve_cafe_id", return_value="26526004"):
            os.environ.pop("NAVER_NID_AUT", None)
            os.environ.pop("NAVER_NID_SES", None)
            os.environ.pop("NAVER_COOKIE", None)
            j = self.client.post(
                "/api/parse-cafe", json={"url": "https://cafe.naver.com/real9990/46180"}
            ).get_json()
        self.assertFalse(j["ok"])
        self.assertEqual(j["code"], "cafe_auth_required")
        self.assertIn("NAVER_NID_AUT", j["error"])
        self.assertIn("naver.me", j["error"])

    def test_parse_cafe_general_link_public_without_cookie(self):
        """일반 카페 주소도 쿠키 없이 공개 API로 먼저 읽는다(투미 카페 real9990)."""
        first = _FakeResp(status_code=200, url="https://m.cafe.naver.com/real9990/46172")
        api = _FakeResp(status_code=200, url="https://apis.naver.com/", json_data=PUBLIC_API_JSON)

        def fake_get(_s, url, referer=None, timeout=None):
            return api if "cafe-articleapi" in url else first

        with mock.patch.dict(os.environ, {}, clear=False), mock.patch.object(
            sim, "_get", side_effect=fake_get
        ), mock.patch.object(sim, "_resolve_cafe_id", return_value="26526004"):
            os.environ.pop("NAVER_NID_AUT", None)
            os.environ.pop("NAVER_NID_SES", None)
            os.environ.pop("NAVER_COOKIE", None)
            j = self.client.post(
                "/api/parse-cafe", json={"url": "https://cafe.naver.com/real9990/46172"}
            ).get_json()
        self.assertTrue(j["ok"], j.get("error"))
        self.assertEqual(j["source"], "cafe")
        self.assertEqual(j["cafe"]["via"], "public_api")
        self.assertIn("사당15구역", j["cafe"]["title"])
        self.assertEqual(j["state"]["price"], "7.5")

    def test_parse_cafe_falls_back_to_cookie_when_blocked(self):
        calls = []

        def fake_fetch(ids, use_auth=True):
            calls.append(use_auth)
            if use_auth:
                art = dict(FAKE_ARTICLE)
                art["via"] = "login_cookie"
                return art
            raise sim.CafeError(sim.AUTH_EXPIRED_MSG, "login_required")

        first = _FakeResp(status_code=200, url="https://m.cafe.naver.com/real9990/46180")
        with mock.patch.dict(
            os.environ, {"NAVER_NID_AUT": "a", "NAVER_NID_SES": "b"}, clear=False
        ), mock.patch.object(sim, "_get", return_value=first), mock.patch.object(
            sim, "_fetch_with_login", side_effect=fake_fetch
        ):
            j = self.client.post(
                "/api/parse-cafe", json={"url": "https://cafe.naver.com/real9990/46180"}
            ).get_json()
        self.assertTrue(j["ok"], j.get("error"))
        self.assertEqual(calls, [False, True])
        self.assertEqual(j["cafe"]["via"], "login_cookie")

    def test_parse_cafe_mocked_share_token(self):
        with mock.patch.object(sim, "fetch_article", return_value=dict(FAKE_ARTICLE)):
            j = self.client.post(
                "/api/parse-cafe", json={"url": "https://naver.me/5kPbjchk"}
            ).get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["source"], "cafe")
        self.assertEqual(j["cafe"]["article_id"], "46180")
        self.assertEqual(j["state"]["price"], "42")
        self.assertEqual(j["state"]["appraisal"], "20")
        self.assertEqual(j["state"]["deposit"], "20")
        self.assertTrue(j["disclosures"]["found"])
        self.assertEqual(j["disclosures"]["map"]["property_type"], "단독주택")

    def test_parse_image_without_file(self):
        j = self.client.post("/api/parse-image", json={}).get_json()
        self.assertFalse(j["ok"])
        self.assertEqual(j["code"], "no_image")

    def test_parse_image_without_key(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("OPENAI_API_KEY", None)
            os.environ.pop("GEMINI_API_KEY", None)
            j = self.client.post(
                "/api/parse-image", json={"image": "data:image/png;base64,AAAA"}
            ).get_json()
        self.assertFalse(j["ok"])
        self.assertEqual(j["code"], "ocr_not_configured")

    def test_parse_image_mocked_ocr(self):
        with mock.patch.object(sim, "ocr_provider", return_value="openai"), mock.patch.object(
            sim, "run_ocr", return_value=(HANNAM_BODY, "gpt-4o-mini")
        ):
            j = self.client.post(
                "/api/parse-image", json={"image": "data:image/png;base64,AAAA"}
            ).get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["source"], "image")
        self.assertEqual(j["state"]["price"], "42")
        self.assertEqual(j["ocr"]["provider"], "openai")
        self.assertTrue(j["disclosures"]["found"])

    def test_parse_image_multipart(self):
        import io as _io

        data = {"image": (_io.BytesIO(b"\x89PNG\r\n\x1a\n fake"), "shot.png")}
        with mock.patch.object(sim, "ocr_provider", return_value="gemini"), mock.patch.object(
            sim, "run_ocr", return_value=(Macheon_TEXT, "gemini-2.5-flash")
        ) as run:
            j = self.client.post(
                "/api/parse-image", data=data, content_type="multipart/form-data"
            ).get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["state"]["price"], "7.5")
        self.assertEqual(j["ocr"]["provider"], "gemini")
        self.assertEqual(j["ocr"]["images"], 1)
        self.assertEqual(run.call_args[0][0], "gemini")
        self.assertEqual(run.call_args[0][1], "image/png")


IMG1_TEXT = "마천2구역 84㎡ 단독주택 매매\n매매 7.5억"
IMG2_TEXT = "초투 6.8억 / 감정 6억 / 비례율 101.26%"


def _fake_ocr_by_content(b64):
    """base64 내용으로 어떤 사진인지 구분해 가짜 OCR 결과를 준다(병렬 실행 순서 무관)."""
    if "AAAA" in b64:
        return IMG1_TEXT, "gpt-4o-mini"
    return IMG2_TEXT, "gpt-4o-mini"


class MultiImageTest(unittest.TestCase):
    def setUp(self):
        self.client = sim.app.test_client()

    def test_json_images_array_merged(self):
        calls = []

        def fake(provider, mime, b64):
            calls.append(mime)
            return _fake_ocr_by_content(b64)

        with mock.patch.object(sim, "ocr_provider", return_value="openai"), mock.patch.object(
            sim, "run_ocr", side_effect=fake
        ):
            j = self.client.post(
                "/api/parse-image",
                json={"images": ["data:image/png;base64,AAAA", "data:image/png;base64,BBBB"]},
            ).get_json()
        self.assertTrue(j["ok"], j.get("error"))
        self.assertEqual(len(calls), 2)
        self.assertEqual(j["ocr"]["images"], 2)
        self.assertEqual(j["ocr"]["failed"], 0)
        self.assertEqual(j["state"]["price"], "7.5")
        self.assertEqual(j["state"]["appraisal"], "6")
        self.assertEqual(j["state"]["deposit"], "0.7")
        self.assertEqual(j["state"]["ratio"], "101.26")
        self.assertIn("마천2구역", j["state"]["name"])
        self.assertIn("초투 6.8억", j["ocr_text"])

    def test_json_images_accepts_objects_and_single_mime(self):
        with mock.patch.object(sim, "ocr_provider", return_value="openai"), mock.patch.object(
            sim, "run_ocr", side_effect=lambda p, m, b: _fake_ocr_by_content(b) if "AAAA" in b else (IMG2_TEXT, "gpt-4o-mini")
        ):
            j = self.client.post(
                "/api/parse-image",
                json={"images": [{"image": "data:image/jpeg;base64,AAAA"}, {"data": "BBBB", "mime": "image/jpeg"}]},
            ).get_json()
        self.assertTrue(j["ok"], j.get("error"))
        self.assertEqual(j["ocr"]["images"], 2)
        self.assertEqual(j["state"]["price"], "7.5")

    def test_multipart_multiple_files(self):
        import io as _io

        data = {
            "images": [
                (_io.BytesIO(b"\x89PNG\r\n\x1a\n one"), "page1.png"),
                (_io.BytesIO(b"\x89PNG\r\n\x1a\n two"), "page2.png"),
                (_io.BytesIO(b"\x89PNG\r\n\x1a\n three"), "page3.png"),
            ]
        }
        seen = []

        def fake(provider, mime, b64):
            seen.append(mime)
            return (IMG1_TEXT, "gemini-2.5-flash") if len(seen) == 1 else (IMG2_TEXT, "gemini-2.5-flash")

        with mock.patch.object(sim, "ocr_provider", return_value="gemini"), mock.patch.object(
            sim, "run_ocr", side_effect=fake
        ):
            j = self.client.post(
                "/api/parse-image", data=data, content_type="multipart/form-data"
            ).get_json()
        self.assertTrue(j["ok"], j.get("error"))
        self.assertEqual(len(seen), 3)
        self.assertEqual(j["ocr"]["images"], 3)
        self.assertEqual(j["ocr"]["provider"], "gemini")
        self.assertEqual(j["state"]["price"], "7.5")

    def test_too_many_images_rejected(self):
        values = ["data:image/png;base64,AAAA"] * (sim.MAX_IMAGES + 1)
        j = self.client.post("/api/parse-image", json={"images": values}).get_json()
        self.assertFalse(j["ok"])
        self.assertEqual(j["code"], "too_many_images")

    def test_partial_failure_keeps_successful_pages(self):
        def fake(provider, mime, b64):
            if "AAAA" in b64:
                raise sim.OcrError("사진 인식이 오래 걸려 중단했어요.", "ocr_timeout")
            return IMG2_TEXT, "gpt-4o-mini"

        with mock.patch.object(sim, "ocr_provider", return_value="openai"), mock.patch.object(
            sim, "run_ocr", side_effect=fake
        ):
            j = self.client.post(
                "/api/parse-image",
                json={"images": ["data:image/png;base64,AAAA", "data:image/png;base64,BBBB"]},
            ).get_json()
        self.assertTrue(j["ok"], j.get("error"))
        self.assertEqual(j["ocr"]["failed"], 1)
        self.assertTrue(any("2장 중 1장" in w for w in j["warnings"]))

    def test_all_failed_returns_error(self):
        def fake(provider, mime, b64):
            raise sim.OcrError("이미지 인식 서버에 연결하지 못했어요.", "ocr_network")

        with mock.patch.object(sim, "ocr_provider", return_value="openai"), mock.patch.object(
            sim, "run_ocr", side_effect=fake
        ):
            j = self.client.post(
                "/api/parse-image",
                json={"images": ["data:image/png;base64,AAAA", "data:image/png;base64,BBBB"]},
            ).get_json()
        self.assertFalse(j["ok"])
        self.assertEqual(j["code"], "ocr_network")

    def test_images_array_empty_is_no_image(self):
        j = self.client.post("/api/parse-image", json={"images": []}).get_json()
        self.assertFalse(j["ok"])
        self.assertEqual(j["code"], "no_image")

    def test_non_image_value_rejected(self):
        j = self.client.post(
            "/api/parse-image", json={"images": ["data:text/plain;base64,AAAA"]}
        ).get_json()
        self.assertFalse(j["ok"])
        self.assertEqual(j["code"], "bad_image_type")


class LiveNetworkTest(unittest.TestCase):
    """실제 네이버 공유 링크(로그인 불필요)로 확인. LIVE_TEST=1 일 때만."""

    @unittest.skipUnless(os.environ.get("LIVE_TEST") == "1", "LIVE_TEST=1 일 때만 실행")
    def test_share_link(self):
        client = sim.app.test_client()
        j = client.post(
            "/api/parse-cafe", json={"url": "https://naver.me/5kPbjchk"}
        ).get_json()
        self.assertTrue(j["ok"], j.get("error"))
        self.assertEqual(j["source"], "cafe")
        self.assertTrue(j["cafe"]["title"])
        self.assertTrue(j["disclosures"]["found"])
        self.assertNotEqual(j["state"]["price"], "")


if __name__ == "__main__":
    unittest.main(verbosity=2)

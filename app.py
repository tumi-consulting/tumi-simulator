# -*- coding: utf-8 -*-
"""TUMI 재개발 매수 시뮬레이터 — 독립 웹사이트 백엔드.

피클(Pickle) 없이 어디서나 실행되는 Flask 앱이다.
- `GET  /`                 : static/index.html 서빙
- `GET  /api/health`       : 서버 상태(카페 로그인 쿠키·OCR 설정 여부)
- `POST /api/parse-cafe`   : 네이버 카페 매물 글 → 제목·본문·필수고지정보 파싱
- `POST /api/parse-text`   : 물건 정보·카톡 매물 문구 파싱
- `POST /api/parse-image`  : 물건 정보 사진(여러 장) OCR(키 설정 시) → 같은 파서로 전달

카페 글 읽기 두 경로
1) 공유 링크(`naver.me/…` 또는 `art=` 토큰이 붙은 주소) → 로그인 없이 조회
2) 일반 주소(`cafe.naver.com/real9990/46180`) → 서버 환경변수에 저장한
   네이버 로그인 쿠키(NAVER_NID_AUT·NAVER_NID_SES 또는 NAVER_COOKIE)로 조회

금액은 모두 '억' 단위 문자열로 돌려준다(화면 입력칸이 그 표기를 그대로 읽는다).
"""

import base64
import datetime as dt
import hmac
import html as html_mod
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, quote, unquote, urlparse

import requests
from flask import Flask, jsonify, request

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")

APP_VERSION = "1.14.1"
UA_MOBILE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
UA_PC = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TIMEOUT = (3.5, 6.0)
OCR_TIMEOUT = (5.0, 45.0)
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGES = 8
OCR_WORKERS = 4

app = Flask(__name__, static_folder=STATIC_DIR, static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = 28 * 1024 * 1024
try:  # Flask 3
    app.json.ensure_ascii = False
except Exception:  # pragma: no cover - 구버전 Flask
    app.config["JSON_AS_ASCII"] = False


# --------------------------------------------------------------------------
# 설정 확인
# --------------------------------------------------------------------------

def cafe_auth_configured():
    """NAVER_NID_AUT·NAVER_NID_SES 두 쿠키가 모두 있는지 (health 표기 기준)."""
    return bool(os.environ.get("NAVER_NID_AUT") and os.environ.get("NAVER_NID_SES"))


def auth_cookies():
    """환경변수에서 네이버 로그인 쿠키를 모은다."""
    jar = {}
    nid_aut = (os.environ.get("NAVER_NID_AUT") or "").strip()
    nid_ses = (os.environ.get("NAVER_NID_SES") or "").strip()
    if nid_aut and nid_ses:
        jar["NID_AUT"] = nid_aut
        jar["NID_SES"] = nid_ses
    raw = (os.environ.get("NAVER_COOKIE") or "").strip()
    if raw:
        for part in raw.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                k = k.strip()
                if k:
                    jar[k] = v.strip()
    return jar


def auth_available():
    return bool(auth_cookies())


def ocr_provider():
    if os.environ.get("OPENAI_API_KEY"):
        return "openai"
    if os.environ.get("GEMINI_API_KEY"):
        return "gemini"
    return None


# --------------------------------------------------------------------------
# 요청 제한 (공개 주소에 올렸을 때 남용 방지 — 직원 사용에는 영향 없는 수준)
# --------------------------------------------------------------------------

_RATE = {}
_RATE_LIMIT = int(os.environ.get("RATE_LIMIT_PER_MIN", "90") or 0)


def rate_limited():
    if _RATE_LIMIT <= 0:
        return False
    fwd = (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
    ip = fwd or request.remote_addr or "-"
    now = time.time()
    bucket = _RATE.setdefault(ip, [])
    cutoff = now - 60.0
    if len(bucket) > 200:
        del bucket[: len(bucket) - 200]
    bucket[:] = [t for t in bucket if t > cutoff]
    if len(bucket) >= _RATE_LIMIT:
        return True
    bucket.append(now)
    if len(_RATE) > 5000:  # 메모리 보호
        _RATE.clear()
    return False


# --------------------------------------------------------------------------
# 카페 글 가져오기
# --------------------------------------------------------------------------

class CafeError(Exception):
    """화면에 그대로 보여줄 한국어 사유를 담는다."""

    def __init__(self, message, code="fetch_failed", status=200):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


AUTH_MISSING_MSG = (
    "이 카페 글은 네이버 로그인이 필요해요. 서버에 NAVER_NID_AUT·NAVER_NID_SES"
    "(또는 NAVER_COOKIE)가 아직 설정되지 않았습니다.\n"
    "카페 앱에서 글을 열고 '공유 → 링크 복사'로 만든 주소(naver.me/…)를 넣으면 "
    "로그인 없이 바로 읽을 수 있어요."
)
AUTH_EXPIRED_MSG = (
    "네이버 로그인 쿠키가 만료됐거나 이 카페에 가입되지 않은 계정이에요. "
    "서버 환경변수 NAVER_NID_AUT·NAVER_NID_SES를 새 값으로 바꿔 주세요.\n"
    "(공유 링크 naver.me/…는 로그인 없이 그대로 동작합니다.)"
)
SHARE_TOKEN_MSG = (
    "공유 링크의 토큰이 만료됐어요. 카페 앱에서 글을 다시 열고 "
    "'공유 → 링크 복사'로 새 주소를 만들어 넣어 주세요."
)


def _allowed_host(host):
    h = (host or "").lower().strip(".")
    return (
        h == "naver.me"
        or h.endswith(".naver.me")
        or h == "cafe.naver.com"
        or h.endswith(".cafe.naver.com")
    )


def _normalize_url(url):
    url = (url or "").strip()
    if not url:
        raise CafeError("카페 링크를 먼저 넣어 주세요.", "no_url")
    if not re.match(r"^https?://", url, re.I):
        url = "https://" + url.lstrip("/")
    host = urlparse(url).hostname
    if not _allowed_host(host):
        raise CafeError(
            "네이버 카페 주소가 아니에요. 카페 글의 공유 링크(naver.me/…)나 "
            "글 주소(cafe.naver.com/…)를 넣어 주세요.",
            "not_cafe",
        )
    return url


def _session(ua=None):
    s = requests.Session()
    s.headers.update(
        {
            "User-Agent": ua or UA_MOBILE,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.5",
        }
    )
    return s


def _apply_auth(s):
    for k, v in auth_cookies().items():
        try:
            s.cookies.set(k, v, domain=".naver.com")
        except Exception:  # pragma: no cover - 쿠키 이름이 비정상인 경우
            pass
    return s


def _get(s, url, referer=None, timeout=TIMEOUT):
    headers = {"Referer": referer} if referer else None
    try:
        return s.get(url, headers=headers, timeout=timeout, allow_redirects=True)
    except requests.exceptions.Timeout:
        raise CafeError("네이버 응답이 느려요. 잠시 뒤 다시 눌러 주세요.", "timeout")
    except requests.exceptions.RequestException:
        raise CafeError(
            "네이버에 연결하지 못했어요. 서버 인터넷 상태를 확인해 주세요.", "network"
        )


def _identify(url):
    """주소에서 카페 slug/cafeId, 글 번호, art 토큰을 뽑는다."""
    p = urlparse(url)
    q = parse_qs(p.query or "")
    path = unquote(p.path or "")

    def first(*keys):
        for k in keys:
            if q.get(k):
                return q[k][0]
        return None

    art = first("art")
    cafe_id = first("clubid", "cafeId", "cafeid", "clubId")
    aid = first("articleid", "articleId", "articleid")
    slug = None

    m = re.search(r"/cafes/([^/]+)/articles/(\d+)", path)
    if m:
        seg = m.group(1)
        if seg.isdigit():
            cafe_id = cafe_id or seg
        else:
            slug = seg
        aid = aid or m.group(2)
    else:
        segs = [x for x in path.split("/") if x]
        if len(segs) >= 2 and segs[-1].isdigit():
            cand = segs[-2]
            if cand.lower() not in (
                "articles",
                "cafes",
                "web",
                "ca-fe",
                "articleread.nhn",
            ):
                if not slug and not cand.isdigit():
                    slug = cand
                elif cand.isdigit():
                    cafe_id = cafe_id or cand
                aid = aid or segs[-1]
        if not slug:
            for i, seg in enumerate(segs):
                low = seg.lower()
                if low == "cafes" and i + 1 < len(segs):
                    nxt = segs[i + 1]
                    if nxt.isdigit():
                        cafe_id = cafe_id or nxt
                    else:
                        slug = nxt
                if low == "articles" and i + 1 < len(segs) and segs[i + 1].isdigit():
                    aid = aid or segs[i + 1]

    return {
        "slug": slug,
        "cafe_id": str(cafe_id) if cafe_id else None,
        "article_id": str(aid) if aid else None,
        "art": art,
        "final_url": url,
    }


_CAFE_ID_CACHE = {}


def _resolve_cafe_id(slug):
    """카페 URL 아이디(real9990) → 숫자 카페 ID."""
    if not slug:
        return None
    hit = _CAFE_ID_CACHE.get(slug)
    if hit and time.time() - hit[1] < 3600:
        return hit[0]
    try:
        s = _session()
        r = _get(
            s,
            "https://apis.naver.com/cafe-web/cafe2/CafeGateInfo.json?cluburl=%s"
            % quote(slug, safe=""),
        )
        if r.status_code == 200:
            data = r.json()
            info = (
                ((data or {}).get("message") or {}).get("result") or {}
            ).get("cafeInfoView") or {}
            cid = info.get("cafeId")
            if cid:
                _CAFE_ID_CACHE[slug] = (str(cid), time.time())
                return str(cid)
    except (CafeError, ValueError, AttributeError):
        pass
    return None


def _write_date(v):
    if not v:
        return ""
    s = str(v).strip()
    m = re.match(r"(\d{4})[-.](\d{2})[-.](\d{2})", s)
    if m:
        return "{}.{}.{}".format(m.group(1), m.group(2), m.group(3))
    if re.fullmatch(r"\d{10,13}", s):
        ts = int(s)
        if ts > 10**12:
            ts = ts / 1000.0
        try:
            d = dt.datetime.fromtimestamp(ts, dt.timezone(dt.timedelta(hours=9)))
            return d.strftime("%Y.%m.%d")
        except (OverflowError, OSError, ValueError):
            return ""
    return s[:10]


def _article_from_json(data):
    """여러 카페 API 응답 모양에서 글 한 건을 꺼낸다."""
    if not isinstance(data, dict):
        return None
    result = data.get("result") if isinstance(data.get("result"), dict) else data
    article = result.get("article") if isinstance(result.get("article"), dict) else None
    if article is None and isinstance(data.get("article"), dict):
        article = data["article"]
    if not article:
        return None

    subject = (article.get("subject") or article.get("title") or "").strip()
    content_html = article.get("contentHtml") or article.get("contentHtmlForPrint") or ""
    content_text = article.get("content") or ""

    if article.get("isReadable") is False and not content_html and not content_text:
        raise CafeError(AUTH_EXPIRED_MSG, "login_required")

    if not subject and not content_html and not content_text:
        return None

    writer = article.get("writer") or {}
    menu = article.get("menu") or {}
    if not isinstance(writer, dict):
        writer = {}
    if not isinstance(menu, dict):
        menu = {}

    return {
        "title": subject,
        "content_html": content_html,
        "content_text": content_text,
        "write_date": _write_date(article.get("writeDate")),
        "menu": menu.get("name") or "",
        "writer": writer.get("nick") or writer.get("name") or writer.get("memberNickname") or "",
    }


def _json_embedded_value(text, key):
    m = re.search(r'"%s"\s*:\s*("(?:[^"\\]|\\.)*")' % re.escape(key), text)
    if not m:
        return ""
    try:
        return json.loads(m.group(1))
    except ValueError:
        return ""


def _article_from_html(text, url):
    """로그인 상태로 받은 HTML(모바일·PC)에서 글을 꺼낸다. 마지막 수단."""
    if not text or len(text) < 500:
        return None
    title = _json_embedded_value(text, "subject")
    if not title:
        m = re.search(
            r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']*)["\']',
            text,
            re.I,
        )
        if not m:
            m = re.search(
                r'<meta[^>]+content=["\']([^"\']*)["\'][^>]+property=["\']og:title["\']',
                text,
                re.I,
            )
        if m:
            title = html_mod.unescape(m.group(1))
    if not title:
        m = re.search(r"<title[^>]*>([^<]*)</title>", text, re.I)
        if m:
            title = html_mod.unescape(m.group(1)).strip()
            if title in ("네이버 카페", "NAVER CAFE"):
                title = ""

    content_html = _json_embedded_value(text, "contentHtml")
    if not content_html:
        marker = re.search(r'id=["\']articleContent["\']', text, re.I)
        if marker:
            seg = text[marker.end(): marker.end() + 300000]
            end = re.search(
                r'(?i)<(?:div|section)[^>]+id=["\']'
                r'(?:articleBottom|articleReply|comment|app|footer)["\']',
                seg,
            )
            content_html = seg[: end.start()] if end else seg
    if not content_html:
        return None

    writer = _json_embedded_value(text, "nickname") or ""
    write_date = _write_date(_json_embedded_value(text, "writeDate"))
    return {
        "title": title,
        "content_html": content_html,
        "content_text": "",
        "write_date": write_date,
        "menu": "",
        "writer": writer,
    }


def _article_api_urls(ids):
    """로그인 상태 조회 후보 주소(위에서부터 시도)."""
    aid = ids["article_id"]
    slug = ids["slug"]
    cid = ids["cafe_id"]
    out = []
    if slug:
        out.append(
            "https://article.cafe.naver.com/gw/v4/cafes/%s/articles/%s"
            "?useCafeId=false" % (quote(str(slug), safe=""), aid)
        )
    if cid:
        out.append(
            "https://article.cafe.naver.com/gw/v4/cafes/%s/articles/%s"
            "?useCafeId=true" % (cid, aid)
        )
        out.append(
            "https://apis.naver.com/cafe-web/cafe-articleapi/v2.1/cafes/%s/articles/%s"
            "?useCafeId=true&requestFrom=A" % (cid, aid)
        )
        out.append(
            "https://apis.naver.com/cafe-web/cafe-articleapi/v2/cafes/%s/articles/%s"
            "?useCafeId=true&requestFrom=A" % (cid, aid)
        )
    return out


def _article_html_urls(ids):
    aid = ids["article_id"]
    cid = ids["cafe_id"]
    out = []
    if cid:
        out.append(
            "https://cafe.naver.com/ArticleRead.nhn?clubid=%s&articleid=%s" % (cid, aid)
        )
        out.append(
            "https://m.cafe.naver.com/ca-fe/web/cafes/%s/articles/%s" % (cid, aid)
        )
    if ids["slug"]:
        out.append(
            "https://m.cafe.naver.com/%s/%s" % (quote(str(ids["slug"]), safe=""), aid)
        )
    return out


def _fetch_by_share_token(ids):
    """공유 토큰(art=)으로 로그인 없이 조회."""
    slug = ids["slug"]
    cid = ids["cafe_id"]
    art = quote(ids["art"], safe="")
    if slug:
        api = (
            "https://article.cafe.naver.com/gw/v4/cafes/%s/articles/%s"
            "?art=%s&useCafeId=false" % (quote(str(slug), safe=""), ids["article_id"], art)
        )
    elif cid:
        api = (
            "https://article.cafe.naver.com/gw/v4/cafes/%s/articles/%s"
            "?art=%s&useCafeId=true" % (cid, ids["article_id"], art)
        )
    else:
        raise CafeError(
            "글 번호를 찾지 못했어요. 카페 글 화면에서 '공유'로 만든 링크를 넣어 주세요.",
            "no_article_id",
        )

    s = _session()
    r = _get(s, api, referer=ids["final_url"])
    if r.status_code == 401:
        raise CafeError(SHARE_TOKEN_MSG, "login_required")
    if r.status_code == 404:
        raise CafeError("글을 찾을 수 없어요. 삭제되었거나 주소가 잘못됐어요.", "not_found")
    if r.status_code >= 400:
        raise CafeError(
            "네이버가 본문을 내주지 않았어요. 카페 앱에서 공유 링크를 새로 만들어 주세요.",
            "blocked",
        )
    try:
        data = r.json()
    except ValueError:
        raise CafeError("네이버 응답을 읽지 못했어요. 잠시 뒤 다시 눌러 주세요.", "bad_json")

    result = (data or {}).get("result") or {}
    err = str(result.get("errorCode") or "")
    if err in ("0004", "401"):
        raise CafeError(SHARE_TOKEN_MSG, "login_required")

    art_parsed = _article_from_json(data)
    if not art_parsed:
        raise CafeError("글 본문을 받지 못했어요. 공유 링크인지 확인해 주세요.", "empty")
    art_parsed.update(
        {
            "cafe_id": str(result.get("cafeId") or ids["cafe_id"] or ""),
            "article_id": str(result.get("articleId") or ids["article_id"]),
            "cafe_slug": ids["slug"] or "",
            "url": ids["final_url"],
            "via": "share_token",
        }
    )
    return art_parsed


def _fetch_with_login(ids, use_auth=True):
    """카페 글 조회. 여러 주소를 차례로 시도한다.

    use_auth=False 면 로그인 쿠키 없이 공개 API 만 시도한다
    (공개 카페 글은 쿠키 없이도 열린다).
    """
    sess = _apply_auth(_session(UA_MOBILE)) if use_auth else _session(UA_MOBILE)
    via_api = "login_cookie" if use_auth else "public_api"
    via_html = "login_cookie_html" if use_auth else "public_html"
    seen_login = False
    seen_notfound = False

    for api in _article_api_urls(ids):
        r = _get(sess, api, referer=ids["final_url"])
        if r.status_code == 401:
            seen_login = True
            continue
        if r.status_code == 404:
            seen_notfound = True
            continue
        if r.status_code >= 400:
            continue
        try:
            data = r.json()
        except ValueError:
            continue
        result = (data or {}).get("result") or {}
        err = str(result.get("errorCode") or "")
        if err in ("0004", "401"):
            seen_login = True
            continue
        try:
            art = _article_from_json(data)
        except CafeError:
            seen_login = True
            continue
        if art:
            art.update(
                {
                    "cafe_id": str(result.get("cafeId") or ids["cafe_id"] or ""),
                    "article_id": str(result.get("articleId") or ids["article_id"]),
                    "cafe_slug": ids["slug"] or "",
                    "url": ids["final_url"],
                    "via": via_api,
                }
            )
            return art

    pc = _apply_auth(_session(UA_PC)) if use_auth else _session(UA_PC)
    for url in _article_html_urls(ids):
        r = _get(pc, url, referer=ids["final_url"])
        if r.status_code in (401, 403):
            seen_login = True
            continue
        if r.status_code == 404:
            seen_notfound = True
            continue
        if r.status_code >= 400:
            continue
        art = _article_from_html(r.text, (r.url or url))
        if art:
            art.update(
                {
                    "cafe_id": str(ids["cafe_id"] or ""),
                    "article_id": str(ids["article_id"]),
                    "cafe_slug": ids["slug"] or "",
                    "url": ids["final_url"],
                    "via": via_html,
                }
            )
            return art

    if seen_login:
        raise CafeError(AUTH_EXPIRED_MSG, "login_required")
    if seen_notfound:
        raise CafeError("글을 찾을 수 없어요. 삭제되었거나 주소가 잘못됐어요.", "not_found")
    raise CafeError(
        "네이버가 본문을 내주지 않았어요. 공유 링크(naver.me/…)로 다시 시도해 주세요.",
        "blocked",
    )


def fetch_article(url):
    """주소 한 건 → 글 제목·본문·메타."""
    url = _normalize_url(url)
    s = _session()
    first = _get(s, url, referer=url)
    if first.status_code == 404:
        raise CafeError("글을 찾을 수 없어요. 삭제되었거나 주소가 잘못됐어요.", "not_found")
    final_url = first.url or url
    if not _allowed_host(urlparse(final_url).hostname):
        raise CafeError("네이버 카페 주소가 아니에요.", "not_cafe")

    ids = _identify(final_url)
    if not ids["article_id"]:
        raise CafeError(
            "글 번호를 찾지 못했어요. 카페 글 화면에서 '공유'로 만든 링크를 넣어 주세요.",
            "no_article_id",
        )

    if ids["art"]:
        return _fetch_by_share_token(ids)

    # 일반 카페 주소도 로그인 쿠키 없이 먼저 열어 본다(공개 카페는 그대로 열린다).
    # 실제로 막힌 경우에만 로그인 쿠키로 다시 시도하고, 그것도 없으면 안내로 넘긴다.
    if not ids["cafe_id"] and ids["slug"]:
        ids["cafe_id"] = _resolve_cafe_id(ids["slug"])
    try:
        return _fetch_with_login(ids, use_auth=False)
    except CafeError as e:
        if e.code not in ("login_required", "blocked"):
            raise
        if auth_available():
            return _fetch_with_login(ids, use_auth=True)
        if e.code == "login_required":
            raise CafeError(AUTH_MISSING_MSG, "cafe_auth_required")
        raise


# --------------------------------------------------------------------------
# 본문 → 평문
# --------------------------------------------------------------------------

def html_to_text(src):
    if not src:
        return ""
    t = re.sub(r"(?i)<\s*br\s*/?\s*>", "\n", src)
    t = re.sub(r"(?i)</\s*(p|div|tr|li|h[1-6])\s*>", "\n", t)
    t = re.sub(r"(?i)</\s*(td|th)\s*>", " / ", t)
    t = re.sub(r"(?is)<\s*(script|style)[^>]*>.*?<\s*/\s*\1\s*>", " ", t)
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    t = re.sub(r"\[\[\[CONTENT-ELEMENT-\d+\]\]\]", " ", t)
    t = html_mod.unescape(t)
    t = t.replace("\u00a0", " ").replace("\u200b", "")
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\s*/\s*(/\s*)+", " / ", t)
    t = re.sub(r"\n\s*\n\s*\n+", "\n\n", t)
    return t.strip()


def article_text(art):
    body = html_to_text(art.get("content_html") or "")
    if not body.strip() and art.get("content_text"):
        body = html_to_text(art["content_text"])
    return "\n".join(x for x in [art.get("title") or "", body] if x)


# --------------------------------------------------------------------------
# 필수고지정보 (중개대상물 표시)
# --------------------------------------------------------------------------

_DISCLOSURE_TITLES = (
    "필수고지정보",
    "필수 고지 정보",
    "중개대상물표시",
    "중개대상물 표시",
    "매물고지정보",
)

# 표기 흔들림 → 화면에 보여줄 표준 라벨
_DISCLOSURE_ALIASES = {
    "소재지": "소재지",
    "주소": "소재지",
    "물건종류": "물건종류",
    "건물종류": "물건종류",
    "물건용도": "물건종류",
    "용도": "물건종류",
    "거래형태": "거래형태",
    "거래종류": "거래형태",
    "가격": "가격",
    "매매가": "매매가",
    "매매금액": "매매가",
    "매도가": "매매가",
    "보증금": "보증금",
    "월세": "월세",
    "초기투자금": "초기투자금",
    "초투": "초기투자금",
    "감정가": "감정가",
    "감정평가액": "감정가",
    "면적": "면적",
    "대지지분": "대지지분",
    "대지면적": "대지지분",
    "전용면적": "전용면적",
    "공급면적": "공급면적",
    "건축면적": "건축면적",
    "총층수": "총 층수",
    "층수": "총 층수",
    "해당층": "해당 층",
    "입주가능일": "입주가능일",
    "입주일": "입주가능일",
    "사용승인일": "사용승인일",
    "준공년월": "사용승인일",
    "건축년도": "사용승인일",
    "방욕실": "방/욕실",
    "방·욕실": "방/욕실",
    "방": "방/욕실",
    "욕실": "방/욕실",
    "주차수": "주차",
    "주차": "주차",
    "관리비": "관리비",
    "방향": "방향",
    "향": "방향",
    "매물번호": "매물번호",
    "확인일자": "확인일자",
    "확인일": "확인일자",
    "중개사무소": "중개사무소",
    "중개업소": "중개사무소",
    "등록번호": "등록번호",
    "대표": "대표",
    "대표자": "대표",
    "연락처": "연락처",
    "전화번호": "연락처",
    "계약금": "계약금",
    "중도금": "중도금",
    "잔금": "잔금",
    "융자금": "융자금",
    "대출금": "융자금",
    "대출": "융자금",
    "융자": "융자금",
    "임대차": "임대차",
    "광고대행여부": "광고대행 여부",
    "비고": "비고",
}

# 표준 라벨 → 응답의 map 키
_DISCLOSURE_KEYS = {
    "소재지": "address",
    "물건종류": "property_type",
    "거래형태": "trade_type",
    "가격": "price",
    "매매가": "price",
    "보증금": "deposit",
    "월세": "monthly_rent",
    "초기투자금": "chodu",
    "감정가": "appraisal",
    "면적": "area",
    "대지지분": "land_area",
    "전용면적": "exclusive_area",
    "공급면적": "supply_area",
    "건축면적": "building_area",
    "총 층수": "floors",
    "해당 층": "floor",
    "입주가능일": "move_in",
    "사용승인일": "approval_date",
    "방/욕실": "rooms_baths",
    "주차": "parking",
    "관리비": "maintenance",
    "방향": "direction",
    "매물번호": "listing_no",
    "확인일자": "confirm_date",
    "중개사무소": "agency",
    "등록번호": "reg_no",
    "대표": "ceo",
    "연락처": "phone",
    "계약금": "contract",
    "중도금": "middle",
    "잔금": "balance",
    "융자금": "loan",
    "임대차": "lease",
    "광고대행 여부": "ad_agency",
    "비고": "note",
}

_COMPACT_LABELS = {re.sub(r"\s+", "", k): v for k, v in _DISCLOSURE_ALIASES.items()}


def _clean_token(tok):
    t = (tok or "").strip()
    if t in ("-", "–", "—", "없음", "미정"):
        return t
    return t.strip("-–—•·:：|, ")


# '가격'·'면적' 묶음 안에서만 하위 항목으로 남는 라벨
_GROUP_SUBS = {
    "매매가",
    "보증금",
    "월세",
    "초기투자금",
    "감정가",
    "대지지분",
    "전용면적",
    "공급면적",
    "건축면적",
    "총 층수",
}


def parse_disclosures(text):
    """본문의 '필수고지정보 / 중개대상물 표시' 블록을 읽는다.

    실제 카페 매물 글은 아래처럼 '/'로 라벨과 값을 나열한다.
        ■ 필수고지정보
        서울 용산구 동빙고동 **  /
        물건종류 / 단독주택 / 거래형태 / 매매 /
        가격 / 매매가:420,000만원 / 초기투자금:220,000만원 /
        면적 / 대지지분:75㎡ / 전용면적:80㎡ /
    """
    out = {"found": False, "title": "", "address": "", "items": [], "map": {}, "raw": ""}
    src = text or ""
    lines = src.splitlines()
    start = None
    for i, line in enumerate(lines):
        compact = re.sub(r"[\s\[\]■□◆◇▶●]+", "", line)
        if any(re.sub(r"\s+", "", t) in compact for t in _DISCLOSURE_TITLES):
            start = i
            break
    if start is None:
        return out

    block = []
    for line in lines[start: start + 40]:
        if "CONTENT-ELEMENT" in line:
            break
        if not line.strip():
            if block:
                break
            continue
        block.append(line.strip())
    if not block:
        return out

    raw = "\n".join(block)
    body = raw
    # 제목 토큰 제거
    body = re.sub(
        r"^.*?(?:필수\s*고지\s*정보|중개대상물\s*표시|매물\s*고지\s*정보)",
        "",
        body,
        count=1,
    )
    body = re.sub(r"^[\s\]\)\}】>：:,\-–—]+", "", body)
    body = body.replace("방/욕실", "방·욕실").replace("방 / 욕실", "방·욕실")
    body = re.sub(r"\r", "", body)
    body = re.sub(r"\n+", " / ", body)

    tokens = [t for t in (_clean_token(x) for x in re.split(r"\s+/\s*|\s*/\s+", body)) if t]
    if sum(1 for t in tokens if re.sub(r"\s+", "", t.split(":")[0]) in _COMPACT_LABELS) < 2:
        # '/' 앞뒤 공백이 없는 글은 전체 '/'로 다시 나눈다.
        tokens = [t for t in (_clean_token(x) for x in body.split("/")) if t]

    items = []
    address = ""
    group = ""
    pending = None  # 값이 기다리는 라벨
    for tok in tokens:
        if ":" in tok and not tok.endswith(":"):
            key, val = tok.split(":", 1)
            key = _clean_token(key)
            val = _clean_token(val)
            canon = _COMPACT_LABELS.get(re.sub(r"\s+", "", key))
            if canon and val:
                items.append({"label": canon, "value": val, "group": group})
                if canon == "소재지" and not address:
                    address = val
                pending = None
                continue
            if group and val:
                items.append({"label": key, "value": val, "group": group})
                pending = None
                continue

        compact = re.sub(r"\s+", "", tok)
        canon = _COMPACT_LABELS.get(compact)
        if canon:
            pending = canon
            if canon in ("가격", "면적"):
                group = canon
            elif canon in _GROUP_SUBS:
                if group not in ("가격", "면적"):
                    group = ""
            else:
                group = ""
            continue

        val = tok
        if pending:
            items.append({"label": pending, "value": val, "group": group if pending not in ("가격", "면적") else pending})
            if pending == "소재지" and not address:
                address = val
            pending = None
        elif not address:
            address = val
        else:
            items.append({"label": "", "value": val, "group": group})

    if not items and not address:
        return out

    mapped = {}
    for it in items:
        key = _DISCLOSURE_KEYS.get(it["label"])
        if key and it["value"] and key not in mapped:
            mapped[key] = it["value"]
    if address:
        mapped.setdefault("address", address)

    title_line = block[0]
    return {
        "found": True,
        "title": "필수고지정보" if "고지" in title_line else "중개대상물 표시",
        "address": address,
        "items": items,
        "map": mapped,
        "raw": raw[:1200],
    }


# --------------------------------------------------------------------------
# 금액 읽기
# --------------------------------------------------------------------------

_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)"
_PART = re.compile("(" + _NUM + r")\s*(조|억|만원|천만원|만|천만|원)")
_RANK = {"조": 4, "억": 3, "천만원": 2, "천만": 2, "만원": 1, "만": 1, "원": 0}


def _part_to_eok(numstr, unit):
    try:
        n = float(numstr.replace(",", ""))
    except ValueError:
        return None
    if unit == "조":
        return n * 10000.0
    if unit == "억":
        return n
    if unit in ("만원", "만"):
        return n / 10000.0
    if unit in ("천만원", "천만"):
        return n / 10.0
    if unit == "원":
        return n / 100000000.0
    return None


_BARE_BAD = re.compile(r"(?:세대|가구|평형|평|㎡|m²|년|월|일|층|%|억|만|조|원)")

# 표에 '※ 금액단위: 만원'처럼 공통 단위가 적힌 캡처에서는 '36,264'·'110,000'처럼
# 단위 없이 적힌 숫자도 만원 금액이다.
_MAN_UNIT_CONTEXT = re.compile(r"(?:금액\s*)?단위\s*[:：]?\s*만\s*원")
# 단위 없이 원으로만 적힌 금액: '1,000' 묶음 3개 이상 또는 9자리 이상 숫자
_WON_BARE = re.compile(r"(\d{1,3}(?:,\d{3}){2,}|\d{9,})")
_BARE_AMT = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{1,7}(?:\.\d+)?)(?![\d.,])")
_BARE_TAIL_BAD = re.compile(
    r"[ \t]*(?:%|㎡|m²|평|세대|가구|년|월|일|층|호|번|개|명|대|억|만|조|원)"
)


def has_man_unit_context(text):
    """'※ 금액단위: 만원' 같은 공통 단위 표기가 있는지."""
    return bool(text and _MAN_UNIT_CONTEXT.search(text))


def _won_amount(text, start, end, used=None):
    """'4,200,000,000'처럼 단위 없이 원 단위로만 적힌 금액을 읽는다.

    표 캡처에는 '※ 금액단위: 만원' 없이 4,200,000,000처럼 원 단위로 적힌 칸이 있다.
    1억 미만 숫자·날짜·전화번호와 헷갈리지 않게 '1,000' 세 자리 묶음이 3개 이상인
    숫자(8자리 이상)만 원 금액으로 본다(만원 단위 표라면 그런 자릿수가 나오지 않는다).
    """
    for m in _WON_BARE.finditer(text, start, end):
        if used and m.start() in used:
            continue
        if _BARE_TAIL_BAD.match(text, m.end()):
            continue
        try:
            n = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        if n < 100000000:
            continue
        return {"eok": round(n / 100000000.0, 4), "raw": m.group(1), "at": m.start()}
    return None


def _bare_amount(text, start, end, used=None):
    """단위 표기가 없는 숫자를 만원 금액으로 읽는다(공통 단위 표기가 있을 때만).

    뒤에 %·㎡·평·세대·년 같은 단위가 붙은 숫자는 금액이 아니므로 읽지 않는다.
    """
    for m in _BARE_AMT.finditer(text, start, end):
        if used and m.start() in used:
            continue
        if _BARE_TAIL_BAD.match(text, m.end()):
            continue
        try:
            n = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        return {"eok": round(n / 10000.0, 4), "raw": m.group(1), "at": m.start()}
    return None


def _bare_man(text, pos):
    """'6억3000'의 3000처럼 단위 없이 붙은 1~4자리 숫자를 만원으로 환산한다.

    뒤에 세대·평·년 같은 단위가 바로 오면 금액이 아니므로 읽지 않는다.
    """
    m = re.match(r"[ \t]?(\d{1,4}(?:,\d{3})*)", text[pos:])
    if not m:
        return None
    num = m.group(1)
    if "," in num and not re.fullmatch(r"\d{1,3}(?:,\d{3})+", num):
        return None
    if _BARE_BAD.match(text[pos + m.end():]):
        return None
    return float(num.replace(",", "")) / 10000.0, m.end()


def read_money(text, start, window=28, used=None, man=False):
    """start 뒤 첫 금액을 읽는다. '7억 5,000만'처럼 이어지는 표기도 합산한다.

    used 에 담긴 위치의 금액은 이미 다른 항목이 가져간 값이라 건너뛰고 그 뒤 금액을 읽는다
    (매물 표의 '매매가 / 초기투자금 / 6억3000 / 4억8900' 같은 열 배치 대응).
    man=True 면 단위 없는 숫자도 만원으로 읽는다('※ 금액단위: 만원' 표 대응).
    """
    end = start + window
    m = _PART.search(text, start, end)
    for _ in range(3):
        if not m or not used or m.start() not in used:
            break
        m = _PART.search(text, m.end(), m.end() + window)
    bare = None
    if man:
        bare = _bare_amount(text, start, end, used)
        if m and bare and bare["at"] >= m.start():
            bare = None  # 같은 자리라면 '만원'이 붙은 표기를 우선한다
        if bare:
            return bare
    if not m:
        return _won_amount(text, start, end, used)
    total = _part_to_eok(m.group(1), m.group(2))
    if total is None:
        return None
    raw = text[m.start():m.end()]
    rank = _RANK.get(m.group(2), 0)
    pos = m.end()
    # 매물 표의 '6억3000'·'4억8900'처럼 억 뒤에 단위 없이 붙은 숫자는 만원으로 읽는다.
    if m.group(2) == "억":
        bare = _bare_man(text, pos)
        if bare:
            total += bare[0]
            raw += " " + text[pos:pos + bare[1]].strip()
            pos += bare[1]
    for _ in range(2):
        gap = re.match(r"[\s,·/+]{0,6}", text[pos:])
        nxt = pos + (gap.end() if gap else 0)
        m2 = _PART.match(text, nxt)
        if not m2:
            break
        r2 = _RANK.get(m2.group(2), 0)
        if r2 >= rank:
            break
        v2 = _part_to_eok(m2.group(1), m2.group(2))
        if v2 is None:
            break
        total += v2
        raw += " " + text[m2.start():m2.end()]
        rank = r2
        pos = m2.end()
    return {"eok": round(total, 4), "raw": raw.strip(), "at": m.start()}


def find_kw_money(text, patterns, window=28, used=None, man=False):
    for pat in patterns:
        for m in re.finditer(pat, text):
            got = read_money(text, m.end(), window, used=used, man=man)
            if got:
                got["keyword"] = m.group(0)
                got["kw_at"] = m.start()
                return got
    return None


def find_kw_moneys(text, patterns, window=28, man=False, limit=8):
    """같은 항목이 사진 여러 장·표 여러 칸에 나올 때 후보를 모두 모은다.

    사진을 여러 장 이어 붙인 글에서는 첫 번째 값이 늘 맞는 값이 아니므로(예: 같은 매물의
    '초기투자금'이 148,000만원·153,000만원으로 다르게 찍힌 경우), 보증금처럼 확실한 값과
    앞뒤가 맞는 후보를 골라 쓸 수 있게 후보 목록을 돌려준다.
    """
    out = []
    seen = set()
    for pat in patterns:
        for m in re.finditer(pat, text):
            got = read_money(text, m.end(), window, man=man)
            if not got or got["at"] in seen:
                continue
            seen.add(got["at"])
            got["keyword"] = m.group(0)
            got["kw_at"] = m.start()
            out.append(got)
            if len(out) >= limit:
                return out
    return out


def find_kw_pct(text, patterns):
    for pat in patterns:
        m = re.search(pat + r"\s*[:：]?\s*(\d{1,3}(?:\.\d+)?)\s*%", text)
        if m:
            return m.group(1)
        m = re.search(pat + r"\s*[:：]?\s*(\d{2,3}(?:\.\d+)?)(?![\d.])", text)
        if m:
            return m.group(1)
    return None


# --------------------------------------------------------------------------
# 이름 · 평형
# --------------------------------------------------------------------------

_ZONE_PATTERNS = [
    r"([가-힣]{2,8}\s?\d{1,2}\s?(?:구역|지구))",
    r"([가-힣]{2,8}\s?(?:구역|지구))",
    r"([가-힣]{2,6}\s?\d{1,2}\s?동)",
    r"([가-힣0-9]{2,14}\s?(?:아파트|타운|맨션|빌라|자이|래미안|힐스테이트|푸르지오|e편한세상|더샵|아이파크))",
]

_PROP_PAT = re.compile(r"\[\s*([^\[\]/\n]{2,14})\s*/\s*([^\[\]/\n]{1,10})\s*\]")


def find_zone(*texts):
    for t in texts:
        if not t:
            continue
        for pat in _ZONE_PATTERNS:
            m = re.search(pat, t)
            if m:
                if "구역" in m.group(1) or "지구" in m.group(1):
                    return re.sub(r"\s+", "", m.group(1))
                return re.sub(r"\s+", " ", m.group(1)).strip()
    return ""


def find_prop_type(*texts):
    for t in texts:
        if not t:
            continue
        m = _PROP_PAT.search(t)
        if m:
            kind = re.sub(r"\s+", "", m.group(1))
            trade = re.sub(r"\s+", "", m.group(2))
            return kind, trade
    return "", ""


# --------------------------------------------------------------------------
# 물건 종류(단독주택·다가구·다세대·무허가·상가주택·근린생활시설·토지 등)
# 화면·카드·카톡 요약에는 아래 표준 표기만 쓴다(예: '단독' → '단독주택', '빌라' → '다세대').
# --------------------------------------------------------------------------
_PROP_TYPE_CANON = {
    "단독": "단독주택",
    "단독주택": "단독주택",
    "단독주택지": "단독주택",
    "다가구": "다가구",
    "다가구주택": "다가구",
    "다세대": "다세대",
    "다세대주택": "다세대",
    "빌라": "다세대",
    "빌라주택": "다세대",
    "연립": "연립",
    "연립주택": "연립",
    "아파트": "아파트",
    "상가주택": "상가주택",
    "근생": "근린생활시설",
    "근린생활시설": "근린생활시설",
    "근린상가": "근린생활시설",
    "무허가": "무허가",
    "무허가주택": "무허가",
    "무허가건물": "무허가",
    "무허가건축물": "무허가",
    "토지": "토지",
    "나대지": "토지",
    "임야": "토지",
}
# 표준 표기 목록에 없어도 그대로 쓸 만한 종류
_PROP_TYPE_EXTRA = ("오피스텔", "상가", "다중주택", "공장", "창고", "주택")

# 본문·사진 글자에서 찾는 순서(위가 우선). 여러 종류가 섞여 있으면 앞의 것을 쓴다.
_PROP_TYPE_RULES = (
    # '무허가 단독주택'처럼 건물 종류가 함께 적혀도 무허가를 먼저 보여준다(분담금 판단에 직결).
    ("무허가", re.compile(r"무허가")),
    ("상가주택", re.compile(r"상가\s*주택")),
    ("근린생활시설", re.compile(r"근린\s*생활\s*시설|근생")),
    ("다세대", re.compile(r"다세대|빌라")),
    ("다가구", re.compile(r"다가구")),
    # '단독'만으로는 '단독 진행·단독 매물'과 구분되지 않아 '단독주택'으로만 잡는다.
    ("단독주택", re.compile(r"단독\s*주택")),
    ("연립", re.compile(r"연립\s*주택|연립")),
    ("토지", re.compile(r"나대지|임야|토지\s*(?:매매|급매|물건)")),
    # '아파트'는 '인근 아파트 시세'처럼 종류가 아닌 문장에 흔해 본문 자동 검출에서 뺀다.
    # 괄호 표기([아파트/매매])·물건종류 라벨·직접 입력으로만 들어온다.
)

# '물건종류: 다가구주택' — 사진 표·매물 프로그램 화면에 라벨로 적힌 종류
_PROP_LABEL_RE = re.compile(
    r"(?:물건\s*종류|건물\s*종류|물건\s*용도|건축\s*용도|물건\s*유형)\s*[:：]\s*([^\n/|]{1,24})"
)


def normalize_prop_type(value):
    """물건 종류 표기를 표준 표기로 맞춘다(모르는 표기는 버린다)."""
    s = re.sub(r"[\s\[\]\(\)\{\}<>\"'·ㆍ,]+", "", str(value or ""))
    if not s or s in ("-", "없음", "null", "None", "미정", "해당없음", "해당없슴", "N/A", "na"):
        return ""
    if s in _PROP_TYPE_CANON:
        return _PROP_TYPE_CANON[s]
    for canon, pat in _PROP_TYPE_RULES:
        if pat.search(s):
            return canon
    if "아파트" in s:
        return "아파트"
    for extra in _PROP_TYPE_EXTRA:
        if extra in s:
            return extra
    return ""


def find_prop_type_label(*texts):
    """'물건종류: 다가구주택'처럼 라벨로 적힌 종류를 읽는다."""
    for t in texts:
        if not t:
            continue
        m = _PROP_LABEL_RE.search(t)
        if not m:
            continue
        # 값 뒤에 다른 라벨이 붙어 오면('다가구주택 물건상태: 공개') 그 앞까지만 쓴다.
        val = re.split(r"\s+[가-힣]{2,6}\s*[:：]", m.group(1))[0]
        got = normalize_prop_type(val)
        if got:
            return got
    return ""


def detect_property_type(*texts):
    """본문·사진 글자에서 물건 종류를 찾는다(라벨 표기가 없을 때만 쓴다)."""
    blob = "\n".join([str(t) for t in texts if t])
    if not blob:
        return ""
    for canon, pat in _PROP_TYPE_RULES:
        if pat.search(blob):
            return canon
    return ""


_AREA_UNIT = r"(㎡|m²|m2|제곱미터|평)"
_AREA_VALUE_RE = re.compile(r"(\d{1,4}(?:\.\d+)?)\s*" + _AREA_UNIT, re.I)
_AREA_LABEL_RE = re.compile(
    r"(대지\s*지분|대지\s*면적|전용\s*면적|공급\s*면적|건축\s*면적|계약\s*면적|대지|전용|공급|건축|계약)"
)
_AREA_CANON = {
    "대지지분": "대지",
    "대지면적": "대지",
    "대지": "대지",
    "전용면적": "전용",
    "전용": "전용",
    "공급면적": "공급",
    "공급": "공급",
    "건축면적": "건축",
    "계약면적": "계약",
}
_AREA_ORDER = ("대지", "전용")


def _area_unit(raw):
    u = (raw or "").strip()
    if u and (u.lower() in ("m2", "m²") or u == "제곱미터"):
        return "㎡"
    return u


def _area_canon(label):
    return _AREA_CANON.get(re.sub(r"\s+", "", label or ""), "")


def _area_is_zero(num):
    """'0㎡'는 면적이 아니라 빈 칸(미입력)이므로 면적으로 쓰지 않는다."""
    try:
        return float((num or "").replace(",", "")) == 0
    except ValueError:
        return False


def find_area(text):
    """대지지분과 전용면적을 함께 표시한다. → '대지 76.00㎡ / 전용 23.14㎡'

    - 같은 줄에 적힌 '대지지분:75㎡ / 전용면적:80㎡'는 라벨과 값을 그대로 짝짓고,
    - 표 캡처처럼 라벨 줄과 값 줄이 나뉜 경우('매매가 대지지분 전용면적' 다음 줄
      '62,000만원 76.00㎡ 23.14㎡')도 라벨 순서대로 값을 짝지어 읽는다.
    하나만 있으면 있는 것만, 라벨이 없으면 예전처럼 숫자+단위만 돌려준다.
    """
    if not text:
        return ""
    found = {}

    def put(canon, num, unit):
        if canon and num and canon not in found and not _area_is_zero(num):
            found[canon] = num + _area_unit(unit)

    # 1) 같은 줄 라벨:값 — '대지지분:75㎡', '전용면적 23.14㎡'
    inline = re.compile(
        _AREA_LABEL_RE.pattern + r"[ \t]*[:：]?[ \t]*" + _AREA_VALUE_RE.pattern, re.I
    )
    for line in text.splitlines():
        for m in inline.finditer(line):
            put(_area_canon(m.group(1)), m.group(2), m.group(3))

    # 2) 라벨 줄 → 다음 줄 값 (표 캡처)
    lines = text.splitlines()
    for i, line in enumerate(lines):
        labels = [c for c in (_area_canon(m.group(1)) for m in _AREA_LABEL_RE.finditer(line)) if c]
        labels = list(dict.fromkeys(labels))
        if len(labels) < 2:
            continue
        same = [(m.group(1), m.group(2)) for m in _AREA_VALUE_RE.finditer(line)]
        if same:
            for canon, (num, unit) in zip(labels, same):
                put(canon, num, unit)
            continue
        for nxt in lines[i + 1: i + 3]:
            vals = [(m.group(1), m.group(2)) for m in _AREA_VALUE_RE.finditer(nxt)]
            if not vals:
                continue
            for canon, (num, unit) in zip(labels, vals):
                put(canon, num, unit)
            break

    parts = [canon + " " + found[canon] for canon in _AREA_ORDER if canon in found]
    if parts:
        return " / ".join(parts)
    for canon in ("공급", "건축", "계약"):
        if canon in found:
            return canon + " " + found[canon]

    m = re.search(r"(\d{1,3}(?:\.\d+)?)\s*평", text)
    if m and not _area_is_zero(m.group(1)):
        return m.group(1) + "평"
    for m in _AREA_VALUE_RE.finditer(text):
        if not _area_is_zero(m.group(1)):
            return m.group(1) + _area_unit(m.group(2))
    return ""


_APPLY_TYPE_RE = re.compile(r"(\d{2,3}[A-Za-z]?)\s*(?:㎡|m2)?\s*타입", re.I)


def find_apply_type(*texts):
    """'84타입'·'59A타입'처럼 적힌 조합원분양 신청 타입을 읽는다."""
    for t in texts:
        if not t:
            continue
        m = _APPLY_TYPE_RE.search(t)
        if m:
            return m.group(1).upper().replace("타입", "") + "타입"
    return ""


# --------------------------------------------------------------------------
# 문구 → 매물 수치
# --------------------------------------------------------------------------

KW = {
    "price": [r"매매가", r"매도가", r"매매금액", r"매매"],
    "appraisal": [r"감정평가액", r"감정평가", r"감정가", r"감정가액", r"감정"],
    "chodu": [r"실투자금", r"초기투자금", r"초기투자비", r"초투금", r"초투"],
    "deposit": [r"기보증금", r"임대보증금", r"전세보증금", r"보증금", r"전세"],
    # 대출금·융자는 초기투자금 차감 기준을 고르는 항목이라 따로 뽑는다.
    # '대출 가능/한도/이자' 같은 안내 문구 뒤 숫자는 대출금이 아니므로 건너뛴다.
    # 물건표의 '매도인근저당'·'근저당'·'채권최고액'도 매도인의 대출금이다.
    "loan": [
        r"매도인\s*근저당",
        r"근저당",
        r"채권최고액",
        r"채권최고",
        r"대출금",
        r"융자금",
        r"대출(?!\s*(?:가능|한도|이자|금리|상환|승계|금액|문의))",
        r"융자(?!\s*(?:가능|한도|이자|금리|상환|승계))",
    ],
    "union": [r"조합원\s*분양가", r"조합\s*분양가", r"조합원가", r"분양가", r"분담금"],
    # 예상시세는 표의 '예상시세' 행에서만 읽는다. '프리미엄'은 시세가 아니라 매매가와
    # 조합원분양가의 차액이라 예상시세로 넣으면 엉뚱한 값이 된다(마천3구역 56,645만원).
    "new": [
        r"준공\s*후\s*(?:예상\s*)?(?:신축\s*)?시세",
        r"예상\s*(?:신축\s*)?시세",
        r"신축\s*시세",
        r"입주권\s*시세",
    ],
    "rights": [r"권리가액", r"권리가", r"총\s*전자산\s*평가액", r"전자산\s*평가액"],
}

RATIO_KW = [r"추정\s*비례율", r"지분\s*비례율", r"비례율"]


def _eok_str(v):
    if v is None:
        return ""
    v = round(float(v), 4)
    if abs(v - round(v)) < 1e-9:
        return str(int(round(v)))
    s = ("%.4f" % v).rstrip("0").rstrip(".")
    return s


def _label(v):
    if v is None:
        return ""
    return _eok_str(v) + "억"


def _money_from_value(value):
    if not value:
        return None
    return read_money(value, 0, min(len(value), 40))


def extract(text, title=""):
    """제목+본문에서 매물 수치를 뽑아 표준 dict 로 돌려준다."""
    text = text or ""
    body = text
    head = (title or "").strip()

    disc = parse_disclosures(body)

    # '※ 금액단위: 만원' 표 캡처는 단위 없는 숫자도 만원 금액으로 읽는다.
    man = has_man_unit_context(body)

    price = find_kw_money(body, KW["price"], man=man)
    used = {price["at"]} if price else set()
    appraisal = find_kw_money(body, KW["appraisal"], used=used, man=man)
    if appraisal:
        used.add(appraisal["at"])
    chodu = find_kw_money(body, KW["chodu"], used=used, man=man)
    if chodu:
        used.add(chodu["at"])
    dep_explicit = find_kw_money(body, KW["deposit"], used=used, man=man)
    if dep_explicit:
        used.add(dep_explicit["at"])
    loan_explicit = find_kw_money(body, KW["loan"], used=used, man=man)
    if loan_explicit:
        used.add(loan_explicit["at"])
    union = find_kw_money(body, KW["union"], used=used, man=man)
    if union:
        used.add(union["at"])
    newp = find_kw_money(body, KW["new"], used=used, man=man)
    if newp is not None and not newp["eok"]:
        # 표의 '확정' 열이 '예상시세 0만원'이면 0이 아니라 '아직 없음'이다. 0이 아닌 후보를 쓴다.
        newp = next((a for a in find_kw_moneys(body, KW["new"], man=man) if a["eok"]), None)
    if newp:
        used.add(newp["at"])
    rights_kw = find_kw_money(body, KW["rights"], used=used, man=man)
    ratio = find_kw_pct(body, RATIO_KW)

    warnings = []

    p_val = price["eok"] if price else None
    a_val = appraisal["eok"] if appraisal else None
    c_val = chodu["eok"] if chodu else None
    d_val = dep_explicit["eok"] if dep_explicit else None
    l_val = loan_explicit["eok"] if loan_explicit else None
    u_val = union["eok"] if union else None
    n_val = newp["eok"] if newp else None
    r_val = rights_kw["eok"] if rights_kw else None

    # 필수고지정보 블록에만 적힌 숫자 보충
    if disc.get("found"):
        def disc_money(*labels):
            for it in disc.get("items", []):
                if it.get("label") in labels:
                    got = _money_from_value(it.get("value"))
                    if got:
                        return got
            return None

        if p_val is None:
            got = disc_money("매매가", "가격")
            if got:
                p_val = got["eok"]
                price = got
        if a_val is None:
            got = disc_money("감정가")
            if got:
                a_val = got["eok"]
                appraisal = got
        if c_val is None:
            got = disc_money("초기투자금")
            if got:
                c_val = got["eok"]
                chodu = got
        if d_val is None:
            got = disc_money("보증금")
            if got:
                d_val = got["eok"]
                dep_explicit = got
        if l_val is None:
            got = disc_money("융자금", "대출금")
            if got:
                l_val = got["eok"]
                loan_explicit = got
        if u_val is None:
            got = disc_money("조합원분양가", "분양가")
            if got:
                u_val = got["eok"]
                union = got

    # 키워드 없이 "42억/22억" 처럼만 적힌 제목을 위한 보조 규칙
    guess_note = ""
    if p_val is None and head:
        found = []
        for m in _PART.finditer(head):
            v = _part_to_eok(m.group(1), m.group(2))
            if v:
                found.append(v)
        if len(found) >= 2:
            p_val = max(found)
            if c_val is None:
                c_val = min(found)
            guess_note = "제목의 두 숫자 중 큰 값을 매매가로 넣었어요. 확인해 주세요."
        elif len(found) == 1:
            p_val = found[0]
            guess_note = "매매가를 제목 숫자로 넣었어요. 확인해 주세요."
    if guess_note:
        warnings.append(guess_note)

    # 사진 여러 장·표 여러 칸에 같은 항목이 다른 값으로 찍히면, 보증금 처럼 확실한 값과
    # 앞뒤가 맞는 후보를 쓴다. (예: 초기투자금 148,000 / 153,000 중 매매가−보증금과 맞는 쪽)
    if p_val is not None and d_val is not None:
        want = p_val - d_val
        fit = next(
            (a for a in find_kw_moneys(body, KW["chodu"], man=man) if abs(a["eok"] - want) <= 0.05),
            None,
        )
        if fit is not None:
            chodu, c_val = fit, fit["eok"]

    # 기보증금: 표에 보증금이 적혀 있으면 그 값을 그대로 쓴다.
    # 매매가−초투 역산은 보증금이 아예 없을 때만(역산으로 명시된 보증금을 덮어쓰지 않는다).
    # 표가 '실투자금'이면 대출금이 이미 빠진 금액이라 대출금을 빼고 보증금을 추정한다.
    deposit = None
    deposit_from = ""
    if d_val is not None:
        deposit = d_val
        deposit_from = "본문 표기"
        want = p_val - d_val - (l_val or 0) if p_val is not None else None
        if want is not None and c_val is not None and abs(c_val - want) > 0.05:
            warnings.append(
                "표의 초기투자금(%s)과 매매가−보증금(대출금 반영, %s)이 달라요. 보증금 표기를 그대로 넣었어요."
                % (_label(c_val), _label(want))
            )
    elif p_val is not None and c_val is not None:
        net = bool(chodu and "실투자금" in (chodu.get("keyword") or ""))
        deposit, dep_warn = _inverse_deposit(p_val, c_val, l_val, net=net)
        deposit_from = "초투 역산" if deposit is not None else ""
        if dep_warn:
            warnings.append(dep_warn)

    zone = find_zone(head, body)
    kind, trade = find_prop_type(head, body)
    if not kind and disc.get("map", {}).get("property_type"):
        kind = disc["map"]["property_type"]
    if not trade and disc.get("map", {}).get("trade_type"):
        trade = disc["map"]["trade_type"]
    # 물건 종류 — 괄호 표기([단독주택/매매])·필수고지정보 → 라벨(물건종류:) → 본문 자동 검출 순
    prop_type = normalize_prop_type(kind)
    if not prop_type:
        prop_type = find_prop_type_label(head, body)
    if not prop_type:
        prop_type = detect_property_type(head, body)
    area = find_area("\n".join([x for x in [head, body] if x]))
    apply_type = find_apply_type(head, body)
    if not area and disc.get("map", {}).get("exclusive_area"):
        area = disc["map"]["exclusive_area"]

    # 종류는 카드 부제·카톡 요약에 따로 나오므로 구역명(state.name)에 붙이지 않는다.
    name = zone or prop_type

    ratio_out = ratio if ratio else "100"
    rights_mode = "ratio"
    rights_out = ""
    if ratio:
        pass
    elif r_val is not None and a_val:
        # 비례율이 표에 없고 권리가액이 있으면 권리가액 기준으로 역산한다.
        ratio_out = ""
        rights_mode = "direct"
        rights_out = _eok_str(r_val)
        warnings.append(
            "비례율 대신 권리가액(%s)으로 계산해요. 실제 고시 비례율로 확인해 주세요." % _label(r_val)
        )
    else:
        warnings.append("비례율이 없어 100%로 넣었어요. 현장에서 실제 고시로 바꿔 주세요.")
    if p_val is None:
        warnings.append("매매가를 찾지 못했어요. 직접 넣어 주세요.")
    if a_val is None:
        warnings.append("감정평가액을 찾지 못했어요. 직접 넣어 주세요.")
    if n_val is None:
        warnings.append("예상시세(준공 후 시세)를 찾지 못했어요. 직접 넣어 주세요.")
    if not area:
        warnings.append("평형을 찾지 못했어요.")

    fields = {
        "name": {"value": name, "raw": zone or prop_type},
        "area": {"value": area, "raw": area},
        "propertyType": {"value": prop_type, "raw": kind or prop_type},
        "price": {"value": _eok_str(p_val), "raw": (price or {}).get("raw", "")},
        "appraisal": {"value": _eok_str(a_val), "raw": (appraisal or {}).get("raw", "")},
        "ratio": {"value": ratio_out, "raw": ratio or ""},
        "deposit": {
            "value": _eok_str(deposit),
            "raw": (dep_explicit or chodu or {}).get("raw", ""),
            "from": deposit_from,
        },
        "loan": {
            "value": _eok_str(l_val),
            "raw": (loan_explicit or {}).get("raw", ""),
        },
        "unionPrice": {"value": _eok_str(u_val), "raw": (union or {}).get("raw", "")},
        "newPrice": {"value": _eok_str(n_val), "raw": (newp or {}).get("raw", "")},
        "rights": {"value": _eok_str(r_val), "raw": (rights_kw or {}).get("raw", "")},
    }

    # 보증금이 0이고 대출금만 있으면 '대출금만 빼기'가 실투자금과 맞는다(한남5구역 42/0/20 → 초투 22억).
    deduct_mode = "loan" if ((deposit or 0) <= 0 and (l_val or 0) > 0) else "deposit"

    state = {
        "name": name,
        "area": area,
        "propertyType": prop_type,
        "applyType": apply_type,
        "price": fields["price"]["value"],
        "deposit": fields["deposit"]["value"],
        "loan": fields["loan"]["value"],
        "deductMode": deduct_mode,
        "appraisal": fields["appraisal"]["value"],
        "ratio": ratio_out,
        "rightsMode": rights_mode,
        "rights": rights_out,
        "unionPrice": fields["unionPrice"]["value"],
        "newPrice": fields["newPrice"]["value"],
        "chips": None,
        "presetId": None,
    }

    labels = {
        "price": _label(p_val),
        "appraisal": _label(a_val),
        "chodu": _label(c_val),
        "deposit": _label(deposit),
        "loan": _label(l_val),
        "unionPrice": _label(u_val),
        "newPrice": _label(n_val),
        "rights": _label(r_val),
    }
    eok = {
        "price": p_val,
        "appraisal": a_val,
        "chodu": c_val,
        "deposit": deposit,
        "loan": l_val,
        "unionPrice": u_val,
        "newPrice": n_val,
        "rights": r_val,
    }

    summary_parts = [x for x in [name, prop_type if prop_type != name else "", area] if x]
    if apply_type:
        summary_parts.append("신청 " + apply_type)
    if labels["price"]:
        summary_parts.append("매매 " + labels["price"])
    if labels["appraisal"]:
        summary_parts.append("감정가 " + labels["appraisal"])
    if labels["chodu"]:
        summary_parts.append("초투 " + labels["chodu"])
    if labels["deposit"] and deposit:
        summary_parts.append("기보증금 " + labels["deposit"])
    if labels["loan"] and l_val:
        summary_parts.append("대출금 " + labels["loan"])
    if labels["unionPrice"]:
        summary_parts.append("분양가 " + labels["unionPrice"])
    if labels["newPrice"]:
        summary_parts.append("예상시세 " + labels["newPrice"])

    filled = [
        k
        for k in ("name", "area", "price", "appraisal", "deposit", "loan", "unionPrice", "newPrice")
        if fields[k]["value"]
    ]
    missing = [k for k in ("name", "price", "appraisal", "unionPrice") if not fields[k]["value"]]

    return {
        "state": state,
        "fields": fields,
        "eok": eok,
        "labels": labels,
        "summary": " · ".join(summary_parts),
        "propertyType": prop_type,
        "property_type": prop_type,
        "trade_type": trade,
        "filled": filled,
        "missing": missing,
        "warnings": warnings,
        "disclosures": disc,
        "source_text": text[:4000],
    }


# --------------------------------------------------------------------------
# 이미지 OCR (키가 있을 때만)
# --------------------------------------------------------------------------

OCR_PROMPT = (
    "이미지는 부동산 중개 매물 화면(중개 프로그램, 카카오톡, 네이버 카페) 캡처나 "
    "매물 정보를 찍은 사진입니다. 이미지에 보이는 글자와 숫자를 빠짐없이 그대로 옮겨 적으세요. "
    "라벨과 값을 같은 줄에 유지하고, 표 구조는 줄바꿈으로 살리세요. "
    "표 위에 '※ 금액단위: 만원'처럼 공통 단위가 적혀 있으면 각 행을 '항목명: 36,264만원'처럼 "
    "숫자 뒤에 그 단위를 붙여 적으세요. '구분 | 예상 | 확정'처럼 열이 둘 이상이면 "
    "첫 번째 열(예상)의 값을 씁니다. 예) '감정가: 36,264만원', '조합분양가: 110,000만원', "
    "'예상시세: 250,000만원', '보증금: 0만원', '대출금: 30,000만원', '지분비례율: 100%'. "
    "보증금과 대출금(융자)은 서로 다른 항목이므로 한 값으로 합치거나 빼지 말고 "
    "'보증금: …', '대출금: …'처럼 각각의 줄에 그대로 적으세요. "
    "표는 행을 하나도 건너뛰지 말고 감정가·지분비례율·조합원분양가·권리가·예상시세·보증금·대출금까지 "
    "'항목명: 값'으로 모두 적으세요. '확정' 열이 0만원·0%·비어 있으면 그 열은 쓰지 마세요. "
    "물건 종류(단독주택·다가구·다세대·상가주택·근린생활시설·무허가 등)가 적혀 있으면 '물건종류: 다세대'처럼 라벨째 적으세요. "
    "'0㎡'처럼 비어 있는 면적 칸은 그대로 적되, 값이 있는 다른 줄과 섞지 마세요. "
    "요약하거나 추측하지 말고, 보이지 않는 값은 쓰지 마세요. 텍스트만 출력하세요."
)


class OcrError(Exception):
    def __init__(self, message, code="ocr_failed"):
        super().__init__(message)
        self.message = message
        self.code = code


_TOO_LARGE_MSG = "사진 용량이 너무 커요(한 장 10MB 이하). 다시 찍거나 줄여 주세요."
_IMAGE_TYPE_MSG = "이미지 파일이 아니에요(JPG·PNG)."


def _split_data_url(value):
    m = re.match(r"^data:([\w./+-]+);base64,(.*)$", value or "", re.S | re.I)
    if m:
        return m.group(1), re.sub(r"\s+", "", m.group(2))
    return None, re.sub(r"\s+", "", value or "")


def _check_image(mime, b64):
    """(mime, base64) 한 장 검증 → (mime, b64)."""
    if not b64:
        raise OcrError("사진을 읽지 못했어요. 다시 첨부해 주세요.", "no_image")
    approx = int(len(b64) * 3 / 4)
    if approx > MAX_IMAGE_BYTES:
        raise OcrError(_TOO_LARGE_MSG, "image_too_large")
    mime = (mime or "image/jpeg").strip() or "image/jpeg"
    if not mime.startswith("image/"):
        raise OcrError(_IMAGE_TYPE_MSG, "bad_image_type")
    return mime, b64


def _image_from_value(value, mime_hint=None):
    """data URL 또는 base64 문자열 → (mime, b64)."""
    if not isinstance(value, str) or not value.strip():
        raise OcrError("사진이 없어요. 물건 정보 사진을 첨부해 주세요.", "no_image")
    mime, b64 = _split_data_url(value.strip())
    return _check_image(mime or mime_hint or "image/jpeg", b64)


def _image_from_file(f):
    raw = f.read(MAX_IMAGE_BYTES + 1)
    if len(raw) > MAX_IMAGE_BYTES:
        raise OcrError(_TOO_LARGE_MSG, "image_too_large")
    if not raw:
        raise OcrError("빈 파일이에요. 사진을 다시 골라 주세요.", "no_image")
    return _check_image(f.mimetype or "image/jpeg", base64.b64encode(raw).decode("ascii"))


def _read_images_request():
    """요청 한 건에서 사진 여러 장을 꺼낸다. → [(mime, base64), ...]

    지원하는 모양(모두 하위 호환):
    - multipart: `images`(또는 `images[]`) 다중 파일, 예원의 `image`·`file` 한 장
    - JSON: `{"images": [dataUrl, ...]}` · `{"images": [{"image": dataUrl}, ...]}`
            · 기존 `{"image": dataUrl}` 한 장
    """
    images = []

    if request.files:
        for key in ("images", "images[]", "image", "file"):
            for f in request.files.getlist(key):
                if f is None:
                    continue
                images.append(_image_from_file(f))

    if not images:
        data = request.get_json(silent=True) or {}
        if not isinstance(data, dict):
            data = {}
        hint = data.get("mime") or "image/jpeg"
        raw = data.get("images")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except ValueError:
                raw = [raw]
        if isinstance(raw, list):
            values = raw
        elif raw is not None:
            values = [raw]
        else:
            values = []
        single = data.get("image") or data.get("file") or data.get("data")
        if single and not values:
            values = [single]
        for v in values:
            if isinstance(v, dict):
                hint = v.get("mime") or hint
                v = v.get("image") or v.get("data") or v.get("dataUrl") or v.get("url") or ""
            images.append(_image_from_value(v, hint))

    if not images:
        raise OcrError("사진이 없어요. 물건 정보 사진을 첨부해 주세요.", "no_image")
    if len(images) > MAX_IMAGES:
        raise OcrError(
            "사진은 한 번에 %d장까지만 올릴 수 있어요. 나눠서 올려 주세요." % MAX_IMAGES,
            "too_many_images",
        )
    return images


def _read_image_request():
    """한 장만 쓰는 예원 호출용(하위 호환)."""
    return _read_images_request()[0]


def _ocr_openai(mime, b64):
    key = os.environ.get("OPENAI_API_KEY")
    model = os.environ.get("OPENAI_VISION_MODEL", "gpt-4o-mini")
    payload = {
        "model": model,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": OCR_PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {"url": "data:%s;base64,%s" % (mime, b64), "detail": "high"},
                    },
                ],
            }
        ],
        "max_tokens": 2500,
        "temperature": 0,
    }
    try:
        r = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
            json=payload,
            timeout=OCR_TIMEOUT,
        )
    except requests.exceptions.Timeout:
        raise OcrError("사진 인식이 오래 걸려 중단했어요. 잠시 뒤 다시 시도해 주세요.", "ocr_timeout")
    except requests.exceptions.RequestException:
        raise OcrError("이미지 인식 서버에 연결하지 못했어요.", "ocr_network")
    if r.status_code >= 400:
        detail = ""
        try:
            detail = ((r.json() or {}).get("error") or {}).get("message") or ""
        except ValueError:
            detail = (r.text or "")[:200]
        raise OcrError(
            "이미지 인식 API가 오류를 돌려줬어요(%s). %s" % (r.status_code, detail[:180]),
            "ocr_failed",
        )
    try:
        data = r.json()
        return (data["choices"][0]["message"]["content"] or "").strip(), model
    except (ValueError, KeyError, IndexError, TypeError):
        raise OcrError("이미지 인식 결과를 읽지 못했어요.", "ocr_failed")


def _ocr_gemini(mime, b64):
    key = os.environ.get("GEMINI_API_KEY")
    model = os.environ.get("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s"
        % (quote(model, safe=""), quote(key, safe=""))
    )
    payload = {
        "contents": [
            {"parts": [{"text": OCR_PROMPT}, {"inline_data": {"mime_type": mime, "data": b64}}]}
        ],
        "generationConfig": {"temperature": 0, "maxOutputTokens": 2500},
    }
    try:
        r = requests.post(url, json=payload, timeout=OCR_TIMEOUT)
    except requests.exceptions.Timeout:
        raise OcrError("사진 인식이 오래 걸려 중단했어요. 잠시 뒤 다시 시도해 주세요.", "ocr_timeout")
    except requests.exceptions.RequestException:
        raise OcrError("이미지 인식 서버에 연결하지 못했어요.", "ocr_network")
    if r.status_code >= 400:
        detail = ""
        try:
            detail = ((r.json() or {}).get("error") or {}).get("message") or ""
        except ValueError:
            detail = (r.text or "")[:200]
        raise OcrError(
            "이미지 인식 API가 오류를 돌려줬어요(%s). %s" % (r.status_code, detail[:180]),
            "ocr_failed",
        )
    try:
        data = r.json()
        parts = data["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts).strip(), model
    except (ValueError, KeyError, IndexError, TypeError):
        raise OcrError("이미지 인식 결과를 읽지 못했어요.", "ocr_failed")


def run_ocr(provider, mime, b64):
    if provider == "openai":
        return _ocr_openai(mime, b64)
    return _ocr_gemini(mime, b64)


def run_ocr_many(provider, images):
    """사진 여러 장 → (합친 텍스트, 모델명, 실패 목록).

    여러 장을 순서대로 기다리면 화면이 너무 오래 멈추므로 작은 병렬(최대 OCR_WORKERS)로 돌리고,
    일부 장이 실패해도 나머지에서 읽은 글자로 계속 진행한다.
    """
    if not images:
        return "", "", []

    def work(item):
        idx, (mime, b64) = item
        try:
            text, model = run_ocr(provider, mime, b64)
            return idx, (text or "").strip(), model, None
        except OcrError as e:
            return idx, "", "", e
        except Exception as e:  # noqa: BLE001 — 한 장 실패가 전체를 막지 않게
            return idx, "", "", OcrError("사진을 읽지 못했어요.(%s)" % type(e).__name__)

    results = [None] * len(images)
    workers = max(1, min(OCR_WORKERS, len(images)))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for res in ex.map(work, list(enumerate(images))):
            results[res[0]] = res

    texts, models, failures = [], [], []
    for idx in range(len(images)):
        _idx, text, model, err = results[idx] or (idx, "", "", None)
        if err is not None:
            failures.append((idx, err))
            continue
        if model:
            models.append(model)
        if text:
            texts.append(text)
    return "\n".join(texts), (models[0] if models else ""), failures


OCR_MISSING_MSG = (
    "사진 자동 인식(OCR)이 아직 설정되지 않았어요. 서버 환경변수에 "
    "OPENAI_API_KEY 또는 GEMINI_API_KEY를 넣으면 켜집니다.\n"
    "지금은 카페 링크나 물건 정보 · 카톡 문구 붙여넣기로 채워 주세요."
)


# --------------------------------------------------------------------------
# 사진 여러 장 → 한 번의 Vision 호출로 구조화 JSON 추출 (정규식보다 우선)
#
# 사진마다 글자만 따로 뽑아 이어 붙이면, 사진 사이의 맥락(같은 물건의 다른 화면,
# 예상/확정 두 열, '0㎡' 빈 칸)을 알 수 없어 오인식이 생긴다. 그래서 모든 사진을
# 한 번에 모델에 넣고 항목별 JSON을 직접 받는다. 실패하면 기존 글자 추출 + 정규식으로
# 돌아간다(폴백).
# --------------------------------------------------------------------------

VISION_JSON_PROMPT = (
    "너는 대한민국 재개발·재건축·모아타운 매물 중개 프로그램 화면을 읽는 전문가다. "
    "첨부된 사진들은 같은 물건의 서로 다른 화면이다(모니터를 찍은 사진, 스마트폰 화면 캡처, "
    "엑셀 물건표, 네이버 카페 표 등 양식이 제각각이고 비스듬히 찍혀 흐릴 수 있다). "
    "모든 사진을 종합해 하나의 물건으로 정리하고, 아래 형식의 JSON 하나만 출력하라.\n"
    "1. 글자가 기울거나 호려도 표의 행·열 제목을 보고 어떤 항목인지 판단해 정확히 읽는다. "
    "행을 건너뛰지 마라(감정가·지분비례율·조합원분양가·권리가·예상시세·보증금·대출금은 특히 빠지면 안 된다).\n"
    "2. 표에 '구분 | 예상 | 확정'처럼 열이 여럿이면 '예상' 열의 값을 쓴다. "
    "'확정' 열이 0만원·0%·빈칸이면 무시한다(0을 값으로 쓰지 않는다).\n"
    "3. 금액(…Manwon) 칸에는 만원으로 바꾼 숫자를 쓰지 말고, 사진에 적힌 표기를 **그대로 문자열로** 옮긴다. "
    "0을 떼거나 10,000으로 나누는 암산·계산은 절대 하지 마라(단위 환산은 서버가 한다). "
    "예: '4,200,000,000'→\"4,200,000,000\", '3,188,000,000'→\"3,188,000,000\", '1,995,482,000'→\"1,995,482,000\", "
    "'770,000,000'→\"770,000,000\", '23억'→\"23억\", '7억 7,000만원'→\"7억 7,000만원\", '6억3000'→\"6억3000\", "
    "'36,264만원'→\"36,264만원\", '180,578'→\"180,578\". 쉼표·'억'·'만원'·'원'도 사진에 있는 그대로 둔다. "
    "표 위에 '※ 금액단위: 만원' 같은 공통 단위가 적혀 있으면 unitHint에 \"만원\", 원 단위로 적혀 있으면 \"원\", "
    "단위 표시가 없으면 null을 넣는다. "
    "초기투자금은 initialManwon, 권리가액은 rightsManwon에 넣는다.\n"
    "4. 보증금(전세금·임대)이 사진에 적혀 있으면 반드시 그 값을 depositManwon에 넣는다. "
    "'임대: -'·'보증금 없음'처럼 적혀 있으면 null이 아니라 0으로 넣는다. "
    "'매도인근저당'·'근저당'·'채권최고액'은 매도인의 대출금이므로 loanManwon에 넣는다. "
    "'실투자금'은 initialManwon(초기투자금)이다. "
    "매매가에서 초기투자금을 뺀 값으로 보증금을 바꾸거나 따로 계산하지 마라.\n"
    "5. 면적: 대지지분은 '대지지분'·'대지'라고 적힌 칸의 값, 전용면적은 '전용면적'이라고 적힌 칸의 값을 ㎡ 숫자로 넣는다. "
    "'공급면적'·'건물면적'은 전용면적으로 쓰지 않는다. '0㎡'처럼 비어 있는 칸(미입력)은 무시하고 다른 사진의 유효한 값을 쓴다. "
    "평으로만 적혀 있으면 areaText에 원문을 넣고 landAreaSqm·exclusiveAreaSqm는 null로 둔다.\n"
    "6. 사진에 없는 값은 지어내지 말고 null로 둔다. 비례율(ratioPct)이 보이지 않으면 null. "
    "'총전자산평가액'·'권리가액'·'권리가' 칸은 권리가액(rightsManwon)이다.\n"
    "7. districtName은 구역·매물명이다('마천3구역', '성북2구역', '사당15구역' 등). '○○ 투자 포인트' 같은 화면 제목·배너 문구는 구역명이 아니다(그런 것만 보이면 null). "
    "applyType은 '59타입'·'84A타입' 같은 조합원 분양 신청 타입이다.\n"
    "8. propertyType은 물건 종류다. 사진에 '물건종류'·'건물종류'·'용도' 칸이나 제목에 적혀 있으면 아래 표준 표기 중 하나로 넣는다: "
    "단독주택, 다가구, 다세대, 연립, 아파트, 상가주택, 근린생활시설, 무허가, 오피스텔, 상가, 토지. "
    "'단독'→단독주택, '다세대주택'·'빌라'→다세대, '다가구주택'→다가구, '무허가주택'·'무허가건물'→무허가, '근생'→근린생활시설처럼 바꾼다. "
    "'무허가'와 다른 종류가 함께 적혀 있으면 무허가를 쓴다. 단, '인근 아파트 시세'처럼 다른 물건을 빗대어 쓴 말은 물건 종류가 아니다. "
    "확실하지 않으면 null로 둔다.\n"
    "9. notes에는 어느 사진에서 무엇을 읽었는지 짧게 적는다.\n"
    "출력(JSON만, 설명·따옴표 감싸기·코드블록 없이):\n"
    '{"districtName": null, "propertyType": null, "unitHint": null, "landAreaSqm": null, "exclusiveAreaSqm": null, "areaText": null, '
    '"buyManwon": null, "depositManwon": null, "initialManwon": null, "loanManwon": null, '
    '"appraisalManwon": null, "ratioPct": null, "unionPriceManwon": null, "rightsManwon": null, '
    '"applyType": null, "newPriceManwon": null, "notes": ""}'
)


def _num_or_none(value):
    """모델이 숫자·'230,000'·'230000만원' 어느 표기로 돌려줘도 숫자로 바꾼다."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if not s or s in ("-", "null", "None", "N/A", "없음"):
        return None
    s = s.replace("%", "")
    if re.search(r"㎡|평|세대|년|월|일|층|호", s):
        return None
    s = re.sub(r"[,\s]", "", s)
    s = re.sub(r"(?:만원|만)$", "", s)
    try:
        return float(s)
    except ValueError:
        return None


# 만원 단위 값으로는 나올 수 없는 크기(10,000,000만원 = 1,000억원) — 원 단위 표기로 본다.
_WON_UNIT_MIN = 10_000_000


def _manwon(value, unit_hint=None):
    """금액 표기를 만원 단위 숫자로 환산한다(환산은 전부 여기서, 모델에는 암산을 시키지 않는다).

    - '23억'·'7억 7,000만원'·'1조 2,000억' → 억·조 표기를 그대로 환산
    - '3,188,000,000'·'3,188,000,000원'처럼 큰 숫자나 '원'으로 끝나는 표기 → ÷ 10,000
      (재개발 매물 금액은 만원 단위 10,000,000 = 1,000억원을 넘지 않으므로 그 이상은 원 단위 표기다)
    - '36,264'·'180,578' 같은 4~7자리 숫자는 unitHint가 '원'일 때만 ÷ 10,000, 아니면 만원 단위 그대로
    """
    if value is None or isinstance(value, bool):
        return None
    s = str(value).strip()
    if not s or s in ("-", "null", "None", "없음"):
        return None
    hint = str(unit_hint or "").strip()
    if "조" in s:
        n = 0.0
        mj = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*조", s)
        if mj:
            n += float(mj.group(1).replace(",", "")) * 100000000.0  # 1조 = 1억×10,000
        me = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*억(?:\s*(\d[\d,]*(?:\.\d+)?)\s*(?:만원|만)?)?", s)
        if me:
            n += float(me.group(1).replace(",", "")) * 10000.0
            if me.group(2):
                n += float(me.group(2).replace(",", ""))
        if n:
            return n
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*억(?:\s*(\d[\d,]*(?:\.\d+)?)\s*(?:만원|만)?)?", s)
    if m:
        n = float(m.group(1).replace(",", "")) * 10000.0
        if m.group(2):
            n += float(m.group(2).replace(",", ""))
        return n
    explicit_won = bool(re.search(r"원\s*$", s)) and not re.search(r"만\s*원\s*$", s)
    n = _num_or_none(value)
    if n is None and explicit_won:
        digits = re.sub(r"[^\d.]", "", s)
        try:
            n = float(digits) if digits else None
        except ValueError:
            n = None
    if n is None:
        return None
    if explicit_won or n >= _WON_UNIT_MIN:
        return n / 10000.0
    if hint in ("원", "won", "krw") and n >= 1000000:
        return n / 10000.0
    return n


def _tenth_guard(n, ref, label, warnings):
    """자릿수(10배) 튐 안전장치 — 매매가의 5배를 넘는 감정가·분양가는 현실에 없다.

    ÷10이 현실 범위(매매가의 0.05~3배)면 10배로 튄 값으로 보고 되돌리고, 아니면 경고만 남긴다.
    """
    if n is None or ref is None or ref <= 0:
        return n
    if n <= ref * 5:
        return n
    tenth = n / 10.0
    ratio = round(n / ref)
    if ref * 0.05 <= tenth <= ref * 3:
        warnings.append(
            "%s가 매매가의 %d배(%s)로 잡혀 자릿수(10배) 오류로 보입니다. %s으로 보정했어요. 사진의 표기를 확인해 주세요."
            % (label, ratio, _label(n / 10000.0), _label(tenth / 10000.0))
        )
        return tenth
    warnings.append(
        "%s(%s)가 매매가(%s)의 %d배로 잡혔어요. 사진의 표기를 확인해 주세요."
        % (label, _label(n / 10000.0), _label(ref / 10000.0), ratio)
    )
    return n


def _sqm(num):
    return ("%g" % round(num, 4)) + "㎡"


# 표의 '임대 -'·'보증금 없음'은 금액이 아니라 '0원'이라는 표시다.
_ZERO_MARKERS = {"-", "–", "—", "없음", "없", "미정", "해당없음", "해당없슴", "n/a", "na"}


def _is_zero_marker(value):
    """'-'·'없음'처럼 '0원'을 뜻하는 표기를 찾는다(빈칸과 구분)."""
    if value is None or isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return float(value) == 0
    s = str(value).strip().replace(" ", "")
    return s in _ZERO_MARKERS


def _inverse_deposit(p_val, c_val, l_val, net=False):
    """초기투자금에서 기보증금을 역산한다. 대출금을 보증금으로 중복 계산하지 않는다.

    net=True — '실투자금'처럼 대출금이 이미 빠진 금액이다. 매매가−실투자금 = (기보증금+대출금)이므로
    대출금을 빼고 남은 만큼만 보증금이고, 남은 금액이 대출금 이하이면 임대(보증금)는 없는 것이다
    (한남5구역 42억/실투자금 22억/근저당 20억 → 보증금 0).
    net=False — '초기투자금'은 매매가−보증금이라 대출금과 무관하다(매매 7.5억/초투 6.8억/대출금 3억).
    → (보증금 억원, 경고문)
    """
    if p_val is None or c_val is None:
        return None, ""
    gap = round(p_val - c_val, 4)
    if gap <= 0:
        return None, "초투가 매매가보다 커서 기보증금을 역산하지 못했어요."
    if not net:
        return gap, ""
    loan = l_val or 0
    if loan > 0 and gap <= loan + 0.05:
        return 0.0, ""
    dep = round(gap - loan, 4)
    return (dep if dep > 0 else 0.0), ""


def _json_obj_from_text(text):
    """모델 응답에서 JSON 객체만 끄집어낸다(코드블록·앞뒤 설명이 섞여도)."""
    s = (text or "").strip()
    s = re.sub(r"^\s*```(?:json)?\s*", "", s, flags=re.I)
    s = re.sub(r"\s*```\s*$", "", s)
    try:
        obj = json.loads(s)
    except ValueError:
        m = re.search(r"\{.*\}", s, re.S)
        if not m:
            raise OcrError("사진에서 뽑은 값을 정리하지 못했어요.", "ocr_json")
        try:
            obj = json.loads(m.group(0))
        except ValueError:
            raise OcrError("사진에서 뽑은 값을 정리하지 못했어요.", "ocr_json")
    if not isinstance(obj, dict):
        raise OcrError("사진에서 뽑은 값을 정리하지 못했어요.", "ocr_json")
    return obj


def _vision_post(url, payload, headers=None):
    try:
        r = requests.post(url, json=payload, headers=headers, timeout=OCR_TIMEOUT)
    except requests.exceptions.Timeout:
        raise OcrError("사진 인식이 오래 걸려 중단했어요. 잠시 뒤 다시 시도해 주세요.", "ocr_timeout")
    except requests.exceptions.RequestException:
        raise OcrError("이미지 인식 서버에 연결하지 못했어요.", "ocr_network")
    if r.status_code >= 400:
        detail = ""
        try:
            detail = ((r.json() or {}).get("error") or {}).get("message") or ""
        except (ValueError, AttributeError):
            detail = (r.text or "")[:200]
        raise OcrError(
            "이미지 인식 API가 오류를 돌려줬어요(%s). %s" % (r.status_code, detail[:180]),
            "ocr_failed",
        )
    try:
        return r.json()
    except ValueError:
        raise OcrError("이미지 인식 결과를 읽지 못했어요.", "ocr_failed")


def _vision_gemini_json(images):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        raise OcrError("사진 인식 키가 없어요.", "ocr_not_configured")
    model = os.environ.get("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")
    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/%s:generateContent?key=%s"
        % (quote(model, safe=""), quote(key, safe=""))
    )
    parts = [{"text": VISION_JSON_PROMPT}]
    for mime, b64 in images:
        parts.append({"inline_data": {"mime_type": mime, "data": b64}})
    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": 4000,
            "responseMimeType": "application/json",
        },
    }
    data = _vision_post(url, payload)
    try:
        chunks = data["candidates"][0]["content"]["parts"]
        text = "".join(p.get("text", "") for p in chunks)
    except (KeyError, IndexError, TypeError, AttributeError):
        raise OcrError("이미지 인식 결과를 읽지 못했어요.", "ocr_failed")
    return _json_obj_from_text(text), model


def _vision_openai_json(images):
    key = os.environ.get("OPENAI_API_KEY")
    if not key:
        raise OcrError("사진 인식 키가 없어요.", "ocr_not_configured")
    model = os.environ.get("OPENAI_VISION_MODEL", "gpt-4o-mini")
    content = [{"type": "text", "text": VISION_JSON_PROMPT}]
    for mime, b64 in images:
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": "data:%s;base64,%s" % (mime, b64), "detail": "high"},
            }
        )
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": content}],
        "max_tokens": 2000,
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
    }
    data = _vision_post(
        "https://api.openai.com/v1/chat/completions",
        payload,
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    )
    try:
        text = data["choices"][0]["message"]["content"] or ""
    except (KeyError, IndexError, TypeError):
        raise OcrError("이미지 인식 결과를 읽지 못했어요.", "ocr_failed")
    return _json_obj_from_text(text), model


def run_vision_json(provider, images):
    """사진 1~8장을 한 번에 넣어 항목별 JSON을 받는다. → (dict, 모델명)"""
    if not images:
        raise OcrError("사진이 없어요.", "no_image")
    if provider == "openai":
        return _vision_openai_json(images)
    return _vision_gemini_json(images)


def _vision_blank(obj):
    """JSON이 비었는지 — 전부 null이면 글자 추출 폴백을 타야 한다."""
    for k in (
        "districtName",
        "buyManwon",
        "depositManwon",
        "initialManwon",
        "appraisalManwon",
        "unionPriceManwon",
        "newPriceManwon",
        "landAreaSqm",
        "exclusiveAreaSqm",
        "areaText",
    ):
        v = obj.get(k)
        if v not in (None, "", "-") and str(v).strip() not in ("null", "None"):
            return False
    return True


def state_from_vision(obj):
    """Vision JSON → 화면이 쓰는 state·fields·summary 모양으로 바꾼다."""
    notes = str(obj.get("notes") or "").strip()
    name = str(obj.get("districtName") or "").strip()
    if not name:
        name = find_zone(notes)
    else:
        # '성북2구역 재개발'처럼 사업 종류가 붙어 오면 구역명만 남긴다(카드·목록 표기 통일).
        short = re.sub(r"\s*(?:재개발|재건축|정비사업)\s*$", "", name).strip()
        if short:
            name = short

    land = _num_or_none(obj.get("landAreaSqm"))
    excl = _num_or_none(obj.get("exclusiveAreaSqm"))
    # 물건 종류 — 모델이 propertyType으로 준 값 → 라벨 표기 → notes 글자 순
    prop_type = normalize_prop_type(obj.get("propertyType") or obj.get("property_type"))
    if not prop_type:
        prop_type = find_prop_type_label(notes, str(obj.get("areaText") or ""))
    if not prop_type:
        prop_type = detect_property_type(notes, str(obj.get("areaText") or ""))
    area_parts = []
    if land:
        area_parts.append("대지 " + _sqm(land))
    if excl:
        area_parts.append("전용 " + _sqm(excl))
    area = " / ".join(area_parts) or str(obj.get("areaText") or "").strip()

    # 표의 공통 단위 힌트('만원'·'원'·null). 금액 환산은 _manwon이 결정론적으로 처리한다.
    unit_hint = str(obj.get("unitHint") or obj.get("moneyUnit") or "").strip()

    price = _manwon(obj.get("buyManwon"), unit_hint)
    appr = _manwon(obj.get("appraisalManwon"), unit_hint)
    initial = _manwon(obj.get("initialManwon"), unit_hint)
    dep = _manwon(obj.get("depositManwon"), unit_hint)
    loan = _manwon(obj.get("loanManwon"), unit_hint)
    # 표의 '임대 -'·'보증금 없음'은 빈칸이 아니라 0원이다. 근저당 '-'도 대출금 0.
    dep_raw_zero = _is_zero_marker(obj.get("depositManwon"))
    if dep_raw_zero:
        dep = 0
    if _is_zero_marker(obj.get("loanManwon")):
        loan = 0
    union = _manwon(obj.get("unionPriceManwon"), unit_hint)
    newp = _manwon(obj.get("newPriceManwon"), unit_hint)
    rights = _manwon(obj.get("rightsManwon"), unit_hint)
    ratio_n = _num_or_none(obj.get("ratioPct"))

    warnings = []
    # 자릿수(10배) 안전장치 — 매매가 대비 5배를 넘으면 원 단위 환산 오류로 보고 확인/보정한다.
    appr = _tenth_guard(appr, price, "감정가", warnings)
    union = _tenth_guard(union, price, "조합원분양가", warnings)

    def to_eok(v):
        return None if v is None else round(v / 10000.0, 4)

    p_val, a_val, c_val = to_eok(price), to_eok(appr), to_eok(initial)
    d_val, l_val, u_val = to_eok(dep), to_eok(loan), to_eok(union)
    n_val, r_val = to_eok(newp), to_eok(rights)
    ratio = _eok_str(ratio_n) if ratio_n else ""

    # 보증금은 적혀 있으면 그대로. '-·없음'은 0원으로 본다. 초기투자금이 있고
    # 보증금이 아예 없을 때만 역산하되, 대출금을 보증금으로 중복 계산하지 않는다.
    deposit = None
    deposit_from = ""
    if dep_raw_zero:
        deposit, deposit_from = 0.0, "본문 표기(임대 없음)"
    elif d_val is not None:
        deposit, deposit_from = d_val, "본문 표기"
        want = p_val - d_val - (l_val or 0) if p_val is not None else None
        if want is not None and c_val is not None and abs(c_val - want) > 0.05:
            warnings.append(
                "표의 초기투자금(%s)과 매매가-보증금(대출금 반영, %s)이 달라요. 보증금 표기를 그대로 넣었어요."
                % (_label(c_val), _label(want))
            )
    elif p_val is not None and c_val is not None:
        # Vision에는 라벨 구분이 없으니 대출금을 보증금으로 중복 계산하지 않는 쪽으로 보수적으로 잡는다.
        deposit, dep_warn = _inverse_deposit(p_val, c_val, l_val, net=True)
        deposit_from = "초투 역산" if deposit is not None else ""
        if dep_warn:
            warnings.append(dep_warn)

    apply_type = ""
    at_raw = str(obj.get("applyType") or "")
    m = re.search(r"(\d{2,3}[A-Za-z]?)\s*타입", at_raw)
    if m:
        apply_type = m.group(1).upper() + "타입"

    rights_mode = "ratio"
    rights_out = ""
    ratio_out = ratio or "100"
    if not ratio:
        if r_val is not None and a_val:
            ratio_out = ""
            rights_mode = "direct"
            rights_out = _eok_str(r_val)
            warnings.append(
                "비례율 대신 권리가액(%s)으로 계산해요. 실제 고시 비례율로 확인해 주세요."
                % _label(r_val)
            )
        else:
            warnings.append("비례율이 없어 100%로 넣었어요. 현장에서 실제 고시로 바꿔 주세요.")
    if p_val is None:
        warnings.append("매매가를 찾지 못했어요. 직접 넣어 주세요.")
    if a_val is None:
        warnings.append("감정평가액을 찾지 못했어요. 직접 넣어 주세요.")
    if not area:
        warnings.append("평형을 찾지 못했어요.")
    if n_val is None:
        warnings.append("예상시세(준공 후 시세)를 찾지 못했어요. 직접 넣어 주세요.")

    fields = {
        "name": {"value": name, "raw": name},
        "area": {"value": area, "raw": area},
        "propertyType": {"value": prop_type, "raw": prop_type},
        "price": {"value": _eok_str(p_val), "raw": _raw_manwon(price)},
        "appraisal": {"value": _eok_str(a_val), "raw": _raw_manwon(appr)},
        "ratio": {"value": ratio_out, "raw": ratio},
        "deposit": {"value": _eok_str(deposit), "raw": _raw_manwon(dep), "from": deposit_from},
        "loan": {"value": _eok_str(l_val), "raw": _raw_manwon(loan)},
        "unionPrice": {"value": _eok_str(u_val), "raw": _raw_manwon(union)},
        "newPrice": {"value": _eok_str(n_val), "raw": _raw_manwon(newp)},
        "rights": {"value": _eok_str(r_val), "raw": _raw_manwon(rights)},
    }

    # 보증금이 0이고 대출금만 있으면 '대출금만 빼기'가 실투자금과 맞는다(한남5구역 42/0/20 → 초투 22억).
    deduct_mode = "loan" if ((deposit or 0) <= 0 and (l_val or 0) > 0) else "deposit"

    state = {
        "name": name,
        "area": area,
        "propertyType": prop_type,
        "applyType": apply_type,
        "price": fields["price"]["value"],
        "deposit": fields["deposit"]["value"],
        "loan": fields["loan"]["value"],
        "deductMode": deduct_mode,
        "appraisal": fields["appraisal"]["value"],
        "ratio": ratio_out,
        "rightsMode": rights_mode,
        "rights": rights_out,
        "unionPrice": fields["unionPrice"]["value"],
        "newPrice": fields["newPrice"]["value"],
        "chips": None,
        "presetId": None,
    }

    labels = {
        "price": _label(p_val),
        "appraisal": _label(a_val),
        "chodu": _label(c_val),
        "deposit": _label(deposit),
        "loan": _label(l_val),
        "unionPrice": _label(u_val),
        "newPrice": _label(n_val),
        "rights": _label(r_val),
    }

    summary_parts = [x for x in [name, prop_type if prop_type != name else "", area] if x]
    if apply_type:
        summary_parts.append("신청 " + apply_type)
    if labels["price"]:
        summary_parts.append("매매 " + labels["price"])
    if labels["appraisal"]:
        summary_parts.append("감정가 " + labels["appraisal"])
    if labels["chodu"]:
        summary_parts.append("초투 " + labels["chodu"])
    if labels["deposit"] and deposit:
        summary_parts.append("기보증금 " + labels["deposit"])
    if labels["loan"] and l_val:
        summary_parts.append("대출금 " + labels["loan"])
    if labels["unionPrice"]:
        summary_parts.append("분양가 " + labels["unionPrice"])
    if labels["newPrice"]:
        summary_parts.append("예상시세 " + labels["newPrice"])

    filled = [
        k
        for k in ("name", "area", "price", "appraisal", "deposit", "loan", "unionPrice", "newPrice")
        if fields[k]["value"]
    ]
    missing = [k for k in ("name", "price", "appraisal", "unionPrice") if not fields[k]["value"]]

    return {
        "state": state,
        "fields": fields,
        "eok": {
            "price": p_val,
            "appraisal": a_val,
            "chodu": c_val,
            "deposit": deposit,
            "loan": l_val,
            "unionPrice": u_val,
            "newPrice": n_val,
            "rights": r_val,
        },
        "labels": labels,
        "summary": " · ".join(summary_parts),
        "propertyType": prop_type,
        "property_type": prop_type,
        "trade_type": "",
        "filled": filled,
        "missing": missing,
        "warnings": warnings,
        "disclosures": {"found": False, "items": [], "map": {}, "raw": "", "address": "", "title": ""},
        "source_text": notes[:4000],
    }


def _raw_manwon(n):
    if n is None:
        return ""
    return _eok_str(round(n / 10000.0, 4)) + "억"


# --------------------------------------------------------------------------
# 라우트
# --------------------------------------------------------------------------

@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/api/health")
def health():
    provider = ocr_provider()
    return jsonify(
        ok=True,
        service="tumi-simulator-web",
        version=APP_VERSION,
        cafe_auth_configured=cafe_auth_configured(),
        cafe_cookie_configured=bool(os.environ.get("NAVER_COOKIE")),
        ocr_configured=bool(provider),
        ocr_provider=provider,
        server_time=dt.datetime.now(dt.timezone(dt.timedelta(hours=9))).strftime(
            "%Y-%m-%d %H:%M:%S KST"
        ),
    )


@app.get("/api/load")
def load():
    """예전 미니앱이 쓰던 상태 확인 주소(호환용)."""
    provider = ocr_provider()
    return jsonify(
        ok=True,
        cafe_fetch=True,
        cafe_auth_configured=cafe_auth_configured(),
        ocr_ready=bool(provider),
        ocr_provider=provider,
        version=2,
    )


@app.post("/api/parse-cafe")
def parse_cafe():
    if rate_limited():
        return (
            jsonify(ok=False, code="rate_limited", error="요청이 너무 많아요. 1분 뒤 다시 시도해 주세요."),
            429,
        )
    data = request.get_json(silent=True) or {}
    url = (data.get("url") or "").strip()
    if not url:
        return jsonify(ok=False, code="no_url", error="카페 링크를 먼저 넣어 주세요.")

    try:
        art = fetch_article(url)
    except CafeError as e:
        return jsonify(
            ok=False, code=e.code, error=e.message, auth_configured=auth_available()
        ), e.status
    except Exception as e:  # noqa: BLE001 — 화면에는 한 줄 사유만
        return jsonify(
            ok=False, code="failed", error="링크를 읽지 못했어요.(%s)" % type(e).__name__
        )

    text = article_text(art)
    parsed = extract(text, art["title"])
    cafe = {
        "title": art["title"],
        "writer": art["writer"],
        "menu": art["menu"],
        "write_date": art["write_date"],
        "cafe_slug": art["cafe_slug"],
        "cafe_id": art["cafe_id"],
        "article_id": art["article_id"],
        "url": art["url"],
        "via": art.get("via", ""),
    }
    out = {"ok": True, "source": "cafe", "cafe": cafe}
    out.update(parsed)
    out["state"]["_source"] = "cafe"
    return jsonify(out)


@app.post("/api/parse-text")
def parse_text():
    if rate_limited():
        return (
            jsonify(ok=False, code="rate_limited", error="요청이 너무 많아요. 1분 뒤 다시 시도해 주세요."),
            429,
        )
    data = request.get_json(silent=True) or {}
    text = (data.get("text") or "").strip()
    if not text:
        return jsonify(ok=False, code="no_text", error="붙여넣은 문구가 비어 있어요.")

    raw = html_to_text(text) if "<" in text and ">" in text else text
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    title = lines[0][:120] if lines else ""
    parsed = extract(raw, title)
    if not parsed["fields"]["name"]["value"] and title:
        guess = re.sub(r"[\[\]★☆■●▶·,/|]+", " ", title)
        guess = re.sub(r"\s+", " ", guess).strip()
        parsed["fields"]["name"]["value"] = guess[:40]
        parsed["state"]["name"] = guess[:40]
        parsed["warnings"] = [w for w in parsed["warnings"] if "구역" not in w]
    parsed["state"]["_source"] = "text"
    out = {"ok": True, "source": "text"}
    out.update(parsed)
    return jsonify(out)


@app.post("/api/parse-image")
def parse_image():
    if rate_limited():
        return (
            jsonify(ok=False, code="rate_limited", error="요청이 너무 많아요. 1분 뒤 다시 시도해 주세요."),
            429,
        )
    try:
        images = _read_images_request()
    except OcrError as e:
        return jsonify(ok=False, code=e.code, error=e.message)

    provider = ocr_provider()
    if not provider:
        return jsonify(ok=False, code="ocr_not_configured", error=OCR_MISSING_MSG)

    # 1) 사진 전부를 한 번에 넣어 항목별 JSON을 받는다(모델의 표·열 이해를 그대로 쓴다).
    vision = None
    vision_model = ""
    vision_err = None
    try:
        vision, vision_model = run_vision_json(provider, images)
        if _vision_blank(vision):
            vision = None
    except OcrError as e:
        vision, vision_err = None, e
    except Exception as e:  # noqa: BLE001 — JSON 경로 문제로 전체가 막히지 않게
        vision, vision_err = None, OcrError("사진을 읽지 못했어요.(%s)" % type(e).__name__)

    if vision is not None:
        parsed = state_from_vision(vision)
        parsed["state"]["_source"] = "image"
        out = {
            "ok": True,
            "source": "image",
            "ocr": {
                "provider": provider,
                "model": vision_model,
                "mode": "json",
                "chars": len(parsed.get("source_text") or ""),
                "images": len(images),
                "failed": 0,
            },
            "ocr_text": json.dumps(vision, ensure_ascii=False)[:6000],
            "vision": vision,
            "vision_fallback": "",
        }
        out.update(parsed)
        return jsonify(out)

    # 2) JSON 추출이 실패하면 기존 글자 추출 + 정규식 폴백
    text, model, failures = run_ocr_many(provider, images)
    if failures and len(failures) == len(images):
        err = failures[0][1]
        return jsonify(ok=False, code=err.code, error=err.message)

    if not text.strip():
        return jsonify(
            ok=False,
            code="ocr_empty",
            error="사진에서 글자를 읽지 못했어요. 화면이 잘 보이게 다시 찍어 주세요.",
        )

    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    title = lines[0][:120] if lines else ""
    parsed = extract(text, title)
    parsed["state"]["_source"] = "image"
    if failures:
        parsed["warnings"].append(
            "사진 %d장 중 %d장에서는 글자를 읽지 못했어요. 빠짐없이 확인해 주세요."
            % (len(images), len(failures))
        )
    out = {
        "ok": True,
        "source": "image",
        "ocr": {
            "provider": provider,
            "model": model,
            "chars": len(text),
            "images": len(images),
            "failed": len(failures),
        },
        "ocr_text": text[:6000],
        "vision_fallback": (vision_err.message if vision_err else "결과가 비어 있음"),
    }
    out.update(parsed)
    return jsonify(out)


@app.errorhandler(413)
def too_large(_e):
    return jsonify(
        ok=False,
        code="too_large",
        error="첨부가 너무 커요. 사진을 2~3장씩 나누거나 줄여서 올려 주세요.",
    ), 413


@app.before_request
def access_gate():
    """APP_USERNAME·APP_PASSWORD 가 설정된 경우에만 기본 인증을 요구한다."""
    if request.path == "/api/health":
        return None  # 배포 서비스의 상태 체크는 열어 둔다
    user = os.environ.get("APP_USERNAME") or ""
    password = os.environ.get("APP_PASSWORD") or ""
    if not (user and password):
        return None
    a = request.authorization
    if (
        a
        and hmac.compare_digest((a.username or ""), user)
        and hmac.compare_digest((a.password or ""), password)
    ):
        return None
    if request.path.startswith("/api/"):
        resp = jsonify(ok=False, code="unauthorized", error="접속 비밀번호가 필요합니다.")
        resp.status_code = 401
    else:
        resp = app.response_class("접속 비밀번호가 필요합니다.", status=401)
    resp.headers["WWW-Authenticate"] = 'Basic realm="TUMI Simulator"'
    return resp


@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
    if request.path.startswith("/api/") or request.path == "/":
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=False)

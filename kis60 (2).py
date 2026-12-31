#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
kis60.py  한국투자증권 Open API로 "종가 기준 60거래일 신고가" 목록과
코스닥 20일선(시장 필터)을 계산한다.

- 조회 전용이다. 아래 READ_ONLY_PATHS 에 적힌 시세 조회 주소와 토큰 발급 주소만 부른다.
  주문, 잔고, 계좌 주소는 이 파일에 없다.
- 앱키와 앱시크릿은 처음 실행할 때 이 컴퓨터에서 직접 입력받아
  맥은 키체인, 윈도우는 윈도우 로그인 계정으로 암호화한 파일(사용자 폴더의 .kis60)에 둔다.
  결과 폴더(사용자 폴더의 kis60)에는 앱키가 들어가지 않는다.
- 추가 설치가 필요 없다(파이썬 기본 기능만 사용).

사용법 (윈도우는 python3 대신 python)
  python3 kis60.py            실행 (처음이면 앱키 입력을 묻는다)
  python3 kis60.py --reset    저장한 앱키와 토큰을 지운다
  python3 kis60.py --min-cap 1000   전일 시가총액 1,000억 원 이상만 검사 (빠름)
"""
import argparse
import base64
import csv
import getpass
import hashlib
import io
import json
import os
import shutil
import ssl
import stat
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

VERSION = "1.7 (2026-12-31)"
KST = timezone(timedelta(hours=9))
HOME = os.path.expanduser("~")
OUT_DIR = os.path.join(HOME, "kis60")       # 결과 폴더 (앱키 없음)
PRIV_DIR = os.path.join(HOME, ".kis60")     # 토큰, 종목 목록 임시 보관 (본인만 읽기)
# GitHub 자동 실행처럼 사람이 없는 환경: 앱키는 환경 변수(비밀 값)로 받고, 결과 폴더를 바꿀 수 있다
ENV_MODE = bool(os.environ.get("KIS_APP_KEY"))
if os.environ.get("KIS60_OUT"):
    OUT_DIR = os.path.abspath(os.environ["KIS60_OUT"])
if ENV_MODE:
    import tempfile
    PRIV_DIR = os.path.join(tempfile.gettempdir(), "kis60-private")

API_BASE = "https://openapi.koreainvestment.com:9443"            # 실전 도메인
MASTER_BASE = "https://new.real.download.dws.co.kr/common/master/"  # 종목정보파일

P_TOKEN = "/oauth2/tokenP"
P_DAILY = "/uapi/domestic-stock/v1/quotations/inquire-daily-itemchartprice"   # FHKST03010100
P_INDEX = "/uapi/domestic-stock/v1/quotations/inquire-daily-indexchartprice"  # FHKUP03500100
P_PRICE = "/uapi/domestic-stock/v1/quotations/inquire-price"                  # FHKST01010100
P_PS_TITLE = "/uapi/domestic-stock/v1/quotations/psearch-title"               # HHKST03900300
P_PS_RESULT = "/uapi/domestic-stock/v1/quotations/psearch-result"             # HHKST03900400
P_O_DAILY = "/uapi/overseas-price/v1/quotations/dailyprice"                   # HHDFS76240000 해외 일봉
P_O_DETAIL = "/uapi/overseas-price/v1/quotations/price-detail"                # HHDFS76200200 해외 현재가 상세
P_O_INDEX = "/uapi/overseas-price/v1/quotations/inquire-daily-chartprice"     # FHKST03030100 해외 지수 일봉
P_O_CAP = "/uapi/overseas-stock/v1/ranking/market-cap"                        # HHDFS76350100 해외 시가총액 순위
P_O_AMT = "/uapi/overseas-stock/v1/ranking/trade-pbmn"                        # HHDFS76320010 해외 거래대금 순위
READ_ONLY_PATHS = (P_DAILY, P_INDEX, P_PRICE, P_PS_TITLE, P_PS_RESULT,
                   P_O_DAILY, P_O_DETAIL, P_O_INDEX, P_O_CAP, P_O_AMT)

# 시험용: 내 컴퓨터 안의 가짜 서버로만 바꿀 수 있다 (다른 주소는 무시)
_t = os.environ.get("KIS60_TEST_API", "")
if _t.startswith("http://127.0.0.1:"):
    API_BASE = _t.rstrip("/")
_t = os.environ.get("KIS60_TEST_MASTER", "")
if _t.startswith("http://127.0.0.1:"):
    MASTER_BASE = _t if _t.endswith("/") else _t + "/"
TEST_MODE = API_BASE.startswith("http://127.0.0.1:")

# ---------------------------------------------------------------------------
# 종목정보파일(kospi_code.mst, kosdaq_code.mst) 뒷부분 항목 너비와 이름
# 출처: 한국투자증권 공식 저장소 open-trading-api/stocks_info
# ---------------------------------------------------------------------------
KOSPI_W = [2, 1, 4, 4, 4, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
           1, 1, 1, 1, 1, 1, 9, 5, 5, 1, 1, 1, 2, 1, 1, 1, 2, 2, 2, 3, 1, 3, 12, 12, 8,
           15, 21, 2, 7, 1, 1, 1, 1, 1, 9, 9, 9, 5, 9, 8, 9, 3, 1, 1, 1]
KOSPI_N = ["그룹코드", "시가총액규모", "지수업종대분류", "지수업종중분류", "지수업종소분류",
           "제조업", "저유동성", "지배구조지수종목", "KOSPI200섹터업종", "KOSPI100",
           "KOSPI50", "KRX", "ETP", "ELW발행", "KRX100",
           "KRX자동차", "KRX반도체", "KRX바이오", "KRX은행", "SPAC",
           "KRX에너지화학", "KRX철강", "단기과열", "KRX미디어통신", "KRX건설",
           "Non1", "KRX증권", "KRX선박", "KRX섹터_보험", "KRX섹터_운송",
           "SRI", "기준가", "매매수량단위", "시간외수량단위", "거래정지",
           "정리매매", "관리종목", "시장경고", "경고예고", "불성실공시",
           "우회상장", "락구분", "액면변경", "증자구분", "증거금비율",
           "신용가능", "신용기간", "전일거래량", "액면가", "상장일자",
           "상장주수", "자본금", "결산월", "공모가", "우선주",
           "공매도과열", "이상급등", "KRX300", "KOSPI", "매출액",
           "영업이익", "경상이익", "당기순이익", "ROE", "기준년월",
           "시가총액", "그룹사코드", "회사신용한도초과", "담보대출가능", "대주가능"]
KOSDAQ_W = [2, 1, 4, 4, 4, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1, 1,
            1, 9, 5, 5, 1, 1, 1, 2, 1, 1, 1, 2, 2, 2, 3, 1, 3, 12, 12, 8, 15, 21, 2, 7,
            1, 1, 1, 1, 9, 9, 9, 5, 9, 8, 9, 3, 1, 1, 1]
KOSDAQ_N = ["그룹코드", "시가총액규모", "지수업종대분류", "지수업종중분류", "지수업종소분류",
            "벤처기업", "저유동성", "KRX", "ETP", "KRX100",
            "KRX자동차", "KRX반도체", "KRX바이오", "KRX은행", "SPAC",
            "KRX에너지화학", "KRX철강", "단기과열", "KRX미디어통신", "KRX건설",
            "투자주의환기", "KRX증권", "KRX선박", "KRX섹터_보험", "KRX섹터_운송",
            "KOSDAQ150", "기준가", "매매수량단위", "시간외수량단위", "거래정지",
            "정리매매", "관리종목", "시장경고", "경고예고", "불성실공시",
            "우회상장", "락구분", "액면변경", "증자구분", "증거금비율",
            "신용가능", "신용기간", "전일거래량", "액면가", "상장일자",
            "상장주수", "자본금", "결산월", "공모가", "우선주",
            "공매도과열", "이상급등", "KRX300", "매출액", "영업이익",
            "경상이익", "당기순이익", "ROE", "기준년월", "시가총액",
            "그룹사코드", "회사신용한도초과", "담보대출가능", "대주가능"]
assert len(KOSPI_W) == len(KOSPI_N) == 70 and sum(KOSPI_W) == 227
assert len(KOSDAQ_W) == len(KOSDAQ_N) == 64 and sum(KOSDAQ_W) == 221

KRX_TAGS = [("KRX자동차", "자동차"), ("KRX반도체", "반도체"), ("KRX바이오", "바이오"),
            ("KRX은행", "은행"), ("KRX에너지화학", "에너지화학"), ("KRX철강", "철강"),
            ("KRX미디어통신", "미디어통신"), ("KRX건설", "건설"), ("KRX증권", "증권"),
            ("KRX선박", "선박"), ("KRX섹터_보험", "보험"), ("KRX섹터_운송", "운송")]
WARN_NAME = {"01": "투자주의", "02": "투자경고", "03": "투자위험"}


class Stop(Exception):
    """사용자에게 보여 주고 끝낼 오류."""


def now_kst():
    return datetime.now(KST)


def num(x):
    try:
        return float(str(x).replace(",", "").strip() or 0)
    except (TypeError, ValueError):
        return 0.0


# ---------------------------------------------------------------------------
# 통신
# ---------------------------------------------------------------------------
def _ssl_context():
    try:
        import certifi  # 있으면 사용
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


SSL_CTX = _ssl_context()


def http(method, url, headers=None, body=None, timeout=20):
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except urllib.error.URLError as e:
        if isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError):
            raise Stop("보안 인증서 확인에 실패했습니다. python.org에서 받은 파이썬이라면 "
                       "'응용 프로그램 > Python 3.x' 폴더의 Install Certificates.command 를 "
                       "한 번 실행한 뒤 다시 해 보십시오.")
        raise


class Limiter:
    """호출 간격 조절. 한투가 '초당 거래건수 초과'를 돌려주면 간격을 넓히고,
    한동안 문제가 없으면 조금씩 원래 간격으로 돌아온다."""

    def __init__(self, interval):
        self.base = interval
        self.interval = interval
        self.lock = threading.Lock()
        self.next = 0.0
        self.good = 0

    def wait(self):
        with self.lock:
            now = time.monotonic()
            t = max(now, self.next)
            self.next = t + self.interval
        if t > now:
            time.sleep(t - now)

    def slow_down(self):
        with self.lock:
            self.interval = min(self.interval * 1.4, 0.6)
            self.next = time.monotonic() + 1.0
            self.good = 0

    def ok(self):
        with self.lock:
            self.good += 1
            if self.good >= 150 and self.interval > self.base:
                self.interval = max(self.base, self.interval * 0.85)
                self.good = 0


class Session:
    def __init__(self, appkey, appsecret, htsid=""):
        self.appkey = appkey
        self.appsecret = appsecret
        self.htsid = htsid
        self.token = ""
        self.limiter = Limiter(0.07)
        self.calls = 0
        self.slowed = 0
        self.abort = None            # 한 번 크게 실패하면 남은 호출을 바로 멈춘다
        self._tok_lock = threading.Lock()

    # --- 토큰 (하루 유효, 발급 때마다 알림톡이 오므로 저장해 두고 다시 쓴다) ---
    def _token_file(self):
        return os.path.join(PRIV_DIR, "token.json")

    def _key_id(self):
        return hashlib.sha256(self.appkey.encode()).hexdigest()[:12]

    def ensure_token(self, force=False):
        with self._tok_lock:
            if not force:
                if self.token:
                    return
                try:
                    t = read_private(self._token_file())
                    if (t.get("key_id") == self._key_id() and t.get("base") == API_BASE
                            and t.get("expires", 0) - time.time() > 1800):
                        self.token = t["token"]
                        return
                except Exception:
                    pass
            body = json.dumps({"grant_type": "client_credentials",
                               "appkey": self.appkey, "appsecret": self.appsecret}).encode()
            try:
                status, raw = http("POST", API_BASE + P_TOKEN,
                                   {"content-type": "application/json; charset=utf-8"}, body)
            except (urllib.error.URLError, OSError) as e:
                raise Stop("한투 서버에 연결하지 못했습니다(인터넷 연결 확인): %s" % type(e).__name__)
            try:
                d = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                d = {}
            if status != 200 or not d.get("access_token"):
                code = d.get("error_code") or d.get("msg_cd") or str(status)
                msg = d.get("error_description") or d.get("msg1") or ""
                hint = ""
                if code == "EGW00133":
                    hint = " (토큰은 1분에 한 번만 발급됩니다. 1분 뒤 다시 실행하십시오.)"
                elif code in ("EGW00103", "EGW00105", "EGW00101", "EGW00102"):
                    hint = " (앱키 또는 앱시크릿이 맞지 않습니다. --reset 으로 다시 입력하십시오.)"
                raise Stop("토큰 발급 실패 [%s] %s%s" % (code, msg, hint))
            self.token = d["access_token"]
            exp = time.time() + float(d.get("expires_in") or 80000)
            s = d.get("access_token_token_expired")
            if s:
                try:
                    exp = datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=KST).timestamp()
                except ValueError:
                    pass
            private_dir()
            write_private(self._token_file(), json.dumps(
                {"token": self.token, "expires": exp, "key_id": self._key_id(), "base": API_BASE}))

    def get(self, path, tr_id, params, tries=7):
        if path not in READ_ONLY_PATHS:
            raise Stop("허용하지 않은 주소입니다: " + path)
        if self.abort:
            raise Stop(self.abort)
        try:
            self.ensure_token()
        except Stop as e:
            self.abort = str(e)
            raise
        url = API_BASE + path + "?" + urllib.parse.urlencode(params)
        renewed = False
        last = "응답 없음"
        for attempt in range(tries):
            self.limiter.wait()
            headers = {"content-type": "application/json; charset=utf-8",
                       "authorization": "Bearer " + self.token,
                       "appkey": self.appkey, "appsecret": self.appsecret,
                       "tr_id": tr_id, "custtype": "P"}
            try:
                status, raw = http("GET", url, headers)
            except Stop:
                raise
            except (urllib.error.URLError, OSError) as e:
                last = type(e).__name__
                if self.abort:
                    raise Stop(self.abort)
                time.sleep(1.0 + attempt)
                continue
            self.calls += 1
            try:
                d = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                last = "HTTP %s" % status
                time.sleep(0.5 + attempt)
                continue
            code = d.get("msg_cd", "")
            if code == "EGW00201":               # 초당 거래건수 초과
                self.slowed += 1
                self.limiter.slow_down()
                time.sleep(1.0)
                last = "초당 거래건수 초과"
                continue
            if code in ("EGW00123", "EGW00121") and not renewed:   # 토큰 만료·무효
                renewed = True
                self.token = ""
                try:
                    self.ensure_token(force=True)
                except Stop as e:
                    self.abort = str(e)
                    raise
                continue
            if status >= 500 and d.get("rt_cd") is None:
                last = "HTTP %s" % status
                time.sleep(1.0 + attempt)
                continue
            self.limiter.ok()
            return d
        self.abort = "한투 서버 응답을 받지 못했습니다(%s). 잠시 뒤 다시 실행하십시오." % last
        raise Stop(self.abort)


# ---------------------------------------------------------------------------
# 앱키 보관 (맥: 키체인 / 그 밖: 홈 폴더 숨김 파일)
# ---------------------------------------------------------------------------
def private_dir():
    os.makedirs(PRIV_DIR, exist_ok=True)
    try:
        os.chmod(PRIV_DIR, stat.S_IRWXU)
    except OSError:
        pass


SEAL_PREFIX = "DPAPI1:"


def _dpapi(data, protect):
    """윈도우 DPAPI. 지금 로그인한 윈도우 계정으로만 풀 수 있게 암호화한다."""
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    src = BLOB(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    dst = BLOB()
    crypt32 = ctypes.windll.crypt32
    fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, 0, ctypes.byref(dst)):
        raise OSError("DPAPI 실패")
    try:
        return ctypes.string_at(dst.pbData, dst.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.cast(dst.pbData, ctypes.c_void_p))


def seal(text):
    if sys.platform == "win32":
        try:
            return SEAL_PREFIX + base64.b64encode(_dpapi(text.encode("utf-8"), True)).decode("ascii")
        except Exception:
            pass
    return text


def unseal(text):
    if text.startswith(SEAL_PREFIX):
        return _dpapi(base64.b64decode(text[len(SEAL_PREFIX):]), False).decode("utf-8")
    return text


def write_private(path, text):
    private_dir()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(seal(text))
    try:
        os.chmod(path, stat.S_IRUSR | stat.S_IWUSR)
    except OSError:
        pass


def read_private(path):
    with open(path, encoding="utf-8") as f:
        return json.loads(unseal(f.read()))


USE_KEYCHAIN = sys.platform == "darwin" and not TEST_MODE and shutil.which("security")
KC_ACCOUNT = os.environ.get("USER") or "kis60"
CRED_NAMES = ("appkey", "appsecret", "htsid")


def _kc(args, value=None):
    cmd = ["security"] + args
    if value is not None:
        cmd += ["-w", value]
    try:
        r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           universal_newlines=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def cred_file():
    return os.path.join(PRIV_DIR, "config.json")


def load_credentials():
    if ENV_MODE:
        return {"appkey": os.environ.get("KIS_APP_KEY", "").strip(),
                "appsecret": os.environ.get("KIS_APP_SECRET", "").strip(),
                "htsid": os.environ.get("KIS_HTS_ID", "").strip()} \
            if os.environ.get("KIS_APP_SECRET") else None
    c = {}
    if USE_KEYCHAIN:
        for n in CRED_NAMES:
            v = _kc(["find-generic-password", "-a", KC_ACCOUNT, "-s", "kis60-" + n, "-w"])
            if v:
                c[n] = v
    if not c.get("appkey"):
        try:
            c = read_private(cred_file())
        except Exception:
            c = {}
    return c if c.get("appkey") and c.get("appsecret") else None


def save_credentials(c):
    if USE_KEYCHAIN:
        ok = True
        for n in CRED_NAMES:
            if c.get(n):
                r = _kc(["add-generic-password", "-a", KC_ACCOUNT, "-s", "kis60-" + n, "-U"], c[n])
                ok = ok and r is not None
        if ok:
            return "맥 키체인"
    write_private(cred_file(), json.dumps(c))
    try:
        with open(cred_file(), encoding="utf-8") as f:
            sealed = f.read(len(SEAL_PREFIX)) == SEAL_PREFIX
    except OSError:
        sealed = False
    return ("윈도우 계정으로 암호화한 파일 (%s)" if sealed else "%s") % cred_file()


def reset_credentials():
    if USE_KEYCHAIN:
        for n in CRED_NAMES:
            _kc(["delete-generic-password", "-a", KC_ACCOUNT, "-s", "kis60-" + n])
    for p in (cred_file(), os.path.join(PRIV_DIR, "token.json")):
        try:
            os.remove(p)
        except OSError:
            pass


def ask_credentials():
    if not sys.stdin.isatty():
        raise Stop("앱키가 없습니다. 내 컴퓨터라면 터미널에서 직접 한 번 실행해 입력하고, "
                   "GitHub라면 비밀 값 KIS_APP_KEY 와 KIS_APP_SECRET 을 등록하십시오.")
    print()
    print("처음 실행입니다. 한투 KIS Developers에서 발급받은 '실전투자' 앱키를 입력합니다.")
    print("입력한 값은 이 컴퓨터에만 저장되고 화면에 보이지 않습니다. 붙여넣고 Enter를 누르십시오.")
    if sys.platform == "win32":
        print("(붙여넣기: 창 안에서 마우스 오른쪽 버튼 또는 Ctrl+V. 아무 글자도 안 보이는 것이 정상입니다.)")
    appkey = getpass.getpass("  앱키(App Key): ").strip()
    appsecret = getpass.getpass("  앱시크릿(App Secret): ").strip()
    if len(appkey) < 20 or len(appsecret) < 40:
        raise Stop("앱키 또는 앱시크릿 길이가 너무 짧습니다. 다시 실행해 붙여넣으십시오.")
    print("HTS ID는 한투 조건검색 결과와 대조할 때만 씁니다. 건너뛰려면 그냥 Enter.")
    htsid = input("  HTS ID(선택): ").strip()
    return {"appkey": appkey, "appsecret": appsecret, "htsid": htsid}


# ---------------------------------------------------------------------------
# 종목 목록 (한투 종목정보파일)
# ---------------------------------------------------------------------------
def parse_master(raw, widths, names, market):
    text = raw.decode("cp949", "replace")
    tail_len = sum(widths)
    out = []
    for line in text.split("\n"):
        line = line.rstrip("\r")
        if len(line) < tail_len + 22:
            continue
        head, tail = line[:-tail_len], line[-tail_len:]
        f = {}
        pos = 0
        for w, n in zip(widths, names):
            f[n] = tail[pos:pos + w].strip()
            pos += w
        out.append({
            "code": head[0:9].strip(), "name": head[21:].strip(), "market": market,
            "grp": f["그룹코드"], "pref": f["우선주"], "spac": f["SPAC"], "etp": f["ETP"],
            "halt": f["거래정지"], "liq": f["정리매매"], "admin": f["관리종목"],
            "warn": f["시장경고"], "listed": f["상장일자"], "cap_prev": num(f["시가총액"]),
            "tags": [t for k, t in KRX_TAGS if f.get(k) == "Y"],
        })
    return out


def load_master():
    """코스피·코스닥 종목 목록. 내려받기에 실패하면 마지막으로 받아 둔 것을 쓴다."""
    private_dir()
    stocks, notes = [], []
    for fname, widths, names, market in (("kospi_code.mst", KOSPI_W, KOSPI_N, "코스피"),
                                         ("kosdaq_code.mst", KOSDAQ_W, KOSDAQ_N, "코스닥")):
        cache = os.path.join(PRIV_DIR, fname)
        raw = None
        try:
            status, body = http("GET", MASTER_BASE + fname + ".zip", timeout=40)
            if status == 200:
                with zipfile.ZipFile(io.BytesIO(body)) as z:
                    raw = z.read(z.namelist()[0])
                with open(cache, "wb") as f:
                    f.write(raw)
        except Stop:
            raise
        except Exception:
            raw = None
        if raw is None:
            try:
                with open(cache, "rb") as f:
                    raw = f.read()
                age = (time.time() - os.path.getmtime(cache)) / 86400
                notes.append("%s 종목 목록을 새로 받지 못해 %.0f일 전에 받은 것을 썼습니다." % (market, age))
            except OSError:
                raise Stop("%s 종목 목록 파일을 내려받지 못했습니다. 인터넷 연결을 확인하십시오." % market)
        rows = parse_master(raw, widths, names, market)
        good = sum(1 for r in rows if len(r["listed"]) == 8 and r["listed"][:2] in ("19", "20")
                   and r["listed"].isdigit() and len(r["grp"]) == 2 and r["grp"].isalpha())
        if len(rows) < 300 or good < 0.9 * len(rows):
            raise Stop("%s 종목 목록 파일 형식이 예상과 다릅니다(%d줄 중 정상 %d줄). 한투 파일 형식이 "
                       "바뀌었을 수 있으니 이 문구를 Claude에게 알려 주십시오." % (market, len(rows), good))
        stocks += rows
    sam = [r for r in stocks if r["code"] == "005930"]
    if not sam or "삼성전자" not in sam[0]["name"] or sam[0]["grp"] != "ST":
        raise Stop("종목 목록에서 삼성전자(005930)를 확인하지 못했습니다. 파일 형식이 바뀌었을 수 있습니다.")
    return stocks, notes


def split_universe(stocks, min_cap):
    """알렉스 기준 제외 대상을 걸러 낸다. (우선주, 스팩, ETF·ETN·리츠 등, 거래정지·정리매매)"""
    keep, excluded = [], {}

    def drop(reason):
        excluded[reason] = excluded.get(reason, 0) + 1

    for s in stocks:
        if s["grp"] not in ("ST", "FS", "DR"):
            drop("ETF·ETN·리츠 등 주식이 아닌 것")
        elif s["etp"] not in ("", "0"):
            drop("ETF·ETN·리츠 등 주식이 아닌 것")
        elif s["spac"] == "Y" or "스팩" in s["name"]:
            drop("스팩")
        elif s["pref"] not in ("", "0"):
            drop("우선주")
        elif s["halt"] == "Y" or s["liq"] == "Y":
            drop("거래정지·정리매매")
        elif min_cap and s["cap_prev"] < min_cap:
            drop("전일 시가총액 %s억 원 미만(설정)" % format(int(min_cap), ","))
        else:
            keep.append(s)
    return keep, excluded


# ---------------------------------------------------------------------------
# 시세 조회와 계산
# ---------------------------------------------------------------------------
def fetch_index(sess, code, today):
    """업종 지수 일봉. 한 번에 받는 줄 수가 적을 수 있어 날짜 구간을 나눠 80거래일 이상 모은다."""
    rows, name = {}, ""
    end = today
    for _ in range(6):
        start = end - timedelta(days=60)
        d = sess.get(P_INDEX, "FHKUP03500100", {
            "FID_COND_MRKT_DIV_CODE": "U", "FID_INPUT_ISCD": code,
            "FID_INPUT_DATE_1": start.strftime("%Y%m%d"),
            "FID_INPUT_DATE_2": end.strftime("%Y%m%d"), "FID_PERIOD_DIV_CODE": "D"})
        if d.get("rt_cd") != "0":
            raise Stop("지수 조회 실패 [%s] %s" % (d.get("msg_cd"), d.get("msg1")))
        o1 = d.get("output1") or {}
        if isinstance(o1, list):
            o1 = o1[0] if o1 else {}
        name = name or o1.get("hts_kor_isnm", "")
        got = [r for r in (d.get("output2") or []) if r.get("stck_bsop_date") and num(r.get("bstp_nmix_prpr")) > 0]
        for r in got:
            rows[r["stck_bsop_date"]] = num(r["bstp_nmix_prpr"])
        if len(rows) >= 80:
            break
        if got:
            oldest = min(r["stck_bsop_date"] for r in got)
            end = datetime.strptime(oldest, "%Y%m%d").replace(tzinfo=KST) - timedelta(days=1)
        else:
            end = start - timedelta(days=1)
    series = sorted(rows.items())
    if len(series) < 20:
        raise Stop("지수 일봉을 20거래일치 이상 받지 못했습니다.")
    return name, series


def index_status(name, series):
    closes = [c for _, c in series]
    sma20 = sum(closes[-20:]) / 20
    sma60 = sum(closes[-60:]) / 60 if len(closes) >= 60 else None
    days = 0     # 20일선 위(또는 아래)에 연속으로 머문 거래일 수
    side = closes[-1] > sma20
    i = len(closes)
    while i >= 20:
        m = sum(closes[i - 20:i]) / 20
        if (closes[i - 1] > m) != side:
            break
        days += 1
        i -= 1
    return {"name": name, "date": series[-1][0], "close": closes[-1],
            "prev_close": closes[-2], "change_pct": (closes[-1] / closes[-2] - 1) * 100,
            "sma20": sma20, "sma60": sma60, "above20": side,
            "gap20_pct": (closes[-1] / sma20 - 1) * 100, "days_same_side": days,
            "above60": (closes[-1] > sma60) if sma60 else None}


def fetch_daily(sess, code, d1, d2):
    d = sess.get(P_DAILY, "FHKST03010100", {
        "FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": code,
        "FID_INPUT_DATE_1": d1, "FID_INPUT_DATE_2": d2,
        "FID_PERIOD_DIV_CODE": "D", "FID_ORG_ADJ_PRC": "0"})
    if d.get("rt_cd") != "0":
        return None, {}
    rows = []
    for r in d.get("output2") or []:
        day, close = r.get("stck_bsop_date"), num(r.get("stck_clpr"))
        if day and close > 0:
            rows.append((day, close, num(r.get("acml_vol")), num(r.get("acml_tr_pbmn")),
                         num(r.get("stck_oprc")) or close, num(r.get("stck_hgpr")) or close,
                         num(r.get("stck_lwpr")) or close))
    rows.sort()
    o1 = d.get("output1") or {}
    if isinstance(o1, list):
        o1 = o1[0] if o1 else {}
    return rows, o1


def analyze(rows, asof, bars=60):
    """rows: (일자, 종가, 거래량, 거래대금) 오래된 날부터. 오늘 거래가 없으면 None."""
    if not rows or rows[-1][0] != asof or rows[-1][2] <= 0:
        return None
    c = [r[1] for r in rows]
    n = len(c)
    res = {"bars": n, "close": c[-1], "kind": "none"}
    if n >= 2:
        res["change_pct"] = (c[-1] / c[-2] - 1) * 100

    def is_high(i):          # i번째 날 종가가 직전 (bars-1)거래일 종가보다 모두 높은가
        return c[i] > max(c[i - bars + 1:i])

    if n < bars:
        if n >= 2 and c[-1] > max(c[:-1]):
            res["kind"] = "short_history"      # 받은 일봉이 60거래일 미만 (신규 상장 등)
    elif is_high(n - 1):
        res["kind"] = "newhigh"
        streak, i = 0, n - 1
        while i >= bars - 1 and is_high(i):
            streak += 1
            i -= 1
        res["streak"] = streak
        res["streak_capped"] = i < bars - 1          # 받은 일봉 범위 안에서 계속 신고가였음
        res["count20"] = sum(1 for j in range(max(bars - 1, n - 20), n) if is_high(j))
        res["first_breakout"] = res["count20"] == 1
        res["tie_prev_high"] = False
    elif c[-1] == max(c[-bars:-1]):
        res["tie_prev_high"] = True                 # 직전 최고 종가와 같음(신고가 아님으로 처리)
    amt = rows[-1][3]
    res["amount"] = amt
    prev = [r[3] for r in rows[-21:-1]]
    if prev:
        avg = sum(prev) / len(prev)
        res["amount_avg20"] = avg
        res["amount_ratio"] = (amt / avg) if avg > 0 else None
    for k, back in (("ret5", 5), ("ret15", 15), ("ret20", 20), ("ret60", 59)):
        if n > back:
            res[k] = (c[-1] / c[-1 - back] - 1) * 100
    if n >= 20:
        res["sma20"] = sum(c[-20:]) / 20
        res["above_sma20"] = c[-1] > res["sma20"]
    res["high_all_window"] = c[-1] >= max(c)        # 받은 일봉(약 95거래일) 전체에서 최고 종가
    return res


def fetch_long(sess, code, rows, pages=2):
    """신고가 종목만 일봉을 더 길게 받는다 (약 280거래일). rows: 이미 받은 최근 일봉."""
    allrows = {r[0]: r for r in rows}
    for _ in range(pages):
        oldest = min(allrows)
        end = datetime.strptime(oldest, "%Y%m%d") - timedelta(days=1)
        start = end - timedelta(days=140)
        more, _o = fetch_daily(sess, code, start.strftime("%Y%m%d"), end.strftime("%Y%m%d"))
        if not more:
            break
        for r in more:
            allrows.setdefault(r[0], r)
    return [allrows[k] for k in sorted(allrows)]


def chart_check(rows, idx, bars=60):
    """차트 점검. rows: (일자, 종가, 거래량, 거래대금, 시가, 고가, 저가) 오래된 날부터, 마지막이 기준일.
    idx: {일자: 지수 종가}. 숫자 기준은 이 프로그램이 정한 것이며 알렉스 자료의 숫자가 아니다."""
    c = [r[1] for r in rows]
    n = len(c)
    out = {"bars_long": n}
    warns = []

    def sma(k, end=None):
        end = n if end is None else end
        return sum(c[end - k:end]) / k if end >= k else None

    # 1) 이동평균선
    m20, m60, m120 = sma(20), sma(60), sma(120)
    out["sma20"], out["sma60"], out["sma120"] = m20, m60, m120
    if m20 and m60:
        out["aligned"] = c[-1] > m20 > m60 and (m120 is None or m60 > m120)
        p20, p60 = sma(20, n - 5), sma(60, n - 10)
        out["sma20_up"] = (m20 > p20) if p20 else None
        out["sma60_up"] = (m60 > p60) if p60 else None
        out["gap20_pct"] = (c[-1] / m20 - 1) * 100
    # 2) 저점이 높아지는가 (최근 20거래일 저점 > 그 앞 20거래일 저점)
    if n >= 40:
        out["higher_low"] = min(c[-20:]) > min(c[-40:-20])
    # 3) 최근 60거래일에서 가장 깊었던 눌림 (종가 기준, 직전 고점 대비)
    peak, worst = c[max(0, n - bars)], 0.0
    for x in c[max(0, n - bars):]:
        peak = max(peak, x)
        worst = min(worst, x / peak - 1)
    out["pullback_pct"] = worst * 100

    # 4) 돌파 자리: 신고가였던 날들을 찾아 얼마나 쉬다 나왔는지, 몇 번째 돌파인지
    def is_high(i):
        return i >= bars - 1 and c[i] > max(c[i - bars + 1:i])

    highs = [i for i in range(bars - 1, n) if is_high(i)]
    REST = 15                      # 15거래일 이상 신고가가 없다가 나온 신고가를 새 돌파로 센다
    starts = [h for k, h in enumerate(highs) if k == 0 or h - highs[k - 1] > REST]
    look = [h for h in starts if h >= n - 250]
    out["breakout_no"] = len(look)                  # 최근 약 1년 안에서 몇 번째 돌파인가
    out["breakout_window_full"] = n >= 250 + bars
    if starts:
        cur = starts[-1]
        prev = [h for h in highs if h < cur]
        out["rest_days"] = (cur - prev[-1] - 1) if prev else None     # 돌파 전 쉬어 간 거래일
        out["days_since_breakout"] = n - 1 - cur
        out["gain_since_breakout_pct"] = (c[-1] / c[cur - 1] - 1) * 100 if cur >= 1 else None
    # 5) 신고가 등급 (종가 기준)
    if n >= 250:
        out["high_52w_close"] = c[-1] > max(c[-250:-1])
    out["high_all_long"] = c[-1] >= max(c)          # 받은 기간 전체(약 280거래일) 최고 종가

    # 6) 거래대금: 최근 20거래일에서 오른 날과 내린 날
    up, dn = [], []
    for i in range(max(1, n - 20), n):
        (up if c[i] > c[i - 1] else dn).append(rows[i][3])
    if up and dn and sum(dn) > 0:
        out["updown_amt_ratio"] = (sum(up) / len(up)) / (sum(dn) / len(dn))

    # 7) 경고 봉
    d, cl, _v, amt, op, hi, lo = rows[-1][:7]
    if n >= 2:
        chg = cl / c[-2] - 1
        if hi > lo and (hi - lo) / c[-2] >= 0.03 and (hi - cl) / (hi - lo) >= 0.5:
            warns.append("윗꼬리 김")
        if op >= rows[-2][5] * 1.03:
            warns.append("갭 상승 %.0f%%" % ((op / c[-2] - 1) * 100))
        gains = [c[i] / c[i - 1] - 1 for i in range(max(1, n - bars), n)]
        if chg >= 0.10 and chg >= max(gains):
            warns.append("60일 중 최대 일간 상승")
    avg20 = sum(r[3] for r in rows[-21:-1]) / max(1, len(rows[-21:-1]))
    for r in rows[-6:-1]:
        if r[4] > 0 and r[1] <= r[4] * 0.95 and avg20 > 0 and r[3] >= avg20 * 1.5:
            warns.append("최근 5일 안에 거래 실린 장대 음봉")
            break
    if n > 15:
        r15 = (c[-1] / c[-16] - 1) * 100
        if r15 >= 50:
            warns.append("15거래일 +%.0f%%" % r15)
        elif r15 >= 25:
            warns.append("15거래일 +%.0f%% (급등 구간)" % r15)
    if out.get("gap20_pct") is not None and out["gap20_pct"] >= 25:
        warns.append("20일선에서 +%.0f%% 떨어짐" % out["gap20_pct"])
    if out.get("breakout_no", 0) >= 3:
        warns.append("1년 안 %d번째 돌파" % out["breakout_no"])

    # 8) 지수 대비 (같은 시장 지수)
    dates = [r[0] for r in rows]
    if idx:
        for k, back in (("rs20", 20), ("rs60", 59)):
            if n > back and dates[-1] in idx and dates[-1 - back] in idx:
                out[k] = ((c[-1] / c[-1 - back]) - (idx[dates[-1]] / idx[dates[-1 - back]])) * 100
        down = better = 0
        for i in range(max(1, n - 20), n):
            a, b = idx.get(dates[i]), idx.get(dates[i - 1])
            if a and b and a < b:
                down += 1
                if c[i] / c[i - 1] > a / b:
                    better += 1
        out["idx_down_days"], out["idx_down_better"] = down, better

    # 점검표 (6칸)
    table = [
        ("정배열", out.get("aligned")),
        ("20일선 상승", out.get("sma20_up")),
        ("저점 상승", out.get("higher_low")),
        ("오른 날 거래 우위", (out["updown_amt_ratio"] >= 1.0) if out.get("updown_amt_ratio") else None),
        ("지수 대비 강함", (out["rs20"] > 0 and (out["idx_down_days"] == 0 or
                                           out["idx_down_better"] * 2 >= out["idx_down_days"]))
         if out.get("rs20") is not None else None),
        ("경고 봉 없음", not warns),
    ]
    out["table"] = [[k, v] for k, v in table]
    out["pass"] = sum(1 for _k, v in table if v)
    out["total"] = sum(1 for _k, v in table if v is not None)
    out["warns"] = warns
    for k, v in list(out.items()):
        if isinstance(v, float):
            out[k] = round(v, 2)
    return out


# ---------------------------------------------------------------------------
# 해외 (미국·일본·중국·홍콩): 시가총액·거래대금 순위에 든 종목만 일봉을 받아 60거래일 신고가를 본다
# ---------------------------------------------------------------------------
O_MARKETS_ALL = [   # (묶음, 거래소 코드들, 지수 후보 코드, 장 마감 시각(한국 시간, 시·분). None 은 실행 시각에 항상 마감)
    ("미국", ("NAS", "NYS", "AMS"), ("SPX", "COMP"), None),
    ("일본", ("TSE",), ("JP#NI225", "N225"), (15, 40)),
    ("중국", ("SHS", "SZS"), ("SHANG", "CH#SHCOMP", "SSEC"), (16, 10)),
    ("홍콩", ("HKS",), ("HK#HS", "HSI"), (17, 20)),
]
O_MARKETS = O_MARKETS_ALL[:1]      # --us-only 를 주면 미국만 본다. 기본은 미국·일본·중국·홍콩
O_MIN_CAP_KRW = 1e12        # 시가총액 1조 원
O_MIN_AMT_KRW = 5e11        # 하루 거래대금 5천억 원


def o_rank(sess, path, tr_id, excd, extra):
    """순위 조회 첫 쪽. 한 번에 받는 만큼만 본다(전 종목이 아니다)."""
    p = {"EXCD": excd, "VOL_RANG": "0", "KEYB": "", "AUTH": ""}
    p.update(extra)
    d = sess.get(path, tr_id, p)
    if d.get("rt_cd") != "0":
        return [], "%s [%s] %s" % (excd, d.get("msg_cd"), (d.get("msg1") or "").strip())
    return [r for r in (d.get("output2") or []) if r.get("symb")], ""


def o_daily(sess, excd, symb, bymd=""):
    d = sess.get(P_O_DAILY, "HHDFS76240000",
                 {"AUTH": "", "EXCD": excd, "SYMB": symb, "GUBN": "0", "BYMD": bymd, "MODP": "1"})
    if d.get("rt_cd") != "0":
        return None
    rows = []
    for r in d.get("output2") or []:
        day, close = r.get("xymd"), num(r.get("clos"))
        if day and close > 0:
            rows.append((day, close, num(r.get("tvol")), num(r.get("tamt")),
                         num(r.get("open")) or close, num(r.get("high")) or close, num(r.get("low")) or close))
    rows.sort()
    return rows


def o_index(sess, codes, today):
    """해외 지수 일봉. 코드 이름이 확실하지 않아 후보를 차례로 시도한다."""
    for code in codes:
        try:
            rows = {}
            end = today
            for _ in range(3):
                start = end - timedelta(days=95)
                d = sess.get(P_O_INDEX, "FHKST03030100", {
                    "FID_COND_MRKT_DIV_CODE": "N", "FID_INPUT_ISCD": code,
                    "FID_INPUT_DATE_1": start.strftime("%Y%m%d"), "FID_INPUT_DATE_2": end.strftime("%Y%m%d"),
                    "FID_PERIOD_DIV_CODE": "D"})
                if d.get("rt_cd") != "0":
                    break
                got = [(r.get("stck_bsop_date"), num(r.get("ovrs_nmix_prpr"))) for r in (d.get("output2") or [])]
                got = [g for g in got if g[0] and g[1] > 0]
                if not got:
                    break
                rows.update(got)
                end = datetime.strptime(min(g[0] for g in got), "%Y%m%d").replace(tzinfo=KST) - timedelta(days=1)
            ser = sorted(rows.items())
            if len(ser) >= 50:
                c = [x[1] for x in ser]
                m50 = sum(c[-50:]) / 50
                return {"code": code, "date": ser[-1][0], "close": c[-1], "sma50": round(m50, 2),
                        "above50": c[-1] > m50, "gap50_pct": round((c[-1] / m50 - 1) * 100, 2),
                        "change_pct": round((c[-1] / c[-2] - 1) * 100, 2)}, dict(ser)
        except Stop:
            raise
        except Exception:
            continue
    return None, {}


def run_overseas(sess, now, args):
    out = {"version": VERSION, "run_at": now.strftime("%Y-%m-%d %H:%M:%S KST"), "markets": [], "notes": [],
           "rule": "순위(시가총액·거래대금 첫 쪽)에 든 종목만 검사. 종가 기준 60거래일 신고가. "
                   "원화 환산 시총 1조 원·거래대금 5천억 원 이상이면 pass_big."}
    bars = {"_columns": ["일자", "시가", "고가", "저가", "종가", "거래대금(현지 통화)"]}
    today = now.strftime("%Y%m%d")
    for mname, excds, idx_codes, close_kst in (O_MARKETS if getattr(args, "us_only", False) else O_MARKETS_ALL):
        M = {"market": mname, "stocks": [], "errors": []}
        idx, idx_map = o_index(sess, idx_codes, now)
        M["index"] = idx
        if not idx:
            M["errors"].append("지수 일봉을 받지 못함(코드 확인 필요): %s" % ", ".join(idx_codes))
        M["verdict"] = ("투자 가능" if idx["above50"] else "현금") if idx else "확인 못 함"
        uni = {}
        for ex in excds:
            for path, tr, extra, key in ((P_O_CAP, "HHDFS76350100", {}, "cap"),
                                         (P_O_AMT, "HHDFS76320010", {"NDAY": "0", "PRC1": "", "PRC2": ""}, "amt")):
                rows, err = o_rank(sess, path, tr, ex, extra)
                if err:
                    M["errors"].append(err)
                for r in rows:
                    u = uni.setdefault((ex, r["symb"]), {"excd": ex, "symb": r["symb"], "name": (r.get("name") or "").strip(),
                                                         "ename": (r.get("ename") or "").strip(), "src": []})
                    u["src"].append(key)
                    for k in ("tomv", "mcap", "shar", "tamt", "last"):
                        if r.get(k) not in (None, ""):
                            u["rank_" + k] = num(r.get(k))
        M["universe"] = len(uni)
        still_open = bool(close_kst) and (now.hour, now.minute) < close_kst
        lock = threading.Lock()

        def work(u):
            try:
                rows = o_daily(sess, u["excd"], u["symb"])
            except Stop:
                raise
            except Exception:
                rows = None
            if not rows:
                return None
            if still_open and rows[-1][0] == today:
                rows = rows[:-1]                    # 아직 장중인 시장은 오늘 봉을 빼고 전 거래일 종가로 본다
            return (u, rows)

        with ThreadPoolExecutor(max_workers=args.workers) as ex_:
            got = [g for g in ex_.map(work, list(uni.values())) if g]
        if not got:
            M["errors"].append("일봉을 받은 종목이 없음")
            out["markets"].append(M)
            continue
        dates = {}
        for _u, rows in got:
            dates[rows[-1][0]] = dates.get(rows[-1][0], 0) + 1
        asof = max(dates, key=lambda k: (dates[k], k))
        M["asof"], M["checked"], M["intraday_dropped"] = asof, len(got), still_open
        highs = []
        for u, rows in got:
            a = analyze(rows, asof, args.bars)
            if a and a["kind"] == "newhigh":
                a.update(excd=u["excd"], code=u["symb"], name=u["name"], ename=u["ename"], src=u["src"],
                         rank_tomv=u.get("rank_tomv"), rank_shar=u.get("rank_shar"), rank_tamt=u.get("rank_tamt"))
                a["_rows"] = rows
                highs.append(a)

        def detail(r):
            rows0 = r.pop("_rows")
            try:
                d = sess.get(P_O_DETAIL, "HHDFS76200200", {"AUTH": "", "EXCD": r["excd"], "SYMB": r["code"]})
                o = d.get("output") or {}
            except Stop:
                raise
            except Exception:
                o = {}
            fx = num(o.get("t_rate"))
            shar = num(o.get("shar")) or (r.get("rank_shar") or 0)
            r["curr"], r["fx"] = o.get("curr", ""), fx
            r["cap_local"] = (shar * r["close"]) if shar else None       # 상장주식수 × 종가 (현지 통화)
            r["tomv_raw"], r["shar_raw"] = o.get("tomv"), o.get("shar")  # 단위 확인용 원자료
            r["cap_krw"] = (r["cap_local"] * fx) if (r["cap_local"] and fx) else None
            r["amount_krw"] = (r["amount"] * fx) if (r.get("amount") and fx) else None
            r["pass_big"] = bool(r["cap_krw"] and r["amount_krw"] and
                                 r["cap_krw"] >= O_MIN_CAP_KRW and r["amount_krw"] >= O_MIN_AMT_KRW)
            r["h52_today"] = bool(o.get("h52d")) and o.get("h52d") == asof
            long_rows = rows0
            if r["pass_big"]:
                try:
                    for _ in range(2):
                        end = (datetime.strptime(long_rows[0][0], "%Y%m%d") - timedelta(days=1)).strftime("%Y%m%d")
                        more = o_daily(sess, r["excd"], r["code"], end)
                        if not more:
                            break
                        have = {x[0] for x in long_rows}
                        long_rows = sorted([x for x in more if x[0] not in have] + long_rows)
                except Stop:
                    raise
                except Exception:
                    pass
                with lock:
                    bars["%s:%s" % (r["excd"], r["code"])] = {"name": r["name"] or r["ename"], "market": mname,
                        "rows": [[x[0], x[4], x[5], x[6], x[1], x[3]] for x in long_rows][-260:]}
            try:
                r["chart"] = chart_check([x for x in long_rows if x[0] <= asof], idx_map, args.bars)
            except Exception as e:
                r["chart"] = {"error": str(e)[:80]}
            fl = []
            if r.get("first_breakout"):
                fl.append("첫 돌파")
            if r.get("ret15", 0) >= 50:
                fl.append("15거래일 +50% 이상")
            r["flags"] = fl

        with ThreadPoolExecutor(max_workers=args.workers) as ex_:
            list(ex_.map(detail, highs))
        highs.sort(key=lambda r: -(r.get("cap_krw") or 0))
        keep = ("excd", "code", "name", "ename", "curr", "fx", "close", "change_pct", "cap_local", "cap_krw", "amount",
                "amount_krw", "amount_ratio", "streak", "count20", "first_breakout", "ret5", "ret15", "ret20", "ret60",
                "pass_big", "h52_today", "flags", "chart", "src", "tomv_raw", "shar_raw", "rank_tomv", "rank_tamt", "bars")
        M["stocks"] = [{k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items() if k in keep} for r in highs]
        M["newhigh"] = len(highs)
        M["newhigh_big"] = sum(1 for r in highs if r.get("pass_big"))
        out["markets"].append(M)
    out["api_calls"] = sess.calls
    with open(os.path.join(OUT_DIR, "overseas_latest.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    with open(os.path.join(OUT_DIR, "overseas_%s.json" % today), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    if len(bars) > 1:
        with open(os.path.join(OUT_DIR, "bars_overseas_latest.json"), "w", encoding="utf-8") as f:
            json.dump(bars, f, ensure_ascii=False, separators=(",", ":"))
    return out


def overseas_text(out):
    L = ["", "해외 60일 신고가 (한국투자증권 Open API, 순위 첫 쪽에 든 종목만 검사)"]
    for M in out["markets"]:
        i = M.get("index")
        head = "[%s] " % M["market"]
        if i:
            head += "지수 %s %.2f (%+.2f%%) | 50일선 %.2f | %s (%+.2f%%) -> %s" % (
                i["code"], i["close"], i["change_pct"], i["sma50"], "위" if i["above50"] else "아래", i["gap50_pct"], M["verdict"])
        else:
            head += "지수 확인 못 함"
        L.append(head)
        if M.get("asof"):
            L.append("  기준일 %s%s | 검사 %d종목 | 60일 신고가 %d개 | 시총 1조·거래대금 5천억 원 이상 %d개" % (
                M["asof"], " (장중이라 전 거래일 종가)" if M.get("intraday_dropped") else "", M.get("checked", 0),
                M.get("newhigh", 0), M.get("newhigh_big", 0)))
        for r in M.get("stocks", []):
            if not r.get("pass_big"):
                continue
            ch = r.get("chart") or {}
            L.append("  %s %s(%s) | %s %s %+.2f%% | 시총 %s | 거래대금 %s%s | %s일 연속, 20일 중 %s일%s | 차트 %s/%s%s" % (
                r["excd"], r.get("name") or r.get("ename"), r["code"], format(r["close"], ",.2f"), r.get("curr", ""),
                r.get("change_pct") or 0, fmt_eok((r.get("cap_krw") or 0) / 1e8), fmt_eok((r.get("amount_krw") or 0) / 1e8),
                (" (평균의 %.1f배)" % r["amount_ratio"]) if r.get("amount_ratio") else "", r.get("streak"), r.get("count20"),
                (" | " + ", ".join(r["flags"])) if r.get("flags") else "", ch.get("pass", "-"), ch.get("total", "-"),
                (" 경고: " + ", ".join(ch["warns"])) if ch.get("warns") else ""))
        rest = [r for r in M.get("stocks", []) if not r.get("pass_big")]
        if rest:
            L.append("  기준 미달 또는 환산 못 한 신고가 %d개: %s" % (len(rest), ", ".join(
                (r.get("name") or r.get("ename") or r["code"]) for r in rest[:25]) + (" 등" if len(rest) > 25 else "")))
        for e in M.get("errors", []):
            L.append("  참고: " + e)
    L.append("해외는 처음 넣은 기능입니다. 시총·환율 단위는 첫 실행 결과로 확인이 필요합니다. 매수·매도 권유가 아닙니다.")
    return "\n".join(L)


def fmt_eok(x):
    """억 원 단위 숫자를 '1조 2,345억' 꼴로."""
    if x is None:
        return "-"
    x = int(round(x))
    if x >= 10000:
        jo, eok = divmod(x, 10000)
        return "%d조 %s억" % (jo, format(eok, ",")) if eok else "%d조" % jo
    return "%s억" % format(x, ",")


def run(args):
    start_t = time.time()
    now = now_kst()
    os.makedirs(OUT_DIR, exist_ok=True)

    cred = load_credentials()
    if not cred:
        cred = ask_credentials()
        sess = Session(cred["appkey"], cred["appsecret"], cred.get("htsid", ""))
        sess.ensure_token()                      # 맞는 앱키인지 확인한 뒤에만 저장
        where = save_credentials(cred)
        print("앱키를 저장했습니다: %s" % where)
    else:
        sess = Session(cred["appkey"], cred["appsecret"], cred.get("htsid", ""))
        sess.ensure_token()
    notes = []

    # 1) 시장 필터: 코스닥 20일선 (코스피는 참고)
    print("1/5 지수 확인")
    kq_name, kq = fetch_index(sess, "1001", now)
    ks_name, ks = fetch_index(sess, "0001", now)
    if "코스닥" not in kq_name and "KOSDAQ" not in kq_name.upper():
        notes.append("지수 코드 1001의 이름이 '%s'로 왔습니다. 코스닥 지수가 맞는지 확인이 필요합니다." % kq_name)
    kosdaq, kospi = index_status(kq_name or "코스닥", kq), index_status(ks_name or "코스피", ks)
    d2 = now.strftime("%Y%m%d")
    d1 = (now - timedelta(days=140)).strftime("%Y%m%d")
    ref_rows, _ = fetch_daily(sess, "005930", d1, d2)
    if not ref_rows:
        raise Stop("기준 종목(삼성전자) 일봉을 받지 못했습니다. 잠시 뒤 다시 실행하십시오.")
    traded_days = [r[0] for r in ref_rows if r[2] > 0]
    if not traded_days:
        raise Stop("기준 종목(삼성전자)의 거래 기록이 없습니다.")
    asof = traded_days[-1]          # 거래가 있었던 마지막 날 (장 시작 전에는 전 거래일)
    if asof != kosdaq["date"]:
        notes.append("지수의 최신 일자(%s)와 종목의 최신 일자(%s)가 다릅니다. 시장 필터 숫자의 날짜를 확인하십시오."
                     % (kosdaq["date"], asof))
    intraday = (asof == now.strftime("%Y%m%d")) and (now.hour, now.minute) < (15, 40)
    session_label = ("장중 잠정 (%s 기준, 종가 아님)" % now.strftime("%H:%M")) if intraday else "종가 기준"

    # 2) 종목 목록
    print("2/5 종목 목록 받기")
    master, n2 = load_master()
    notes += n2
    universe, excluded = split_universe(master, args.min_cap)
    by_code = {s["code"]: s for s in master}

    # 3) 종목별 일봉 → 60거래일 신고가
    print("3/5 일봉 확인: %d종목 (2~6분 걸립니다)" % len(universe))
    done = [0]
    lock = threading.Lock()
    failed = []

    def work(s):
        try:
            rows, o1 = fetch_daily(sess, s["code"], d1, d2)
        except Stop:
            raise
        except Exception:
            rows, o1 = None, {}
        with lock:
            done[0] += 1
            if done[0] % 300 == 0:
                print("    %d / %d" % (done[0], len(universe)))
        if rows is None:
            failed.append(s["code"])
            return None
        a = analyze([r for r in rows if r[0] <= asof], asof, args.bars)
        if a is None:
            return None
        if a["kind"] == "newhigh":
            a["_rows"] = [r for r in rows if r[0] <= asof]
        a.update(code=s["code"], name=s["name"], market=s["market"], listed=s["listed"],
                 tags=s["tags"], warn=WARN_NAME.get(s["warn"], ""), admin=s["admin"] == "Y",
                 cap=num(o1.get("hts_avls")) or s["cap_prev"])
        if not a.get("amount"):
            a["amount"] = num(o1.get("acml_tr_pbmn"))
        return a

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        results = [r for r in ex.map(work, universe) if r]
    traded = len(results)
    highs = [r for r in results if r["kind"] == "newhigh"]
    shorts = [r for r in results if r["kind"] == "short_history"]
    ties = [r for r in results if r.get("tie_prev_high")]
    if failed:
        notes.append("일봉을 받지 못한 종목 %d개는 검사에서 빠졌습니다." % len(failed))
    if traded < 0.5 * len(universe):
        notes.append("기준일에 거래 기록이 있는 종목이 절반이 안 됩니다(%d/%d). 결과를 그대로 믿지 말고 "
                     "장 마감 뒤 다시 실행하십시오." % (traded, len(universe)))

    # 4) 신고가 종목의 업종명·52주 고가 (현재가 조회)
    print("4/5 업종 확인: %d종목" % (len(highs) + len(shorts)))

    def enrich(r):
        try:
            d = sess.get(P_PRICE, "FHKST01010100",
                         {"FID_COND_MRKT_DIV_CODE": "J", "FID_INPUT_ISCD": r["code"]})
        except Stop:
            raise
        except Exception:
            return
        o = d.get("output") or {}
        r["sector"] = (o.get("bstp_kor_isnm") or "").strip()
        r["w52_high_today"] = bool(o.get("w52_hgpr_date")) and o.get("w52_hgpr_date") == asof
        if num(o.get("hts_avls")):
            r["cap"] = num(o.get("hts_avls"))
        w = WARN_NAME.get(str(o.get("mrkt_warn_cls_code", "")).zfill(2), "")
        if w:
            r["warn"] = w

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        list(ex.map(enrich, highs + shorts))

    # 5) 차트 점검: 신고가 종목만 일봉을 약 280거래일로 늘려 받는다
    print("5/5 차트 점검: %d종목" % len(highs))
    idx_map = {"코스닥": dict(kq), "코스피": dict(ks)}
    BARS.clear()
    BARS["_index"] = {"코스닥": [[d, c] for d, c in kq], "코스피": [[d, c] for d, c in ks]}
    BARS["_columns"] = ["일자", "시가", "고가", "저가", "종가", "거래대금(억)"]

    def chart(r):
        rows0 = r.pop("_rows", None) or []
        try:
            long_rows = fetch_long(sess, r["code"], rows0)
        except Stop:
            raise
        except Exception:
            long_rows = rows0
        if r.get("cap", 0) >= 10000:      # 대형주는 일봉을 저장해 두어 차트를 다시 그리고 판단할 수 있게 한다
            BARS[r["code"]] = {"name": r["name"], "market": r["market"],
                               "rows": [[x[0], x[4], x[5], x[6], x[1], round(x[3] / 1e8, 1)]
                                        for x in long_rows if x[0] <= asof][-260:]}
        try:
            r["chart"] = chart_check([x for x in long_rows if x[0] <= asof], idx_map.get(r["market"]), args.bars)
        except Exception as e:           # 점검 계산이 실패해도 신고가 목록은 그대로 낸다
            r["chart"] = {"error": str(e)[:80]}

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        list(ex.map(chart, highs))
    if any(r.get("chart", {}).get("error") for r in highs):
        notes.append("차트 점검을 계산하지 못한 종목이 %d개 있습니다." %
                     sum(1 for r in highs if r.get("chart", {}).get("error")))

    for r in highs:
        flags = []
        if r.get("first_breakout"):
            flags.append("첫 돌파")
        if r.get("ret15", 0) >= 50:
            flags.append("15거래일 +50% 이상")
        if r.get("warn"):
            flags.append(r["warn"])
        if r.get("admin"):
            flags.append("관리종목")
        r["flags"] = flags
    highs.sort(key=lambda r: -r["cap"])
    shorts.sort(key=lambda r: -r["cap"])
    big = [r for r in highs if r["cap"] >= 10000]

    # 한투 조건검색과 대조 (HTS ID가 있을 때만)
    ps = psearch_check(sess, highs, shorts, ties, by_code, {s["code"] for s in universe}) \
        if (sess.htsid and not args.no_psearch) else {"status": "HTS ID를 입력하지 않아 대조하지 않음"}

    sectors = {}
    for r in highs:
        k = r.get("sector") or "업종 미확인"
        sectors.setdefault(k, []).append(r)
    sector_rows = sorted(sectors.items(), key=lambda kv: (-len(kv[1]), -sum(x["cap"] for x in kv[1])))

    result = {
        "version": VERSION,
        "source": "한국투자증권 Open API (KRX 정규장, 수정주가 일봉). 종목 목록은 한투 종목정보파일.",
        "asof": asof, "run_at": now.strftime("%Y-%m-%d %H:%M:%S KST"),
        "intraday": intraday, "session": session_label, "bars": args.bars,
        "definition": "오늘 종가가 직전 %d거래일의 모든 종가보다 높음(같으면 제외). 보통주만." % (args.bars - 1),
        "market": {"kosdaq": kosdaq, "kospi": kospi,
                   "verdict": "투자 가능" if kosdaq["above20"] else "현금"},
        "counts": {"listed_total": len(master), "checked": len(universe), "traded_today": traded,
                   "newhigh": len(highs), "newhigh_1jo": len(big),
                   "first_breakout": sum(1 for r in highs if r.get("first_breakout")),
                   "streak3plus": sum(1 for r in highs if r.get("streak", 0) >= 3),
                   "short_history": len(shorts), "tie_prev_high": len(ties),
                   "excluded": excluded},
        "sectors": [{"sector": k, "count": len(v), "count_1jo": sum(1 for x in v if x["cap"] >= 10000),
                     "names": [x["name"] for x in v]} for k, v in sector_rows],
        "stocks": [slim(r) for r in highs],
        "short_history": [slim(r) for r in shorts],
        "psearch": ps, "notes": notes,
        "api_calls": sess.calls, "seconds": round(time.time() - start_t),
    }
    write_outputs(result)
    print()
    print(summary_text(result))
    otext = ""
    if not args.no_overseas:
        print()
        print("해외 확인 (미국·일본·중국·홍콩, 몇 분 걸립니다)")
        try:
            otext = overseas_text(run_overseas(sess, now, args))
        except Stop as e:
            otext = "\n해외 확인을 끝내지 못했습니다: %s" % e
        except Exception as e:
            otext = "\n해외 확인 중 오류: %s" % str(e)[:200]
        print(otext)
        try:
            with open(os.path.join(OUT_DIR, "summary_overseas.txt"), "w", encoding="utf-8") as f:
                f.write(otext.strip() + "\n")
        except OSError:
            pass
    print()
    print("저장 위치: %s  (latest.json, newhigh_%s.csv, summary_%s.txt, history.csv)"
          % (OUT_DIR, asof, asof))
    step = os.environ.get("GITHUB_STEP_SUMMARY")      # GitHub 실행 화면에 요약 표시
    if step:
        try:
            with open(step, "a", encoding="utf-8") as f:
                f.write("```\n" + summary_text(result) + "\n" + otext + "\n```\n")
        except OSError:
            pass
    if sys.platform == "darwin":
        print("다음부터는 Finder에서 홈 폴더의 kis60 > run.command 를 두 번 누르면 됩니다.")
    elif sys.platform == "win32":
        print("다음부터는 탐색기에서 위 폴더의 run.bat 을 두 번 누르면 됩니다.")


def slim(r):
    keys = ("code", "name", "market", "sector", "tags", "close", "change_pct", "cap", "amount",
            "amount_avg20", "amount_ratio", "streak", "streak_capped", "count20", "first_breakout",
            "ret5", "ret15", "ret20", "ret60", "above_sma20", "high_all_window", "w52_high_today",
            "warn", "flags", "listed", "bars", "chart")
    out = {}
    for k in keys:
        v = r.get(k)
        if isinstance(v, float):
            v = round(v, 2)
        if k in ("amount", "amount_avg20") and v is not None:
            v = round(v / 1e8, 1)       # 억 원
        out[k] = v
    return out


def psearch_check(sess, highs, shorts, ties, by_code, universe_codes):
    """내 조건검색(예: '60일 신고가 종가 1') 결과와 이 프로그램의 계산을 견준다."""
    try:
        t = sess.get(P_PS_TITLE, "HHKST03900300", {"user_id": sess.htsid})
    except Stop as e:
        return {"status": "조건검색 목록 조회 실패: %s" % e}
    conds = t.get("output2") or []
    if t.get("rt_cd") != "0" or not conds:
        return {"status": "서버에 저장된 조건식이 없습니다(%s). HTS [0110] 조건검색에서 "
                          "'사용자조건 서버저장'을 눌러야 조회됩니다." % (t.get("msg1") or "목록 없음").strip()}
    names = [c.get("condition_nm", "").strip() for c in conds]
    pick = [c for c in conds if "60" in c.get("condition_nm", "") and "신고" in c.get("condition_nm", "")]
    if len(pick) != 1:
        return {"status": "이름에 '60'과 '신고'가 함께 들어간 조건식이 %d개라 대조하지 않았습니다." % len(pick),
                "conditions": names}
    cond = pick[0]
    r = sess.get(P_PS_RESULT, "HHKST03900400", {"user_id": sess.htsid, "seq": cond.get("seq", "")})
    if r.get("msg_cd") == "MCA05918":
        rows = []
    elif r.get("rt_cd") != "0":
        return {"status": "조건검색 결과 조회 실패 [%s] %s" % (r.get("msg_cd"), (r.get("msg1") or "").strip()),
                "condition": cond.get("condition_nm", "").strip()}
    else:
        rows = r.get("output2") or []
    theirs = {x.get("code", "").strip(): x.get("name", "").strip() for x in rows if x.get("code")}
    mine = {x["code"] for x in highs}
    short_codes = {x["code"] for x in shorts}
    tie_codes = {x["code"] for x in ties}
    only_theirs = []
    not_stock = 0
    for code, name in theirs.items():
        if code in mine:
            continue
        if code not in universe_codes:
            not_stock += 1
            continue
        why = "상장 60거래일 미만" if code in short_codes else \
            ("직전 최고 종가와 같음" if code in tie_codes else "이 프로그램 계산으로는 신고가 아님")
        only_theirs.append({"code": code, "name": name, "why": why})
    only_mine = [{"code": x["code"], "name": x["name"]} for x in highs if x["code"] not in theirs]
    return {"status": "대조함", "condition": cond.get("condition_nm", "").strip(),
            "their_count": len(theirs), "capped_100": len(theirs) >= 100,
            "both": len(mine & set(theirs)), "their_not_stock": not_stock,
            "only_theirs": only_theirs, "only_mine": only_mine}


# ---------------------------------------------------------------------------
# 결과 저장과 요약
# ---------------------------------------------------------------------------
BARS = {}      # 시총 1조 원 이상 신고가 종목의 일봉 (bars_latest.json 으로 저장)


def write_outputs(res):
    asof = res["asof"]
    if len(BARS) > 2:
        with open(os.path.join(OUT_DIR, "bars_latest.json"), "w", encoding="utf-8") as f:
            json.dump(dict(BARS, _asof=asof), f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(OUT_DIR, "latest.json"), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, indent=1)
    with open(os.path.join(OUT_DIR, "result_%s.json" % asof), "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False, separators=(",", ":"))
    with open(os.path.join(OUT_DIR, "newhigh_%s.csv" % asof), "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["구분", "종목코드", "종목명", "시장", "업종(한투)", "KRX 섹터", "종가", "등락률(%)",
                    "시가총액(억)", "1조 이상", "거래대금(억)", "20일 평균 거래대금(억)", "평균 대비(배)",
                    "연속 신고가(일)", "최근 20일 중 신고가(일)", "첫 돌파", "5일(%)", "15일(%)", "20일(%)",
                    "60일(%)", "52주 고가 경신(장중)", "주의 표시", "상장일",
                    "차트 점검 통과", "정배열", "20일선 상승", "저점 상승", "오른 날 거래 우위",
                    "지수 대비 강함", "경고 봉 없음", "경고 내용", "60일 최대 눌림(%)", "돌파 전 쉰 날",
                    "돌파 뒤 지난 날", "1년 안 몇 번째 돌파", "52주 신고가(종가)", "지수 대비 20일(%p)",
                    "지수 하락일 수", "그중 덜 빠진 날", "20일선 이격(%)"])
        for kind, rows in (("60일 신고가", res["stocks"]), ("상장 60거래일 미만(제외)", res["short_history"])):
            for r in rows:
                w.writerow([kind, r["code"], r["name"], r["market"], r.get("sector") or "",
                            "·".join(r.get("tags") or []), int(r["close"]), r.get("change_pct"),
                            int(r["cap"]), "Y" if r["cap"] >= 10000 else "", r.get("amount"),
                            r.get("amount_avg20"), r.get("amount_ratio"), r.get("streak"), r.get("count20"),
                            "Y" if r.get("first_breakout") else "", r.get("ret5"), r.get("ret15"),
                            r.get("ret20"), r.get("ret60"), "Y" if r.get("w52_high_today") else "",
                            ", ".join(r.get("flags") or []), r.get("listed")] + chart_cells(r))
    with open(os.path.join(OUT_DIR, "summary_%s.txt" % asof), "w", encoding="utf-8") as f:
        f.write(summary_text(res) + "\n")
    # 날짜별 누적 (같은 날 다시 돌리면 그 날 줄을 바꾼다)
    hpath = os.path.join(OUT_DIR, "history.csv")
    head = ["기준일", "구분", "코스닥", "코스닥 20일선", "20일선 위", "60일 신고가 수", "1조 이상",
            "첫 돌파", "3일 이상 연속", "검사 종목 수"]
    rows = []
    try:
        with open(hpath, encoding="utf-8-sig", newline="") as f:
            rows = [r for r in csv.reader(f)][1:]
    except OSError:
        pass
    k, c = res["market"]["kosdaq"], res["counts"]
    rows = [r for r in rows if r and r[0] != asof]
    rows.append([asof, "장중" if res["intraday"] else "종가", "%.2f" % k["close"], "%.2f" % k["sma20"],
                 "Y" if k["above20"] else "N", c["newhigh"], c["newhigh_1jo"], c["first_breakout"],
                 c["streak3plus"], c["checked"]])
    rows.sort(key=lambda r: r[0])
    with open(hpath, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(head)
        w.writerows(rows)


def _ox(v):
    return "-" if v is None else ("O" if v else "X")


def chart_cells(r):
    ch = r.get("chart") or {}
    if not ch or ch.get("error"):
        return [""] * 17
    t = dict((k, v) for k, v in ch.get("table", []))
    return ["%s/%s" % (ch.get("pass"), ch.get("total"))] + \
        [_ox(t.get(k)) for k in ("정배열", "20일선 상승", "저점 상승", "오른 날 거래 우위", "지수 대비 강함", "경고 봉 없음")] + \
        [", ".join(ch.get("warns") or []), ch.get("pullback_pct"), ch.get("rest_days"),
         ch.get("days_since_breakout"), ch.get("breakout_no"),
         "" if ch.get("high_52w_close") is None else ("Y" if ch["high_52w_close"] else "N"),
         ch.get("rs20"), ch.get("idx_down_days"), ch.get("idx_down_better"), ch.get("gap20_pct")]


def line_chart(r):
    ch = r.get("chart") or {}
    if not ch or ch.get("error"):
        return "      차트 점검: 계산하지 못함"
    t = ch.get("table", [])
    parts = ["차트 %s/%s" % (ch.get("pass"), ch.get("total")),
             " ".join("%s %s" % (k, _ox(v)) for k, v in t[:5])]
    more = ["눌림 최대 %.0f%%" % ch["pullback_pct"]]
    if ch.get("rest_days") is not None:
        more.append("%d일 쉬고 돌파, 돌파 뒤 %d일" % (ch["rest_days"], ch.get("days_since_breakout", 0)))
    if ch.get("breakout_no"):
        more.append("1년 안 %d번째" % ch["breakout_no"])
    if ch.get("high_52w_close") is not None:
        more.append("52주 신고가 %s" % _ox(ch["high_52w_close"]))
    if ch.get("rs20") is not None:
        more.append("지수 대비 20일 %+.0f%%p" % ch["rs20"])
    if ch.get("idx_down_days"):
        more.append("지수 하락 %d일 중 %d일 덜 빠짐" % (ch["idx_down_days"], ch["idx_down_better"]))
    parts.append(", ".join(more))
    parts.append("경고: " + (", ".join(ch["warns"]) if ch.get("warns") else "없음"))
    return "      " + " | ".join(parts)


def line_stock(r):
    amt = fmt_eok(r.get("amount"))
    ratio = (" (평균의 %.1f배)" % r["amount_ratio"]) if r.get("amount_ratio") else ""
    streak = "%s일 연속%s" % (r.get("streak"), "+" if r.get("streak_capped") else "")
    extra = (" | " + ", ".join(r["flags"])) if r.get("flags") else ""
    return "  %s(%s) %s | %s원 %+.2f%% | 시총 %s | 거래대금 %s%s | %s, 20일 중 %s일%s" % (
        r["name"], r["code"], r.get("sector") or "업종 미확인", format(int(r["close"]), ","),
        r.get("change_pct") or 0, fmt_eok(r["cap"]), amt, ratio, streak, r.get("count20"), extra)


def summary_text(res):
    m, c = res["market"], res["counts"]
    kq, ks = m["kosdaq"], m["kospi"]
    d = res["asof"]
    L = []
    L.append("60일 신고가 점검 (한국투자증권 Open API)")
    L.append("기준일 %s-%s-%s, %s. 실행 %s" % (d[:4], d[4:6], d[6:], res["session"], res["run_at"]))
    L.append("")
    L.append("1. 시장 필터")
    L.append("  %s %.2f (%+.2f%%) | 20일선 %.2f | %s (%+.2f%%, %d거래일째) -> %s" % (
        kq["name"], kq["close"], kq["change_pct"], kq["sma20"], "위" if kq["above20"] else "아래",
        kq["gap20_pct"], kq["days_same_side"], m["verdict"]))
    L.append("  %s %.2f (%+.2f%%) | 20일선 %.2f | %s (%+.2f%%) (참고)" % (
        ks["name"], ks["close"], ks["change_pct"], ks["sma20"], "위" if ks["above20"] else "아래",
        ks["gap20_pct"]))
    L.append("")
    L.append("2. 60일 신고가 목록 (%s)" % res["definition"])
    L.append("  전체 %d개 | 시총 1조 원 이상 %d개 | 첫 돌파 %d개 | 3일 이상 연속 %d개" % (
        c["newhigh"], c["newhigh_1jo"], c["first_breakout"], c["streak3plus"]))
    L.append("  검사 %d종목 중 오늘 거래 %d종목" % (c["checked"], c["traded_today"]))
    multi = ["%s %d개%s" % (s["sector"], s["count"],
                             ("(1조 이상 %d)" % s["count_1jo"]) if s["count_1jo"] else "")
             for s in res["sectors"] if s["count"] >= 2]
    L.append("  같은 업종 2개 이상: " + (", ".join(multi) if multi else "없음"))
    L.append("")
    big = [r for r in res["stocks"] if r["cap"] >= 10000]
    L.append("3. 시총 1조 원 이상 (%d개)" % len(big))
    for r in big:
        L.append(line_stock(r))
        L.append(line_chart(r))
    if not big:
        L.append("  없음")
    L.append("  차트 점검 6칸: 정배열(종가>20일선>60일선>120일선), 20일선 상승, 저점 상승(최근 20일 저점>그 앞 20일),")
    L.append("  오른 날 거래 우위, 지수 대비 강함, 경고 봉 없음. 숫자 기준은 이 프로그램이 정한 것입니다.")
    rest = [r for r in res["stocks"] if r["cap"] < 10000]
    L.append("")
    L.append("4. 1조 원 미만 (%d개, 시총 순)" % len(rest))
    L += [line_stock(r) for r in rest[:40]]
    if len(rest) > 40:
        L.append("  그 밖 %d개는 CSV 파일에 있습니다." % (len(rest) - 40))
    L.append("")
    L.append("5. 제외한 것")
    if res["short_history"]:
        L.append("  일봉이 60거래일 미만(신규 상장 등)이고 그 기간 최고 종가: " + ", ".join(
            "%s(%d거래일)" % (r["name"], r["bars"]) for r in res["short_history"]))
    L.append("  검사하지 않음: " + ", ".join("%s %d" % (k, v) for k, v in sorted(c["excluded"].items())))
    if c["tie_prev_high"]:
        L.append("  직전 최고 종가와 같아 신고가로 세지 않은 종목 %d개" % c["tie_prev_high"])
    ps = res["psearch"]
    L.append("")
    L.append("6. 한투 조건검색 대조: " + ps.get("status", ""))
    if ps.get("status") == "대조함":
        L.append("  조건식 '%s' %d개 (주식이 아닌 것·우선주·스팩 %d개 포함) | 양쪽 모두 %d개%s" % (
            ps["condition"], ps["their_count"], ps["their_not_stock"], ps["both"],
            " | 한투 결과가 100건 상한에 걸림" if ps["capped_100"] else ""))
        if ps["only_theirs"]:
            L.append("  한투에만 있음: " + ", ".join("%s(%s)" % (x["name"], x["why"]) for x in ps["only_theirs"]))
        if ps["only_mine"]:
            L.append("  이 프로그램에만 있음: " + ", ".join(x["name"] for x in ps["only_mine"]))
    elif ps.get("conditions"):
        L.append("  서버에 저장된 조건식: " + ", ".join(ps["conditions"]))
    for n in res["notes"]:
        L.append("참고: " + n)
    L.append("")
    L.append("한투 호출 %d회, %d초. 이 목록은 기준에 따른 분류이며 매수·매도 권유가 아닙니다." % (
        res["api_calls"], res["seconds"]))
    return "\n".join(L)


# ---------------------------------------------------------------------------
# 설치 도우미: 결과 폴더에 프로그램을 복사하고, 두 번 눌러 실행하는 파일을 만든다
# ---------------------------------------------------------------------------
def self_install():
    os.makedirs(OUT_DIR, exist_ok=True)
    me = os.path.abspath(__file__)
    target = os.path.join(OUT_DIR, "kis60.py")
    try:
        if os.path.abspath(target) != me:
            shutil.copyfile(me, target)
        if sys.platform == "win32":
            bat = os.path.join(OUT_DIR, "run.bat")
            exe = sys.executable or "python"
            try:
                exe.encode("mbcs")
            except Exception:
                exe = "python"
            text = '@echo off\r\ncd /d "%%~dp0"\r\n"%s" kis60.py\r\necho.\r\npause\r\n' % exe
            with open(bat, "w", encoding="mbcs", newline="") as f:
                f.write(text)
        else:
            cmd = os.path.join(OUT_DIR, "run.command")
            text = ('#!/bin/sh\ncd "$HOME/kis60" || exit 1\n"%s" kis60.py\n'
                    'echo\necho "끝났습니다. 이 창은 닫아도 됩니다."\n' % (sys.executable or "python3"))
            old_text = ""
            if os.path.exists(cmd):
                with open(cmd, encoding="utf-8") as f:
                    old_text = f.read()
            if old_text != text:
                with open(cmd, "w", encoding="utf-8") as f:
                    f.write(text)
            os.chmod(cmd, 0o755)
    except Exception:
        pass


def main():
    ap = argparse.ArgumentParser(description="한투 Open API 60일 신고가 점검 (조회 전용)")
    ap.add_argument("--reset", action="store_true", help="저장한 앱키와 토큰을 지운다")
    ap.add_argument("--min-cap", type=float, default=0, help="전일 시가총액 하한(억 원). 기본은 전 종목")
    ap.add_argument("--bars", type=int, default=60, help="신고가 기간(거래일). 기본 60")
    ap.add_argument("--workers", type=int, default=4, help=argparse.SUPPRESS)
    ap.add_argument("--no-psearch", action="store_true", help="조건검색 대조를 건너뛴다")
    ap.add_argument("--no-overseas", action="store_true", help="해외 확인을 건너뛴다")
    ap.add_argument("--us-only", action="store_true", help="해외는 미국만 본다")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")     # 글자 하나 때문에 멈추지 않게
        except Exception:
            pass
    if args.bars < 5 or args.bars > 90:
        print("--bars 는 5~90 사이여야 합니다.")
        return 2
    if args.reset:
        reset_credentials()
        print("저장한 앱키와 토큰을 지웠습니다.")
        return 0
    if not ENV_MODE and not os.environ.get("KIS60_OUT"):
        self_install()
    try:
        run(args)
    except Stop as e:
        print("\n중단: %s" % e)
        return 1
    except KeyboardInterrupt:
        print("\n사용자가 멈췄습니다.")
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())

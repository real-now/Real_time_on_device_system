"""
Blurking 서버 요청 인증 + 입소자별 키 문서 동기화

앱이 보내는 Firebase 로그인 토큰(ID 토큰)을 확인해서 누가 요청했는지(관리자/보호자) 알아내고,
주소마다 허용 범위를 검사한다. PC 뷰어 같은 도구용으로 고정 API 토큰도 같이 받는다(관리자 권한).

  AUTH_MODE
    "log"     : 확인만 하고 막지 않는다. 막혔어야 할 요청을 터미널에 [인증-기록만] 으로 출력 (기본값)
    "enforce" : 토큰이 없거나 권한이 없으면 401/403 으로 막는다
    "off"     : 인증을 전혀 하지 않는다

  주소별 권한
    /, /health                                   : 누구나
    /current_tracks, /assign_identity,
    /clear_face_db, /clear_fall_videos, /decrypt : 관리자만
    /fall_video_stream/*, /fall_videos/*         : 관리자 (GUARDIAN_CAN_VIEW_FALL_VIDEO=True 면 보호자도)
                                                   관리자는 원본, 보호자는 얼굴 블러본을 받음 (main.py)
    /fall_clip/*                                 : 로그인한 사용자 누구나 — 암호화본(블러 화면 + 얼굴별 암호 패킷)이라
                                                   실시간 /stream 처럼 각자 가진 키로 풀리는 얼굴만 보임
    /register                                    : 관리자, 또는 그 입소자를 담당하는 보호자
    그 밖 (/stream 등)                            : 로그인한 사용자 누구나

  토큰 받는 곳
    헤더 "Authorization: Bearer <Firebase ID 토큰>"   (앱)
    헤더 "X-API-Token: <API_TOKEN>" 또는 주소 "?token=<API_TOKEN>"   (PC 뷰어 등 도구)
    주소 "?token=<Firebase ID 토큰>"   (헤더를 못 넣는 재생기용)

필요 패키지: google-auth, requests (main.py 가 이미 쓰는 것과 같음)
"""
import base64
import hmac
import threading
import time

import requests
import google.auth.transport.requests
import google.oauth2.id_token as gid
from flask import g, jsonify, request

AUTH_FREE_PATHS = {"/", "/health"}
ADMIN_ONLY_PATHS = {"/current_tracks", "/assign_identity", "/clear_face_db", "/clear_fall_videos", "/decrypt"}
FALL_VIDEO_PREFIXES = ("/fall_video_stream/", "/fall_videos/")

_cfg = {}
_auth_req = google.auth.transport.requests.Request()
_token_cache = {}      # ID 토큰 → (uid, 만료 시각)
_user_cache = {}       # uid → (읽은 시각, 역할, 담당 입소자 이름 집합)
_resident_cache = [0.0, {}]   # [읽은 시각, {입소자 문서 ID: 이름}]
_log_last = {}
_lock = threading.Lock()


def _fs(path):
    return f"https://firestore.googleapis.com/v1/projects/{_cfg['project']}/databases/(default)/documents/{path}"


def _log(key, msg, every=30.0):
    """같은 내용은 every 초에 한 번만 출력 (스트림 재연결 등으로 로그가 넘치지 않게)"""
    now = time.time()
    if now - _log_last.get(key, 0) >= every:
        _log_last[key] = now
        print(msg)


def resident_map(force=False):
    """residents 컬렉션: {문서 ID: 이름}, 60초 캐시"""
    with _lock:
        if not force and time.time() - _resident_cache[0] < 60:
            return dict(_resident_cache[1])
    out = {}
    try:
        url, params = _fs("residents"), {"pageSize": 300}
        while True:
            r = requests.get(url, params=params, headers=_cfg["fs_headers"](), timeout=5)
            if r.status_code != 200:
                break
            body = r.json()
            for d in body.get("documents", []):
                rid = d["name"].rsplit("/", 1)[-1]
                nm = d.get("fields", {}).get("name", {}).get("stringValue", "").strip()
                if nm:
                    out[rid] = nm
            if not body.get("nextPageToken"):
                break
            params["pageToken"] = body["nextPageToken"]
    except Exception as e:
        print(f"[인증] residents 조회 실패: {e}")
    with _lock:
        _resident_cache[0], _resident_cache[1] = time.time(), out
    return dict(out)


def _verify_firebase_token(tok):
    now = time.time()
    hit = _token_cache.get(tok)
    if hit and hit[1] > now:
        return hit[0]
    try:
        claims = gid.verify_firebase_token(tok, _auth_req, audience=_cfg["project"], clock_skew_in_seconds=10)
    except TypeError:   # 오래된 google-auth 에는 clock_skew_in_seconds 인자가 없음
        claims = gid.verify_firebase_token(tok, _auth_req, audience=_cfg["project"])
    if not claims:
        raise ValueError("빈 토큰 정보")
    uid = claims.get("user_id") or claims.get("sub")
    if len(_token_cache) > 500:
        _token_cache.clear()
    _token_cache[tok] = (uid, float(claims.get("exp", now + 300)))
    return uid


def _load_user(uid):
    """users/{uid} → (역할, 담당 입소자 이름 집합), 60초 캐시. 문서가 없으면 역할 None"""
    now = time.time()
    hit = _user_cache.get(uid)
    if hit and now - hit[0] < 60:
        return hit[1], hit[2]
    role, names = None, set()
    try:
        r = requests.get(_fs(f"users/{uid}"), headers=_cfg["fs_headers"](), timeout=5)
        if r.status_code == 200:
            f = r.json().get("fields", {})
            role = f.get("role", {}).get("stringValue", "guardian") or "guardian"
            ids = [v.get("stringValue", "") for v in
                   f.get("assignedResidents", {}).get("arrayValue", {}).get("values", [])]
            rmap = resident_map()
            for x in ids:
                names.add(rmap.get(x, x))   # 예전에 이름으로 저장된 값도 그대로 허용
    except Exception as e:
        print(f"[인증] users/{uid} 조회 실패: {e}")
    _user_cache[uid] = (now, role, names)
    return role, names


def _who():
    """(역할, uid, 담당 이름 집합, 설명). 확인 실패 시 역할 None"""
    api = _cfg["api_token"]
    hdr = request.headers.get("X-API-Token") or ""
    q = request.args.get("token") or ""
    auth = request.headers.get("Authorization", "")
    bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    if api:
        for cand in (hdr, q, bearer):
            if cand and hmac.compare_digest(cand.encode(), api.encode()):
                return "admin", "api-token", None, "고정 API 토큰"
    fb = bearer or (q if q.count(".") == 2 else "")   # Firebase ID 토큰은 점 2개로 나뉜 JWT
    if not fb:
        return None, None, None, "토큰 없음"
    try:
        uid = _verify_firebase_token(fb)
    except Exception as e:
        return None, None, None, f"로그인 토큰 확인 실패 ({type(e).__name__})"
    role, names = _load_user(uid)
    if role is None:
        return None, uid, None, "users 문서 없음"
    return role, uid, names, "로그인 토큰"


def _need(path):
    if path in ADMIN_ONLY_PATHS:
        return "admin"
    if path.startswith(FALL_VIDEO_PREFIXES):
        return "any" if _cfg["guardian_video"] else "admin"
    return "any"


def _check():
    mode = _cfg["mode"]
    if mode == "off" or request.method == "OPTIONS" or request.path in AUTH_FREE_PATHS:
        return None
    role, uid, names, how = _who()
    g.auth_role, g.auth_uid = role, uid
    need = _need(request.path)
    deny = None
    if role is None:
        deny = (401, how)
    elif need == "admin" and role != "admin":
        deny = (403, "관리자 전용 주소")
    elif request.path == "/register" and role != "admin":
        nm = (request.form.get("name") or "").strip()
        if nm not in (names or set()):
            deny = (403, f"담당 입소자가 아님 ('{nm}')")
    if deny is None:
        _log(("ok", uid, request.path), f"[인증] 통과 {request.path} — {how}, 역할={role}, uid={uid}", 60)
        return None
    tag = "인증" if mode == "enforce" else "인증-기록만"
    _log(("deny", uid, request.path, deny[1]),
         f"[{tag}] {'거부' if mode == 'enforce' else '거부 대상'} {request.path} — {deny[1]} (uid={uid})")
    if mode == "enforce":
        return jsonify({"error": "인증이 필요합니다." if deny[0] == 401 else "권한이 없습니다."}), deny[0]
    return None


def install(app, fs_headers, project_id, api_token="", mode="log", guardian_can_view_fall_video=True):
    _cfg.update(fs_headers=fs_headers, project=project_id, api_token=api_token or "",
                mode=(mode or "log").lower(), guardian_video=bool(guardian_can_view_fall_video))
    if _cfg["mode"] not in ("log", "enforce", "off"):
        print(f"[인증] AUTH_MODE='{mode}' 는 알 수 없는 값이라 'log' 로 동작합니다.")
        _cfg["mode"] = "log"
    app.before_request(_check)
    desc = {"log": "기록만 (막지 않음, 거부 대상만 출력)", "enforce": "켜짐 (막음)", "off": "꺼짐"}[_cfg["mode"]]
    print(f"[인증] 모드: {desc} | 고정 API 토큰 {'있음' if _cfg['api_token'] else '없음'} | "
          f"보호자 원인 분석 영상(얼굴 블러본) 열람 {'허용' if _cfg['guardian_video'] else '차단'}")


def sync_resident_key_docs(keys):
    """resident_keys/{입소자 문서 ID} = {name, key} 로도 저장.
    보안 규칙에서 보호자가 자기 담당 입소자 문서만 읽게 하려면 키가 사람별 문서로 나뉘어 있어야 한다.
    (기존 app_config/resident_keys 문서는 관리자 앱용으로 그대로 둔다)"""
    try:
        rmap = resident_map(force=True)
        done, missing = 0, []
        for rid, nm in rmap.items():
            k = keys.get(nm)
            if not k:
                missing.append(nm)
                continue
            body = {"fields": {"name": {"stringValue": nm},
                               "key": {"stringValue": base64.b64encode(k).decode()}}}
            r = requests.patch(_fs(f"resident_keys/{rid}"), json=body, headers=_cfg["fs_headers"](), timeout=5)
            if r.status_code == 200:
                done += 1
            else:
                print(f"[입소자 키] resident_keys/{rid} 저장 실패 status={r.status_code} {r.text[:150]}")
        msg = f"[입소자 키] 사람별 키 문서 {done}건 동기화"
        if missing:
            msg += f" (얼굴 미등록이라 키 없음: {', '.join(sorted(set(missing)))})"
        print(msg)
    except Exception as e:
        print(f"[입소자 키] 사람별 키 문서 동기화 실패: {e}")







"""
Blurking — Jetson Orin Nano 실시간 낙상 감지 + 개인별 얼굴 암호화 (main.py)

  python3 main.py                      → 시작할 때 입력을 고름 (1: 카메라, 2: 녹화 영상 → 영상 번호)
  python3 main.py --cam                → 묻지 않고 카메라로 시작
  python3 main.py --video a.mp4        → 묻지 않고 그 영상으로 시작 (여러 개·폴더도 가능)

  녹화 영상은 항상 무한 반복. 젯슨 화면(CCTV 창)에서 누르는 키:
    스페이스  일시정지 / 다시 재생      s  정지 (처음으로 돌리고 대기, 스페이스로 시작)
    r         처음부터 다시             n  다음 영상
    c         카메라 ↔ 녹화 영상 전환    f  전체 화면
    q         종료                      (카메라일 때는 c, f, q 만)

------------------------------------------------------------------
Blurking Jetson Orin Nano 통합 파이프라인

  - GET /stream (+ /stream_admin, /stream_guardian, /video 는 전부 동일한 alias):
    관리자/보호자 공통 단일 스트림. 모든 얼굴이 블러 + 얼굴별 암호화된 상태로 나가고,
    "누가 보이는지"는 서버가 아니라 보는 쪽이 들고 있는 키로 결정됨.
  - GET /fall_video_stream/<filename> : 원인 분석 영상(낙상 전후 CLIP_PRE_SEC + CLIP_POST_SEC 초) 반복 재생
  - GET /current_tracks, POST /assign_identity : 관리자 수동 얼굴 배정 기능
"""

import os
import sys
import warnings
import contextlib
import io

# 콘솔 로그 정리 — 아래 두 줄은 전부 cv2/onnxruntime/insightface 등 서드파티
# 라이브러리가 찍는 "기능상 문제없는" 경고/잡음을 줄이기 위한 것. 실제 에러는 그대로 보임.
warnings.filterwarnings("ignore", category=FutureWarning)   # insightface 내부 np.linalg.lstsq 경고
os.environ.setdefault("QT_QPA_FONTDIR", "/usr/share/fonts")  # cv2.imshow(Qt) 폰트 디렉토리 경고 억제 시도

import cv2
from ultralytics import YOLO
import numpy as np
import threading
import pickle
import time
import subprocess
import base64
import struct
import secrets
import requests
import re
from collections import deque
from flask import Flask, Response, request, jsonify, send_file, g
from flask_cors import CORS
from insightface.app import FaceAnalysis
from Crypto.Cipher import AES
from Crypto.Random import get_random_bytes
from PIL import ImageFont, ImageDraw, Image

import google.auth
import google.auth.transport.requests

from config import *
from fall_detector_hybrid_10fps import FallDetector, STANDING, FALLEN   # 하이브리드 + 판정기 입력 10fps 고정

# ── 설정 ───────────────────────────────────────────────
POSE_MODEL   = "models/yolo11n-pose.engine"   # 키포인트 모델
PROC_SIZE    = (960, 540)                     # 추론용 해상도

# 녹화 영상 입력 — 카메라 대신 영상 파일을 실제 시간 속도로 재생해서
# 같은 파이프라인(낙상 감지·얼굴 블러/암호화·앱 송출·알림·원인 분석 영상)에 넣는다.
#   python3 main.py                      ← 시작할 때 고름 (1: 카메라, 2: 녹화 영상)
#   python3 main.py --video a.mp4 b.mp4  ← 묻지 않고 그 영상들 (폴더도 가능)
#   python3 main.py --cam                ← 묻지 않고 USB 카메라(0번)
VIDEO_FILE         = ""     # config.py 의 VIDEO_FILE 은 안 씀 → --video 또는 시작 메뉴로 고름
VIDEO_LOOP         = True   # 녹화 영상은 항상 무한 반복
VIDEO_DIR     = globals().get("VIDEO_DIR", "videos")   # 시작 메뉴에 보여 줄 영상 폴더
VIDEO_LOOP_GAP_SEC = globals().get("VIDEO_LOOP_GAP_SEC", 1.0)   # 영상 사이 검은 화면(초)
if "--video" in sys.argv:
    _i = sys.argv.index("--video") + 1
    _args = []
    while _i < len(sys.argv) and not sys.argv[_i].startswith("--"):
        _args.append(sys.argv[_i]); _i += 1
    if _args:
        VIDEO_FILE = _args

def _resolve_videos(v):
    items = list(v) if isinstance(v, (list, tuple)) else [s.strip() for s in str(v).split(",")]
    out = []
    for p in (s for s in items if s):
        if not os.path.isabs(p) and not os.path.exists(p):
            p = os.path.join(BASE_DIR, p)   # 실행 위치가 달라도 이 파일이 있는 폴더 기준으로 찾기
        if os.path.isdir(p):
            out += sorted(os.path.join(p, f) for f in os.listdir(p)
                          if f.lower().endswith((".mp4", ".avi", ".mov", ".mkv")))
        else:
            out.append(p)
    return out

def _choose_input():
    """입력을 고른다. 돌려주는 값: 영상 경로 목록 (빈 목록이면 카메라)"""
    if "--cam" in sys.argv:
        return []
    if VIDEO_FILE:                                   # --video 로 지정함
        return _resolve_videos(VIDEO_FILE)
    d = VIDEO_DIR if os.path.isabs(VIDEO_DIR) else os.path.join(BASE_DIR, VIDEO_DIR)
    vids = _resolve_videos(d) if os.path.isdir(d) else []
    while True:
        print("\n========== 입력 선택 ==========")
        print("  1) 카메라")
        print(f"  2) 녹화 영상  ({VIDEO_DIR} 폴더, {len(vids)}개)")
        try:
            a = input("번호를 입력하세요: ").strip()
        except EOFError:                             # 터미널 없이 실행된 경우
            return vids
        if a == "1":
            return []
        if a != "2":
            print("1 또는 2를 입력하세요.")
            continue
        if not vids:
            print(f"[영상] {d} 폴더에 영상(mp4/avi/mov/mkv)이 없습니다.")
            continue
        for i, p in enumerate(vids, 1):
            print(f"  {i}) {os.path.basename(p)}")
        print("  0) 전부 차례로 (엔터만 눌러도 됨)")
        try:
            b = input("영상 번호를 입력하세요: ").strip()
        except EOFError:
            return vids
        if b in ("", "0"):
            return vids
        if b.isdigit() and 1 <= int(b) <= len(vids):
            return [vids[int(b) - 1]]
        print("목록에 있는 번호를 입력하세요.")

VIDEO_FILES   = _choose_input()
SOURCE        = VIDEO_FILES[0] if VIDEO_FILES else 0   # USB 카메라 인덱스 / 비디오 파일 경로
IS_VIDEO_FILE = bool(VIDEO_FILES)              # 시작할 때 고른 입력이 녹화 영상인지
src_mode      = "video" if IS_VIDEO_FILE else "camera"   # 지금 입력 (c 키로 바뀜)
CAMERA_INDEX  = globals().get("CAMERA_INDEX", 0)          # USB 카메라 번호

def _dir_videos():
    d = VIDEO_DIR if os.path.isabs(VIDEO_DIR) else os.path.join(BASE_DIR, VIDEO_DIR)
    return _resolve_videos(d) if os.path.isdir(d) else []

# c 키로 녹화 영상으로 바꿀 때 틀 영상: 시작할 때 고른 영상, 카메라로 시작했으면 videos 폴더 전체
SWITCH_VIDEOS = VIDEO_FILES or _dir_videos()

# 영상 반복 재생 중 알림 간격(초). 0 이면 넘어질 때마다 알림·기록·원인 분석 영상을 만든다.
# 예: 120 → 2분에 한 번만 알림 (그 사이 낙상은 젯슨 화면에만 표시). 카메라 모드에는 적용 안 됨.
VIDEO_ALERT_INTERVAL_SEC = globals().get("VIDEO_ALERT_INTERVAL_SEC", 0)
_last_video_alert = [-1e9]

def _video_alert_ok(now):
    if src_mode != "video" or not VIDEO_ALERT_INTERVAL_SEC:
        return True
    left = VIDEO_ALERT_INTERVAL_SEC - (now - _last_video_alert[0])
    if left > 0:
        print(f"[영상] 낙상 감지 — 알림 간격 설정으로 이번 알림·기록은 생략 (다음 알림까지 {left:.0f}초)")
        return False
    _last_video_alert[0] = now
    return True
ENABLE_TUNNEL = True   # ngrok 무료 계정이 이유 불명으로 계속 차단돼서 zrok으로 교체 (하루 5GB, 카드 불필요)

# 얼굴 박스 바깥으로 블러/암호화 영역을 얼마나 더 넓게 잡을지(비율).
# 0.1(10%)이었더니 체감상 "얼굴이 너무 크게" 보일 정도로 박스가 넓어져서 축소함.
# 블러 루프와 암호화 루프 양쪽이 반드시 이 값을 공유해야 함 — 둘이 달라지면
# 복호화된 선명한 패치와 블러 영역 크기가 다시 어긋나서 테두리가 재발함.
FACE_BOX_MARGIN_RATIO = 0.02

# 베이스 영상과 얼굴 패치를 서로 다른 JPEG 품질(이전: 40 vs 75)로 압축하면
# 두 이미지의 압축 아티팩트/색상 양자화 테이블이 달라서 복호화된 얼굴을 끼워 넣었을 때
# 경계선에 뚜렷한 단차가 보임. 두 인코딩에 반드시 같은 품질 값을 써서 이 문제를 없앰.
STREAM_JPEG_QUALITY = 40

# ── 속도 옵션 — 문제 생기면 하나씩 False/1로 되돌려 보기 ──
THREADED_CAPTURE = True   # 카메라를 별도 스레드에서 계속 읽고, 메인 루프는 최신 프레임만 가져감
BLUR_DOWNSCALE   = 4      # 얼굴 블러를 1/4 크기에서 처리 (1이면 원래 81x81 블러)
RING_EVERY       = 2      # 링버퍼 JPEG 인코딩을 2프레임마다 1번 (1이면 원래대로 매 프레임)
SHOW_LOCAL_VIEW  = True   # False면 젯슨 로컬 화면(한글 오버레이+imshow) 생략 → q 종료 대신 Ctrl+C
PROFILE          = True   # 100프레임마다 단계별 평균 ms 출력
STREAMING        = globals().get("STREAMING", True)  # 앱 송출(zrok 포함). config.py 에 STREAMING = False 를 넣으면 끔 (로컬 테스트용)
LOCAL_VIEW_EVERY = 2      # 로컬 화면은 2프레임마다 1번만 그림 (1이면 매 프레임)
POSE_IMGSZ       = (384, 640)  # 포즈 입력 크기. 학습 데이터는 640으로 뽑음 → 오탐이 계속 많으면 640으로 (느려질 수 있음)

_prof, _prof_n, _prof_mark = {}, 0, [0.0]
def _tick(name):
    if not PROFILE:
        return
    now = time.perf_counter()
    _prof[name] = _prof.get(name, 0.0) + (now - _prof_mark[0])
    _prof_mark[0] = now

def _prof_report():
    global _prof_n
    if not PROFILE:
        return
    _prof_n += 1
    if _prof_n % 100:
        return
    total = sum(_prof.values())
    parts = " | ".join(f"{k} {v / _prof_n * 1000:.1f}" for k, v in _prof.items())
    print(f"[PROFILE ms/프레임, 최근 {_prof_n}프레임] {parts} | 합계 {total / _prof_n * 1000:.1f} (≈{_prof_n / total:.1f} FPS)")
    _prof.clear()
    _prof_n = 0

def _blur_face(roi):
    if BLUR_DOWNSCALE <= 1:
        return cv2.GaussianBlur(roi, (81, 81), 0)
    h, w = roi.shape[:2]
    sw, sh = max(1, w // BLUR_DOWNSCALE), max(1, h // BLUR_DOWNSCALE)
    small = cv2.resize(roi, (sw, sh), interpolation=cv2.INTER_AREA)
    k = max(3, (81 // BLUR_DOWNSCALE) | 1)
    small = cv2.GaussianBlur(small, (k, k), 0)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)

class _LatestFrameReader:
    """카메라를 백그라운드 스레드에서 계속 읽고 가장 최근 프레임 1장만 보관."""
    def __init__(self, cap):
        self.cap = cap
        self.lock = threading.Condition()
        self.frame, self.ret, self.seq, self.read_seq = None, False, 0, 0
        self.running = True
        self.th = threading.Thread(target=self._loop, daemon=True)
        self.th.start()
    def _loop(self):
        while self.running:
            ret, frame = self.cap.read()
            if ret and frame is not None:
                frame = cv2.resize(frame, PROC_SIZE)   # 리사이즈를 카메라 스레드에서 미리
            with self.lock:
                self.ret, self.frame = ret, frame
                self.seq += 1
                self.lock.notify_all()
            if not ret:
                time.sleep(0.05)
    def read(self, timeout=1.0):
        with self.lock:
            if self.seq == self.read_seq:
                self.lock.wait(timeout)
            if self.seq == self.read_seq:
                return False, None
            self.read_seq = self.seq
            return self.ret, self.frame
    def stop(self):
        self.running = False
        self.th.join(timeout=2.0)


def _letterbox(img):
    """비율을 유지한 채 PROC_SIZE 에 맞추고 남는 곳은 검게 채움.
    늘려서 맞추면 사람 박스의 가로·세로 비율이 바뀌어 낙상 판정이 달라지기 때문."""
    W, H = PROC_SIZE
    h, w = img.shape[:2]
    if (w, h) == (W, H):
        return img
    s = min(W / w, H / h)
    nw, nh = max(1, int(round(w * s))), max(1, int(round(h * s)))
    r = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_LINEAR)
    if (nw, nh) == (W, H):
        return r
    out = np.zeros((H, W, 3), dtype=np.uint8)
    x, y = (W - nw) // 2, (H - nh) // 2
    out[y:y + nh, x:x + nw] = r
    return out


class _VideoFileReader:
    """영상 파일을 실제 시간 속도로 재생하는 읽기 스레드 — _LatestFrameReader 와 사용법이 같다.
    파일은 그냥 읽으면 처리 속도대로(빠르거나 느리게) 재생되어, 시각 기준으로 하강 속도를 재는
    낙상 판정이 실제와 달라진다. 그래서 영상 FPS에 맞춰 내보내고, 처리가 밀리면 카메라처럼
    중간 프레임을 건너뛴다. 영상이 여러 개면 차례로 틀고, 영상 사이에는 검은 화면을 잠깐 보낸다.
    마지막 영상이 끝나면 (VIDEO_LOOP) 첫 영상부터 다시."""
    def __init__(self, paths, loop=True, gap_sec=1.0):
        self.paths = [paths] if isinstance(paths, str) else list(paths)
        self.loop, self.gap_sec = loop, max(0.0, float(gap_sec))
        self.idx = 0
        self._open(0)
        self.lock = threading.Condition()
        self.frame, self.ret, self.seq, self.read_seq = None, False, 0, 0
        self.loop_seq = 0          # 처음부터 다시 시작할 때마다 1씩 증가 → 메인 루프가 트랙을 초기화
        self._restart = False
        self._skip = False         # n: 다음 영상
        self.paused = False        # 스페이스: 일시정지
        self.running = True
        self.th = threading.Thread(target=self._loop, daemon=True)
        self.th.start()

    def _open(self, idx):
        try:
            if getattr(self, "cap", None) is not None:
                self.cap.release()
        except Exception:
            pass
        self.idx = idx
        self.cap = cv2.VideoCapture(self.paths[idx])
        if not self.cap.isOpened():
            raise RuntimeError(f"영상 파일을 열 수 없습니다: {self.paths[idx]}")
        fps = self.cap.get(cv2.CAP_PROP_FPS)
        self.fps = fps if fps and 1.0 <= fps <= 120.0 else 30.0

    def _put(self, frame):
        with self.lock:
            self.ret, self.frame = True, frame
            self.seq += 1
            self.lock.notify_all()

    def _play_once(self):
        """한 번 재생. 끝까지 가면 마지막 프레임을, 중간에 다시 시작 요청이 오면 None 을 돌려줌."""
        t0, i, last = time.perf_counter(), 0, None
        while self.running and not self._restart and not self._skip:
            if self.paused:                        # 일시정지 — 멈춘 시간만큼 재생 기준 시각을 뒤로 미룸
                tp = time.perf_counter()
                while self.paused and self.running and not self._restart and not self._skip:
                    time.sleep(0.02)
                t0 += time.perf_counter() - tp
                continue
            behind = int((time.perf_counter() - t0) * self.fps) - i
            skips = 0
            while behind > 1 and skips < 15:      # 처리가 밀렸으면 카메라처럼 지난 프레임은 건너뜀
                if not self.cap.grab():
                    return last
                i += 1; behind -= 1; skips += 1
            ok, f = self.cap.read()
            if not ok or f is None:
                return last
            d = t0 + i / self.fps - time.perf_counter()
            if d > 0:
                time.sleep(d)
            last = _letterbox(f)
            self._put(last)
            i += 1
        return None

    def _loop(self):
        black = np.zeros((PROC_SIZE[1], PROC_SIZE[0], 3), dtype=np.uint8)
        n = len(self.paths)
        self._announce()
        while self.running:
            last = self._play_once()
            if not self.running:
                break
            restart = self._restart
            with self.lock:                # 여기서 바로 지워야, 영상 사이 검은 화면 중에 누른 키(s, r, n)가 사라지지 않음
                self._restart = False
                self._skip = False
            nxt = 0 if restart else (self.idx + 1) % n
            if nxt == 0 and not restart and not self.loop and last is not None:
                print("[영상] 재생 끝 — 마지막 화면을 유지합니다 (r: 처음부터)")
                while self.running and not self._restart:   # 마지막 화면 유지 (넘어진 상태 그대로)
                    self._put(last)
                    time.sleep(1.0 / self.fps)
                if not self.running:
                    break
            t_end = time.perf_counter() + self.gap_sec      # 다음 영상 전 검은 화면
            while self.running and time.perf_counter() < t_end:
                self._put(black)
                time.sleep(1.0 / self.fps)
            try:
                self._open(nxt)                             # 다시 열어서 처음으로 (set(POS_FRAMES, 0) 보다 확실)
            except Exception as e:
                print(f"[영상] {e} — 다음 영상으로 넘어갑니다")
                time.sleep(1.0)
                try:
                    self._open((nxt + 1) % n)
                except Exception:
                    continue
            with self.lock:
                self.loop_seq += 1                          # 장면이 바뀜 → 메인 루프가 트랙 초기화
            self._announce()

    def _announce(self):
        print(f"[영상] 재생 {self.idx + 1}/{len(self.paths)}: {os.path.basename(self.paths[self.idx])}")

    def restart(self):
        self._restart = True

    def skip(self):
        """다음 영상으로"""
        self._skip = True

    def stop_to_start(self):
        """정지: 처음으로 돌리고 일시정지 상태로 대기"""
        self.paused = True
        self._restart = True

    def read(self, timeout=1.0):
        with self.lock:
            if self.seq == self.read_seq:
                self.lock.wait(timeout)
            if self.seq == self.read_seq:
                return False, None
            self.read_seq = self.seq
            return self.ret, self.frame

    def stop(self):
        self.running = False
        self.th.join(timeout=2.0)
        try:
            self.cap.release()
        except Exception:
            pass


KEY_SIZE       = 32
GCM_NONCE_SIZE = 12

SERVICE_ACCOUNT_FILE = globals().get("SERVICE_ACCOUNT_FILE", "service-account.json")   # Firebase 서비스 계정 키 (깃에 올리지 말 것)
FCM_PROJECT_ID = os.environ.get("FIREBASE_PROJECT_ID") or globals().get("FIREBASE_PROJECT_ID", "")
if not FCM_PROJECT_ID or FCM_PROJECT_ID.startswith("your-"):
    print("[설정] config.py 의 FIREBASE_PROJECT_ID(또는 환경변수 FIREBASE_PROJECT_ID)를 본인 Firebase 프로젝트 ID로 바꿔 주세요.")
_fcm_creds = None

# ── FCM v1 OAuth2 토큰 발급 ──────────────────────────────
def get_fcm_access_token():
    global _fcm_creds
    if _fcm_creds is None:
        _fcm_creds, _ = google.auth.load_credentials_from_file(
            SERVICE_ACCOUNT_FILE,
            scopes=["https://www.googleapis.com/auth/firebase.messaging"],
        )
    if not _fcm_creds.valid:
        _fcm_creds.refresh(google.auth.transport.requests.Request())
    return _fcm_creds.token

# ── Firestore용 서비스 계정 OAuth2 토큰 발급 ──────
_firestore_creds = None
FIRESTORE_SCOPES = ["https://www.googleapis.com/auth/datastore"]

def get_firestore_access_token():
    global _firestore_creds
    if _firestore_creds is None:
        _firestore_creds, _ = google.auth.load_credentials_from_file(
            SERVICE_ACCOUNT_FILE, scopes=FIRESTORE_SCOPES,
        )
    if not _firestore_creds.valid:
        _firestore_creds.refresh(google.auth.transport.requests.Request())
    return _firestore_creds.token

def _fs_headers():
    return {"Authorization": f"Bearer {get_firestore_access_token()}"}
    
# ── 얼굴 임베딩 DB 암호화용 마스터키. 기존처럼 코드에 고정값을 두지 않고
# Firestore(app_config/keys 문서의 dbMasterKey 필드)에서 불러오거나, 없으면
# 새로 랜덤 생성해서 저장한다. ADMIN_MASTER_KEY와 동일한 패턴.
def _get_or_create_db_master_key():
    url = f"https://firestore.googleapis.com/v1/projects/{FCM_PROJECT_ID}/databases/(default)/documents/app_config/keys"
    try:
        res = requests.get(url, headers=_fs_headers(), timeout=5)
        if res.status_code == 200:
            b64 = res.json().get("fields", {}).get("dbMasterKey", {}).get("stringValue", "")
            if b64:
                print("[DB 마스터키] Firestore에서 기존 키 로드 완료")
                return base64.b64decode(b64)
    except Exception as e:
        print(f"[DB 마스터키] Firestore 조회 실패 ({e}) - 신규 생성 시도")

    key = secrets.token_bytes(32)
    try:
        payload = {"fields": {"dbMasterKey": {"stringValue": base64.b64encode(key).decode()}}}
        requests.patch(url, params={"updateMask.fieldPaths": "dbMasterKey"},
                       json=payload, headers=_fs_headers(), timeout=5)
        print("[DB 마스터키] 신규 생성 및 Firestore 저장 완료")
    except Exception as e:
        print(f"[DB 마스터키] Firestore 저장 실패 - 이번 실행에서만 로컬로 사용됩니다: {e}")

    return key

KEYS_DOC_URL = f"https://firestore.googleapis.com/v1/projects/{FCM_PROJECT_ID}/databases/(default)/documents/app_config/keys"

def _load_or_create_key(field, label):
    """Firestore app_config/keys의 field 값을 키로 불러온다.
    조회가 실패하면 새 키를 만들지 않고 멈춘다 — 새 키로 덮어쓰면 예전 데이터를 영영 못 푼다."""
    res = requests.get(KEYS_DOC_URL, headers=_fs_headers(), timeout=5)
    if res.status_code == 200:
        b64 = res.json().get("fields", {}).get(field, {}).get("stringValue", "")
        if b64:
            print(f"[{label}] Firestore에서 기존 키 로드 완료")
            return base64.b64decode(b64)
    elif res.status_code != 404:
        raise RuntimeError(f"[{label}] Firestore 조회 실패 status={res.status_code} {res.text[:200]}"
                           " — 시간/네트워크 확인 후 다시 실행하세요. 새 키는 만들지 않았습니다.")

    if field == "dbMasterKey" and os.path.exists("face_db_encrypted.pkl"):
        raise RuntimeError("[DB 마스터키] Firestore에 키가 없는데 암호화된 얼굴 DB가 있습니다."
                           " 새 키를 만들면 기존 얼굴을 못 풉니다. 멈춥니다.")

    key = secrets.token_bytes(32)
    r = requests.patch(KEYS_DOC_URL, params={"updateMask.fieldPaths": field},
                       json={"fields": {field: {"stringValue": base64.b64encode(key).decode()}}},
                       headers=_fs_headers(), timeout=5)
    if r.status_code != 200:
        raise RuntimeError(f"[{label}] 신규 키 Firestore 저장 실패 status={r.status_code} {r.text[:200]}")
    print(f"[{label}] 신규 생성 및 Firestore 저장 완료")
    return key

MASTER_KEY = _load_or_create_key("dbMasterKey", "DB 마스터키")

# ── 15초 링 버퍼 (타임스탬프와 함께 보관) ───────────────
ring_buffer = deque(maxlen=900)
# 같은 시각의 송출 패킷 = 얼굴 블러 화면 + 얼굴별 암호 패킷 (실시간 /stream 과 같은 형식).
# 원인 분석 영상의 '암호화본'(앱 다시보기)과 '블러본'(보호자 내려받기)을 만들 때 씀. 원본은 관리자용
ring_buffer_enc = deque(maxlen=900)

# 원인 분석 영상 길이 — 낙상 판정 순간 기준 앞/뒤 몇 초를 저장할지 (원래 15초 + 15초)
CLIP_PRE_SEC  = float(globals().get("CLIP_PRE_SEC", 5.0))
CLIP_POST_SEC = float(globals().get("CLIP_POST_SEC", 5.0))

# ── 한글 폰트 렌더링 (폰트 캐시 + 배치 드로잉으로 교체) ──
_font_cache = {}

def get_korean_font(font_size):
    if font_size not in _font_cache:
        font_path = "/usr/share/fonts/truetype/nanum/NanumGothic.ttf"
        _font_cache[font_size] = (
            ImageFont.truetype(font_path, font_size)
            if os.path.exists(font_path) else ImageFont.load_default()
        )
    return _font_cache[font_size]

_text_cache = {}   # (글자, 크기, 색) → (글자 그림, 투명도, 왼쪽 위 위치 보정)

def _render_text(text, font_size, color):
    """글자 한 줄을 투명 바탕에 테두리까지 그려 두고 재사용 (같은 글자는 다시 안 그림)"""
    key = (text, font_size, tuple(int(c) for c in color))
    hit = _text_cache.get(key)
    if hit is not None:
        return hit
    font = get_korean_font(font_size)
    sw = max(2, font_size // 10)                  # 글자 테두리 두께
    try:
        l, t, r, b = font.getbbox(text, stroke_width=sw)
    except Exception:                             # 오래된 Pillow: 넉넉하게 잡음
        l, t, r, b = 0, 0, font_size * len(text), int(font_size * 1.5)
    pad = sw + 2
    x0, y0 = l - pad, t - pad
    w, h = max(1, r - l + 2 * pad), max(1, b - t + 2 * pad)
    patch = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(patch)
    fill = (int(color[0]), int(color[1]), int(color[2]), 255)   # BGR 배열에 붙이므로 BGR 순서 그대로
    try:
        draw.text((-x0, -y0), text, font=font, fill=fill, stroke_width=sw, stroke_fill=(0, 0, 0, 255))
    except TypeError:                             # 아주 오래된 Pillow 는 테두리 옵션이 없음
        draw.text((-x0, -y0), text, font=font, fill=fill)
    arr = np.asarray(patch)
    rgb = arr[:, :, :3].astype(np.float32)
    alpha = arr[:, :, 3:4].astype(np.float32) / 255.0
    if len(_text_cache) > 300:                    # FPS 숫자처럼 계속 바뀌는 글자가 쌓이지 않게
        _text_cache.clear()
    _text_cache[key] = (rgb, alpha, x0, y0)
    return _text_cache[key]

def draw_korean_texts_batch(img, items):
    """items: [(text, position, font_size, color_bgr), ...]
    속도 개선: 예전엔 한글을 쓰려고 매 프레임 화면 전체를 PIL 형식으로 바꿨다가 되돌리고 글자를 새로 그려서
    약 20ms 가 들었다. 이제는 글자 줄마다 한 번만 그려 두고(_render_text), 매 프레임은 그 작은 그림을
    글자 자리에만 겹쳐 붙인다. 보이는 모양은 같다."""
    if not items:
        return img
    H, W = img.shape[:2]
    for text, position, font_size, color in items:
        try:
            rgb, alpha, ox, oy = _render_text(text, font_size, color)
            x0, y0 = int(position[0]) + ox, int(position[1]) + oy
            h, w = alpha.shape[:2]
            cx0, cy0 = max(0, x0), max(0, y0)                 # 화면 밖으로 나간 부분은 잘라냄
            cx1, cy1 = min(W, x0 + w), min(H, y0 + h)
            if cx1 <= cx0 or cy1 <= cy0:
                continue
            sx, sy = cx0 - x0, cy0 - y0
            a = alpha[sy:sy + cy1 - cy0, sx:sx + cx1 - cx0]
            fg = rgb[sy:sy + cy1 - cy0, sx:sx + cx1 - cx0]
            bg = img[cy0:cy1, cx0:cx1].astype(np.float32)
            img[cy0:cy1, cx0:cx1] = (bg + (fg - bg) * a + 0.5).astype(np.uint8)
        except Exception:
            continue
    return img

# ── 젯슨 로컬 화면 오버레이 (main 1126 버전 UI) ─────────
#   위: 상태바(입력 종류 · 감지 인원 · 등록 입소자 수 · 시각)
#   사람: 배경 있는 이름표, 낙상이면 굵은 빨간 박스 + 옅은 빨강 채움
#   아래: 낙상이면 빨간 경고 띠, 아니면 조작 키 안내
#   속도: 화면 전체를 PIL 로 바꾸지 않고, 박스·띠는 OpenCV 로, 글자는 한 번 그려 둔 작은 그림을 붙임
_OV_FONT_FILES = {
    False: ["/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"],
    True:  ["/usr/share/fonts/truetype/nanum/NanumGothicBold.ttf",
            "/usr/share/fonts/truetype/nanum/NanumGothic.ttf",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"],
}
_ov_fonts = {}
_ov_text_cache = {}
OV_OK, OV_UNK, OV_FALL, OV_DARK = (80, 200, 60), (0, 165, 255), (40, 40, 230), (20, 20, 20)   # BGR


def _ov_font(size, bold=False):
    k = (size, bold)
    if k not in _ov_fonts:
        f = None
        for p in _OV_FONT_FILES[bold]:
            if os.path.exists(p):
                try:
                    f = ImageFont.truetype(p, size, index=1 if p.endswith(".ttc") else 0)   # ttc 1번 = 한국어
                    break
                except Exception:
                    pass
        _ov_fonts[k] = f or ImageFont.load_default()
    return _ov_fonts[k]


def _ov_text_w(text, font):
    try:
        return int(font.getlength(text))
    except Exception:
        return len(text) * getattr(font, "size", 12)


def _ov_blend(img, x1, y1, x2, y2, color, alpha):
    h, w = img.shape[:2]
    x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
    if x2 <= x1 or y2 <= y1:
        return
    roi = img[y1:y2, x1:x2]
    over = np.empty_like(roi)
    over[:] = color
    cv2.addWeighted(over, alpha, roi, 1 - alpha, 0, dst=roi)


def _ov_put(img, xy, text, size, bold=False, color=(255, 255, 255)):
    """글자 한 줄을 (x, y) 에 쓴다 (PIL draw.text 와 같은 위치·모양). 같은 글자는 한 번만 그려 두고 재사용"""
    key = (text, size, bold, tuple(color))
    hit = _ov_text_cache.get(key)
    if hit is None:
        font = _ov_font(size, bold)
        try:
            l, t, r, b = font.getbbox(text)
        except Exception:
            l, t, r, b = 0, 0, len(text) * size, int(size * 1.5)
        l, t = l - 1, t - 1
        w, h = max(1, r - l + 2), max(1, b - t + 2)
        patch = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ImageDraw.Draw(patch).text((-l, -t), text, font=font, fill=(int(color[0]), int(color[1]), int(color[2]), 255))
        arr = np.asarray(patch)
        hit = (arr[:, :, :3].astype(np.float32), arr[:, :, 3:4].astype(np.float32) / 255.0, l, t)
        if len(_ov_text_cache) > 300:
            _ov_text_cache.clear()
        _ov_text_cache[key] = hit
    rgb, alpha, ox, oy = hit
    H, W = img.shape[:2]
    x0, y0 = int(xy[0]) + ox, int(xy[1]) + oy
    h, w = alpha.shape[:2]
    cx0, cy0, cx1, cy1 = max(0, x0), max(0, y0), min(W, x0 + w), min(H, y0 + h)
    if cx1 <= cx0 or cy1 <= cy0:
        return
    sx, sy = cx0 - x0, cy0 - y0
    a = alpha[sy:sy + cy1 - cy0, sx:sx + cx1 - cx0]
    fg = rgb[sy:sy + cy1 - cy0, sx:sx + cx1 - cx0]
    bg = img[cy0:cy1, cx0:cx1].astype(np.float32)
    img[cy0:cy1, cx0:cx1] = (bg + (fg - bg) * a + 0.5).astype(np.uint8)


def draw_local_overlay(frame, persons, status):
    """persons: [(x1, y1, x2, y2, 이름, 낙상여부, track_id), ...]
    status: dict(source=입력 표시, live=카메라 여부, registered=등록 인원, alerts=[(이름, 'HH:MM:SS')], hint=조작 안내)"""
    img = frame.copy()
    H, W = img.shape[:2]
    bar_h = 34
    tags = []
    for (x1, y1, x2, y2, name, fallen, tid) in persons:
        known = name not in ("...", "Unknown", "", None)
        color = OV_FALL if fallen else (OV_OK if known else OV_UNK)
        if fallen:
            _ov_blend(img, x1, y1, x2, y2, OV_FALL, 0.18)
        cv2.rectangle(img, (x1, y1), (x2, y2), color, 4 if fallen else 2, cv2.LINE_AA)
        tags.append((x1, y1, (name if known else "미식별") + f"  #{tid}" + ("  · 낙상" if fallen else ""), color))
    _ov_blend(img, 0, 0, W, bar_h, OV_DARK, 0.62)
    cv2.circle(img, (18, bar_h // 2), 6, (60, 60, 235) if status.get("live") else (0, 190, 255), -1, cv2.LINE_AA)
    alerts = status.get("alerts") or []
    if alerts:
        _ov_blend(img, 0, H - 42, W, H, OV_FALL, 0.88)

    f_tag = _ov_font(17, True)
    for (x, y, label, c) in tags:
        tw, th = _ov_text_w(label, f_tag), 24
        ty = y - th if y - th >= bar_h else y                      # 위 공간이 없으면 박스 안쪽 위에
        cv2.rectangle(img, (x, ty), (x + tw + 14, ty + th), c, -1)
        _ov_put(img, (x + 7, ty + 3), label, 17, True)
    x = 32
    for k, it in enumerate([status.get("source", ""), f"감지 {len(persons)}명",
                            f"등록 입소자 {status.get('registered', 0)}명"]):
        _ov_put(img, (x, 7), it, 17, k == 0)
        x += _ov_text_w(it, _ov_font(17, k == 0)) + 26
    clock = time.strftime("%H:%M:%S")
    cx = W - 12 - _ov_text_w(clock, _ov_font(16))
    _ov_put(img, (cx, 8), clock, 16, False, (220, 220, 220))
    if status.get("fps") is not None:                          # 시각 왼쪽에 FPS
        ft = f"FPS {status['fps']:.1f}"
        _ov_put(img, (cx - 26 - _ov_text_w(ft, _ov_font(16, True)), 8), ft, 16, True, (255, 255, 255))
    if alerts:
        msg = "낙상 감지   " + "   ".join(f"{n} ({t})" for n, t in alerts[:3])
        _ov_put(img, (16, H - 33), msg, 22, True)
    elif status.get("hint"):
        hint = status["hint"]
        tw = _ov_text_w(hint, _ov_font(13))
        cv2.rectangle(img, (W - tw - 24, H - 28), (W - 10, H - 6), (0, 0, 0), -1)
        _ov_put(img, (W - tw - 17, H - 24), hint, 13, False, (230, 230, 230))
    return img

# ── 추적기 설정 ────────────────────────────────────────
custom_tracker_path = "custom_tracker.yaml"
if not os.path.exists(custom_tracker_path):
    with open(custom_tracker_path, "w", encoding="utf-8") as f:
        f.write("""tracker_type: bytetrack
track_high_thresh: 0.25
track_low_thresh: 0.05
new_track_thresh: 0.25
track_buffer: 300
match_thresh: 0.99
fuse_score: True
gmc_algo: none
proximity_thresh: 0.5
appearance_thresh: 0.25
with_reid: False""")
    print("[시스템] 추적기 설정 로드 완료")

# ── 모델 로드 ──────────────────────────────────────────
# onnxruntime/insightface가 모델마다 찍는 "Applied providers: {...}" /
# "find model: ..." 같은 긴 내부 로그는 로딩이 잘 됐는지와 무관한 잡음이라
# 로딩하는 동안만 표준출력을 잠깐 가려서 콘솔을 깔끔하게 유지함(에러는 그대로 보임).
# task='pose'를 명시해서 ultralytics의 "task 못 알아내서 detect로 간주함" 경고도 없앰.
with contextlib.redirect_stdout(io.StringIO()):
    person_model = YOLO(POSE_MODEL, task="pose")
    face_model   = YOLO(FACE_MODEL, task="detect")   # task 경고 없앰

    # 얼굴 인식(InsightFace) 실행 장치. config.py 의 INSIGHTFACE_DEVICE
    #   'gpu' : GPU 사용. 메모리 영역을 필요한 만큼만 늘리고 상한을 둬서 다른 모델과 덜 부딪히게 함
    #   'cpu' : CPU 사용. "CUBLAS_STATUS_ALLOC_FAILED" 처럼 GPU 메모리 부족 오류가 나면 이걸로.
    #           얼굴 비교는 2초 간격·미식별 사람만 하므로 CPU 로도 충분히 따라감
    _if_dev = str(globals().get("INSIGHTFACE_DEVICE", "gpu")).lower()
    if _if_dev == "cpu":
        _if_providers, _if_ctx = ["CPUExecutionProvider"], -1
    else:
        _if_providers, _if_ctx = [("CUDAExecutionProvider", {
            "device_id": 0,
            "gpu_mem_limit": int(globals().get("INSIGHTFACE_GPU_MEM_MB", 768)) * 1024 * 1024,
            "arena_extend_strategy": "kSameAsRequested",
            "cudnn_conv_algo_search": "HEURISTIC",
        }), "CPUExecutionProvider"], 0
    app_face = FaceAnalysis(name=INSIGHTFACE_MODEL, providers=_if_providers)
    app_face.prepare(ctx_id=_if_ctx, det_size=INSIGHTFACE_DET_SIZE)
    app_face.models["detection"].det_thresh = INSIGHTFACE_DET_THRESH
print(f"[시스템] 모델 로드 완료 (pose/face/insightface — 얼굴 인식 {_if_dev.upper()})")

# ══════════════════════════════════════════════════════
# 암호화 / 복호화
# ══════════════════════════════════════════════════════
def encrypt_array(array, key=MASTER_KEY):
    if len(key) != KEY_SIZE:
        raise ValueError(f"키 길이는 {KEY_SIZE} bytes여야 합니다.")
    nonce = get_random_bytes(GCM_NONCE_SIZE)
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    ciphertext, tag = cipher.encrypt_and_digest(array.tobytes())
    return {
        "shape": list(array.shape),
        "dtype": str(array.dtype),
        "nonce": nonce,
        "tag": tag,
        "ciphertext": ciphertext,
    }

def decrypt_array(data, key=MASTER_KEY):
    if len(key) != KEY_SIZE:
        raise ValueError(f"키 길이는 {KEY_SIZE} bytes여야 합니다.")
    cipher = AES.new(key, AES.MODE_GCM, nonce=data["nonce"])
    plaintext = cipher.decrypt_and_verify(data["ciphertext"], data["tag"])
    return np.frombuffer(plaintext,
                         dtype=np.dtype(data["dtype"])).reshape(data["shape"])

def encrypt_face_jpeg(roi, key, bbox, quality=STREAM_JPEG_QUALITY):
    """얼굴 스트리밍용 — raw 픽셀을 그대로 암호화하면 용량이 너무 커서
    (사람 2~3명만 있어도 프레임당 수십~백KB씩 추가되어 zrok 대역폭을 금방 소모함)
    "먼저 JPEG로 압축 -> 그 압축된 바이트를 암호화"로 바꿈. 압축 후에 암호화하는 거라
    복호화하면 압축했던 바이트가 100% 그대로 나와서 손실 문제 없음(압축→암호화→전송
    →복호화 순서라 손실 압축이 암호문 뒤에서 한 번 더 걸리는 게 아님)."""
    if len(key) != KEY_SIZE:
        raise ValueError(f"키 길이는 {KEY_SIZE} bytes여야 합니다.")
    ok, buf = cv2.imencode(".jpg", roi, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise ValueError("얼굴 JPEG 인코딩 실패")
    nonce = get_random_bytes(GCM_NONCE_SIZE)
    cipher = AES.new(key, AES.MODE_GCM, nonce=nonce)
    ciphertext, tag = cipher.encrypt_and_digest(buf.tobytes())
    return {
        "bbox": [int(v) for v in bbox],
        "nonce": base64.b64encode(nonce).decode("utf-8"),
        "tag": base64.b64encode(tag).decode("utf-8"),
        "encrypted_roi": base64.b64encode(ciphertext).decode("utf-8"),
    }

# ── 얼굴 DB 로드 & 복호화 ──────────────────────────────
def load_db():
    if not os.path.exists("face_db_encrypted.pkl"):
        print("[경고] face_db_encrypted.pkl 없음. 신규 생성합니다.")
        return {}
    with open("face_db_encrypted.pkl", "rb") as f:
        db = pickle.load(f)
    print(f"[DB 로드] 등록 인원: {list(db.keys())}")
    return db

face_db_encrypted = load_db()
face_db = {}
for _name, _encs in face_db_encrypted.items():
    face_db[_name] = [decrypt_array(e, MASTER_KEY) for e in _encs]

# ── 관리 변수 ──────────────────────────────────────────
track_to_name     = {}
name_lock         = threading.Lock()
active_threads    = {}
lost_time         = {}   # track_id별 마지막 목격 시각 — 오래된 트랙 정리에 사용
prev_boxes        = {}
last_compare_time = {}
global_embed_lock = threading.Lock()
reported_fall_ids = set()
fall_since        = {}   # track_id → 낙상 상태가 된 시각 'HH:MM:SS' (젯슨 화면 경고 띠용)
db_lock           = threading.Lock()   # face_db / face_db_encrypted 동시 접근 보호

# 일정 시간 화면에서 사라진 track_id를 주기적으로 정리 (메모리 누수 방지)
TRACK_EXPIRE_SEC = 60.0
CLEANUP_INTERVAL_SEC = 10.0
_last_cleanup_time = time.time()

def cleanup_stale_tracks(now, current_ids):
    global _last_cleanup_time
    if now - _last_cleanup_time < CLEANUP_INTERVAL_SEC:
        return
    _last_cleanup_time = now

    stale_ids = [tid for tid, t in list(lost_time.items())
                 if tid not in current_ids and (now - t) > TRACK_EXPIRE_SEC]
    if not stale_ids:
        return

    stale_set = set(stale_ids)
    for tid in stale_ids:
        with name_lock:
            track_to_name.pop(tid, None)
        active_threads.pop(tid, None)
        prev_boxes.pop(tid, None)
        last_compare_time.pop(tid, None)
        stable_id_boxes.pop(tid, None)
        reported_fall_ids.discard(tid)
        lost_time.pop(tid, None)
        fall_since.pop(tid, None)
        fall_detector.remove(tid)   # 낙상 판정기의 이력도 정리 (빠져 있어서 장시간 운영 시 계속 쌓였음)

    # 정리된 stable_id를 가리키던 raw_id -> stable_id 매핑도 함께 제거
    for raw_id in [rid for rid, sid in list(stable_id_map.items()) if sid in stale_set]:
        stable_id_map.pop(raw_id, None)

    print(f"[정리] {TRACK_EXPIRE_SEC:.0f}초 이상 미검출된 트랙 {len(stale_ids)}개 정리 완료")

def reset_all_tracks():
    """영상을 처음부터 다시 틀 때 모든 트랙과 낙상 판정 이력을 지움.
    안 지우면 끝 장면의 '넘어진 사람'과 첫 장면의 '서 있는 사람'이 같은 번호로 이어져
    낙상 상태가 남거나, 6초 묶음 규칙 때문에 다음 낙상 알림이 안 갈 수 있다."""
    ids = set(lost_time) | set(stable_id_boxes)
    for tid in ids:
        with name_lock:
            track_to_name.pop(tid, None)
        active_threads.pop(tid, None)
        prev_boxes.pop(tid, None)
        last_compare_time.pop(tid, None)
        stable_id_boxes.pop(tid, None)
        reported_fall_ids.discard(tid)
        lost_time.pop(tid, None)
        fall_detector.remove(tid)
    stable_id_map.clear()
    fall_since.clear()

fall_detector = FallDetector(verbose=True, frame_size=PROC_SIZE)

# ── 0.1초 즉시 DB 기록 및 관리자/보호자 원격 FCM 푸시 발송 ──
def send_instant_fall_event(resident_name, doc_id_str, case_type='case1'):
    try:
        now_ts = time.time()
        now_str = time.strftime("%Y-%m-%d %H:%M:%S")
        name_str = resident_name if (resident_name and resident_name not in ["...", "Unknown"]) else "미식별 입소자"

        # 1. Firestore REST API로 낙상 이력 저장
        url = f"https://firestore.googleapis.com/v1/projects/{FCM_PROJECT_ID}/databases/(default)/documents/fall_events?documentId={doc_id_str}"
        payload = {
            "fields": {
                "residentId": {"stringValue": "res_" + str(int(now_ts))},
                "residentName": {"stringValue": name_str},
                "time": {"stringValue": now_str},
                "caseType": {"stringValue": case_type},
                "confirmed": {"booleanValue": False}
            }
        }
        res = requests.post(url, json=payload, headers=_fs_headers(), timeout=3)
        if res.status_code in [200, 201]:
            print(f"[⚡ 0.1초 즉시 DB 기록] {name_str} ({now_str})")

        # 2. 입소자 ID-성함 매핑 테이블 조회 (보호자 담당 입소자 정밀 비교용)
        res_map = {}
        try:
            r_res = requests.get(f"https://firestore.googleapis.com/v1/projects/{FCM_PROJECT_ID}/databases/(default)/documents/residents", headers=_fs_headers(), timeout=3)
            if r_res.status_code == 200:
                for r_doc in r_res.json().get("documents", []):
                    r_id = r_doc.get("name", "").split("/")[-1]
                    r_fields = r_doc.get("fields", {})
                    r_name = r_fields.get("name", {}).get("stringValue", "")
                    if r_id and r_name:
                        res_map[r_id] = r_name
        except Exception:
            pass

        # 3. 구글 FCM v1 원격 푸시 송신 (중복 없는 '입소자' 문구 서식 적용)
        try:
            users_url = f"https://firestore.googleapis.com/v1/projects/{FCM_PROJECT_ID}/databases/(default)/documents/users"
            users_res = requests.get(users_url, headers=_fs_headers(), timeout=3)
            if users_res.status_code == 200:
                user_docs = users_res.json().get("documents", [])
                access_token = get_fcm_access_token()
                fcm_v1_url = f"https://fcm.googleapis.com/v1/projects/{FCM_PROJECT_ID}/messages:send"
                headers = {
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json; UTF-8"
                }

                # 알림 본문 문구 중복 정돈
                body_text = f"{name_str}의 낙상 사고가 감지되었습니다! ({now_str})" if name_str.endswith("입소자") else f"{name_str} 입소자의 낙상 사고가 감지되었습니다! ({now_str})"

                _sent_tokens = set()   # 같은 기기로 중복 푸시 방지
                for doc in user_docs:
                    try:
                        fields = doc.get("fields", {})
                        token = fields.get("fcmToken", {}).get("stringValue", "")
                        role = fields.get("role", {}).get("stringValue", "guardian")
                        assigned_array = fields.get("assignedResidents", {}).get("arrayValue", {}).get("values", [])

                        assigned_ids = [item.get("stringValue", "") for item in assigned_array]
                        assigned_names = [res_map.get(aid, aid) for aid in assigned_ids]

                        if not token or token in _sent_tokens:
                            continue

                        # 권한 검사 및 타이틀 분리
                        should_push = False
                        push_title = ""

                        if role == 'admin':
                            should_push = True
                            push_title = "🚨 [Blurking] 낙상 사고 발생! (관리자)"
                        else:
                            if name_str in ["미식별 입소자", "Unknown"] or len(assigned_ids) == 0:
                                should_push = True
                                push_title = "🚨 [Blurking] 낙상 사고 발생! (보호자)"
                            else:
                                if name_str in assigned_names or any(name_str == res_map.get(aid, "") for aid in assigned_ids) or name_str in assigned_ids:
                                    should_push = True
                                    push_title = "🚨 [Blurking] 낙상 사고 발생! (보호자)"

                        if should_push:
                            _sent_tokens.add(token)
                            fcm_payload = {
                                "message": {
                                    "token": token,
                                    "notification": {
                                        "title": push_title,
                                        "body": body_text
                                    },
                                    "android": {
                                        "priority": "high",
                                        "notification": {
                                            "channel_id": "fall_detection_channel",
                                            "sound": "default"
                                        }
                                    },
                                    "data": {
                                        "residentName": name_str,
                                        "time": now_str,
                                        "click_action": "FLUTTER_NOTIFICATION_CLICK"
                                    }
                                }
                            }
                            f_res = requests.post(fcm_v1_url, json=fcm_payload, headers=headers, timeout=2)
                            if f_res.status_code == 200:
                                print(f"[FCM v1 푸시 성공] 수신자: {role} ({token[:10]}...) -> {push_title}")
                    except Exception as user_e:
                        print(f"[유저 푸시 에러 스킵] {user_e}")
        except Exception as fcm_err:
            print(f"[FCM v1 푸시 오버헤드 오류] {fcm_err}")

    except Exception as e:
        print(f"[즉시 알림 기록 실패] {e}")

# ── 원인 분석 영상 (낙상 판정 순간 기준 앞 CLIP_PRE_SEC초 + 뒤 CLIP_POST_SEC초) 자동 생성 ─────
CLIP_FPS = 25.0
CLIP_MAGIC = b"BKC1"   # 암호화 원인 분석 영상 파일(.bkc) 머리말


def _resample(frames, target_fps=CLIP_FPS):
    """(t, 데이터) 목록을 시각 기준 정속으로 다시 뽑음 → (데이터 목록, 길이초)"""
    frames = sorted(frames, key=lambda x: x[0])
    if not frames:
        return [], 0.0
    t_start, t_end = frames[0][0], frames[-1][0]
    duration = max(1.0, t_end - t_start)
    num_out = max(1, int(duration * target_fps))
    resampled, j = [], 0
    for i in range(num_out):
        target_t = t_start + i / target_fps
        while j + 1 < len(frames) and frames[j + 1][0] <= target_t:
            j += 1
        resampled.append(frames[j][1])
    return resampled, duration


def _payload_jpeg(payload):
    """송출 패킷에서 블러 화면 JPEG 만 꺼냄"""
    n = struct.unpack(">I", payload[:4])[0]
    return payload[4:4 + n]


def _write_enc_clip(frames, path):
    """(신규) 송출 패킷 목록을 .bkc 파일로 저장: 'BKC1' + ([4B 길이][패킷]) × 프레임.
    파일 안에는 블러 화면과 암호화된 얼굴만 있어서, 저장된 상태로도 키 없이는 얼굴을 볼 수 없다."""
    res, duration = _resample(frames)
    if not res:
        return 0
    with open(path, "wb") as f:
        f.write(CLIP_MAGIC)
        for p in res:
            f.write(struct.pack(">I", len(p)) + p)
    return len(res)


def _write_clip(frames, video_path, target_fps=CLIP_FPS):
    """(t, JPEG bytes) 목록을 시각 기준 정속(25fps)으로 맞춰 mp4 로 저장. 성공하면 (코덱, 길이), 실패면 (None, 0)
    (수정) 코덱이 없으면 VideoWriter 가 조용히 실패해서 빈 파일을 만들었음
           → 코덱을 차례로 시도하고, 다 쓴 뒤 실제로 다시 읽히는지 확인"""
    resampled, duration = _resample(frames, target_fps)
    if not resampled:
        return None, 0.0
    for cc in ("mp4v", "avc1", "H264"):
        out = cv2.VideoWriter(video_path, cv2.VideoWriter_fourcc(*cc), target_fps, PROC_SIZE)
        if not out.isOpened():
            out.release()
            continue
        for jpeg_bytes in resampled:
            f = cv2.imdecode(np.frombuffer(jpeg_bytes, np.uint8), cv2.IMREAD_COLOR)
            if f is not None:
                if (f.shape[1], f.shape[0]) != PROC_SIZE:
                    f = cv2.resize(f, PROC_SIZE)
                out.write(f)
        out.release()
        chk = cv2.VideoCapture(video_path)
        readable = chk.isOpened() and chk.read()[0]
        chk.release()
        if readable:
            return cc, duration
    return None, 0.0


def record_fall_clip_and_update(doc_id_str, past_frames, past_enc=None):
    """낙상 원인 분석 영상을 세 가지로 만든다 (길이는 CLIP_PRE_SEC + CLIP_POST_SEC).
         fall_….bkc       암호화본: 블러 화면 + 얼굴별 암호 패킷 (앱 다시보기 /fall_clip — 실시간 영상과 같은 원리,
                          관리자는 모든 얼굴, 보호자는 담당 입소자 얼굴만 선명)
         fall_….mp4       원본 (관리자 내려받기)
         fall_…_blur.mp4  얼굴 블러본 (보호자 내려받기)
    주소는 원본 이름 하나만 저장하고, 서버가 주소·역할에 맞는 파일을 보낸다."""
    try:
        # 1. 후속 CLIP_POST_SEC초 프레임 수집 (실제 타임스탬프 기록) — 원본·송출 패킷 둘 다
        future_frames, future_enc = [], []
        start_wait = time.time()
        while time.time() - start_wait < CLIP_POST_SEC:
            time.sleep(0.04)
            now = time.time()
            if len(ring_buffer) > 0:
                future_frames.append((now, ring_buffer[-1][1]))
            if len(ring_buffer_enc) > 0:
                future_enc.append((now, ring_buffer_enc[-1][1]))
        enc_frames = (past_enc or []) + future_enc

        os.makedirs("fall_videos", exist_ok=True)
        # (수정) 같은 초에 두 건이면 파일이 덮어써졌고, 시각만으로 된 이름은 추측하기 쉬웠음
        #        → 문서 ID(시각_track) + 무작위 8자리.  블러본은 같은 이름 뒤에 _blur
        stem = f"fall_{doc_id_str.replace('event_', '', 1)}_{secrets.token_hex(4)}"
        video_filename = stem + ".mp4"
        video_path = os.path.join("fall_videos", video_filename)

        ok_codec, duration = _write_clip(past_frames + future_frames, video_path)
        if ok_codec is None:
            print(f"[원인 분석 영상 실패] 영상 파일을 만들 수 있는 코덱이 없습니다 (mp4v/avc1/H264 모두 실패). "
                  f"python3 check_codec.py 로 확인하세요. 낙상 기록은 남지만 영상 다시보기는 안 됩니다.")
            return
        print(f"[원인 분석 영상 인코딩 완료] 원본(관리자용) 코덱 {ok_codec}, 길이={duration:.1f}s: {video_path}")

        enc_path = os.path.join("fall_videos", stem + ".bkc")
        n_enc = _write_enc_clip(enc_frames, enc_path)
        if n_enc:
            print(f"[원인 분석 영상 인코딩 완료] 암호화본(앱 다시보기, {n_enc}프레임): {enc_path}")
        else:
            print("[원인 분석 영상 경고] 암호화본을 만들지 못했습니다 — 앱 다시보기는 원본/블러본으로 대신 재생")

        blur_path = os.path.join("fall_videos", stem + "_blur.mp4")
        blur_codec, _ = _write_clip([(t, _payload_jpeg(p)) for t, p in enc_frames], blur_path)
        if blur_codec:
            print(f"[원인 분석 영상 인코딩 완료] 얼굴 블러본(보호자 내려받기): {blur_path}")
        else:
            print("[원인 분석 영상 경고] 얼굴 블러본을 만들지 못해 보호자는 내려받기를 할 수 없습니다")

        # 3. Firestore 문서에 비디오 주소 저장
        # (수정) 예전에는 그때의 zrok 주소를 통째로 저장해서, 서버를 다시 켜 주소가 바뀌면 옛 기록 영상이 안 열렸음
        #        → 경로만 저장. 앱이 로그인 후 읽은 현재 서버 주소를 앞에 붙여서 연다 (앱 코드가 이미 그렇게 처리)
        video_stream_url = f"/fall_video_stream/{video_filename}"

        url = f"https://firestore.googleapis.com/v1/projects/{FCM_PROJECT_ID}/databases/(default)/documents/fall_events/{doc_id_str}?updateMask.fieldPaths=videoUrl"
        payload = {
            "fields": {
                "videoUrl": {"stringValue": video_stream_url}
            }
        }
        res = requests.patch(url, json=payload, headers=_fs_headers(), timeout=5)
        if res.status_code == 200:
            print(f"[Firestore 비디오 연동] 원인 분석 영상 주소 연결 완료: {video_stream_url}")
        else:
            print(f"[Firestore 비디오 연동 실패] status={res.status_code} {res.text[:200]}")
    except Exception as e:
        print(f"[원인 분석 영상 기록 에러] {e}")

# ── ID 안정화 ──────────────────────────────────────────
stable_id_map   = {}
stable_id_boxes = {}
next_stable_id  = [1]

def calc_iou(box1, box2):
    x1 = max(box1[0], box2[0]); y1 = max(box1[1], box2[1])
    x2 = min(box1[2], box2[2]); y2 = min(box1[3], box2[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    a1 = (box1[2] - box1[0]) * (box1[3] - box1[1])
    a2 = (box2[2] - box2[0]) * (box2[3] - box2[1])
    union = a1 + a2 - inter
    return inter / union if union > 0 else 0

def get_stable_id(raw_id, box, iou_thresh=0.3):
    if raw_id in stable_id_map:
        return stable_id_map[raw_id]
    best_sid, best_iou = None, iou_thresh
    for sid, sbox in stable_id_boxes.items():
        v = calc_iou(box, sbox)
        if v > best_iou:
            best_iou, best_sid = v, sid
    if best_sid is not None:
        stable_id_map[raw_id] = best_sid
        return best_sid
    new_sid = next_stable_id[0]
    next_stable_id[0] += 1
    stable_id_map[raw_id] = new_sid
    return new_sid

# ── 얼굴 인식 ──────────────────────────────────────────
def get_adaptive_threshold(face_size):
    if face_size < 40:   return 0.65
    elif face_size < 80: return 0.55
    else:                return 0.45

def compare_face(person_crop, track_id, start_x, start_y):
    try:
        h, w = person_crop.shape[:2]
        if h < 120 or w < 80:
            scale = max(120 / h, 80 / w)
            person_crop = cv2.resize(person_crop,
                                     (int(w * scale), int(h * scale)),
                                     interpolation=cv2.INTER_CUBIC)
        faces = app_face.get(person_crop)
        if not faces:
            return

        face = max(faces, key=lambda f: f.det_score)
        if face.det_score < 0.3:
            return

        emb = face.embedding
        thresh = get_adaptive_threshold(face.bbox[2] - face.bbox[0])

        best_name, best_dist = "Unknown", 1.0
        with db_lock:   # /register, /clear_face_db와 동시에 face_db가 바뀌는 것을 방지
            for name, embs in face_db.items():
                dists = [1 - np.dot(emb, e) / (np.linalg.norm(emb) * np.linalg.norm(e))
                         for e in embs]
                m = min(dists) if dists else 1.0
                if m < thresh and m < best_dist:
                    best_dist, best_name = m, name

        # "Unknown"은 등록 안 된 사람이 화면에 있는 한 COMPARE_INTERVAL마다
        # 계속 찍혀서 콘솔을 도배함 — 실제로 누군가 식별됐을 때만 로그를 남김.
        if best_name != "Unknown":
            print(f"[비교] track_id={track_id} -> {best_name} (dist={best_dist:.3f})")
        with name_lock:
            # 이미 실제 이름이 들어가 있으면(관리자 수동 배정 포함) 늦게 끝난 비교
            # 스레드 결과로 덮어쓰지 않음 — 수동 배정이 레이스 컨디션으로 깨지는 것 방지
            if track_to_name.get(track_id, "...") in ["...", "Unknown"]:
                track_to_name[track_id] = best_name

    except Exception as e:
        print(f"비교 오류: {e}")
    finally:
        global_embed_lock.release()

# ══════════════════════════════════════════════════════
# Flask 웹 서버 & API 라우트
# ══════════════════════════════════════════════════════
# onnxruntime CUDA는 처음 보는 스레드마다 cuBLAS/cuDNN 작업공간을 새로 잡아서,
# 비교할 때마다 새 스레드를 만들면 젯슨 메모리가 바닥남 → 작업 스레드 1개만 사용
import queue as _fq
face_job_q = _fq.Queue(maxsize=1)
def _face_worker():
    while True:
        _job = face_job_q.get()
        compare_face(*_job)   # compare_face가 끝에서 global_embed_lock을 해제함
threading.Thread(target=_face_worker, daemon=True).start()

app_flask = Flask(__name__)
CORS(app_flask)

# ── 요청 인증 — blurking_auth.py ─────────────────
# 앱의 Firebase 로그인 토큰으로 관리자/보호자를 구분하고 주소마다 권한을 검사한다.
# PC 뷰어 같은 도구는 고정 API 토큰(config.py 의 API_TOKEN)으로 접속한다(관리자 권한).
#   AUTH_MODE (config.py 또는 환경변수 BLURKING_AUTH_MODE)
#     "log"     : 확인만 하고 막지 않음. 막혔어야 할 요청만 [인증-기록만] 으로 출력 (기본값, 앱 수정 확인용)
#     "enforce" : 토큰 없음·권한 없음을 401/403 으로 막음 (새 앱 확인 후 이걸로 바꿀 것)
#     "off"     : 인증 안 함
import blurking_auth
API_TOKEN = os.environ.get("BLURKING_API_TOKEN") or globals().get("API_TOKEN", "") or ""
AUTH_MODE = os.environ.get("BLURKING_AUTH_MODE") or globals().get("AUTH_MODE", "log")
blurking_auth.install(app_flask, _fs_headers, FCM_PROJECT_ID, API_TOKEN, AUTH_MODE,
                      globals().get("GUARDIAN_CAN_VIEW_FALL_VIDEO", True))

# 프레임 자체 대신, "이미 인코딩된 베이스 JPEG + 얼굴별 암호화 패킷"을 캐싱해서
# 뷰어 수와 무관하게 메인 루프에서 프레임당 1회만 만들어둠. 관리자/보호자용을
# 서버에서 분리해서 만드는 건 더 이상 안 함(교수님 피드백) — 영상은 1개뿐이고,
# 그 안의 얼굴들을 "누구 키로 복호화할 수 있는지"로만 관리자/보호자가 구분됨.
latest_base_jpeg = None
latest_face_packets = []
frame_lock = threading.Lock()
public_tunnel_url = ""

# ══════════════════════════════════════════════════════
# 얼굴별 암호화 키 관리.
#  - 등록된 입소자: 본인 전용 키로 얼굴만 암호화 → 그 입소자를 담당하는 보호자 +
#    관리자만 복호화 가능.
#  - 미등록자(방문자/직원 등 얼굴 DB에 없는 사람): 관리자 전용 마스터키로 암호화
#    → 관리자 앱만 복호화 가능(보호자 앱은 이 키가 없어서 계속 블러로 보임).
# 전체 영상(베이스 프레임) 자체는 더 이상 암호화하지 않음 — 얼굴은 이미 기본적으로
# 블러 처리돼 있어서, 그 위에 통째로 한 번 더 암호화하는 건 중복이라고 판단.
# 키는 Firestore에 저장해서 앱과 공유하고, 서버 재시작 시 같은 키를 계속 읽어옴.
# ══════════════════════════════════════════════════════
def _get_or_create_admin_master_key():
    url = f"https://firestore.googleapis.com/v1/projects/{FCM_PROJECT_ID}/databases/(default)/documents/app_config/keys"
    try:
        res = requests.get(url, headers=_fs_headers(), timeout=5)
        if res.status_code == 200:
            b64 = res.json().get("fields", {}).get("adminMasterKey", {}).get("stringValue", "")
            if b64:
                print("[관리자 마스터키] Firestore에서 기존 키 로드 완료")
                return base64.b64decode(b64)
    except Exception as e:
        print(f"[관리자 마스터키] Firestore 조회 실패 ({e}) - 신규 생성 시도")

    key = secrets.token_bytes(32)
    try:
        payload = {"fields": {"adminMasterKey": {"stringValue": base64.b64encode(key).decode()}}}
        requests.patch(url, params={"updateMask.fieldPaths": "adminMasterKey"}, json=payload, headers=_fs_headers(), timeout=5)
        print("[관리자 마스터키] 신규 생성 및 Firestore 저장 완료")
    except Exception as e:
        print(f"[관리자 마스터키] Firestore 저장 실패 - 이번 실행에서만 로컬로 사용됩니다: {e}")

    return key

ADMIN_MASTER_KEY = _load_or_create_key("adminMasterKey", "관리자 마스터키")

RESIDENT_KEYS_URL = f"https://firestore.googleapis.com/v1/projects/{FCM_PROJECT_ID}/databases/(default)/documents/app_config/resident_keys"

def _save_resident_keys_to_firestore(keys):
    """resident_keys 딕셔너리 전체를 Firestore에 통째로(full replace) 저장.
    주의: updateMask.fieldPaths를 쓰지 않는다 — 입소자 이름(한글)을 그대로 넘기면
    Firestore REST의 field path 문법(영문/숫자/_ 가 아니면 백틱 escape 필요)을 어겨서
    400이 나는데, requests.patch()는 HTTP 에러에도 예외를 던지지 않아 실패가 콘솔에
    "성공"으로 잘못 찍히는 버그가 있었음. updateMask 없이 PATCH하면 Firestore가
    문서 전체를 교체(set)하므로 이름에 어떤 문자가 들어있어도 안전함."""
    try:
        payload = {"fields": {n: {"stringValue": base64.b64encode(k).decode()} for n, k in keys.items()}}
        res = requests.patch(RESIDENT_KEYS_URL, json=payload, headers=_fs_headers(), timeout=5)
        if res.status_code == 200:
            blurking_auth.sync_resident_key_docs(keys)   # 보호자용 사람별 키 문서도 갱신
            return True
        print(f"[입소자 키] Firestore 저장 실패 — status={res.status_code} body={res.text[:200]}")
        return False
    except Exception as e:
        print(f"[입소자 키] Firestore 저장 실패 - 이번 실행에서만 로컬로 사용됩니다: {e}")
        return False

def _get_or_create_resident_keys(names):
    """입소자 이름별 얼굴 복호화 키를 Firestore(app_config/resident_keys)에서 불러오거나,
    없는 이름이 있으면 새로 생성해서 저장. 서버 기동 시 한 번에 일괄 처리."""
    keys = {}
    try:
        res = requests.get(RESIDENT_KEYS_URL, headers=_fs_headers(), timeout=5)
        if res.status_code == 200:
            for name, v in res.json().get("fields", {}).items():
                b64 = v.get("stringValue", "")
                if b64:
                    keys[name] = base64.b64decode(b64)
            print(f"[입소자 키] Firestore에서 기존 키 {len(keys)}건 로드 완료")
        elif res.status_code != 404:
            print(f"[입소자 키] Firestore 조회 실패 — status={res.status_code} body={res.text[:200]}")
    except Exception as e:
        print(f"[입소자 키] Firestore 조회 실패 ({e})")

    new_names = [n for n in names if n not in keys]
    for n in new_names:
        keys[n] = secrets.token_bytes(32)

    if new_names:
        if _save_resident_keys_to_firestore(keys):
            print(f"[입소자 키] 신규 생성 {len(new_names)}건 Firestore 저장 완료")

    return keys

resident_keys = _get_or_create_resident_keys(list(face_db.keys()))
blurking_auth.sync_resident_key_docs(resident_keys)   # 시작할 때 사람별 키 문서 맞추기

def _pack_face_packet(p):
    """암호화된 얼굴 패킷 1개를 바이너리로 직렬화: bbox(uint16×4) + nonce(12B) + tag(16B)
    + 암호문 길이(4B) + 암호문. 입소자 이름 등 신원 정보는 전혀 포함하지 않음 —
    보는 쪽이 자기 키로 복호화를 "시도"해봐야만 누구인지 알 수 있음."""
    x1, y1, x2, y2 = p["bbox"]
    nonce = base64.b64decode(p["nonce"])
    tag = base64.b64decode(p["tag"])
    ct = base64.b64decode(p["encrypted_roi"])
    return (struct.pack(">HHHH", x1, y1, x2, y2) + nonce + tag +
            struct.pack(">I", len(ct)) + ct)

def _build_stream_payload(jpeg_bytes, face_packets):
    """[베이스 JPEG 길이(4B)+바이트] + [얼굴 패킷 개수(2B)] + [얼굴 패킷들...]
    교수님 피드백: 베이스 영상(이미 모든 얼굴이 블러 처리됨)까지 통째로 한 번 더
    암호화하는 건 중복이라고 판단해서 더 이상 안 함. 얼굴 각각은 이미 암호화돼 있음."""
    body = struct.pack(">I", len(jpeg_bytes)) + jpeg_bytes
    body += struct.pack(">H", len(face_packets))
    for p in face_packets:
        body += _pack_face_packet(p)
    return body

@app_flask.route("/health", methods=["GET"])
@app_flask.route("/", methods=["GET"])
def health_check():
    active_count = len(current_ids) if 'current_ids' in globals() and current_ids else 0
    return jsonify({
        "status": "ok",
        "message": "Blurking Jetson Orin Nano AI Server Running",
        "detected_people_count": active_count,
        "registered_people": list(face_db.keys())
    }), 200

def generate():
    # 관리자/보호자 구분 없이 모두에게 동일한 패킷을 전송. 역할 구분은 더 이상
    # 서버가 하지 않고, 각 앱이 들고 있는 얼굴별 키로 알아서 결정함.
    while True:
        time.sleep(0.04)
        with frame_lock:
            jpeg_bytes = latest_base_jpeg
            packets = latest_face_packets
        if jpeg_bytes is None:
            continue
        payload = _build_stream_payload(jpeg_bytes, packets)
        yield struct.pack(">I", len(payload)) + payload

@app_flask.route("/stream")
@app_flask.route("/stream_admin")
@app_flask.route("/stream_guardian")
@app_flask.route("/video")
def video_unified():
    return Response(generate(), mimetype="application/octet-stream")

# 관리자가 현재 화면에 보이는 사람들의 위치/인식 상태를 확인하기 위한 API.
# 영상 자체에는 더 이상 박스/이름이 없으므로, 관리자 앱이 이 정보로 화면 위에 투명한
# 탭 영역만 그려서 "이 사람 수동으로 배정하기" UI를 만들 수 있게 해줌.
@app_flask.route("/current_tracks", methods=["GET"])
def current_tracks_api():
    try:
        with name_lock:
            names_snapshot = dict(track_to_name)
        visible_ids = current_ids if 'current_ids' in globals() and current_ids else set()
        tracks = [
            {"trackId": tid, "bbox": list(box), "name": names_snapshot.get(tid, "...")}
            for tid, box in list(stable_id_boxes.items())
            if tid in visible_ids
        ]
        return jsonify({"tracks": tracks}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# 얼굴 인식이 실패해서 "Unknown"으로 뜨는 입소자를 관리자가 수동으로 배정.
# 한 번 배정하면 이름이 "..."/"Unknown"이 아니게 되므로, 그 즉시 자동 재인식 로직이
# 더 이상 이 track_id를 건드리지 않음(메인 루프의 already_named 체크가 자동으로 막아줌).
@app_flask.route("/assign_identity", methods=["POST"])
def assign_identity_api():
    try:
        data = request.get_json() or {}
        track_id = data.get("trackId")
        name = data.get("name")
        if track_id is None or not name:
            return jsonify({"error": "trackId와 name이 필요합니다."}), 400
        if name not in face_db:
            return jsonify({"error": f"'{name}'은 등록된 입소자가 아닙니다."}), 400

        with name_lock:
            track_to_name[int(track_id)] = name

        # 해당 입소자의 얼굴 복호화 키가 아직 없으면 생성(이론상 거의 없음 - 방어 코드)
        if name not in resident_keys:
            resident_keys[name] = secrets.token_bytes(32)
            if _save_resident_keys_to_firestore(resident_keys):
                print(f"[입소자 키] {name} 신규 키 생성 및 Firestore 저장 완료")

        print(f"[수동 배정] track_id={track_id} -> {name} (관리자 수동 지정)")
        return jsonify({"success": True}), 200
    except Exception as e:
        return jsonify({"error": str(e)}), 500

# 원인 분석 영상 — 역할별 파일 선택 / 재생 / 앱 다시보기(/fall_clip) / 내려받기
def _pick_fall_video(filename):
    """(신규) 요청한 사람의 역할로 파일을 고름: 관리자 → 원본, 그 밖(보호자 등) → 얼굴 블러본.
    파일 이름을 바꿔 요청해도 보호자는 원본을 받을 수 없다. (path, None) 또는 (None, 오류 응답)"""
    # (보안) "../" 같은 경로로 fall_videos 폴더 밖 파일을 열지 못하게 파일 이름만 사용
    safe_name = os.path.basename(filename)
    if safe_name != filename or not safe_name.lower().endswith(".mp4"):
        return None, (jsonify({"error": "잘못된 파일 이름입니다."}), 400)
    stem = safe_name[:-4]
    if stem.endswith("_blur"):
        stem = stem[:-5]
    is_admin = getattr(g, "auth_role", None) == "admin"
    name = stem + (".mp4" if is_admin else "_blur.mp4")
    video_path = os.path.join("fall_videos", name)
    if not os.path.isfile(video_path):
        msg = "영상을 찾을 수 없습니다." if is_admin else "보호자용(얼굴 블러) 영상이 없습니다."
        return None, (jsonify({"error": msg}), 404)
    return video_path, None


@app_flask.route("/fall_video_stream/<path:filename>")
def fall_video_stream(filename):
    video_path, err = _pick_fall_video(filename)
    if err:
        return err

    def generate_mp4_mjpeg_stream():
        cap_v = cv2.VideoCapture(video_path)
        n_read = 0
        while cap_v.isOpened():
            ret, frame_v = cap_v.read()
            if not ret:
                # (수정) 읽을 수 없는 파일이면 처음으로 되감기를 끝없이 반복하며 CPU 를 다 썼음 → 중단
                if n_read == 0:
                    print(f"[원인 분석 영상] 파일을 읽을 수 없습니다: {video_path}")
                    break
                n_read = 0
                cap_v.set(cv2.CAP_PROP_POS_FRAMES, 0)
                continue
            n_read += 1
            ret, buf = cv2.imencode(".jpg", frame_v, [cv2.IMWRITE_JPEG_QUALITY, 50])
            if ret:
                yield (b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + buf.tobytes() + b"\r\n")
            time.sleep(0.04)
        cap_v.release()

    return Response(generate_mp4_mjpeg_stream(), mimetype="multipart/x-mixed-replace; boundary=frame")

# (신규) 앱 다시보기용 암호화 원인 분석 영상 — 실시간 /stream 과 같은 형식(블러 화면 + 얼굴별 암호 패킷)으로
#        25fps 반복 재생. 앱이 가진 키로 풀리는 얼굴만 선명하게 보임(관리자: 전체, 보호자: 담당 입소자).
#        암호화본이 없는 예전 기록은 역할별 mp4(관리자 원본 / 보호자 블러본)를 같은 형식으로 바꿔 보냄.
@app_flask.route("/fall_clip/<path:filename>")
def fall_clip_stream(filename):
    safe_name = os.path.basename(filename)
    if safe_name != filename or not safe_name.lower().endswith((".mp4", ".bkc")):
        return jsonify({"error": "잘못된 파일 이름입니다."}), 400
    stem = safe_name.rsplit(".", 1)[0]
    if stem.endswith("_blur"):
        stem = stem[:-5]
    bkc = os.path.join("fall_videos", stem + ".bkc")

    if os.path.isfile(bkc):
        def gen_bkc():
            with open(bkc, "rb") as f:
                if f.read(4) != CLIP_MAGIC:
                    return
                n_sent = 0
                while True:
                    hdr = f.read(4)
                    if len(hdr) < 4:
                        if n_sent == 0:
                            return
                        f.seek(len(CLIP_MAGIC)); n_sent = 0          # 끝 → 처음부터 반복
                        continue
                    n = struct.unpack(">I", hdr)[0]
                    payload = f.read(n)
                    if len(payload) < n:
                        f.seek(len(CLIP_MAGIC)); n_sent = 0
                        continue
                    n_sent += 1
                    yield hdr + payload
                    time.sleep(1.0 / CLIP_FPS)
        return Response(gen_bkc(), mimetype="application/octet-stream")

    video_path, err = _pick_fall_video(stem + ".mp4")
    if err:
        return err

    def gen_mp4():
        cap_v = cv2.VideoCapture(video_path)
        n_read = 0
        while cap_v.isOpened():
            ok, fr = cap_v.read()
            if not ok:
                if n_read == 0:
                    break
                n_read = 0
                cap_v.set(cv2.CAP_PROP_POS_FRAMES, 0)
                continue
            n_read += 1
            ok, buf = cv2.imencode(".jpg", fr, [cv2.IMWRITE_JPEG_QUALITY, 50])
            if ok:
                p = _build_stream_payload(buf.tobytes(), [])
                yield struct.pack(">I", len(p)) + p
            time.sleep(1.0 / CLIP_FPS)
        cap_v.release()
    return Response(gen_mp4(), mimetype="application/octet-stream")

# (신규) 원인분석 영상 mp4 파일 내려받기 — 앱의 "동영상 저장" 버튼이 쓰는 주소.
# 이전 서버에는 이 주소가 없어서 앱의 다운로드가 404 로 실패했다.
@app_flask.route("/fall_videos/<path:filename>")
def fall_video_download(filename):
    video_path, err = _pick_fall_video(filename)        # (수정) 내려받기도 역할별 파일
    if err:
        return err
    return send_file(os.path.abspath(video_path), mimetype="video/mp4",
                     as_attachment=True, download_name=os.path.basename(video_path))

# 저장된 원인분석 비디오 전체 영구 삭제 API
@app_flask.route("/clear_fall_videos", methods=["POST", "OPTIONS"])
def clear_fall_videos_api():
    try:
        video_dir = "fall_videos"
        if os.path.exists(video_dir):
            for f in os.listdir(video_dir):
                fp = os.path.join(video_dir, f)
                if os.path.isfile(fp):
                    os.remove(fp)
        print("[낙상 비디오 전체 삭제] 저장된 모든 원인분석 비디오 파일이 삭제되었습니다.")
        return jsonify({"success": True, "message": "모든 낙상 비디오 파일이 삭제되었습니다."}), 200
    except Exception as e:
        print(f"[낙상 비디오 삭제 에러] {e}")
        return jsonify({"error": str(e)}), 500

@app_flask.route("/register", methods=["POST"])
def register_face_api():
    try:
        name = request.form.get("name")
        if not name or "image" not in request.files:
            return jsonify({"error": "이름과 이미지가 올바르게 전송되지 않았습니다."}), 400

        file = request.files["image"]
        img_bytes = file.read()
        nparr = np.frombuffer(img_bytes, np.uint8)
        img = cv2.imdecode(nparr, cv2.IMREAD_COLOR)

        if img is None:
            return jsonify({"error": "이미지를 디코딩할 수 없습니다."}), 400

        faces = app_face.get(img)
        if not faces:
            return jsonify({"error": "이미지에서 얼굴을 감지하지 못했습니다. 더 선명한 얼굴 사진을 촬영해주세요."}), 400

        face = max(faces, key=lambda f: f.det_score)
        emb = face.embedding

        enc_emb = encrypt_array(emb, MASTER_KEY)
        with db_lock:   # compare_face가 face_db를 순회하는 도중 변경되는 것을 방지
            if name not in face_db_encrypted:
                face_db_encrypted[name] = []
                face_db[name] = []

            face_db_encrypted[name].append(enc_emb)
            face_db[name].append(emb)

            with open("face_db_encrypted.pkl", "wb") as f:
                pickle.dump(face_db_encrypted, f)

        # 신규 등록 입소자의 얼굴 암호화 전용 키가 없으면 새로 생성 + Firestore 저장
        if name not in resident_keys:
            resident_keys[name] = secrets.token_bytes(32)
            if _save_resident_keys_to_firestore(resident_keys):
                print(f"[입소자 키] {name} 신규 키 생성 및 Firestore 저장 완료")
        else:
            blurking_auth.sync_resident_key_docs(resident_keys)   # 입소자 문서가 나중에 생긴 경우 대비
        print(f"[얼굴 등록 성공] 입소자 성함: {name}")
        return jsonify({
            "success": True,
            "message": f"{name} 입소자의 얼굴이 성공적으로 등록되었습니다."
        }), 200

    except Exception as e:
        print(f"[얼굴 등록 에러] {e}")
        return jsonify({"error": str(e)}), 500

@app_flask.route("/clear_face_db", methods=["GET", "POST", "OPTIONS"])
def clear_face_db_api():
    try:
        with db_lock:   # compare_face가 face_db를 순회하는 도중 변경되는 것을 방지
            face_db_encrypted.clear()
            face_db.clear()
            track_to_name.clear()
            if os.path.exists("face_db_encrypted.pkl"):
                os.remove("face_db_encrypted.pkl")
        print("[얼굴 DB 초기화] 저장된 모든 얼굴 임베딩 데이터가 성공적으로 삭제되었습니다.")
        return jsonify({
            "success": True,
            "message": "모든 얼굴 임베딩 데이터가 성공적으로 삭제되었습니다."
        }), 200
    except Exception as e:
        print(f"[얼굴 DB 초기화 에러] {e}")
        return jsonify({"error": str(e)}), 500

# 프로덕션에 안 맞는 Flask 개발용 서버(werkzeug) 대신 waitress WSGI 서버 사용.
# waitress가 설치 안 돼있으면 자동으로 기존 개발 서버로 폴백(에러 없이 그대로 동작).
try:
    from waitress import serve as _waitress_serve

    def _run_flask_server():
        _waitress_serve(app_flask, host="0.0.0.0", port=5000, threads=16)

    threading.Thread(target=_run_flask_server, daemon=True).start()
    print("[MJPEG & API] 백엔드 서버(waitress) 시작: http://<이 장치 IP>:5000/stream")
except ImportError:
    threading.Thread(
        target=lambda: app_flask.run(host="0.0.0.0", port=5000,
                                     threaded=True, use_reloader=False),
        daemon=True).start()
    print("[MJPEG & API] 백엔드 서버(Flask 개발 서버) 시작: http://<이 장치 IP>:5000/stream")
    print("[권장] 'pip install waitress'로 설치하면 동시 접속 안정성이 더 좋아집니다.")

# ── 터널 주소(Cloudflare Tunnel)를 Firestore 설정 문서에 기록 → 앱이 자동으로 읽어감 ──
def update_server_url_to_firestore(base_url):
    try:
        # 관리자/보호자 스트림을 서버에서 더 이상 분리하지 않으므로 streamUrl 하나로 통합.
        # streamAdminUrl/streamGuardianUrl은 앱 쪽이 아직 안 바뀐 경우를 위해 당분간 같이 내려줌
        # (셋 다 결국 같은 /stream 주소 — 실제 구분은 각 앱이 가진 키로 결정됨).
        url = (f"https://firestore.googleapis.com/v1/projects/{FCM_PROJECT_ID}"
               f"/databases/(default)/documents/app_config/server"
               f"?updateMask.fieldPaths=baseUrl&updateMask.fieldPaths=streamUrl"
               f"&updateMask.fieldPaths=streamAdminUrl&updateMask.fieldPaths=streamGuardianUrl"
               f"&updateMask.fieldPaths=updatedAt")
        payload = {
            "fields": {
                "baseUrl": {"stringValue": base_url},
                "streamUrl": {"stringValue": f"{base_url}/stream"},
                "streamAdminUrl": {"stringValue": f"{base_url}/stream"},
                "streamGuardianUrl": {"stringValue": f"{base_url}/stream"},
                "updatedAt": {"stringValue": time.strftime("%Y-%m-%d %H:%M:%S")},
            }
        }
        res = requests.patch(url, json=payload, headers=_fs_headers(), timeout=5)
        if res.status_code == 200:
            print(f"[서버 주소 동기화] Firestore app_config/server 문서에 최신 터널 주소 기록 완료: {base_url}")
        else:
            print(f"[서버 주소 동기화 실패] status={res.status_code}, body={res.text[:200]}")
    except Exception as e:
        print(f"[서버 주소 동기화 에러] {e}")

tunnel_proc = None
if ENABLE_TUNNEL and STREAMING:   # 테스트 때는 터널 끔
    # ngrok 무료 계정이 대역폭 0GB인데도 계속 ERR_NGROK_725로 막히는
    # 원인 불명 문제 + Cloudflare Tunnel은 연속 스트리밍에 안 맞아서(끊김) →
    # zrok으로 교체. 하루 5GB, 카드 등록 불필요.
    # 사전 준비(최초 1회, Jetson에서 직접): zrok 설치 후 `./zrok enable <계정토큰>`
    #
    # 세 가지 버그 수정:
    # 1) zrok --headless는 URL을 "https://" 접두사 없이 그냥 호스트네임만
    #    출력함 (예: "xxxxxxxxxxxx.shares.zrok.io") → 정규식에서 https:// 떼고
    #    매칭한 뒤 직접 접두사를 붙여줌.
    # 2) tunnel_proc.stdout.readline()이 출력이 없으면 그 호출 자체에서
    #    무한 대기해버려서, 20초 타임아웃 체크(time.time() < _deadline)가
    #    사실상 동작하지 않고 그대로 멈춰있었음 → 별도 스레드가 큐에 줄 단위로
    #    밀어넣고, 메인 쪽은 큐에서 타임아웃을 두고 꺼내오는 방식으로 변경.
    # 3) zrok은 "진짜 터미널"에 연결된 것으로 보일 때와 아닐 때 동작이 달라서,
    #    일반 파이프(subprocess.PIPE)로 붙이면 터미널이 없다고 보고 멈춰버림
    #    (수동으로 터미널에서 직접 실행하면 잘 됐던 이유). pty(가상 터미널)를
    #    만들어서 그 슬레이브 fd를 표준출력/에러로 넘겨주면 터미널이 있는
    #    것처럼 동작해서 정상적으로 로그를 찍음.
    try:
        import queue as _queue
        import pty as _pty
        import os as _os

        _master_fd, _slave_fd = _pty.openpty()
        tunnel_proc = subprocess.Popen(
            ["./zrok", "share", "public", "--headless", "http://localhost:5000"],
            stdout=_slave_fd, stderr=_slave_fd, close_fds=True
        )
        _os.close(_slave_fd)   # 부모 프로세스 쪽에서는 슬레이브 fd 필요 없음

        _url_pattern = re.compile(r"[a-zA-Z0-9\-]+\.shares?\.zrok\.io")
        _line_q = _queue.Queue()

        def _reader(fd, q):
            buf = b""
            try:
                while True:
                    chunk = _os.read(fd, 1024)
                    if not chunk:
                        break
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        q.put(line.decode(errors="ignore"))
            except OSError:
                pass
        threading.Thread(target=_reader, args=(_master_fd, _line_q), daemon=True).start()

        _deadline = time.time() + 20
        while time.time() < _deadline:
            try:
                line = _line_q.get(timeout=max(0.1, _deadline - time.time()))
            except _queue.Empty:
                break
            m = _url_pattern.search(line)
            if m:
                public_tunnel_url = "https://" + m.group(0)
                break

        if not public_tunnel_url:
            raise RuntimeError("zrok 출력에서 접속 URL을 찾지 못했습니다 (20초 타임아웃)")

        print("=" * 60)
        print(f"[zrok] 외부 접속 주소: {public_tunnel_url}/stream")
        print("=" * 60)
        update_server_url_to_firestore(public_tunnel_url)

        # zrok --headless도 계속 로그를 찍는데, 큐에 쌓인 채로 아무도 안
        # 가져가면 메모리가 계속 늘어나니 백그라운드에서 계속 비워줌 (내용은 버림).
        def _drain_queue(q):
            while True:
                try:
                    q.get(timeout=5)
                except _queue.Empty:
                    continue
        threading.Thread(target=_drain_queue, args=(_line_q,), daemon=True).start()

    except Exception as e:
        print(f"[zrok] 실행/주소 확인 실패: {e}")

# ── 카메라 ─────────────────────────────────────────────
def open_camera():
    """카메라 오픈 로직을 함수로 분리 — 읽기 실패 시 재오픈에도 재사용"""
    backend = cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_V4L2
    c = cv2.VideoCapture(CAMERA_INDEX, backend)
    if not c.isOpened():
        c = cv2.VideoCapture(CAMERA_INDEX)
    if c.isOpened():
        c.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        c.set(cv2.CAP_PROP_FRAME_WIDTH,  CAM_WIDTH)
        c.set(cv2.CAP_PROP_FRAME_HEIGHT, CAM_HEIGHT)
        c.set(cv2.CAP_PROP_FPS, CAM_FPS)
        try:
            c.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        except Exception:
            pass
    return c

if IS_VIDEO_FILE:
    # 영상 파일은 모델 예열이 끝난 뒤에 재생을 시작한다 (먼저 틀면 앞부분이 예열 중에 지나감)
    for _vp in VIDEO_FILES:
        _probe = cv2.VideoCapture(_vp)
        if not _probe.isOpened():
            raise RuntimeError(f"영상 파일을 열 수 없습니다: {_vp}  (경로 확인, 안 되면 H.264 mp4로 변환)")
        _vfps = _probe.get(cv2.CAP_PROP_FPS) or 0
        _vn = _probe.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        _vw = int(_probe.get(cv2.CAP_PROP_FRAME_WIDTH))
        _vh = int(_probe.get(cv2.CAP_PROP_FRAME_HEIGHT))
        print(f"[영상] {os.path.basename(_vp)}  {_vw}x{_vh}  {_vfps:.1f}fps  "
              f"길이 약 {(_vn / _vfps) if _vfps else 0:.1f}초")
        if _vw * _vh > 1920 * 1080 or _vfps > 31:
            print(f"   ↳ [경고] 해상도/FPS가 높아 젯슨이 해독하느라 느려질 수 있음 → 960x540, 30fps 로 변환 권장")
        _probe.release()
    print(f"[영상] {len(VIDEO_FILES)}개 {'무한 반복' if VIDEO_LOOP else '한 번 재생'}  (스페이스: 일시정지/재생, s: 정지, r: 처음부터, n: 다음 영상, c: 카메라로 전환, f: 전체 화면, q: 종료)")
    cap = None
else:
    cap = open_camera()
    if not cap.isOpened():
        raise RuntimeError(f"카메라를 열 수 없습니다: {CAMERA_INDEX}번")
    print(f"[카메라] {int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))}x"
          f"{int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))} 로 열림")

try:
    _warm = np.zeros((PROC_SIZE[1], PROC_SIZE[0], 3), dtype=np.uint8)
    person_model.predict(_warm, verbose=False, imgsz=640)
    face_model.predict(_warm, verbose=False, imgsz=640)
    print("[시스템] 모델 예열 완료")
except Exception as e:
    print(f"[경고] 예열 실패: {e}")

prev_time = time.time()
fps_smooth = 0.0
consecutive_read_fail = 0   # 카메라 연속 읽기 실패 횟수
MAX_READ_FAIL = 30          # 이 횟수 이상 연속 실패하면 장치 재오픈 시도

if IS_VIDEO_FILE:
    reader = _VideoFileReader(VIDEO_FILES, loop=VIDEO_LOOP, gap_sec=VIDEO_LOOP_GAP_SEC)
else:
    reader = _LatestFrameReader(cap) if THREADED_CAPTURE else None
_seen_loop = 0
_ring_i = 0

# ── 일시정지 / 정지 / 다음 영상 ─────────────────
LOCAL_WINDOW   = "Blurking - Jetson (LOCAL ONLY)"
LOCAL_VIEW_SIZE = globals().get("LOCAL_VIEW_SIZE", (1280, 720))   # 젯슨 화면 창 크기 (f: 전체 화면)
_fullscreen    = False
if SHOW_LOCAL_VIEW:
    try:
        cv2.namedWindow(LOCAL_WINDOW, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(LOCAL_WINDOW, int(LOCAL_VIEW_SIZE[0]), int(LOCAL_VIEW_SIZE[1]))
    except Exception as e:
        print(f"[화면] 창 만들기 실패 (모니터 없이 실행 중이면 SHOW_LOCAL_VIEW = False): {e}")

def _toggle_fullscreen():
    global _fullscreen
    _fullscreen = not _fullscreen
    try:
        cv2.setWindowProperty(LOCAL_WINDOW, cv2.WND_PROP_FULLSCREEN,
                              cv2.WINDOW_FULLSCREEN if _fullscreen else cv2.WINDOW_NORMAL)
    except Exception:
        pass
_paused_total  = 0.0    # 지금까지 멈춰 있던 시간 합계 — 낙상 판정기에는 이만큼 뺀 시각을 넣어서
_pause_started = None   #   다시 재생할 때 시간이 튀어 엉뚱한 낙상이 잡히지 않게 함
_pause_view    = None   # 멈춰 있는 동안 젯슨 화면에 띄울 그림

def _make_pause_view(msg, base=None):
    global _pause_view
    img = base.copy() if base is not None else np.zeros((PROC_SIZE[1], PROC_SIZE[0], 3), dtype=np.uint8)
    H, W = img.shape[:2]
    _ov_blend(img, 0, H - 48, W, H, OV_DARK, 0.85)
    _ov_put(img, (16, H - 38), msg, 24, True)
    _pause_view = img

def _player_status():
    if src_mode != "video":
        return "카메라 입력   q: 종료"
    name = os.path.basename(reader.paths[reader.idx])
    return (f"영상 {reader.idx + 1}/{len(reader.paths)}: {name}   "
            f"스페이스 일시정지 · s 정지 · r 처음부터 · n 다음 · q 종료")

def _resume():
    global _paused_total, _pause_started, prev_time
    if _pause_started is not None:
        _paused_total += time.time() - _pause_started
    _pause_started = None
    prev_time = time.time()          # FPS 표시가 튀지 않게
    reader.paused = False

def switch_source():
    """c 키 — 녹화 영상 ↔ 실시간 카메라 전환. 서버·앱 연결은 그대로, 사람 번호·낙상 기록만 초기화."""
    global reader, cap, src_mode, _seen_loop
    if src_mode == "video":
        if reader.paused:
            _resume()                       # 멈춰 있던 시간 정리
        new_cap = open_camera()
        if not new_cap.isOpened():
            new_cap.release()
            print(f"[입력 전환] 카메라({CAMERA_INDEX}번)를 열 수 없어 녹화 영상을 계속 재생합니다")
            return
        reader.stop()
        cap = new_cap
        reader = _LatestFrameReader(cap) if THREADED_CAPTURE else None
        src_mode = "camera"
        print("[입력 전환] 실시간 카메라")
    else:
        if not SWITCH_VIDEOS:
            print(f"[입력 전환] {VIDEO_DIR} 폴더에 영상이 없어 전환할 수 없습니다")
            return
        if reader is not None:
            reader.stop()
        try:
            cap.release()
        except Exception:
            pass
        cap = None
        reader = _VideoFileReader(SWITCH_VIDEOS, loop=True, gap_sec=VIDEO_LOOP_GAP_SEC)   # 첫 영상부터
        _seen_loop = 0
        src_mode = "video"
        print("[입력 전환] 녹화 영상 (처음부터)")
    reset_all_tracks()

def _player_key(k):
    """젯슨 화면에서 누른 키 처리 (q 는 메인 루프에서 처리)"""
    global _pause_started, latest_base_jpeg, latest_face_packets
    if k == ord("f"):
        _toggle_fullscreen()
        return
    if k == ord("c"):
        switch_source()
        return
    if src_mode != "video" or k == 255:
        return
    if k == ord(" "):
        if reader.paused:
            _resume()
            print("▶ 재생")
        else:
            reader.paused = True
            _pause_started = time.time()
            _make_pause_view("일시정지   스페이스: 다시 재생", globals().get("admin_frame"))
            print("일시정지")
    elif k == ord("s"):
        if not reader.paused:
            _pause_started = time.time()
        reader.stop_to_start()
        _make_pause_view("정지   처음으로 돌아갔습니다 · 스페이스: 시작")
        ok, buf = cv2.imencode(".jpg", np.zeros((PROC_SIZE[1], PROC_SIZE[0], 3), dtype=np.uint8),
                               [cv2.IMWRITE_JPEG_QUALITY, STREAM_JPEG_QUALITY])
        with frame_lock:             # 앱 화면도 검은 화면으로
            if ok:
                latest_base_jpeg = buf.tobytes()
            latest_face_packets = []
        print("■ 정지 (처음으로) — 스페이스로 시작")
    elif k == ord("r"):
        reader.restart()
        if reader.paused:
            _resume()
        print("처음부터 다시")
    elif k == ord("n"):
        reader.skip()
        if reader.paused:
            _resume()
        print("다음 영상")
_frame_i = 0
print("실행 중... q: 종료")



# ══════════════════════════════════════════════════════
# 메인 AI 파이프라인 루프
# 전체를 try/except로 감싸서, 예상 못한 예외가 한 번 나도 프로세스
# 전체가 죽지 않고 해당 프레임만 스킵한 뒤 계속 진행하도록 함.
# 카메라 읽기 실패도 바로 종료하지 않고, 몇 차례 재시도 후 장치 재오픈을 시도함.
# ══════════════════════════════════════════════════════
while True:
    try:
        if src_mode == "video" and reader.paused:   # 일시정지/정지 중 — 판정·송출은 쉬고 키만 받음
            try:
                if _pause_view is not None:
                    cv2.imshow(LOCAL_WINDOW, _pause_view)
                _k = cv2.waitKey(30) & 0xFF
            except Exception:
                _k = 255
                time.sleep(0.03)
            if _k == ord("q"):
                break
            _player_key(_k)
            continue

        _prof_mark[0] = time.perf_counter()
        ret, frame = reader.read() if reader is not None else cap.read()
        _tick("camera")
        if not ret:
            consecutive_read_fail += 1
            print(f"[카메라 경고] 프레임 읽기 실패 ({consecutive_read_fail}/{MAX_READ_FAIL})")
            if consecutive_read_fail >= MAX_READ_FAIL and src_mode == "video":
                print("[영상] 읽기가 계속 실패해 처음부터 다시 엽니다")
                reader.restart()
                consecutive_read_fail = 0
            elif consecutive_read_fail >= MAX_READ_FAIL:
                print("[카메라 복구 시도] 장치를 재오픈합니다...")
                if reader is not None:
                    reader.stop()
                try:
                    cap.release()
                except Exception:
                    pass
                time.sleep(1.0)
                cap = open_camera()
                if THREADED_CAPTURE:
                    reader = _LatestFrameReader(cap)
                consecutive_read_fail = 0
            time.sleep(0.1)
            continue
        consecutive_read_fail = 0
        _frame_i += 1

        if src_mode == "video" and reader.loop_seq != _seen_loop:   # 영상이 처음부터 다시 시작됨
            _seen_loop = reader.loop_seq
            reset_all_tracks()

        if frame.shape[1] != PROC_SIZE[0] or frame.shape[0] != PROC_SIZE[1]:
            frame = cv2.resize(frame, PROC_SIZE)
        _tick("resize")

        curr_time = time.time()
        dt = curr_time - prev_time
        inst_fps = 1.0 / dt if dt > 1e-6 else 30.0
        fps_smooth = inst_fps if fps_smooth == 0 else fps_smooth * 0.9 + inst_fps * 0.1
        fps = fps_smooth
        prev_time = curr_time

        clean = frame.copy()

        fall_ids = []
        face_packets = []   # 이번 프레임에서 얼굴별로 암호화된 패킷들 — 입소자 본인 키 또는 관리자 마스터키 사용

        try:
            fr = face_model.predict(frame, verbose=False, conf=0.3, imgsz=640, iou=0.3)
            all_face_boxes = [tuple(map(int, b))
                              for b in fr[0].boxes.xyxy.cpu().numpy()]
        except Exception:
            all_face_boxes = []
        _tick("face_det")

        results = person_model.track(
            frame, persist=True, classes=[0], imgsz=POSE_IMGSZ,
            conf=0.25, iou=0.4, tracker=custom_tracker_path, verbose=False)

        current_ids = set()
        _tick("pose_track")

        if results and results[0].boxes.id is not None:
            person_boxes  = results[0].boxes.xyxy.cpu().numpy()
            person_ids    = results[0].boxes.id.cpu().numpy()
            keypoints_all = (results[0].keypoints.xy.cpu().numpy()
                             if results[0].keypoints is not None else None)

            for idx, (pbox, raw_tid) in enumerate(zip(person_boxes, person_ids)):
                px1, py1, px2, py2 = map(int, pbox)
                curr_box = (px1, py1, px2, py2)
                track_id = get_stable_id(int(raw_tid), curr_box)
                stable_id_boxes[track_id] = curr_box
                lost_time[track_id] = curr_time   # 마지막 목격 시각 갱신 → 오래된 트랙 정리에 사용
                current_ids.add(track_id)

                px1c, py1c = max(0, px1), max(0, py1)
                px2c = min(frame.shape[1], px2)
                py2c = min(frame.shape[0], py2)
                if px2c <= px1c or py2c <= py1c:
                    continue

                if keypoints_all is not None and idx < len(keypoints_all):
                    kps = keypoints_all[idx]
                else:
                    kps = np.zeros((17, 2))
                n_events_before = fall_detector.get_event_count(track_id)
                state = fall_detector.update(track_id, kps,
                                             (px1c, py1c, px2c, py2c), curr_time - _paused_total)
                # 알림은 판정기의 '낙상 건수'가 늘었을 때만 보낸다.
                # 이전에는 상태가 낙상이 될 때마다 보내서, 해제된 뒤 6초 안에 다시 확정되면
                # 판정기는 같은 건으로 묶는데도 알림·기록·영상이 한 번 더 생겼다.
                new_fall_event = fall_detector.get_event_count(track_id) > n_events_before

                # 낙상 발생 시 0.1초 즉시 DB 및 폰 알림 발송 + 백그라운드 원인분석 영상 인코딩 (25.0 FPS 정속)
                if state == FALLEN:
                    fall_ids.append(track_id)
                    fall_since.setdefault(track_id, time.strftime("%H:%M:%S"))

                    if new_fall_event and _video_alert_ok(curr_time):
                        reported_fall_ids.add(track_id)
                        with name_lock:
                            fall_person_name = track_to_name.get(track_id, "미식별 입소자")

                        # 같은 초에 두 명이 넘어지면 문서 ID가 겹쳐 두 번째 기록이 실패했음 → track_id 추가
                        doc_id_str = f"event_{int(time.time())}_{track_id}"
                        fall_ts = curr_time
                        past_clip_frames = [(t, f) for (t, f) in ring_buffer if fall_ts - t <= CLIP_PRE_SEC]
                        past_clip_enc = [(t, f) for (t, f) in ring_buffer_enc if fall_ts - t <= CLIP_PRE_SEC]

                        # 1. 독립 스레드로 즉시 DB 기록 및 선별 알림 발송
                        threading.Thread(
                            target=send_instant_fall_event,
                            args=(fall_person_name, doc_id_str, "case1"),
                            daemon=True
                        ).start()

                        # 2. 백그라운드 후속 녹화 및 타임스탬프 기준 리샘플링 영상 저장
                        threading.Thread(
                            target=record_fall_clip_and_update,
                            args=(doc_id_str, past_clip_frames, past_clip_enc),
                            daemon=True
                        ).start()
                elif state == STANDING:
                    reported_fall_ids.discard(track_id)
                    fall_since.pop(track_id, None)

                with name_lock:
                    already_named = track_to_name.get(track_id, "...") \
                                    not in ["...", "Unknown"]
                iou = calc_iou(prev_boxes.get(track_id, (0, 0, 0, 0)),
                               (px1c, py1c, px2c, py2c))
                prev_boxes[track_id] = (px1c, py1c, px2c, py2c)
                skip_embed = already_named and iou > 0.85

                person_face_boxes = []
                mx, my = (px2c - px1c) * 0.2, (py2c - py1c) * 0.2
                for (fx1, fy1, fx2, fy2) in all_face_boxes:
                    fcx, fcy = (fx1 + fx2) / 2, (fy1 + fy2) / 2
                    if (px1c - mx) <= fcx <= (px2c + mx) and \
                       (py1c - my) <= fcy <= (py2c + my):
                        person_face_boxes.append((fx1, fy1, fx2, fy2))

                # 교수님 피드백: 관리자/보호자용을 분리해서 서버에서 통째로 암호화하는 대신,
                # 얼굴 하나하나를 "그 사람 전용 키"로만 암호화해서 보냄. 등록된 입소자는 본인 키,
                # 미등록자(방문자/직원 등)는 관리자 전용 마스터키로 암호화 — 관리자 앱만 복호화 가능.
                with name_lock:
                    resident_name = track_to_name.get(track_id, "Unknown")
                face_key = resident_keys.get(resident_name, ADMIN_MASTER_KEY)
                for (fx1, fy1, fx2, fy2) in person_face_boxes:
                    # 아래 base_frame 블러 처리와 똑같은 10% 마진을 적용해야 함.
                    # 안 그러면 블러 영역(마진 포함, 더 넓음) 위에 암호화된 선명한 패치
                    # (마진 없음, 더 좁음)를 합성했을 때 그 차이만큼 블러 테두리가
                    # 네모 모양으로 남아 보임. 블러 루프(아래)와 마진 공식을 반드시
                    # 동일하게 유지할 것.
                    fw, fh = fx2 - fx1, fy2 - fy1
                    margin_w, margin_h = int(fw * FACE_BOX_MARGIN_RATIO), int(fh * FACE_BOX_MARGIN_RATIO)
                    fx1i = max(0, fx1 - margin_w)
                    fy1i = max(0, fy1 - margin_h)
                    fx2i = min(frame.shape[1], fx2 + margin_w)
                    fy2i = min(frame.shape[0], fy2 + margin_h)
                    if fx2i <= fx1i or fy2i <= fy1i:
                        continue
                    if not STREAMING:   # 송출 안 하면 얼굴 암호화도 생략
                        continue
                    face_roi = clean[fy1i:fy2i, fx1i:fx2i]
                    if face_roi.size == 0:
                        continue
                    try:
                        face_packets.append(
                            encrypt_face_jpeg(face_roi, face_key, bbox=(fx1i, fy1i, fx2i, fy2i)))
                    except Exception as e:
                        print(f"[얼굴 암호화 오류] {e}")

                now_t = time.time()
                if person_face_boxes and not already_named and not skip_embed and \
                   (now_t - last_compare_time.get(track_id, 0) >= COMPARE_INTERVAL):
                    if (track_id not in active_threads
                            or not active_threads[track_id].is_alive()) \
                            and global_embed_lock.acquire(blocking=False):
                        released = False
                        try:
                            pad = int((py2 - py1) * 0.1)
                            sx, sy = max(0, px1 - pad), max(0, py1 - pad)
                            crop = clean[sy:min(clean.shape[0], py2 + pad),
                                         sx:min(clean.shape[1], px2 + pad)].copy()
                            if crop.size > 0:
                                try:
                                    face_job_q.put_nowait((crop, track_id, sx, sy))
                                    last_compare_time[track_id] = now_t
                                except _fq.Full:
                                    global_embed_lock.release()
                                    released = True
                            else:
                                global_embed_lock.release()
                                released = True
                        except Exception as e:
                            if not released:
                                global_embed_lock.release()
                            print(f"[오류] 임베딩 스레드 시작 실패: {e}")

        _tick("per_person")
        # 오래 화면에서 사라진 track_id 관련 데이터 주기적 정리 (메모리 누수 방지)
        cleanup_stale_tracks(curr_time, current_ids)

        # ══ 1. 네트워크로 나가는 베이스 영상(관리자/보호자 공통, 깔끔한 영상 1개) ══
        # 교수님 피드백: 관리자/보호자용을 서버에서 분리해서 만드는 건 그만두고, 영상은
        # 항상 "얼굴 전부 블러" 상태인 1개만 내보냄. 라벨/박스/FPS 같은 텍스트도 이제
        # 네트워크 영상에는 전혀 안 들어감 — "누가 보이는지"는 위에서 만든 face_packets를
        # 각 앱이 들고 있는 키로 복호화할 수 있을 때만 결정됨.
        if STREAMING:
            base_frame = frame.copy()
            seen = set()
            for (fx1, fy1, fx2, fy2) in all_face_boxes:
                key = (fx1, fy1, fx2, fy2)
                if key in seen:
                    continue
                seen.add(key)

                fw, fh = fx2 - fx1, fy2 - fy1
                margin_w, margin_h = int(fw * FACE_BOX_MARGIN_RATIO), int(fh * FACE_BOX_MARGIN_RATIO)

                fx1c = max(0, fx1 - margin_w)
                fy1c = max(0, fy1 - margin_h)
                fx2c = min(frame.shape[1], fx2 + margin_w)
                fy2c = min(frame.shape[0], fy2 + margin_h)

                if fx2c <= fx1c or fy2c <= fy1c:
                    continue

                face_roi = clean[fy1c:fy2c, fx1c:fx2c].copy()
                if face_roi.size > 0:
                    base_frame[fy1c:fy2c, fx1c:fx2c] = _blur_face(face_roi)

            ret_b, buf_b = cv2.imencode(".jpg", base_frame, [cv2.IMWRITE_JPEG_QUALITY, STREAM_JPEG_QUALITY])
            with frame_lock:
                if ret_b:
                    latest_base_jpeg = buf_b.tobytes()
                latest_face_packets = face_packets
        _tick("blur+stream_jpeg")

        # ══ 2. 젯슨 로컬 화면 전용 — 바운딩 박스 + 성함 + FPS + 낙상알림 오버레이.
        # 이 화면은 네트워크로 절대 나가지 않고 이 장치의 cv2.imshow에서만 보임
        # (민혁 요청: 스트리밍 영상은 깔끔하게, 젯슨 로컬 화면은 기존처럼 유지) ══
        _show_now = SHOW_LOCAL_VIEW and _frame_i % LOCAL_VIEW_EVERY == 0
        if _show_now:
            # 상태바 + 이름표 + 낙상 강조 + 경고 띠
            persons_ov = []
            if results and results[0].boxes.id is not None:
                for pbox, raw_tid in zip(person_boxes, person_ids):
                    px1, py1, px2, py2 = map(int, pbox)
                    track_id = get_stable_id(int(raw_tid), (px1, py1, px2, py2))
                    with name_lock:
                        display_name = track_to_name.get(track_id, "...")
                    state = fall_detector.get_state(track_id) if hasattr(fall_detector, 'get_state') else STANDING
                    persons_ov.append((px1, py1, px2, py2, display_name, state == FALLEN, track_id))
            alerts_ov = []
            for tid in fall_ids:
                with name_lock:
                    nm = track_to_name.get(tid, "...")
                alerts_ov.append((nm if nm not in ("...", "Unknown") else "미식별 입소자",
                                  fall_since.get(tid, time.strftime("%H:%M:%S"))))
            if src_mode == "video":
                src_txt = f"녹화 영상 {reader.idx + 1}/{len(reader.paths)}"
                hint = "스페이스 일시정지 · s 정지 · r 처음부터 · n 다음 영상 · c 카메라로 · f 전체 화면 · q 종료"
            else:
                src_txt = "실시간 카메라"
                hint = ("c 녹화 영상으로 · f 전체 화면 · q 종료" if SWITCH_VIDEOS else "f 전체 화면 · q 종료")
            admin_frame = draw_local_overlay(frame, persons_ov, dict(
                source=src_txt, live=(src_mode == "camera"), registered=len(face_db),
                alerts=alerts_ov, hint=hint, fps=fps))
        _tick("local_text")

        # 원인분석 영상용 링버퍼는 블러 없는 원본을 따로 인코딩해서 저장 —
        # 사고 원인 분석은 항상 선명한 화면이 필요해서, 실시간 송출용(base_frame, 항상 블러됨)과는
        # 별도로 유지함.
        _ring_i += 1
        if _ring_i % RING_EVERY == 0:
            ret_e, buf_e = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 50])
            if ret_e:
                ring_buffer.append((curr_time, buf_e.tobytes()))
            # 송출 패킷(블러 화면 + 얼굴별 암호 패킷)을 그대로 모아 둠 (추가 암호화·인코딩 없음).
            #        송출을 끈 경우에만 여기서 얼굴을 블러해서 만든다 (이때는 암호 패킷 없음).
            if STREAMING and ret_b:
                ring_buffer_enc.append((curr_time, _build_stream_payload(buf_b.tobytes(), face_packets)))
            elif not STREAMING:
                _bf = frame.copy()
                for (fx1, fy1, fx2, fy2) in all_face_boxes:
                    mw, mh = int((fx2 - fx1) * FACE_BOX_MARGIN_RATIO), int((fy2 - fy1) * FACE_BOX_MARGIN_RATIO)
                    x1c, y1c = max(0, fx1 - mw), max(0, fy1 - mh)
                    x2c, y2c = min(frame.shape[1], fx2 + mw), min(frame.shape[0], fy2 + mh)
                    if x2c > x1c and y2c > y1c:
                        _bf[y1c:y2c, x1c:x2c] = _blur_face(clean[y1c:y2c, x1c:x2c].copy())
                ok_bf, buf_bf = cv2.imencode(".jpg", _bf, [cv2.IMWRITE_JPEG_QUALITY, 50])
                if ok_bf:
                    ring_buffer_enc.append((curr_time, _build_stream_payload(buf_bf.tobytes(), [])))
        _tick("ring_jpeg")

        if _show_now:
            try:
                cv2.imshow(LOCAL_WINDOW, admin_frame)
                key = cv2.waitKey(1) & 0xFF
                if key == ord("q"):
                    break
                _player_key(key)   # 스페이스 / s / r / n
            except Exception:
                pass
        _tick("imshow")
        _prof_report()

    except KeyboardInterrupt:
        print("[종료] 사용자에 의해 중단되었습니다.")
        break
    except Exception as e:
        # 프레임 처리 중 예상 못한 예외가 나도 프로세스를 죽이지 않고 다음 프레임으로 계속 진행
        print(f"[메인 루프 예외 발생 - 이번 프레임 스킵 후 계속 진행] {e}")
        continue

if reader is not None:
    reader.stop()
if cap is not None:
    cap.release()
fall_detector.close()
if tunnel_proc:
    tunnel_proc.terminate()
cv2.destroyAllWindows()

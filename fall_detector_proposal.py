"""
낙상 감지 — 제안 (방법 2 + 확정 대기)

fall_detector_method2.py(바운딩 박스 기하 + 감쇠 점수 누적)의 증거·점수 계산을
그대로 두고, 점수가 FALL_SCORE 를 넘으면 바로 낙상으로 울리지 않고 '후보'로 둔 뒤
fall_detector_simple.py(1+2 간소화판)의 확정 대기를 그대로 적용한 것이다.

사용법 (fall_detector_method2.py 와 같음)
    from fall_detector_proposal import FallDetector, STANDING, FALLING, FALLEN
    det = FallDetector()
    state = det.update(track_id, keypoints17, (x1, y1, x2, y2), now)

판정 흐름 (사람 = 트랙 ID 마다, 매 프레임)
    ①~④  방법 2 와 동일 (박스 특징, 최근 0.8초 앞/뒤 절반 비교, 증거, 감쇠 점수)
    ⑤ 낙상 후보   score ≥ FALL_SCORE
    ⑥ 확정 대기   (fall_detector_simple.py 의 _watch 그대로)
                  후보 시점에 직전 키 = 최근 2.5초 박스 높이의 85 백분위 기록
                  후보 후 0.8초는 판단 보류, 이후 1.5초까지 매 프레임
                  지금 키 ÷ 직전 키 < 0.75 → 쓰러짐
                  1.5초에 쓰러짐 프레임 ≥ 60% → 낙상 확정, 아니면 후보 해제
    ⑦ 확정 후     6초 안 재감지는 같은 건 (fall_detector_simple.py 의 _on_fall)
                  해제: 가로/세로 비 < 0.6 (서 있는 모양) 이 1.2초 지속 (방법 2 와 동일.
                  간소화판은 몸통 각도 < 20° 를 쓰지만 이 판정기는 박스만 쓰므로 방법 2 기준 유지)
"""

import math
import time
from collections import deque

import numpy as np

STANDING = 0
FALLING  = 1
FALLEN   = 2

# ── 시간 (초) ─────────────────────────────────────────
WINDOW_SEC       = 0.80   # 앞/뒤 절반을 비교할 이력 길이
MIN_SAMPLES      = 5      # 판정 최소 프레임 수
SCORE_TAU        = 0.70   # 점수 감쇠 시정수
RESET_SEC        = 1.20   # 서 있는 모양이 이만큼 지속되면 해제

# ── 점수 ──────────────────────────────────────────────
FALL_SCORE       = 1.8    # 낙상 후보 점수 (train 탐색으로 덮어쓰기, tune_4rows.py)
SUSPECT_SCORE    = 1.2    # 의심 표시
SCORE_MAX        = 6.0

# ── 증거 기준 (박스 높이 대비 / 초) ───────────────────
CENTER_DROP_FAST = 0.35   # 박스 중심 빠른 하강 → +3.0
CENTER_DROP_SLOW = 0.15   # 느린 하강 → +1.5
HEIGHT_SHRINK    = 0.30   # 박스 높이 감소 → +1.5
ASPECT_FALLEN    = 0.90   # 가로/세로 비 → +2.0
ASPECT_SUSPECT   = 0.70   # → +1.0
SK_COMPRESSED    = 0.18   # 어깨-무릎 거리 / 박스 높이 → +1.0
AREA_GROW_TH     = 0.60   # 면적 증가율 (초당) → 증거 × 0.3
ASPECT_UPRIGHT   = 0.60   # 해제 판단: 이보다 작으면 서 있는 모양

# ── 확정 대기 (fall_detector_simple.py 와 동일) ───────
HISTORY_SEC      = 2.50   # 직전 키 계산용 박스 높이 이력
CONFIRM_SEC      = 1.5    # 후보 후 확정까지 (0 이면 즉시 확정)
CONFIRM_GRACE    = 0.8    # 처음 이 시간은 판단 보류
REF_PCT          = 85     # 직전 키 = 이력 박스 높이의 85 백분위
DOWN_RATIO       = 0.75   # 지금 키 ÷ 직전 키 < 이 값 → 쓰러짐
CONFIRM_RATIO    = 0.6    # 판단 프레임 중 쓰러짐이 이 비율 이상이면 확정
EVENT_MERGE_SEC  = 6.0    # 이 시간 안의 재감지는 같은 낙상


def extract_features(kps, bbox):
    x1, y1, x2, y2 = bbox
    bw = max(1.0, float(x2 - x1))
    bh = max(1.0, float(y2 - y1))
    f = {
        "bw": bw, "bh": bh,
        "aspect": bw / bh,
        "area": bw * bh,
        "center_y": (y1 + y2) / 2.0,
    }

    def valid(p):
        return p[0] > 0 and p[1] > 0

    ls, rs = kps[5], kps[6]
    lk, rk = kps[13], kps[14]
    if (valid(ls) or valid(rs)) and (valid(lk) or valid(rk)):
        if valid(ls) and valid(rs):
            sh = ((ls[0] + rs[0]) / 2, (ls[1] + rs[1]) / 2)
        else:
            sh = ls if valid(ls) else rs
        if valid(lk) and valid(rk):
            kn = ((lk[0] + rk[0]) / 2, (lk[1] + rk[1]) / 2)
        else:
            kn = lk if valid(lk) else rk
        f["sk_dist"] = math.hypot(sh[0] - kn[0], sh[1] - kn[1]) / bh
    return f


class _Track:
    def __init__(self):
        self.hist = deque()          # (t, features)
        self.score = 0.0
        self.state = STANDING
        self.upright_since = None
        self.last_t = None
        self.event_count = 0
        self.reason = ""
        self.hhist = deque()         # (t, 박스 높이) 최근 HISTORY_SEC
        self.last_event = -999.0
        # 확정 대기
        self.pend_since = None
        self.pend_ok = 0
        self.pend_n = 0
        self.pend_score = 0.0
        self.pend_reason = ""
        self.pend_ref_h = None

    def trim(self, now):
        while self.hist and now - self.hist[0][0] > WINDOW_SEC:
            self.hist.popleft()
        while self.hhist and now - self.hhist[0][0] > HISTORY_SEC:
            self.hhist.popleft()


class FallDetector:
    def __init__(self, verbose=True, frame_size=None, **kwargs):
        """frame_size 등 다른 인자는 인터페이스 호환용"""
        self.tracks = {}
        self.verbose = verbose

    def update(self, track_id, kps, bbox, now=None, frame_size=None):
        """프레임마다 사람별로 호출. 반환: STANDING / FALLING / FALLEN"""
        if now is None:
            now = time.time()
        tr = self.tracks.get(track_id)
        if tr is None:
            tr = _Track()
            self.tracks[track_id] = tr

        f = extract_features(kps, bbox)
        dt = 0.0 if tr.last_t is None else max(1e-3, min(0.5, now - tr.last_t))
        tr.last_t = now
        tr.hist.append((now, f))
        tr.hhist.append((now, f["bh"]))
        tr.trim(now)

        # ④ 감쇠 후 누적
        tr.score *= math.exp(-dt / SCORE_TAU)
        if len(tr.hist) >= MIN_SAMPLES:
            ev, reason = self._evidence(tr, f)
            tr.score = min(SCORE_MAX, tr.score + ev * dt)
            if reason:
                tr.reason = reason

        # ⑤ 낙상 후보 → ⑥ 확정 대기 → ⑦ 확정 후
        if tr.state != FALLEN:
            if self._watch(tr, f, now):
                self._on_fall(track_id, tr, now)
            elif tr.pend_since is not None or tr.score >= SUSPECT_SCORE:
                tr.state = FALLING
            else:
                tr.state = STANDING
        else:
            # 해제: 세로로 긴 박스가 RESET_SEC 지속 (방법 2 와 동일)
            if f["aspect"] < ASPECT_UPRIGHT:
                if tr.upright_since is None:
                    tr.upright_since = now
                elif now - tr.upright_since >= RESET_SEC:
                    tr.state = STANDING
                    tr.score = 0.0
                    tr.upright_since = None
                    tr.hist.clear()
                    tr.hhist.clear()
                    if self.verbose:
                        print(f"[INFO] track={track_id} fall cleared")
            else:
                tr.upright_since = None

        return tr.state

    def _watch(self, tr, f, now):
        """⑤ 낙상 후보 → ⑥ 확정 대기. 이번 프레임에 확정되면 True
        (fall_detector_simple.py 의 _watch 와 같은 코드, 후보 조건만 score ≥ FALL_SCORE)"""
        triggered = tr.score >= FALL_SCORE
        if CONFIRM_SEC <= 0:
            return triggered

        if tr.pend_since is None and triggered:
            tr.pend_since = now
            tr.pend_ok, tr.pend_n = 0, 0
            tr.pend_score, tr.pend_reason = tr.score, tr.reason
            hs = [h for _, h in tr.hhist]
            tr.pend_ref_h = float(np.percentile(hs, REF_PCT)) if hs else f["bh"]

        if tr.pend_since is None or now - tr.pend_since < CONFIRM_GRACE:
            return False

        tr.pend_n += 1
        if f["bh"] / max(1.0, tr.pend_ref_h) < DOWN_RATIO:
            tr.pend_ok += 1

        if now - tr.pend_since >= max(CONFIRM_SEC, CONFIRM_GRACE + 0.2):
            tr.pend_since = None
            if tr.pend_ok >= CONFIRM_RATIO * tr.pend_n:
                tr.score = max(tr.score, tr.pend_score)
                tr.reason = tr.pend_reason
                return True
        return False

    def _on_fall(self, track_id, tr, now):
        """fall_detector_simple.py 의 _on_fall 과 같음"""
        tr.state = FALLEN
        tr.pend_since = None
        tr.upright_since = None
        same_event = (now - tr.last_event) < EVENT_MERGE_SEC
        tr.last_event = now
        if not same_event:
            tr.event_count += 1
        if self.verbose:
            if same_event:
                print(f"[INFO] track={track_id} 낙상 재감지 (직전과 동일 건으로 처리)")
            else:
                print(f"[WARN] track={track_id} FALL! score={tr.score:.2f} ({tr.reason})")

    def _evidence(self, tr, f):
        """③ 이번 프레임의 증거량 (초당)"""
        hist = list(tr.hist)
        span = max(1e-3, hist[-1][0] - hist[0][0])
        half = span * 0.5
        mid = len(hist) // 2
        front = [d for _, d in hist[:mid]]
        back = [d for _, d in hist[mid:]]

        def avg(arr, key):
            vals = [d[key] for d in arr if key in d]
            return sum(vals) / len(vals) if vals else None

        ref_h = avg(front, "bh") or f["bh"]
        ev, tags = 0.0, []

        # 박스 중심 하강 속도
        cb, ca = avg(front, "center_y"), avg(back, "center_y")
        if cb is not None and ca is not None:
            rate = (ca - cb) / ref_h / half
            if rate >= CENTER_DROP_FAST:
                ev += 3.0; tags.append(f"C{rate:.2f}")
            elif rate >= CENTER_DROP_SLOW:
                ev += 1.5; tags.append(f"c{rate:.2f}")

        # 박스 높이 감소 속도
        hb, ha = avg(front, "bh"), avg(back, "bh")
        if hb and ha and hb > 1:
            shrink = (hb - ha) / hb / half
            if shrink >= HEIGHT_SHRINK:
                ev += 1.5; tags.append(f"h-{shrink:.2f}")

        # 가로/세로 비
        if f["aspect"] >= ASPECT_FALLEN:
            ev += 2.0; tags.append(f"ar{f['aspect']:.2f}")
        elif f["aspect"] >= ASPECT_SUSPECT:
            ev += 1.0

        # 어깨-무릎 거리 압축
        if f.get("sk_dist", 1.0) < SK_COMPRESSED:
            ev += 1.0; tags.append("sk")

        # 카메라 접근 감점
        ab, aa = avg(front, "area"), avg(back, "area")
        if ab and aa and ab > 1:
            grow = (aa - ab) / ab / half
            if grow >= AREA_GROW_TH:
                ev *= 0.3; tags.append("approach")

        return ev, " ".join(tags)

    # ── 조회 / 정리 (fall_detector.py 와 같은 이름) ──
    def get_score(self, track_id):
        tr = self.tracks.get(track_id)
        return tr.score if tr else 0.0

    def get_state(self, track_id):
        tr = self.tracks.get(track_id)
        return tr.state if tr else STANDING

    def get_event_count(self, track_id):
        tr = self.tracks.get(track_id)
        return tr.event_count if tr else 0

    def remove(self, track_id):
        self.tracks.pop(track_id, None)

    def close(self):
        pass

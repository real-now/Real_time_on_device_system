"""하이브리드 판정기 + 입력 10fps 고정 래퍼

하이브리드 MLP는 판정기 입력이 약 10fps일 때 기준으로 학습·평가됐다(논문 표 2·3 조건).
카메라/파이프라인이 그보다 빠르게(15~60fps) update()를 불러도
판정기에는 사람(track)마다 평균 약 10fps로만 프레임을 넘긴다.
넘기지 않은 프레임에는 직전 판정 상태를 그대로 돌려준다.

필요 파일(같은 폴더): fall_detector_hybrid.py, fall_detector_proposal.py, hybrid_model.pkl (P_TH 0.68인 원래 모델. 11fps재실험 폴더의 hybrid_model_11fps.pkl 아님)

사용법 (젯슨 test.py):
    # 기존: from fall_detector import FallDetector, STANDING, FALLEN
    from fall_detector_hybrid_10fps import FallDetector, STANDING, FALLEN
    fall_detector = FallDetector(verbose=True, frame_size=PROC_SIZE)   # 나머지 코드는 그대로
"""
import math
import time
from collections import deque

import fall_detector_hybrid as hy
from fall_detector_hybrid import STANDING, FALLING, FALLEN

TARGET_FPS = 10.0   # 학습·평가 조건 (논문과 같음)
MIN_OK_FPS = 8.0    # 민감도 실험에서 성능이 유지된 최저 입력 fps

# ── 현장(젯슨) 전용 설정 — 논문 평가 수치와는 무관 ──
P_TH_LIVE   = None   # None이면 학습값(0.68). 오탐이 많으면 0.8~0.9로 올려 보기
EDGE_MARGIN = 0.02   # 박스가 화면 가장자리 2% 안에 닿으면 '경계 접촉'. 0이면 경계 처리 끔
EDGE_MODE   = "truncated"
                     # "truncated": 경계에 닿고, 박스 대각선이 최근 1초 최대값의 72% 미만으로
                     #              줄었을 때만(몸이 실제로 화면 밖으로 잘림) 판정기에 넣지 않음
                     # "all"      : 경계에 닿기만 해도 넣지 않음 (이전 동작)
                     # 바닥에 넘어지는 순간 몸이 화면 아래 경계에 닿는 경우가 많은데, 넘어져도
                     # 박스 대각선 길이는 거의 그대로라(세로로 긴 박스 → 가로로 긴 박스) "truncated"
                     # 에서는 낙상 프레임이 버려지지 않는다.
TRUNC_RATIO   = 0.72
TRUNC_REF_SEC = 1.0
LOG_CANDS   = True   # 후보가 생길 때마다 확률과 주요 특징을 출력 (오탐 원인 분석용)
LOG_FILE    = "fall_candidates.csv"


def _install_logger():
    """하이브리드 확정 단계(predict_proba)에 끼어들어 후보마다 확률을 기록"""
    if getattr(hy, "_logged", False):
        return
    orig = hy.predict_proba
    keys = ["pre_h_mean", "post_h_mean", "post_asp_mean", "post_cy_mean",
            "drop_speed", "shrink_speed", "pre_lying_frac", "score"]

    def logged(model, X):
        p = orig(model, X)
        if LOG_CANDS and hy.FEATURE_NAMES:
            f = dict(zip(hy.FEATURE_NAMES, X[0]))
            ok = "확정" if p[0] >= hy.P_TH else "취소"
            vals = " ".join(f"{k}={f.get(k, 0):.2f}" for k in keys)
            print(f"[낙상 후보] p={p[0]:.2f} (기준 {hy.P_TH:.2f}) → {ok} | {vals}")
            try:
                import os, time
                new = not os.path.exists(LOG_FILE)
                with open(LOG_FILE, "a", encoding="utf-8") as fp:
                    if new:
                        fp.write("time,p,result," + ",".join(hy.FEATURE_NAMES) + "\n")
                    fp.write(f"{time.strftime('%H:%M:%S')},{p[0]:.4f},{ok},"
                             + ",".join(f"{v:.4f}" for v in X[0]) + "\n")
            except Exception:
                pass
        return p
    hy.predict_proba = logged
    hy._logged = True


class FallDetector:
    def __init__(self, *args, model_path="hybrid_model.pkl", target_fps=TARGET_FPS, **kwargs):
        if hy.MODEL is None:
            hy.load_model(model_path)
        if P_TH_LIVE is not None:
            hy.P_TH = P_TH_LIVE
        _install_logger()
        self._frame_size = kwargs.get("frame_size")
        self._det = hy.FallDetector(*args, **kwargs)
        self._dt = 1.0 / target_fps
        self._next_t = {}       # track_id -> 다음 프레임을 받을 시각
        self._last_state = {}   # track_id -> 마지막 판정 상태
        self._last_t = {}       # track_id -> 마지막으로 판정기에 넣은 시각
        self._diag = {}         # track_id -> deque((시각, 박스 대각선)) 최근 TRUNC_REF_SEC
        self._gap_sum, self._gap_n = 0.0, 0
        self._warned = False

    def update(self, track_id, kps, bbox, now=None, frame_size=None):
        if now is None:
            now = time.time()
        if self._truncated(track_id, bbox, frame_size or self._frame_size, now):
            return self._last_state.get(track_id, STANDING)   # 몸이 화면 밖으로 잘린 박스는 판정에 안 씀
        nt = self._next_t.get(track_id)
        if nt is not None and now < nt:
            return self._last_state.get(track_id, STANDING)   # 이번 프레임은 건너뜀

        prev = self._last_t.get(track_id)
        if prev is not None:
            self._check_input_rate(now - prev)

        state = self._det.update(track_id, kps, bbox, now, frame_size)

        nt = now + self._dt if nt is None else nt + self._dt
        if nt <= now:                       # 프레임이 한동안 끊겼다가 다시 들어온 경우
            nt = now + self._dt
        self._next_t[track_id] = nt
        self._last_t[track_id] = now
        self._last_state[track_id] = state
        return state

    @staticmethod
    def _at_edge(bbox, size):
        if not EDGE_MARGIN or not size:
            return False
        W, H = size
        mx, my = W * EDGE_MARGIN, H * EDGE_MARGIN
        x1, y1, x2, y2 = bbox
        return x1 <= mx or y1 <= my or x2 >= W - mx or y2 >= H - my

    def _truncated(self, track_id, bbox, size, now):
        """판정기에 넣지 않을 프레임인가 (EDGE_MODE 참고)"""
        touching = self._at_edge(bbox, size)
        if EDGE_MODE == "all":
            return touching
        x1, y1, x2, y2 = bbox
        diag = math.hypot(max(1.0, x2 - x1), max(1.0, y2 - y1))
        dq = self._diag.setdefault(track_id, deque())
        while dq and now - dq[0][0] > TRUNC_REF_SEC:
            dq.popleft()
        cut = touching and bool(dq) and diag < TRUNC_RATIO * max(d for _, d in dq)
        dq.append((now, diag))
        return cut

    def _check_input_rate(self, gap):
        """판정기에 실제로 들어가는 속도가 8fps보다 느리면 한 번 경고"""
        if self._warned or gap > 2.0:       # 2초 넘는 공백은 추적 끊김으로 보고 제외
            return
        self._gap_sum += gap
        self._gap_n += 1
        if self._gap_n >= 50:
            fps = self._gap_n / self._gap_sum
            if fps < MIN_OK_FPS:
                print(f"[낙상 판정 경고] 판정기 입력이 약 {fps:.1f}fps입니다. "
                      f"{MIN_OK_FPS:.0f}fps 미만에서는 하이브리드 성능이 보장되지 않습니다.")
                self._warned = True
            self._gap_sum, self._gap_n = 0.0, 0

    def get_state(self, track_id):
        return self._last_state.get(track_id, STANDING)

    def remove(self, track_id):
        """사라진 track 정리 — 하이브리드 판정기와 이 래퍼의 기록을 모두 지운다"""
        self._det.remove(track_id)
        for d in (self._next_t, self._last_state, self._last_t, self._diag):
            d.pop(track_id, None)

    def close(self):
        if hasattr(self._det, "close"):
            self._det.close()

    def __getattr__(self, name):            # 그 밖의 속성은 원래 판정기로 넘김
        return getattr(self._det, name)

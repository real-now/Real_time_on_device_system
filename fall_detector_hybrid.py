"""
낙상 감지 — 하이브리드 제안 (규칙 기반 후보 + 학습 기반 확정)

1단계 (후보)  fall_detector_proposal.py 와 같은 박스 증거 + 감쇠 점수. score ≥ CAND_SCORE 이면 후보.
2단계 (확정)  후보 후 DECIDE_SEC(1.5초, 원본 확정 대기와 같은 지연) 이 지나면, 후보 전후 박스 변화를
              요약한 특징(candidate_features)을 작은 분류기(로지스틱 회귀 또는 작은 MLP, numpy 로 추론)에
              넣어 확률 ≥ P_TH 이면 낙상 확정, 아니면 후보 해제.
확정 후       원본 제안과 같음 (6초 안 재감지는 같은 건, 가로/세로 비 < 0.6 이 1.2초 지속되면 해제).

MODE = "extract" 이면 분류기 없이 후보마다 특징만 self.cands 에 모으고 항상 해제한다 (학습 데이터 추출용).
바운딩 박스만 쓴다 (키포인트는 원본 방법2 증거의 어깨-무릎 거리에만 쓰임).

    import fall_detector_hybrid as hy
    hy.load_model("hybrid_model.pkl")
    det = hy.FallDetector()
    state = det.update(track_id, kps, (x1, y1, x2, y2), now)
"""

import pickle
import time
from collections import deque

import numpy as np

import fall_detector_proposal as base
from fall_detector_proposal import STANDING, FALLING, FALLEN  # noqa: F401

CAND_SCORE = 1.5     # 후보 점수 (학습 시 선택)
DECIDE_SEC = 1.5     # 후보 후 판정까지
PRE_SEC    = 2.0     # 후보 전 참고 구간
P_TH       = 0.5     # 확정 확률 기준 (학습 시 선택)
MODE       = "model"
MODEL      = None    # {"kind": "logreg"|"mlp", "mu", "sd", 가중치...}
DEBUG      = False   # True 면 후보마다 확률과 주요 특징을 출력
LOG_PATH   = None    # 파일 경로를 주면 후보마다 (시각, track, 확률, 특징 55개) 를 한 줄씩 기록 (현장 재학습용)

FEATURE_NAMES = []


def load_model(path):
    global MODEL, P_TH, CAND_SCORE
    with open(path, "rb") as f:
        m = pickle.load(f)
    MODEL, P_TH, CAND_SCORE = m["model"], m["p_th"], m["cand_score"]
    return m


def predict_proba(model, X):
    X = (np.asarray(X, dtype=np.float64) - model["mu"]) / model["sd"]
    if model["kind"] == "logreg":
        z = X @ model["w"] + model["b"]
    else:
        h = np.maximum(0.0, X @ model["W1"] + model["b1"])
        z = h @ model["w2"] + model["b2"]
    return 1.0 / (1.0 + np.exp(-np.clip(z, -30, 30)))


def _stats(vals):
    if not vals:
        return [0.0, 0.0, 0.0, 0.0]
    a = np.asarray(vals)
    return [float(a.mean()), float(a.min()), float(a.max()), float(a[-1] - a[0])]


def candidate_features(hist, t_c, t_d, ref_h, score, rule_ok_ratio):
    """hist: (t, bh, bw, cy, area) 목록. 후보 시각 t_c, 판정 시각 t_d. 키 기준 ref_h 로 정규화."""
    pre = [h for h in hist if t_c - PRE_SEC <= h[0] < t_c - 0.3]
    mid = [h for h in hist if t_c - 1.0 <= h[0] <= t_c + 0.8]
    post = [h for h in hist if t_c + 0.8 <= h[0] <= t_d]
    rh = max(1.0, ref_h)
    cy0 = np.mean([h[3] for h in pre]) if pre else (hist[0][3] if hist else 0.0)

    feats = {}
    for name, seg in (("pre", pre), ("mid", mid), ("post", post)):
        for key, fn in (("h", lambda h: h[1] / rh), ("asp", lambda h: h[2] / max(1.0, h[1])),
                        ("cy", lambda h: (h[3] - cy0) / rh), ("area", lambda h: h[4] / (rh * rh))):
            mean, mn, mx, delta = _stats([fn(h) for h in seg])
            feats[f"{name}_{key}_mean"] = mean
            feats[f"{name}_{key}_min"] = mn
            feats[f"{name}_{key}_max"] = mx
            feats[f"{name}_{key}_delta"] = delta
    # 가장 빠른 하강 속도 (키 정규화, 초당)
    best_drop, best_shrink = 0.0, 0.0
    seq = [h for h in hist if t_c - 1.5 <= h[0] <= t_d]
    for i in range(len(seq)):
        for j in range(i + 1, len(seq)):
            dt = seq[j][0] - seq[i][0]
            if 0.15 <= dt <= 1.0:
                best_drop = max(best_drop, (seq[j][3] - seq[i][3]) / rh / dt)
                best_shrink = max(best_shrink, (seq[i][1] - seq[j][1]) / rh / dt)
    feats["drop_speed"] = best_drop
    feats["shrink_speed"] = best_shrink
    feats["pre_lying_frac"] = (sum(1 for h in pre if h[2] / max(1.0, h[1]) >= 0.9) / len(pre)) if pre else 0.0
    feats["score"] = score
    feats["rule_ok_ratio"] = rule_ok_ratio
    feats["n_pre"] = len(pre)
    feats["n_post"] = len(post)
    if not FEATURE_NAMES:
        FEATURE_NAMES.extend(feats.keys())
    return [feats[k] for k in FEATURE_NAMES]


class FallDetector(base.FallDetector):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.bhist = {}       # track_id → deque((t, bh, bw, cy, area))
        self.cands = []       # MODE="extract" 일 때 (track_id, t_c, t_d, features)

    def update(self, track_id, kps, bbox, now=None, frame_size=None):
        if now is None:                      # 시각을 안 넘기면 현재 시각 사용 (원본은 여기서 TypeError)
            now = time.time()
        x1, y1, x2, y2 = bbox
        bw, bh = max(1.0, float(x2 - x1)), max(1.0, float(y2 - y1))
        dq = self.bhist.setdefault(track_id, deque())
        dq.append((now, bh, bw, (y1 + y2) / 2.0, bw * bh))
        while dq and now - dq[0][0] > PRE_SEC + DECIDE_SEC + 1.0:
            dq.popleft()
        self._tid = track_id
        return super().update(track_id, kps, bbox, now, frame_size)

    def _watch(self, tr, f, now):
        if tr.pend_since is None and tr.score >= CAND_SCORE:
            tr.pend_since = now
            tr.pend_ok, tr.pend_n = 0, 0
            tr.pend_score, tr.pend_reason = tr.score, tr.reason
            hs = [h for _, h in tr.hhist]
            tr.pend_ref_h = float(np.percentile(hs, base.REF_PCT)) if hs else f["bh"]
        if tr.pend_since is None:
            return False
        if now - tr.pend_since >= base.CONFIRM_GRACE:      # 원본 규칙의 쓰러짐 비율 (특징으로만 사용)
            tr.pend_n += 1
            if f["bh"] / max(1.0, tr.pend_ref_h) < base.DOWN_RATIO:
                tr.pend_ok += 1
        if now - tr.pend_since < DECIDE_SEC:
            return False

        t_c = tr.pend_since
        tr.pend_since = None
        x = candidate_features(list(self.bhist[self._tid]), t_c, now, tr.pend_ref_h,
                               tr.pend_score, tr.pend_ok / max(1, tr.pend_n))
        if MODE == "extract":
            self.cands.append((self._tid, t_c, now, x))
            return False
        p = float(predict_proba(MODEL, [x])[0])
        if DEBUG:
            fd = dict(zip(FEATURE_NAMES, x))
            print(f"[HYBRID] track={self._tid} 후보 판정 p={p:.2f} (기준 {P_TH:.2f}) "
                  f"drop={fd['drop_speed']:.2f} shrink={fd['shrink_speed']:.2f} "
                  f"post_h={fd['post_h_mean']:.2f} post_asp={fd['post_asp_mean']:.2f} "
                  f"pre_lying={fd['pre_lying_frac']:.2f} → {'낙상' if p >= P_TH else '취소'}")
        if LOG_PATH:
            with open(LOG_PATH, "a", encoding="utf-8") as lf:
                lf.write(f"{now:.3f}\t{self._tid}\t{p:.4f}\t" + "\t".join(f"{v:.5f}" for v in x) + "\n")
        if p >= P_TH:
            tr.score = max(tr.score, tr.pend_score)
            tr.reason = tr.pend_reason
            return True
        return False

    def remove(self, track_id):
        """사라진 track 정리 (원본은 bhist 가 남아 장시간 운영 시 계속 쌓임)"""
        super().remove(track_id)
        self.bhist.pop(track_id, None)

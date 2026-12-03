"""
이전 측정(bench_stage*.csv)과 최종 코드 측정(bench_final.csv)을 인원별로 비교한다.

    python3 compare_bench.py
    python3 compare_bench.py bench_stage_1.csv bench_final.csv   (파일 직접 지정)

같은 조건을 여러 번 돌렸으면 평균을 내서 비교한다.
"""
import csv
import glob
import os
import sys
from collections import defaultdict

KEYS = ["디코딩", "얼굴탐지", "추적+자세", "낙상판정", "비식별화", "그리기", "인코딩", "etc"]
NOISE_MS = 2.0   # 같은 설정 반복 측정에서 확인한 편차. 이보다 작으면 차이 없음으로 본다


def load(paths):
    rows = []
    for p in paths:
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                r["_file"] = os.path.basename(p)
                rows.append(r)
    return rows


def people_key(r):
    return round(float(r["people"]))


def mean_by(rows, cond):
    groups = defaultdict(list)
    for r in rows:
        if cond(r):
            groups[people_key(r)].append(r)
    out = {}
    for n, rs in groups.items():
        m = {"runs": len(rs)}
        for k in ["fps", "total_ms"] + KEYS:
            vals = [float(r[k]) for r in rs if r.get(k) not in (None, "")]
            m[k] = sum(vals) / len(vals) if vals else float("nan")
        for k in ("face_hold", "face_head"):
            vals = [float(r[k]) for r in rs if r.get(k) not in (None, "")]
            m[k] = sum(vals) / len(vals) if vals else None
        out[n] = m
    return out


def main():
    if len(sys.argv) >= 3:
        before_files, after_files = [sys.argv[1]], [sys.argv[2]]
    else:
        before_files = sorted(glob.glob("bench_stage*.csv"))
        after_files = ["bench_final.csv"]

    before = load(before_files)
    after = load(after_files)
    if not after:
        raise SystemExit("bench_final.csv 가 없습니다. 먼저 bash run_bench.sh 를 실행하세요.")

    base = mean_by(before, lambda r: r.get("stage") == "0")
    pix = mean_by(before, lambda r: r.get("stage") == "1")
    fin = mean_by(after, lambda r: True)

    print(f"\n이전 결과: {', '.join(before_files) or '없음'}")
    print(f"최종 결과: {', '.join(after_files)}\n")

    print("=" * 78)
    print(f"{'인원':<5}{'기준선(가우시안)':>18}{'어제 픽셀레이트':>18}{'최종(오늘)':>18}{'어제→오늘':>14}")
    print("-" * 78)
    for n in sorted(fin):
        b, p, f = base.get(n), pix.get(n), fin[n]
        def cell(m):
            return f"{m['total_ms']:6.1f}ms {m['fps']:5.2f}" if m else f"{'-':>15}"
        diff = ""
        if p:
            d = f["total_ms"] - p["total_ms"]
            tag = "비슷함" if abs(d) < NOISE_MS else ("느려짐" if d > 0 else "빨라짐")
            diff = f"{d:+5.1f}ms {tag}"
        print(f"{n:>2}명 {cell(b):>18}{cell(p):>18}{cell(f):>18}  {diff}")
    print("=" * 78)

    print(f"\n[항목별 — 어제 픽셀레이트 대비 오늘, ms]  ±{NOISE_MS:.0f}ms 이내는 측정 편차")
    print(f"{'인원':<5}" + "".join(f"{k:>9}" for k in KEYS))
    for n in sorted(fin):
        p, f = pix.get(n), fin[n]
        if not p:
            continue
        print(f"{n:>2}명 " + "".join(f"{f[k] - p[k]:+9.2f}" for k in KEYS))

    print("\n[얼굴 보완 동작 — 프레임당 평균 영역 수]")
    for n in sorted(fin):
        f = fin[n]
        if f.get("face_hold") is not None:
            print(f"  {n}명  직전박스 유지 {f['face_hold']:.2f}   "
                  f"머리 추정 {f['face_head']:.2f}   (측정 {f['runs']}회 평균)")

    print("\n판정 기준: 같은 설정을 두 번 쟀을 때 편차가 약 2ms 였으므로,")
    print("어제와 차이가 2ms 미만이면 '비슷하게 나왔다'고 보면 됩니다.")


if __name__ == "__main__":
    main()

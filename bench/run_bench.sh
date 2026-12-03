#!/bin/bash
# 측정용 파이프라인(main_camera.py, 최적화 단계에서 쓴 오프라인 측정 버전)으로 1/2/4/6명 영상을 반복 측정한다.
#   bash run_bench.sh          → 영상마다 3회
#   bash run_bench.sh 1        → 영상마다 1회
# 결과: bench_final.csv (실행할 때마다 한 줄씩 추가)

REPEAT=${1:-3}
VIDEOS=("1명_1920_1080.mp4" "2명_1920_1080.mp4" "4명_1920_1080.mp4" "6명_1920_1080.mp4")

for v in "${VIDEOS[@]}"; do
  if [ ! -f "$v" ]; then
    echo "[오류] 영상이 없습니다: $v"
    exit 1
  fi
done

for r in $(seq 1 "$REPEAT"); do
  for v in "${VIDEOS[@]}"; do
    echo ""
    echo "════════ ${r}/${REPEAT}회차  $v ════════"
    python3 main_camera.py "$v"
    sleep 10   # 젯슨 온도를 식혀 다음 측정에 영향이 없게 한다
  done
done

echo ""
echo "측정 완료. 비교하려면:  python3 compare_bench.py"

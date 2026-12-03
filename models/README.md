# models/

TensorRT 엔진(`.engine`)은 만든 장치(GPU·JetPack 버전)에서만 동작하므로 저장소에 넣지 않습니다.
Jetson 에서 직접 변환해 이 폴더에 두세요.

| 파일 | 원본 모델 | 용도 |
|---|---|---|
| `yolo11n-pose.engine` | Ultralytics YOLO11n-pose | 사람 검출 + 관절 (`main.py` 의 `POSE_MODEL`) |
| `yolov11n-face.engine` | YOLO11n 얼굴 검출 모델 | 얼굴 검출 (`config.py` 의 `FACE_MODEL`) |

변환 예시 (Ultralytics):

```bash
yolo export model=yolo11n-pose.pt format=engine device=0
yolo export model=<얼굴 검출 모델>.pt format=engine device=0
```

입력 크기(`imgsz`)·FP16 등 옵션은 `main.py` 의 추론 설정(포즈 384×640, 얼굴 640)에 맞춰 정하세요.

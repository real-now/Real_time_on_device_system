# Blurking — Jetson 실시간 낙상 감지 + 개인별 얼굴 암호화 CCTV

![Award](https://img.shields.io/badge/KIIT%202026%20추계-은상-C2571A)
![Jetson](https://img.shields.io/badge/Jetson-Orin%20Nano-76B900?logo=nvidia&logoColor=white)
![TensorRT](https://img.shields.io/badge/TensorRT-YOLO11-1F3A5C)
![Python](https://img.shields.io/badge/Python-3-3776AB?logo=python&logoColor=white)
![Flutter](https://img.shields.io/badge/Flutter-App-02569B?logo=flutter&logoColor=white)
![Firebase](https://img.shields.io/badge/Firebase-Auth%20·%20Firestore%20·%20FCM-FFCA28?logo=firebase&logoColor=black)

요양시설 CCTV 영상을 **Jetson Orin Nano 한 대**에서 실시간으로 처리합니다.
낙상을 감지하면 바로 관리자·보호자 휴대폰으로 알리고, 영상 속 얼굴은 모두 블러 처리한 뒤
원본 얼굴만 **입소자별 키로 암호화**해 함께 보냅니다. 관리자 앱은 모든 얼굴을, 보호자 앱은 담당 입소자 얼굴만 복원합니다.

> 논문: 「개인별 얼굴 암호화를 결합한 엣지 기반 실시간 낙상 감지 시스템」, 2026 한국정보기술학회 추계 종합학술대회 **은상** 수상 · [포스터 PDF](docs/poster.pdf)

![Jetson 시연](docs/demo.gif)

*Jetson 화면: 걸어 들어온 사람이 넘어지면 판정 중(초록) → 낙상 확정(빨강)과 알림 띠가 뜹니다 (녹화 영상 시연 모드).*
*※ 시연 영상과 앱 화면 속 영상은 AI Hub 낙상사고 위험동작 영상 데이터를 기반으로 생성형 AI로 만든 영상이며, 실제 인물 촬영본이 아닙니다.*

## 한눈에 보기

| 항목 | 값 |
|---|---|
| 장치 | Jetson Orin Nano 1대 (포즈·얼굴 검출 TensorRT 엔진) |
| 처리 속도 | 1명 기준 약 15 FPS (현재) · 6명 동시 10.1 FPS (최적화 단계 측정) |
| 병목 개선 | 6명 기준 얼굴 비식별화 19.5 → 4.9 ms/프레임 ([측정 결과](bench/)) |
| 낙상 판정 | 평가 영상 284개 F1 89.7%, 누운 상태 오경보 145건 중 1건 |
| 검증 | 실험실 USB 카메라 실시간 테스트 · 녹화 영상 시연 모드 · 실제 폰 앱 연동 |

## 시스템 구조

```mermaid
flowchart LR
    CAM["USB 카메라 1280×720<br/>또는 녹화 영상"] --> CAP["캡처 스레드<br/>최신 프레임만 · 960×540"]
    subgraph JETSON["Jetson Orin Nano"]
        CAP --> POSE["사람 검출·추적<br/>YOLO11n-pose TensorRT + ByteTrack"]
        POSE --> FALL["낙상 판정<br/>후보 검출 → 1.5초 → MLP<br/>사람별 입력 10fps"]
        CAP --> FACE["얼굴 검출<br/>YOLO11n-face TensorRT"]
        FACE --> REC["얼굴 인식 스레드<br/>InsightFace (CPU, 2초 간격)"]
        FACE --> ENC["블러 + 얼굴별<br/>AES-256-GCM 암호화"]
        REC --> ENC
        ENC --> SRV["스트림 서버<br/>Flask"]
        FALL --> CLIP["원인 분석 영상<br/>낙상 전후 10초"]
    end
    SRV -- zrok 터널 --> APP["Flutter 앱<br/>관리자 / 보호자"]
    FALL -- FCM 푸시 --> APP
    SRV --> FB[("Firebase<br/>Auth · Firestore")]
```

### 같은 영상, 앱마다 다르게 보이는 얼굴

![관리자 앱과 보호자 앱 비교](docs/app_compare.png)

영상은 하나만 보내고, 원본 얼굴은 얼굴마다 따로 암호화한 패킷으로 함께 보냅니다. 어떤 얼굴이 보일지는 서버가 아니라 **앱이 가진 키**가 정합니다. 앱 코드는 [`app/`](app/) 에 있습니다.

![스트림 프레임 구조](docs/packet.png)

## 보드 이식에서 해결한 문제

| 문제 | 원인 | 해결 |
|---|---|---|
| TensorRT 엔진은 입력 크기가 고정 | 빌드 때 정한 크기만 입력 가능 | 처리 해상도 960×540, 포즈 입력 384×640 고정 |
| 얼굴 인식을 GPU로 돌리면 메모리 부족 | 다른 모델과 GPU 메모리를 나눠 쓰다 `CUBLAS_STATUS_ALLOC_FAILED` | 비교 작업을 전용 스레드 1개로 묶고, 얼굴 인식은 CPU로 이동 (미식별 사람만 2초 간격) |
| 카메라 지연 누적 | 처리 중 카메라 버퍼에 지난 프레임이 밀림 | 캡처 전용 스레드가 계속 읽고 리사이즈까지 처리, 메인 루프는 최신 프레임만 |
| 보드 FPS가 학습 조건과 다름 | 판정 모델은 약 10fps 입력으로 학습 | 사람별로 판정기 입력을 10fps로 맞추는 래퍼 (8fps까지 성능 유지 확인) |
| 인원이 늘면 프레임 지연 | 단계별 계측 결과 얼굴 블러가 병목 | 원본 크기 블러 대신 얼굴을 축소해서 블러 후 확대 → 6명 기준 19.5 → 4.9 ms ([bench/](bench/)) |

![보드 성능 측정](docs/bench.png)

## 실제로 돌려 보며 고친 문제

| 문제 | 해결 |
|---|---|
| 화면 밖으로 나가는 사람을 낙상으로 오인 | 화면 경계에 닿고 박스 대각선이 최근 1초 최대값의 72% 미만일 때만 판정 제외 (경계에 닿는 실제 낙상은 유지) |
| 같은 낙상에 알림이 두 번 옴 | 판정기의 낙상 건수가 늘었을 때만 알림·기록·영상 생성 |
| 복원한 얼굴 테두리에 단차 | 배경과 얼굴 조각이 같은 JPEG 품질(40)·같은 여백 비율을 쓰도록 설정 통합 |
| 현장 오탐 원인을 알 수 없음 | 낙상 후보마다 확률·특징을 `fall_candidates.csv` 로 기록, 현장용 기준값 `P_TH_LIVE` 분리 |
| 터널 서비스 차단 · 터미널 없으면 멈춤 | ngrok → zrok 교체, pty로 실행하고 출력 대기에 20초 타임아웃 |
| 재시작마다 서버 주소 변경 | 새 주소를 Firestore `app_config/server` 에 기록 → 앱이 실시간 구독해 재설치 없이 반영 |
| 보드에서 영상 저장이 조용히 실패 | mp4v → avc1 → H264 순서로 시도하고 저장 직후 다시 열어 확인 |
| 다시보기 영상에 얼굴 노출 | 낙상 클립도 실시간과 같은 블러 + 얼굴별 암호화 형식으로 저장 |

## 학술대회 포스터

[![포스터 미리보기](docs/poster_preview.png)](docs/poster.pdf)

## 팀 구성과 역할

2인 팀 프로젝트입니다. (지도교수: 이원일 교수님)

**조민혁** — 논문 제1저자
- Jetson 서버 메인 코드(통합 파이프라인) 작성
- 얼굴 인식(InsightFace)과 입소자별 얼굴 암호화 구조 구현
- Firebase 구성 (Authentication · Firestore · FCM)
- 하이브리드 낙상 판정 모델(MLP) 학습과 통합
- Flutter 관리자·보호자 앱 개발

**이제진** — 논문 공저자
- **낙상 감지 알고리즘 실험·검증**: 관절 방식과 박스 방식 비교, 넘어진 뒤 1.5초를 지켜보는 확정 대기 단계 설계(균형 정확도 75.2% → 83.7%), 출연자 분리 검증, 기능 제거 실험(파라미터 42 → 26개)
- **Jetson 성능 측정·병목 개선**: 단계별 측정 스크립트 작성, 얼굴 블러 병목 개선(6명 기준 19.5 → 4.9 ms) ([bench/](bench/))
- **최종 시스템 코드 검토·안정화**: 중복 알림·기록 충돌·장시간 운영 시 메모리 증가 수정, 화면 경계 처리 개선
- **보안 보강**: Firebase 로그인 토큰 기반 관리자/보호자 권한(`blurking_auth.py`), 입소자별 키 문서 분리, Firestore 보안 규칙, 서비스 중단 없는 4단계 적용
- **시연·앱 연동**: 녹화 영상 시연 모드, 서버 주소 실시간 반영, 낙상 다시보기 오류(권한·코덱·주소) 수정, 다시보기 영상에도 얼굴별 암호화 적용
- **발표**: 학술대회 발표 영상·대본·포스터 제작과 질의응답

## 파일 구성

| 파일 | 설명 |
|---|---|
| `main.py` | 실행 파일 (카메라/녹화 영상 → 사람·얼굴 검출 → 블러·암호화 → 낙상 판정 → 앱 송출·알림) |
| `config.py` | 설정값 (Firebase 프로젝트 ID, 카메라, 송출, 인증 모드, 영상 길이 등) |
| `blurking_auth.py` | 앱 요청 인증 (Firebase 로그인 토큰으로 관리자/보호자 권한 구분) |
| `fall_detector_proposal.py` | 낙상 판정 1단계: 박스 모양 변화로 후보 검출 |
| `fall_detector_hybrid.py` | 낙상 판정 2단계: 후보를 MLP로 확정 |
| `fall_detector_hybrid_10fps.py` | 판정기 입력 10fps 고정 래퍼, 화면 가장자리 처리, 후보 로그 |
| `hybrid_model.pkl` | 학습된 낙상 확정 MLP (numpy 배열만 담김) |
| `custom_tracker.yaml` | ByteTrack 설정 |
| `bench/` | 보드 성능 측정 스크립트와 결과 CSV |
| `docs/` | 시연 GIF, 앱 화면, 구조·성능 그림, 학술대회 포스터(`poster.pdf`) |
| `app/` | 관리자·보호자 Flutter 앱 ([app/README.md](app/README.md)) |

저장소에 **포함하지 않은 것** (`.gitignore` 참고): Firebase 서비스 계정 키, 등록된 얼굴 DB, TensorRT 엔진 파일, zrok 실행 파일, 녹화 영상, 낙상 영상·후보 로그.

## 준비

1. **환경**: Jetson Orin Nano (JetPack), Python 3, CUDA 지원 PyTorch/Ultralytics
   ```bash
   pip install -r requirements.txt
   ```
2. **Firebase**
   - `config.py` 의 `FIREBASE_PROJECT_ID` 를 본인 프로젝트 ID로 바꾸거나 환경변수 `FIREBASE_PROJECT_ID` 로 지정
   - Firebase 콘솔 → 프로젝트 설정 → 서비스 계정 → 새 비공개 키 생성 → `service-account.json` 으로 이 폴더에 저장
3. **모델**: [`models/README.md`](models/README.md) 대로 TensorRT 엔진 두 개를 만들어 `models/` 에 넣기
4. **zrok** (앱 외부 접속용): [zrok](https://zrok.io) 실행 파일을 이 폴더에 두고 최초 1회 `./zrok enable <본인 계정 토큰>`
5. (선택) PC 뷰어 등 도구용 API 토큰: 환경변수 `BLURKING_API_TOKEN`

## 실행

```bash
python3 main.py                 # 시작 시 선택: 1) 카메라  2) 녹화 영상
python3 main.py --cam           # 바로 카메라로
python3 main.py --video a.mp4   # 바로 그 영상으로 (여러 개·폴더 가능, 무한 반복)
```

젯슨 화면 키: `스페이스` 일시정지 · `s` 정지 · `r` 처음부터 · `n` 다음 영상 · `c` 카메라↔영상 전환 · `f` 전체 화면 · `q` 종료

## 자주 바꾸는 설정 (`config.py`)

| 이름 | 뜻 |
|---|---|
| `STREAMING` | 앱 송출 켜기/끄기 (젯슨 화면만 볼 땐 False) |
| `AUTH_MODE` | `enforce`(막음) / `log`(기록만) / `off` |
| `INSIGHTFACE_DEVICE` | 얼굴 인식 장치. 젯슨 GPU 메모리 부족 오류로 기본 `cpu` |
| `CLIP_PRE_SEC`, `CLIP_POST_SEC` | 원인 분석 영상의 낙상 전/후 길이(초) |
| `VIDEO_ALERT_INTERVAL_SEC` | 녹화 영상 반복 중 알림 간격 (0 = 넘어질 때마다) |

오경보가 많으면 `fall_detector_hybrid_10fps.py` 의 `P_TH_LIVE` 를 0.8~0.9 로 올려 보세요 (None = 학습값 0.68).

## 보안 주의

- `service-account.json` 은 Firebase 관리자 권한 키입니다. **절대 커밋하지 마세요.** 실수로 올렸다면 콘솔에서 키를 폐기하고 새로 발급하세요.
- `face_db_encrypted.pkl`(등록 얼굴), `fall_videos/`(낙상 영상), `fall_candidates.csv` 는 개인정보가 담길 수 있어 저장소에 올리지 않습니다.

## 데이터 출처

- 낙상 판정 모델의 학습·평가와 시연 영상 제작에 AI Hub 「낙상사고 위험동작 영상」 데이터를 사용했습니다. 원본 데이터는 이 저장소에 포함하지 않습니다.
- 이 프로젝트는 과학기술정보통신부의 재원으로 한국지능정보사회진흥원의 지원을 받아 구축된 AI Hub 데이터를 활용하여 수행되었습니다.
- `docs/demo.gif` 와 `docs/app_compare.png` 의 영상은 위 데이터를 기반으로 생성형 AI로 만든 영상입니다.

## 라이선스

[Ultralytics YOLO](https://github.com/ultralytics/ultralytics)(AGPL-3.0)를 사용하므로 이 저장소도 AGPL-3.0을 따릅니다.

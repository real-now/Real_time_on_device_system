# Blurking — 엣지 기반 실시간 낙상 감지 + 개인별 얼굴 암호화 CCTV

Jetson Orin Nano 한 대에서 요양시설 CCTV 영상을 실시간으로 처리합니다.

- **낙상 감지**: 사람 바운딩 박스 변화로 낙상 후보를 찾고, 1.5초 뒤 자세까지 반영해 MLP로 최종 판정 (판정기 입력 10fps 고정)
- **얼굴 비식별화**: 모든 얼굴을 블러 처리하고, 원본 얼굴은 입소자별 AES-256-GCM 키로 암호화해 하나의 스트림으로 송출
  → 관리자 앱은 모든 얼굴, 보호자 앱은 담당 입소자 얼굴만 복원
- **앱 연동**: Firebase(로그인 권한·기록·FCM 푸시 알림), zrok 터널로 외부 접속, 낙상 전후 원인 분석 영상 저장

> 관련 논문: 「개인별 얼굴 암호화를 결합한 엣지 기반 실시간 낙상 감지 시스템」, 2026 한국정보기술학회 추계 종합학술대회

## 파일 구성

| 파일 | 설명 |
|---|---|
| `main.py` | 실행 파일 (카메라/녹화 영상 → 사람·얼굴 검출 → 블러·암호화 → 낙상 판정 → 앱 송출·알림) |
| `config.py` | 설정값 (Firebase 프로젝트 ID, 카메라, 송출, 인증 모드 등) |
| `blurking_auth.py` | 앱 요청 인증 (Firebase 로그인 토큰으로 관리자/보호자 권한 구분) |
| `fall_detector_proposal.py` | 낙상 판정 1단계: 박스 모양 변화로 후보 검출 |
| `fall_detector_hybrid.py` | 낙상 판정 2단계: 후보를 MLP로 확정 |
| `fall_detector_hybrid_10fps.py` | 판정기 입력 10fps 고정 래퍼, 화면 가장자리 처리, 후보 로그 |
| `hybrid_model.pkl` | 학습된 낙상 확정 MLP (numpy 배열만 담김) |
| `custom_tracker.yaml` | ByteTrack 설정 |

저장소에 **포함하지 않은 것** (`.gitignore` 참고): Firebase 서비스 계정 키, 등록된 얼굴 DB, TensorRT 엔진 파일, zrok 실행 파일, 녹화 영상, 낙상 영상·후보 로그.

## 준비

1. **환경**: Jetson Orin Nano (JetPack), Python 3, CUDA 지원 PyTorch/Ultralytics
   ```bash
   pip install -r requirements.txt
   ```
2. **Firebase**
   - `config.py` 의 `FIREBASE_PROJECT_ID` 를 본인 프로젝트 ID로 바꾸거나 환경변수 `FIREBASE_PROJECT_ID` 로 지정
   - Firebase 콘솔 → 프로젝트 설정 → 서비스 계정 → 새 비공개 키 생성 → `service-account.json` 으로 이 폴더에 저장
3. **모델**: `models/README.md` 대로 TensorRT 엔진 두 개를 만들어 `models/` 에 넣기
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

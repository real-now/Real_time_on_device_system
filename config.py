"""Blurking 젯슨 설정 파일. main.py 가 불러 쓴다.
보통은 이 파일만 고치면 되고, main.py 는 건드리지 않아도 된다.
"""
import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ── Firebase ───────────────────────────────────────────
# 본인 Firebase 프로젝트 ID. 환경변수 FIREBASE_PROJECT_ID 가 있으면 그 값을 우선 사용.
FIREBASE_PROJECT_ID = 'your-firebase-project-id'
# Firebase 콘솔 → 프로젝트 설정 → 서비스 계정 → 새 비공개 키 생성 으로 받은 파일 (절대 깃에 올리지 말 것)
SERVICE_ACCOUNT_FILE = os.path.join(BASE_DIR, 'service-account.json')

# ── 모델 ───────────────────────────────────────────────
# (포즈 모델 경로는 main.py 의 POSE_MODEL 에 있음)
FACE_MODEL = os.path.join(BASE_DIR, 'models', 'yolov11n-face.engine')   # 얼굴 검출

# 얼굴 인식(InsightFace)
INSIGHTFACE_MODEL = 'buffalo_s'
INSIGHTFACE_DET_SIZE = (640, 640)
INSIGHTFACE_DET_THRESH = 0.3
INSIGHTFACE_DEVICE = 'cpu'       # 얼굴 인식 장치. 'gpu' 는 젯슨에서 메모리 부족 오류(CUBLAS_STATUS_ALLOC_FAILED,
                                 # NvMapMemAlloc error 12)가 나서 'cpu' 로 둠. 2초 간격·미식별 사람만 비교해서 CPU 로 충분
COMPARE_INTERVAL = 2.0          # 같은 사람 얼굴을 다시 비교하는 간격(초)

# ── 카메라 ─────────────────────────────────────────────
CAM_WIDTH = 1280
CAM_HEIGHT = 720
CAM_FPS = 30
CAMERA_INDEX = 0                # USB 카메라 번호 (카메라 입력·c 키 전환 때 여는 카메라)
LOCAL_VIEW_SIZE = (1280, 720)   # 젯슨 화면 창 크기. 창에서 f 를 누르면 전체 화면

# ── 앱 송출 ────────────────────────────────────────────
STREAMING = True                # 앱 송출(zrok 터널 포함). 젯슨 화면만 보고 테스트할 때만 False

# 서버 인증 방식 (blurking_auth.py)
#   "enforce" : 토큰이 없거나 권한이 없으면 막음  ← 지금 설정
#   "log"     : 확인만 하고 막지 않음 (막혔어야 할 요청만 터미널에 출력)
#   "off"     : 인증 안 함
AUTH_MODE = 'enforce'

# 보호자도 원인 분석 영상을 볼 수 있게 할지 (관리자는 원본, 보호자는 얼굴 블러본). False 면 관리자만.
GUARDIAN_CAN_VIEW_FALL_VIDEO = True

# 앱 외 도구(PC 뷰어 등)용 고정 API 토큰. 코드에 적지 말고 환경변수 BLURKING_API_TOKEN 으로 넣을 것.

# ── 녹화 영상 입력 ──────────────────────────────────────────
VIDEO_DIR = 'videos'        # main.py 시작 메뉴에 이 폴더의 영상을 목록으로 보여 줌
VIDEO_LOOP_GAP_SEC = 1.0        # 영상 사이 검은 화면 시간(초)
VIDEO_ALERT_INTERVAL_SEC = 0    # 반복 중 알림 간격(초). 0 = 넘어질 때마다 알림, 120 = 2분에 한 번만

# 원인 분석 영상 길이(초): 낙상 판정 순간 기준 앞 / 뒤. 낙상은 넘어진 뒤 약 1.5초에 판정되므로 앞 5초면 넘어지는 장면이 들어감
CLIP_PRE_SEC = 5.0
CLIP_POST_SEC = 5.0


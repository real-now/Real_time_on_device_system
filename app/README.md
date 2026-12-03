# app/ — Blurking 관리자·보호자 앱 (Flutter)

Jetson 서버가 보내는 영상을 실시간으로 보고, 낙상 알림과 원인 분석 영상을 확인하는 Android 앱입니다.
같은 스트림을 받아도 **앱이 가진 키로 풀리는 얼굴만** 원본으로 보입니다.

![관리자 앱과 보호자 앱 비교](../docs/app_compare.png)

## 기능

| 구분 | 관리자 앱 | 보호자 앱 |
|---|---|---|
| 실시간 CCTV | 모든 얼굴 복원 (관리자 키) | 담당 입소자 얼굴만 복원 |
| 낙상 알림 | FCM 푸시 + 낙상 이력 | 담당 입소자 낙상만 |
| 원인 분석 영상 | 다시보기(얼굴별 암호화본 복호화), 원본 저장 | 다시보기, 블러본 저장 |
| 얼굴 등록 | 모든 입소자 | 담당 입소자 |
| 기타 | 가입자 관리, 미식별 인물 수동 배정 | — |

## 구현 포인트

- **얼굴별 복호화 스트림** (`lib/widgets/mjpeg_view.dart`): 서버의 바이너리 프레임(블러 JPEG + 얼굴 패킷)을 읽고, 가진 키로 AES-256-GCM 복호화에 성공한 얼굴만 블러 위에 합성. 프레임 구조는 [`../docs/packet.png`](../docs/packet.png)
- **역할 기반 접근**: Firebase Auth 로그인 → Firestore `users/{uid}` 의 역할(관리자/보호자)로 화면 분기. 서버 요청마다 로그인 토큰을 헤더로 보냄 (`lib/services/auth_headers.dart`)
- **입소자별 키**: 보호자는 Firestore `resident_keys/{입소자}` 중 담당 입소자 문서만 읽을 수 있음 ([`firestore.rules`](firestore.rules))
- **서버 주소 실시간 반영**: Jetson 이 새 터널 주소를 Firestore `app_config/server` 에 쓰면 앱이 구독해 재설치 없이 재연결 (`lib/services/api_service.dart`)
- **푸시 알림**: FCM 토큰을 사용자 문서에 저장하고, Jetson 이 낙상 확정 시 FCM v1 로 발송

## 폴더 구성

```
lib/
├── main.dart                     앱 시작, Firebase 초기화
├── firebase_options.example.dart Firebase 설정 예시 (복사해서 firebase_options.dart 로 사용)
├── models/                       낙상 이벤트·입소자·사용자 모델
├── screens/
│   ├── auth/                     로그인·회원가입
│   ├── admin/                    관리자 홈·가입자 관리·설정·복호화 화면
│   ├── guardian/                 보호자 홈·낙상 이력·얼굴 등록·설정
│   └── history_screen.dart       낙상 이력 공통 화면
├── services/                     서버 API·인증 헤더·로그인·FCM
└── widgets/mjpeg_view.dart       얼굴별 복호화 스트림 뷰어
firestore.rules                   Firestore 보안 규칙
```

## 빌드

1. Flutter 3.24.x (Dart 3.5) 설치
2. Firebase 콘솔에서 Android 앱(패키지 `com.example.blurking_app`)을 등록하고
   - `google-services.json` → `android/app/` 에 저장
   - `lib/firebase_options.example.dart` 를 `lib/firebase_options.dart` 로 복사해 값 채우기
3. Firestore 규칙: `firestore.rules` 내용을 콘솔 → Firestore → 규칙에 게시
4. 빌드
   ```bash
   flutter pub get
   flutter build apk --release
   ```

> `firebase_options.dart`, `google-services.json`, 서명 키는 `.gitignore` 에 들어 있어 저장소에 올라가지 않습니다.
> 32비트 에뮬레이터(예: 블루스택 32-bit)에서는 흰 화면만 뜰 수 있어 64비트 환경에서 실행하세요.

## 개발 분담

- 앱 개발, Firebase 구성: 조민혁
- 이제진: 서버 요청 인증 헤더 추가와 보안 규칙 작성, 서버 주소 실시간 반영, 낙상 다시보기 복호화·영상 저장 오류 수정, 중복 푸시 수정

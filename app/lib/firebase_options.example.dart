// Firebase 설정 예시 파일.
// 이 파일을 같은 폴더에 firebase_options.dart 로 복사한 뒤, Firebase 콘솔 → 프로젝트 설정 → 내 앱(Android)
// 의 값으로 채우세요. firebase_options.dart 는 .gitignore 에 들어 있어 깃에 올라가지 않습니다.
import 'package:firebase_core/firebase_core.dart';

const firebaseOptions = FirebaseOptions(
  apiKey: "YOUR_API_KEY",
  authDomain: "YOUR_PROJECT_ID.firebaseapp.com",
  projectId: "YOUR_PROJECT_ID",
  storageBucket: "YOUR_PROJECT_ID.firebasestorage.app",
  messagingSenderId: "YOUR_SENDER_ID",
  appId: "YOUR_ANDROID_APP_ID",
);

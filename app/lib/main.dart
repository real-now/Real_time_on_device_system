import 'package:flutter/material.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'screens/auth/login_screen.dart';
import 'screens/auth/sign_up_screen.dart';
import 'screens/guardian/guardian_home.dart';
import 'screens/admin/admin_home.dart';
import 'services/api_service.dart';
import 'firebase_options.dart';

// FCM 원격 푸시 수신기 (notification 키가 포함된 메세지는 안드로이드 OS가 트레이에 자동 표시)
@pragma('vm:entry-point')
Future<void> _firebaseMessagingBackgroundHandler(RemoteMessage message) async {
  await Firebase.initializeApp(options: firebaseOptions);
}

// Firebase 설정은 lib/firebase_options.dart 에 있음 (깃에 올리지 않음).
// lib/firebase_options.example.dart 를 복사해 본인 프로젝트 값으로 채우세요.

void main() async {
  WidgetsFlutterBinding.ensureInitialized();
  
  if (Firebase.apps.isEmpty) {
    await Firebase.initializeApp(options: firebaseOptions);
  }
  
  await ApiService.initBaseUrl();
  FirebaseMessaging.onBackgroundMessage(_firebaseMessagingBackgroundHandler);
  runApp(const BlurkingApp());
}

class BlurkingApp extends StatelessWidget {
  const BlurkingApp({super.key});

  @override
  Widget build(BuildContext context) {
    return MaterialApp(
      title: 'Blurking',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        colorScheme: ColorScheme.fromSeed(
          seedColor: Colors.red,
          brightness: Brightness.light,
        ),
        scaffoldBackgroundColor: const Color(0xFFF8F9FA),
        useMaterial3: true,
      ),
      initialRoute: '/',
      routes: {
        '/': (context) => const LoginScreen(),
        '/sign_up': (context) => const SignUpScreen(),
        '/guardian': (context) => const GuardianHome(),
        '/admin': (context) => const AdminHome(),
      },
    );
  }
}

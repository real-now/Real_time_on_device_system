import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'auth_service.dart';

class FcmService {
  static final FirebaseMessaging _messaging = FirebaseMessaging.instance;
  static final FlutterLocalNotificationsPlugin _localNotifications =
      FlutterLocalNotificationsPlugin();

  static Future<void> init() async {
    // 권한 요청
    await _messaging.requestPermission(
      alert: true,
      badge: true,
      sound: true,
    );

    // 안드로이드 고우선순위 헤드업 알림 채널 생성
    const androidChannel = AndroidNotificationChannel(
      'fall_detection_channel',
      'Blurking 낙상 긴급 경보',
      description: '입소자 낙상 사고 발생 시 스마트폰 상단 팝업 경보를 전송합니다',
      importance: Importance.max,
      playSound: true,
      enableVibration: true,
    );

    const androidSettings =
        AndroidInitializationSettings('@mipmap/ic_launcher');
    const initSettings = InitializationSettings(android: androidSettings);
    await _localNotifications.initialize(initSettings);

    await _localNotifications
        .resolvePlatformSpecificImplementation<
            AndroidFlutterLocalNotificationsPlugin>()
        ?.createNotificationChannel(androidChannel);

    // FCM 토큰 가져오기 및 저장
    final token = await _messaging.getToken();
    print('[FCM 디버그] 내 기기 FCM 토큰: $token');
    if (token != null && AuthService.currentUser != null) {
      await AuthService.updateFcmToken(AuthService.currentUser!.uid, token);
    }

    // 토큰 갱신 시 업데이트
    _messaging.onTokenRefresh.listen((newToken) {
      if (AuthService.currentUser != null) {
        AuthService.updateFcmToken(AuthService.currentUser!.uid, newToken);
      }
    });

    // 포그라운드 알림 수신
    FirebaseMessaging.onMessage.listen((RemoteMessage message) {
      _showLocalNotification(message);
    });
  }

  // 실시간 낙상 발생 시 스마트폰 상단 팝업 경보 발송 (관리자/보호자 구분 타이틀)
  static Future<void> showFallAlertNotification(
      String residentName, String time, {bool isManagement = false}) async {
    // 로그아웃 상태 시 알림 완전 차단
    if (AuthService.currentUser == null) {
      print('[알림 차단] 현재 로그아웃 상태이므로 알림을 송신하지 않습니다.');
      return;
    }

    try {
      final prefs = await SharedPreferences.getInstance();
      final enabled = prefs.getBool('push_notifications_enabled') ?? true;
      if (!enabled) {
        print('[알림 비활성화] 사용자가 낙상 감지 알림을 꺼두었습니다.');
        return;
      }
    } catch (_) {}

    final title = isManagement
        ? '🚨 낙상 사고 발생! (관리자)'
        : '🚨 낙상 사고 발생! (보호자)';

    final bodyText = residentName.endsWith('입소자')
        ? '$residentName의 낙상 사고가 감지되었습니다! ($time)'
        : '$residentName 입소자의 낙상 사고가 감지되었습니다! ($time)';

    const androidDetails = AndroidNotificationDetails(
      'fall_detection_channel',
      'Blurking 낙상 긴급 경보',
      channelDescription: '입소자 낙상 사고 발생 시 스마트폰 상단 팝업 경보를 전송합니다',
      importance: Importance.max,
      priority: Priority.high,
      fullScreenIntent: true,
      enableVibration: true,
      playSound: true,
    );
    const details = NotificationDetails(android: androidDetails);

    await _localNotifications.show(
      DateTime.now().millisecondsSinceEpoch ~/ 1000,
      title,
      bodyText,
      details,
    );
  }

  static Future<void> _showLocalNotification(RemoteMessage message) async {
    // 로그아웃 상태 시 알림 차단
    if (AuthService.currentUser == null) return;

    const androidDetails = AndroidNotificationDetails(
      'fall_detection_channel',
      'Blurking 낙상 긴급 경보',
      channelDescription: '입소자 낙상 사고 발생 시 스마트폰 상단 팝업 경보를 전송합니다',
      importance: Importance.max,
      priority: Priority.high,
      fullScreenIntent: true,
      enableVibration: true,
      playSound: true,
    );
    const details = NotificationDetails(android: androidDetails);

    await _localNotifications.show(
      DateTime.now().millisecondsSinceEpoch ~/ 1000,
      message.notification?.title ?? '🚨 낙상 사고 발생!',
      message.notification?.body ?? '입소자의 낙상 사고가 감지되었습니다. 앱에서 즉시 확인해주세요.',
      details,
    );
  }
}

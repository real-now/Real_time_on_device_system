import 'package:firebase_auth/firebase_auth.dart';

/// 젯슨 서버 요청에 붙일 공통 헤더.
/// - Authorization: Firebase 로그인 토큰. Firebase가 토큰을 저장해 두고 만료 전에 새로 받으므로 요청마다 불러도 된다.
/// - skip_zrok_interstitial: zrok 무료 주소가 브라우저에 보여 주는 "Visit Share" 안내 페이지를 건너뛰는 헤더.
/// 로그인 전이거나 토큰을 못 받으면 토큰 없이 보낸다(서버가 "log" 모드면 그대로 통과).
Future<Map<String, String>> authHeaders() async {
  final headers = <String, String>{'skip_zrok_interstitial': '1'};
  try {
    final token = await FirebaseAuth.instance.currentUser?.getIdToken();
    if (token != null && token.isNotEmpty) {
      headers['Authorization'] = 'Bearer $token';
    }
  } catch (_) {}
  return headers;
}

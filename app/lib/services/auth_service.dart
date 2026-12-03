import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:cloud_firestore/cloud_firestore.dart';
import '../models/user_model.dart';
import '../main.dart';

class AuthService {
  static final FirebaseAuth _auth = FirebaseAuth.instance;
  static final FirebaseFirestore _db = FirebaseFirestore.instance;

  // 현재 로그인 유저
  static User? get currentUser => _auth.currentUser;

  // 로그인
  static Future<UserModel?> login(String email, String password) async {
    try {
      final result = await _auth.signInWithEmailAndPassword(
        email: email,
        password: password,
      );
      if (result.user == null) return null;
      return await getUserInfo(result.user!.uid);
    } catch (e) {
      return null;
    }
  }

  // 회원가입 (신규 계정)
  static Future<UserModel?> signUp({
    required String email,
    required String password,
    required String name,
    required String role,
  }) async {
    try {
      final result = await _auth.createUserWithEmailAndPassword(
        email: email,
        password: password,
      );

      if (result.user == null) return null;

      final uid = result.user!.uid;
      await _db.collection('users').doc(uid).set({
        'name': name,
        'email': email,
        'role': role,
        'fcmToken': '',
        'assignedResidents': [],
        'createdAt': DateTime.now().toIso8601String(),
      });

      return await getUserInfo(uid);
    } catch (e) {
      print('회원가입 실패: $e');
      return null;
    }
  }

  // 유저 정보 가져오기
  static Future<UserModel?> getUserInfo(String uid) async {
    try {
      final doc = await _db.collection('users').doc(uid).get();
      if (!doc.exists) return null;
      return UserModel.fromMap(uid, doc.data()!);
    } catch (e) {
      return null;
    }
  }

  // 보호자 계정 생성 (관리자 세션 유지하며 secondary FirebaseApp 활용)
  static Future<bool> createGuardian({
    required String email,
    required String password,
    required String name,
    required List<String> assignedResidents,
  }) async {
    FirebaseApp? secondaryApp;
    try {
      // 관리자 로그인 세션 유지를 위해 독립적인 보조 FirebaseApp 생성
      secondaryApp = await Firebase.initializeApp(
        name: 'SecondaryApp_${DateTime.now().millisecondsSinceEpoch}',
        options: firebaseOptions,
      );

      final secondaryAuth = FirebaseAuth.instanceFor(app: secondaryApp);
      final result = await secondaryAuth.createUserWithEmailAndPassword(
        email: email,
        password: password,
      );

      if (result.user == null) {
        await secondaryApp.delete();
        return false;
      }

      final newUid = result.user!.uid;
      print('생성된 UID: $newUid');
      print('저장할 데이터: $name, $email, $assignedResidents');

      // 관리자의 Firestore 권한을 이용해 users 컬렉션에 보호자 정보 저장
      await _db.collection('users').doc(newUid).set({
        'name': name,
        'email': email,
        'role': 'guardian',
        'fcmToken': '',
        'assignedResidents': assignedResidents,
      });

      print('Firestore 저장 완료');
      await secondaryApp.delete();
      return true;
    } catch (e) {
      print('보호자 생성 에러: $e');
      if (secondaryApp != null) {
        try {
          await secondaryApp.delete();
        } catch (_) {}
      }
      return false;
    }
  }
  // 보호자 목록 가져오기
  static Future<List<UserModel>> getGuardians() async {
    try {
      final query = await _db
          .collection('users')
          .where('role', isEqualTo: 'guardian')
          .get();
      return query.docs
          .map((doc) => UserModel.fromMap(doc.id, doc.data()))
          .toList();
    } catch (e) {
      return [];
    }
  }

  // 보호자 삭제
  static Future<bool> deleteGuardian(String uid) async {
    try {
      await _db.collection('users').doc(uid).delete();
      return true;
    } catch (e) {
      return false;
    }
  }

  // 보호자의 담당 입소자 변경
  static Future<bool> updateGuardianAssignedResidents(
    String uid,
    List<String> assignedResidents,
  ) async {
    try {
      await _db.collection('users').doc(uid).update({
        'assignedResidents': assignedResidents,
      });
      return true;
    } catch (e) {
      return false;
    }
  }

  // FCM 토큰 업데이트 (동일 기기 중복 토큰 정리)
  static Future<void> updateFcmToken(String uid, String token) async {
    try {
      if (token.isEmpty) return;

      // 1. 기존에 동일한 기기 FCM 토큰을 가진 다른 유저 문서의 fcmToken을 비움 (중복 수신 완전 차단)
      // (보안) 보안 규칙 적용 후 보호자는 다른 사용자 문서를 읽을 수 없어 여기서 실패할 수 있다.
      // 실패해도 아래 2번(내 토큰 저장)은 해야 하므로 따로 감싼다. 중복 푸시는 젯슨 서버가 걸러 준다.
      try {
        final query = await _db
            .collection('users')
            .where('fcmToken', isEqualTo: token)
            .get();

        for (var doc in query.docs) {
          if (doc.id != uid) {
            await doc.reference.update({'fcmToken': ''});
          }
        }
      } catch (_) {}

      // 2. 현재 로그인한 유저 문서에만 기기 FCM 토큰 단일 저장
      await _db.collection('users').doc(uid).update({'fcmToken': token});
    } catch (e) {}
  }

  // 로그아웃 (FCM 푸시 토큰 삭제 및 세션 해제)
  static Future<void> logout() async {
    try {
      final uid = currentUser?.uid;
      if (uid != null && uid.isNotEmpty) {
        // DB에서 FCM 토큰 삭제하여 로그아웃 상태에서 알림 차단
        await _db.collection('users').doc(uid).update({'fcmToken': ''});
      }
      await FirebaseMessaging.instance.deleteToken();
    } catch (_) {}
    await _auth.signOut();
  }
}

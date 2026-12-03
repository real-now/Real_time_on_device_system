import 'dart:async';
import 'dart:convert';
import 'package:flutter/foundation.dart' show ValueNotifier; // 다른 패키지 이름과 겹치지 않게 필요한 것만
import 'package:http/http.dart' as http;
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:shared_preferences/shared_preferences.dart';
import '../models/fall_event_model.dart';
import '../models/resident_model.dart';
import '../models/user_model.dart';
import 'package:cryptography/cryptography.dart';
import 'auth_service.dart';
import 'auth_headers.dart';

class ApiService {
  static String baseUrl = 'http://your-ngrok-url';
  // (신규) 로그인한 사용자의 얼굴 키 (관리자: 마스터키+전체 입소자 키 / 보호자: 담당 입소자 키).
  // 홈 화면이 실시간 영상용으로 읽을 때 같이 저장해 두고, 낙상 영상 다시보기에서도 같은 키를 쓴다.
  static List<SecretKey> myFaceKeys = [];
  // (신규) 서버 주소 실시간 반영: 젯슨이 재시작해 zrok 주소가 바뀌면 app_config/server 문서가 갱신되고,
  // 앱이 그 변경을 바로 받아 baseUrl 을 바꾼다. 화면들은 baseUrlNotifier 를 듣고 다시 그려서 새 주소로 재연결.
  static final ValueNotifier<String> baseUrlNotifier = ValueNotifier<String>('');
  static StreamSubscription? _serverUrlSub;

  static void _applyBaseUrl(String url) {
    final u = sanitizeUrl(url);
    if (u.isEmpty) return;
    baseUrl = u;
    if (baseUrlNotifier.value != u) baseUrlNotifier.value = u;
  }

  // 로그인한 뒤에만 시작 (보안 규칙상 로그인해야 app_config/server 를 읽을 수 있음). 여러 번 불러도 하나만 유지
  static void watchServerUrl() {
    _serverUrlSub?.cancel();
    _serverUrlSub = _db.collection('app_config').doc('server').snapshots().listen((doc) async {
      final cloudUrl = (doc.data()?['baseUrl'] ?? '').toString();
      if (cloudUrl.isEmpty || sanitizeUrl(cloudUrl) == baseUrl) return;
      _applyBaseUrl(cloudUrl);
      try {
        final prefs = await SharedPreferences.getInstance();
        await prefs.setString('server_url', baseUrl);
      } catch (_) {}
    }, onError: (_) {});
  }
  static final FirebaseFirestore _db = FirebaseFirestore.instance;
  static final Set<String> _seenEventIds = {};
  static bool _initialStreamLoaded = false;

  static String sanitizeUrl(String url) {
    var trimmed = url.trim();
    while (trimmed.endsWith('/')) {
      trimmed = trimmed.substring(0, trimmed.length - 1);
    }
    if (trimmed.endsWith('/stream')) {
      trimmed = trimmed.substring(0, trimmed.length - 7);
    }
    if (trimmed.endsWith('/video')) {
      trimmed = trimmed.substring(0, trimmed.length - 6);
    }
    while (trimmed.endsWith('/')) {
      trimmed = trimmed.substring(0, trimmed.length - 1);
    }
    return trimmed;
  }

  // 서버 URL 초기화 (SharedPreferences + Firestore 실시간 클라우드 동기화)
  static Future<void> initBaseUrl() async {
    if (AuthService.currentUser != null) watchServerUrl(); // (신규) 이후 주소 변경은 실시간으로 반영
    try {
      final prefs = await SharedPreferences.getInstance();
      final savedUrl = prefs.getString('server_url');
      if (savedUrl != null && savedUrl.isNotEmpty) {
        _applyBaseUrl(savedUrl);
      }

      // 1. app_config/server 문서 확인 (젯슨 자동 갱신 ngrok 주소)
      final appConfigDoc = await _db.collection('app_config').doc('server').get();
      if (appConfigDoc.exists) {
        final cloudUrl = appConfigDoc.data()?['baseUrl'] ?? '';
        if (cloudUrl.toString().isNotEmpty) {
          _applyBaseUrl(cloudUrl.toString());
          await prefs.setString('server_url', baseUrl);
          return;
        }
      }

      // 2. settings/server_config 문서 확인 (관리자 저장 ngrok 주소)
      final doc = await _db.collection('settings').doc('server_config').get();
      if (doc.exists) {
        final cloudUrl = doc.data()?['baseUrl'] ?? '';
        if (cloudUrl.toString().isNotEmpty) {
          _applyBaseUrl(cloudUrl.toString());
          await prefs.setString('server_url', baseUrl);
        }
      }
    } catch (_) {}
  }

  // 관리자 마스터키 수신 (app_config/keys -> adminMasterKey 또는 adminStreamKey)
  static Future<SecretKey?> fetchAdminMasterKey() async {
    try {
      final doc = await _db.collection('app_config').doc('keys').get();
      if (!doc.exists) return null;
      final data = doc.data();
      final b64 = (data?['adminMasterKey'] ?? data?['adminStreamKey']) as String?;
      if (b64 == null || b64.isEmpty) return null;
      return SecretKey(base64Decode(b64));
    } catch (_) {
      return null;
    }
  }

  // 입소자 이름별 얼굴 복호화 키 수신 (app_config/resident_keys -> { residentName: SecretKey })
  static Future<Map<String, SecretKey>> fetchResidentKeys() async {
    final Map<String, SecretKey> keys = {};
    try {
      final doc = await _db.collection('app_config').doc('resident_keys').get();
      if (doc.exists && doc.data() != null) {
        final data = doc.data()!;
        for (var entry in data.entries) {
          final b64 = entry.value.toString();
          if (b64.isNotEmpty) {
            keys[entry.key.trim()] = SecretKey(base64Decode(b64));
          }
        }
      }
    } catch (_) {}
    return keys;
  }

  // (보안) 보호자용: 담당 입소자 키만 읽기 (resident_keys/{입소자 문서 ID} -> { name, key })
  // 보안 규칙 적용 후 보호자는 app_config/resident_keys(전체 키)를 읽을 수 없고, 이 문서들만 읽을 수 있다.
  static Future<Map<String, SecretKey>> fetchMyResidentKeys(List<String> residentIds) async {
    final Map<String, SecretKey> keys = {};
    for (final id in residentIds) {
      try {
        final doc = await _db.collection('resident_keys').doc(id).get();
        final data = doc.data();
        final name = (data?['name'] ?? '').toString().trim();
        final b64 = (data?['key'] ?? '').toString();
        if (name.isNotEmpty && b64.isNotEmpty) {
          keys[name] = SecretKey(base64Decode(b64));
        }
      } catch (_) {}
    }
    return keys;
  }

  // 구글 Firestore app_config/keys 문서에서 스트림 AES-256-GCM 복호화 키 수신
  static Future<SecretKey?> fetchStreamKey({required bool isAdmin}) async {
    try {
      final doc = await _db.collection('app_config').doc('keys').get();
      if (!doc.exists) {
        print('[스트림 키 수신 실패] app_config/keys 문서가 존재하지 않습니다.');
        return null;
      }

      final fieldName = isAdmin ? 'adminStreamKey' : 'guardianStreamKey';
      final base64Key = doc.data()?[fieldName] as String?;

      if (base64Key == null || base64Key.isEmpty) {
        print('[스트림 키 수신 실패] $fieldName 필드가 비어있습니다.');
        return null;
      }

      return SecretKey(base64Decode(base64Key));
    } catch (e) {
      print('[스트림 키 수신 에러] $e');
      return null;
    }
  }

  // 관리자 전용 킬스위치 설정 (app_config/server 문서의 guardianBlurForced 필드)
  static Future<void> setGuardianBlurForced(bool forced) async {
    try {
      await _db.collection('app_config').doc('server').set(
        {'guardianBlurForced': forced},
        SetOptions(merge: true),
      );
    } catch (e) {
      print('[킬스위치 설정 에러] $e');
    }
  }

  // 서버 URL 설정 (SharedPreferences 및 Firestore 클라우드 자동 공유 저장)
  static Future<void> setBaseUrl(String url) async {
    baseUrl = sanitizeUrl(url);
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString('server_url', baseUrl);

      // Firestore 클라우드에 공유 주소 저장 (모든 보호자 앱 자동 연결)
      await _db.collection('settings').doc('server_config').set({
        'baseUrl': baseUrl,
        'updatedAt': DateTime.now().toIso8601String(),
      });
    } catch (_) {}
  }

  // 젯슨 서버 연결 테스트 (/health)
  static Future<bool> testConnection([String? testUrl]) async {
    try {
      final targetUrl = sanitizeUrl((testUrl != null && testUrl.isNotEmpty) ? testUrl : baseUrl);
      final response = await http
          .get(
            Uri.parse('$targetUrl/health'),
            headers: {'ngrok-skip-browser-warning': 'true'},
          )
          .timeout(const Duration(seconds: 5));
      return response.statusCode == 200;
    } catch (e) {
      return false;
    }
  }

  // 실시간 낙상 이력 스트림 (Firestore Stream)
  static Stream<List<FallEventModel>> getHistoryStream({
    String? residentId,
    String? guardianId,
  }) {
    Query query = _db
        .collection('fall_events')
        .orderBy('time', descending: true)
        .limit(50);

    if (residentId != null) {
      query = query.where('residentId', isEqualTo: residentId);
    }

    return query.snapshots().asyncMap((snapshot) async {
      List<String>? targetResidentIds;
      List<String> targetResidentNames = [];

      if (guardianId != null && guardianId.isNotEmpty) {
        final userDoc = await _db.collection('users').doc(guardianId).get();
        if (userDoc.exists) {
          final assigned = List<String>.from(userDoc.data()?['assignedResidents'] ?? []);
          targetResidentIds = assigned;

          for (var rId in assigned) {
            final rDoc = await _db.collection('residents').doc(rId).get();
            if (rDoc.exists) {
              final name = rDoc.data()?['name'] ?? '';
              if (name.toString().isNotEmpty) {
                targetResidentNames.add(name.toString());
              }
            }
          }
        }
      }

      // 실시간 낙상 사고 수신 시 이력 스냅샷 동기화 (원격 알림은 구글 FCM v1 푸시가 전담)
      if (!_initialStreamLoaded) {
        for (var doc in snapshot.docs) {
          _seenEventIds.add(doc.id);
        }
        _initialStreamLoaded = true;
      }

      var events = snapshot.docs
          .map((doc) =>
              FallEventModel.fromMap(doc.id, doc.data() as Map<String, dynamic>))
          .toList();

      final ids = targetResidentIds;
      if (ids != null) {
        // 담당 입소자 ID 매칭 OR 담당 입소자 성함 매칭 OR 미식별 입소자 노출
        events = events.where((e) {
          return ids.contains(e.residentId) ||
                 targetResidentNames.contains(e.residentName) ||
                 e.residentName == "미식별 입소자" ||
                 e.residentName == "Unknown" ||
                 e.residentName.isEmpty;
        }).toList();
      }

      return events;
    });
  }

  // 낙상 이력 조회 (Firestore)
  static Future<List<FallEventModel>> getHistory({
    String? residentId,
    String? guardianId,
  }) async {
    try {
      List<String>? targetResidentIds;
      List<String> targetResidentNames = [];

      if (guardianId != null && guardianId.isNotEmpty) {
        final userDoc = await _db.collection('users').doc(guardianId).get();
        if (userDoc.exists) {
          final assigned = List<String>.from(userDoc.data()?['assignedResidents'] ?? []);
          targetResidentIds = assigned;

          for (var rId in assigned) {
            final rDoc = await _db.collection('residents').doc(rId).get();
            if (rDoc.exists) {
              final name = rDoc.data()?['name'] ?? '';
              if (name.toString().isNotEmpty) {
                targetResidentNames.add(name.toString());
              }
            }
          }
        }
      }

      Query query = _db
          .collection('fall_events')
          .orderBy('time', descending: true)
          .limit(50);

      if (residentId != null) {
        query = query.where('residentId', isEqualTo: residentId);
      }

      final snapshot = await query.get();
      var events = snapshot.docs
          .map((doc) =>
              FallEventModel.fromMap(doc.id, doc.data() as Map<String, dynamic>))
          .toList();

      final ids = targetResidentIds;
      if (ids != null) {
        events = events.where((e) {
          return ids.contains(e.residentId) ||
                 targetResidentNames.contains(e.residentName) ||
                 e.residentName == "미식별 입소자" ||
                 e.residentName == "Unknown" ||
                 e.residentName.toString().isEmpty;
        }).toList();
      }

      return events;
    } catch (e) {
      return [];
    }
  }

  // 낙상 확인 처리 (사용자별 개별 확인 리스트 연동)
  static Future<void> confirmFall(String eventId, [String? userUid]) async {
    final uid = userUid ?? AuthService.currentUser?.uid;
    if (uid != null && uid.isNotEmpty) {
      await _db.collection('fall_events').doc(eventId).update({
        'confirmedBy': FieldValue.arrayUnion([uid]),
        'confirmed': false,
      });
    } else {
      await _db
          .collection('fall_events')
          .doc(eventId)
          .update({'confirmed': true});
    }
  }

  // 실시간 입소자 목록 스트림 (Firestore Stream)
  static Stream<List<ResidentModel>> getResidentsStream({
    String? guardianId,
  }) {
    Query query = _db.collection('residents');
    if (guardianId != null && guardianId.isNotEmpty) {
      query = query.where('guardianId', isEqualTo: guardianId);
    }
    return query.snapshots().map((snapshot) => snapshot.docs
        .map((doc) =>
            ResidentModel.fromMap(doc.id, doc.data() as Map<String, dynamic>))
        .toList());
  }

  // 실시간 보호자 목록 스트림 (Firestore Stream)
  static Stream<List<UserModel>> getGuardiansStream() {
    return _db
        .collection('users')
        .where('role', isEqualTo: 'guardian')
        .snapshots()
        .map((snapshot) => snapshot.docs
            .map((doc) => UserModel.fromMap(doc.id, doc.data()))
            .toList());
  }

  // 입소자 목록 조회
  static Future<List<ResidentModel>> getResidents({
    String? guardianId,
  }) async {
    try {
      Query query = _db.collection('residents');
      if (guardianId != null) {
        query = query.where('guardianId', isEqualTo: guardianId);
      }
      final snapshot = await query.get();
      return snapshot.docs
          .map((doc) => ResidentModel.fromMap(
              doc.id, doc.data() as Map<String, dynamic>))
          .toList();
    } catch (e) {
      return [];
    }
  }

  // 입소자 추가
  static Future<bool> addResident(String name, String guardianId) async {
    try {
      await _db.collection('residents').add({
        'name': name,
        'guardianId': guardianId,
        'registeredAt': DateTime.now().toIso8601String(),
        'faceRegistered': false,
      });
      return true;
    } catch (e) {
      return false;
    }
  }

  // 입소자 삭제
  static Future<bool> deleteResident(String id) async {
    try {
      await _db.collection('residents').doc(id).delete();
      return true;
    } catch (e) {
      return false;
    }
  }

  // 얼굴 등록 (Jetson으로 전송 & Firestore faceRegistered 상태 업데이트)
  static Future<bool> registerFace(
    String name,
    List<int> imageBytes, {
    String? residentId,
  }) async {
    try {
      var request = http.MultipartRequest(
        'POST',
        Uri.parse('$baseUrl/register'),
      );
      request.headers['ngrok-skip-browser-warning'] = 'true';
      request.headers.addAll(await authHeaders()); // (보안) 로그인 토큰
      request.fields['name'] = name;
      request.files.add(
        http.MultipartFile.fromBytes(
          'image',
          imageBytes,
          filename: 'face.jpg',
        ),
      );
      final response = await request.send();
      if (response.statusCode == 200) {
        // Firestore의 입소자 faceRegistered 상태를 true로 업데이트
        if (residentId != null && residentId.isNotEmpty) {
          await _db.collection('residents').doc(residentId).update({
            'faceRegistered': true,
          });
        } else {
          final snapshot = await _db
              .collection('residents')
              .where('name', isEqualTo: name)
              .get();
          for (var doc in snapshot.docs) {
            await doc.reference.update({'faceRegistered': true});
          }
        }
        return true;
      }
      return false;
    } catch (e) {
      return false;
    }
  }

  // 전체 낙상 이력 및 젯슨 비디오 파일 전체 초기화
  static Future<bool> clearFallHistory() async {
    try {
      // 1. Firestore의 모든 fall_events 문서 삭제
      final snapshot = await _db.collection('fall_events').get();
      for (var doc in snapshot.docs) {
        await doc.reference.delete();
      }

      // 2. 젯슨 서버의 저장된 30초 mp4 비디오 파일 폴더 삭제 요청
      final targetUrl = sanitizeUrl(baseUrl);
      try {
        await http.post(
          Uri.parse('$targetUrl/clear_fall_videos'),
          headers: {
            ...await authHeaders(), // (보안) 로그인 토큰
            'Content-Type': 'application/json',
            'ngrok-skip-browser-warning': 'true',
          },
        ).timeout(const Duration(seconds: 4));
      } catch (_) {}

      return true;
    } catch (e) {
      return false;
    }
  }

  // 전체 얼굴 DB 초기화 (Jetson & Firestore 둘 다 초기화)
  static Future<bool> clearFaceDb() async {
    try {
      // 1. Firestore의 모든 입소자 faceRegistered 상태를 false로 초기화
      final snapshot = await _db.collection('residents').get();
      for (var doc in snapshot.docs) {
        await doc.reference.update({'faceRegistered': false});
      }

      // 2. Jetson 서버로 얼굴 DB 삭제 요청
      final targetUrl = sanitizeUrl(baseUrl);
      final response = await http.post(
        Uri.parse('$targetUrl/clear_face_db'),
        headers: {
          ...await authHeaders(), // (보안) 로그인 토큰
          'Content-Type': 'application/json',
          'ngrok-skip-browser-warning': 'true',
        },
      ).timeout(const Duration(seconds: 5));
      return response.statusCode == 200 || response.statusCode == 201;
    } catch (e) {
      return false;
    }
  }

  // 복호화 요청
  static Future<String?> decryptImage(
      String imageId, String decryptKey) async {
    try {
      final response = await http.post(
        Uri.parse('$baseUrl/decrypt'),
        headers: {
          ...await authHeaders(), // (보안) 로그인 토큰
          'Content-Type': 'application/json',
          'ngrok-skip-browser-warning': 'true',
        },
        body: jsonEncode({
          'imageId': imageId,
          'key': decryptKey,
        }),
      );
      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        return data['imageUrl'];
      }
      return null;
    } catch (e) {
      return null;
    }
  }
}
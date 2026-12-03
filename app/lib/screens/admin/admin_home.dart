import 'dart:async';
import 'dart:convert';
import 'package:http/http.dart' as http;
import 'package:flutter/material.dart';
import 'package:cryptography/cryptography.dart';
import '../../services/auth_service.dart';
import '../../services/api_service.dart';
import '../../services/auth_headers.dart';
import '../../models/fall_event_model.dart';
import '../../widgets/mjpeg_view.dart';
import '../guardian/fall_history_screen.dart';
import '../guardian/register_face_screen.dart';
import 'user_management_screen.dart';
import 'settings_screen.dart';

class AdminHome extends StatefulWidget {
  const AdminHome({super.key});

  @override
  State<AdminHome> createState() => _AdminHomeState();
}

class _AdminHomeState extends State<AdminHome> {
  int _currentIndex = 0;

  @override
  Widget build(BuildContext context) {
    final List<Widget> pages = [
      _CctvScreen(key: ValueKey('${ApiService.baseUrl}/stream')),
      const FallHistoryScreen(),
      const RegisterFaceScreen(assignedResidents: [], isAdmin: true),
      const UserManagementScreen(),
      const SettingsScreen(),
    ];

    return Scaffold(
      backgroundColor: const Color(0xFFF8F9FA),
      appBar: AppBar(
        backgroundColor: Colors.white,
        elevation: 1,
        shadowColor: Colors.black12,
        title: Row(
          children: [
            const Text(
              'Blurking',
              style: TextStyle(
                  color: Colors.black87, fontWeight: FontWeight.bold),
            ),
            const SizedBox(width: 8),
            Container(
              padding:
                  const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
              decoration: BoxDecoration(
                color: Colors.red,
                borderRadius: BorderRadius.circular(4),
              ),
              child: const Text(
                '관리자',
                style: TextStyle(color: Colors.white, fontSize: 12),
              ),
            ),
          ],
        ),
        actions: [
          IconButton(
            icon: const Icon(Icons.logout, color: Colors.black87),
            onPressed: () async {
              await AuthService.logout();
              if (context.mounted) {
                Navigator.pushReplacementNamed(context, '/');
              }
            },
          ),
        ],
      ),
      body: pages[_currentIndex],
      bottomNavigationBar: StreamBuilder<List<FallEventModel>>(
        stream: ApiService.getHistoryStream(),
        builder: (context, snapshot) {
          final history = snapshot.data ?? [];
          final myUid = AuthService.currentUser?.uid;
          final unconfirmedCount =
              history.where((e) => !e.isConfirmedByUser(myUid)).length;

          return BottomNavigationBar(
            currentIndex: _currentIndex,
            onTap: (index) => setState(() => _currentIndex = index),
            backgroundColor: Colors.white,
            selectedItemColor: Colors.red,
            unselectedItemColor: Colors.grey[600],
            type: BottomNavigationBarType.fixed,
            elevation: 8,
            items: [
              const BottomNavigationBarItem(
                icon: Icon(Icons.videocam),
                label: 'CCTV',
              ),
              BottomNavigationBarItem(
                icon: unconfirmedCount > 0
                    ? Badge(
                        label: Text('$unconfirmedCount'),
                        backgroundColor: Colors.red,
                        child: const Icon(Icons.history),
                      )
                    : const Icon(Icons.history),
                label: '낙상 이력',
              ),
              const BottomNavigationBarItem(
                icon: Icon(Icons.person_add),
                label: '얼굴 등록',
              ),
              const BottomNavigationBarItem(
                icon: Icon(Icons.people),
                label: '가입자',
              ),
              const BottomNavigationBarItem(
                icon: Icon(Icons.settings),
                label: '설정',
              ),
            ],
          );
        },
      ),
    );
  }
}

class _CctvScreen extends StatefulWidget {
  const _CctvScreen({super.key});

  @override
  State<_CctvScreen> createState() => _CctvScreenState();
}

class _CctvScreenState extends State<_CctvScreen> {
  int _detectedPeople = 0;
  int _fallCount = 0;
  bool _isOnline = true;
  bool _showManualOverlay = true; // 수동 배정 박스 오버레이 ON/OFF 토글
  Timer? _timer;
  Timer? _trackTimer;
  List<SecretKey> _faceKeys = [];
  List<Map<String, dynamic>> _currentTracks = [];
  List<String> _registeredPeople = [];

  @override
  void initState() {
    super.initState();
    ApiService.baseUrlNotifier.addListener(_onServerUrlChanged); // (신규) 서버 주소가 바뀌면 다시 그려 재연결
    _loadStreamKeys();
    _fetchStatusData();
    _timer = Timer.periodic(const Duration(seconds: 3), (_) {
      _fetchStatusData();
    });
    _trackTimer = Timer.periodic(const Duration(seconds: 2), (_) {
      _fetchCurrentTracks();
    });
  }

  Future<void> _loadStreamKeys() async {
    final adminMasterKey = await ApiService.fetchAdminMasterKey();
    final residentKeysMap = await ApiService.fetchResidentKeys();

    final List<SecretKey> keys = [];
    if (adminMasterKey != null) keys.add(adminMasterKey);
    keys.addAll(residentKeysMap.values);
    ApiService.myFaceKeys = keys; // (신규) 낙상 영상 다시보기에서도 같은 키 사용

    if (mounted) {
      setState(() {
        _faceKeys = keys;
      });
    }
  }

  Future<void> _fetchCurrentTracks() async {
    try {
      final response = await http.get(
        Uri.parse('${ApiService.baseUrl}/current_tracks'),
        headers: {'ngrok-skip-browser-warning': 'true', ...await authHeaders()},
      ).timeout(const Duration(seconds: 2));

      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        final tracks = List<Map<String, dynamic>>.from(data['tracks'] ?? []);
        if (mounted) {
          setState(() {
            _currentTracks = tracks;
          });
        }
      }
    } catch (_) {}
  }

  // (신규) 젯슨 재시작 등으로 서버 주소가 바뀌면 화면을 다시 그림 → 영상이 새 주소로 자동 재연결
  void _onServerUrlChanged() {
    if (!mounted) return;
    setState(() {});
    _fetchStatusData();
  }

  @override
  void dispose() {
    ApiService.baseUrlNotifier.removeListener(_onServerUrlChanged);
    _timer?.cancel();
    _trackTimer?.cancel();
    super.dispose();
  }

  Future<void> _fetchStatusData() async {
    final history = await ApiService.getHistory();
    try {
      final response = await http
          .get(
            Uri.parse('${ApiService.baseUrl}/health'),
            headers: const {'ngrok-skip-browser-warning': 'true'},
          )
          .timeout(const Duration(seconds: 3));

      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        final registered = List<String>.from(data['registered_people'] ?? []);
        final detected = data['detected_people_count'] ?? registered.length;
        if (mounted) {
          setState(() {
            _isOnline = true;
            _detectedPeople = detected;
            _fallCount = history.length;
            _registeredPeople = registered;
          });
        }
        return;
      }
    } catch (_) {}

    if (mounted) {
      setState(() {
        _isOnline = false;
        _fallCount = history.length;
      });
    }
  }

  void _showAssignIdentityDialog(int trackId) async {
    if (_registeredPeople.isEmpty) {
      final residents = await ApiService.getResidents();
      _registeredPeople = residents.map((r) => r.name).toList();
    }

    if (!mounted) return;

    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: Colors.white,
        title: Row(
          children: [
            const Icon(Icons.person_pin, color: Colors.red),
            const SizedBox(width: 8),
            Text('입소자 수동 배정 (ID: $trackId)',
                style: const TextStyle(
                    color: Colors.black87,
                    fontSize: 16,
                    fontWeight: FontWeight.bold)),
          ],
        ),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              '인식되지 않은 어르신의 성함을 직접 지정해 주세요.',
              style: TextStyle(color: Colors.grey, fontSize: 13),
            ),
            const SizedBox(height: 12),
            ..._registeredPeople.map(
              (name) => ListTile(
                leading: const Icon(Icons.check_circle_outline, color: Colors.red),
                title: Text(name, style: const TextStyle(fontWeight: FontWeight.bold)),
                onTap: () async {
                  Navigator.pop(ctx);
                  await _assignIdentity(trackId, name);
                },
              ),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('취소', style: TextStyle(color: Colors.grey)),
          ),
        ],
      ),
    );
  }

  Future<void> _assignIdentity(int trackId, String name) async {
    try {
      final response = await http.post(
        Uri.parse('${ApiService.baseUrl}/assign_identity'),
        headers: {
          ...await authHeaders(), // (보안) 로그인 토큰
          'Content-Type': 'application/json',
          'ngrok-skip-browser-warning': 'true',
        },
        body: jsonEncode({
          'trackId': trackId,
          'name': name,
        }),
      );

      if (response.statusCode == 200 && mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('$name 입소자로 수동 배정이 완료되었습니다!'),
            backgroundColor: Colors.green,
          ),
        );
        _fetchCurrentTracks();
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('수동 배정 에러: $e'), backgroundColor: Colors.red),
        );
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final streamUrl = '${ApiService.baseUrl}/stream';

    return Column(
      children: [
        Expanded(
          flex: 3,
          child: Container(
            width: double.infinity,
            color: Colors.black,
            child: LayoutBuilder(
              builder: (context, constraints) {
                final containerWidth = constraints.maxWidth;
                final containerHeight = constraints.maxHeight;

                return Stack(
                  children: [
                    Positioned.fill(
                      child: MjpegView(
                        key: ValueKey('${streamUrl}_${_faceKeys.hashCode}'),
                        streamUrl: streamUrl,
                        faceKeys: _faceKeys,
                        headers: const {
                          'ngrok-skip-browser-warning': 'true',
                          'User-Agent': 'BlurkingApp',
                        },
                      ),
                    ),

                    // 미식별 인물(Unknown / ...) 수동 지정을 위한 스케일 오버레이 탭 영역 (토글 ON 일때만 표시)
                    if (_showManualOverlay)
                      ..._currentTracks.map((track) {
                        final trackId = track['trackId'] as int? ?? 0;
                        final name = track['name'] as String? ?? '...';
                        final bbox = List<int>.from(track['bbox'] ?? [0, 0, 0, 0]);

                        if (bbox.length < 4 || (name != 'Unknown' && name != '...')) {
                          return const SizedBox.shrink();
                        }

                        // 960x540 기준 bbox -> 현재 화면 해상도로 스케일 변환
                        final scaleX = containerWidth / 960.0;
                        final scaleY = containerHeight / 540.0;

                        final left = bbox[0] * scaleX;
                        final top = bbox[1] * scaleY;
                        final width = (bbox[2] - bbox[0]) * scaleX;
                        final height = (bbox[3] - bbox[1]) * scaleY;

                        return Positioned(
                          left: left,
                          top: top,
                          width: width,
                          height: height,
                          child: GestureDetector(
                            onTap: () => _showAssignIdentityDialog(trackId),
                            child: Container(
                              decoration: BoxDecoration(
                                color: Colors.orange.withOpacity(0.2),
                                border: Border.all(color: Colors.orange, width: 2),
                                borderRadius: BorderRadius.circular(8),
                              ),
                              child: const Center(
                                child: Text(
                                  '수동 배정',
                                  style: TextStyle(
                                    color: Colors.white,
                                    fontSize: 11,
                                    fontWeight: FontWeight.bold,
                                    backgroundColor: Colors.black54,
                                  ),
                                ),
                              ),
                            ),
                          ),
                        );
                      }),

                    // CCTV 화면 상단 우측 수동 배정 ON/OFF 토글 스위치 버튼
                    Positioned(
                      top: 12,
                      right: 12,
                      child: GestureDetector(
                        onTap: () {
                          setState(() {
                            _showManualOverlay = !_showManualOverlay;
                          });
                        },
                        child: Container(
                          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                          decoration: BoxDecoration(
                            color: _showManualOverlay
                                ? Colors.orange.withOpacity(0.85)
                                : Colors.black87.withOpacity(0.7),
                            borderRadius: BorderRadius.circular(20),
                            border: Border.all(
                              color: _showManualOverlay ? Colors.orangeAccent : Colors.white30,
                            ),
                            boxShadow: const [
                              BoxShadow(color: Colors.black26, blurRadius: 4),
                            ],
                          ),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Icon(
                                _showManualOverlay ? Icons.touch_app : Icons.touch_app_outlined,
                                color: Colors.white,
                                size: 15,
                              ),
                              const SizedBox(width: 5),
                              Text(
                                _showManualOverlay ? '수동 배정 ON' : '수동 배정 OFF',
                                style: const TextStyle(
                                  color: Colors.white,
                                  fontSize: 12,
                                  fontWeight: FontWeight.bold,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                  ],
                );
              },
            ),
          ),
        ),
        Container(
          width: double.infinity,
          padding: const EdgeInsets.all(16),
          color: Colors.white,
          child: Row(
            mainAxisAlignment: MainAxisAlignment.spaceAround,
            children: [
              _StatusCard(
                label: '모니터링',
                value: _isOnline ? '정상' : '연결 해제',
                color: _isOnline ? Colors.green : Colors.grey,
              ),
              _StatusCard(
                label: '감지 인원',
                value: '$_detectedPeople명',
                color: Colors.blue,
              ),
              _StatusCard(
                label: '낙상 횟수',
                value: '$_fallCount회',
                color: Colors.red,
              ),
            ],
          ),
        ),
      ],
    );
  }
}

class _StatusCard extends StatelessWidget {
  final String label;
  final String value;
  final Color color;

  const _StatusCard({
    required this.label,
    required this.value,
    required this.color,
  });

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Text(
          value,
          style: TextStyle(
            color: color,
            fontSize: 20,
            fontWeight: FontWeight.bold,
          ),
        ),
        Text(
          label,
          style: const TextStyle(color: Colors.grey, fontSize: 12),
        ),
      ],
    );
  }
}

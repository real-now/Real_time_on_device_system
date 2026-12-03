import 'dart:async';
import 'dart:convert';
import 'package:http/http.dart' as http;
import 'package:flutter/material.dart';
import 'package:cryptography/cryptography.dart';
import '../../services/auth_service.dart';
import '../../services/api_service.dart';
import '../../models/user_model.dart';
import '../../models/fall_event_model.dart';
import '../../widgets/mjpeg_view.dart';
import 'fall_history_screen.dart';
import 'register_face_screen.dart';
import 'guardian_settings_screen.dart';

class GuardianHome extends StatefulWidget {
  const GuardianHome({super.key});

  @override
  State<GuardianHome> createState() => _GuardianHomeState();
}

class _GuardianHomeState extends State<GuardianHome> {
  int _currentIndex = 0;
  UserModel? _user;

  @override
  void initState() {
    super.initState();
    _loadUser();
  }

  Future<void> _loadUser() async {
    final uid = AuthService.currentUser?.uid;
    if (uid == null) return;
    final user = await AuthService.getUserInfo(uid);
    if (mounted) setState(() => _user = user);
  }

  void _showAssignedResidentsDialog() async {
    final residents = await ApiService.getResidents();
    final assigned = residents
        .where((r) => _user?.assignedResidents.contains(r.id) ?? false)
        .toList();

    if (!mounted) return;

    showDialog(
      context: context,
      builder: (context) => AlertDialog(
        backgroundColor: Colors.white,
        title: Row(
          children: [
            const Icon(Icons.volunteer_activism, color: Colors.red),
            const SizedBox(width: 8),
            Text('${_user?.name ?? "보호자"}님의 담당 입소자',
                style: const TextStyle(color: Colors.black87, fontSize: 16)),
          ],
        ),
        content: assigned.isEmpty
            ? const Padding(
                padding: EdgeInsets.symmetric(vertical: 16),
                child: Text('담당 지정된 입소자가 없습니다.\n관리자에게 문의해주세요.',
                    style: TextStyle(color: Colors.grey)),
              )
            : SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: assigned
                      .map((r) => ListTile(
                            leading: const Icon(Icons.person, color: Colors.blue),
                            title: Text(r.name,
                                style: const TextStyle(
                                    fontWeight: FontWeight.bold)),
                            trailing: Icon(
                              r.faceRegistered
                                  ? Icons.face
                                  : Icons.face_retouching_off,
                              color: r.faceRegistered
                                  ? Colors.green
                                  : Colors.grey,
                            ),
                            subtitle: Text(
                              r.faceRegistered ? '얼굴 등록 완료' : '얼굴 미등록',
                              style: TextStyle(
                                  color: r.faceRegistered
                                      ? Colors.green
                                      : Colors.grey,
                                  fontSize: 12),
                            ),
                          ))
                      .toList(),
                ),
              ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: const Text('확인', style: TextStyle(color: Colors.red)),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final pages = [
      _CctvScreen(isGuardian: true, guardianId: _user?.uid),
      FallHistoryScreen(guardianId: _user?.uid),
      RegisterFaceScreen(assignedResidents: _user?.assignedResidents ?? []),
      const GuardianSettingsScreen(),
    ];

    return Scaffold(
      backgroundColor: const Color(0xFFF8F9FA),
      appBar: AppBar(
        backgroundColor: Colors.white,
        elevation: 1,
        shadowColor: Colors.black12,
        title: const Text(
          'Blurking',
          style: TextStyle(color: Colors.black87, fontWeight: FontWeight.bold),
        ),
        actions: [
          IconButton(
            icon: const Icon(Icons.assignment_ind, color: Colors.red),
            tooltip: '내 담당 입소자 보기',
            onPressed: _showAssignedResidentsDialog,
          ),
          IconButton(
            icon: const Icon(Icons.logout, color: Colors.black87),
            onPressed: () async {
              await AuthService.logout();
              if (mounted) {
                Navigator.pushReplacementNamed(context, '/');
              }
            },
          ),
        ],
      ),
      body: pages[_currentIndex],
      bottomNavigationBar: StreamBuilder<List<FallEventModel>>(
        stream: ApiService.getHistoryStream(guardianId: _user?.uid),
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
            elevation: 8,
            type: BottomNavigationBarType.fixed,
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
  final bool isGuardian;
  final String? guardianId;

  const _CctvScreen({super.key, this.isGuardian = false, this.guardianId});

  @override
  State<_CctvScreen> createState() => _CctvScreenState();
}

class _CctvScreenState extends State<_CctvScreen> {
  bool _isOnline = true;
  bool _isResidentInFrame = false;
  bool _hasRecentFall = false;
  Timer? _timer;
  List<SecretKey> _faceKeys = [];

  @override
  void initState() {
    super.initState();
    ApiService.baseUrlNotifier.addListener(_onServerUrlChanged); // (신규) 서버 주소가 바뀌면 다시 그려 재연결
    _loadStreamKey();
    _fetchStatusData();
    _timer = Timer.periodic(const Duration(seconds: 3), (_) {
      _fetchStatusData();
    });
  }

  @override
  void didUpdateWidget(covariant _CctvScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.guardianId != widget.guardianId) {
      _loadStreamKey();
    }
  }

  Future<void> _loadStreamKey() async {
    final List<SecretKey> keys = [];
    final uid = widget.guardianId ?? AuthService.currentUser?.uid;

    if (uid != null) {
      final user = await AuthService.getUserInfo(uid);
      if (user != null && user.assignedResidents.isNotEmpty) {
        final residents = await ApiService.getResidents();

        final List<String> myAssignedNames = [];
        for (var r in residents) {
          if (user.assignedResidents.contains(r.id) ||
              user.assignedResidents.contains(r.name)) {
            myAssignedNames.add(r.name);
          }
        }
        for (var item in user.assignedResidents) {
          if (!myAssignedNames.contains(item)) {
            myAssignedNames.add(item);
          }
        }

        // (보안) 담당 입소자 문서 ID (예전에 이름으로 저장된 값은 ID로 바꿔서)
        final List<String> myIds = [];
        for (var r in residents) {
          if (user.assignedResidents.contains(r.id) ||
              user.assignedResidents.contains(r.name)) {
            myIds.add(r.id);
          }
        }
        // 담당 입소자 키만 읽음 (resident_keys/{입소자 ID})
        var myKeys = await ApiService.fetchMyResidentKeys(myIds);
        if (myKeys.isEmpty) {
          // 서버가 아직 사람별 키 문서를 만들기 전이면 예전 방식 (보안 규칙 적용 후에는 막힘)
          myKeys = await ApiService.fetchResidentKeys();
        }
        for (var name in myAssignedNames) {
          if (myKeys.containsKey(name)) {
            keys.add(myKeys[name]!);
          }
        }
      }
    }
    ApiService.myFaceKeys = keys; // (신규) 낙상 영상 다시보기에서도 같은 키 사용

    if (mounted) {
      setState(() {
        _faceKeys = keys;
      });
    }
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
    super.dispose();
  }

  Future<void> _fetchStatusData() async {
    final history = await ApiService.getHistory(guardianId: widget.guardianId);
    
    // 내 담당 어르신 성함 읽기
    String myResidentName = '';
    if (widget.guardianId != null) {
      final user = await AuthService.getUserInfo(widget.guardianId!);
      if (user != null && user.assignedResidents.isNotEmpty) {
        final residents = await ApiService.getResidents();
        final myRes = residents.where((r) => user.assignedResidents.contains(r.id)).toList();
        if (myRes.isNotEmpty) {
          myResidentName = myRes.first.name;
        }
      }
    }

    // 미확인 낙상 사고 존재 여부 확인
    final unconfirmed = history.where((e) => !e.isConfirmedByUser(widget.guardianId)).toList();
    final hasFall = unconfirmed.isNotEmpty;

    bool isDetected = false;

    try {
      final response = await http
          .get(
            Uri.parse('${ApiService.baseUrl}/health'),
            headers: const {'ngrok-skip-browser-warning': 'true'},
          )
          .timeout(const Duration(seconds: 3));

      if (response.statusCode == 200) {
        final data = jsonDecode(response.body);
        final registeredPeople = List<String>.from(data['registered_people'] ?? []);
        
        // 내 담당 어르신 성함이 카메라 감지 목록에 포함되어 있는지 실시간 판별
        if (myResidentName.isNotEmpty && registeredPeople.contains(myResidentName)) {
          isDetected = true;
        }

        if (mounted) {
          setState(() {
            _isOnline = true;
            _isResidentInFrame = isDetected;
            _hasRecentFall = hasFall;
          });
        }
        return;
      }
    } catch (_) {}

    if (mounted) {
      setState(() {
        _isOnline = false;
        _isResidentInFrame = false;
        _hasRecentFall = hasFall;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final streamPath = widget.isGuardian ? '/stream_guardian' : '/stream';
    final streamUrl = '${ApiService.baseUrl}$streamPath';
    return Column(
      children: [
        Expanded(
          flex: 3,
          child: Container(
            width: double.infinity,
            color: Colors.black,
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
                label: '담당 입소자',
                value: _isResidentInFrame ? '감지됨' : '미감지',
                color: _isResidentInFrame ? Colors.green : Colors.orange,
              ),
              _StatusCard(
                label: '낙상상태',
                value: _hasRecentFall ? '🚨 미확인 낙상' : '정상',
                color: _hasRecentFall ? Colors.red : Colors.green,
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
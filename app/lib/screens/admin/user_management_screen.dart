import 'package:flutter/material.dart';
import '../../services/auth_service.dart';
import '../../services/api_service.dart';
import '../../models/user_model.dart';
import '../../models/resident_model.dart';

class UserManagementScreen extends StatefulWidget {
  const UserManagementScreen({super.key});

  @override
  State<UserManagementScreen> createState() => _UserManagementScreenState();
}

class _UserManagementScreenState extends State<UserManagementScreen> {
  List<UserModel> _guardians = [];
  List<ResidentModel> _residents = [];
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _loadData();
  }

  Future<void> _loadData() async {
    final guardians = await AuthService.getGuardians();
    final residents = await ApiService.getResidents();
    if (mounted) {
      setState(() {
        _guardians = guardians;
        _residents = residents;
        _loading = false;
      });
    }
  }

  void _showAddGuardianDialog() {
    final emailController = TextEditingController();
    final passwordController = TextEditingController();
    final nameController = TextEditingController();
    List<String> selectedResidents = [];

    showDialog(
      context: context,
      builder: (context) => StatefulBuilder(
        builder: (context, setDialogState) => AlertDialog(
          backgroundColor: Colors.white,
          title: const Text('보호자 추가',
              style: TextStyle(color: Colors.black87)),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                TextField(
                  controller: nameController,
                  style: const TextStyle(color: Colors.black87),
                  decoration: const InputDecoration(
                    labelText: '이름',
                    labelStyle: TextStyle(color: Colors.grey),
                  ),
                ),
                TextField(
                  controller: emailController,
                  style: const TextStyle(color: Colors.black87),
                  decoration: const InputDecoration(
                    labelText: '이메일',
                    labelStyle: TextStyle(color: Colors.grey),
                  ),
                ),
                TextField(
                  controller: passwordController,
                  style: const TextStyle(color: Colors.black87),
                  obscureText: true,
                  decoration: const InputDecoration(
                    labelText: '비밀번호',
                    labelStyle: TextStyle(color: Colors.grey),
                  ),
                ),
                const SizedBox(height: 16),
                const Text('담당 입소자 선택',
                    style: TextStyle(color: Colors.grey)),
                ..._residents.map((r) => CheckboxListTile(
                      title: Text(r.name,
                          style: const TextStyle(color: Colors.black87)),
                      value: selectedResidents.contains(r.id),
                      onChanged: (checked) {
                        setDialogState(() {
                          if (checked == true) {
                            selectedResidents.add(r.id);
                          } else {
                            selectedResidents.remove(r.id);
                          }
                        });
                      },
                      checkColor: Colors.white,
                      activeColor: Colors.red,
                    )),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context),
              child: const Text('취소',
                  style: TextStyle(color: Colors.grey)),
            ),
            ElevatedButton(
              onPressed: () async {
                final success = await AuthService.createGuardian(
                  email: emailController.text.trim(),
                  password: passwordController.text.trim(),
                  name: nameController.text.trim(),
                  assignedResidents: selectedResidents,
                );
                if (mounted) {
                  Navigator.pop(context);
                  if (success) {
                    _loadData();
                    ScaffoldMessenger.of(context).showSnackBar(
                      const SnackBar(
                        content: Text('보호자 추가 완료'),
                        backgroundColor: Colors.green,
                      ),
                    );
                  } else {
                    ScaffoldMessenger.of(context).showSnackBar(
                      const SnackBar(
                        content: Text('보호자 추가 실패'),
                        backgroundColor: Colors.red,
                      ),
                    );
                  }
                }
              },
              style: ElevatedButton.styleFrom(
                  backgroundColor: Colors.red),
              child: const Text('추가',
                  style: TextStyle(color: Colors.white)),
            ),
          ],
        ),
      ),
    );
  }

  void _showEditAssignedResidentsDialog(UserModel guardian) {
    List<String> selectedResidents = List<String>.from(guardian.assignedResidents);

    showDialog(
      context: context,
      builder: (context) => StatefulBuilder(
        builder: (context, setDialogState) => AlertDialog(
          backgroundColor: Colors.white,
          title: Text('${guardian.name} 보호자 담당 입소자 관리',
              style: const TextStyle(color: Colors.black87, fontSize: 16)),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Text('담당할 입소자를 체크해주세요',
                    style: TextStyle(color: Colors.grey, fontSize: 13)),
                const SizedBox(height: 8),
                ..._residents.map((r) => CheckboxListTile(
                      title: Text(r.name,
                          style: const TextStyle(color: Colors.black87)),
                      subtitle: Text(
                        r.faceRegistered ? '얼굴 등록 완료' : '얼굴 미등록',
                        style: TextStyle(
                            color: r.faceRegistered ? Colors.green : Colors.grey,
                            fontSize: 11),
                      ),
                      value: selectedResidents.contains(r.id),
                      onChanged: (checked) {
                        setDialogState(() {
                          if (checked == true) {
                            selectedResidents.add(r.id);
                          } else {
                            selectedResidents.remove(r.id);
                          }
                        });
                      },
                      checkColor: Colors.white,
                      activeColor: Colors.red,
                    )),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context),
              child: const Text('취소', style: TextStyle(color: Colors.grey)),
            ),
            ElevatedButton(
              onPressed: () async {
                final success = await AuthService.updateGuardianAssignedResidents(
                  guardian.uid,
                  selectedResidents,
                );
                if (mounted) {
                  Navigator.pop(context);
                  if (success) {
                    _loadData();
                    ScaffoldMessenger.of(context).showSnackBar(
                      const SnackBar(
                        content: Text('담당 입소자 변경 완료'),
                        backgroundColor: Colors.green,
                      ),
                    );
                  }
                }
              },
              style: ElevatedButton.styleFrom(backgroundColor: Colors.red),
              child: const Text('저장', style: TextStyle(color: Colors.white)),
            ),
          ],
        ),
      ),
    );
  }

  void _showAddResidentDialog() {
    final nameController = TextEditingController();

    showDialog(
      context: context,
      builder: (context) => AlertDialog(
        backgroundColor: Colors.white,
        title: const Text('입소자 추가',
            style: TextStyle(color: Colors.black87)),
        content: TextField(
          controller: nameController,
          style: const TextStyle(color: Colors.black87),
          decoration: const InputDecoration(
            labelText: '입소자 이름',
            labelStyle: TextStyle(color: Colors.grey),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child:
                const Text('취소', style: TextStyle(color: Colors.grey)),
          ),
          ElevatedButton(
            onPressed: () async {
              final success = await ApiService.addResident(
                nameController.text.trim(),
                '',
              );
              if (mounted) {
                Navigator.pop(context);
                if (success) {
                  _loadData();
                  ScaffoldMessenger.of(context).showSnackBar(
                    const SnackBar(
                      content: Text('입소자 추가 완료'),
                      backgroundColor: Colors.green,
                    ),
                  );
                }
              }
            },
            style:
                ElevatedButton.styleFrom(backgroundColor: Colors.red),
            child: const Text('추가',
                style: TextStyle(color: Colors.white)),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFFF8F9FA),
      body: StreamBuilder<List<ResidentModel>>(
        stream: ApiService.getResidentsStream(),
        builder: (context, residentSnap) {
          return StreamBuilder<List<UserModel>>(
            stream: ApiService.getGuardiansStream(),
            builder: (context, guardianSnap) {
              if (residentSnap.connectionState == ConnectionState.waiting &&
                  guardianSnap.connectionState == ConnectionState.waiting) {
                return const Center(
                    child: CircularProgressIndicator(color: Colors.red));
              }

              final residents = residentSnap.data ?? [];
              final guardians = guardianSnap.data ?? [];
              _residents = residents;
              _guardians = guardians;

              return SingleChildScrollView(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    // 입소자 섹션
                    Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        const Text(
                          '입소자 목록',
                          style: TextStyle(
                            color: Colors.black87,
                            fontSize: 18,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                        IconButton(
                          icon: const Icon(Icons.add, color: Colors.red),
                          onPressed: _showAddResidentDialog,
                        ),
                      ],
                    ),
                    ...residents.map((r) {
                      final assignedGuardians = guardians
                          .where((g) => g.assignedResidents.contains(r.id))
                          .map((g) => g.name)
                          .toList();
                      final guardianText = assignedGuardians.isNotEmpty
                          ? '담당 보호자: ${assignedGuardians.join(', ')}'
                          : '담당 보호자: 미지정';

                      return Container(
                        margin: const EdgeInsets.only(bottom: 8),
                        padding: const EdgeInsets.all(12),
                        decoration: BoxDecoration(
                          color: Colors.white,
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(color: Colors.grey[200]!),
                        ),
                        child: Row(
                          children: [
                            const Icon(Icons.person, color: Colors.blue),
                            const SizedBox(width: 12),
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    r.name,
                                    style: const TextStyle(
                                        color: Colors.black87,
                                        fontWeight: FontWeight.bold),
                                  ),
                                  Text(
                                    guardianText,
                                    style: const TextStyle(
                                        color: Colors.grey, fontSize: 12),
                                  ),
                                ],
                              ),
                            ),
                            Row(
                              children: [
                                Icon(
                                  r.faceRegistered
                                      ? Icons.face
                                      : Icons.face_retouching_off,
                                  color: r.faceRegistered
                                      ? Colors.green
                                      : Colors.grey,
                                ),
                                const SizedBox(width: 4),
                                Text(
                                  r.faceRegistered ? '등록됨' : '미등록',
                                  style: TextStyle(
                                      color: r.faceRegistered
                                          ? Colors.green
                                          : Colors.grey,
                                      fontSize: 11),
                                ),
                              ],
                            ),
                            IconButton(
                              icon: const Icon(Icons.delete,
                                  color: Colors.red, size: 20),
                              onPressed: () async {
                                await ApiService.deleteResident(r.id);
                              },
                            ),
                          ],
                        ),
                      );
                    }),

                    const SizedBox(height: 24),

                    // 보호자 섹션
                    Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        const Text(
                          '보호자 목록',
                          style: TextStyle(
                            color: Colors.black87,
                            fontSize: 18,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                        IconButton(
                          icon: const Icon(Icons.add, color: Colors.red),
                          onPressed: _showAddGuardianDialog,
                        ),
                      ],
                    ),
                    ...guardians.map((g) {
                      final assignedNames = residents
                          .where((r) => g.assignedResidents.contains(r.id))
                          .map((r) => r.name)
                          .toList();
                      final assignedText = assignedNames.isNotEmpty
                          ? '담당 입소자: ${assignedNames.join(', ')}'
                          : '담당 입소자: 미지정';

                      return Container(
                        margin: const EdgeInsets.only(bottom: 8),
                        padding: const EdgeInsets.all(12),
                        decoration: BoxDecoration(
                          color: Colors.white,
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(color: Colors.grey[200]!),
                        ),
                        child: Row(
                          children: [
                            const Icon(Icons.person, color: Colors.orange),
                            const SizedBox(width: 12),
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    g.name,
                                    style: const TextStyle(
                                        color: Colors.black87,
                                        fontWeight: FontWeight.bold),
                                  ),
                                  Text(
                                    g.email,
                                    style: const TextStyle(
                                        color: Colors.grey, fontSize: 12),
                                  ),
                                  Text(
                                    assignedText,
                                    style: const TextStyle(
                                        color: Colors.red,
                                        fontSize: 12,
                                        fontWeight: FontWeight.w500),
                                  ),
                                ],
                              ),
                            ),
                            IconButton(
                              icon: const Icon(Icons.edit_note,
                                  color: Colors.blue, size: 22),
                              tooltip: '담당 입소자 수정',
                              onPressed: () =>
                                  _showEditAssignedResidentsDialog(g),
                            ),
                            IconButton(
                              icon: const Icon(Icons.delete,
                                  color: Colors.red, size: 20),
                              onPressed: () async {
                                await AuthService.deleteGuardian(g.uid);
                              },
                            ),
                          ],
                        ),
                      );
                    }),
                  ],
                ),
              );
            },
          );
        },
      ),
    );
  }
}

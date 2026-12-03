import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';
import 'dart:io';
import '../../services/api_service.dart';
import '../../models/resident_model.dart';

class RegisterFaceScreen extends StatefulWidget {
  final List<String> assignedResidents;
  final bool isAdmin;

  const RegisterFaceScreen({
    super.key,
    required this.assignedResidents,
    this.isAdmin = false,
  });

  @override
  State<RegisterFaceScreen> createState() => _RegisterFaceScreenState();
}

class _RegisterFaceScreenState extends State<RegisterFaceScreen> {
  File? _image;
  bool _loading = false;
  List<ResidentModel> _residents = [];
  ResidentModel? _selectedResident;

  @override
  void initState() {
    super.initState();
    _loadResidents();
  }

  Future<void> _loadResidents() async {
    final residents = await ApiService.getResidents();
    if (mounted) {
      setState(() {
        if (widget.isAdmin) {
          // 관리자는 전체 입소자 표시
          _residents = residents;
        } else {
          // 보호자는 엄격하게 본인의 담당 입소자만 필터링하여 표시
          _residents = residents
              .where((r) => widget.assignedResidents.contains(r.id))
              .toList();
        }
      });
    }
  }

  void _showImageSourceActionSheet() {
    showModalBottomSheet(
      context: context,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (context) => SafeArea(
        child: Wrap(
          children: [
            ListTile(
              leading: const Icon(Icons.camera_alt, color: Colors.black87),
              title: const Text('카메라로 직접 촬영', style: TextStyle(color: Colors.black87)),
              onTap: () {
                Navigator.pop(context);
                _pickImage(ImageSource.camera);
              },
            ),
            ListTile(
              leading: const Icon(Icons.photo_library, color: Colors.black87),
              title: const Text('갤러리에서 사진 선택', style: TextStyle(color: Colors.black87)),
              onTap: () {
                Navigator.pop(context);
                _pickImage(ImageSource.gallery);
              },
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _pickImage(ImageSource source) async {
    try {
      final picker = ImagePicker();
      final picked = await picker.pickImage(
        source: source,
        imageQuality: 80,
      );
      if (picked != null) {
        setState(() => _image = File(picked.path));
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('사진 가져오기 실패: $e')),
        );
      }
    }
  }

  Future<void> _register() async {
    if (_selectedResident == null) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('입소자를 선택해주세요')),
      );
      return;
    }
    if (_image == null) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('사진을 촬영해주세요')),
      );
      return;
    }

    setState(() => _loading = true);

    final bytes = await _image!.readAsBytes();
    final success = await ApiService.registerFace(
      _selectedResident!.name,
      bytes,
      residentId: _selectedResident!.id,
    );

    if (!mounted) return;
    setState(() => _loading = false);

    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(success ? '등록 완료' : '등록 실패. 서버 연결을 확인해주세요'),
        backgroundColor: success ? Colors.green : Colors.red,
      ),
    );

    if (success) {
      setState(() {
        _image = null;
        _selectedResident = null;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: const Color(0xFFF8F9FA),
      body: SingleChildScrollView(
        padding: const EdgeInsets.all(24),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              '입소자 선택',
              style: TextStyle(color: Colors.black87, fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 8),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 12),
              decoration: BoxDecoration(
                color: Colors.white,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: Colors.grey[300]!),
              ),
              child: DropdownButton<ResidentModel>(
                value: _selectedResident,
                hint: const Text('입소자 선택',
                    style: TextStyle(color: Colors.grey)),
                isExpanded: true,
                dropdownColor: Colors.white,
                underline: const SizedBox(),
                items: _residents.map((r) {
                  return DropdownMenuItem(
                    value: r,
                    child: Text(r.name,
                        style: const TextStyle(color: Colors.black87)),
                  );
                }).toList(),
                onChanged: (value) =>
                    setState(() => _selectedResident = value),
              ),
            ),
            const SizedBox(height: 24),

            // 사진 선택 영역 (카메라/갤러리)
            const Text(
              '얼굴 사진 등록',
              style: TextStyle(color: Colors.black87, fontSize: 16, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 8),
            GestureDetector(
              onTap: _showImageSourceActionSheet,
              child: Container(
                width: double.infinity,
                height: 200,
                decoration: BoxDecoration(
                  color: Colors.white,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: Colors.grey[300]!),
                ),
                child: _image != null
                    ? ClipRRect(
                        borderRadius: BorderRadius.circular(12),
                        child: Image.file(_image!, fit: BoxFit.cover),
                      )
                    : const Column(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Icon(Icons.add_a_photo, color: Colors.grey, size: 48),
                          SizedBox(height: 8),
                          Text(
                            '탭하여 카메라 촬영 또는 갤러리 선택',
                            style: TextStyle(color: Colors.grey),
                          ),
                        ],
                      ),
              ),
            ),
            const SizedBox(height: 32),

            // 등록 버튼
            SizedBox(
              width: double.infinity,
              height: 52,
              child: ElevatedButton(
                onPressed: _loading ? null : _register,
                style: ElevatedButton.styleFrom(
                  backgroundColor: Colors.red,
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(12),
                  ),
                ),
                child: _loading
                    ? const CircularProgressIndicator(color: Colors.white)
                    : const Text(
                        '얼굴 등록',
                        style: TextStyle(
                          color: Colors.white,
                          fontSize: 16,
                          fontWeight: FontWeight.bold,
                        ),
                      ),
              ),
            ),
            const SizedBox(height: 28),

            // 안심 보안 안내 카드 (버튼 밑으로 이동)
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: Colors.blue.withOpacity(0.08),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: Colors.blue.withOpacity(0.3)),
              ),
              child: const Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Icon(Icons.shield, color: Colors.blue, size: 20),
                      SizedBox(width: 8),
                      Text(
                        '개인정보 안심 보호 안내',
                        style: TextStyle(
                          color: Colors.blue,
                          fontWeight: FontWeight.bold,
                          fontSize: 14,
                        ),
                      ),
                    ],
                  ),
                  SizedBox(height: 8),
                  Text(
                    '• 촬영되거나 선택된 원본 사진은 어디에도 저장되지 않고 특징점 추출 후 즉시 완전히 파기됩니다.\n'
                    '• 수치화된 특징점(임베딩)만 AES-GCM 256비트 군사 표준으로 암호화 보관되므로 안심하고 이용하실 수 있습니다.',
                    style: TextStyle(color: Colors.black87, fontSize: 12, height: 1.5),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
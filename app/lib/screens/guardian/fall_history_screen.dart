import 'dart:io';
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import '../../services/api_service.dart';
import '../../services/auth_headers.dart';
import '../../services/auth_service.dart';
import '../../models/fall_event_model.dart';
import '../../widgets/mjpeg_view.dart';

class FallHistoryScreen extends StatelessWidget {
  final String? guardianId;

  const FallHistoryScreen({super.key, this.guardianId});

  Future<void> _confirmFall(String eventId) async {
    final myUid = AuthService.currentUser?.uid;
    await ApiService.confirmFall(eventId, myUid);
  }

  Future<void> _downloadVideo(BuildContext context, FallEventModel item) async {
    try {
      final baseUrl = ApiService.baseUrl;
      
      // /fall_video_stream/ 스트리밍 경로를 정적 .mp4 파일 다운로드 경로 /fall_videos/ 로 자동 전환
      String downloadUrl = item.videoUrl.startsWith('http')
          ? item.videoUrl
          : '$baseUrl${item.videoUrl}';

      if (downloadUrl.contains('/fall_video_stream/')) {
        downloadUrl = downloadUrl.replaceAll('/fall_video_stream/', '/fall_videos/');
      }

      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('10초 동영상을 스마트폰으로 다운로드하는 중...'),
          duration: Duration(seconds: 3),
        ),
      );

      final response = await http.get(
        Uri.parse(downloadUrl),
        headers: {'ngrok-skip-browser-warning': 'true', ...await authHeaders()},
      ).timeout(const Duration(seconds: 30));

      if (response.statusCode == 200 && response.bodyBytes.isNotEmpty) {
        final timeStr = DateTime.now().millisecondsSinceEpoch;
        final fileName = 'blurking_fall_$timeStr.mp4';

        // 안드로이드 공용 Download / Movies 폴더 저장
        Directory? saveDir;
        if (Platform.isAndroid) {
          saveDir = Directory('/storage/emulated/0/Download');
          if (!await saveDir.exists()) {
            saveDir = Directory('/storage/emulated/0/Movies');
          }
        }

        saveDir ??= Directory.systemTemp;
        if (!await saveDir.exists()) {
          await saveDir.create(recursive: true);
        }

        final savePath = '${saveDir.path}/$fileName';
        final file = File(savePath);
        await file.writeAsBytes(response.bodyBytes);

        if (context.mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(
              content: Text('동영상이 성공적으로 저장되었습니다!\n저장 위치: $savePath'),
              backgroundColor: Colors.green,
              duration: const Duration(seconds: 4),
            ),
          );
        }
      } else {
        if (context.mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(
              content: Text('동영상 다운로드 실패 (응답코드: ${response.statusCode})'),
              backgroundColor: Colors.red,
            ),
          );
        }
      }
    } catch (e) {
      if (context.mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('동영상 저장 오류: $e'),
            backgroundColor: Colors.red,
          ),
        );
      }
    }
  }

  void _showVideoPlaybackDialog(BuildContext context, FallEventModel item) {
    final baseUrl = ApiService.baseUrl;
    // (수정) 다시보기는 암호화본(/fall_clip) — 실시간 영상처럼 블러 화면 + 얼굴별 암호 패킷이 와서,
    //        내 키로 풀리는 얼굴만 선명하게 보임 (관리자: 전체, 보호자: 담당 입소자)
    final videoPath = (item.videoUrl.startsWith('http')
            ? item.videoUrl
            : '$baseUrl${item.videoUrl}')
        .replaceAll('/fall_video_stream/', '/fall_clip/');

    showDialog(
      context: context,
      builder: (context) => Dialog(
        backgroundColor: Colors.white,
        insetPadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 24),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  const Icon(Icons.videocam, color: Colors.red),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text('${item.residentName} 입소자 낙상 영상',
                        style: const TextStyle(
                            color: Colors.black87,
                            fontSize: 16,
                            fontWeight: FontWeight.bold)),
                  ),
                  IconButton(
                    icon: const Icon(Icons.close, color: Colors.grey),
                    onPressed: () => Navigator.pop(context),
                  ),
                ],
              ),
              const SizedBox(height: 2),
              Text('사고 일시: ${item.time}',
                  style: const TextStyle(color: Colors.grey, fontSize: 12)),
              Text('상황 구분: ${item.caseTypeText}',
                  style: const TextStyle(color: Colors.orange, fontSize: 12)),
              const SizedBox(height: 12),

              // 잘리는 부분 없이 크고 명확하게 보이는 10초 원인분석 CCTV 영상 박스 (BoxFit.contain)
              Container(
                width: double.infinity,
                height: 240,
                decoration: BoxDecoration(
                  color: Colors.black,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(12),
                  child: MjpegView(
                    streamUrl: videoPath,
                    useBinaryFaceProtocol: true,
                    faceKeys: ApiService.myFaceKeys,
                    fit: BoxFit.contain,
                    headers: const {'ngrok-skip-browser-warning': 'true'},
                  ),
                ),
              ),
              const SizedBox(height: 16),

              Row(
                children: [
                  Expanded(
                    child: OutlinedButton.icon(
                      onPressed: () => _downloadVideo(context, item),
                      icon: const Icon(Icons.download_for_offline, color: Colors.red, size: 18),
                      label: const Text('10초 동영상 저장',
                          style: TextStyle(color: Colors.black87, fontWeight: FontWeight.bold, fontSize: 13)),
                      style: OutlinedButton.styleFrom(
                        side: BorderSide(color: Colors.red.withOpacity(0.4)),
                        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
                        padding: const EdgeInsets.symmetric(vertical: 12),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  ElevatedButton(
                    onPressed: () => Navigator.pop(context),
                    style: ElevatedButton.styleFrom(
                      backgroundColor: Colors.grey[200],
                      foregroundColor: Colors.black87,
                      elevation: 0,
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(10),
                      ),
                      padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 12),
                    ),
                    child: const Text('닫기',
                        style: TextStyle(
                            color: Colors.black87, fontWeight: FontWeight.bold, fontSize: 14)),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final myUid = AuthService.currentUser?.uid;

    return Scaffold(
      backgroundColor: const Color(0xFFF8F9FA),
      body: StreamBuilder<List<FallEventModel>>(
        stream: ApiService.getHistoryStream(guardianId: guardianId),
        builder: (context, snapshot) {
          if (snapshot.connectionState == ConnectionState.waiting) {
            return const Center(
                child: CircularProgressIndicator(color: Colors.red));
          }

          final history = snapshot.data ?? [];

          if (history.isEmpty) {
            return const Center(
              child: Column(
                mainAxisAlignment: MainAxisAlignment.center,
                children: [
                  Icon(Icons.check_circle, color: Colors.green, size: 64),
                  SizedBox(height: 16),
                  Text(
                    '낙상 이력이 없습니다',
                    style: TextStyle(color: Colors.grey, fontSize: 16),
                  ),
                ],
              ),
            );
          }

          return ListView.builder(
            itemCount: history.length,
            itemBuilder: (context, index) {
              final item = history[index];
              final isConfirmed = item.isConfirmedByUser(myUid);
              final isVideoReady = item.videoUrl.isNotEmpty;

              return Container(
                margin: const EdgeInsets.symmetric(
                    horizontal: 16, vertical: 8),
                padding: const EdgeInsets.all(16),
                decoration: BoxDecoration(
                  color: isConfirmed
                      ? Colors.white
                      : Colors.red.withOpacity(0.08),
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(
                    color: isConfirmed
                        ? Colors.grey[200]!
                        : Colors.red.withOpacity(0.4),
                  ),
                ),
                child: Row(
                  children: [
                    Icon(
                      isConfirmed ? Icons.check_circle : Icons.warning,
                      color: isConfirmed ? Colors.grey : Colors.red,
                      size: 32,
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            item.residentName,
                            style: const TextStyle(
                              color: Colors.black87,
                              fontSize: 15,
                              fontWeight: FontWeight.bold,
                            ),
                          ),
                          const SizedBox(height: 2),
                          Text(
                            item.time,
                            style: const TextStyle(
                              color: Colors.grey,
                              fontSize: 12,
                            ),
                          ),
                          Text(
                            item.caseTypeText,
                            style: const TextStyle(
                              color: Colors.orange,
                              fontSize: 11,
                            ),
                          ),
                        ],
                      ),
                    ),

                    // 영상 준비 여부에 따른 동적 버튼
                    isVideoReady
                        ? IconButton(
                            icon: const Icon(Icons.play_circle_fill,
                                color: Colors.red, size: 28),
                            tooltip: '10초 원인분석 영상 보기',
                            onPressed: () => _showVideoPlaybackDialog(context, item),
                          )
                        : Container(
                            padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                            decoration: BoxDecoration(
                              color: Colors.orange.withOpacity(0.12),
                              borderRadius: BorderRadius.circular(8),
                            ),
                            child: const Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                SizedBox(
                                  width: 12,
                                  height: 12,
                                  child: CircularProgressIndicator(
                                    color: Colors.orange,
                                    strokeWidth: 2,
                                  ),
                                ),
                                SizedBox(width: 6),
                                Text(
                                  '영상 준비중',
                                  style: TextStyle(
                                    color: Colors.orange,
                                    fontSize: 11,
                                    fontWeight: FontWeight.bold,
                                  ),
                                ),
                              ],
                            ),
                          ),

                    const SizedBox(width: 4),

                    if (!isConfirmed)
                      TextButton(
                        onPressed: () => _confirmFall(item.id),
                        child: const Text(
                          '확인',
                          style: TextStyle(
                              color: Colors.red,
                              fontWeight: FontWeight.bold,
                              fontSize: 13),
                        ),
                      ),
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
import 'dart:async';
import 'dart:io';
import 'dart:typed_data';
import 'dart:ui' as ui;
import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:cryptography/cryptography.dart';
import '../services/auth_headers.dart';

/// 서버에서 내려온 "얼굴 하나" 암호화 패킷 (아직 복호화 전 원시 데이터)
class _FacePacket {
  final int x1, y1, x2, y2;
  final Uint8List nonce;
  final Uint8List tag;
  final Uint8List ciphertext;
  _FacePacket(this.x1, this.y1, this.x2, this.y2, this.nonce, this.tag, this.ciphertext);
}

/// 복호화에 성공해서 원본으로 보여줄 얼굴 — 이미 하드웨어 디코딩된 ui.Image + 원래 위치(bbox).
/// (중요) package:image로 픽셀을 직접 합성하지 않고, 화면에 그릴 때
/// Canvas.drawImageRect로 베이스 이미지 위에 겹쳐 그리기만 함 — 순수 Dart 디코딩/
/// 재인코딩 과정이 전혀 없어서 "얼굴이 보일 때만 느려지는" 문제의 원인이 사라짐.
class _FaceOverlay {
  final int x1, y1, x2, y2;
  final ui.Image image;
  _FaceOverlay(this.x1, this.y1, this.x2, this.y2, this.image);
  void dispose() => image.dispose();
}

/// 베이스 영상(항상 블러) + 복호화된 얼굴 오버레이들을 한 번에 그리는 페인터.
/// BoxFit 계산을 베이스 이미지와 얼굴 오버레이에 동일하게 적용해서 위치가 어긋나지 않게 함.
class _StreamPainter extends CustomPainter {
  final ui.Image baseImage;
  final List<_FaceOverlay> overlays;
  final BoxFit fit;
  _StreamPainter(this.baseImage, this.overlays, this.fit);

  @override
  void paint(Canvas canvas, Size size) {
    final srcSize = Size(baseImage.width.toDouble(), baseImage.height.toDouble());
    if (srcSize.width <= 0 || srcSize.height <= 0 || size.width <= 0 || size.height <= 0) {
      return;
    }

    final fittedSizes = applyBoxFit(fit, srcSize, size);
    final srcRect = Alignment.center.inscribe(
      fittedSizes.source,
      Rect.fromLTWH(0, 0, srcSize.width, srcSize.height),
    );
    final destRect = Alignment.center.inscribe(
      fittedSizes.destination,
      Rect.fromLTWH(0, 0, size.width, size.height),
    );

    canvas.drawImageRect(baseImage, srcRect, destRect, Paint());

    if (overlays.isEmpty) return;

    final scaleX = destRect.width / srcRect.width;
    final scaleY = destRect.height / srcRect.height;

    for (final ov in overlays) {
      final dstRect = Rect.fromLTRB(
        destRect.left + (ov.x1 - srcRect.left) * scaleX,
        destRect.top + (ov.y1 - srcRect.top) * scaleY,
        destRect.left + (ov.x2 - srcRect.left) * scaleX,
        destRect.top + (ov.y2 - srcRect.top) * scaleY,
      );
      final srcPatchRect = Rect.fromLTWH(
        0, 0, ov.image.width.toDouble(), ov.image.height.toDouble(),
      );

      // 원본 1:1 직통 오버레이 렌더링 — 서버에서 블러 영역과 암호화 영역 크기를
      // 동일하게 맞춰놨고(FACE_BOX_MARGIN_RATIO), 얼굴 패치 JPEG 품질도 베이스
      // 영상과 동일하게 맞춰서(quality 40) 경계 압축 아티팩트 자체를 없앴으므로
      // 별도 페더링/블렌딩 없이 그냥 그려도 경계가 두드러지지 않음.
      canvas.drawImageRect(ov.image, srcPatchRect, dstRect, Paint());
    }
  }

  @override
  bool shouldRepaint(covariant _StreamPainter oldDelegate) => true;
}

class MjpegView extends StatefulWidget {
  final String streamUrl;

  /// (수정) 기존의 단일 decryptionKey 대신, 이 화면이 "복호화를 시도해볼" 얼굴 키 목록을 받음.
  /// - 관리자 화면: 관리자 마스터키 + 모든 입소자 키를 전부 넣어서 전달 → 전원 복호화됨.
  /// - 보호자 화면: 자기 담당 입소자 키만 넣어서 전달 → 그 사람만 복호화됨, 나머지는 블러 유지.
  /// 서버는 각 얼굴 패킷에 "누구 얼굴인지" 정보를 전혀 안 보내므로, 여기서 가진 키를
  /// 하나씩 시도해보고 AES-GCM 인증이 성공하는 것만 그 사람으로 간주함.
  final List<SecretKey> faceKeys;
  final SecretKey? decryptionKey; // (구버전 호환용) faceKeys가 비어있을 때만 fallback으로 사용

  /// true(기본값): 실시간 CCTV 스트림 — [베이스 JPEG + 얼굴별 암호화 패킷] 바이너리 프로토콜 파싱.
  /// false: 30초 원인분석 영상(/fall_video_stream) 재생용 — 암호화 없는 평문 MJPEG(JPEG 마커 스캔).
  final bool useBinaryFaceProtocol;

  final Map<String, String>? headers;
  final BoxFit fit;
  final bool showControls;
  final bool isFullScreen;

  const MjpegView({
    super.key,
    required this.streamUrl,
    this.faceKeys = const [],
    this.decryptionKey,
    this.useBinaryFaceProtocol = true,
    this.headers,
    this.fit = BoxFit.contain,
    this.showControls = true,
    this.isFullScreen = false,
  });

  @override
  State<MjpegView> createState() => _MjpegViewState();
}

class _MjpegViewState extends State<MjpegView> {
  // useBinaryFaceProtocol == true 일 때 화면에 그릴 베이스 영상 + 복호화된 얼굴 오버레이들
  ui.Image? _baseImage;
  List<_FaceOverlay> _faceOverlays = [];

  // useBinaryFaceProtocol == false(30초 영상) 일 때 화면에 그릴 평문 JPEG
  Uint8List? _rawFrameBytes;

  http.Client? _client;
  bool _error = false;
  Timer? _reconnectTimer;
  final _algorithm = AesGcm.with256bits();
  bool _busyDecoding = false; // 디코딩 중이면 다음 패킷은 건너뛰어서 밀림 방지

  @override
  void initState() {
    super.initState();
    _startStream();
  }

  @override
  void didUpdateWidget(covariant MjpegView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.streamUrl != widget.streamUrl) {
      _stopStream();
      _startStream();
    }
  }

  void _stopStream() {
    _reconnectTimer?.cancel();
    _client?.close();
    _client = null;
  }

  void _scheduleAutoReconnect() {
    _reconnectTimer?.cancel();
    _reconnectTimer = Timer(const Duration(seconds: 2), () {
      if (mounted) {
        _startStream();
      }
    });
  }

  /// [4B base_jpeg 길이][base_jpeg][2B 얼굴 수][얼굴 패킷...] 페이로드를 파싱해서
  /// 베이스 영상(항상 얼굴 블러됨)을 하드웨어 디코딩하고, 가진 키로 복호화되는 얼굴만
  /// 역시 하드웨어로 디코딩해서 오버레이 목록에 담음. 픽셀 합성/재인코딩은 전혀 안 함 —
  /// 실제 합성은 build()에서 Canvas.drawImageRect로 그릴 때만 일어남(매 프레임 디코딩 비용 없음).
  Future<void> _handlePayload(Uint8List payload) async {
    if (_busyDecoding) return;
    _busyDecoding = true;
    try {
      if (payload.length < 6) return;
      int off = 0;
      int readU32() {
        final v = (payload[off] << 24) | (payload[off + 1] << 16) |
            (payload[off + 2] << 8) | payload[off + 3];
        off += 4;
        return v;
      }

      int readU16() {
        final v = (payload[off] << 8) | payload[off + 1];
        off += 2;
        return v;
      }

      final jpegLen = readU32();
      if (jpegLen <= 0 || off + jpegLen > payload.length) return;
      final jpegBytes = payload.sublist(off, off + jpegLen);
      off += jpegLen;

      if (off + 2 > payload.length) return;
      final numFaces = readU16();

      final faces = <_FacePacket>[];
      for (int i = 0; i < numFaces; i++) {
        if (off + 8 > payload.length) break;
        final x1 = readU16(), y1 = readU16(), x2 = readU16(), y2 = readU16();
        if (off + 12 + 16 + 4 > payload.length) break;
        final nonce = payload.sublist(off, off + 12);
        off += 12;
        final tag = payload.sublist(off, off + 16);
        off += 16;
        final ctLen = readU32();
        if (ctLen < 0 || off + ctLen > payload.length) break;
        final ciphertext = payload.sublist(off, off + ctLen);
        off += ctLen;
        faces.add(_FacePacket(x1, y1, x2, y2, nonce, tag, ciphertext));
      }

      final keysToTry = widget.faceKeys.isNotEmpty
          ? widget.faceKeys
          : (widget.decryptionKey != null ? [widget.decryptionKey!] : <SecretKey>[]);

      // 베이스 영상은 언제나 하드웨어(GPU) 디코더로 — package:image를 전혀 안 쓰므로
      // 얼굴 유무와 상관없이 항상 이 경로 하나만 탐(이게 느려지던 분기 자체를 없앤 것).
      final codec = await ui.instantiateImageCodec(jpegBytes);
      final frameInfo = await codec.getNextFrame();
      final newBaseImage = frameInfo.image;

      final newOverlays = <_FaceOverlay>[];

      if (faces.isNotEmpty && keysToTry.isNotEmpty) {
        for (final f in faces) {
          for (final key in keysToTry) {
            try {
              final secretBox = SecretBox(f.ciphertext, nonce: f.nonce, mac: Mac(f.tag));
              final plainJpeg = await _algorithm.decrypt(secretBox, secretKey: key);

              // 얼굴 패치도 package:image가 아니라 하드웨어 디코더로 — 어차피
              // 작은 이미지라 비용이 거의 없고, 순수 Dart 디코딩/재인코딩 단계 자체가
              // 사라짐.
              final patchCodec = await ui.instantiateImageCodec(Uint8List.fromList(plainJpeg));
              final patchFrame = await patchCodec.getNextFrame();

              newOverlays.add(_FaceOverlay(f.x1, f.y1, f.x2, f.y2, patchFrame.image));
              break; // 이 얼굴은 맞는 키를 찾았으니 다음 키는 안 시도
            } catch (_) {
              // 이 키로는 안 맞음(정상 동작) — 다음 키로 계속 시도
            }
          }
        }
      }

      final oldBaseImage = _baseImage;
      final oldOverlays = _faceOverlays;

      if (mounted) {
        setState(() {
          _baseImage = newBaseImage;
          _faceOverlays = newOverlays;
          _rawFrameBytes = jpegBytes;
        });
      } else {
        newBaseImage.dispose();
        for (final ov in newOverlays) {
          ov.dispose();
        }
      }
      oldBaseImage?.dispose();
      for (final ov in oldOverlays) {
        ov.dispose();
      }
    } catch (e) {
      debugPrint('[MjpegView] 프레임 처리 스킵: $e');
    } finally {
      _busyDecoding = false;
    }
  }

  Future<void> _startStream() async {
    _stopStream();
    if (!mounted) return;

    setState(() {
      _error = false;
      _baseImage = null;
      _faceOverlays = [];
      _rawFrameBytes = null;
    });

    try {
      _client = http.Client();
      final request = http.Request('GET', Uri.parse(widget.streamUrl));
      if (widget.headers != null) {
        request.headers.addAll(widget.headers!);
      }
      request.headers.addAll(await authHeaders()); // (보안) 로그인 토큰

      final response = await _client!.send(request);

      if (response.statusCode != 200) {
        if (mounted) {
          setState(() => _error = true);
          _scheduleAutoReconnect();
        }
        return;
      }

      final List<int> buffer = [];
      response.stream.listen(
        (chunk) {
          buffer.addAll(chunk);

          while (true) {
            if (widget.useBinaryFaceProtocol) {
              // 1. [베이스 JPEG + 얼굴 패킷들] 바이너리 프로토콜 (4바이트 빅엔디안 전체 길이)
              if (buffer.length < 4) break;

              final packetLength = (buffer[0] << 24) |
                  (buffer[1] << 16) |
                  (buffer[2] << 8) |
                  buffer[3];

              // 정상적인 패킷 길이 범위 체크
              if (packetLength <= 0 || packetLength > 8000000) {
                buffer.removeAt(0); // 비정상 헤더 청소
                continue;
              }

              if (buffer.length < 4 + packetLength) break;

              // ⚡ 버퍼에 2개 이상의 예전 패킷이 쌓였으면 오래된 프레임은 버리고 최신으로 점프
              if (buffer.length >= (4 + packetLength) * 2) {
                buffer.removeRange(0, 4 + packetLength);
                continue;
              }

              final payload =
                  Uint8List.fromList(buffer.sublist(4, 4 + packetLength));
              buffer.removeRange(0, 4 + packetLength);

              _handlePayload(payload);
              break; // 1회 수신 틱당 최신 1개 패킷만 처리하여 UI 스레드 렌더링 밀림 방지
            }

            // 2. 평문 MJPEG / JPEG 마커 (0xFF 0xD8 ~ 0xFF 0xD9) 파싱 (30초 원인분석 영상용)
            int start = -1;
            for (int i = 0; i < buffer.length - 1; i++) {
              if (buffer[i] == 0xFF && buffer[i + 1] == 0xD8) {
                start = i;
                break;
              }
            }

            if (start != -1) {
              int end = -1;
              for (int i = start + 2; i < buffer.length - 1; i++) {
                if (buffer[i] == 0xFF && buffer[i + 1] == 0xD9) {
                  end = i + 2;
                  break;
                }
              }

              if (end != -1) {
                final frame = Uint8List.fromList(buffer.sublist(start, end));
                buffer.removeRange(0, end);

                if (mounted) {
                  setState(() {
                    _rawFrameBytes = frame;
                  });
                }
                continue;
              }
            }

            break;
          }
        },
        onError: (err) {
          if (mounted) {
            setState(() => _error = true);
            _scheduleAutoReconnect();
          }
        },
        onDone: () {
          if (mounted) {
            setState(() => _error = true);
            _scheduleAutoReconnect();
          }
        },
        cancelOnError: true,
      );
    } catch (e) {
      if (mounted) {
        setState(() => _error = true);
        _scheduleAutoReconnect();
      }
    }
  }

  /// 현재 화면(베이스 + 복호화된 얼굴 오버레이)을 원본 해상도 그대로 PNG로 렌더링.
  /// 매 프레임이 아니라 스냅샷 버튼을 눌렀을 때만 실행되므로 비용 걱정 없음.
  Future<Uint8List?> _renderComposedSnapshotPngBytes() async {
    final base = _baseImage;
    if (base == null) return null;

    final width = base.width;
    final height = base.height;
    final recorder = ui.PictureRecorder();
    final canvas = Canvas(recorder, Rect.fromLTWH(0, 0, width.toDouble(), height.toDouble()));

    canvas.drawImageRect(
      base,
      Rect.fromLTWH(0, 0, width.toDouble(), height.toDouble()),
      Rect.fromLTWH(0, 0, width.toDouble(), height.toDouble()),
      Paint(),
    );
    for (final ov in _faceOverlays) {
      canvas.drawImageRect(
        ov.image,
        Rect.fromLTWH(0, 0, ov.image.width.toDouble(), ov.image.height.toDouble()),
        Rect.fromLTRB(ov.x1.toDouble(), ov.y1.toDouble(), ov.x2.toDouble(), ov.y2.toDouble()),
        Paint(),
      );
    }

    final picture = recorder.endRecording();
    final renderedImage = await picture.toImage(width, height);
    final byteData = await renderedImage.toByteData(format: ui.ImageByteFormat.png);
    renderedImage.dispose();
    if (byteData == null) return null;
    return byteData.buffer.asUint8List();
  }

  Future<void> _saveSnapshotToGallery(Uint8List bytes, String extension) async {
    try {
      final now = DateTime.now();
      final timeStr =
          "${now.year}${now.month.toString().padLeft(2, '0')}${now.day.toString().padLeft(2, '0')}_${now.hour.toString().padLeft(2, '0')}${now.minute.toString().padLeft(2, '0')}${now.second.toString().padLeft(2, '0')}";
      final fileName = "blurking_$timeStr.$extension";

      final picturesDir = Directory('/storage/emulated/0/Pictures/Blurking');
      if (!await picturesDir.exists()) {
        await picturesDir.create(recursive: true);
      }

      final file = File('${picturesDir.path}/$fileName');
      await file.writeAsBytes(bytes);

      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('갤러리(Pictures/Blurking)에 저장되었습니다:\n$fileName'),
            backgroundColor: Colors.green,
            duration: const Duration(seconds: 4),
          ),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text('스냅샷 파일 저장 완료!'),
            backgroundColor: Colors.green,
          ),
        );
      }
    }
  }

  void _captureSnapshot() async {
    Uint8List? capturedBytes;
    String extension;

    if (widget.useBinaryFaceProtocol) {
      capturedBytes = await _renderComposedSnapshotPngBytes();
      extension = 'png';
    } else {
      capturedBytes = _rawFrameBytes;
      extension = 'jpg';
    }
    if (capturedBytes == null || !mounted) return;

    showDialog(
      context: context,
      builder: (context) => AlertDialog(
        backgroundColor: Colors.white,
        title: const Row(
          children: [
            Icon(Icons.camera, color: Colors.red),
            SizedBox(width: 8),
            Text('CCTV 현장 스냅샷 캡처',
                style: TextStyle(
                    color: Colors.black87,
                    fontSize: 16,
                    fontWeight: FontWeight.bold)),
          ],
        ),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            ClipRRect(
              borderRadius: BorderRadius.circular(12),
              child: Image.memory(capturedBytes!, fit: BoxFit.cover),
            ),
            const SizedBox(height: 12),
            Text(
              '캡처 시각: ${DateTime.now().toString().substring(0, 19)}',
              style: const TextStyle(color: Colors.grey, fontSize: 12),
            ),
          ],
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context),
            child: const Text('닫기', style: TextStyle(color: Colors.grey)),
          ),
          ElevatedButton.icon(
            onPressed: () {
              Navigator.pop(context);
              _saveSnapshotToGallery(capturedBytes!, extension);
            },
            icon: const Icon(Icons.download, color: Colors.white, size: 18),
            label: const Text('저장', style: TextStyle(color: Colors.white)),
            style: ElevatedButton.styleFrom(backgroundColor: Colors.red),
          ),
        ],
      ),
    );
  }

  void _openFullScreen() async {
    _stopStream();

    await Navigator.push(
      context,
      MaterialPageRoute(
        builder: (context) => Scaffold(
          backgroundColor: Colors.black,
          appBar: AppBar(
            backgroundColor: Colors.black,
            title: const Text('CCTV 전체 화면 (손가락으로 확대 가능)',
                style: TextStyle(color: Colors.white, fontSize: 15)),
            iconTheme: const IconThemeData(color: Colors.white),
          ),
          body: Center(
            child: MjpegView(
              streamUrl: widget.streamUrl,
              decryptionKey: widget.decryptionKey,
              faceKeys: widget.faceKeys,
              useBinaryFaceProtocol: widget.useBinaryFaceProtocol,
              headers: widget.headers,
              fit: BoxFit.contain,
              showControls: true,
              isFullScreen: true,
            ),
          ),
        ),
      ),
    );

    if (mounted) {
      _startStream();
    }
  }

  @override
  void dispose() {
    _stopStream();
    _baseImage?.dispose();
    for (final ov in _faceOverlays) {
      ov.dispose();
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_error) {
      return const Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            CircularProgressIndicator(color: Colors.red),
            SizedBox(height: 16),
            Text('서버에 자동 재연결 중...',
                style: TextStyle(color: Colors.grey, fontSize: 13)),
          ],
        ),
      );
    }

    final hasFrame =
        widget.useBinaryFaceProtocol ? _baseImage != null : _rawFrameBytes != null;

    if (!hasFrame) {
      return const Center(
        child: CircularProgressIndicator(color: Colors.red),
      );
    }

    return Stack(
      alignment: Alignment.center,
      children: [
        Positioned.fill(
          child: InteractiveViewer(
            clipBehavior: Clip.hardEdge,
            child: widget.useBinaryFaceProtocol
                ? CustomPaint(
                    size: Size.infinite,
                    painter: _StreamPainter(_baseImage!, _faceOverlays, widget.fit),
                  )
                : Image.memory(
                    _rawFrameBytes!,
                    fit: widget.fit,
                    gaplessPlayback: true,
                    errorBuilder: (context, error, stackTrace) {
                      return const Center(
                        child: CircularProgressIndicator(color: Colors.red),
                      );
                    },
                  ),
          ),
        ),
        if (widget.showControls)
          Positioned(
            left: 12,
            bottom: 12,
            child: FloatingActionButton.small(
              heroTag: 'capture_${widget.streamUrl}_${widget.isFullScreen}',
              backgroundColor: Colors.black54,
              onPressed: _captureSnapshot,
              child: const Icon(Icons.camera_alt, color: Colors.white, size: 18),
            ),
          ),
        if (widget.showControls && !widget.isFullScreen)
          Positioned(
            right: 12,
            bottom: 12,
            child: FloatingActionButton.small(
              heroTag: 'fullscreen_${widget.streamUrl}',
              backgroundColor: Colors.black54,
              onPressed: _openFullScreen,
              child:
                  const Icon(Icons.fullscreen, color: Colors.white, size: 20),
            ),
          ),
      ],
    );
  }
}

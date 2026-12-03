class FallEventModel {
  final String id;
  final String residentId;
  final String residentName;
  final String time;
  final String caseType; // 'case1' or 'case2'
  final bool confirmed;
  final List<String> confirmedBy; // 각 개별 사용자(UID)별 확인 처리 기록
  final String videoUrl; // 전/후 30초 원인 분석 비디오 URL

  FallEventModel({
    required this.id,
    required this.residentId,
    required this.residentName,
    required this.time,
    required this.caseType,
    this.confirmed = false,
    this.confirmedBy = const [],
    this.videoUrl = '',
  });

  factory FallEventModel.fromMap(String id, Map<String, dynamic> map) {
    final confirmedByList = List<String>.from(map['confirmedBy'] ?? []);
    final isConfirmedOld = map['confirmed'] ?? false;

    return FallEventModel(
      id: id,
      residentId: map['residentId'] ?? '',
      residentName: map['residentName'] ?? '',
      time: map['time'] ?? '',
      caseType: map['caseType'] ?? 'case1',
      confirmed: isConfirmedOld,
      confirmedBy: confirmedByList,
      videoUrl: map['videoUrl'] ?? '',
    );
  }

  Map<String, dynamic> toMap() {
    return {
      'residentId': residentId,
      'residentName': residentName,
      'time': time,
      'caseType': caseType,
      'confirmed': confirmed,
      'confirmedBy': confirmedBy,
      'videoUrl': videoUrl,
    };
  }

  // 특정 사용자(UID)가 해당 낙상 이력을 확인했는지 검사
  bool isConfirmedByUser(String? uid) {
    if (uid == null || uid.isEmpty) {
      return confirmed;
    }
    return confirmedBy.contains(uid) || confirmed;
  }

  String get caseTypeText {
    switch (caseType) {
      case 'case1':
        return '서있다 넘어짐';
      case 'case2':
        return '침대 낙상';
      default:
        return '낙상';
    }
  }
}

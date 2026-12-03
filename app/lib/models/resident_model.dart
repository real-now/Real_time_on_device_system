class ResidentModel {
  final String id;
  final String name;
  final String guardianId;
  final String registeredAt;
  final bool faceRegistered;

  ResidentModel({
    required this.id,
    required this.name,
    required this.guardianId,
    required this.registeredAt,
    this.faceRegistered = false,
  });

  factory ResidentModel.fromMap(String id, Map<String, dynamic> map) {
    return ResidentModel(
      id: id,
      name: map['name'] ?? '',
      guardianId: map['guardianId'] ?? '',
      registeredAt: map['registeredAt'] ?? '',
      faceRegistered: map['faceRegistered'] ?? false,
    );
  }

  Map<String, dynamic> toMap() {
    return {
      'name': name,
      'guardianId': guardianId,
      'registeredAt': registeredAt,
      'faceRegistered': faceRegistered,
    };
  }
}
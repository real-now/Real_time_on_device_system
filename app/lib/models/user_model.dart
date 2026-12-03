class UserModel {
  final String uid;
  final String name;
  final String email;
  final String role; // 'admin' or 'guardian'
  final String fcmToken;
  final List<String> assignedResidents;

  UserModel({
    required this.uid,
    required this.name,
    required this.email,
    required this.role,
    this.fcmToken = '',
    this.assignedResidents = const [],
  });

  factory UserModel.fromMap(String uid, Map<String, dynamic> map) {
    return UserModel(
      uid: uid,
      name: map['name'] ?? '',
      email: map['email'] ?? '',
      role: map['role'] ?? 'guardian',
      fcmToken: map['fcmToken'] ?? '',
      assignedResidents: List<String>.from(map['assignedResidents'] ?? []),
    );
  }

  Map<String, dynamic> toMap() {
    return {
      'name': name,
      'email': email,
      'role': role,
      'fcmToken': fcmToken,
      'assignedResidents': assignedResidents,
    };
  }

  bool get isAdmin => role == 'admin';
}

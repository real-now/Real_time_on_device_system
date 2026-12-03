import 'package:flutter_test/flutter_test.dart';
import 'package:blurking_app/main.dart';

void main() {
  testWidgets('BlurkingApp smoke test', (WidgetTester tester) async {
    await tester.pumpWidget(const BlurkingApp());

    // Verify that the title Blurking renders on LoginScreen
    expect(find.text('Blurking'), findsOneWidget);
  });
}

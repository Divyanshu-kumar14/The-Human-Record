import 'package:flutter_test/flutter_test.dart';
import 'package:tracker_flutter/app/app_config.dart';
import 'package:tracker_flutter/main.dart';

void main() {
  testWidgets('the reader identifies the demo build', (tester) async {
    await tester.pumpWidget(
      const TrackerApp(config: AppConfig(environment: 'demo')),
    );

    expect(find.text('The Human Record'), findsOneWidget);
    expect(find.text('Demo build'), findsOneWidget);
  });
}

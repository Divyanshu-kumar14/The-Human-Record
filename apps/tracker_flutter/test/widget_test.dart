import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';
import 'package:http/testing.dart';
import 'package:reader_contract/reader_demo_fixture.dart';
import 'package:tracker_flutter/features/reader/reader_api.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:tracker_flutter/app/app_config.dart';
import 'package:tracker_flutter/features/reader/reader_content.dart';
import 'package:tracker_flutter/features/reader/reader_data.dart';
import 'package:tracker_flutter/main.dart';

import 'api_fixture.dart';

const _first = 'r_4q8k3m7p2c9t6d5x';
const _disagreement = 'Diverging injury reports in Area A';

Finder get _search => find.byKey(const PageStorageKey('reader-search'));

void _size(WidgetTester tester, Size size) {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = size;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
}

Future<void> _start(
  WidgetTester tester, {
  ReaderLoader load = loadDemoReader,
  String androidAppLinkHost = '',
  String iosAppLinkHost = '',
}) => tester.pumpWidget(
  TrackerApp(
    config: AppConfig(
      environment: 'demo',
      androidAppLinkHost: androidAppLinkHost,
      iosAppLinkHost: iosAppLinkHost,
    ),
    load: load,
  ),
);

Future<void> _route(WidgetTester tester, String path) async {
  final router = tester.widget<Router<Object>>(
    find.byWidgetPredicate((widget) => widget is Router<Object>),
  );
  final provider =
      router.routeInformationProvider! as PlatformRouteInformationProvider;
  await provider.didPushRouteInformation(
    RouteInformation(uri: Uri.parse(path)),
  );
  await tester.pumpAndSettle();
}

void main() {
  const androidHost = 'android.example.org';
  const iosHost = 'ios.example.org';
  for (final (platform, host, otherHost) in [
    (TargetPlatform.android, androidHost, iosHost),
    (TargetPlatform.iOS, iosHost, androidHost),
  ]) {
    testWidgets('${platform.name} links open only canonical public details', (
      tester,
    ) async {
      debugDefaultTargetPlatformOverride = platform;
      addTearDown(() => debugDefaultTargetPlatformOverride = null);
      final location = '/records/$_first';
      await _start(
        tester,
        androidAppLinkHost: androidHost,
        iosAppLinkHost: iosHost,
      );
      await _route(tester, 'https://$host$location');
      expect(find.text(_disagreement), findsOneWidget);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(_search, findsOneWidget);
      for (final link in [
        'http://$host$location',
        'https://$host:8443$location',
        'https://$host.example$location',
        'https://$otherHost$location',
        'https://reader@$host$location',
        'https://$host$location?next=https://external.example',
        'https://$host$location#review',
        'https://$host/review',
        'https://$host/records/private-id',
      ]) {
        await _route(tester, link);
        expect(find.text('Record unavailable'), findsOneWidget, reason: link);
        expect(find.text(_disagreement), findsNothing, reason: link);
      }
    });
  }

  testWidgets(
    'rotation and system back preserve the current route and search',
    (tester) async {
      _size(tester, const Size(390, 760));
      await _start(tester);
      await tester.pumpAndSettle();
      expect(find.text('Demo build · Fictional records'), findsOneWidget);

      await tester.enterText(_search, 'Area A');
      await tester.pumpAndSettle();
      await tester.tap(find.text(_disagreement));
      await tester.pumpAndSettle();
      expect(find.text('At least 10 people'), findsOneWidget);
      expect(find.text('Preliminary estimate.'), findsOneWidget);

      tester.view.physicalSize = const Size(760, 390);
      await tester.pumpAndSettle();
      expect(find.text('Up to 8 people'), findsOneWidget);
      await tester.binding.handlePopRoute();
      await tester.pumpAndSettle();
      expect(tester.widget<TextField>(_search).controller?.text, 'Area A');
      expect(find.text('Displacement report in Area B'), findsNothing);
    },
  );

  testWidgets('wide selection keeps index and versioned sources accessible', (
    tester,
  ) async {
    _size(tester, const Size(1200, 800));
    await _start(tester);
    await tester.pumpAndSettle();
    final indexTop = tester.getTopLeft(find.text('Public records')).dy;
    final headerBottom = tester.getBottomLeft(find.byType(AppBar)).dy;
    expect(indexTop - headerBottom, inInclusiveRange(0, 32));
    expect(find.text('Select a record'), findsOneWidget);
    expect(
      find.image(const AssetImage('assets/branding/record-dove.webp')),
      findsOneWidget,
    );
    await tester.tap(find.text(_disagreement));
    await tester.pumpAndSettle();
    expect(find.byType(NavigationRail), findsOneWidget);
    expect(find.text('Public records'), findsOneWidget);
    expect(find.text('What sources report'), findsOneWidget);
    expect(find.text('Select a record'), findsNothing);

    await tester.ensureVisible(find.text('Sources and versions'));
    await tester.pumpAndSettle();
    expect(find.text('Sources and versions').hitTestable(), findsOneWidget);
    expect(
      find.textContaining('Area A revised estimate').hitTestable(),
      findsWidgets,
    );

    tester.view.physicalSize = const Size(850, 800);
    await tester.pumpAndSettle();
    expect(find.text('Public records'), findsNothing);
    expect(find.text('Sources and versions'), findsOneWidget);
  });

  testWidgets('public links, browser back and withdrawal keep safe states', (
    tester,
  ) async {
    await _start(tester);
    await _route(tester, '/records/$_first');
    expect(find.text(_disagreement), findsOneWidget);
    await _route(tester, '/methodology');
    expect(find.text('Version demo-1.0'), findsOneWidget);
    await _route(tester, '/records/$_first');
    expect(find.text(_disagreement), findsOneWidget);
    await _route(tester, '/records/r_2j5w7q9h3t6k8m4n');
    expect(find.text('Record withdrawn'), findsOneWidget);
    expect(find.text('What sources report'), findsNothing);
    await _route(tester, '/internal/review');
    expect(find.text('Record unavailable'), findsOneWidget);
    await _route(tester, 'https://untrusted.example/review');
    expect(find.text('Record unavailable'), findsOneWidget);
    await _route(tester, '/review?next=https://untrusted.example');
    expect(find.text('Record unavailable'), findsOneWidget);
    await _route(tester, '/review');
    expect(
      find.text('Open the reviewer workspace in a desktop browser over HTTPS.'),
      findsOneWidget,
    );
    expect(find.text('Sign in'), findsNothing);
    await _route(tester, '/corrections');
    expect(
      find.text('Correction intake is currently unavailable.'),
      findsOneWidget,
    );
  });

  testWidgets(
    'staffed correction retries use the same key and show a private reference',
    (tester) async {
      const reference = 'b8b4d8f0-0b61-43e5-a7d1-c29071431e3e';
      final keys = <String?>[];
      final api = ReaderApi(
        Uri.parse('https://demo.example.org'),
        client: MockClient((request) async {
          if (request.url.path != '/v1/corrections') {
            return apiResponse('{}', 503);
          }
          if (request.method == 'GET') {
            return apiResponse('{"enabled":true}', 200);
          }
          keys.add(request.headers['idempotency-key']);
          expect(jsonDecode(request.body), {
            'public_id': _first,
            'description': 'Synthetic privacy concern',
            'urgent': true,
          });
          expect(request.headers.containsKey('authorization'), isFalse);
          expect(request.followRedirects, isFalse);
          return keys.length == 1
              ? apiResponse('{}', 429)
              : apiResponse('{"reference":"$reference"}', 202);
        }),
      );
      addTearDown(api.close);
      _size(tester, const Size(800, 1000));
      await tester.pumpWidget(
        TrackerApp(
          config: const AppConfig(environment: 'demo'),
          source: api,
        ),
      );
      await _route(tester, '/corrections');
      await tester.enterText(find.byType(TextField).at(0), _first);
      await tester.enterText(
        find.byType(TextField).at(1),
        'Synthetic privacy concern',
      );
      await tester.tap(find.text('Urgent privacy or safety concern'));
      await tester.tap(find.text('Submit privately'));
      await tester.pumpAndSettle();
      expect(
        find.text('Too many requests. Try again in a minute.'),
        findsOneWidget,
      );
      await tester.tap(find.text('Submit privately'));
      await tester.pumpAndSettle();
      expect(find.textContaining(reference), findsOneWidget);
      expect(find.text('Synthetic privacy concern'), findsNothing);
      expect(keys, hasLength(2));
      expect(keys.first, isNotNull);
      expect(keys.last, keys.first);
    },
  );

  testWidgets('loading, unavailable service, retry and empty differ', (
    tester,
  ) async {
    final request = Completer<ReaderData>();
    final fixture = await loadDemoReader();
    var attempts = 0;
    await _start(
      tester,
      load: () async {
        if (++attempts == 1) return request.future;
        return ReaderData(
          pages: const [],
          details: const {},
          withdrawn: const {},
          methodology: fixture.methodology,
        );
      },
    );
    expect(find.bySemanticsLabel('Loading records'), findsOneWidget);
    request.completeError(StateError('Fixture unavailable'));
    await tester.pumpAndSettle();
    expect(find.text('Current records are unavailable'), findsOneWidget);
    expect(find.text(_disagreement), findsNothing);
    await tester.tap(find.text('Try again'));
    await tester.pumpAndSettle();
    expect(find.text('No public records'), findsOneWidget);
  });

  testWidgets('pagination, search and filters distinguish no matches', (
    tester,
  ) async {
    await _start(tester);
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('Next records'));
    await tester.tap(find.text('Next records'));
    await tester.pumpAndSettle();
    expect(find.text('Fictional reporting-period check'), findsOneWidget);
    await tester.enterText(_search, 'a missing record');
    await tester.pumpAndSettle();
    expect(find.text('No records match these filters'), findsOneWidget);
    await tester.tap(find.text('Clear filters'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Filters'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('Contention'));
    await tester.tap(find.text('Contention'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Disputed').last);
    await tester.pumpAndSettle();
    expect(find.text(_disagreement), findsOneWidget);
    expect(find.text('Displacement report in Area B'), findsNothing);
  });

  testWidgets('200 percent text and keyboard navigation on compact layouts', (
    tester,
  ) async {
    _size(tester, const Size(390, 760));
    tester.platformDispatcher.textScaleFactorTestValue = 2;
    tester.platformDispatcher.accessibilityFeaturesTestValue =
        const FakeAccessibilityFeatures(highContrast: true);
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    addTearDown(tester.platformDispatcher.clearAccessibilityFeaturesTestValue);
    await _start(tester);
    await tester.pumpAndSettle();
    final editable = tester.widget<EditableText>(find.byType(EditableText));
    for (var i = 0; i < 8 && !editable.focusNode.hasFocus; i++) {
      await tester.sendKeyEvent(LogicalKeyboardKey.tab);
      await tester.pumpAndSettle();
    }
    expect(editable.focusNode.hasFocus, true);
    OutlinedButton? focusedButton;
    for (
      var i = 0;
      i < 8 && focusedButton?.key != const ValueKey(_first);
      i++
    ) {
      await tester.sendKeyEvent(LogicalKeyboardKey.tab);
      await tester.pumpAndSettle();
      focusedButton = FocusManager.instance.primaryFocus?.context
          ?.findAncestorWidgetOfExactType<OutlinedButton>();
    }
    expect(focusedButton?.key, const ValueKey(_first));
    await tester.sendKeyEvent(LogicalKeyboardKey.enter);
    await tester.pumpAndSettle();
    expect(find.text(_disagreement), findsOneWidget);
    expect(find.text('What sources report'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'live reader revalidates after resume and reconnect without stale evidence',
    (tester) async {
      final fixture = jsonDecode(readerDemoFixture) as Map<String, dynamic>;
      var offline = false;
      var withdrawn = false;
      final api = ReaderApi(
        Uri.parse('https://demo.example.org'),
        client: MockClient((request) async {
          if (offline) return apiResponse('{}', 503);
          if (request.url.path == '/v1/incidents') {
            return apiResponse(jsonEncode(fixture['pages'][0]), 200);
          }
          if (request.url.path == '/v1/methodology') {
            return apiResponse(jsonEncode(fixture['methodology']), 200);
          }
          if (withdrawn) {
            return apiResponse(
              jsonEncode({'code': 'withdrawn', 'request_id': 'test'}),
              410,
            );
          }
          return apiResponse(jsonEncode(fixture['details'][_first]), 200);
        }),
      );
      await tester.pumpWidget(
        TrackerApp(
          config: const AppConfig(environment: 'demo'),
          source: api,
        ),
      );
      await tester.pumpAndSettle();
      await _route(tester, '/records/$_first');
      expect(find.text('At least 10 people'), findsOneWidget);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      await tester.pump();
      expect(find.text('At least 10 people'), findsNothing);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      offline = true;
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pumpAndSettle();
      expect(find.text('Current records are unavailable'), findsOneWidget);
      expect(find.text('At least 10 people'), findsNothing);
      offline = false;
      withdrawn = true;
      await tester.pump(const Duration(seconds: 21));
      await tester.pumpAndSettle();
      expect(find.text('Record withdrawn'), findsOneWidget);
      expect(find.text('At least 10 people'), findsNothing);
      await _route(tester, '/methodology');
      expect(find.text('Version demo-1.0'), findsOneWidget);
      offline = true;
      await tester.pump(const Duration(seconds: 21));
      await tester.pumpAndSettle();
      expect(
        find.textContaining('Current version unconfirmed'),
        findsOneWidget,
      );
      await tester.pumpWidget(const SizedBox());
    },
  );

  test('unknown, qualitative, none reported and zero stay distinct', () async {
    final data = await loadDemoReader();
    final displacement = data.details['r_7h2s6n4w8p5f9j3b']!;
    final zero = data.details['r_3t6v8q5k4m9d2s7f']!;
    expect(
      displacement.accounts.map((account) => quantityLabel(account.reported)),
      ['Count unquantified', 'None reported'],
    );
    expect(
      displacement.accounts.first.reported.qualifier,
      'Reported as several.',
    );
    expect(periodLabel(zero.summary.eventPeriod), 'Date unknown');
    expect(quantityLabel(zero.accounts.single.reported), '0 people');
  });
}

import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:reader_contract/reader_demo_fixture.dart';
import 'package:reader_contract/reader_models.dart';
import 'package:tracker_flutter/app/api_compatibility.dart';
import 'package:tracker_flutter/features/reader/reader_api.dart';
import 'package:tracker_flutter/features/reader/reader_content.dart';
import 'package:tracker_flutter/features/reader/reader_data.dart';

import 'api_fixture.dart';

void main() {
  final fixture = jsonDecode(readerDemoFixture) as Map<String, dynamic>;
  final page = (fixture['pages'] as List).first as Map<String, dynamic>;
  final details = fixture['details'] as Map<String, dynamic>;
  final id = details.keys.first;
  final origin = Uri.parse('https://demo.example.org');

  test(
    'live requests send only public filters and opaque cursors and IDs',
    () async {
      final api = ReaderApi(
        origin,
        client: MockClient((request) async {
          expect(request.url.origin, origin.origin);
          expect(request.headers['x-tracker-build'], trackerBuild);
          expect(request.headers['x-tracker-environment'], 'demo');
          expect(
            request.headers.keys.map((key) => key.toLowerCase()),
            isNot(contains('authorization')),
          );
          if (request.url.path == '/v1/incidents') {
            expect(request.url.queryParameters, {
              'limit': '20',
              'q': 'Area A',
              'contention': 'disputed',
              'cursor': 'opaque_cursor',
            });
            return apiResponse(jsonEncode(page), 200);
          }
          expect(request.url.path, '/v1/incidents/$id');
          return apiResponse(jsonEncode(details[id]), 200);
        }),
      );
      addTearDown(api.close);
      expect(
        (await api.page({
          'q': 'Area A',
          'contention': 'disputed',
        }, 'opaque_cursor')).items,
        isNotEmpty,
      );
      expect((await api.detail(id)).summary.id, id);
      await expectLater(
        api.detail('../internal'),
        throwsA(isA<ReaderFailure>()),
      );
    },
  );

  test('unknown status, mismatched IDs, restricted access and withdrawal fail closed', () async {
    var result = apiResponse(
      jsonEncode({'code': 'withdrawn', 'request_id': 'test'}),
      410,
    );
    final api = ReaderApi(origin, client: MockClient((_) async => result));
    addTearDown(api.close);
    await expectLater(
      api.detail(id),
      throwsA(
        isA<ReaderFailure>().having(
          (error) => error.code,
          'code',
          ErrorCode.withdrawn,
        ),
      ),
    );
    result = http.Response('private access required', 403);
    await expectLater(api.detail(id), throwsA(isA<ReaderFailure>()));
    final detail = jsonDecode(jsonEncode(details[id])) as Map<String, dynamic>;
    (detail['summary'] as Map)['id'] = 'r_0000000000000000';
    result = apiResponse(jsonEncode(detail), 200);
    await expectLater(api.detail(id), throwsA(isA<ReaderFailure>()));
    final changed = jsonDecode(jsonEncode(page)) as Map<String, dynamic>;
    (changed['items'][0] as Map)['support_labels'] = ['future_status'];
    result = apiResponse(jsonEncode(changed), 200);
    await expectLater(api.page({}, null), throwsA(isA<ReaderFailure>()));
    changed['items'] = List.filled(readerPageSize + 1, page['items'][0]);
    result = apiResponse(jsonEncode(changed), 200);
    await expectLater(api.page({}, null), throwsA(isA<ReaderFailure>()));
  });

  test(
    'a build floor and rollback suppress evidence and explain access loss',
    () async {
      var result = http.Response(jsonEncode(details[id]), 200);
      final api = ReaderApi(origin, client: MockClient((_) async => result));
      addTearDown(api.close);
      await expectLater(
        api.detail(id),
        throwsA(
          isA<ReaderFailure>().having(
            (e) => e.message,
            'message',
            contains('server version could not be verified'),
          ),
        ),
      );
      result = apiResponse('{"minimum_build":3}', 426);
      await expectLater(
        api.detail(id),
        throwsA(
          isA<ReaderFailure>().having(
            (e) => e.message,
            'message',
            contains('Update the tracker'),
          ),
        ),
      );
      result = http.Response(
        jsonEncode(details[id]),
        200,
        headers: {...compatibleHeaders, 'x-tracker-environment': 'production'},
      );
      await expectLater(
        api.detail(id),
        throwsA(
          isA<ReaderFailure>().having(
            (e) => e.message,
            'message',
            contains('different release environment'),
          ),
        ),
      );
      result = apiResponse(jsonEncode(details[id]), 200);
      expect((await api.detail(id)).summary.id, id);
    },
  );

  test('only reviewed HTTPS public citation destinations are launchable', () {
    expect(
      safeCitationUrl('https://example.org/report'),
      Uri.parse('https://example.org/report'),
    );
    for (final url in [
      null,
      'http://example.org',
      'javascript:alert(1)',
      'https://user@example.org/report',
      'https://example.org/report?token=x',
      'https://example.org:443/report',
      'https://127.0.0.1/report',
      'https://host.internal/report',
      'https://example.org/#fragment',
    ]) {
      expect(safeCitationUrl(url), isNull, reason: '$url');
    }
  });
}

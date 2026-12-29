import 'package:flutter_test/flutter_test.dart';
import 'package:tracker_flutter/app/app_config.dart';

void main() {
  const origins = {
    'demo': 'https://demo-api.thehumanrecord.invalid',
    'staging': 'https://staging-api.thehumanrecord.invalid',
    'production': 'https://api.thehumanrecord.invalid',
  };

  test('each environment selects only its own default origin', () {
    for (final entry in origins.entries) {
      expect(AppConfig(environment: entry.key).apiOrigin, entry.value);
    }
  });

  test('rejects an origin registered to another environment', () {
    for (final entry in origins.entries) {
      for (final other in origins.keys.where((key) => key != entry.key)) {
        expect(
          () => AppConfig(environment: other, apiOriginOverride: entry.value),
          throwsAssertionError,
          reason: '${entry.key} origin in $other',
        );
      }
    }
  });

  test('permits loopback and emulator hosts only in demo builds', () {
    for (final origin in ['http://127.0.0.1:8000', 'http://10.0.2.2:8000']) {
      expect(
        AppConfig(environment: 'demo', apiOriginOverride: origin).apiOrigin,
        origin,
      );
      expect(
        () => AppConfig(environment: 'staging', apiOriginOverride: origin),
        throwsAssertionError,
      );
      expect(
        () => AppConfig(environment: 'production', apiOriginOverride: origin),
        throwsAssertionError,
      );
    }
  });

  test('rejects environment typos and origin variations', () {
    expect(() => AppConfig(environment: 'prod'), throwsAssertionError);
    expect(
      () => AppConfig(
        environment: 'demo',
        apiOriginOverride: '${origins['demo']}/v1',
      ),
      throwsAssertionError,
    );
    expect(
      () => AppConfig(
        environment: 'production',
        apiOriginOverride: 'http://the-human-record.onrender.com',
      ),
      throwsAssertionError,
    );
    expect(
      () => AppConfig(
        environment: 'production',
        apiOriginOverride: 'https://user:pass@the-human-record.onrender.com',
      ),
      throwsAssertionError,
    );
    expect(
      () => AppConfig(
        environment: 'production',
        apiOriginOverride: 'https://the-human-record.onrender.com/',
      ),
      throwsAssertionError,
    );
  });

  test('accepts provider-generated HTTPS origins without custom domain', () {
    const host = 'https://the-human-record.onrender.com';
    for (final env in origins.keys) {
      expect(
        AppConfig(environment: env, apiOriginOverride: host).apiOrigin,
        host,
      );
    }
  });
}

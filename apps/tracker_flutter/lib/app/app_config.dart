const _demoOrigin = 'https://demo-api.thehumanrecord.invalid';
const _stagingOrigin = 'https://staging-api.thehumanrecord.invalid';
const _productionOrigin = 'https://api.thehumanrecord.invalid';

bool _isApprovedHttpsOrigin(String value) {
  final uri = Uri.tryParse(value);
  if (uri == null ||
      uri.scheme != 'https' ||
      uri.host.isEmpty ||
      uri.userInfo.isNotEmpty ||
      uri.path.isNotEmpty ||
      uri.hasQuery ||
      uri.hasFragment ||
      value.endsWith('/')) {
    return false;
  }
  return true;
}

bool _isApprovedOverride(String environment, String override) {
  if (override.isEmpty) return true;
  if (override == _demoOrigin) return environment == 'demo';
  if (override == _stagingOrigin) return environment == 'staging';
  if (override == _productionOrigin) return environment == 'production';
  if (override == 'http://127.0.0.1:8000' ||
      override == 'http://10.0.2.2:8000') {
    return environment == 'demo';
  }
  // Reject placeholder .invalid origins belonging to another environment or
  // unconfigured builds, while permitting real provider-generated HTTPS origins.
  final uri = Uri.tryParse(override);
  if (uri == null || uri.host.endsWith('.invalid')) return false;
  return _isApprovedHttpsOrigin(override);
}

final buildConfig = const AppConfig._build(
  environment: String.fromEnvironment('APP_ENV', defaultValue: 'demo'),
  apiOriginOverride: String.fromEnvironment('API_ORIGIN'),
  androidAppLinkHost: String.fromEnvironment('ANDROID_APP_LINK_HOST'),
  iosAppLinkHost: String.fromEnvironment('IOS_APP_LINK_HOST'),
  useDemoFixture: bool.fromEnvironment('USE_DEMO_FIXTURE'),
)._validated();

final class AppConfig {
  AppConfig({
    required this.environment,
    this._apiOriginOverride = '',
    this.androidAppLinkHost = '',
    this.iosAppLinkHost = '',
    this.useDemoFixture = false,
  }) {
    _validated();
  }

  // Constant assertions reject mismatched known origins during compilation.
  const AppConfig._build({
    required this.environment,
    required String apiOriginOverride,
    required this.androidAppLinkHost,
    required this.iosAppLinkHost,
    this.useDemoFixture = false,
  }) : assert(
         environment == 'demo' ||
             environment == 'staging' ||
             environment == 'production',
         'APP_ENV must be demo, staging, or production.',
       ),
       assert(
         !useDemoFixture || environment == 'demo',
         'USE_DEMO_FIXTURE is allowed only when APP_ENV=demo.',
       ),
       assert(
         (apiOriginOverride != _demoOrigin || environment == 'demo') &&
             (apiOriginOverride != _stagingOrigin ||
                 environment == 'staging') &&
             (apiOriginOverride != _productionOrigin ||
                 environment == 'production') &&
             (apiOriginOverride != 'http://127.0.0.1:8000' ||
                 environment == 'demo') &&
             (apiOriginOverride != 'http://10.0.2.2:8000' ||
                 environment == 'demo'),
         'API_ORIGIN is not approved for APP_ENV.',
       ),
       _apiOriginOverride = apiOriginOverride;

  final String environment;
  final String androidAppLinkHost;
  final String iosAppLinkHost;
  final bool useDemoFixture;
  final String _apiOriginOverride;

  AppConfig _validated() {
    if (environment != 'demo' &&
        environment != 'staging' &&
        environment != 'production') {
      throw ArgumentError('APP_ENV must be demo, staging, or production.');
    }
    if (useDemoFixture && environment != 'demo') {
      throw ArgumentError(
        'USE_DEMO_FIXTURE is allowed only when APP_ENV=demo.',
      );
    }
    if (!_isApprovedOverride(environment, _apiOriginOverride)) {
      throw ArgumentError('API_ORIGIN is not approved for APP_ENV.');
    }
    return this;
  }

  String get apiOrigin {
    if (_apiOriginOverride.isNotEmpty) return _apiOriginOverride;
    return switch (environment) {
      'demo' => _demoOrigin,
      'staging' => _stagingOrigin,
      'production' => _productionOrigin,
      _ => throw StateError('Unknown app environment'),
    };
  }
}

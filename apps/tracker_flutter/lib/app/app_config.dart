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

final buildConfig = AppConfig(
  environment: String.fromEnvironment('APP_ENV', defaultValue: 'demo'),
  apiOriginOverride: String.fromEnvironment('API_ORIGIN'),
  androidAppLinkHost: String.fromEnvironment('ANDROID_APP_LINK_HOST'),
  iosAppLinkHost: String.fromEnvironment('IOS_APP_LINK_HOST'),
);

final class AppConfig {
  AppConfig({
    required this.environment,
    String apiOriginOverride = '',
    this.androidAppLinkHost = '',
    this.iosAppLinkHost = '',
  }) : assert(
         environment == 'demo' ||
             environment == 'staging' ||
             environment == 'production',
         'APP_ENV must be demo, staging, or production.',
       ),
       assert(
         _isApprovedOverride(environment, apiOriginOverride),
         'API_ORIGIN is not approved for APP_ENV.',
       ),
       _apiOriginOverride = apiOriginOverride;

  final String environment;
  final String androidAppLinkHost;
  final String iosAppLinkHost;
  final String _apiOriginOverride;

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

const _demoOrigin = 'https://demo-api.thehumanrecord.invalid';
const _stagingOrigin = 'https://staging-api.thehumanrecord.invalid';
const _productionOrigin = 'https://api.thehumanrecord.invalid';

const buildConfig = AppConfig(
  environment: String.fromEnvironment('APP_ENV', defaultValue: 'demo'),
  apiOriginOverride: String.fromEnvironment('API_ORIGIN'),
  androidAppLinkHost: String.fromEnvironment('ANDROID_APP_LINK_HOST'),
  iosAppLinkHost: String.fromEnvironment('IOS_APP_LINK_HOST'),
);

final class AppConfig {
  const AppConfig({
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
         apiOriginOverride == '' ||
             (environment == 'demo' &&
                 (apiOriginOverride == _demoOrigin ||
                     apiOriginOverride == 'http://127.0.0.1:8000' ||
                     apiOriginOverride == 'http://10.0.2.2:8000')) ||
             (environment == 'staging' &&
                 apiOriginOverride == _stagingOrigin) ||
             (environment == 'production' &&
                 apiOriginOverride == _productionOrigin),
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

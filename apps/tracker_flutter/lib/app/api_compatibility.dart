// Keep this build number in sync with pubspec.yaml.
const trackerBuild = '7';
const reviewPrefix = '/internal/v1';

Map<String, String> trackerHeaders(String environment) => {
  'X-Tracker-Build': trackerBuild,
  'X-Tracker-Environment': environment,
};

bool compatibleApi(Map<String, String> headers, String environment) =>
    headers['x-tracker-api-version'] == '1' &&
    headers['x-tracker-environment'] == environment;

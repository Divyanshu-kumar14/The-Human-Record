import 'dart:convert';

import 'package:http/http.dart' as http;
import 'package:reader_contract/reader_models.dart';

import '../../app/api_compatibility.dart';
import 'reader_data.dart';

final class ReaderApi implements ReaderSource {
  ReaderApi(
    this.origin, {
    http.Client? client,
    this.environment = 'demo',
    this.timeout = const Duration(seconds: 8),
  }) : _client = client ?? http.Client();

  final Uri origin;
  final String environment;
  final http.Client _client;
  final Duration timeout;

  Future<bool> correctionIntake() =>
      _get('/v1/corrections', (json) => json['enabled'] == true);

  Future<String> submitCorrection({
    required String publicId,
    required String description,
    required bool urgent,
    required String key,
  }) async {
    final request = http.Request('POST', origin.resolve('/v1/corrections'))
      ..followRedirects = false
      ..headers.addAll(trackerHeaders(environment))
      ..headers['Content-Type'] = 'application/json'
      ..headers['Idempotency-Key'] = key
      ..body = jsonEncode({
        'public_id': publicId,
        'description': description,
        'urgent': urgent,
      });
    try {
      final response = await _client
          .send(request)
          .then(http.Response.fromStream)
          .timeout(timeout);
      _checkCompatibility(response);
      switch (response.statusCode) {
        case 202:
          final json = jsonDecode(utf8.decode(response.bodyBytes)) as Map;
          final reference = json['reference'];
          if (reference is String &&
              RegExp(r'^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$')
                  .hasMatch(reference)) {
            return reference;
          }
        case 413:
        case 422:
          throw const ReaderFailure(
            'Check the record reference and description.',
          );
        case 409:
          throw const ReaderFailure(
            'This retry could not be confirmed. Contact the pilot team privately.',
          );
        case 429:
          throw const ReaderFailure(
            'Too many requests. Try again in a minute.',
          );
        case 503:
          throw const ReaderFailure(
            'Correction intake is currently unavailable.',
          );
      }
    } on ReaderFailure {
      rethrow;
    } catch (_) {
      // Leave the request key available for retry when confirmation is ambiguous.
    }
    throw const ReaderFailure(
      'Submission could not be confirmed. Check your connection and retry.',
    );
  }

  Future<T> _get<T>(
    String path,
    T Function(Map<String, Object?>) decode, {
    Map<String, String>? query,
  }) async {
    try {
      final request =
          http.Request(
              'GET',
              origin.resolve(path).replace(queryParameters: query),
            )
            ..followRedirects = false
            ..headers.addAll(trackerHeaders(environment))
            ..headers['Accept'] = 'application/json';
      final response = await _client
          .send(request)
          .then(http.Response.fromStream)
          .timeout(timeout);
      _checkCompatibility(response);
      if (response.statusCode == 401 || response.statusCode == 403) {
        throw ReaderFailure(
          environment == 'demo'
              ? 'Access expired or restricted. Reconnect to the private demo and retry.'
              : 'Access expired or restricted. Sign in or retry when access is restored.',
        );
      }
      if (response.bodyBytes.length > 1024 * 1024) {
        throw const FormatException('Response too large');
      }
      if (response.statusCode != 200 &&
          response.statusCode != 404 &&
          response.statusCode != 410) {
        throw const ReaderFailure(
          'Current evidence could not be loaded. Check the connection and retry.',
        );
      }
      final json =
          jsonDecode(utf8.decode(response.bodyBytes)) as Map<String, Object?>;
      if (response.statusCode != 200) {
        final error = ReaderError.fromJson(json);
        if (response.statusCode == 410 && error.code == ErrorCode.withdrawn ||
            response.statusCode == 404 && error.code == ErrorCode.notFound) {
          throw ReaderFailure('Record unavailable', code: error.code);
        }
        throw const FormatException('Unexpected reader error');
      }
      return decode(json);
    } on ReaderFailure {
      rethrow;
    } on FormatException {
      throw const ReaderFailure(
        'The current response could not be understood. Update the app or retry.',
      );
    } on TypeError {
      throw const ReaderFailure(
        'The current response could not be understood. Update the app or retry.',
      );
    } catch (_) {
      throw const ReaderFailure(
        'Current evidence could not be loaded. Check the connection and retry.',
      );
    }
  }

  void _checkCompatibility(http.Response response) {
    if (response.statusCode == 426) {
      throw const ReaderFailure(
        'Update the tracker to access current records.',
      );
    }
    final serverEnvironment = response.headers['x-tracker-environment'];
    if (serverEnvironment != null && serverEnvironment != environment) {
      throw const ReaderFailure(
        'This server belongs to a different release environment.',
      );
    }
    if ((response.statusCode == 200 ||
            response.statusCode == 202 ||
            response.statusCode == 404 ||
            response.statusCode == 410) &&
        !compatibleApi(response.headers, environment)) {
      throw const ReaderFailure(
        'The server version could not be verified. Check for an update.',
      );
    }
  }

  @override
  Future<IncidentPage> page(Map<String, String> filters, String? cursor) =>
      _get('/v1/incidents', (json) {
        final page = IncidentPage.fromJson(json);
        final ids = page.items.map((item) => item.id).toSet();
        if (page.items.length > readerPageSize ||
            ids.length != page.items.length ||
            ids.any((id) => !isPublicId(id)) ||
            (page.nextCursor != null &&
                (!RegExp(r'^[A-Za-z0-9_-]{1,256}$')
                        .hasMatch(page.nextCursor!) ||
                    page.nextCursor == cursor))) {
          throw const FormatException('Invalid page');
        }
        return page;
      }, query: {...filters, 'limit': '$readerPageSize', 'cursor': ?cursor});

  @override
  Future<IncidentDetail> detail(String id) async {
    if (!isPublicId(id)) {
      throw const ReaderFailure('Record unavailable', code: ErrorCode.notFound);
    }
    return _get('/v1/incidents/$id', (json) {
      final detail = IncidentDetail.fromJson(json);
      if (detail.summary.id != id) {
        throw const FormatException('Mismatched public ID');
      }
      return detail;
    });
  }

  @override
  Future<Methodology> methodology() =>
      _get('/v1/methodology', Methodology.fromJson);

  @override
  void close() => _client.close();
}

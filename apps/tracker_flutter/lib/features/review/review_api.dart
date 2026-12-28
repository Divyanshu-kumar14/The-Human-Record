import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;

import '../../app/api_compatibility.dart';

typedef ReviewObject = Map<String, dynamic>;

ReviewObject object(Object? value) => Map<String, dynamic>.from(value as Map);
List<ReviewObject> records(Object? value) =>
    (value as List? ?? []).map(object).toList(growable: false);

class ReviewFailure implements Exception {
  const ReviewFailure(this.status, this.code);
  final int status;
  final String code;
  bool get unauthorized => status == 401 || status == 403;
  bool get incompatible =>
      status == 426 || code == 'client_environment_mismatch';
  bool get ambiguous => status == 0 || status >= 500;
}

class ReviewDetail {
  ReviewDetail(this.data)
    : claim = object(data['claim']),
      refs = object(data['refs']),
      preview = object(data['preview']),
      review = object(data['review']);

  final ReviewObject data;
  final ReviewObject claim;
  final ReviewObject refs;
  final ReviewObject preview;
  final ReviewObject review;

  String get id => claim['claim_id'] as String;
  int get revision => claim['revision'] as int;
  String get inputHash => data['input_hash'] as String;
  String get previewHash => data['preview_hash'] as String;
  List<String> get blockers => List<String>.from(data['blockers'] as List);
  bool get requiresSecond => data['requires_second'] == true;
  ReviewObject? get incident =>
      refs['incident'] == null ? null : object(refs['incident']);
  List<ReviewObject> get evidence => records(refs['evidence']);
  List<ReviewObject> get members => records(refs['members']);
  List<ReviewObject> get suggestions => records(data['matches']);
  List<ReviewObject> get flags => records(refs['flags']);
  bool sameInputs(ReviewDetail other) =>
      revision == other.revision &&
      inputHash == other.inputHash &&
      previewHash == other.previewHash;
  ReviewObject versioned(ReviewObject fields) => {
    'revision': revision,
    'input_hash': inputHash,
    'preview_hash': previewHash,
    ...fields,
  };
}

class ReviewApi {
  ReviewApi(
    this.origin, {
    http.Client? client,
    this.environment = 'demo',
    this.timeout = const Duration(seconds: 15),
  }) : _client = client ?? http.Client();

  final Uri origin;
  final String environment;
  final http.Client _client;
  final Duration timeout;

  Future<ReviewObject> _request(
    String method,
    String path, {
    ReviewObject? body,
    String? key,
  }) async {
    if (origin.scheme != 'https' || !path.startsWith('/')) {
      throw const ReviewFailure(503, 'secure_workspace_required');
    }
    final request = http.Request(method, origin.resolve(path))
      ..followRedirects = false
      ..headers.addAll(trackerHeaders(environment))
      ..headers['X-Review-Workspace'] = '1'
      ..headers['Accept'] = 'application/json';
    if (body != null) {
      request.headers['Content-Type'] = 'application/json';
      request.body = jsonEncode(body);
    }
    if (key != null) request.headers['Idempotency-Key'] = key;
    try {
      final response = await _client
          .send(request)
          .then(http.Response.fromStream)
          .timeout(timeout);
      if (path.startsWith('$reviewPrefix/')) {
        final serverEnvironment = response.headers['x-tracker-environment'];
        if (serverEnvironment != null && serverEnvironment != environment) {
          throw const ReviewFailure(409, 'client_environment_mismatch');
        }
        if (response.statusCode == 426 ||
            ((response.statusCode < 300 || response.statusCode == 404) &&
                !compatibleApi(response.headers, environment))) {
          throw const ReviewFailure(426, 'client_update_required');
        }
      }
      if (response.statusCode == 204) return {};
      ReviewObject result;
      try {
        result = object(jsonDecode(utf8.decode(response.bodyBytes)));
      } catch (_) {
        throw ReviewFailure(
          response.statusCode >= 400 ? response.statusCode : 0,
          'invalid_response',
        );
      }
      if (response.statusCode != 200) {
        throw ReviewFailure(
          response.statusCode,
          result['detail'] is String
              ? result['detail'] as String
              : 'request_failed',
        );
      }
      return result;
    } on ReviewFailure {
      rethrow;
    } catch (_) {
      throw const ReviewFailure(0, 'connection_interrupted');
    }
  }

  Future<ReviewObject> session() =>
      _request('GET', '$reviewPrefix/review-session');
  Future<ReviewObject> queue([ReviewObject? cursor]) => _request(
    'GET',
    Uri(
      path: '$reviewPrefix/reviews',
      queryParameters: cursor?.map(
        (key, value) => MapEntry(key, value.toString()),
      ),
    ).toString(),
  );
  Future<ReviewDetail> detail(String id) async =>
      ReviewDetail(await _request('GET', '$reviewPrefix/reviews/$id'));
  Future<ReviewObject> sourceHealth([String? after]) => _request(
    'GET',
    Uri(
      path: '$reviewPrefix/source-health',
      queryParameters: {'after': ?after},
    ).toString(),
  );
  Future<ReviewObject> sourceFollowups([int? after]) => _request(
    'GET',
    Uri(
      path: '$reviewPrefix/source-followups',
      queryParameters: {if (after != null) 'after': '$after'},
    ).toString(),
  );
  Future<ReviewObject> sourceClaims(int job, [ReviewObject? cursor]) =>
      _request(
        'GET',
        Uri(
          path: '$reviewPrefix/source-followups/$job/claims',
          queryParameters: {
            if (cursor != null) ...{
              'after_claim': '${cursor['claim_id']}',
              'after_revision': '${cursor['claim_revision']}',
              'after_version': '${cursor['version_id']}',
            },
          },
        ).toString(),
      );
  Future<ReviewObject> write(String path, ReviewObject body, String key) =>
      _request('POST', '$reviewPrefix$path', body: body, key: key);
  Future<ReviewObject> receipt(String key) =>
      _request('GET', '$reviewPrefix/receipts/$key');
  Future<void> logout() async {
    await _request('POST', '/review-auth/logout');
  }

  void close() => _client.close();
}

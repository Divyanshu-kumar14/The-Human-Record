import 'dart:convert';

import 'package:reader_contract/reader_demo_fixture.dart';
import 'package:reader_contract/reader_models.dart';

typedef ReaderLoader = Future<ReaderData> Function();

final class ReaderData {
  const ReaderData({
    required this.pages,
    required this.details,
    required this.withdrawn,
    required this.methodology,
  });

  final List<IncidentPage> pages;
  final Map<String, IncidentDetail> details;
  final Map<String, ReaderError> withdrawn;
  final Methodology methodology;
}

Future<ReaderData> loadDemoReader() async {
  final json = jsonDecode(readerDemoFixture) as Map<String, Object?>;
  final details = json['details'] as Map<String, Object?>;
  final withdrawn = json['withdrawn'] as Map<String, Object?>;
  return ReaderData(
    pages: (json['pages'] as List)
        .map((value) {
          return IncidentPage.fromJson(value as Map<String, Object?>);
        })
        .toList(growable: false),
    details: details.map((key, value) {
      return MapEntry(
        key,
        IncidentDetail.fromJson(value as Map<String, Object?>),
      );
    }),
    withdrawn: withdrawn.map((key, value) {
      return MapEntry(key, ReaderError.fromJson(value as Map<String, Object?>));
    }),
    methodology: Methodology.fromJson(
      json['methodology'] as Map<String, Object?>,
    ),
  );
}

/// Reader requests use only the sanitized public contract.
abstract interface class ReaderSource {
  Future<IncidentPage> page(Map<String, String> filters, String? cursor);
  Future<IncidentDetail> detail(String id);
  Future<Methodology> methodology();
  void close();
}

final class ReaderFailure implements Exception {
  const ReaderFailure(this.message, {this.code});
  final String message;
  final ErrorCode? code;
}

final _publicIdPattern = RegExp(r'^r_[a-z0-9]{16}$');
bool isPublicId(String value) =>
    value.length == 18 && _publicIdPattern.hasMatch(value);
const readerPageSize = 20;

// Only explicit fixture injection uses this adapter.
final class FixtureReader implements ReaderSource {
  FixtureReader(this.load);
  final ReaderLoader load;

  @override
  Future<IncidentPage> page(Map<String, String> filters, String? cursor) async {
    final data = await load();
    final pages = data.pages;
    if (filters.isEmpty) {
      final index = cursor == null
          ? 0
          : pages.indexWhere((page) => page.nextCursor == cursor) + 1;
      if (index < pages.length) return pages[index];
    }
    final items = [
      for (final page in pages)
        for (final record in page.items)
          if (_matches(record, filters)) record,
    ];
    return IncidentPage(
      items: items.take(readerPageSize).toList(),
      nextCursor: null,
      methodologyVersion: data.methodology.version,
    );
  }

  bool _matches(IncidentSummary record, Map<String, String> filters) {
    final query = filters['q']?.toLowerCase();
    final from = filters['from'];
    final to = filters['to'];
    final start = record.eventPeriod.start;
    final end = record.eventPeriod.end ?? start;
    return (query == null ||
            '${record.title} ${record.region ?? ''}'.toLowerCase().contains(
              query,
            )) &&
        (filters['region'] == null || record.region == filters['region']) &&
        (filters['harm_type'] == null ||
            record.harmTypes.any((v) => v.wireValue == filters['harm_type'])) &&
        (filters['support'] == null ||
            record.supportLabels.any(
              (v) => v.wireValue == filters['support'],
            )) &&
        (filters['contention'] == null ||
            record.contentionLabels.any(
              (v) => v.wireValue == filters['contention'],
            )) &&
        (from == null || end != null && end.compareTo(from) >= 0) &&
        (to == null || start != null && start.compareTo(to) <= 0);
  }

  @override
  Future<IncidentDetail> detail(String id) async {
    final data = await load();
    if (data.withdrawn.containsKey(id)) {
      throw const ReaderFailure('Record withdrawn', code: ErrorCode.withdrawn);
    }
    return data.details[id] ??
        (throw const ReaderFailure(
          'Record unavailable',
          code: ErrorCode.notFound,
        ));
  }

  @override
  Future<Methodology> methodology() async => (await load()).methodology;

  @override
  void close() {}
}

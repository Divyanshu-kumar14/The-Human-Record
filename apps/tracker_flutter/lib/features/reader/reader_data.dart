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

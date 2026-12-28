import 'package:material_ui/material_ui.dart';

import 'review_api.dart';

String label(Object? value) =>
    value?.toString().replaceAll('_', ' ') ?? 'Unknown';

const editFields = <String, List<String>>{
  'harm_type': ['killed', 'injured', 'missing', 'displaced', 'other'],
  'population': ['civilian', 'non_civilian', 'mixed', 'unspecified'],
  'population_detail': [],
  'scope': ['incident', 'aggregate', 'contextual', 'out_of_scope'],
  'scope_detail': [],
  'value_kind': [
    'exact',
    'range',
    'lower_bound',
    'upper_bound',
    'approximate',
    'unquantified',
    'none_reported',
    'not_reported',
  ],
  'lower_bound': [],
  'upper_bound': [],
  'approximate_value': [],
  'comparator': ['', 'gte', 'gt', 'lte', 'lt'],
  'qualifier': [],
  'original_expression': [],
  'event_start': [],
  'event_end': [],
  'event_date_precision': ['day', 'range', 'approximate', 'unknown'],
  'event_date_note': [],
  'period_start': [],
  'period_end': [],
  'coarse_region': [],
};

ReviewObject parseChanges(Map<String, String> draft) {
  final result = <String, dynamic>{};
  for (final entry in draft.entries) {
    final value = entry.value.trim();
    if (value.isEmpty) {
      result[entry.key] = null;
    } else if (const [
      'lower_bound',
      'upper_bound',
      'approximate_value',
    ].contains(entry.key)) {
      final count = int.tryParse(value);
      if (count == null ||
          count < 0 ||
          count > 9007199254740991 ||
          !RegExp(r'^\d+$').hasMatch(value)) {
        throw const FormatException(
          'Enter a whole non-negative count within the browser’s exact integer range.',
        );
      }
      result[entry.key] = count;
    } else if (const [
      'event_start',
      'event_end',
      'period_start',
      'period_end',
    ].contains(entry.key)) {
      final date = DateTime.tryParse(value);
      if (date == null ||
          !RegExp(r'^\d{4}-\d{2}-\d{2}$').hasMatch(value) ||
          date.toIso8601String().substring(0, 10) != value) {
        throw const FormatException('Enter a valid date as YYYY-MM-DD.');
      }
      result[entry.key] = value;
    } else {
      result[entry.key] = value;
    }
  }
  return result;
}

class ClaimEditor extends StatelessWidget {
  const ClaimEditor({
    required this.detail,
    required this.draft,
    required this.change,
    required this.enabled,
    super.key,
  });
  final ReviewDetail detail;
  final Map<String, String> draft;
  final void Function(String, String) change;
  final bool enabled;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      for (final entry in editFields.entries)
        Padding(
          padding: const EdgeInsets.only(bottom: 12),
          child: entry.value.isEmpty
              ? TextFormField(
                  key: ValueKey('${detail.inputHash}-${entry.key}'),
                  initialValue:
                      draft[entry.key] ??
                      detail.claim[entry.key]?.toString() ??
                      '',
                  decoration: InputDecoration(
                    labelText: label(entry.key),
                    border: const OutlineInputBorder(),
                  ),
                  enabled: enabled,
                  maxLength: 240,
                  onChanged: (value) => change(entry.key, value),
                )
              : DropdownButtonFormField<String>(
                  key: ValueKey('${detail.inputHash}-${entry.key}'),
                  initialValue:
                      draft[entry.key] ??
                      detail.claim[entry.key]?.toString() ??
                      (entry.value.contains('') ? '' : null),
                  decoration: InputDecoration(
                    labelText: label(entry.key),
                    border: const OutlineInputBorder(),
                  ),
                  isExpanded: true,
                  items: [
                    for (final value in entry.value)
                      DropdownMenuItem(
                        value: value,
                        child: Text(value.isEmpty ? 'Unknown' : label(value)),
                      ),
                  ],
                  onChanged: enabled
                      ? (value) {
                          if (value != null) change(entry.key, value);
                        }
                      : null,
                ),
        ),
    ],
  );
}

class Fields extends StatelessWidget {
  const Fields(this.values, {this.exact = false, super.key});
  final ReviewObject values;
  final bool exact;

  @override
  Widget build(BuildContext context) => Column(
    crossAxisAlignment: CrossAxisAlignment.stretch,
    children: [
      for (final entry in values.entries)
        Padding(
          padding: const EdgeInsets.only(bottom: 8),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                label(entry.key),
                style: Theme.of(context).textTheme.labelMedium,
              ),
              if (entry.value is List)
                for (final item in entry.value as List)
                  if (item is Map)
                    Fields(object(item), exact: exact)
                  else
                    SelectableText(
                      exact ? item?.toString() ?? 'null' : label(item),
                    )
              else if (entry.value is Map)
                Fields(object(entry.value), exact: exact)
              else
                SelectableText(
                  exact
                      ? entry.value?.toString() ?? 'null'
                      : label(entry.value),
                ),
            ],
          ),
        ),
    ],
  );
}

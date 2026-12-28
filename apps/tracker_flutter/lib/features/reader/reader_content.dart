import 'package:material_ui/material_ui.dart';
import 'package:reader_contract/reader_models.dart';

String harmLabel(HarmType value) => switch (value) {
  HarmType.killed => 'Deaths',
  HarmType.injured => 'Injuries',
  HarmType.missing => 'Missing people',
  HarmType.displaced => 'Displacement',
  HarmType.other => 'Other harm',
};

String supportLabel(Support value) => switch (value) {
  Support.singleOrigin => 'Single origin',
  Support.independentlyCorroborated => 'Independently corroborated',
  Support.insufficientEvidence => 'Insufficient evidence',
  Support.notAssessed => 'Support unassessed',
};

String contentionLabel(Contention value) => switch (value) {
  Contention.noConflictIdentified => 'No conflict identified',
  Contention.disputed => 'Disputed',
  Contention.incomparable => 'Incomparable',
};

String periodLabel(EventPeriod period) => switch (period.precision) {
  DatePrecision.day => period.start!,
  DatePrecision.range => '${period.start} to ${period.end}',
  DatePrecision.approximate =>
    period.end == null
        ? 'Around ${period.start}'
        : 'Approximately ${period.start} to ${period.end}',
  DatePrecision.unknown => 'Date unknown',
};

String quantityLabel(Quantity quantity) => switch (quantity.kind) {
  QuantityKind.exact => '${quantity.lower} people',
  QuantityKind.lowerBound =>
    '${quantity.comparator == Comparator.gt ? 'More than' : 'At least'} ${quantity.lower} people',
  QuantityKind.upperBound =>
    '${quantity.comparator == Comparator.lt ? 'Fewer than' : 'Up to'} ${quantity.upper} people',
  QuantityKind.range => '${quantity.lower} to ${quantity.upper} people',
  QuantityKind.approximate => 'About ${quantity.approximate} people',
  QuantityKind.unquantified => 'Count unquantified',
  QuantityKind.noneReported => 'None reported',
  QuantityKind.notReported => 'Count not reported',
};

String _populationLabel(Population value) => switch (value) {
  Population.civilian => 'Civilians',
  Population.nonCivilian => 'Non-civilians',
  Population.mixed => 'Mixed population',
  Population.unspecified => 'Population unspecified',
};

String _scopeLabel(Scope value) => switch (value) {
  Scope.incident => 'Incident account',
  Scope.aggregate => 'Aggregate account',
  Scope.contextual => 'Contextual account',
};

String _attributionLabel(AttributionStatus value) => switch (value) {
  AttributionStatus.alleged => 'Alleged',
  AttributionStatus.independentlyCorroborated => 'Independently corroborated',
  AttributionStatus.disputed => 'Disputed',
  AttributionStatus.insufficientEvidence => 'Insufficient evidence',
};

class ReaderScrollPage extends StatelessWidget {
  const ReaderScrollPage({
    required this.title,
    required this.children,
    this.beforeTitle,
    this.storageKey,
    super.key,
  });

  final String title;
  final List<Widget> children;
  final Widget? beforeTitle;
  final String? storageKey;

  @override
  Widget build(BuildContext context) => SingleChildScrollView(
    key: storageKey == null ? null : PageStorageKey<String>(storageKey!),
    padding: const EdgeInsets.all(20),
    child: Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 720),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            ?beforeTitle,
            Semantics(
              header: true,
              child: Text(
                title,
                style: Theme.of(context).textTheme.headlineMedium,
              ),
            ),
            const SizedBox(height: 12),
            ...children,
          ],
        ),
      ),
    ),
  );
}

Widget _heading(BuildContext context, String text) => Padding(
  padding: const EdgeInsets.only(top: 20, bottom: 8),
  child: Semantics(
    header: true,
    child: Text(text, style: Theme.of(context).textTheme.titleLarge),
  ),
);

class IncidentContent extends StatelessWidget {
  const IncidentContent({
    required this.detail,
    required this.openCorrections,
    this.back,
    super.key,
  });

  final IncidentDetail detail;
  final VoidCallback openCorrections;
  final Widget? back;

  @override
  Widget build(BuildContext context) {
    final summary = detail.summary;
    final citationLabels = {
      for (final citation in detail.citations) citation.id: citation.label,
    };
    String sources(List<String> ids) =>
        ids.map((id) => citationLabels[id] ?? id).join(' · ');

    return ReaderScrollPage(
      storageKey: 'detail-${summary.id}',
      beforeTitle: back,
      title: summary.title,
      children: [
        Text(
          '${summary.region ?? 'Area unknown'} · ${periodLabel(summary.eventPeriod)}',
        ),
        const SizedBox(height: 8),
        Text(detail.description),
        _heading(context, 'What sources report'),
        for (final account in detail.accounts)
          Card(
            margin: const EdgeInsets.only(bottom: 8),
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    harmLabel(account.harmType),
                    style: Theme.of(context).textTheme.titleMedium,
                  ),
                  Text(quantityLabel(account.reported)),
                  if (account.reported.qualifier case final qualifier?)
                    Text(qualifier),
                  Text(
                    '${_populationLabel(account.population)} · ${_scopeLabel(account.scope)}',
                  ),
                  Text(
                    'Reporting period · ${periodLabel(account.reportingPeriod)}',
                  ),
                  Text(
                    '${supportLabel(account.support)} · ${contentionLabel(account.contention)}',
                  ),
                  const SizedBox(height: 8),
                  Text(account.explanation),
                  Text('Sources · ${sources(account.citationIds)}'),
                  Text('Reviewed ${account.reviewedOn}'),
                ],
              ),
            ),
          ),
        if (detail.attributions.isNotEmpty) ...[
          _heading(context, 'Attribution'),
          for (final attribution in detail.attributions)
            Text(
              '${_attributionLabel(attribution.status)} · ${attribution.label}\n'
              'Sources · ${sources(attribution.citationIds)}',
            ),
        ],
        _heading(context, 'Sources and versions'),
        for (final citation in detail.citations)
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Text(
              '${citation.label}\n${citation.publisher} · ${citation.versionRef}'
              '${citation.publishedOn == null ? '' : ' · ${citation.publishedOn}'}',
            ),
          ),
        _heading(context, 'Revision history'),
        for (final revision in detail.history)
          Text(
            'Revision ${revision.revision} · ${revision.publishedOn}\n${revision.note}',
          ),
        const SizedBox(height: 12),
        Text('Record ${summary.id} · Revision ${detail.revision}'),
        Text('Methodology ${detail.methodologyVersion}'),
        Align(
          alignment: AlignmentDirectional.centerStart,
          child: TextButton(
            onPressed: openCorrections,
            child: const Text('About corrections'),
          ),
        ),
      ],
    );
  }
}

class MethodologyContent extends StatelessWidget {
  const MethodologyContent({required this.methodology, super.key});

  final Methodology? methodology;

  @override
  Widget build(BuildContext context) {
    final version = methodology;
    return ReaderScrollPage(
      storageKey: 'methodology',
      title: 'Methodology',
      children: [
        Text(
          version == null
              ? 'The current methodology version is unavailable.'
              : 'Version ${version.version}',
        ),
        for (final (label, value) in [
          ('Coverage', version?.coverage),
          ('Inclusion', version?.inclusion),
          ('Source independence', version?.independence),
          ('Limitations', version?.limitations),
          ('Updates', version?.updates),
        ])
          if (value != null) ...[_heading(context, label), Text(value)],
      ],
    );
  }
}

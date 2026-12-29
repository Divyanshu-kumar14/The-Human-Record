import 'package:material_ui/material_ui.dart';
import 'package:reader_contract/reader_models.dart';
import 'package:url_launcher/url_launcher.dart';

Uri? safeCitationUrl(String? value) {
  if (value == null ||
      value.length > 512 ||
      !RegExp(
        r'^https://(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?!(?:local|localhost|internal|invalid|test)(?:/|$))[a-z]{2,63}(?:/[A-Za-z0-9._~/-]*)?$',
      ).hasMatch(value)) {
    return null;
  }
  final uri = Uri.tryParse(value);
  return uri != null && uri.toString() == value ? uri : null;
}

Future<void> _openCitation(BuildContext context, Uri uri) async {
  try {
    if (await launchUrl(uri, mode: LaunchMode.externalApplication)) return;
  } catch (_) {
    // Show a neutral failure if there is no browser or opening is blocked.
  }
  if (context.mounted) {
    ScaffoldMessenger.of(context).showSnackBar(
      const SnackBar(content: Text('Unable to open the source link.')),
    );
  }
}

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
    this.controller,
    super.key,
  });

  final String title;
  final List<Widget> children;
  final Widget? beforeTitle;
  final String? storageKey;
  final ScrollController? controller;

  @override
  Widget build(BuildContext context) => SingleChildScrollView(
    controller: controller,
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
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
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
          style: theme.textTheme.labelLarge?.copyWith(color: colors.primary),
        ),
        const SizedBox(height: 12),
        Text(detail.description, style: theme.textTheme.bodyLarge),
        _heading(context, 'What sources report'),
        for (final account in detail.accounts)
          Card.outlined(
            color: colors.surface,
            margin: const EdgeInsets.only(bottom: 12),
            child: Padding(
              padding: const EdgeInsets.all(18),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    harmLabel(account.harmType),
                    style: theme.textTheme.labelLarge?.copyWith(
                      color: colors.primary,
                    ),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    quantityLabel(account.reported),
                    style: theme.textTheme.titleLarge,
                  ),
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
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${citation.label}\n${citation.publisher} · ${citation.versionRef}'
                  '${citation.publishedOn == null ? '' : ' · ${citation.publishedOn}'}',
                ),
                if (safeCitationUrl(citation.publicUrl) case final uri?)
                  TextButton(
                    onPressed: () => _openCitation(context, uri),
                    child: Text('Open source · ${uri.host}'),
                  ),
              ],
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
  const MethodologyContent({
    required this.methodology,
    required this.current,
    required this.retry,
    super.key,
  });

  final Methodology? methodology;
  final bool current;
  final VoidCallback retry;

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
              : current
              ? 'Version ${version.version}'
              : 'Previously loaded version ${version.version} · Current version unconfirmed',
        ),
        if (!current) ...[
          const Text(
            'Reports describe source estimates separately. Coverage is incomplete and counts may be uncertain. Current evidence and revisions require a connection.',
          ),
          Align(
            alignment: AlignmentDirectional.centerStart,
            child: TextButton(
              onPressed: retry,
              child: const Text('Refresh methodology'),
            ),
          ),
        ],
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

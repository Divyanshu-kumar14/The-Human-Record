import 'package:material_ui/material_ui.dart';

import 'review_api.dart';

class SourceHealthDialog extends StatefulWidget {
  const SourceHealthDialog({required this.api, super.key});

  final ReviewApi api;

  @override
  State<SourceHealthDialog> createState() => _SourceHealthDialogState();
}

class _SourceHealthDialogState extends State<SourceHealthDialog> {
  late Future<ReviewObject> _page;
  bool _followups = false;
  int? _job;

  @override
  void initState() {
    super.initState();
    _page = widget.api.sourceHealth();
  }

  void _load({bool followups = false, int? job, Object? next}) {
    setState(() {
      _followups = followups;
      _job = job;
      _page = switch (job) {
        final int id => widget.api.sourceClaims(
          id,
          next == null ? null : object(next),
        ),
        null when followups => widget.api.sourceFollowups(next as int?),
        null => widget.api.sourceHealth(next as String?),
      };
    });
  }

  Widget _row(ReviewObject row) {
    if (_job != null) {
      return ListTile(
        title: Text('${row['claim_id']} · r${row['claim_revision']}'),
        subtitle: Text(
          'Evidence ${row['version_id']}\nLatest revision ${row['latest_revision']}',
        ),
      );
    }
    if (_followups) {
      return ListTile(
        title: Text('${row['reason']} · ${row['source_id']}'),
        subtitle: Text(
          'Owner: ${row['owner']} · ${row['affected_links']} affected evidence links',
        ),
        trailing: const Icon(Icons.chevron_right),
        onTap: () => _load(job: row['job_id'] as int),
      );
    }
    return ListTile(
      title: Text('${row['organization']} · ${row['state']}'),
      subtitle: Text(
        'Owner: ${row['owner']} · ${row['source_id']}\n'
        '${row['documents']} documents · ${row['captured_versions']} versions\n'
        '${row['monitored_documents']} monitored · ${row['unavailable_documents']} unavailable\n'
        '${row['unchecked_or_unhealthy_documents']} unchecked or unhealthy · '
        '${row['unmonitored_public_links']} unmonitored public links\n'
        'Feed: ${row['feed_health'] ?? 'Unmeasured'} · ${row['pending_followups']} follow-ups\n'
        'Policy: ${row['policy_version']} · retention: ${row['retention_days'] ?? 'Unknown'} days\n'
        'Permission expiry: ${row['permission_expires_at'] ?? 'Unspecified'}',
      ),
    );
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Source health and follow-up'),
    scrollable: true,
    content: SizedBox(
      width: 560,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            children: [
              TextButton(
                onPressed: () => _load(),
                child: const Text('Sources'),
              ),
              TextButton(
                onPressed: () => _load(followups: true),
                child: const Text('Follow-ups'),
              ),
            ],
          ),
          if (_job != null) const Text('Affected claim revisions'),
          FutureBuilder<ReviewObject>(
            future: _page,
            builder: (context, snapshot) {
              if (snapshot.connectionState != ConnectionState.done) {
                return const LinearProgressIndicator();
              }
              if (snapshot.hasError || !snapshot.hasData) {
                return const Text('Source data unavailable. Retry online.');
              }
              final page = snapshot.data!;
              final rows = records(page['items']);
              return Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (page['coverage'] != null) Text('${page['coverage']}'),
                  if (rows.isEmpty) const Text('No matching records.'),
                  for (final row in rows) _row(row),
                  if (page['next'] != null)
                    OutlinedButton(
                      onPressed: () => _load(
                        followups: _followups,
                        job: _job,
                        next: page['next'],
                      ),
                      child: const Text('Next page'),
                    ),
                ],
              );
            },
          ),
        ],
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.of(context).pop(),
        child: const Text('Close'),
      ),
    ],
  );
}

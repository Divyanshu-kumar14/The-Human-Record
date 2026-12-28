import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../../app/request_key.dart';
import 'browser.dart';
import 'review_api.dart';
import 'review_editor.dart';
import 'source_health.dart';

class ReviewWorkspace extends StatefulWidget {
  const ReviewWorkspace({
    required this.api,
    required this.exit,
    required this.registerLeave,
    this.signIn = beginSignIn,
    super.key,
  });

  final ReviewApi api;
  final VoidCallback exit;
  final ValueChanged<Future<bool> Function()?> registerLeave;
  final VoidCallback signIn;

  @override
  State<ReviewWorkspace> createState() => _ReviewWorkspaceState();
}

class _ReviewWorkspaceState extends State<ReviewWorkspace>
    with WidgetsBindingObserver {
  final _draft = <String, String>{};
  List<List<String>>? _links;
  List<ReviewObject> _items = [];
  ReviewObject? _cursor;
  ReviewDetail? _detail;
  String? _actor;
  List<String> _roles = [];
  String? _message;
  String? _pending;
  bool _pendingEdit = false;
  bool _ready = false;
  bool _busy = false;
  bool _dialog = false;
  BuildContext? _dialogContext;
  bool _signInRequired = false;
  bool _stale = false;
  int _tab = 0;
  int _epoch = 0;
  late final ReviewBrowser _browser;
  late final Timer _timer;

  bool get _dirty => _draft.isNotEmpty || _links != null;
  bool get _canWrite => _ready && !_busy && !_stale && _pending == null;
  bool get _canDecide => _canWrite && !_dirty;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    widget.registerLeave(_allowLeave);
    _browser = ReviewBrowser(
      dirty: () => _dirty || _pending != null,
      online: _connectivity,
    );
    _timer = Timer.periodic(const Duration(seconds: 30), (_) {
      if (!_busy && !_signInRequired) {
        if (_dialog) {
          unawaited(_verifySession());
        } else {
          unawaited(_refresh(background: true));
        }
      }
    });
    unawaited(_refresh());
  }

  @override
  void dispose() {
    widget.registerLeave(null);
    WidgetsBinding.instance.removeObserver(this);
    _timer.cancel();
    _browser.dispose();
    widget.api.close();
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.hidden ||
        state == AppLifecycleState.paused) {
      _suspend('Workspace suspended. Reconnect to verify the session.');
    } else if (state == AppLifecycleState.resumed) {
      unawaited(_refresh());
    }
  }

  void _connectivity(bool online) {
    if (online) {
      unawaited(_refresh());
    } else {
      _suspend('Connection lost. Review actions are locked.');
    }
  }

  void _suspend(String message) {
    if (!mounted) return;
    _dismissDialog();
    setState(() {
      _epoch++;
      _ready = false;
      _busy = false;
      _message = message;
    });
  }

  void _discard() {
    _draft.clear();
    _links = null;
    _stale = false;
  }

  void _failure(Object error) {
    if (!mounted) return;
    _dismissDialog();
    final failure = error is ReviewFailure
        ? error
        : const ReviewFailure(0, 'response_unavailable');
    setState(() {
      _busy = false;
      if (failure.unauthorized || failure.incompatible) {
        _ready = false;
        _signInRequired = failure.unauthorized;
        _actor = null;
        _roles = [];
        _detail = null;
        _items = [];
        _cursor = null;
        _pending = null;
        _discard();
        _message = failure.unauthorized
            ? 'Your reviewer session is no longer authorized. Sign in again.'
            : failure.code == 'client_environment_mismatch'
            ? 'This server belongs to a different release environment.'
            : 'Update the tracker and verify server compatibility to resume review.';
      } else {
        _ready = false;
        _message = 'Verification required · ${label(failure.code)}';
      }
    });
  }

  Future<void> _refresh({
    String? select,
    bool more = false,
    bool background = false,
  }) async {
    if (_busy || !mounted) return;
    final epoch = ++_epoch;
    setState(() {
      _busy = true;
      if (!background) _ready = false;
    });
    try {
      final session = await widget.api.session();
      if (!mounted || epoch != _epoch) return;
      final actor = session['actor_id'] as String;
      if (_actor != null && _actor != actor) {
        setState(() {
          _ready = false;
          _discard();
          _detail = null;
          _items = [];
          _pending = null;
        });
      }
      final page = await widget.api.queue(more ? _cursor : null);
      final id = select ?? _detail?.id;
      final detail = id == null ? null : await widget.api.detail(id);
      if (!mounted || epoch != _epoch) return;
      setState(() {
        if (_dirty &&
            _detail != null &&
            detail != null &&
            !_detail!.sameInputs(detail)) {
          _stale = true;
        }
        _actor = actor;
        _roles = List<String>.from(session['roles'] as List? ?? []);
        _items = [
          ...(more ? _items : <ReviewObject>[]),
          ...records(page['items']),
        ];
        _cursor = page['next'] == null ? null : object(page['next']);
        _detail = detail;
        _ready = true;
        _busy = false;
        _signInRequired = false;
        _message = _stale
            ? 'Inputs changed. Compare the latest revision before reapplying your edits.'
            : null;
      });
      if (_pending != null) unawaited(_checkReceipt());
    } catch (error) {
      if (epoch == _epoch) _failure(error);
    }
  }

  Future<T?> _show<T>(WidgetBuilder builder) async {
    if (_dialog || !mounted) return null;
    _dialog = true;
    try {
      return await showDialog<T>(
        context: context,
        builder: (context) {
          _dialogContext = context;
          return builder(context);
        },
      );
    } finally {
      _dialogContext = null;
      _dialog = false;
    }
  }

  void _dismissDialog() {
    final context = _dialogContext;
    if (context == null || !context.mounted) return;
    final route = ModalRoute.of(context);
    if (route == null || !route.isActive) return;
    final navigator = Navigator.of(context);
    navigator.popUntil((current) => current == route);
    navigator.pop();
  }

  Future<void> _verifySession() async {
    final epoch = _epoch;
    try {
      final session = await widget.api.session();
      if (!mounted || epoch != _epoch) return;
      if (session['actor_id'] != _actor) {
        _failure(const ReviewFailure(401, 'session_changed'));
      }
    } catch (error) {
      if (epoch == _epoch) _failure(error);
    }
  }

  Future<bool> _confirm(String title, String description, String button) async {
    final result = await _show<bool>(
      (context) => AlertDialog(
        title: Text(title),
        content: Text(description),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            child: Text(button),
          ),
        ],
      ),
    );
    return result == true && mounted;
  }

  Future<bool> _allowLeave() async {
    if (_busy) return false;
    if (_pending != null || _dirty) {
      return _confirm(
        'Leave review?',
        'Unsaved work and any unresolved receipt will be cleared from this workspace.',
        'Leave',
      );
    }
    return true;
  }

  Future<void> _select(String id) async {
    if (_detail?.id == id) return;
    if (!await _allowLeave() || !mounted) return;
    setState(() {
      _discard();
      _pending = null;
      _tab = 1;
    });
    await _refresh(select: id);
  }

  Future<void> _leave({bool logout = false}) async {
    if (!await _allowLeave() || !mounted) return;
    if (logout) {
      try {
        await widget.api.logout();
      } catch (_) {
        if (mounted) {
          setState(() {
            _message =
                'Sign-out could not be confirmed. Reconnect and try again.';
            _ready = false;
          });
        }
        return;
      }
    }
    _discard();
    _pending = null;
    widget.exit();
  }

  Future<String?> _reason(String action, String defaultReason) async {
    var reason = defaultReason;
    final result = await _show<String>(
      (context) => StatefulBuilder(
        builder: (context, update) => AlertDialog(
          title: Text('Confirm $action'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                'Revision ${_detail?.revision ?? ''}. Verify the exact evidence and preview before submitting.',
              ),
              const SizedBox(height: 16),
              DropdownButtonFormField<String>(
                initialValue: reason,
                decoration: const InputDecoration(labelText: 'Reason'),
                isExpanded: true,
                items: [
                  for (final value in const [
                    'faithful',
                    'incorrect',
                    'insufficient_evidence',
                    'safety',
                    'source_change',
                    'correction',
                    'matching',
                    'lineage',
                    'assessment',
                  ])
                    DropdownMenuItem(value: value, child: Text(label(value))),
                ],
                onChanged: (value) => update(() => reason = value!),
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context),
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(context, reason),
              child: const Text('Confirm submission'),
            ),
          ],
        ),
      ),
    );
    return result;
  }

  Future<void> _submit(
    String action,
    String path,
    ReviewObject fields, {
    String reason = 'faithful',
    bool edit = false,
  }) async {
    if (!_canWrite || (!edit && _dirty)) return;
    final selected = _detail!;
    final confirmed = await _reason(action, reason);
    if (!mounted || confirmed == null || !_canWrite || _detail != selected) {
      return;
    }
    final key = uuid();
    final epoch = ++_epoch;
    setState(() {
      _busy = true;
      _pending = key;
      _pendingEdit = edit;
      _message = null;
    });
    try {
      await widget.api.write(path, {...fields, 'reason': confirmed}, key);
      if (!mounted || epoch != _epoch) return;
      _completeWrite();
      await _refresh();
    } on ReviewFailure catch (error) {
      if (!mounted || epoch != _epoch) return;
      if (error.ambiguous) {
        setState(() {
          _busy = false;
          _ready = false;
          _message = 'Submission interrupted. Checking its server receipt.';
        });
        await _checkReceipt();
      } else if (error.unauthorized) {
        _failure(error);
      } else {
        setState(() {
          _pending = null;
          _busy = false;
          _stale = error.status == 409;
          _message = 'Submission denied · ${label(error.code)}';
        });
        if (error.status == 409) await _refresh();
      }
    }
  }

  void _completeWrite() {
    if (_pendingEdit) _discard();
    setState(() {
      _pending = null;
      _pendingEdit = false;
      _busy = false;
      _ready = false;
      _message = 'Server receipt confirmed.';
    });
  }

  Future<void> _checkReceipt() async {
    final key = _pending;
    if (key == null || _busy || !mounted) return;
    final epoch = ++_epoch;
    setState(() {
      _busy = true;
    });
    try {
      await widget.api.receipt(key);
      if (!mounted || epoch != _epoch) return;
      _completeWrite();
      await _refresh();
    } on ReviewFailure catch (error) {
      if (!mounted || epoch != _epoch) return;
      if (error.unauthorized) {
        _failure(error);
      } else {
        setState(() {
          _busy = false;
          _ready = false;
          _message = error.status == 404
              ? 'Receipt not recorded yet. Check again before making another decision.'
              : 'Receipt unavailable. Check again when connected.';
        });
      }
    }
  }

  void _change(String field, String value) {
    setState(() {
      if (value == (_detail!.claim[field]?.toString() ?? '')) {
        _draft.remove(field);
      } else {
        _draft[field] = value;
      }
    });
  }

  Future<void> _save() async {
    try {
      final changes = parseChanges(_draft);
      final detail = _detail!;
      await _submit(
        'save draft revision',
        '/claims/${detail.id}/revisions',
        detail.versioned({
          'changes': changes,
          if (_links != null) 'evidence': _links,
        }),
        reason: 'incorrect',
        edit: true,
      );
    } on FormatException catch (error) {
      setState(() => _message = error.message);
    }
  }

  Future<void> _decide(String action, {String? next}) async {
    final detail = _detail!;
    await _submit(
      label(action),
      '/reviews/${detail.id}/decision',
      detail.versioned({
        'action': action,
        'expected_decision': detail.review['latest_decision'],
        'next_action': ?next,
      }),
      reason: action == 'reject' || action == 'hold'
          ? 'insufficient_evidence'
          : 'faithful',
    );
  }

  Future<void> _hold() async {
    final next = await _choose('Hold next action', const [
      'check_source',
      'compare_evidence',
      'resolve_safety',
      'reassess',
      'second_review',
    ]);
    if (next != null && mounted) await _decide('hold', next: next);
  }

  Future<String?> _choose(String title, List<String> choices) => _show<String>(
    (context) => SimpleDialog(
      title: Text(title),
      children: [
        for (final choice in choices)
          SimpleDialogOption(
            onPressed: () => Navigator.pop(context, choice),
            child: Text(label(choice)),
          ),
      ],
    ),
  );

  ReviewObject _incidentRef(ReviewObject row) => {
    'incident_id': row['incident_id'],
    'revision': row['revision'],
  };
  Future<void> _match(String action, [ReviewObject? incident]) {
    final d = _detail!;
    final latest = records(d.refs['matches'])
        .where(
          (m) => m['claim_id'] == d.id && m['claim_revision'] == d.revision,
        )
        .firstOrNull;
    return _submit(
      '$action match',
      '/reviews/${d.id}/match',
      d.versioned({
        'action': action,
        'expected_decision': latest?['decision_id'],
        if (incident != null) 'incident': _incidentRef(incident),
      }),
      reason: 'matching',
    );
  }

  Future<void> _assess() {
    final d = _detail!;
    return _submit(
      'assess incident',
      '/reviews/${d.id}/assessment',
      d.versioned({'incident': _incidentRef(d.incident!)}),
      reason: 'assessment',
    );
  }

  Future<void> _merge(ReviewObject target) {
    final d = _detail!;
    return _submit(
      'merge incidents',
      '/incidents/${d.incident!['incident_id']}/merge-or-split',
      {
        'action': 'merge',
        'revision': d.incident!['revision'],
        'target': _incidentRef(target),
      },
      reason: 'matching',
    );
  }

  Future<void> _split() async {
    final d = _detail!;
    final selected = <String>{};
    final result = await _show<bool>(
      (context) => StatefulBuilder(
        builder: (context, update) => AlertDialog(
          title: const Text('Select claims for the new incident'),
          content: SizedBox(
            width: 460,
            child: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  for (final member in d.members)
                    CheckboxListTile(
                      title: Text(
                        '${member['claim_id']} · r${member['claim_revision']}',
                      ),
                      value: selected.contains(member['claim_id']),
                      onChanged: (value) => update(() {
                        if (value == true) {
                          selected.add(member['claim_id'] as String);
                        } else {
                          selected.remove(member['claim_id']);
                        }
                      }),
                    ),
                  const Text(
                    'The first selected claim is the new incident anchor.',
                  ),
                ],
              ),
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context, false),
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: selected.isEmpty || selected.length == d.members.length
                  ? null
                  : () => Navigator.pop(context, true),
              child: const Text('Review split'),
            ),
          ],
        ),
      ),
    );
    if (result != true || !mounted || _detail != d) return;
    final claims = [
      for (final id in selected)
        for (final member in d.members)
          if (member['claim_id'] == id)
            {'claim_id': id, 'revision': member['claim_revision']},
    ];
    await _submit(
      'split incident',
      '/incidents/${d.incident!['incident_id']}/merge-or-split',
      {
        'action': 'split',
        'revision': d.incident!['revision'],
        'claims': claims,
        'anchor': claims.first,
      },
      reason: 'matching',
    );
  }

  Future<void> _lineage(ReviewObject evidence) async {
    final d = _detail!;
    final current = records(d.data['lineage'])
        .where(
          (l) => l['span_id'] == evidence['span_id'] && l['claim_id'] == d.id,
        )
        .firstOrNull;
    var dependency = current?['dependency'] as String? ?? 'unknown';
    var origin = current?['origin_id']?.toString() ?? '';
    var originKey = 0;
    final result = await _show<bool>(
      (context) => StatefulBuilder(
        builder: (context, update) => AlertDialog(
          title: const Text('Review evidence lineage'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              DropdownButtonFormField<String>(
                initialValue: dependency,
                decoration: const InputDecoration(labelText: 'Dependency'),
                isExpanded: true,
                items: [
                  for (final value in const [
                    'original_reporting',
                    'wire',
                    'shared_statement',
                    'repost',
                    'translation',
                    'interview',
                    'derived_dataset',
                    'circular',
                    'unknown',
                  ])
                    DropdownMenuItem(value: value, child: Text(label(value))),
                ],
                onChanged: (value) => update(() => dependency = value!),
              ),
              TextFormField(
                key: ValueKey(originKey),
                initialValue: origin,
                onChanged: (value) => origin = value,
                decoration: const InputDecoration(
                  labelText: 'Reviewed origin UUID (optional)',
                ),
              ),
              TextButton(
                onPressed: () => update(() {
                  origin = uuid();
                  originKey++;
                }),
                child: const Text('Create origin reference'),
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context, false),
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(context, true),
              child: const Text('Review lineage'),
            ),
          ],
        ),
      ),
    );
    final originId = origin.trim();
    if (result != true || !mounted || _detail != d) return;
    await _submit(
      'record lineage',
      '/reviews/${d.id}/lineage',
      d.versioned({
        'span_id': evidence['span_id'],
        'origin_id':
            dependency == 'unknown' ||
                dependency == 'circular' ||
                originId.isEmpty
            ? null
            : originId,
        'dependency': dependency,
        'expected_review': current?['lineage_id'],
      }),
      reason: 'lineage',
    );
  }

  void _toggleLink(ReviewObject row) {
    final d = _detail!;
    setState(() {
      final links = _links ??= [
        for (final e in d.evidence)
          if (e['claim_id'] == d.id)
            [e['span_id'] as String, e['relationship'] as String],
      ];
      final index = links.indexWhere((link) => link.first == row['span_id']);
      if (index < 0) {
        links.add([row['span_id'] as String, row['relationship'] as String]);
      } else {
        links.removeAt(index);
      }
    });
  }

  Future<void> _addLink() async {
    final d = _detail!;
    var spanId = '';
    var relation = 'supports';
    final result = await _show<bool>(
      (context) => StatefulBuilder(
        builder: (context, update) => AlertDialog(
          title: const Text('Link exact evidence span'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              TextFormField(
                onChanged: (value) => spanId = value,
                decoration: const InputDecoration(
                  labelText: 'Evidence span UUID',
                ),
              ),
              DropdownButtonFormField<String>(
                initialValue: relation,
                decoration: const InputDecoration(labelText: 'Relationship'),
                items: [
                  for (final value in const [
                    'supports',
                    'contradicts',
                    'context',
                  ])
                    DropdownMenuItem(value: value, child: Text(label(value))),
                ],
                onChanged: (value) => update(() => relation = value!),
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context, false),
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(context, true),
              child: const Text('Add link'),
            ),
          ],
        ),
      ),
    );
    final id = spanId.trim();
    if (result != true ||
        !mounted ||
        !_canWrite ||
        _detail != d ||
        id.isEmpty) {
      return;
    }
    setState(() {
      final links = _links ??= [
        for (final e in _detail!.evidence)
          if (e['claim_id'] == _detail!.id)
            [e['span_id'] as String, e['relationship'] as String],
      ];
      links.removeWhere((link) => link.first == id);
      links.add([id, relation]);
    });
  }

  Future<void> _attribution([ReviewObject? existing]) async {
    final d = _detail!;
    var actor = existing?['actor_label']?.toString() ?? '';
    var proposition = existing?['proposition']?.toString() ?? '';
    var status = existing?['status'] as String? ?? 'insufficient_evidence';
    final links = <String, List<Object?>>{};
    for (final link in records(d.refs['attribution_links'])) {
      if (link['attribution_id'] == existing?['attribution_id']) {
        links[link['span_id'] as String] = [
          link['span_id'],
          link['origin_id'],
          link['relationship'],
        ];
      }
    }
    final spans = {for (final e in d.evidence) e['span_id'] as String: e};
    final lineage = records(d.data['lineage']);
    final result = await _show<bool>(
      (context) => StatefulBuilder(
        builder: (context, update) => AlertDialog(
          title: const Text('Review attribution separately'),
          content: SizedBox(
            width: 500,
            child: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  TextFormField(
                    initialValue: actor,
                    onChanged: (value) => actor = value,
                    readOnly: existing != null,
                    maxLength: 120,
                    decoration: const InputDecoration(
                      labelText: 'Generalized actor label',
                    ),
                  ),
                  TextFormField(
                    initialValue: proposition,
                    onChanged: (value) => proposition = value,
                    readOnly: existing != null,
                    maxLength: 240,
                    decoration: const InputDecoration(labelText: 'Proposition'),
                  ),
                  DropdownButtonFormField<String>(
                    initialValue: status,
                    decoration: const InputDecoration(
                      labelText: 'Attribution status',
                    ),
                    isExpanded: true,
                    items: [
                      for (final value in const [
                        'alleged',
                        'disputed',
                        'insufficient_evidence',
                        'independently_corroborated',
                      ])
                        DropdownMenuItem(
                          value: value,
                          child: Text(label(value)),
                        ),
                    ],
                    onChanged: (value) => update(() => status = value!),
                  ),
                  const Text(
                    'Select the relationship of each exact span to this proposition.',
                  ),
                  for (final entry in spans.entries)
                    Padding(
                      padding: const EdgeInsets.only(top: 12),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          SelectableText(
                            '${entry.value['source_id']} · ${entry.key}',
                          ),
                          DropdownButtonFormField<String>(
                            initialValue:
                                links[entry.key]?.last as String? ?? '',
                            decoration: const InputDecoration(
                              labelText: 'Attribution evidence relationship',
                            ),
                            isExpanded: true,
                            items: [
                              for (final value in const [
                                '',
                                'supports',
                                'contradicts',
                                'context',
                              ])
                                DropdownMenuItem(
                                  value: value,
                                  child: Text(
                                    value.isEmpty ? 'Exclude' : label(value),
                                  ),
                                ),
                            ],
                            onChanged: (value) => update(() {
                              if (value == null || value.isEmpty) {
                                links.remove(entry.key);
                              } else {
                                final reviewedOrigin = lineage
                                    .where(
                                      (l) =>
                                          l['span_id'] == entry.key &&
                                          l['claim_id'] ==
                                              entry.value['claim_id'],
                                    )
                                    .firstOrNull;
                                links[entry.key] = [
                                  entry.key,
                                  reviewedOrigin?['origin_id'],
                                  value,
                                ];
                              }
                            }),
                          ),
                        ],
                      ),
                    ),
                ],
              ),
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context, false),
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(context, true),
              child: const Text('Review attribution'),
            ),
          ],
        ),
      ),
    );
    final actorLabel = actor.trim();
    final assertion = proposition.trim();
    if (result != true || !mounted || _detail != d) return;
    if (actorLabel.isEmpty || assertion.isEmpty || links.isEmpty) {
      setState(
        () => _message =
            'Attribution requires a label, proposition and reviewed evidence.',
      );
      return;
    }
    await _submit(
      'record attribution',
      '/incidents/${d.incident!['incident_id']}/attribution',
      {
        'revision': d.incident!['revision'],
        'actor_label': actorLabel,
        'proposition': assertion,
        'status': status,
        'links': links.values.toList(),
        'expected_review': existing?['attribution_id'],
      },
      reason: 'assessment',
    );
  }

  Future<void> _flag(String kind, [String? resolve]) {
    final d = _detail!;
    return _submit(
      resolve == null ? 'raise $kind flag' : 'resolve $kind flag',
      '/reviews/${d.id}/flags',
      d.versioned({'kind': kind, 'resolve': ?resolve}),
      reason: kind,
    );
  }

  Widget _heading(String text) => Padding(
    padding: const EdgeInsets.only(top: 8, bottom: 12),
    child: Semantics(
      header: true,
      child: Text(text, style: Theme.of(context).textTheme.titleLarge),
    ),
  );

  Widget _panel(List<Widget> children, String name) => Semantics(
    label: name,
    child: ListView(
      key: PageStorageKey(name),
      padding: const EdgeInsets.all(16),
      children: children,
    ),
  );

  Widget _queue() => _panel([
    _heading('Review queue'),
    OutlinedButton(
      onPressed: _busy
          ? null
          : () => _show((context) => SourceHealthDialog(api: widget.api)),
      child: const Text('Source health'),
    ),
    for (final row in _items)
      ListTile(
        selected: row['claim_id'] == _detail?.id,
        title: Text('${label(row['harm_type'])} · ${label(row['reason'])}'),
        subtitle: Text(
          'r${row['revision']} · ${label(row['review'])}\n${row['claim_id']}',
        ),
        trailing: recordsOrStrings(row['blockers']).isNotEmpty
            ? const Icon(
                Icons.warning_amber,
                semanticLabel: 'Blocking review issue',
              )
            : null,
        onTap: _busy ? null : () => _select(row['claim_id'] as String),
      ),
    if (_items.isEmpty) const Text('The review queue is empty.'),
    if (_cursor != null)
      OutlinedButton(
        onPressed: _busy ? null : () => _refresh(more: true),
        child: const Text('Load next page'),
      ),
  ], 'Review queue');

  List<Object?> recordsOrStrings(Object? value) => value is List ? value : [];

  Widget _claim() {
    final d = _detail;
    if (d == null) {
      return _panel([
        _heading('Claim and preview'),
        const Text('Select a claim from the queue.'),
      ], 'Claim and preview');
    }
    final review = d.review;
    final publication = d.data['publication_detail'] == null
        ? <String, dynamic>{}
        : object(d.data['publication_detail']);
    final publicationBlockers = List<String>.from(
      publication['blockers'] as List? ?? [],
    );
    final canPublish =
        _canDecide &&
        _roles.contains('publisher') &&
        publication['hash'] != null &&
        publicationBlockers.isEmpty;
    final canWithdraw =
        _canDecide &&
        (_roles.contains('publisher') || _roles.contains('administrator')) &&
        publication['state'] == 'published';
    final canApprove =
        _canDecide && d.blockers.isEmpty && review['primary'] == null;
    final canSecond =
        _canDecide &&
        d.blockers.isEmpty &&
        review['state'] == 'awaiting_second' &&
        review['primary_actor'] != _actor;
    return _panel([
      _heading('Claim revision ${d.revision}'),
      SelectableText(d.id),
      Text('Review · ${label(review['state'])}'),
      Text('Lifecycle · ${label(d.data['lifecycle'])}'),
      Text('Publication · ${label(d.data['publication'])}'),
      if (d.requiresSecond)
        const Text('Independent secondary review required.'),
      if (d.blockers.isNotEmpty) ...[
        _heading('Blocking issues'),
        for (final blocker in d.blockers)
          ListTile(
            leading: const Icon(Icons.warning_amber),
            title: Text(label(blocker)),
          ),
      ],
      if (_stale) ...[
        const Text(
          'The server revision or decision changed. Compare current inputs with retained edits.',
        ),
        Wrap(
          spacing: 8,
          children: [
            OutlinedButton(
              onPressed: () => setState(() {
                _discard();
                _message = null;
              }),
              child: const Text('Discard edits'),
            ),
            if (_dirty)
              FilledButton(
                onPressed: () async {
                  if (await _confirm(
                    'Reapply edits?',
                    'Review the changed inputs and evidence. Your edits will be applied to the current revision.',
                    'Reapply',
                  )) {
                    setState(() {
                      _stale = false;
                      _message = null;
                    });
                  }
                },
                child: const Text('Reapply edits'),
              ),
            if (!_dirty)
              FilledButton(
                onPressed: () => setState(() {
                  _stale = false;
                  _message = null;
                }),
                child: const Text('Review latest inputs'),
              ),
          ],
        ),
      ],
      _heading('Exact public preview candidate'),
      Fields(d.preview),
      Text(
        'Preview hash · ${d.previewHash}',
        style: Theme.of(context).textTheme.bodySmall,
      ),
      _heading('Review decisions'),
      Wrap(
        spacing: 8,
        runSpacing: 8,
        children: [
          FilledButton(
            onPressed: canApprove ? () => _decide('approve') : null,
            child: const Text('Approve'),
          ),
          FilledButton(
            onPressed: canSecond ? () => _decide('second_approve') : null,
            child: const Text('Second approval'),
          ),
          OutlinedButton(
            onPressed: _canDecide ? () => _decide('request_second') : null,
            child: const Text('Request second review'),
          ),
          OutlinedButton(
            onPressed: _canDecide ? _hold : null,
            child: const Text('Hold'),
          ),
          OutlinedButton(
            onPressed: _canDecide ? () => _decide('reject') : null,
            child: const Text('Reject'),
          ),
        ],
      ),
      if (review['next_action'] != null)
        Text('Next action · ${label(review['next_action'])}'),
      const SizedBox(height: 12),
      _heading('Publication'),
      if (publication['public_id'] != null)
        SelectableText(
          '${publication['public_id']} · revision ${publication['revision']}',
        ),
      for (final blocker in publicationBlockers) Text(label(blocker)),
      if (publication['preview'] != null)
        ExpansionTile(
          key: PageStorageKey('publication-${d.id}'),
          title: const Text('Complete public projection'),
          children: [
            Fields(object(publication['preview']), exact: true),
            SelectableText('Publication hash · ${publication['hash']}'),
          ],
        ),
      Wrap(
        spacing: 8,
        children: [
          OutlinedButton(
            onPressed: canPublish
                ? () => _submit(
                    'publish projection',
                    '/publications',
                    d.versioned({
                      'claim_id': d.id,
                      'publication_hash': publication['hash'],
                      'expected_revision': publication['revision'],
                    }),
                  )
                : null,
            child: const Text('Publish'),
          ),
          OutlinedButton(
            onPressed: canWithdraw
                ? () => _submit(
                    'withdraw public record',
                    '/publications/${publication['public_id']}/withdraw',
                    {'expected_revision': publication['revision']},
                    reason: 'safety',
                  )
                : null,
            child: const Text('Withdraw'),
          ),
        ],
      ),
      _heading('Edit structured draft'),
      if (_dirty)
        const Text('Unsaved edits. Save a new revision before deciding.'),
      ClaimEditor(
        detail: d,
        draft: _draft,
        change: _change,
        enabled: _canWrite,
      ),
      if (_links != null) ...[
        _heading('Revised evidence links'),
        for (final link in _links!)
          ListTile(
            title: SelectableText(link.first),
            subtitle: Text(label(link.last)),
            trailing: IconButton(
              tooltip: 'Remove evidence link',
              onPressed: _canWrite
                  ? () => setState(() => _links!.remove(link))
                  : null,
              icon: const Icon(Icons.remove_circle_outline),
            ),
          ),
      ],
      Wrap(
        spacing: 8,
        runSpacing: 8,
        children: [
          OutlinedButton(
            onPressed: _canWrite ? _addLink : null,
            child: const Text('Add evidence link'),
          ),
          FilledButton(
            onPressed: _canWrite && _dirty ? _save : null,
            child: const Text('Save draft revision'),
          ),
          OutlinedButton(
            onPressed: _dirty && !_busy ? () => setState(_discard) : null,
            child: const Text('Discard draft edits'),
          ),
        ],
      ),
    ], 'Claim and preview');
  }

  Widget _evidence() {
    final d = _detail;
    if (d == null) {
      return _panel([
        _heading('Evidence and lineage'),
        const Text('Select a claim to compare evidence.'),
      ], 'Evidence and lineage');
    }
    final excerpts = records(d.data['excerpts']);
    final lineage = records(d.data['lineage']);
    return _panel([
      _heading('Evidence and lineage'),
      for (final e in d.evidence)
        Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  '${e['source_id']} · ${label(e['relationship'])}',
                  style: Theme.of(context).textTheme.titleMedium,
                ),
                SelectableText(
                  'Version ${e['version_id']}\nSpan ${e['span_id']}\nClaim ${e['claim_id']} · r${e['claim_revision']}',
                ),
                Text(
                  e['eligible'] == true
                      ? 'Evidence eligible'
                      : 'Evidence unavailable for approval',
                ),
                for (final excerpt in excerpts.where(
                  (row) =>
                      row['span_id'] == e['span_id'] &&
                      row['claim_id'] == e['claim_id'],
                ))
                  SelectableText(excerpt['excerpt']?.toString() ?? ''),
                for (final row in lineage.where(
                  (row) =>
                      row['span_id'] == e['span_id'] &&
                      row['claim_id'] == e['claim_id'],
                ))
                  Text(
                    'Lineage · ${label(row['dependency'])}\nOrigin · ${label(row['origin_id'])}',
                  ),
                Wrap(
                  spacing: 8,
                  children: [
                    if (e['claim_id'] == d.id)
                      TextButton(
                        onPressed: _canDecide ? () => _lineage(e) : null,
                        child: const Text('Review lineage'),
                      ),
                    TextButton(
                      onPressed: _canWrite ? () => _toggleLink(e) : null,
                      child: Text(
                        (_links?.any((link) => link.first == e['span_id']) ??
                                (e['claim_id'] == d.id))
                            ? 'Remove from draft'
                            : 'Link to draft',
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      _heading('Incident matching'),
      if (d.incident != null) ...[
        Fields(d.incident!),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            FilledButton(
              onPressed: _canDecide ? _assess : null,
              child: const Text('Assess incident'),
            ),
            OutlinedButton(
              onPressed: _canDecide && d.members.length > 1 ? _split : null,
              child: const Text('Split incident'),
            ),
            OutlinedButton(
              onPressed:
                  _canDecide && d.incident!['claim_revision'] == d.revision
                  ? () => _match('retract', d.incident)
                  : null,
              child: const Text('Retract claim'),
            ),
            if (d.incident!['claim_revision'] != d.revision)
              OutlinedButton(
                onPressed: _canDecide
                    ? () => _match('attach', d.incident)
                    : null,
                child: const Text('Attach revised claim'),
              ),
          ],
        ),
      ] else
        Wrap(
          spacing: 8,
          children: [
            OutlinedButton(
              onPressed: _canDecide && d.claim['scope'] == 'incident'
                  ? () => _match('create')
                  : null,
              child: const Text('Create incident'),
            ),
            OutlinedButton(
              onPressed: _canDecide ? () => _match('hold') : null,
              child: const Text('Hold match'),
            ),
          ],
        ),
      for (final target in d.suggestions)
        Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Fields(target),
                Wrap(
                  spacing: 8,
                  children: [
                    if (d.incident == null) ...[
                      TextButton(
                        onPressed: _canDecide
                            ? () => _match('attach', target)
                            : null,
                        child: const Text('Attach'),
                      ),
                      TextButton(
                        onPressed: _canDecide
                            ? () => _match('reject', target)
                            : null,
                        child: const Text('Reject match'),
                      ),
                    ] else
                      TextButton(
                        onPressed: _canDecide ? () => _merge(target) : null,
                        child: const Text('Merge incidents'),
                      ),
                  ],
                ),
              ],
            ),
          ),
        ),
      _heading('Comparable accounts'),
      for (final account in records(d.data['accounts']))
        Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Fields(account),
          ),
        ),
      for (final assessment in records(d.data['assessments']))
        Fields(assessment),
      if (d.incident != null) ...[
        _heading('Attribution'),
        for (final attribution in records(d.data['attributions']))
          Card(
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Fields(attribution),
                  TextButton(
                    onPressed: _canDecide
                        ? () => _attribution(attribution)
                        : null,
                    child: const Text('Re-review attribution'),
                  ),
                ],
              ),
            ),
          ),
        OutlinedButton(
          onPressed: _canDecide ? () => _attribution() : null,
          child: const Text('Record attribution'),
        ),
      ],
      _heading('Safety and source review'),
      for (final flag in d.flags)
        ListTile(
          title: Text(
            '${label(flag['kind'])} · ${flag['resolved_at'] == null ? 'Open' : 'Resolved'}',
          ),
          subtitle: Text('${flag['claim_id']} · r${flag['claim_revision']}'),
          trailing: flag['resolved_at'] == null && flag['claim_id'] == d.id
              ? TextButton(
                  onPressed: _canDecide
                      ? () => _flag(
                          flag['kind'] as String,
                          flag['flag_id'] as String,
                        )
                      : null,
                  child: const Text('Resolve'),
                )
              : null,
        ),
      Wrap(
        spacing: 8,
        children: [
          for (final kind in const ['safety', 'source_change', 'correction'])
            OutlinedButton(
              onPressed: _canDecide ? () => _flag(kind) : null,
              child: Text('Flag ${label(kind)}'),
            ),
        ],
      ),
    ], 'Evidence and lineage');
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(
      title: const Text('Reviewer workspace'),
      actions: [
        TextButton(
          onPressed: _busy ? null : () => _leave(),
          child: const Text('Reader'),
        ),
        if (_actor != null)
          TextButton(
            onPressed: _busy ? null : () => _leave(logout: true),
            child: const Text('Sign out'),
          ),
      ],
    ),
    body: Column(
      children: [
        if (_busy) const LinearProgressIndicator(),
        if (_message != null)
          Semantics(
            liveRegion: true,
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Text(_message!),
            ),
          ),
        if (_pending != null)
          Padding(
            padding: const EdgeInsets.all(12),
            child: Column(
              children: [
                SelectableText('Submission receipt · $_pending'),
                Wrap(
                  spacing: 8,
                  children: [
                    OutlinedButton(
                      onPressed: _busy ? null : _checkReceipt,
                      child: const Text('Check receipt'),
                    ),
                    OutlinedButton(
                      onPressed: _busy
                          ? null
                          : () async {
                              if (await _confirm(
                                'Review latest inputs?',
                                'The previous submission may still commit. Check the receipt again or inspect the current server revision before making another decision.',
                                'Review latest',
                              )) {
                                setState(() {
                                  _pending = null;
                                  _stale = true;
                                });
                                await _refresh();
                              }
                            },
                      child: const Text('Review latest inputs'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        if (!_ready)
          Expanded(
            child: Center(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Text(
                    _signInRequired
                        ? 'Sign in with your managed reviewer account and MFA.'
                        : 'Online session verification required.',
                  ),
                  const SizedBox(height: 12),
                  if (_signInRequired)
                    FilledButton(
                      onPressed: widget.signIn,
                      child: const Text('Sign in'),
                    )
                  else if (_pending == null)
                    FilledButton(
                      onPressed: _busy ? null : _refresh,
                      child: const Text('Verify connection'),
                    ),
                ],
              ),
            ),
          )
        else
          Expanded(
            child: LayoutBuilder(
              builder: (context, constraints) {
                final width =
                    constraints.maxWidth /
                    (MediaQuery.textScalerOf(context).scale(16) / 16);
                if (width >= 1180) {
                  return Row(
                    children: [
                      SizedBox(width: 280, child: _queue()),
                      const VerticalDivider(width: 1),
                      Expanded(flex: 5, child: _claim()),
                      const VerticalDivider(width: 1),
                      Expanded(flex: 4, child: _evidence()),
                    ],
                  );
                }
                return Column(
                  children: [
                    Wrap(
                      spacing: 8,
                      children: [
                        for (final (index, name) in const [
                          'Queue',
                          'Claim and preview',
                          'Evidence and lineage',
                        ].indexed)
                          Semantics(
                            selected: _tab == index,
                            child: TextButton(
                              onPressed: () => setState(() => _tab = index),
                              child: Text(name),
                            ),
                          ),
                      ],
                    ),
                    const Divider(height: 1),
                    Expanded(child: [_queue(), _claim(), _evidence()][_tab]),
                  ],
                );
              },
            ),
          ),
      ],
    ),
  );
}

import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:reader_contract/reader_models.dart';

import '../review/review_entry.dart';
import 'reader_api.dart';
import 'reader_content.dart';
import 'reader_corrections.dart';
import 'reader_data.dart';
import 'reader_route.dart';

const _destinations = [
  (ReaderPage.records, Icons.list_alt, 'Records'),
  (ReaderPage.methodology, Icons.menu_book, 'Methodology'),
  (ReaderPage.corrections, Icons.edit_note, 'Corrections'),
];

class ReaderShell extends StatefulWidget {
  const ReaderShell({
    required this.environment,
    required this.location,
    required this.source,
    required this.fixture,
    required this.open,
    super.key,
  });

  final String environment;
  final ReaderLocation location;
  final ReaderSource source;
  final bool fixture;
  final ValueChanged<ReaderLocation> open;

  @override
  State<ReaderShell> createState() => _ReaderShellState();
}

class _ReaderShellState extends State<ReaderShell> with WidgetsBindingObserver {
  final _search = TextEditingController();
  final _area = TextEditingController();
  final _year = TextEditingController();
  final _indexScroll = ScrollController();
  bool _showFilters = false;
  Future<IncidentPage>? _pageRequest;
  Future<IncidentDetail>? _detailRequest;
  Future<Methodology>? _methodRequest;
  Methodology? _lastMethodology;
  Timer? _refreshTimer;
  Timer? _filterTimer;
  bool _active = true;
  String? _cursor;
  final List<String?> _previous = [];
  HarmType? _harm;
  Support? _support;
  Contention? _contention;

  String get _query => _search.text.trim();
  String get _region => _area.text.trim();
  String get _date => _year.text.trim();
  bool get _validYear =>
      _date.isEmpty || RegExp(r'^\d{4}$').hasMatch(_date) && _date != '0000';
  Map<String, String> get _filters => {
    if (_query.isNotEmpty) 'q': _query,
    if (_region.isNotEmpty) 'region': _region,
    if (_date.isNotEmpty && _validYear) ...{
      'from': '$_date-01-01',
      'to': '$_date-12-31',
    },
    if (_harm != null) 'harm_type': _harm!.wireValue,
    if (_support != null) 'support': _support!.wireValue,
    if (_contention != null) 'contention': _contention!.wireValue,
  };
  bool get _filtered => _filters.isNotEmpty || _date.isNotEmpty;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _refresh();
    if (!widget.fixture) {
      _refreshTimer = Timer.periodic(const Duration(seconds: 20), (_) {
        if (_active && _filterTimer == null) setState(_refresh);
      });
    }
  }

  @override
  void didUpdateWidget(ReaderShell oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.location.uri != oldWidget.location.uri) _refresh();
  }

  void _refresh() {
    _filterTimer?.cancel();
    _filterTimer = null;
    _pageRequest = null;
    _detailRequest = null;
    _methodRequest = null;
    if (!_active) return;
    final page = widget.location.page;
    if ((page == ReaderPage.records || page == ReaderPage.detail) &&
        _validYear) {
      _pageRequest = _observed(widget.source.page(_filters, _cursor));
    }
    if (page == ReaderPage.detail) {
      _detailRequest = _observed(
        widget.source.detail(widget.location.publicId!),
      );
    }
    if (page == ReaderPage.methodology) {
      late final Future<Methodology> request;
      request = widget.source.methodology().then((value) {
        if (mounted && identical(_methodRequest, request)) {
          _lastMethodology = value;
        }
        return value;
      });
      _methodRequest = _observed(request);
    }
  }

  Future<T> _observed<T>(Future<T> request) {
    // A resume or timer callback can complete before the next widget frame.
    // FutureBuilder still receives the original failure when it subscribes.
    unawaited(request.then<void>((_) {}, onError: (Object _, StackTrace _) {}));
    return request;
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final active = state == AppLifecycleState.resumed;
    if (active == _active) return;
    setState(() {
      _active = active;
      _refresh();
    });
  }

  void _open(ReaderPage page, [String? id]) =>
      widget.open(ReaderLocation(page, id));

  void _filter(VoidCallback change, {bool debounce = false}) => setState(() {
    change();
    _cursor = null;
    _previous.clear();
    if (debounce && !widget.fixture) {
      _filterTimer?.cancel();
      _pageRequest = null;
      _filterTimer = Timer(
        const Duration(milliseconds: 250),
        () => setState(_refresh),
      );
    } else {
      _refresh();
    }
  });

  void _retry() => setState(_refresh);

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _refreshTimer?.cancel();
    _filterTimer?.cancel();
    _search.dispose();
    _area.dispose();
    _year.dispose();
    _indexScroll.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final active = _destinations.indexWhere(
      (item) => item.$1 == widget.location.page,
    );
    final selected = active < 0 ? 0 : active;
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final status = switch (widget.environment) {
      'demo' =>
        widget.fixture
            ? 'Demo build · Fictional records'
            : 'Private demo · Reviewed records',
      'staging' => 'Staging build',
      _ => null,
    };
    return LayoutBuilder(
      builder: (context, size) {
        final scaler = MediaQuery.textScalerOf(context);
        final width = size.maxWidth / (scaler.scale(16) / 16);
        final rail = width >= 600 && size.maxHeight >= 420;
        final split = rail && width >= 1024;
        final wideHeader = width >= 760;
        return Scaffold(
          appBar: AppBar(
            toolbarHeight: scaler.scale(rail ? 70 : kToolbarHeight),
            titleSpacing: rail ? 28 : 14,
            backgroundColor: colors.surface,
            scrolledUnderElevation: 0,
            shape: Border(bottom: BorderSide(color: colors.outlineVariant)),
            title: Row(
              children: [
                Image.asset(
                  'assets/branding/dove-mark.png',
                  width: rail ? 40 : 34,
                  height: rail ? 40 : 34,
                  excludeFromSemantics: true,
                ),
                const SizedBox(width: 9),
                Flexible(
                  child: Text(
                    'The Human Record',
                    style: theme.textTheme.titleLarge?.copyWith(
                      fontSize: rail ? 27 : 21,
                    ),
                    maxLines: 2,
                  ),
                ),
              ],
            ),
            actions: [
              if (wideHeader && status != null)
                Padding(
                  padding: const EdgeInsetsDirectional.only(end: 18),
                  child: Center(child: _StatusBadge(status)),
                ),
              if (desktopReviewAvailable && wideHeader)
                TextButton(
                  onPressed: () => _open(ReaderPage.review),
                  child: const Text('Reviewer workspace'),
                ),
              if (desktopReviewAvailable && !wideHeader)
                IconButton(
                  onPressed: () => _open(ReaderPage.review),
                  tooltip: 'Reviewer workspace',
                  icon: const Icon(Icons.manage_accounts_outlined),
                ),
            ],
          ),
          bottomNavigationBar: rail
              ? null
              : DecoratedBox(
                  decoration: BoxDecoration(
                    color: colors.surface,
                    border: Border(
                      top: BorderSide(color: colors.outlineVariant),
                    ),
                  ),
                  child: SafeArea(
                    top: false,
                    child: Center(
                      heightFactor: 1,
                      child: Wrap(
                        alignment: WrapAlignment.center,
                        spacing: 2,
                        children: [
                          for (final (i, destination) in _destinations.indexed)
                            Semantics(
                              selected: i == selected,
                              child: TextButton(
                                style: TextButton.styleFrom(
                                  backgroundColor: i == selected
                                      ? colors.primaryContainer
                                      : null,
                                  foregroundColor: i == selected
                                      ? colors.onPrimaryContainer
                                      : colors.onSurfaceVariant,
                                ),
                                onPressed: () => _open(destination.$1),
                                child: Column(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    Icon(destination.$2, size: 21),
                                    const SizedBox(height: 2),
                                    Text(destination.$3),
                                  ],
                                ),
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
                ),
          body: SafeArea(
            bottom: rail,
            child: Column(
              children: [
                if (!wideHeader && status != null)
                  Padding(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 16,
                      vertical: 6,
                    ),
                    child: _StatusBadge(status),
                  ),
                Expanded(
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      if (rail) ...[
                        NavigationRail(
                          backgroundColor: colors.surface,
                          groupAlignment: -0.94,
                          minWidth: 113,
                          indicatorColor: colors.primaryContainer,
                          selectedIndex: selected,
                          onDestinationSelected: (index) =>
                              _open(_destinations[index].$1),
                          labelType: NavigationRailLabelType.all,
                          destinations: [
                            for (final (_, icon, label) in _destinations)
                              NavigationRailDestination(
                                icon: Icon(icon),
                                label: Text(label),
                              ),
                          ],
                        ),
                        VerticalDivider(width: 1, color: colors.outlineVariant),
                      ],
                      Expanded(
                        child: _body(
                          context,
                          split
                              ? (size.maxWidth * .34)
                                    .clamp(414.0, 494.0)
                                    .toDouble()
                              : null,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
  }

  Widget _body(BuildContext context, double? indexWidth) {
    final page = widget.location.page;
    final colors = Theme.of(context).colorScheme;
    final split = indexWidth != null;
    final back = Align(
      alignment: AlignmentDirectional.centerStart,
      child: TextButton.icon(
        onPressed: () => _open(ReaderPage.records),
        icon: const BackButtonIcon(),
        label: const Text('Back to records'),
      ),
    );
    if (page == ReaderPage.corrections) {
      final source = widget.source;
      return ReaderCorrections(
        api: source is ReaderApi ? source : null,
        publicId: widget.location.publicId,
      );
    }
    if (page == ReaderPage.missing) {
      return ReaderScrollPage(
        title: 'Record unavailable',
        beforeTitle: back,
        children: const [],
      );
    }
    if (page == ReaderPage.methodology) {
      return FutureBuilder<Methodology>(
        future: _methodRequest,
        builder: (context, snapshot) => MethodologyContent(
          methodology: snapshot.connectionState == ConnectionState.done
              ? snapshot.data ?? _lastMethodology
              : _lastMethodology,
          current:
              _active &&
              snapshot.connectionState == ConnectionState.done &&
              snapshot.hasData,
          retry: _retry,
        ),
      );
    }
    return FutureBuilder<IncidentPage>(
      future: _pageRequest,
      builder: (context, index) {
        final content = page == ReaderPage.records
            ? const _RecordPrompt()
            : FutureBuilder<IncidentDetail>(
                future: _detailRequest,
                builder: (context, snapshot) =>
                    _record(snapshot, split ? null : back),
              );
        if (!split) {
          return page == ReaderPage.records ? _index(context, index) : content;
        }
        return Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            SizedBox(width: indexWidth, child: _index(context, index)),
            VerticalDivider(width: 1, color: colors.outlineVariant),
            Expanded(
              child: ColoredBox(color: colors.surface, child: content),
            ),
          ],
        );
      },
    );
  }

  Widget _record(AsyncSnapshot<IncidentDetail> snapshot, Widget? back) {
    if (_active && snapshot.connectionState == ConnectionState.waiting) {
      return const Center(
        child: CircularProgressIndicator(semanticsLabel: 'Loading record'),
      );
    }
    if (_active && snapshot.connectionState == ConnectionState.done) {
      if (snapshot.data case final detail?) {
        return IncidentContent(
          detail: detail,
          back: back,
          openCorrections: () =>
              _open(ReaderPage.corrections, detail.summary.id),
        );
      }
      final error = snapshot.error;
      if (error is ReaderFailure && error.code == ErrorCode.withdrawn) {
        return ReaderScrollPage(
          title: 'Record withdrawn',
          beforeTitle: back,
          children: const [
            Text('This record has been withdrawn from public access.'),
          ],
        );
      }
      if (error is ReaderFailure && error.code == ErrorCode.notFound) {
        return ReaderScrollPage(
          title: 'Record unavailable',
          beforeTitle: back,
          children: const [],
        );
      }
    }
    return ReaderScrollPage(
      title: 'Current records are unavailable',
      beforeTitle: back,
      children: _unavailable(snapshot.error),
    );
  }

  List<Widget> _unavailable(Object? error) => [
    Text(
      error is ReaderFailure
          ? error.message
          : 'Current evidence could not be loaded.',
    ),
    Align(
      alignment: AlignmentDirectional.centerStart,
      child: TextButton(
        onPressed: _active ? _retry : null,
        child: const Text('Try again'),
      ),
    ),
  ];

  Widget _index(BuildContext context, AsyncSnapshot<IncidentPage> snapshot) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final page = _active && snapshot.connectionState == ConnectionState.done
        ? snapshot.data
        : null;
    final visible = page?.items ?? const <IncidentSummary>[];
    return ReaderScrollPage(
      storageKey: 'records',
      controller: _indexScroll,
      title: 'Public records',
      children: [
        Text(
          'Reviewed source accounts. See methodology for coverage and limitations.',
          style: theme.textTheme.bodyMedium?.copyWith(
            color: colors.onSurfaceVariant,
          ),
        ),
        const SizedBox(height: 18),
        _searchControls(context),
        if (_showFilters)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 8),
            child: Wrap(
              spacing: 8,
              children: [
                TextField(
                  key: const PageStorageKey('reader-area'),
                  controller: _area,
                  maxLength: 80,
                  decoration: const InputDecoration(
                    labelText: 'Area',
                    counterText: '',
                  ),
                  onChanged: (_) => _filter(() {}, debounce: true),
                ),
                TextField(
                  key: const PageStorageKey('reader-year'),
                  controller: _year,
                  maxLength: 4,
                  keyboardType: TextInputType.number,
                  decoration: InputDecoration(
                    labelText: 'Year',
                    counterText: '',
                    errorText: _validYear ? null : 'Enter a four-digit year',
                  ),
                  onChanged: (_) => _filter(() {}, debounce: true),
                ),
                _filterMenu(
                  'Harm',
                  _harm,
                  HarmType.values,
                  harmLabel,
                  (value) => _harm = value,
                ),
                _filterMenu(
                  'Support',
                  _support,
                  Support.values,
                  supportLabel,
                  (value) => _support = value,
                ),
                _filterMenu(
                  'Contention',
                  _contention,
                  Contention.values,
                  contentionLabel,
                  (value) => _contention = value,
                ),
              ],
            ),
          ),
        if (_filtered)
          Align(
            alignment: AlignmentDirectional.centerStart,
            child: TextButton(
              onPressed: () => _filter(() {
                _search.clear();
                _area.clear();
                _year.clear();
                _harm = null;
                _support = null;
                _contention = null;
              }),
              child: const Text('Clear filters'),
            ),
          ),
        if (!_validYear)
          const Text('Enter a valid year to filter records.')
        else if (!_active ||
            snapshot.hasError &&
                snapshot.connectionState == ConnectionState.done) ...[
          const Text('Current records are unavailable'),
          ..._unavailable(snapshot.error),
        ] else if (page == null)
          const Center(
            child: CircularProgressIndicator(semanticsLabel: 'Loading records'),
          )
        else if (visible.isEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 16),
            child: Text(
              _filtered
                  ? 'No records match these filters'
                  : 'No public records',
            ),
          ),
        for (final record in visible)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: _RecordCard(
              record: record,
              selected: record.id == widget.location.publicId,
              open: () => _open(ReaderPage.detail, record.id),
            ),
          ),
        if (page != null)
          Padding(
            padding: const EdgeInsets.only(top: 8),
            child: Wrap(
              alignment: WrapAlignment.spaceBetween,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Text(
                  'Methodology ${page.methodologyVersion}',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: colors.onSurfaceVariant,
                  ),
                ),
                if (_previous.isNotEmpty)
                  TextButton(
                    onPressed: () => setState(() {
                      _cursor = _previous.removeLast();
                      _indexScroll.jumpTo(0);
                      _refresh();
                    }),
                    child: const Text('Previous records'),
                  ),
                if (page.nextCursor != null)
                  TextButton(
                    onPressed: () => setState(() {
                      _previous.add(_cursor);
                      if (_previous.length > 50) _previous.removeAt(0);
                      _cursor = page.nextCursor;
                      _indexScroll.jumpTo(0);
                      _refresh();
                    }),
                    child: const Text('Next records'),
                  ),
              ],
            ),
          ),
      ],
    );
  }

  Widget _searchControls(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    final search = TextField(
      key: const PageStorageKey('reader-search'),
      controller: _search,
      decoration: InputDecoration(
        labelText: 'Search records',
        prefixIcon: const Icon(Icons.search),
        counterText: '',
        filled: true,
        fillColor: colors.surface,
        contentPadding: const EdgeInsets.symmetric(
          horizontal: 12,
          vertical: 10,
        ),
        border: OutlineInputBorder(borderRadius: BorderRadius.circular(9)),
        enabledBorder: OutlineInputBorder(
          borderSide: BorderSide(color: colors.outlineVariant),
          borderRadius: BorderRadius.circular(9),
        ),
      ),
      maxLength: 100,
      onChanged: (_) => _filter(() {}, debounce: true),
    );
    final filters = Semantics(
      expanded: _showFilters,
      child: OutlinedButton.icon(
        key: const PageStorageKey('reader-filters'),
        style: OutlinedButton.styleFrom(
          foregroundColor: _showFilters
              ? colors.onPrimaryContainer
              : colors.onSurface,
          backgroundColor: _showFilters
              ? colors.primaryContainer
              : colors.surface,
          side: BorderSide(
            color: _showFilters ? colors.primary : colors.outlineVariant,
          ),
          minimumSize: const Size(0, 48),
          padding: const EdgeInsets.symmetric(horizontal: 12),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(9)),
        ),
        onPressed: () => setState(() => _showFilters = !_showFilters),
        icon: const Icon(Icons.tune, size: 19),
        label: const Text('Filters'),
      ),
    );
    return LayoutBuilder(
      builder: (context, constraints) {
        final scaler = MediaQuery.textScalerOf(context);
        if (constraints.maxWidth < scaler.scale(290)) {
          return Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [search, const SizedBox(height: 8), filters],
          );
        }
        return Row(
          children: [
            Expanded(child: search),
            const SizedBox(width: 8),
            filters,
          ],
        );
      },
    );
  }

  Widget _filterMenu<T extends Object>(
    String name,
    T? selected,
    List<T> values,
    String Function(T) label,
    ValueChanged<T?> set,
  ) => PopupMenuButton<int>(
    tooltip: 'Filter by ${name.toLowerCase()}',
    initialValue: selected == null ? -1 : values.indexOf(selected),
    onSelected: (index) =>
        _filter(() => set(index == -1 ? null : values[index])),
    itemBuilder: (context) => [
      const PopupMenuItem(value: -1, child: Text('Any')),
      for (final (index, value) in values.indexed)
        PopupMenuItem(value: index, child: Text(label(value))),
    ],
    child: Padding(
      padding: const EdgeInsets.symmetric(vertical: 12, horizontal: 8),
      child: Text(selected == null ? name : '$name · ${label(selected)}'),
    ),
  );
}

class _StatusBadge extends StatelessWidget {
  const _StatusBadge(this.label);

  final String label;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    return DecoratedBox(
      decoration: BoxDecoration(
        color: colors.primaryContainer,
        borderRadius: BorderRadius.circular(6),
      ),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        child: Text(
          label,
          textAlign: TextAlign.center,
          style: theme.textTheme.labelMedium?.copyWith(
            color: colors.onPrimaryContainer,
            fontWeight: FontWeight.w700,
          ),
        ),
      ),
    );
  }
}

class _RecordPrompt extends StatelessWidget {
  const _RecordPrompt();

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return LayoutBuilder(
      builder: (context, constraints) => SingleChildScrollView(
        child: ConstrainedBox(
          constraints: BoxConstraints(minHeight: constraints.maxHeight),
          child: Center(
            child: Padding(
              padding: const EdgeInsets.all(24),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Image.asset(
                    'assets/branding/record-dove.webp',
                    width: 440,
                    excludeFromSemantics: true,
                  ),
                  const SizedBox(height: 18),
                  Semantics(
                    header: true,
                    child: Text(
                      'Select a record',
                      style: theme.textTheme.headlineMedium,
                      textAlign: TextAlign.center,
                    ),
                  ),
                  const SizedBox(height: 9),
                  ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 310),
                    child: Text(
                      'Open a record to review its reports, sources and revisions.',
                      style: theme.textTheme.bodyLarge?.copyWith(
                        color: theme.colorScheme.onSurfaceVariant,
                      ),
                      textAlign: TextAlign.center,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _RecordCard extends StatelessWidget {
  const _RecordCard({
    required this.record,
    required this.selected,
    required this.open,
  });

  final IncidentSummary record;
  final bool selected;
  final VoidCallback open;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final colors = theme.colorScheme;
    final metadata = theme.textTheme.bodySmall?.copyWith(
      color: colors.onSurfaceVariant,
    );
    return Semantics(
      selected: selected,
      child: OutlinedButton(
        key: ValueKey(record.id),
        style: OutlinedButton.styleFrom(
          alignment: AlignmentDirectional.centerStart,
          backgroundColor: selected ? colors.primaryContainer : colors.surface,
          foregroundColor: colors.onSurface,
          padding: const EdgeInsets.all(17),
          shape: RoundedRectangleBorder(
            borderRadius: BorderRadius.circular(13),
          ),
          side: BorderSide(
            color: selected ? colors.primary : colors.outlineVariant,
          ),
        ),
        onPressed: open,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(
                  Icons.place_outlined,
                  size: 16,
                  color: colors.onSurfaceVariant,
                ),
                const SizedBox(width: 5),
                Expanded(
                  child: Text(
                    '${record.region ?? 'Area unknown'} · ${periodLabel(record.eventPeriod)}',
                    style: metadata,
                  ),
                ),
                Icon(Icons.chevron_right, size: 18, color: colors.primary),
              ],
            ),
            const SizedBox(height: 8),
            Text(record.title, style: theme.textTheme.titleLarge),
            if (record.harmTypes.isNotEmpty) ...[
              const SizedBox(height: 8),
              Wrap(
                spacing: 6,
                runSpacing: 4,
                children: [
                  for (final harm in record.harmTypes)
                    DecoratedBox(
                      decoration: BoxDecoration(
                        color: colors.primaryContainer,
                        borderRadius: BorderRadius.circular(5),
                      ),
                      child: Padding(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 8,
                          vertical: 3,
                        ),
                        child: Text(
                          harmLabel(harm),
                          style: theme.textTheme.labelMedium?.copyWith(
                            color: colors.onPrimaryContainer,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                    ),
                ],
              ),
            ],
            const SizedBox(height: 6),
            Divider(color: colors.outlineVariant),
            const SizedBox(height: 2),
            Text(
              [
                ...record.supportLabels.map(supportLabel),
                ...record.contentionLabels.map(contentionLabel),
              ].join(' · '),
              style: metadata,
            ),
          ],
        ),
      ),
    );
  }
}

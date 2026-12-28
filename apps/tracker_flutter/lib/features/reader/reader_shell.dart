import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:reader_contract/reader_models.dart';

import '../review/review_entry.dart';
import 'reader_content.dart';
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
    final demo = widget.environment == 'demo';
    return LayoutBuilder(
      builder: (context, size) {
        final scaler = MediaQuery.textScalerOf(context);
        final width = size.maxWidth / (scaler.scale(16) / 16);
        final rail = width >= 600 && size.maxHeight >= 420;
        final split = rail && width >= 1024;
        return Scaffold(
          appBar: AppBar(
            toolbarHeight: scaler.scale(kToolbarHeight),
            title: const Text('The Human Record', maxLines: 2),
            actions: [
              if (desktopReviewAvailable)
                TextButton(
                  onPressed: () => _open(ReaderPage.review),
                  child: const Text('Reviewer workspace'),
                ),
            ],
          ),
          bottomNavigationBar: rail
              ? null
              : SafeArea(
                  top: false,
                  child: Center(
                    heightFactor: 1,
                    child: Wrap(
                      alignment: WrapAlignment.center,
                      children: [
                        for (final (i, destination) in _destinations.indexed)
                          Semantics(
                            selected: i == selected,
                            child: TextButton(
                              style: TextButton.styleFrom(
                                backgroundColor: i == selected
                                    ? Theme.of(context)
                                          .colorScheme
                                          .secondaryContainer
                                    : null,
                              ),
                              onPressed: () => _open(destination.$1),
                              child: Text(destination.$3),
                            ),
                          ),
                      ],
                    ),
                  ),
                ),
          body: SafeArea(
            bottom: rail,
            child: Column(
              children: [
                if (demo || widget.environment == 'staging')
                  Padding(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 16,
                      vertical: 6,
                    ),
                    child: Text(
                      demo
                          ? (widget.fixture
                                ? 'Demo build · Fictional records'
                                : 'Private demo · Reviewed records')
                          : 'Staging build',
                      textAlign: TextAlign.center,
                    ),
                  ),
                Expanded(
                  child: Row(
                    children: [
                      if (rail) ...[
                        NavigationRail(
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
                        const VerticalDivider(width: 1),
                      ],
                      Expanded(child: _body(split)),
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

  Widget _body(bool split) {
    final page = widget.location.page;
    final back = Align(
      alignment: AlignmentDirectional.centerStart,
      child: TextButton.icon(
        onPressed: () => _open(ReaderPage.records),
        icon: const BackButtonIcon(),
        label: const Text('Back to records'),
      ),
    );
    if (page == ReaderPage.corrections) {
      return const ReaderScrollPage(
        storageKey: 'corrections',
        title: 'Requesting a correction',
        children: [
          Text(
            'When private correction intake is available, include the public record '
            'reference, the source and the change you are requesting. Omit '
            'personal details and identifying material.',
          ),
          SizedBox(height: 12),
          Text('Correction intake is currently unavailable.'),
        ],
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
            ? const ReaderScrollPage(
                title: 'Select a record',
                children: [
                  Text(
                    'Open a record to review its reports, sources and revisions.',
                  ),
                ],
              )
            : FutureBuilder<IncidentDetail>(
                future: _detailRequest,
                builder: (context, snapshot) =>
                    _record(snapshot, split ? null : back),
              );
        if (!split) return page == ReaderPage.records ? _index(index) : content;
        return Row(
          children: [
            SizedBox(width: 340, child: _index(index)),
            const VerticalDivider(width: 1),
            Expanded(child: content),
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
          openCorrections: () => _open(ReaderPage.corrections),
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

  Widget _index(AsyncSnapshot<IncidentPage> snapshot) {
    final page = _active && snapshot.connectionState == ConnectionState.done
        ? snapshot.data
        : null;
    final visible = page?.items ?? const <IncidentSummary>[];
    return ReaderScrollPage(
      storageKey: 'records',
      controller: _indexScroll,
      title: 'Public records',
      children: [
        const Text(
          'Reviewed source accounts. See methodology for coverage and limitations.',
        ),
        TextField(
          key: const PageStorageKey('reader-search'),
          controller: _search,
          decoration: const InputDecoration(
            labelText: 'Search records',
            prefixIcon: Icon(Icons.search),
            counterText: '',
          ),
          maxLength: 100,
          onChanged: (_) => _filter(() {}, debounce: true),
        ),
        ExpansionTile(
          key: const PageStorageKey('reader-filters'),
          title: const Text('Filters'),
          children: [
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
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
          ],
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
            padding: const EdgeInsets.only(top: 8),
            child: Semantics(
              selected: record.id == widget.location.publicId,
              child: OutlinedButton(
                key: ValueKey(record.id),
                style: OutlinedButton.styleFrom(
                  alignment: AlignmentDirectional.centerStart,
                  padding: const EdgeInsets.all(12),
                  backgroundColor: record.id == widget.location.publicId
                      ? Theme.of(context).colorScheme.secondaryContainer
                      : null,
                ),
                onPressed: () => _open(ReaderPage.detail, record.id),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      record.title,
                      style: Theme.of(context).textTheme.titleMedium,
                    ),
                    Text(
                      '${record.region ?? 'Area unknown'} · ${periodLabel(record.eventPeriod)}',
                    ),
                    Text(
                      [
                        ...record.harmTypes.map(harmLabel),
                        ...record.supportLabels.map(supportLabel),
                        ...record.contentionLabels.map(contentionLabel),
                      ].join(' · '),
                    ),
                  ],
                ),
              ),
            ),
          ),
        if (page != null) ...[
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
          Text('Methodology ${page.methodologyVersion}'),
        ],
      ],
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

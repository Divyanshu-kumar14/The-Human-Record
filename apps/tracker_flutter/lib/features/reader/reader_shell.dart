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
    required this.load,
    required this.open,
    super.key,
  });

  final String environment;
  final ReaderLocation location;
  final ReaderLoader? load;
  final ValueChanged<ReaderLocation> open;

  @override
  State<ReaderShell> createState() => _ReaderShellState();
}

class _ReaderShellState extends State<ReaderShell> {
  final _search = TextEditingController();
  late Future<ReaderData>? _request = _load();

  Future<ReaderData>? _load() => switch (widget.load) {
    final load? => Future.sync(load),
    null => null,
  };
  String _query = '';
  String? _region;
  int? _year;
  HarmType? _harm;
  Support? _support;
  Contention? _contention;
  int _pageCount = 1;

  bool get _filtered =>
      _query.isNotEmpty ||
      _region != null ||
      _year != null ||
      _harm != null ||
      _support != null ||
      _contention != null;

  void _open(ReaderPage page, [String? id]) =>
      widget.open(ReaderLocation(page, id));

  void _filter(VoidCallback change) => setState(() {
    change();
    _pageCount = 1;
  });

  @override
  void dispose() {
    _search.dispose();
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
                      demo ? 'Demo build · Fictional records' : 'Staging build',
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
                      Expanded(
                        child: FutureBuilder<ReaderData>(
                          future: _request,
                          builder: (context, snapshot) =>
                              _body(snapshot, split),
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

  Widget _body(AsyncSnapshot<ReaderData> snapshot, bool split) {
    final page = widget.location.page;
    final data = snapshot.connectionState == ConnectionState.done
        ? snapshot.data
        : null;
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
    if (snapshot.connectionState == ConnectionState.waiting) {
      return const Center(
        child: CircularProgressIndicator(semanticsLabel: 'Loading records'),
      );
    }
    if (page == ReaderPage.methodology) {
      return MethodologyContent(methodology: data?.methodology);
    }
    if (data == null) {
      return ReaderScrollPage(
        title: 'Current records are unavailable',
        beforeTitle: page == ReaderPage.detail ? back : null,
        children: [
          const Text('Current evidence could not be loaded.'),
          if (widget.load != null)
            Align(
              alignment: AlignmentDirectional.centerStart,
              child: TextButton(
                onPressed: () {
                  final request = _load();
                  setState(() {
                    _request = request;
                  });
                },
                child: const Text('Try again'),
              ),
            ),
        ],
      );
    }

    final id = widget.location.publicId;
    final detail = data.details[id];
    final content = switch (page) {
      ReaderPage.records => const ReaderScrollPage(
        title: 'Select a record',
        children: [
          Text('Open a record to review its reports, sources and revisions.'),
        ],
      ),
      _ when data.withdrawn.containsKey(id) => ReaderScrollPage(
        title: 'Record withdrawn',
        beforeTitle: split ? null : back,
        children: const [
          Text('This record has been withdrawn from public access.'),
        ],
      ),
      _ when detail != null => IncidentContent(
        detail: detail,
        back: split ? null : back,
        openCorrections: () => _open(ReaderPage.corrections),
      ),
      _ => ReaderScrollPage(
        title: 'Record unavailable',
        beforeTitle: split ? null : back,
        children: const [],
      ),
    };
    if (!split) return page == ReaderPage.records ? _index(data) : content;
    return Row(
      children: [
        SizedBox(width: 340, child: _index(data)),
        const VerticalDivider(width: 1),
        Expanded(child: content),
      ],
    );
  }

  Widget _index(ReaderData data) {
    final all = [for (final page in data.pages) ...page.items];
    final candidates = _filtered
        ? all
        : [for (final page in data.pages.take(_pageCount)) ...page.items];
    final visible = candidates.where((record) {
      final year = _year;
      final start = _dateYear(record.eventPeriod.start);
      final end = _dateYear(record.eventPeriod.end) ?? start;
      return (_region == null || _region == record.region) &&
          (_harm == null || record.harmTypes.contains(_harm)) &&
          (_support == null || record.supportLabels.contains(_support)) &&
          (_contention == null ||
              record.contentionLabels.contains(_contention)) &&
          (year == null || start != null && start <= year && year <= end!) &&
          (_query.isEmpty ||
              record.title.toLowerCase().contains(_query) ||
              (record.region?.toLowerCase().contains(_query) ?? false));
    }).toList();
    final regions = {for (final item in all) ?item.region}.toList()..sort();
    final years = {
      for (final item in all)
        if (_dateYear(item.eventPeriod.start) case final start?)
          for (
            var year = start;
            year <= (_dateYear(item.eventPeriod.end) ?? start);
            year++
          )
            year,
    }.toList()..sort();

    return ReaderScrollPage(
      storageKey: 'records',
      title: 'Public records',
      children: [
        TextField(
          key: const ValueKey('reader-search'),
          controller: _search,
          decoration: const InputDecoration(
            labelText: 'Search records',
            prefixIcon: Icon(Icons.search),
          ),
          onChanged: (value) =>
              _filter(() => _query = value.trim().toLowerCase()),
        ),
        ExpansionTile(
          title: const Text('Filters'),
          children: [
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Wrap(
                spacing: 8,
                children: [
                  _filterMenu(
                    'Area',
                    _region,
                    regions,
                    (value) => value,
                    (value) => _region = value,
                  ),
                  _filterMenu(
                    'Year',
                    _year,
                    years,
                    (value) => '$value',
                    (value) => _year = value,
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
                _query = '';
                _region = null;
                _year = null;
                _harm = null;
                _support = null;
                _contention = null;
              }),
              child: const Text('Clear filters'),
            ),
          ),
        if (all.isEmpty)
          const Padding(
            padding: EdgeInsets.only(top: 16),
            child: Text('No public records'),
          )
        else if (visible.isEmpty)
          const Padding(
            padding: EdgeInsets.only(top: 16),
            child: Text('No records match these filters'),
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
        if (!_filtered && _pageCount < data.pages.length)
          TextButton(
            onPressed: () => setState(() => _pageCount++),
            child: const Text('Load more records'),
          ),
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

int? _dateYear(String? date) =>
    date == null ? null : int.parse(date.substring(0, 4));

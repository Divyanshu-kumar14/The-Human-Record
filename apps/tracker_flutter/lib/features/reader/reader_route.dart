import 'package:material_ui/material_ui.dart';

import 'reader_data.dart';
import 'reader_shell.dart';

enum ReaderPage { records, detail, methodology, corrections, missing }

final class ReaderLocation {
  const ReaderLocation(this.page, [this.publicId]);

  factory ReaderLocation.fromUri(Uri uri) {
    final segments = uri.pathSegments;
    if (segments.length == 2 &&
        segments.first == 'records' &&
        _publicId.hasMatch(segments.last)) {
      return ReaderLocation(ReaderPage.detail, segments.last);
    }
    return ReaderLocation(switch (uri.path) {
      '' || '/' || '/records' => ReaderPage.records,
      '/methodology' => ReaderPage.methodology,
      '/corrections' => ReaderPage.corrections,
      _ => ReaderPage.missing,
    });
  }

  static final _publicId = RegExp(r'^r_[a-z0-9]{16}$');

  final ReaderPage page;
  final String? publicId;

  Uri get uri => Uri(
    path: switch (page) {
      ReaderPage.records => '/',
      ReaderPage.detail => '/records/$publicId',
      ReaderPage.methodology => '/methodology',
      ReaderPage.corrections => '/corrections',
      ReaderPage.missing => '/not-found',
    },
  );
}

final class ReaderRouteParser extends RouteInformationParser<ReaderLocation> {
  const ReaderRouteParser();

  @override
  Future<ReaderLocation> parseRouteInformation(
    RouteInformation routeInformation,
  ) async => ReaderLocation.fromUri(routeInformation.uri);

  @override
  RouteInformation restoreRouteInformation(ReaderLocation configuration) =>
      RouteInformation(uri: configuration.uri);
}

final class ReaderRouter extends RouterDelegate<ReaderLocation>
    with ChangeNotifier, PopNavigatorRouterDelegateMixin<ReaderLocation> {
  ReaderRouter({required this.environment, required this.load});

  final String environment;
  final ReaderLoader? load;

  @override
  final GlobalKey<NavigatorState> navigatorKey = GlobalKey<NavigatorState>();

  ReaderLocation _location = const ReaderLocation(ReaderPage.records);

  @override
  ReaderLocation get currentConfiguration => _location;

  @override
  Future<void> setNewRoutePath(ReaderLocation configuration) async {
    _location = configuration;
  }

  void _open(ReaderLocation location) {
    if (_location.uri == location.uri) return;
    _location = location;
    notifyListeners();
  }

  @override
  Future<bool> popRoute() async {
    if (await navigatorKey.currentState?.maybePop() ?? false) return true;
    if (_location.page == ReaderPage.records) return false;
    _open(const ReaderLocation(ReaderPage.records));
    return true;
  }

  @override
  Widget build(BuildContext context) => Navigator(
    key: navigatorKey,
    pages: [
      MaterialPage<void>(
        key: const ValueKey('public-reader'),
        child: ReaderShell(
          environment: environment,
          location: _location,
          load: load,
          open: (location) {
            Router.navigate(context, () => _open(location));
          },
        ),
      ),
    ],
    onDidRemovePage: (_) {},
  );
}

import 'package:material_ui/material_ui.dart';

import '../review/review_entry.dart';
import 'reader_data.dart';
import 'reader_shell.dart';

enum ReaderPage { records, detail, methodology, corrections, review, missing }

final class ReaderLocation {
  const ReaderLocation(this.page, [this.publicId]);

  factory ReaderLocation.fromUri(Uri uri) {
    if (uri.hasScheme || uri.hasAuthority || uri.hasQuery || uri.hasFragment) {
      return const ReaderLocation(ReaderPage.missing);
    }
    final segments = uri.pathSegments;
    if (segments.length == 2 &&
        segments.first == 'records' &&
        isPublicId(segments.last)) {
      return ReaderLocation(ReaderPage.detail, segments.last);
    }
    return ReaderLocation(switch (uri.path) {
      '' || '/' || '/records' => ReaderPage.records,
      '/methodology' => ReaderPage.methodology,
      '/corrections' => ReaderPage.corrections,
      '/review' => ReaderPage.review,
      _ => ReaderPage.missing,
    });
  }

  final ReaderPage page;
  final String? publicId;

  Uri get uri => Uri(
    path: switch (page) {
      ReaderPage.records => '/',
      ReaderPage.detail => '/records/$publicId',
      ReaderPage.methodology => '/methodology',
      ReaderPage.corrections => '/corrections',
      ReaderPage.review => '/review',
      ReaderPage.missing => '/not-found',
    },
  );
}

final class ReaderRouteParser extends RouteInformationParser<ReaderLocation> {
  const ReaderRouteParser({this.androidAppLinkHost = ''});

  final String androidAppLinkHost;

  @override
  Future<ReaderLocation> parseRouteInformation(
    RouteInformation routeInformation,
  ) async {
    final uri = routeInformation.uri;
    if (!uri.hasScheme && !uri.hasAuthority) return ReaderLocation.fromUri(uri);
    if (androidAppLinkHost.isNotEmpty &&
        uri.scheme == 'https' &&
        uri.authority == androidAppLinkHost &&
        !uri.hasQuery &&
        !uri.hasFragment) {
      final location = ReaderLocation.fromUri(Uri(path: uri.path));
      if (location.page == ReaderPage.detail) return location;
    }
    return const ReaderLocation(ReaderPage.missing);
  }

  @override
  RouteInformation restoreRouteInformation(ReaderLocation configuration) =>
      RouteInformation(uri: configuration.uri);
}

final class ReaderRouter extends RouterDelegate<ReaderLocation>
    with ChangeNotifier, PopNavigatorRouterDelegateMixin<ReaderLocation> {
  ReaderRouter({
    required this.environment,
    required this.source,
    required this.fixture,
  });

  final String environment;
  final ReaderSource source;
  final bool fixture;

  @override
  final GlobalKey<NavigatorState> navigatorKey = GlobalKey<NavigatorState>();

  ReaderLocation _location = const ReaderLocation(ReaderPage.records);
  Future<bool> Function()? _leaveReview;

  @override
  ReaderLocation get currentConfiguration => _location;

  @override
  Future<void> setNewRoutePath(ReaderLocation configuration) async {
    if (_location.page == ReaderPage.review &&
        configuration.page != ReaderPage.review &&
        !(await _leaveReview?.call() ?? true)) {
      notifyListeners();
      return;
    }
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
    if (_location.page == ReaderPage.review &&
        !(await _leaveReview?.call() ?? true)) {
      return true;
    }
    _open(const ReaderLocation(ReaderPage.records));
    return true;
  }

  @override
  Widget build(BuildContext context) => Navigator(
    key: navigatorKey,
    pages: [
      if (_location.page == ReaderPage.review)
        MaterialPage<void>(
          key: const ValueKey('review-workspace'),
          child: ReviewEntry(
            environment: environment,
            exit: () => Router.navigate(
              context,
              () => _open(const ReaderLocation(ReaderPage.records)),
            ),
            registerLeave: (guard) => _leaveReview = guard,
          ),
        )
      else
        MaterialPage<void>(
          key: const ValueKey('public-reader'),
          child: ReaderShell(
            environment: environment,
            location: _location,
            source: source,
            fixture: fixture,
            open: (location) {
              Router.navigate(context, () => _open(location));
            },
          ),
        ),
    ],
    onDidRemovePage: (_) {},
  );
}

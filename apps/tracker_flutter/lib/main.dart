import 'package:flutter/foundation.dart';
import 'package:flutter_web_plugins/url_strategy.dart';
import 'package:material_ui/material_ui.dart';

import 'app/app_config.dart';
import 'features/reader/reader_api.dart';
import 'features/reader/reader_data.dart';
import 'features/reader/reader_route.dart';

void main() {
  usePathUrlStrategy();
  runApp(const TrackerApp(config: buildConfig));
}

class TrackerApp extends StatefulWidget {
  const TrackerApp({required this.config, this.load, this.source, super.key});

  final AppConfig config;
  final ReaderLoader? load;
  final ReaderSource? source;

  @override
  State<TrackerApp> createState() => _TrackerAppState();
}

class _TrackerAppState extends State<TrackerApp> {
  late final ReaderSource _source =
      widget.source ??
      (widget.load == null
          ? ReaderApi(
              Uri.parse(widget.config.apiOrigin),
              environment: widget.config.environment,
            )
          : FixtureReader(widget.load!));
  late final ReaderRouter _router = ReaderRouter(
    environment: widget.config.environment,
    source: _source,
    fixture: widget.load != null,
  );

  @override
  void dispose() {
    _router.dispose();
    _source.close();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    ThemeData theme(Brightness brightness, {double contrast = 0}) => ThemeData(
      colorScheme: ColorScheme.fromSeed(
        seedColor: const Color(0xFF345878),
        brightness: brightness,
        contrastLevel: contrast,
      ),
    );
    return MaterialApp.router(
      title: 'The Human Record',
      theme: theme(Brightness.light),
      darkTheme: theme(Brightness.dark),
      highContrastTheme: theme(Brightness.light, contrast: 1),
      highContrastDarkTheme: theme(Brightness.dark, contrast: 1),
      routerDelegate: _router,
      routeInformationParser: ReaderRouteParser(
        appLinkHost: kIsWeb
            ? ''
            : switch (defaultTargetPlatform) {
                TargetPlatform.android => widget.config.androidAppLinkHost,
                TargetPlatform.iOS => widget.config.iosAppLinkHost,
                _ => '',
              },
      ),
    );
  }
}

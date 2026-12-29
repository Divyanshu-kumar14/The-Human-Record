import 'package:flutter/foundation.dart';
import 'package:flutter_web_plugins/url_strategy.dart';
import 'package:material_ui/material_ui.dart';

import 'app/app_config.dart';
import 'features/reader/reader_api.dart';
import 'features/reader/reader_data.dart';
import 'features/reader/reader_route.dart';

void main() {
  usePathUrlStrategy();
  runApp(
    TrackerApp(
      config: buildConfig,
      load: buildConfig.useDemoFixture ? loadDemoReader : null,
    ),
  );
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
    ThemeData theme(Brightness brightness, {double contrast = 0}) {
      final paper = brightness == Brightness.light && contrast == 0;
      const burgundy = Color(0xFFAC1C2C);
      final colors = ColorScheme.fromSeed(
        seedColor: burgundy,
        brightness: brightness,
        contrastLevel: contrast,
        primary: paper ? burgundy : null,
        surface: paper ? const Color(0xFFFFFDFB) : null,
        onSurface: paper ? const Color(0xFF281D1D) : null,
        onSurfaceVariant: paper ? const Color(0xFF706463) : null,
        outlineVariant: paper ? const Color(0xFFE6DCDA) : null,
        primaryContainer: paper ? const Color(0xFFFBE8E6) : null,
        onPrimaryContainer: paper ? burgundy : null,
      );
      final base = ThemeData(
        colorScheme: colors,
        scaffoldBackgroundColor: paper ? const Color(0xFFFBF7F4) : null,
        fontFamily: 'DMSans',
      );
      final text = base.textTheme;
      return base.copyWith(
        textTheme: text.copyWith(
          headlineLarge: text.headlineLarge?.copyWith(
            fontFamily: 'Fraunces',
            fontWeight: FontWeight.w700,
          ),
          headlineMedium: text.headlineMedium?.copyWith(
            fontFamily: 'Fraunces',
            fontWeight: FontWeight.w700,
          ),
          titleLarge: text.titleLarge?.copyWith(
            fontFamily: 'Fraunces',
            fontWeight: FontWeight.w700,
          ),
        ),
      );
    }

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

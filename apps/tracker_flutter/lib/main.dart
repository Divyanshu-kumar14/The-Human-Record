import 'package:material_ui/material_ui.dart';

import 'app/app_config.dart';
import 'features/reader/reader_data.dart';
import 'features/reader/reader_route.dart';

void main() => runApp(TrackerApp(
  config: buildConfig,
  load: const String.fromEnvironment('APP_ENV', defaultValue: 'demo') == 'demo' ? loadDemoReader : null,
));

class TrackerApp extends StatefulWidget {
  const TrackerApp({required this.config, this.load, super.key});

  final AppConfig config;
  final ReaderLoader? load;

  @override
  State<TrackerApp> createState() => _TrackerAppState();
}

class _TrackerAppState extends State<TrackerApp> {
  late final ReaderRouter _router = ReaderRouter(environment: widget.config.environment, load: widget.load);

  @override
  void dispose() {
    _router.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    const seed = Color(0xFF345878);
    return MaterialApp.router(
      title: 'The Human Record',
      theme: ThemeData(colorScheme: ColorScheme.fromSeed(seedColor: seed)),
      darkTheme: ThemeData(
        colorScheme: ColorScheme.fromSeed(
          seedColor: seed,
          brightness: Brightness.dark,
        ),
      ),
      routerDelegate: _router,
      routeInformationParser: const ReaderRouteParser(),
    );
  }
}

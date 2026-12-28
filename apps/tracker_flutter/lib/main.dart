import 'package:material_ui/material_ui.dart';

import 'app/app_config.dart';
import 'features/reader/reader_shell.dart';

void main() => runApp(const TrackerApp(config: buildConfig));

class TrackerApp extends StatelessWidget {
  const TrackerApp({required this.config, super.key});

  final AppConfig config;

  @override
  Widget build(BuildContext context) {
    const seed = Color(0xFF345878);
    return MaterialApp(
      title: 'The Human Record',
      theme: ThemeData(colorScheme: ColorScheme.fromSeed(seedColor: seed)),
      darkTheme: ThemeData(
        colorScheme: ColorScheme.fromSeed(
          seedColor: seed,
          brightness: Brightness.dark,
        ),
      ),
      home: ReaderShell(environment: config.environment),
    );
  }
}

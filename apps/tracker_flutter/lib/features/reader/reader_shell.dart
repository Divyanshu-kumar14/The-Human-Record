import 'package:material_ui/material_ui.dart';

class ReaderShell extends StatelessWidget {
  const ReaderShell({required this.environment, super.key});

  final String environment;

  @override
  Widget build(BuildContext context) {
    final label = switch (environment) {
      'demo' => 'Demo build',
      'staging' => 'Staging build',
      _ => 'Reader setup in progress',
    };
    return Scaffold(
      appBar: AppBar(title: const Text('The Human Record')),
      body: SafeArea(
        child: Center(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Text(label, textAlign: TextAlign.center),
          ),
        ),
      ),
    );
  }
}

import 'package:flutter/foundation.dart'
    show kIsWeb, defaultTargetPlatform, TargetPlatform;
import 'package:material_ui/material_ui.dart';

import 'review_api.dart';
import 'review_workspace.dart';

bool get desktopReviewAvailable =>
    kIsWeb &&
    const {
      TargetPlatform.linux,
      TargetPlatform.macOS,
      TargetPlatform.windows,
    }.contains(defaultTargetPlatform);

class ReviewEntry extends StatefulWidget {
  const ReviewEntry({
    required this.environment,
    required this.exit,
    required this.registerLeave,
    super.key,
  });
  final String environment;
  final VoidCallback exit;
  final ValueChanged<Future<bool> Function()?> registerLeave;

  @override
  State<ReviewEntry> createState() => _ReviewEntryState();
}

class _ReviewEntryState extends State<ReviewEntry> {
  late final ReviewApi _api = ReviewApi(
    Uri.base,
    environment: widget.environment,
  );

  @override
  Widget build(BuildContext context) {
    if (!desktopReviewAvailable || Uri.base.scheme != 'https') {
      return Scaffold(
        appBar: AppBar(title: const Text('Reviewer workspace')),
        body: Center(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Text(
                  'Open the reviewer workspace in a desktop browser over HTTPS.',
                ),
                const SizedBox(height: 16),
                FilledButton(
                  onPressed: widget.exit,
                  child: const Text('Return to reader'),
                ),
              ],
            ),
          ),
        ),
      );
    }
    return ReviewWorkspace(
      api: _api,
      exit: widget.exit,
      registerLeave: widget.registerLeave,
    );
  }
}

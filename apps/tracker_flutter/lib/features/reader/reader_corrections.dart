import 'package:material_ui/material_ui.dart';

import '../../app/request_key.dart';
import 'reader_api.dart';
import 'reader_content.dart';
import 'reader_data.dart';

class ReaderCorrections extends StatefulWidget {
  const ReaderCorrections({required this.api, this.publicId, super.key});

  final ReaderApi? api;
  final String? publicId;

  @override
  State<ReaderCorrections> createState() => _ReaderCorrectionsState();
}

class _ReaderCorrectionsState extends State<ReaderCorrections> {
  late final _record = TextEditingController(text: widget.publicId);
  final _description = TextEditingController();
  late Future<bool>? _available = widget.api?.correctionIntake();
  String? _key;
  String? _reference;
  String? _message;
  bool _urgent = false;
  bool _sending = false;

  @override
  void dispose() {
    _record.dispose();
    _description.dispose();
    super.dispose();
  }

  Future<void> _submit(ReaderApi api) async {
    final record = _record.text.trim();
    final description = _description.text.trim();
    if (!isPublicId(record) || description.runes.length < 10) {
      setState(
        () => _message = 'Enter a record reference and at least 10 characters.',
      );
      return;
    }
    setState(() {
      _sending = true;
      _message = null;
    });
    try {
      final reference = await api.submitCorrection(
        publicId: record,
        description: description,
        urgent: _urgent,
        key: _key ??= uuid(),
      );
      if (!mounted) return;
      _description.clear();
      setState(() => _reference = reference);
    } on ReaderFailure catch (error) {
      if (mounted) setState(() => _message = error.message);
    } finally {
      if (mounted) setState(() => _sending = false);
    }
  }

  @override
  Widget build(BuildContext context) => FutureBuilder<bool>(
    future: _available,
    builder: (context, snapshot) {
      final api = widget.api;
      return ReaderScrollPage(
        title: 'Requesting a correction',
        children: [
          const Text(
            'Describe the issue and include the record reference. Omit names, '
            'contact details, identifying material and private links.',
          ),
          const SizedBox(height: 12),
          if (_reference case final reference?)
            Semantics(
              liveRegion: true,
              child: SelectableText(
                'Received privately. Save this reference: $reference',
              ),
            )
          else if (snapshot.connectionState == ConnectionState.waiting)
            const Text('Checking correction intake…')
          else if (snapshot.data != true || api == null) ...[
            const Text('Correction intake is currently unavailable.'),
            const Text('Use your private pilot contact.'),
            if (api != null)
              TextButton(
                onPressed: () =>
                    setState(() => _available = api.correctionIntake()),
                child: const Text('Check availability'),
              ),
          ] else ...[
            TextField(
              controller: _record,
              enabled: !_sending,
              autocorrect: false,
              enableSuggestions: false,
              maxLength: 18,
              onChanged: (_) => _key = null,
              decoration: const InputDecoration(labelText: 'Record reference'),
            ),
            TextField(
              controller: _description,
              enabled: !_sending,
              autocorrect: false,
              enableSuggestions: false,
              minLines: 3,
              maxLines: 6,
              maxLength: 800,
              onChanged: (_) => _key = null,
              decoration: const InputDecoration(
                labelText: 'Correction description',
              ),
            ),
            CheckboxListTile(
              title: const Text('Urgent privacy or safety concern'),
              value: _urgent,
              onChanged: _sending
                  ? null
                  : (value) => setState(() {
                      _urgent = value ?? false;
                      _key = null;
                    }),
            ),
            if (_message case final message?)
              Semantics(liveRegion: true, child: Text(message)),
            FilledButton(
              onPressed: _sending ? null : () => _submit(api),
              child: Text(_sending ? 'Sending…' : 'Submit privately'),
            ),
          ],
        ],
      );
    },
  );
}

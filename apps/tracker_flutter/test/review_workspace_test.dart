import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:tracker_flutter/app/api_compatibility.dart';
import 'package:tracker_flutter/features/review/review_api.dart';
import 'package:tracker_flutter/features/review/review_editor.dart';
import 'package:tracker_flutter/features/review/review_workspace.dart';

import 'api_fixture.dart';

const claimId = '00000000-0000-4000-8000-000000000001';
const versionId = '00000000-0000-4000-8000-000000000002';
const spanId = '00000000-0000-4000-8000-000000000003';

class FakeReview {
  bool revoked = false;
  bool rolledBack = false;
  bool blocked = false;
  bool approved = false;
  bool publisher = false;
  bool published = false;
  bool publicationPaused = false;
  bool interrupted = false;
  bool conflict = false;
  int revision = 1;
  int writes = 0;
  int receipts = 0;
  String? key;

  http.Response response(Object value, [int status = 200]) =>
      http.Response(jsonEncode(value), status, headers: compatibleHeaders);

  ReviewObject detail() => {
    'claim': {
      'claim_id': claimId,
      'revision': revision,
      'harm_type': 'killed',
      'population': 'civilian',
      'scope': 'aggregate',
      'value_kind': 'exact',
      'lower_bound': '3',
      'upper_bound': '3',
      'qualifier': 'reported',
      'event_date_precision': 'unknown',
      'original_expression': '3',
    },
    'refs': {
      'incident': null,
      'evidence': [
        {
          'claim_id': claimId,
          'claim_revision': revision,
          'span_id': spanId,
          'version_id': versionId,
          'source_id': 'Synthetic source',
          'relationship': 'supports',
          'eligible': !blocked,
        },
      ],
      'members': [],
      'flags': [],
      'matches': [],
      'attribution_links': [],
    },
    'preview': {
      'harm_type': 'killed',
      'lower_bound': '3',
      'support': 'single_origin',
      'contention': 'no_conflict_identified',
      'attribution': [],
    },
    'review': {
      'state': approved ? 'approved' : 'needs_review',
      'latest_decision': approved ? 'decision-id' : null,
      'primary': approved ? 'decision-id' : null,
      'primary_actor': approved ? 'reviewer' : null,
      'eligible': approved,
    },
    'input_hash': 'input-$revision',
    'preview_hash': 'preview-$revision',
    'blockers': blocked ? ['evidence_unavailable'] : [],
    'requires_second': false,
    'lifecycle': 'unassigned',
    'publication': published ? 'published' : 'unpublished',
    if (publisher)
      'publication_detail': {
        'state': published ? 'published' : 'unpublished',
        'public_id': published ? 'r_1234567890123456' : null,
        'revision': published ? 1 : null,
        'hash': 'release-hash',
        'blockers': [
          if (!approved) 'current_approval_required',
          if (publicationPaused) 'publication_paused',
          if (published) 'already_published',
        ],
        'preview': {'description': 'Reviewed projection'},
      },
    'matches': [],
    'lineage': [],
    'accounts': [],
    'assessments': [],
    'attributions': [],
    'excerpts': [
      {
        'claim_id': claimId,
        'span_id': spanId,
        'version_id': versionId,
        'excerpt': 'Synthetic permitted excerpt',
      },
    ],
  };

  ReviewApi api() => ReviewApi(
    Uri.parse('https://record.example'),
    client: MockClient((request) async {
      expect(request.headers['x-review-workspace'], '1');
      expect(request.headers['x-tracker-build'], trackerBuild);
      expect(request.headers['x-tracker-environment'], 'demo');
      if (rolledBack) {
        expect(request.url.path, '/internal/v1/review-session');
        return http.Response('{"detail":"Not Found"}', 404);
      }
      if (revoked) return response({'detail': 'session_invalid'}, 401);
      if (request.url.path == '/internal/v1/review-session') {
        return response({
          'actor_id': 'reviewer',
          'roles': ['reviewer', if (publisher) 'publisher'],
        });
      }
      if (request.url.path == '/internal/v1/source-health') {
        return response({
          'items': [
            {
              'source_id': 'synthetic-source',
              'organization': 'Synthetic source',
              'owner': 'Synthetic editor',
              'state': 'active',
              'documents': 1,
              'captured_versions': 2,
              'monitored_documents': 1,
              'unavailable_documents': 0,
              'unchecked_or_unhealthy_documents': 1,
              'unmonitored_public_links': 0,
              'pending_followups': 1,
              'policy_version': 'test-1',
              'retention_days': 30,
            },
          ],
          'next': null,
          'coverage': 'English only',
        });
      }
      if (request.url.path == '/internal/v1/source-followups') {
        return response({
          'items': [
            {
              'job_id': 123,
              'source_id': 'synthetic-source',
              'owner': 'Synthetic editor',
              'reason': 'source_version_changed',
              'affected_links': 1,
            },
          ],
          'next': null,
        });
      }
      if (request.url.path == '/internal/v1/source-followups/123/claims') {
        return response({
          'items': [
            {
              'claim_id': claimId,
              'claim_revision': 1,
              'version_id': versionId,
              'latest_revision': 2,
            },
          ],
          'next': null,
        });
      }
      if (request.url.path == '/internal/v1/reviews') {
        return response({
          'items': [
            {
              'claim_id': claimId,
              'revision': revision,
              'reason': 'new_claim',
              'harm_type': 'killed',
              'review': approved ? 'approved' : 'needs_review',
              'blockers': blocked ? ['evidence_unavailable'] : [],
            },
          ],
          'next': null,
        });
      }
      if (request.url.path == '/internal/v1/reviews/$claimId') {
        return response(detail());
      }
      if (request.url.path.startsWith('/internal/v1/receipts/')) {
        receipts++;
        expect(request.url.path, '/internal/v1/receipts/$key');
        return response({'decision_id': 'decision-id'});
      }
      if (request.method == 'POST') {
        writes++;
        key = request.headers['idempotency-key'];
        final body = object(jsonDecode(request.body));
        if (request.url.path.endsWith('/withdraw')) {
          expect(body['expected_revision'], 1);
          published = false;
          return response({'state': 'withdrawn'});
        }
        expect(body['revision'], revision);
        expect(body['input_hash'], 'input-$revision');
        expect(body['preview_hash'], 'preview-$revision');
        if (request.url.path == '/internal/v1/publications') {
          expect(body['publication_hash'], 'release-hash');
          expect(body['expected_revision'], isNull);
          published = true;
          return response({'state': 'published'});
        }
        if (conflict) {
          revision++;
          return response({'detail': 'review_inputs_changed'}, 409);
        }
        approved = true;
        if (interrupted) throw http.ClientException('interrupted');
        return response({'decision_id': 'decision-id'});
      }
      return response({'detail': 'not_found'}, 404);
    }),
  );
}

Future<void> start(
  WidgetTester tester,
  FakeReview fake, {
  Size size = const Size(1600, 1000),
}) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = size;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  await tester.pumpWidget(
    MaterialApp(
      home: ReviewWorkspace(
        api: fake.api(),
        exit: () {},
        registerLeave: (_) {},
      ),
    ),
  );
  await tester.pumpAndSettle();
  await tester.tap(find.text('killed · new claim'));
  await tester.pumpAndSettle();
}

Finder claimScroll() => find
    .descendant(
      of: find.byKey(const PageStorageKey('Claim and preview')),
      matching: find.byType(Scrollable),
    )
    .first;

Future<void> claimTop(WidgetTester tester) async {
  tester.state<ScrollableState>(claimScroll()).position.jumpTo(0);
  await tester.pumpAndSettle();
}

void main() {
  testWidgets('source health routes owner and affected revision', (
    tester,
  ) async {
    await start(tester, FakeReview());
    await tester.tap(find.widgetWithText(OutlinedButton, 'Source health'));
    await tester.pumpAndSettle();
    expect(find.textContaining('Synthetic editor'), findsOneWidget);
    await tester.tap(find.widgetWithText(TextButton, 'Follow-ups'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('source_version_changed · synthetic-source'));
    await tester.pumpAndSettle();
    expect(find.textContaining('Evidence $versionId'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  test('draft count and date validation preserves unknowns', () {
    expect(
      parseChanges({
        'lower_bound': '0',
        'qualifier': '',
        'event_start': '2025-02-28',
      }),
      {'lower_bound': 0, 'qualifier': null, 'event_start': '2025-02-28'},
    );
    expect(
      () => parseChanges({'event_start': '2025-02-30'}),
      throwsFormatException,
    );
    expect(
      () => parseChanges({'lower_bound': '9007199254740992'}),
      throwsFormatException,
    );
  });

  testWidgets(
    'wide workspace shows exact preview, evidence version and blocker',
    (tester) async {
      final fake = FakeReview()..blocked = true;
      await start(tester, fake);
      expect(find.text('Exact public preview candidate'), findsOneWidget);
      expect(find.text('Blocking issues'), findsOneWidget);
      expect(find.textContaining(versionId), findsOneWidget);
      expect(
        tester
            .widget<FilledButton>(find.widgetWithText(FilledButton, 'Approve'))
            .onPressed,
        isNull,
      );
      await tester.sendKeyEvent(LogicalKeyboardKey.tab);
      expect(FocusManager.instance.primaryFocus, isNotNull);
      tester.view.physicalSize = const Size(850, 900);
      await tester.pumpAndSettle();
      await tester.tap(find.widgetWithText(TextButton, 'Evidence and lineage'));
      await tester.pumpAndSettle();
      expect(find.text('Synthetic permitted excerpt'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    },
  );

  testWidgets('interrupted approval checks receipt once and never resends', (
    tester,
  ) async {
    final fake = FakeReview()..interrupted = true;
    await start(tester, fake);
    await tester.ensureVisible(find.widgetWithText(FilledButton, 'Approve'));
    await tester.tap(find.widgetWithText(FilledButton, 'Approve'));
    await tester.pumpAndSettle();
    expect(find.text('Confirm approve'), findsOneWidget);
    await tester.tap(find.widgetWithText(FilledButton, 'Confirm submission'));
    await tester.pumpAndSettle();
    expect(fake.writes, 1);
    expect(fake.receipts, 1);
    await claimTop(tester);
    expect(find.text('Review · approved'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets(
    'stale decision loads new revision and expired session clears evidence',
    (tester) async {
      final fake = FakeReview()..conflict = true;
      await start(tester, fake);
      await tester.ensureVisible(find.widgetWithText(FilledButton, 'Approve'));
      await tester.tap(find.widgetWithText(FilledButton, 'Approve'));
      await tester.pumpAndSettle();
      await tester.tap(find.widgetWithText(FilledButton, 'Confirm submission'));
      await tester.pumpAndSettle();
      await claimTop(tester);
      expect(find.text('Claim revision 2'), findsOneWidget);
      expect(find.text('Review latest inputs'), findsOneWidget);
      fake.revoked = true;
      await tester.pump(const Duration(seconds: 31));
      await tester.pumpAndSettle();
      expect(find.text('Sign in'), findsOneWidget);
      expect(find.textContaining(versionId), findsNothing);
      expect(find.text('Claim revision 2'), findsNothing);
      await tester.pumpWidget(const SizedBox());
    },
  );

  testWidgets(
    'an API rollback hides review and disables writes without a sign-in prompt',
    (tester) async {
      final fake = FakeReview();
      await start(tester, fake);
      await claimTop(tester);
      expect(find.text('Claim revision 1'), findsOneWidget);
      fake.rolledBack = true;
      await tester.pump(const Duration(seconds: 31));
      await tester.pumpAndSettle();
      expect(find.textContaining('Update the tracker'), findsOneWidget);
      expect(find.text('Claim revision 1'), findsNothing);
      expect(find.text('Sign in'), findsNothing);
      expect(fake.writes, 0);
      await tester.pumpWidget(const SizedBox());
    },
  );

  testWidgets(
    'dirty edits prompt, survive stale revision and clear on revoked session',
    (tester) async {
      final fake = FakeReview()..conflict = true;
      await start(tester, fake);
      final qualifier = find.byKey(const ValueKey('input-1-qualifier'));
      await tester.scrollUntilVisible(
        qualifier,
        400,
        scrollable: claimScroll(),
      );
      await tester.enterText(qualifier, 'updated qualifier');
      await tester.pumpAndSettle();
      await tester.tap(find.text('Reader'));
      await tester.pumpAndSettle();
      expect(find.text('Leave review?'), findsOneWidget);
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(fake.writes, 0);

      final save = find.widgetWithText(FilledButton, 'Save draft revision');
      await tester.scrollUntilVisible(save, 400, scrollable: claimScroll());
      await tester.tap(save);
      await tester.pumpAndSettle();
      await tester.tap(find.widgetWithText(FilledButton, 'Confirm submission'));
      await tester.pumpAndSettle();
      await claimTop(tester);
      expect(find.text('Claim revision 2'), findsOneWidget);
      await tester.tap(find.text('Reapply edits'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Reapply'));
      await tester.pumpAndSettle();
      final updated = find.byKey(const ValueKey('input-2-qualifier'));
      await tester.scrollUntilVisible(updated, 400, scrollable: claimScroll());
      expect(find.text('updated qualifier'), findsOneWidget);

      await tester.tap(find.text('Reader'));
      await tester.pumpAndSettle();
      expect(find.text('Leave review?'), findsOneWidget);
      fake.revoked = true;
      await tester.pump(const Duration(seconds: 31));
      await tester.pumpAndSettle();
      expect(find.text('Leave review?'), findsNothing);
      expect(find.text('Sign in'), findsOneWidget);
      expect(find.text('updated qualifier'), findsNothing);
      expect(fake.writes, 1);
      await tester.pumpWidget(const SizedBox());
    },
  );

  testWidgets(
    'publisher confirms release and can withdraw during publication pause',
    (tester) async {
      final fake = FakeReview()
        ..publisher = true
        ..approved = true;
      await start(tester, fake);
      final publish = find.widgetWithText(OutlinedButton, 'Publish');
      await tester.scrollUntilVisible(publish, 400, scrollable: claimScroll());
      await tester.tap(publish);
      await tester.pumpAndSettle();
      expect(find.text('Confirm publish projection'), findsOneWidget);
      await tester.tap(find.widgetWithText(FilledButton, 'Confirm submission'));
      await tester.pumpAndSettle();
      expect(fake.published, isTrue);
      expect(fake.writes, 1);
      fake.publicationPaused = true;
      await tester.pump(const Duration(seconds: 31));
      await tester.pumpAndSettle();
      final withdraw = find.widgetWithText(OutlinedButton, 'Withdraw');
      await claimTop(tester);
      await tester.scrollUntilVisible(withdraw, 400, scrollable: claimScroll());
      expect(tester.widget<OutlinedButton>(publish).onPressed, isNull);
      await tester.tap(withdraw);
      await tester.pumpAndSettle();
      expect(find.text('Confirm withdraw public record'), findsOneWidget);
      await tester.tap(find.widgetWithText(FilledButton, 'Confirm submission'));
      await tester.pumpAndSettle();
      expect(fake.published, isFalse);
      expect(fake.writes, 2);
      await tester.pumpWidget(const SizedBox());
    },
  );
}

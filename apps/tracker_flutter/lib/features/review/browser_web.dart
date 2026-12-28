import 'dart:js_interop';

import 'package:web/web.dart' as web;

class ReviewBrowser {
  ReviewBrowser({
    required bool Function() dirty,
    required void Function(bool) online,
  }) {
    _leave = ((web.Event event) {
      if (dirty()) {
        event.preventDefault();
        (event as web.BeforeUnloadEvent).returnValue = '';
      }
    }).toJS;
    _online = ((web.Event _) => online(true)).toJS;
    _offline = ((web.Event _) => online(false)).toJS;
    web.window.addEventListener('beforeunload', _leave);
    web.window.addEventListener('online', _online);
    web.window.addEventListener('offline', _offline);
  }

  late final JSFunction _leave;
  late final JSFunction _online;
  late final JSFunction _offline;

  void dispose() {
    web.window.removeEventListener('beforeunload', _leave);
    web.window.removeEventListener('online', _online);
    web.window.removeEventListener('offline', _offline);
  }
}

void beginSignIn() => web.window.location.assign('/review-auth/start');

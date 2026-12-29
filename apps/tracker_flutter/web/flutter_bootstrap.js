{{flutter_js}}
{{flutter_build_config}}

// Preserve links shared from builds that used Flutter's hash strategy.
const { hash, pathname, search } = window.location;
const legacyRoute = /^#\/(?:records(?:\/r_[a-z0-9]{16})?|methodology|corrections|review|not-found)?$/;
if (pathname === '/' && !search && legacyRoute.test(hash)) {
  window.history.replaceState(null, '', hash.slice(1));
}

_flutter.loader.load();

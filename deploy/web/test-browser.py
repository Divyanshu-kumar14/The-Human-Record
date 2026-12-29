#!/usr/bin/env python3
"""Exercise the deployed Flutter bundle in a disposable Chromium profile."""

import argparse
import json
import os
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import Request, urlopen


FIND_TEXT = """
const [text, selector] = arguments;
function find(root) {
  for (const node of root.querySelectorAll(selector)) {
    if (node.getAttribute('aria-label')?.includes(text) ||
        node.textContent.includes(text)) return node;
  }
  for (const node of root.querySelectorAll('*')) {
    if (node.shadowRoot) {
      const result = find(node.shadowRoot);
      if (result) return result;
    }
  }
  return null;
}
return find(document);
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('origin', help='Loopback HTTPS origin of the staging fixture')
    parser.add_argument('--driver', default='http://127.0.0.1:9515')
    parser.add_argument('--binary', help='Path to Chromium when ChromeDriver needs it')
    parser.add_argument('--fixture-certificate', action='store_true',
                        help='Allow the disposable loopback TLS certificate')
    parser.add_argument('--disclosure', default='Coverage is incomplete and counts may be uncertain.')
    args = parser.parse_args()
    origin = urlsplit(args.origin)
    driver = urlsplit(args.driver)
    for endpoint, scheme in ((origin, 'https'), (driver, 'http')):
        if (endpoint.scheme != scheme or endpoint.hostname != '127.0.0.1'
                or endpoint.username is not None or endpoint.path not in ('', '/')
                or endpoint.query or endpoint.fragment):
            parser.error(f'Expected a loopback {scheme} origin on 127.0.0.1')

    user = os.environ.get('T22_BROWSER_USER', '')
    password = os.environ.get('T22_BROWSER_PASSWORD', '')
    if bool(user) != bool(password):
        parser.error('Set both T22_BROWSER_USER and T22_BROWSER_PASSWORD for fixture admission')
    base = args.origin.rstrip('/')

    def request(method, path, data=None):
        body = json.dumps(data).encode() if data is not None else None
        req = Request(args.driver.rstrip('/') + path, body, method=method,
                      headers={'Content-Type': 'application/json'})
        try:
            with urlopen(req, timeout=30) as response:
                return json.load(response)['value']
        except HTTPError as error:
            # A driver error may include the fixture credentials in the URL.
            raise SystemExit(f'WebDriver {method} {path} failed with HTTP {error.code}') from None

    options = {'args': ['--headless', '--window-size=550,900']}
    if args.binary:
        options['binary'] = args.binary
    session = request('POST', '/session', {'capabilities': {'alwaysMatch': {
        'browserName': 'chrome',
        'acceptInsecureCerts': args.fixture_certificate,
        'goog:chromeOptions': options,
        'timeouts': {'pageLoad': 25000},
    }}})['sessionId']
    prefix = f'/session/{session}'

    def execute(script, *params):
        return request('POST', prefix + '/execute/sync', {'script': script, 'args': params})

    def wait_for(description, predicate):
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            if value := predicate():
                return value
            time.sleep(0.25)
        raise SystemExit(f'Browser did not show {description}')

    def show(path, disclosure):
        wait_for(path, lambda: execute('return location.pathname') == path)
        wait_for(disclosure, lambda: execute(FIND_TEXT, disclosure, 'flt-semantics, [aria-label]'))

    def visit(path):
        request('POST', prefix + '/url', {'url': base + path})
        if execute('return Boolean(new URL(document.baseURI).username)'):
            raise SystemExit('Fixture credentials appeared in the app base URL')
        wait_for('accessibility entry', lambda: execute(
            "const button = document.querySelector('[aria-label=\"Enable accessibility\"]');"
            'if (button) { button.click(); return true; }'
            "return !!document.querySelector('flt-semantics');"
        ))

    try:
        if user:
            # Seed Basic Auth on a static document so fetch receives a clean base URL.
            credentials = f'{quote(user, safe="")}:{quote(password, safe="")}'
            request('POST', prefix + '/url', {
                'url': f'https://{credentials}@{origin.netloc}/support.html',
            })
        visit('/methodology')
        show('/methodology', args.disclosure)
        correction = wait_for('Corrections navigation', lambda: execute(
            FIND_TEXT, 'Corrections', '[role="button"], [role="tab"]'
        ))
        element_id = correction['element-6066-11e4-a52e-4f735466cecf']
        request('POST', f'{prefix}/element/{element_id}/click', {})
        show('/corrections', 'Requesting a correction')
        request('POST', prefix + '/back', {})
        show('/methodology', args.disclosure)
        request('POST', prefix + '/forward', {})
        show('/corrections', 'Requesting a correction')
        visit('/#/methodology')
        show('/methodology', args.disclosure)
        print('Chromium passed canonical and legacy links, disclosure, and back/forward navigation.')
    finally:
        request('DELETE', prefix)


if __name__ == '__main__':
    main()

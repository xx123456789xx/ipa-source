#!/usr/bin/env python3
"""Push a private variant of the generated source to the vault repository.

Runs in the publish workflow right after update.py. The public source is
the single source of truth; this step only rewrites the download URLs of
self-hosted apps (their upstream is gone, so the IPA bytes live in the
private vault and are served by the relay) to the relay's placeholder form
and uploads the result as source.json in the vault repo.

Environment:
  VAULT_TOKEN  Token with contents read/write on the vault repo. When it
               is not configured the step skips itself, so public
               publishing never depends on the vault.
  VAULT_REPO   owner/name of the vault repo. Defaults to
               <owner>/ipa-source-vault, with the owner taken from
               GITHUB_REPOSITORY_OWNER when available.

Any vault failure is reported as a workflow warning, never a hard error:
the public source must keep publishing even if the vault is unreachable.
"""
import base64
import json
import os
from pathlib import Path
import sys
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
API = 'https://api.github.com'

# Apps whose IPA bytes are self-hosted in the vault: bundle id -> file name
# stored at the vault repo root. The relay substitutes %%HOST%%/%%SECRET%%
# when it serves the source, so no secret is ever written here.
SELF_HOSTED = {'dev.reloc.ios': 'Reloc-1.0.7.ipa'}


def vault_repo():
    explicit = os.environ.get('VAULT_REPO')
    if explicit:
        return explicit
    owner = os.environ.get('GITHUB_REPOSITORY_OWNER') or 'xx123456789xx'
    return owner + '/ipa-source-vault'


def private_variant(source):
    """Return a copy of the source dict with self-hosted URLs rewritten."""
    result = json.loads(json.dumps(source))
    for app in result.get('apps', []):
        filename = SELF_HOSTED.get(app.get('bundleIdentifier'))
        if not filename:
            continue
        relay_url = 'https://%%HOST%%/%%SECRET%%/' + filename
        app['downloadURL'] = relay_url
        for version in app.get('versions', []):
            version['downloadURL'] = relay_url
    return result


def _request(method, url, token, payload=None):
    headers = {'Authorization': 'Bearer ' + token,
               'Accept': 'application/vnd.github+json',
               'User-Agent': 'ipa-source-publish',
               'X-GitHub-Api-Version': '2022-11-28'}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode('utf-8')
        headers['Content-Type'] = 'application/json'
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode('utf-8'))


def push_variant(token, repo, content):
    """Create or update source.json in the vault repo; return a status word."""
    url = f'{API}/repos/{repo}/contents/source.json'
    sha = None
    try:
        current = _request('GET', url + '?ref=main', token)
        sha = current['sha']
        if base64.b64decode(current['content']) == content:
            return 'unchanged'
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
    payload = {'message': 'Update private source from publish run',
               'content': base64.b64encode(content).decode('ascii'),
               'branch': 'main'}
    if sha:
        payload['sha'] = sha
    _request('PUT', url, token, payload)
    return 'updated' if sha else 'created'


def main():
    token = os.environ.get('VAULT_TOKEN')
    if not token:
        print('VAULT_TOKEN is not configured; skipping the private vault update.')
        return 0
    try:
        generated = ROOT / 'public' / 'source.json'
        source = json.loads(generated.read_text(encoding='utf-8'))
        variant = private_variant(source)
        content = (json.dumps(variant, ensure_ascii=False, indent=2) + '\n').encode('utf-8')
        status = push_variant(token, vault_repo(), content)
        print(f'Private vault source {status}: {vault_repo()}/source.json')
    except Exception as exc:
        detail = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        print(f'::warning::Private vault update failed ({detail}); '
              'the public source is unaffected.')
    return 0


if __name__ == '__main__':
    sys.exit(main())

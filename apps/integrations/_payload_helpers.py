"""Real provider payloads for the preset tests (K134.4), copied from each
provider's documentation into `payloads/`:

- sentry_issue_created.json: the issue webhook example,
  https://docs.sentry.io/organization/integrations/integration-platform/webhooks/issues/
- github_issues_*.json: GitHub's own payload examples (octokit/webhooks,
  payload-examples/api.github.com/issues), the shape documented at
  https://docs.github.com/en/webhooks/webhook-events-and-payloads#issues
- typeform_form_response.json:
  https://www.typeform.com/developers/webhooks/example-payload/
- tally_form_response.json: the example payload of https://tally.so/help/webhooks

A test that needs another action (Sentry `resolved`, GitHub `closed`)
changes only `action`, as the providers send the same shape for each.
"""

import json
from pathlib import Path

_PAYLOADS = Path(__file__).parent / "payloads"


def real_payload(name: str, **changes: object) -> dict[str, object]:
    payload: dict[str, object] = json.loads((_PAYLOADS / name).read_text())
    return {**payload, **changes}

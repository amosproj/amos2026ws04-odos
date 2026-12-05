"""Keeps a test process away from AWS: no shell credentials, no .env, and no request that leaves the process. Used by
the test suite (conftest.py) and by the offline server of the browser tests (e2e_server.py)."""

import os

# Settings a developer shell may export (e.g. after `source .env`) that would point the tests at a real AWS account.
# Tests that need one of them set it themselves.
LIVE_SETTINGS = ("AWS_BEARER_TOKEN_BEDROCK", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN",
                 "AWS_PROFILE", "AWS_DEFAULT_PROFILE", "AWS_ROLE_ARN", "AWS_WEB_IDENTITY_TOKEN_FILE",
                 "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "AWS_CONTAINER_CREDENTIALS_FULL_URI")


class LiveAwsRequestBlocked(RuntimeError):
    """Raised instead of sending an HTTP request to AWS from a test."""


def refuse_send(self, request):
    """Replacement of `botocore.endpoint.Endpoint._send`: a request that no before-send hook answered fails here."""
    raise LiveAwsRequestBlocked(f"A test tried to send a live AWS request ({request.method} {request.url}). Tests must "
                                "use a fake client or answer the request in a before-send hook.")


def isolated_aws_environment(directory) -> tuple[dict[str, str], list[str]]:
    """The variables to set and to remove so that neither the developer's .env nor AWS credentials or Bedrock settings of
    the shell are read; `directory` holds the paths of files that must not exist."""
    missing = os.path.join(str(directory), "no-such-aws-file")
    values = {"ODOS_ENV_FILE": os.path.join(str(directory), "no-such.env"), "AWS_CONFIG_FILE": missing,
              "AWS_SHARED_CREDENTIALS_FILE": missing, "AWS_EC2_METADATA_DISABLED": "true"}
    return values, [*LIVE_SETTINGS, *(n for n in os.environ if n.startswith("ODOS_BEDROCK_"))]

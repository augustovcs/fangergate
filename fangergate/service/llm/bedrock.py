"""The Bedrock client: one Converse request, its failures as fixed reasons."""

import logging
import os
import time

import boto3
from botocore.config import Config
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    ConnectTimeoutError,
    NoCredentialsError,
    PartialCredentialsError,
    ReadTimeoutError,
)

_THROTTLED = {"ThrottlingException", "ServiceUnavailableException", "ModelNotReadyException"}
_CREDENTIALS = {"ExpiredTokenException", "UnrecognizedClientException", "InvalidSignatureException"}
_CONFIGURATION = {"AccessDeniedException", "ResourceNotFoundException"}


class Failure(Exception):
    """Why the semantic check did not finish; `kind` is a key of catalog.FAILURES."""

    def __init__(self, kind: str, billed: bool = False):
        super().__init__(kind)
        self.kind, self.billed = kind, billed


class Bedrock:
    def __init__(self):
        session = boto3.session.Session()
        if session.get_credentials() is None:
            raise Failure("no-credentials")
        # One attempt: a retry after a read timeout could be billed twice.
        self._client = session.client(
            "bedrock-runtime",
            region_name=os.environ.get("AWS_REGION") or "us-east-2",
            config=Config(
                connect_timeout=10, read_timeout=180, retries={"total_max_attempts": 1}
            ),
        )

    def converse(self, request: dict) -> dict:
        for delay in (5, 20, None):
            try:
                return self._client.converse(**request)
            except (NoCredentialsError, PartialCredentialsError) as error:
                raise Failure("no-credentials") from error
            except (ReadTimeoutError, ConnectTimeoutError) as error:
                raise Failure("timeout", billed=True) from error
            except ClientError as error:
                code = error.response["Error"]["Code"]
                if code in _THROTTLED and delay:  # refused, so not billed
                    time.sleep(delay)
                    continue
                logging.getLogger(__name__).warning("Bedrock refused: %s", code)
                if code in _CREDENTIALS:
                    raise Failure("no-credentials") from error
                if code in _CONFIGURATION:
                    raise Failure("configuration") from error
                if code == "ModelTimeoutException":
                    raise Failure("timeout", billed=True) from error
                raise Failure("call-failed") from error
            except BotoCoreError as error:
                raise Failure("call-failed", billed=True) from error

"""Write temporary Bedrock credentials to an env file for the local container.

    python scripts/aws_role_env.py --role-arn ARN --profile NAME [--out aws.env]

The credentials of the profile stay on the host: only the short-lived ones of the
role are written, and none is printed. Restart the container to read them.
"""

import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path


def env_lines(credentials: dict, region: str) -> str:
    return (
        f"AWS_ACCESS_KEY_ID={credentials['AccessKeyId']}\n"
        f"AWS_SECRET_ACCESS_KEY={credentials['SecretAccessKey']}\n"
        f"AWS_SESSION_TOKEN={credentials['SessionToken']}\n"
        f"AWS_REGION={region}\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--role-arn", required=True)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--region", default="us-east-2")
    parser.add_argument("--out", default="aws.env")
    args = parser.parse_args()

    aws = shutil.which("aws")
    if not aws:  # the Windows per-user install is not always on PATH
        aws = os.path.expandvars(r"%LOCALAPPDATA%\Programs\Amazon\AWSCLIV2\aws.exe")
    done = subprocess.run(
        [aws, "sts", "assume-role", "--role-arn", args.role_arn,
         "--role-session-name", "fangergate-local", "--profile", args.profile,
         "--region", args.region, "--output", "json"],
        capture_output=True,
        text=True,
    )  # fmt: skip
    if done.returncode:
        raise SystemExit(done.stderr.strip())
    credentials = json.loads(done.stdout)["Credentials"]
    out = Path(args.out)
    out.touch(mode=0o600)
    out.write_text(env_lines(credentials, args.region), newline="\n")
    print(f"wrote {out}, valid until {credentials['Expiration']}")


if __name__ == "__main__":
    main()

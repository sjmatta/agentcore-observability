"""CDK app entrypoint for the Phoenix Phase B stack."""

from __future__ import annotations

import os

import aws_cdk as cdk

from infra.stacks.phoenix_stack import PhoenixStack


def main() -> None:
    app = cdk.App()
    PhoenixStack(
        app,
        "PhoenixCollector",
        env=cdk.Environment(
            account=os.environ.get("CDK_DEFAULT_ACCOUNT"),
            region=os.environ.get("CDK_DEFAULT_REGION", "us-east-1"),
        ),
    )
    app.synth()


if __name__ == "__main__":
    main()

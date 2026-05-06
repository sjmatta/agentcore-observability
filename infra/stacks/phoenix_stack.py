"""Self-hosted Arize Phoenix on Fargate behind a public ALB.

Used for Phase B of the observability swap PoC. The deployed AgentCore
runtime exports OTLP traces to `http://<alb-dns>/v1/traces` once
`OTEL_EXPORTER_OTLP_ENDPOINT` is pointed at this ALB.

This is intentionally minimal — no HTTPS, no auth, no persistence — because
it exists only to demonstrate that swapping observability backends is a
configuration concern, not a code concern.
"""

from __future__ import annotations

from aws_cdk import (
    CfnOutput,
    Duration,
    Stack,
)
from aws_cdk import aws_ec2 as ec2
from aws_cdk import aws_ecs as ecs
from aws_cdk import aws_ecs_patterns as ecs_patterns
from aws_cdk import aws_logs as logs
from constructs import Construct

PHOENIX_IMAGE = "arizephoenix/phoenix:latest"
PHOENIX_PORT = 6006


class PhoenixStack(Stack):
    """Public Phoenix collector + UI for the PoC."""

    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        vpc = ec2.Vpc(
            self,
            "PhoenixVpc",
            max_azs=2,
            nat_gateways=0,
            subnet_configuration=[
                ec2.SubnetConfiguration(
                    name="public",
                    subnet_type=ec2.SubnetType.PUBLIC,
                    cidr_mask=24,
                ),
            ],
        )

        cluster = ecs.Cluster(self, "PhoenixCluster", vpc=vpc)

        service = ecs_patterns.ApplicationLoadBalancedFargateService(
            self,
            "PhoenixService",
            cluster=cluster,
            cpu=512,
            memory_limit_mib=1024,
            desired_count=1,
            public_load_balancer=True,
            assign_public_ip=True,
            task_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PUBLIC),
            task_image_options=ecs_patterns.ApplicationLoadBalancedTaskImageOptions(
                image=ecs.ContainerImage.from_registry(PHOENIX_IMAGE),
                container_port=PHOENIX_PORT,
                enable_logging=True,
                log_driver=ecs.LogDrivers.aws_logs(
                    stream_prefix="phoenix",
                    log_retention=logs.RetentionDays.ONE_WEEK,
                ),
                environment={
                    # Phoenix listens on 0.0.0.0:6006 for both UI and OTLP
                    # HTTP collector at /v1/traces by default; no extra config
                    # is required for this PoC.
                    "PHOENIX_PORT": str(PHOENIX_PORT),
                },
            ),
        )

        # Phoenix's UI doesn't expose a /health endpoint by default; use the
        # root path which serves the SPA.
        service.target_group.configure_health_check(
            path="/",
            healthy_http_codes="200-399",
            interval=Duration.seconds(30),
            timeout=Duration.seconds(10),
        )

        CfnOutput(
            self,
            "PhoenixUrl",
            value=f"http://{service.load_balancer.load_balancer_dns_name}",
            description="Phoenix UI + OTLP collector base URL",
        )
        CfnOutput(
            self,
            "PhoenixOtlpEndpoint",
            value=f"http://{service.load_balancer.load_balancer_dns_name}/v1/traces",
            description="Set this as OTEL_EXPORTER_OTLP_ENDPOINT on the agent",
        )

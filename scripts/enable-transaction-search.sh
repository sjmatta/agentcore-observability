#!/usr/bin/env bash
# One-time setup: enable CloudWatch Transaction Search so the runtime's
# OTLP-exported spans get indexed into the aws/spans log group and surfaced
# in the GenAI Observability dashboard.
#
# Per AWS docs: it can take ~10 minutes for the destination switch to
# propagate from PENDING to ACTIVE.
set -euo pipefail

REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}"
ACCOUNT="$(aws sts get-caller-identity --query Account --output text)"

echo ">> region: $REGION  account: $ACCOUNT"

POLICY=$(cat <<EOF
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "TransactionSearchXRayAccess",
    "Effect": "Allow",
    "Principal": {"Service": "xray.amazonaws.com"},
    "Action": "logs:PutLogEvents",
    "Resource": [
      "arn:aws:logs:$REGION:$ACCOUNT:log-group:aws/spans:*",
      "arn:aws:logs:$REGION:$ACCOUNT:log-group:/aws/application-signals/data:*"
    ],
    "Condition": {
      "ArnLike": {"aws:SourceArn": "arn:aws:xray:$REGION:$ACCOUNT:*"},
      "StringEquals": {"aws:SourceAccount": "$ACCOUNT"}
    }
  }]
}
EOF
)

echo ">> putting CloudWatch Logs resource policy"
aws logs put-resource-policy --region "$REGION" \
    --policy-name TransactionSearchXRayAccess \
    --policy-document "$POLICY" >/dev/null

echo ">> setting trace segment destination to CloudWatchLogs"
aws xray update-trace-segment-destination --region "$REGION" \
    --destination CloudWatchLogs >/dev/null

echo ">> setting indexing rule to 100% (raise if cost-sensitive)"
aws xray update-indexing-rule --region "$REGION" --name Default \
    --rule '{"Probabilistic": {"DesiredSamplingPercentage": 100}}' >/dev/null

echo
echo "✅ Transaction Search enable initiated. Status:"
aws xray get-trace-segment-destination --region "$REGION"
echo
echo "Allow up to ~10 minutes for status to flip from PENDING to ACTIVE."

# AWS Batch daily sync

Use PowerShell 7.3+, Docker Desktop, AWS CLI v2 and Terraform 1.13.4+ with the locked AWS provider. Run from the repo root with a clean checkout, a rotated AWS profile and the local Gemini .env. Use the same workstation and back up infra/terraform.tfstate securely. State is local and single operator. The provider receives the Gemini key through an ephemeral variable and a write-only SSM SecureString. Increment -KeyVersion consistently after rotation.

The account needs a default VPC in us-east-1 with public default subnets routed to an internet gateway, and the AWS Batch service-linked role or permission to create it. No inbound rules. Outbound HTTPS only.

```powershell
terraform -chdir=infra init
terraform -chdir=infra fmt -check
terraform -chdir=infra validate
terraform -chdir=infra test
$account = aws sts get-caller-identity --profile cedar --query Account --output text
pwsh -File infra/deploy.ps1 -Profile cedar -Account $account -Stage bootstrap
```

Review each saved plan before applying. Bootstrap disables the schedule, publishes the Linux image tagged by Git SHA and submits one real sync. Check the returned job ID with `aws batch describe-jobs --jobs JOB_ID --profile cedar --region us-east-1`. Check [CloudWatch logs](https://us-east-1.console.aws.amazon.com/cloudwatch/home?region=us-east-1#logsV2:log-groups/log-group/$252Faws$252Fbatch$252Fcedar-relay-2611) for added, updated and skipped. Console access requires AWS permissions. Export a redacted run log for reviewers.

After success set GitHub Actions repository variable AWS_BATCH_ENABLED=true and run the same script with -Stage enable for 02:17 UTC daily. Use -Stage pause to stop future submissions. Running jobs continue. Retain the state, job ID, image SHA and logs. For removal review `terraform -chdir=infra plan -destroy` with the same inputs before approving any deletion. ECR blocks removal of a nonempty repository. Stored images and logs can still incur charges while paused.

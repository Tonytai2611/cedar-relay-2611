variable "account_id" {
  type = string
}
variable "gemini_key" {
  type      = string
  sensitive = true
  ephemeral = true
}
variable "store" {
  type = string
  validation {
    condition     = can(regex("^fileSearchStores/[a-zA-Z0-9_-]+$", var.store))
    error_message = "Specify the existing Gemini File Search store."
  }
}
variable "key_version" {
  type    = number
  default = 1
}
variable "enabled" {
  type    = bool
  default = false
}
variable "image_tag" {
  type = string
}
locals {
  name = "cedar-relay-2611"
}
data "aws_vpc" "default" {
  default = true
}
data "aws_subnets" "public" {
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}
resource "aws_security_group" "job" {
  name   = local.name
  vpc_id = data.aws_vpc.default.id
  egress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["0.0.0.0/0"]
  }
}
resource "aws_ecr_repository" "app" {
  name                 = local.name
  image_tag_mutability = "IMMUTABLE"
}
resource "aws_ecr_lifecycle_policy" "app" {
  repository = aws_ecr_repository.app.name
  policy     = jsonencode({ rules = [{ rulePriority = 1, selection = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 3 }, action = { type = "expire" } }] })
}
resource "aws_ssm_parameter" "key" {
  name             = "/${local.name}/gemini-key"
  type             = "SecureString"
  tier             = "Standard"
  value_wo         = var.gemini_key
  value_wo_version = var.key_version
}
resource "aws_cloudwatch_log_group" "job" {
  name              = "/aws/batch/${local.name}"
  retention_in_days = 7
}
resource "aws_iam_role" "role" {
  for_each = { execution = "ecs-tasks.amazonaws.com", scheduler = "scheduler.amazonaws.com" }
  name     = "${local.name}-${each.key}"
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = each.value }
  }] })
}
resource "aws_iam_role_policy" "execution" {
  role = aws_iam_role.role["execution"].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [
    { Effect = "Allow", Action = "ecr:GetAuthorizationToken", Resource = "*" },
    { Effect = "Allow", Action = ["ecr:GetDownloadUrlForLayer", "ecr:BatchGetImage", "ecr:BatchCheckLayerAvailability"], Resource = aws_ecr_repository.app.arn },
    { Effect = "Allow", Action = ["logs:CreateLogStream", "logs:PutLogEvents"], Resource = "${aws_cloudwatch_log_group.job.arn}:*" },
    { Effect = "Allow", Action = "ssm:GetParameters", Resource = aws_ssm_parameter.key.arn }
  ] })
}
resource "aws_batch_compute_environment" "job" {
  name = local.name
  type = "MANAGED"
  compute_resources {
    type               = "FARGATE"
    max_vcpus          = 1
    subnets            = data.aws_subnets.public.ids
    security_group_ids = [aws_security_group.job.id]
  }
  lifecycle {
    precondition {
      condition     = length(data.aws_subnets.public.ids) > 0
      error_message = "Default VPC subnets required."
    }
  }
}
resource "aws_batch_job_queue" "job" {
  name     = local.name
  state    = "ENABLED"
  priority = 1
  compute_environment_order {
    order               = 1
    compute_environment = aws_batch_compute_environment.job.arn
  }
}

resource "aws_batch_job_definition" "job" {
  name                  = local.name
  type                  = "container"
  platform_capabilities = ["FARGATE"]
  timeout {
    attempt_duration_seconds = 1800
  }
  retry_strategy {
    attempts = 1
  }
  container_properties = jsonencode({
    image                = "${aws_ecr_repository.app.repository_url}:${var.image_tag}"
    executionRoleArn     = aws_iam_role.role["execution"].arn
    networkConfiguration = { assignPublicIp = "ENABLED" }
    resourceRequirements = [{ type = "VCPU", value = "0.25" }, { type = "MEMORY", value = "512" }]
    secrets              = [{ name = "GEMINI_API_KEY", valueFrom = aws_ssm_parameter.key.arn }]
    environment          = [{ name = "GEMINI_FILE_SEARCH_STORE", value = var.store }]
    logConfiguration = { logDriver = "awslogs", options = {
      "awslogs-region" = "us-east-1", "awslogs-group" = aws_cloudwatch_log_group.job.name, "awslogs-stream-prefix" = "sync"
    } }
  })
}
resource "aws_iam_role_policy" "scheduler" {
  role = aws_iam_role.role["scheduler"].id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{
    Effect = "Allow", Action = "batch:SubmitJob", Resource = [aws_batch_job_queue.job.arn, aws_batch_job_definition.job.arn]
  }] })
}
resource "aws_scheduler_schedule" "daily" {
  name                         = local.name
  state                        = var.enabled ? "ENABLED" : "DISABLED"
  schedule_expression          = "cron(17 2 * * ? *)"
  schedule_expression_timezone = "UTC"
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = "arn:aws:scheduler:::aws-sdk:batch:submitJob"
    role_arn = aws_iam_role.role["scheduler"].arn
    input    = jsonencode({ JobName = local.name, JobQueue = aws_batch_job_queue.job.arn, JobDefinition = aws_batch_job_definition.job.arn })
    retry_policy {
      maximum_retry_attempts = 0
    }
  }
  depends_on = [aws_iam_role_policy.scheduler, aws_iam_role_policy.execution]
}
output "repository" {
  value = aws_ecr_repository.app.repository_url
}
output "deployed_tag" {
  value = var.image_tag
}
output "definition" {
  value = aws_batch_job_definition.job.arn
}
output "logs" {
  value = "https://us-east-1.console.aws.amazon.com/cloudwatch/home?region=us-east-1#logsV2:log-groups/log-group/$252Faws$252Fbatch$252Fcedar-relay-2611"
}

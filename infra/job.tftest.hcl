mock_provider "aws" {
  mock_data "aws_subnets" {
    defaults = { ids = ["subnet-0123456789abcdef0"] }
  }
}
variables {
  account_id = "123456789012"
  store      = "fileSearchStores/example"
  image_tag  = "test"
  gemini_key = "fake-for-offline-test"
}
run "safe_bootstrap" {
  command = plan
  assert {
    condition     = aws_scheduler_schedule.daily.state == "DISABLED" && aws_cloudwatch_log_group.job.retention_in_days == 7
    error_message = "Bootstrap must not run before the image is verified."
  }
}
run "daily" {
  command = plan
  variables {
    enabled = true
  }
  assert {
    condition     = aws_scheduler_schedule.daily.state == "ENABLED" && aws_scheduler_schedule.daily.schedule_expression == "cron(17 2 * * ? *)"
    error_message = "Expected a daily 02:17 UTC schedule."
  }
}

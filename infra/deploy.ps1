param(
    [Parameter(Mandatory)][string]$Profile,
    [Parameter(Mandatory)][ValidatePattern('^\d{12}$')][string]$Account,
    [ValidateSet('bootstrap','enable','pause')][string]$Stage = 'bootstrap',
    [int]$KeyVersion = 1
)
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSVersion -lt [version]'7.3') { throw 'Use PowerShell 7.3+' }
$PSNativeCommandUseErrorActionPreference = $true
Set-Location (Split-Path $PSScriptRoot)
$env:AWS_PROFILE = $Profile
$env:AWS_PAGER = ''
$env:AWS_REGION = 'us-east-1'
$env:AWS_DEFAULT_REGION = 'us-east-1'
if ((aws sts get-caller-identity --query Account --output text) -ne $Account) { throw 'Check AWS account' }
$env:TF_VAR_account_id = $Account
$env:TF_VAR_key_version = "$KeyVersion"
$env:TF_VAR_enabled = if ($Stage -eq 'enable') { 'true' } else { 'false' }
$env:TF_VAR_image_tag = git rev-parse HEAD
if ($Stage -ne 'bootstrap') {
    $env:TF_VAR_image_tag = terraform -chdir=infra output -raw deployed_tag
}
if ($Stage -eq 'enable') {
    $status = aws batch list-jobs --job-queue cedar-relay-2611 --job-status SUCCEEDED --query "jobSummaryList[?jobName=='cedar-relay-smoke'].jobId" --output text
    if (!$status) { throw 'Verify the smoke run before enabling the schedule' }
}
$settings = @{}
foreach ($line in Get-Content -LiteralPath .env) {
    if ($line -match '^(GEMINI_API_KEY|GEMINI_FILE_SEARCH_STORE)=(.+)$') {
        $settings[$Matches[1]] = $Matches[2].Trim()
    }
}
if (!$settings.GEMINI_API_KEY -or !$settings.GEMINI_FILE_SEARCH_STORE) { throw 'Incomplete .env' }
$env:TF_VAR_store = $settings.GEMINI_FILE_SEARCH_STORE
terraform -chdir=infra init -lockfile=readonly
terraform -chdir=infra validate
try {
    $env:TF_VAR_gemini_key = $settings.GEMINI_API_KEY
    terraform -chdir=infra plan -no-color -input=false '-out=deploy.tfplan'
    if ((Read-Host 'Type apply after reviewing the plan') -ne 'apply') { return }
    terraform -chdir=infra apply deploy.tfplan
} finally {
    Remove-Item Env:TF_VAR_gemini_key -ErrorAction SilentlyContinue
}
if ($Stage -ne 'bootstrap') { return }
$repo = terraform -chdir=infra output -raw repository
$image = "${repo}:$env:TF_VAR_image_tag"
$registry = $repo.Split('/')[0]
docker build --platform linux/amd64 --provenance=false --sbom=false -t $image .
docker run --rm --entrypoint python $image -m unittest discover
aws ecr get-login-password | docker login --username AWS --password-stdin $registry
try {
    $tags = aws ecr list-images --repository-name cedar-relay-2611 --query 'imageIds[].imageTag' --output json | ConvertFrom-Json
    if ($tags -notcontains $env:TF_VAR_image_tag) { docker push $image }
} finally {
    docker logout $registry
}
$definition = terraform -chdir=infra output -raw definition
aws batch submit-job --job-name cedar-relay-smoke --job-queue cedar-relay-2611 --job-definition $definition
terraform -chdir=infra output -raw logs

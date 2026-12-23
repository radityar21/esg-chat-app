<#
.SYNOPSIS
  Deletes every ESG resource in the account (and only those). DRY RUN unless -Execute is given.

.DESCRIPTION
  Step 2 of the teardown. Run scripts\teardown-inventory.ps1 first: this script refuses to delete anything without the
  BACKUP_OK.txt that the inventory writes, and it re-reads AWS itself so that what it deletes is what you saw.

  Phases (each asks you to type YES before it changes anything):
    1  Amplify custom domains and the ESG Route 53 records (only names under esg.tmi.tokaicom-mitra.co.id)
    2  Amplify apps (production app and the staging app)
    3  CloudFormation stacks, in dependency order (RDS deletion protection is switched off, its final snapshot is removed)
    4  What CloudFormation keeps on purpose: S3 buckets with all versions, the Cognito pool, DynamoDB tables, secrets
       (no recovery window), Glue databases, log groups, the S3 Vectors bucket, layer versions
    5  Verification: lists anything ESG that is still there

  Dry run (default):   .\scripts\teardown-esg.ps1 -BackupDir "$env:USERPROFILE\Downloads\esg-teardown-20261203-101500"
  Really delete:       .\scripts\teardown-esg.ps1 -BackupDir "<same folder>" -Execute

  Never touched: the hosted zone and its other records, Cognito pools and stacks that are not in the allow-list
  (scripts\esg-aws.ps1), everything whose name contains 'dev-esg' (another environment in the same account), the CDK bootstrap,
  everything else in the account. Before deleting it checks that nothing of that other environment uses what is deleted.
  Extra Cognito pools to delete (for example the staging pool): -ExtraCognitoPools 'esg-intelligence-pii-dev'.
  IAM roles that no stack owns are deleted only when named: -ExtraIamRoles 'RoleName' (with -IncludeDevEsg every role whose name contains
  'dev-esg' and that is not a stack's own role is included). The summary lists other ESG-named things that are NOT deleted, for review.
  The dev-esg environment is deleted too only with -IncludeDevEsg (its stack EsgReportStagingStack, its user pool and buckets, and every
  resource whose name contains 'dev-esg'); -ExtraStacks adds more stacks to the delete list.
  The secret esg/amplify-github-token (input for the Amplify stack) is kept unless -IncludeGithubToken is given.

.PARAMETER Yes
  Skips the YES prompts of the five phases (only together with -Execute; without it the script stays a dry run). Use it after the dry
  run has been reviewed: the backup check, the ESG allow-list and the stop-on-failure behaviour stay in force.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$BackupDir,
    [switch]$Execute,
    [switch]$IncludeGithubToken,
    [switch]$Yes,
    [string]$Account = '061039769766',
    [string]$Region = 'us-east-1',
    [string]$ZoneId = 'Z013902239HETS8TYUJPM',
    [string]$DnsRoot = 'esg.tmi.tokaicom-mitra.co.id',
    [string[]]$AmplifyAppIds = @('d2uq0q63fonlj3', 'd2m3r9jsd69gy7'),
    [string[]]$ExtraCognitoPools = @(),
    [string[]]$ExtraStacks = @(),
    [string[]]$ExtraIamRoles = @(),
    [switch]$IncludeDevEsg,
    [switch]$IgnoreSharedDependencies
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'esg-aws.ps1')
Initialize-Esg -Account $Account -Region $Region -ZoneId $ZoneId -DnsRoot $DnsRoot -AmplifyAppIds $AmplifyAppIds -ExtraCognitoPools $ExtraCognitoPools -ExtraStacks $ExtraStacks -ExtraIamRoles $ExtraIamRoles -IncludeDevEsg:$IncludeDevEsg
if ($IncludeGithubToken) { $script:Cfg.ProtectedSecrets = @() }

$script:Failures = New-Object System.Collections.ArrayList

# ---- helpers -------------------------------------------------------------------------------------------------------
function Confirm-Phase {
    param([string]$Title, [string[]]$Lines)
    Write-Host ''
    Write-Host "== $Title" -ForegroundColor Cyan
    foreach ($l in $Lines) { Write-Host "   $l" }
    if (-not $Execute) { Write-Host '   (dry run: nothing is changed)' -ForegroundColor DarkGray; return }
    if ($Yes) { return }
    $a = Read-Host '   Type YES to run this phase (anything else stops the script)'
    if ($a -cne 'YES') { Write-Host 'Stopped. Nothing further was changed.' -ForegroundColor Yellow; exit 2 }
}

function Invoke-Step {
    # One deleting call. Dry run only prints it.
    param([string[]]$CliArgs)
    if (-not $Execute) { Write-Host ('   [dry-run] aws ' + ($CliArgs -join ' ')) -ForegroundColor DarkGray; return $true }
    Write-Host ('   aws ' + ($CliArgs -join ' '))
    [void](Invoke-Aws $CliArgs)
    if ($script:AwsError) {
        Write-Host "     FAILED: $($script:AwsError)" -ForegroundColor Red
        [void]$script:Failures.Add(($CliArgs -join ' ') + " :: " + $script:AwsError)
        return $false
    }
    return $true
}

function Stop-OnFailure {
    param([string]$Phase)
    if ($script:Failures.Count -gt 0) {
        Write-Host ''
        Write-Host "Phase '$Phase' had $($script:Failures.Count) failure(s). Stopping so you can look at them:" -ForegroundColor Red
        $script:Failures | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
        Write-Host 'Fix the cause and run the script again: it re-reads AWS and continues with what is left.' -ForegroundColor Red
        exit 1
    }
}

function Remove-BucketContents {
    param([string]$Bucket)
    for ($i = 0; $i -lt 5000; $i++) {
        $r = Invoke-Aws @('s3api', 'list-object-versions', '--bucket', $Bucket, '--max-items', '500')
        if ($script:AwsError) { throw "list-object-versions $Bucket : $($script:AwsError)" }
        $objs = @()
        foreach ($v in @($r.Versions)) { if ($v) { $objs += @{ Key = $v.Key; VersionId = $v.VersionId } } }
        foreach ($v in @($r.DeleteMarkers)) { if ($v) { $objs += @{ Key = $v.Key; VersionId = $v.VersionId } } }
        if ($objs.Count -eq 0) { break }
        $f = New-TempJson @{ Objects = $objs; Quiet = $true }
        [void](Invoke-Aws @('s3api', 'delete-objects', '--bucket', $Bucket, '--delete', "file://$f"))
        Remove-Item $f -ErrorAction SilentlyContinue
        if ($script:AwsError) { throw "delete-objects $Bucket : $($script:AwsError)" }
    }
    $mp = Invoke-Aws @('s3api', 'list-multipart-uploads', '--bucket', $Bucket)
    foreach ($u in @($mp.Uploads)) {
        if ($u) { [void](Invoke-Aws @('s3api', 'abort-multipart-upload', '--bucket', $Bucket, '--key', $u.Key, '--upload-id', $u.UploadId)) }
    }
}

function Remove-IamRoleSteps {
    # Detaches and deletes what a role carries, then the role. Only for roles named in the plan.
    param([string]$Role)
    $att = Get-List (Invoke-Aws @('iam', 'list-attached-role-policies', '--role-name', $Role)) 'AttachedPolicies'
    foreach ($p in $att) { [void](Invoke-Step @('iam', 'detach-role-policy', '--role-name', $Role, '--policy-arn', $p.PolicyArn)) }
    $inl = Get-List (Invoke-Aws @('iam', 'list-role-policies', '--role-name', $Role)) 'PolicyNames'
    foreach ($n in $inl) { [void](Invoke-Step @('iam', 'delete-role-policy', '--role-name', $Role, '--policy-name', $n)) }
    $ips = Get-List (Invoke-Aws @('iam', 'list-instance-profiles-for-role', '--role-name', $Role)) 'InstanceProfiles'
    foreach ($ip in $ips) {
        [void](Invoke-Step @('iam', 'remove-role-from-instance-profile', '--instance-profile-name', $ip.InstanceProfileName, '--role-name', $Role))
        [void](Invoke-Step @('iam', 'delete-instance-profile', '--instance-profile-name', $ip.InstanceProfileName))
    }
    [void](Invoke-Step @('iam', 'delete-role', '--role-name', $Role))
}

function Wait-StackDeleted {
    # $null when the stack is gone; otherwise the resources that could not be deleted, with the reason CloudFormation gives
    param([string]$Name)
    [void](Invoke-Aws @('cloudformation', 'wait', 'stack-delete-complete', '--stack-name', $Name))
    if (-not $script:AwsError) { return $null }
    $waitError = $script:AwsError
    $res = Get-List (Invoke-Aws @('cloudformation', 'list-stack-resources', '--stack-name', $Name)) 'StackResourceSummaries'
    $failed = @($res | Where-Object { $_.ResourceStatus -eq 'DELETE_FAILED' } | ForEach-Object { [pscustomobject]@{ Id = $_.LogicalResourceId; Type = $_.ResourceType; Reason = $_.ResourceStatusReason } })
    return [pscustomobject]@{ Failed = $failed; WaitError = $waitError }
}

function Remove-StackWithRecovery {
    # Deletes a stack and waits. A stack that is stuck only on Lambda permissions (API Gateway invoke permissions that are no longer in the
    # function's policy) is retried with those resources retained: they disappear with the function. Anything else stops the script.
    param([string]$Stack)
    [void](Invoke-Step @('cloudformation', 'delete-stack', '--stack-name', $Stack))
    Stop-OnFailure "delete $Stack"
    if (-not $Execute) { return }
    $fail = Wait-StackDeleted $Stack
    if ($fail) {
        $failed = @($fail.Failed)
        Write-Host "   $Stack could not be deleted. CloudFormation says:" -ForegroundColor Yellow
        foreach ($f in $failed) { Write-Host ("     {0} ({1}): {2}" -f $f.Id, $f.Type, $f.Reason) -ForegroundColor Yellow }
        $onlyPermissions = ($failed.Count -gt 0) -and (@($failed | Where-Object { $_.Type -ne 'AWS::Lambda::Permission' }).Count -eq 0)
        if ($onlyPermissions) {
            Write-Host '   Only Lambda permissions are stuck. Retrying with them retained; they go away when the function is deleted.' -ForegroundColor Yellow
            [void](Invoke-Step (@('cloudformation', 'delete-stack', '--stack-name', $Stack, '--retain-resources') + @($failed | ForEach-Object { $_.Id })))
            Stop-OnFailure "retry $Stack"
            $fail = Wait-StackDeleted $Stack
        }
    }
    if ($fail) {
        $why = (@($fail.Failed) | ForEach-Object { "$($_.Id) ($($_.Type)): $($_.Reason)" }) -join ' | '
        [void]$script:Failures.Add("stack $Stack did not delete. $why $($fail.WaitError)")
    }
    Stop-OnFailure "wait for $Stack"
}

# ---- preflight --------------------------------------------------------------------------------------------------------
if (-not (Test-Path (Join-Path $BackupDir 'BACKUP_OK.txt'))) {
    Write-Host "No BACKUP_OK.txt in '$BackupDir'. Run scripts\teardown-inventory.ps1 first and use the folder it prints." -ForegroundColor Red
    exit 1
}
if ($Execute) {
    Write-Host 'EXECUTE mode: resources WILL be deleted.' -ForegroundColor Red
} else {
    Write-Host 'DRY RUN: nothing is deleted. Add -Execute to delete for real.' -ForegroundColor Green
}
$inv = Get-EsgInventory
Write-InventorySummary $inv
if (@($inv.CoreFailures).Count -gt 0) { Write-Host 'Discovery failed for: ' (@($inv.CoreFailures) -join ', ') -ForegroundColor Red; exit 1 }
if ($inv.CognitoDuplicate) { Write-Host 'Two Cognito pools have the same name. Resolve this by hand first.' -ForegroundColor Red; exit 1 }

# Nothing of the other environment may depend on what is deleted here
$deps = @(Test-SharedDependencies $inv)
Write-Host ''
if ($script:Cfg.IncludeDevEsg) {
    Write-Host "Shared-dependency check skipped: the other environment ('$($script:Cfg.OtherEnvPattern)') is part of this teardown (-IncludeDevEsg)." -ForegroundColor Yellow
} elseif ($deps.Count -eq 0) {
    Write-Host "Shared-dependency check: nothing of the other environment ('$($script:Cfg.OtherEnvPattern)') uses the resources to be deleted (Lambda variables and state machine definitions)." -ForegroundColor Green
} else {
    Write-Host "Shared-dependency check: the other environment ('$($script:Cfg.OtherEnvPattern)') USES resources that this script deletes:" -ForegroundColor Red
    $deps | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
    if ($Execute -and -not $IgnoreSharedDependencies) {
        Write-Host 'Stopped before deleting anything. Decide with the owner of that environment; -IgnoreSharedDependencies overrides this check.' -ForegroundColor Red
        exit 1
    }
}

# ---- phase 1: domains and DNS --------------------------------------------------------------------------------------
$domainLines = @($inv.AmplifyApps | ForEach-Object { $a = $_; $_.Domains | ForEach-Object { "Amplify domain $_ (app $($a.Id))" } })
$dnsLines = @($inv.DnsRecords | ForEach-Object { "Route 53 $($_.Name) $($_.Type)" })
Confirm-Phase '1/5 Amplify domains and ESG Route 53 records' @($domainLines + $dnsLines + "Zone $($script:Cfg.ZoneId): the other $($inv.DnsOtherRecordCount) records stay")
foreach ($a in $inv.AmplifyApps) {
    foreach ($d in $a.Domains) { [void](Invoke-Step @('amplify', 'delete-domain-association', '--app-id', $a.Id, '--domain-name', $d)) }
}
if ($Execute -and $domainLines.Count -gt 0) { Start-Sleep -Seconds 20 }   # Amplify removes the records it manages
$r = Invoke-Aws @('route53', 'list-resource-record-sets', '--hosted-zone-id', $script:Cfg.ZoneId)
$left = @(Get-List $r 'ResourceRecordSets' | Where-Object { (Test-DnsName $_.Name) -and $_.Type -ne 'NS' -and $_.Type -ne 'SOA' })
if ($left.Count -gt 0) {
    $changes = @($left | ForEach-Object { @{ Action = 'DELETE'; ResourceRecordSet = $_ } })
    $f = New-TempJson @{ Comment = 'ESG teardown'; Changes = $changes }
    [void](Invoke-Step @('route53', 'change-resource-record-sets', '--hosted-zone-id', $script:Cfg.ZoneId, '--change-batch', "file://$f"))
    Remove-Item $f -ErrorAction SilentlyContinue
}
Stop-OnFailure 'domains and DNS'

# ---- phase 2: Amplify apps -------------------------------------------------------------------------------------------
Confirm-Phase '2/5 Amplify apps' @($inv.AmplifyApps | ForEach-Object { "$($_.Name) ($($_.Id)) repo=$($_.Repository)" })
foreach ($a in $inv.AmplifyApps) {
    [void](Invoke-Step @('amplify', 'delete-app', '--app-id', $a.Id))
}
Stop-OnFailure 'Amplify apps'

# ---- phase 3: CloudFormation stacks -----------------------------------------------------------------------------------
$present = @($script:Cfg.Stacks | Where-Object { $n = $_; @($inv.Stacks | Where-Object { $_.Name -eq $n }).Count -gt 0 })
Confirm-Phase '3/5 CloudFormation stacks (in this order)' @($present | ForEach-Object { $_ })
foreach ($stack in $present) {
    Write-Host "  -- $stack" -ForegroundColor Cyan
    if ($stack -eq 'EsgDatabaseStack') {
        foreach ($db in $inv.RdsInstances) {
            if ($db.DeletionProtection) { [void](Invoke-Step @('rds', 'modify-db-instance', '--db-instance-identifier', $db.Id, '--no-deletion-protection', '--apply-immediately')) }
        }
        Stop-OnFailure 'RDS deletion protection'
    }
    if ($stack -eq 'EsgFoundationStack') {
        foreach ($wg in $inv.AthenaWorkgroups) { [void](Invoke-Step @('athena', 'delete-work-group', '--work-group', $wg, '--recursive-delete-option')) }
        Stop-OnFailure 'Athena workgroup'
    }
    Remove-StackWithRecovery $stack
    if ($stack -eq 'EsgDatabaseStack') {
        # The stack keeps a final snapshot of the database; the data is synthetic and not needed
        $snapIds = @($inv.RdsSnapshots)
        if ($Execute) { $snapIds = @(Get-List (Invoke-Aws @('rds', 'describe-db-snapshots', '--snapshot-type', 'manual')) 'DBSnapshots' | Where-Object { $_.DBInstanceIdentifier -like 'esg-*' } | ForEach-Object { $_.DBSnapshotIdentifier }) }
        foreach ($sid in $snapIds) { [void](Invoke-Step @('rds', 'delete-db-snapshot', '--db-snapshot-identifier', $sid)) }
        Stop-OnFailure 'RDS snapshots'
    }
}

# ---- phase 4: what CloudFormation keeps ---------------------------------------------------------------------------------
$inv2 = $inv
if ($Execute) { $inv2 = Get-EsgInventory }
$lines = @()
$lines += @($inv2.Buckets | ForEach-Object { "S3 bucket $_ (every version)" })
$lines += @($inv2.VectorBuckets | ForEach-Object { "S3 vector bucket $_" })
$lines += @($inv2.CognitoPools | ForEach-Object { "Cognito user pool $($_.Name) ($($_.Id)) and its domain" })
$lines += @($inv2.Tables | ForEach-Object { "DynamoDB table $_" })
$lines += @($inv2.Secrets | ForEach-Object { "Secret $($_.Name) (no recovery window)" })
$lines += @($inv2.GlueDatabases | ForEach-Object { "Glue database $_ with its tables" })
$lines += @($inv2.LambdaLayers | ForEach-Object { "Lambda layer $_ (all versions)" })
$lines += @($inv2.LogGroups | ForEach-Object { "Log group $_" })
$lines += @($inv2.IamRoles | ForEach-Object { "IAM role $_ (policies detached first)" })
$lines += 'Anything of these kinds that is still there after the stacks are gone (and is named in the ESG lists above): state machines, HTTP APIs, Lambda functions'
Confirm-Phase '4/5 Resources that CloudFormation keeps' $lines

foreach ($b in $inv2.Buckets) {
    Write-Host "  -- bucket $b" -ForegroundColor Cyan
    if ($Execute) { Remove-BucketContents $b } else { Write-Host '   [dry-run] delete every object version, delete markers and multipart uploads' -ForegroundColor DarkGray }
    [void](Invoke-Step @('s3api', 'delete-bucket', '--bucket', $b))
}
foreach ($vb in $inv2.VectorBuckets) {
    $ix = Get-List (Invoke-Aws @('s3vectors', 'list-indexes', '--vector-bucket-name', $vb)) 'indexes'
    foreach ($i in $ix) { [void](Invoke-Step @('s3vectors', 'delete-index', '--vector-bucket-name', $vb, '--index-name', $i.indexName)) }
    [void](Invoke-Step @('s3vectors', 'delete-vector-bucket', '--vector-bucket-name', $vb))
}
foreach ($p in $inv2.CognitoPools) {
    $pd = Invoke-Aws @('cognito-idp', 'describe-user-pool', '--user-pool-id', $p.Id)
    $dom = $null
    $protected = $false
    if ($pd -and $pd.UserPool) { $dom = $pd.UserPool.Domain; $protected = ($pd.UserPool.DeletionProtection -eq 'ACTIVE') }
    if ($dom) { [void](Invoke-Step @('cognito-idp', 'delete-user-pool-domain', '--user-pool-id', $p.Id, '--domain', $dom)) }
    # A pool with deletion protection refuses to be deleted; the pool is going away anyway, so the protection is switched off first
    if ($protected) { [void](Invoke-Step @('cognito-idp', 'update-user-pool', '--user-pool-id', $p.Id, '--deletion-protection', 'INACTIVE')) }
    [void](Invoke-Step @('cognito-idp', 'delete-user-pool', '--user-pool-id', $p.Id))
}
foreach ($t in $inv2.Tables) { [void](Invoke-Step @('dynamodb', 'delete-table', '--table-name', $t)) }
foreach ($s in $inv2.Secrets) { [void](Invoke-Step @('secretsmanager', 'delete-secret', '--secret-id', $s.Arn, '--force-delete-without-recovery')) }
foreach ($g in $inv2.GlueDatabases) { [void](Invoke-Step @('glue', 'delete-database', '--name', $g)) }
foreach ($l in $inv2.LambdaLayers) {
    $vs = Get-List (Invoke-Aws @('lambda', 'list-layer-versions', '--layer-name', $l)) 'LayerVersions'
    foreach ($v in $vs) { [void](Invoke-Step @('lambda', 'delete-layer-version', '--layer-name', $l, '--version-number', "$($v.Version)")) }
}
foreach ($lg in $inv2.LogGroups) { [void](Invoke-Step @('logs', 'delete-log-group', '--log-group-name', $lg)) }
foreach ($role in $inv2.IamRoles) { Write-Host "  -- IAM role $role" -ForegroundColor Cyan; Remove-IamRoleSteps $role }
if ($Execute) {
    # Not owned by a stack (or left behind by one): delete what the fresh read still finds under the ESG names
    foreach ($arn in $inv2.StateMachineArns) { [void](Invoke-Step @('stepfunctions', 'delete-state-machine', '--state-machine-arn', $arn)) }
    foreach ($api in $inv2.Apis) { [void](Invoke-Step @('apigatewayv2', 'delete-api', '--api-id', $api.Id)) }
    foreach ($fn in $inv2.LambdaFunctions) { [void](Invoke-Step @('lambda', 'delete-function', '--function-name', $fn)) }
}
Stop-OnFailure 'retained resources'

# ---- phase 5: verification ----------------------------------------------------------------------------------------------------
Write-Host ''
Write-Host '== 5/5 Verification' -ForegroundColor Cyan
if (-not $Execute) {
    Write-Host '   (dry run: nothing was deleted, so there is nothing to verify. Run with -Execute.)' -ForegroundColor DarkGray
    exit 0
}
$v = Get-EsgInventory
$left = @()
$left += @($v.Stacks | ForEach-Object { "stack $($_.Name)" })
$left += @($v.AmplifyApps | ForEach-Object { "amplify app $($_.Id)" })
$left += @($v.DnsRecords | ForEach-Object { "route53 $($_.Name) $($_.Type)" })
$left += @($v.CognitoPools | ForEach-Object { "cognito pool $($_.Id)" })
$left += @($v.Buckets | ForEach-Object { "bucket $_" })
$left += @($v.VectorBuckets | ForEach-Object { "vector bucket $_" })
$left += @($v.Tables | ForEach-Object { "table $_" })
$left += @($v.Secrets | ForEach-Object { "secret $($_.Name)" })
$left += @($v.GlueDatabases | ForEach-Object { "glue database $_" })
$left += @($v.RdsInstances | ForEach-Object { "rds $($_.Id)" })
$left += @($v.RdsSnapshots | ForEach-Object { "rds snapshot $_" })
$left += @($v.LambdaFunctions | ForEach-Object { "lambda $_" })
$left += @($v.LogGroups | ForEach-Object { "log group $_" })
$left += @($v.KnowledgeBases | ForEach-Object { "knowledge base $_" })
$left += @($v.Apis | ForEach-Object { "http api $($_.Name)" })
$left += @($v.IamRoles | ForEach-Object { "iam role $_" })
if ($v.Sweep) { foreach ($k in $v.Sweep.Keys) { $left += @($v.Sweep[$k] | ForEach-Object { "$k : $_ (named like ESG, not handled by this script)" }) } }
if ($left.Count -eq 0) {
    Write-Host '   No ESG resource is left.' -ForegroundColor Green
} else {
    Write-Host "   Still there ($($left.Count)):" -ForegroundColor Yellow
    $left | ForEach-Object { Write-Host "     $_" -ForegroundColor Yellow }
}
Write-Host ("   Untouched: {0} other records in the hosted zone, {1} other Cognito pools." -f $v.DnsOtherRecordCount, $v.CognitoPoolsOther)
if ($left.Count -gt 0) { exit 1 }

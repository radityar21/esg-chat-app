<#
.SYNOPSIS
  READ-ONLY inventory and configuration backup of every ESG resource. Changes nothing in AWS.

.DESCRIPTION
  Step 1 of the teardown. Lists exactly what scripts\teardown-esg.ps1 would delete, and saves the configuration
  (CloudFormation templates and outputs, Amplify app/branches/domains/env, the ESG Route 53 records, the Cognito
  pool and client, the API CORS) to a folder outside the repository. No data is saved: no S3 objects, no table
  items, no users, no secret values.

  Run from esg-reporting-poc\ :
      .\scripts\teardown-inventory.ps1

  When it finishes without errors the folder contains BACKUP_OK.txt, which teardown-esg.ps1 requires.

.PARAMETER OutDir
  Where the backup goes. Default: Downloads\esg-teardown-<timestamp> (not in OneDrive-synced repo folders).
#>
[CmdletBinding()]
param(
    [string]$Account = '061039769766',
    [string]$Region = 'us-east-1',
    [string]$ZoneId = 'Z013902239HETS8TYUJPM',
    [string]$DnsRoot = 'esg.tmi.tokaicom-mitra.co.id',
    [string[]]$AmplifyAppIds = @('d2uq0q63fonlj3', 'd2m3r9jsd69gy7'),
    [string[]]$ExtraCognitoPools = @(),
    [string[]]$ExtraStacks = @(),
    [string[]]$ExtraIamRoles = @(),
    [switch]$IncludeDevEsg,
    [string]$OutDir = ''
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'esg-aws.ps1')
Initialize-Esg -Account $Account -Region $Region -ZoneId $ZoneId -DnsRoot $DnsRoot -AmplifyAppIds $AmplifyAppIds -ExtraCognitoPools $ExtraCognitoPools -ExtraStacks $ExtraStacks -ExtraIamRoles $ExtraIamRoles -IncludeDevEsg:$IncludeDevEsg

if (-not $OutDir) {
    $home1 = $env:USERPROFILE
    if (-not $home1) { $home1 = $HOME }
    $OutDir = Join-Path $home1 ('Downloads\esg-teardown-' + (Get-Date -Format 'yyyyMMdd-HHmmss'))
}
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

Write-Host 'Reading AWS (read-only)...' -ForegroundColor Cyan
$inv = Get-EsgInventory
Write-InventorySummary $inv
$deps = @(Test-SharedDependencies $inv)
Write-Host ''
if ($script:Cfg.IncludeDevEsg) {
    Write-Host "Shared-dependency check skipped: the other environment ('$($script:Cfg.OtherEnvPattern)') is part of this teardown (-IncludeDevEsg)." -ForegroundColor Yellow
} elseif ($deps.Count -eq 0) {
    Write-Host "Shared-dependency check: nothing of the other environment ('$($script:Cfg.OtherEnvPattern)') uses the resources to be deleted." -ForegroundColor Green
} else {
    Write-Host "Shared-dependency check: the other environment ('$($script:Cfg.OtherEnvPattern)') USES resources that would be deleted:" -ForegroundColor Red
    $deps | ForEach-Object { Write-Host "  $_" -ForegroundColor Red }
}

# ---- configuration backup -------------------------------------------------------------------------------------
Write-Host ''
Write-Host "Saving configuration to $OutDir" -ForegroundColor Cyan
$slim = $inv | Select-Object * -ExcludeProperty DnsAllRecords
$slim.AmplifyApps = @($inv.AmplifyApps | ForEach-Object { [ordered]@{ Id = $_.Id; Name = $_.Name; Repository = $_.Repository; DefaultDomain = $_.DefaultDomain; Branches = $_.Branches; Domains = $_.Domains } })
$slim | Add-Member -NotePropertyName SharedDependencies -NotePropertyValue $deps -Force
Save-Json (Join-Path $OutDir 'inventory.json') $slim
Save-Json (Join-Path $OutDir 'route53-zone-all-records.json') $inv.DnsAllRecords
Save-Json (Join-Path $OutDir 'route53-esg-records.json') $inv.DnsRecords

foreach ($s in $inv.Stacks) {
    $n = $s.Name
    $t = Invoke-Aws @('cloudformation', 'get-template', '--stack-name', $n)
    if ($script:AwsError) { Write-Host "  ! template of $n : $($script:AwsError)" -ForegroundColor Yellow } else { Save-Json (Join-Path $OutDir "cfn-$n-template.json") $t.TemplateBody }
    $d = Invoke-Aws @('cloudformation', 'describe-stacks', '--stack-name', $n)
    if (-not $script:AwsError) { Save-Json (Join-Path $OutDir "cfn-$n-stack.json") $d.Stacks }
    $res = Invoke-Aws @('cloudformation', 'list-stack-resources', '--stack-name', $n)
    if (-not $script:AwsError) { Save-Json (Join-Path $OutDir "cfn-$n-resources.json") $res.StackResourceSummaries }
}
foreach ($a in $inv.AmplifyApps) {
    Save-Json (Join-Path $OutDir "amplify-$($a.Id).json") $a.Raw
    $w = Invoke-Aws @('amplify', 'list-webhooks', '--app-id', $a.Id)
    if (-not $script:AwsError) { Save-Json (Join-Path $OutDir "amplify-$($a.Id)-webhooks.json") $w }
}
foreach ($p in $inv.CognitoPools) {
    $pd = Invoke-Aws @('cognito-idp', 'describe-user-pool', '--user-pool-id', $p.Id)
    $out = [ordered]@{ pool = $pd.UserPool }
    $cl = Get-List (Invoke-Aws @('cognito-idp', 'list-user-pool-clients', '--user-pool-id', $p.Id, '--max-results', '60')) 'UserPoolClients'
    $out.clients = @($cl | ForEach-Object { (Invoke-Aws @('cognito-idp', 'describe-user-pool-client', '--user-pool-id', $p.Id, '--client-id', $_.ClientId)).UserPoolClient })
    $out.groups = Get-List (Invoke-Aws @('cognito-idp', 'list-groups', '--user-pool-id', $p.Id)) 'Groups'
    Save-Json (Join-Path $OutDir "cognito-$($p.Name).json") $out
}
foreach ($api in $inv.Apis) {
    $g = Invoke-Aws @('apigatewayv2', 'get-api', '--api-id', $api.Id)
    if (-not $script:AwsError) { Save-Json (Join-Path $OutDir "apigw-$($api.Name)-$($api.Id).json") $g }
}
Save-Json (Join-Path $OutDir 'secret-names.json') @($inv.Secrets | ForEach-Object { $_.Name })

if (@($inv.CoreFailures).Count -gt 0) {
    Write-Host ''
    Write-Host ('Backup is NOT complete. Failed sections: ' + (@($inv.CoreFailures) -join ', ')) -ForegroundColor Red
    Write-Host 'Fix the permissions or the error above and run this script again. teardown-esg.ps1 will refuse to run without BACKUP_OK.txt.' -ForegroundColor Red
    exit 1
}
$ok = "Backup complete $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') account=$($inv.Identity.Account) region=$($inv.Identity.Region)"
[IO.File]::WriteAllText((Join-Path $OutDir 'BACKUP_OK.txt'), $ok)
Write-Host ''
Write-Host "Done. $ok" -ForegroundColor Green
Write-Host "Backup folder: $OutDir" -ForegroundColor Green
Write-Host 'Next: send this output to the person reviewing, then run  .\scripts\teardown-esg.ps1 -BackupDir "<folder>"  (dry run first).'

<#
.SYNOPSIS
  Creates the Route 53 records that point the custom domain at the Amplify app. Run once after `cdk deploy EsgFrontendStack`.

.DESCRIPTION
  CloudFormation creates the Amplify domain but does not expose the CloudFront address it must point to, so this script
  reads it from Amplify (get-domain-association) and UPSERTs three records in the hosted zone: the ACM validation CNAME,
  the domain itself and www. Safe to run again. Then it waits until Amplify reports the domain AVAILABLE.

  Run from esg-reporting-poc\ :
      .\scripts\esg-dns.ps1 -WhatIf        # shows the records
      .\scripts\esg-dns.ps1                # writes them and waits
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$AppId = '',
    [string]$DomainName = 'esg.tmi.tokaicom-mitra.co.id',
    [string]$ZoneId = 'Z013902239HETS8TYUJPM',
    [string]$Region = 'us-east-1',
    [int]$WaitMinutes = 40
)

$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'esg-aws.ps1')
Initialize-Esg -Region $Region -ZoneId $ZoneId -DnsRoot $DomainName

function Get-Association {
    $a = Invoke-Aws @('amplify', 'get-domain-association', '--app-id', $AppId, '--domain-name', $DomainName)
    if ($script:AwsError) { throw "get-domain-association: $($script:AwsError)" }
    return $a.domainAssociation
}

function ConvertTo-DnsRecord {
    # "<name> <type> <value>" as Amplify prints it. The name is relative to the domain, empty for the domain itself, or already complete.
    param([string]$Text, [string]$Domain)
    $t = @($Text.Trim() -split '\s+')
    if ($t.Count -lt 2) { return $null }
    $value = $t[$t.Count - 1].TrimEnd('.')
    $type = $t[$t.Count - 2].ToUpper()
    if ($type -eq 'ALIAS' -or $type -eq 'ANAME') { $type = 'CNAME' }   # the name is below the zone apex, so a CNAME is allowed
    $prefix = ''
    if ($t.Count -ge 3) { $prefix = $t[0] }
    if ($prefix -eq '@') { $prefix = '' }
    $d = $Domain.ToLower().TrimEnd('.')
    $p = $prefix.ToLower().TrimEnd('.')
    if ($p -eq '') { $name = $d } elseif ($p -eq $d -or $p.EndsWith('.' + $d)) { $name = $p } else { $name = "$p.$d" }
    return [pscustomobject]@{ Name = $name; Type = $type; Value = $value }
}

if (-not $AppId) {
    $apps = Get-List (Invoke-Aws @('amplify', 'list-apps')) 'apps' | Where-Object { $_.name -eq 'esg-intelligence' }
    if (@($apps).Count -ne 1) { throw "Give -AppId: found $(@($apps).Count) Amplify apps named esg-intelligence." }
    $AppId = @($apps)[0].appId
}
Write-Host "Amplify app $AppId, domain $DomainName, zone $ZoneId"

$assoc = Get-Association
$records = @()
if ($assoc.certificateVerificationDNSRecord) { $records += ConvertTo-DnsRecord $assoc.certificateVerificationDNSRecord $DomainName }
foreach ($s in @($assoc.subDomains)) {
    if ($s.dnsRecord) { $records += ConvertTo-DnsRecord $s.dnsRecord $DomainName }
}
$records = @($records | Where-Object { $_ })
if ($records.Count -eq 0) { throw 'Amplify returned no DNS records yet. Wait a minute and run again.' }

$changes = @($records | ForEach-Object {
        @{ Action = 'UPSERT'; ResourceRecordSet = @{ Name = "$($_.Name)."; Type = $_.Type; TTL = 300; ResourceRecords = @(@{ Value = $_.Value }) } }
    })
$records | ForEach-Object { Write-Host ("  {0,-60} {1,-6} {2}" -f $_.Name, $_.Type, $_.Value) }

if ($PSCmdlet.ShouldProcess("zone $ZoneId", "UPSERT $($records.Count) records")) {
    $f = New-TempJson @{ Comment = 'ESG Amplify domain'; Changes = $changes }
    [void](Invoke-Aws @('route53', 'change-resource-record-sets', '--hosted-zone-id', $ZoneId, '--change-batch', "file://$f"))
    Remove-Item $f -ErrorAction SilentlyContinue
    if ($script:AwsError) { throw "change-resource-record-sets: $($script:AwsError)" }
    Write-Host 'Records written. Waiting for Amplify to verify the domain (certificate + DNS)...'
    $deadline = (Get-Date).AddMinutes($WaitMinutes)
    do {
        $assoc = Get-Association
        Write-Host ("  {0}  {1}" -f (Get-Date -Format 'HH:mm:ss'), $assoc.domainStatus)
        if ($assoc.domainStatus -eq 'AVAILABLE') { Write-Host "Done: https://$DomainName" -ForegroundColor Green; return }
        if ($assoc.domainStatus -eq 'FAILED') { throw "Amplify reports FAILED: $($assoc.statusReason)" }
        Start-Sleep -Seconds 30
    } while ((Get-Date) -lt $deadline)
    Write-Host "Still $($assoc.domainStatus) after $WaitMinutes minutes. Check again later: aws amplify get-domain-association --app-id $AppId --domain-name $DomainName" -ForegroundColor Yellow
}

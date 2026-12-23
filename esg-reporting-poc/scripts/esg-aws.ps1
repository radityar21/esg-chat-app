# Shared helpers for scripts\teardown-inventory.ps1 and scripts\teardown-esg.ps1 (dot-sourced; nothing here changes AWS).
# Works in Windows PowerShell 5.1 and PowerShell 7. Needs the AWS CLI v2 and credentials for the ESG account.

$env:AWS_PAGER = ''
$script:Cfg = $null
$script:AwsError = $null

function Initialize-Esg {
    param(
        [string]$Account = '061039769766',
        [string]$Region = 'us-east-1',
        [string]$ZoneId = 'Z013902239HETS8TYUJPM',
        [string]$DnsRoot = 'esg.tmi.tokaicom-mitra.co.id',
        [string[]]$AmplifyAppIds = @('d2uq0q63fonlj3', 'd2m3r9jsd69gy7'),
        [string[]]$ExtraCognitoPools = @(),
        [string[]]$ExtraStacks = @(),
        [string[]]$ExtraIamRoles = @(),
        [switch]$IncludeDevEsg
    )
    # Stacks in the order they must be deleted (a stack that imports from another goes first)
    $devStacks = @()
    if ($IncludeDevEsg) { $devStacks = @('EsgReportStagingStack') }
    $pools = @('esg-intelligence') + @($ExtraCognitoPools)
    if ($IncludeDevEsg) { $pools += 'esg-intelligence-dev-esg' }
    # the other environment's stacks come first: they may depend on ours
    $stacks = @($ExtraStacks) + $devStacks + @('EsgFrontendStack', 'EsgPiiDevStack', 'EsgPlatformStack', 'EsgDataStack', 'EsgDatabaseStack', 'EsgNetworkStack', 'EsgFoundationStack', 'EsgReportingPocStack')
    $buckets = @('esg-data-raw', 'esg-data-curated', 'esg-data-aggregated', 'esg-output-reports', 'esg-kb-documents', 'esg-athena-results') | ForEach-Object { "$_-$Account" }
    $logPrefixes = @('/aws/lambda/esg-', '/aws/bedrock-agentcore/runtimes/esg_') + @($stacks | ForEach-Object { "/aws/lambda/$_-" })
    $script:Cfg = @{
        Account          = $Account
        Region           = $Region
        ZoneId           = $ZoneId
        DnsRoot          = $DnsRoot.ToLower().TrimEnd('.')
        AmplifyAppIds    = @($AmplifyAppIds)
        Stacks           = $stacks
        Buckets          = @($buckets)
        PoolNames        = @($pools)
        ExtraIamRoles    = @($ExtraIamRoles)
        OtherEnvPattern  = 'dev-esg'                         # another environment in the same account
        IncludeDevEsg    = [bool]$IncludeDevEsg              # false: it is never touched; true: it is deleted too (-IncludeDevEsg)
        GlueDatabases    = @('esg_raw', 'esg_curated', 'esg_aggregated')
        ProtectedSecrets = @('esg/amplify-github-token')   # input credential for the Amplify stack, not created by any stack
        LogPrefixes      = @($logPrefixes)
    }
}

function Invoke-Aws {
    # Runs the AWS CLI and returns the parsed JSON ($true when the command prints nothing). On failure returns $null and sets $script:AwsError.
    param([string[]]$CliArgs)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $lines = & aws @CliArgs --region $script:Cfg.Region --output json 2>&1
        $code = $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $prev
    }
    $text = (@($lines) | ForEach-Object { "$_" }) -join "`n"
    if ($code -ne 0) {
        $script:AwsError = $text.Trim()
        return $null
    }
    $script:AwsError = $null
    if ([string]::IsNullOrWhiteSpace($text)) { return $true }
    try { return ($text | ConvertFrom-Json) } catch { return $text }
}

function Test-OtherEnv {
    # true for names of the other environment ('dev-esg'): its tables, secrets, functions, log groups... are not ours
    param([string]$Name)
    if ($script:Cfg.IncludeDevEsg) { return $false }   # included on request: then it is simply part of the ESG resources
    return ($Name -match [regex]::Escape($script:Cfg.OtherEnvPattern))
}

function Get-List {
    # $obj.$prop as an array; empty when missing
    param($Obj, [string]$Prop)
    if ($null -eq $Obj -or $Obj -is [bool]) { return @() }
    $v = $Obj.$Prop
    if ($null -eq $v) { return @() }
    return @($v)
}

function New-TempJson {
    param($Obj)
    $p = Join-Path ([IO.Path]::GetTempPath()) ('esg-' + [guid]::NewGuid().ToString('N') + '.json')
    [IO.File]::WriteAllText($p, ($Obj | ConvertTo-Json -Depth 20 -Compress), (New-Object Text.UTF8Encoding($false)))
    return $p
}

function Save-Json {
    param([string]$Path, $Obj)
    [IO.File]::WriteAllText($Path, ($Obj | ConvertTo-Json -Depth 20), (New-Object Text.UTF8Encoding($false)))
}

function Test-DnsName {
    # true for the ESG root name and everything below it (www, ACM validation records)
    param([string]$Name)
    $n = $Name.ToLower().TrimEnd('.')
    return ($n -eq $script:Cfg.DnsRoot) -or $n.EndsWith('.' + $script:Cfg.DnsRoot)
}

function Get-EsgInventory {
    # Read-only discovery of every ESG resource. Anything not listed here is never touched by the teardown.
    $c = $script:Cfg
    $stackPrefix = '^(' + ((@($c.Stacks) | ForEach-Object { [regex]::Escape($_) }) -join '|') + ')-'   # names CloudFormation generates for stack resources
    $inv = [ordered]@{}
    $notes = New-Object System.Collections.ArrayList
    $core = New-Object System.Collections.ArrayList   # sections that must succeed before a backup counts as complete
    $other = New-Object System.Collections.ArrayList  # resources of the other environment, listed and left alone

    function Keep($kind, $name) {
        if (Test-OtherEnv "$name") { [void]$other.Add("${kind}: $name"); return $false }
        return $true
    }

    function Fail($section, $isCore) {
        [void]$notes.Add("${section}: $($script:AwsError)")
        if ($isCore) { [void]$core.Add($section) }
    }

    $id = Invoke-Aws @('sts', 'get-caller-identity')
    if ($script:AwsError) { throw "AWS credentials do not work: $($script:AwsError)" }
    if ($id.Account -ne $c.Account) { throw "Wrong AWS account: signed in to $($id.Account), expected $($c.Account). Nothing was done." }
    $inv.Identity = [ordered]@{ Account = $id.Account; Arn = $id.Arn; Region = $c.Region }

    # CloudFormation
    $r = Invoke-Aws @('cloudformation', 'list-stacks')
    if ($script:AwsError) { Fail 'cloudformation' $true }
    $all = @(Get-List $r 'StackSummaries' | Where-Object { $_.StackStatus -ne 'DELETE_COMPLETE' })
    $inv.Stacks = @($all | Where-Object { $c.Stacks -contains $_.StackName } | ForEach-Object { [ordered]@{ Name = $_.StackName; Status = $_.StackStatus } })
    # What the stacks own (physical ids): a role or topic with a fixed name still belongs to its stack and goes with it
    $owned = @{}
    foreach ($st in $inv.Stacks) {
        $rs = Invoke-Aws @('cloudformation', 'list-stack-resources', '--stack-name', $st.Name)
        if ($script:AwsError) { [void]$notes.Add("stack resources of $($st.Name): $($script:AwsError)"); continue }
        foreach ($x in @(Get-List $rs 'StackResourceSummaries')) { if ($x.PhysicalResourceId) { $owned["$($x.PhysicalResourceId)"] = $st.Name } }
    }
    $inv.StackOwnedCount = $owned.Count
    $inv.StacksNotTouched = @($all | Where-Object { $_.StackName -like 'esg*' -and ($c.Stacks -notcontains $_.StackName) } | ForEach-Object { $_.StackName })

    # Amplify
    $apps = @()
    $r = Invoke-Aws @('amplify', 'list-apps')
    if ($script:AwsError) { Fail 'amplify' $true }
    $inv.AmplifyAllApps = @(Get-List $r 'apps' | ForEach-Object { [ordered]@{ Id = $_.appId; Name = $_.name; Repository = $_.repository; DefaultDomain = $_.defaultDomain } })
    foreach ($appId in $c.AmplifyAppIds) {
        $a = Invoke-Aws @('amplify', 'get-app', '--app-id', $appId)
        if ($script:AwsError) {
            if ($script:AwsError -match 'NotFound') { continue }
            Fail "amplify app $appId" $true; continue
        }
        $br = Get-List (Invoke-Aws @('amplify', 'list-branches', '--app-id', $appId)) 'branches'
        $dm = Get-List (Invoke-Aws @('amplify', 'list-domain-associations', '--app-id', $appId)) 'domainAssociations'
        $apps += [ordered]@{
            Id = $appId; Name = $a.app.name; Repository = $a.app.repository; DefaultDomain = $a.app.defaultDomain
            Branches = @($br | ForEach-Object { $_.branchName })
            Domains = @($dm | ForEach-Object { $_.domainName })
            Raw = [ordered]@{ app = $a.app; branches = $br; domainAssociations = $dm }
        }
    }
    $inv.AmplifyApps = @($apps)

    # Route 53: only the ESG names. Every other record of the zone is counted and left alone.
    $r = Invoke-Aws @('route53', 'list-resource-record-sets', '--hosted-zone-id', $c.ZoneId)
    if ($script:AwsError) { Fail 'route53' $true }
    $rrs = @(Get-List $r 'ResourceRecordSets')
    $inv.DnsRecords = @($rrs | Where-Object { (Test-DnsName $_.Name) -and $_.Type -ne 'NS' -and $_.Type -ne 'SOA' })
    $inv.DnsOtherRecordCount = @($rrs | Where-Object { -not (Test-DnsName $_.Name) }).Count
    $inv.DnsAllRecords = $rrs

    # Cognito
    $r = Invoke-Aws @('cognito-idp', 'list-user-pools', '--max-results', '60')
    if ($script:AwsError) { Fail 'cognito' $true }
    $pools = @(Get-List $r 'UserPools')
    $inv.CognitoPools = @($pools | Where-Object { $c.PoolNames -contains $_.Name } | ForEach-Object { [ordered]@{ Id = $_.Id; Name = $_.Name } })
    $inv.CognitoPoolsNotTouched = @($pools | Where-Object { $_.Name -like 'esg*' -and ($c.PoolNames -notcontains $_.Name) } | ForEach-Object { "$($_.Name) ($($_.Id))" })
    $inv.CognitoPoolsOther = @($pools | Where-Object { $_.Name -notlike 'esg*' }).Count
    $dupes = @($inv.CognitoPools | Group-Object { $_.Name } | Where-Object { $_.Count -gt 1 })
    if ($dupes.Count -gt 0) { [void]$notes.Add("cognito: more than one user pool has the same name ($($dupes[0].Name)); the teardown will stop"); $inv.CognitoDuplicate = $true } else { $inv.CognitoDuplicate = $false }

    # API Gateway
    $r = Invoke-Aws @('apigatewayv2', 'get-apis')
    if ($script:AwsError) { Fail 'apigateway' $false }
    $inv.Apis = @(Get-List $r 'Items' | Where-Object { ($_.Name -like 'esg-*') -and (Keep 'http api' $_.Name) } | ForEach-Object { [ordered]@{ Id = $_.ApiId; Name = $_.Name; Cors = $_.CorsConfiguration } })

    # S3
    $r = Invoke-Aws @('s3api', 'list-buckets')
    if ($script:AwsError) { Fail 's3' $true }
    $bk = @(Get-List $r 'Buckets' | ForEach-Object { $_.Name })
    $devBuckets = @()
    if ($c.IncludeDevEsg) { $devBuckets = @($bk | Where-Object { ($_ -like 'esg-*') -and ($_ -match [regex]::Escape($c.OtherEnvPattern)) }) }
    $inv.Buckets = @($bk | Where-Object { ($c.Buckets -contains $_) -or ($devBuckets -contains $_) })
    $inv.BucketsNotTouched = @($bk | Where-Object { $_ -like 'esg-*' -and ($c.Buckets -notcontains $_) -and ($devBuckets -notcontains $_) })
    $r = Invoke-Aws @('s3vectors', 'list-vector-buckets')
    if ($script:AwsError) { Fail 's3vectors' $false }
    $inv.VectorBuckets = @(Get-List $r 'vectorBuckets' | Where-Object { ($_.vectorBucketName -like 'esg-*') -and (Keep 'vector bucket' $_.vectorBucketName) } | ForEach-Object { $_.vectorBucketName })

    # DynamoDB, Secrets Manager
    $r = Invoke-Aws @('dynamodb', 'list-tables')
    if ($script:AwsError) { Fail 'dynamodb' $true }
    $inv.Tables = @(Get-List $r 'TableNames' | Where-Object { (($_ -like 'esg-*') -or ($_ -match $stackPrefix)) -and (Keep 'table' $_) })
    $r = Invoke-Aws @('secretsmanager', 'list-secrets', '--include-planned-deletion')
    if ($script:AwsError) { Fail 'secretsmanager' $true }
    $sec = @(Get-List $r 'SecretList')
    $ours = @($sec | Where-Object {
            (Keep 'secret' $_.Name) -and ($_.Name -like 'esg/*' -or (@(Get-List $_ 'Tags' | Where-Object { $_.Key -eq 'aws:cloudformation:stack-name' -and ($c.Stacks -contains $_.Value) }).Count -gt 0))
        })
    $inv.Secrets = @($ours | Where-Object { $c.ProtectedSecrets -notcontains $_.Name } | ForEach-Object { [ordered]@{ Name = $_.Name; Arn = $_.ARN; ScheduledForDeletion = [bool]$_.DeletedDate } })
    $inv.SecretsProtected = @($ours | Where-Object { $c.ProtectedSecrets -contains $_.Name } | ForEach-Object { $_.Name })

    # Data catalog and compute (deleted with their stacks; listed so you can see what is there)
    $r = Invoke-Aws @('glue', 'get-databases')
    if ($script:AwsError) { Fail 'glue' $true }
    $inv.GlueDatabases = @(Get-List $r 'DatabaseList' | Where-Object { $c.GlueDatabases -contains $_.Name } | ForEach-Object { $_.Name })
    $inv.GlueJobs = @(Get-List (Invoke-Aws @('glue', 'get-jobs')) 'Jobs' | Where-Object { ($_.Name -like 'esg-*') -and (Keep 'glue job' $_.Name) } | ForEach-Object { $_.Name })
    $inv.AthenaWorkgroups = @(Get-List (Invoke-Aws @('athena', 'list-work-groups')) 'WorkGroups' | Where-Object { $_.Name -like 'esg-*' } | ForEach-Object { $_.Name })
    $fns = @(Get-List (Invoke-Aws @('lambda', 'list-functions')) 'Functions' | Where-Object { ($_.FunctionName -like 'esg-*') -or ($_.FunctionName -match $stackPrefix) })
    $inv.LambdaFunctions = @($fns | Where-Object { Keep 'lambda' $_.FunctionName } | ForEach-Object { $_.FunctionName })
    $inv.OtherEnvLambdas = @($fns | Where-Object { Test-OtherEnv $_.FunctionName } | ForEach-Object { $_.FunctionName })
    # which CloudFormation stacks own the dev-esg functions (so none is forgotten when they are deleted on request)
    $owners = @()
    if ($c.IncludeDevEsg) {
        foreach ($f in @($fns | Where-Object { $_.FunctionName -match [regex]::Escape($c.OtherEnvPattern) })) {
            $g = Invoke-Aws @('lambda', 'get-function', '--function-name', $f.FunctionName)
            $t = $null
            if (-not $script:AwsError -and $g.Tags) { $t = $g.Tags.'aws:cloudformation:stack-name' }
            if ($t) { $owners += $t }
        }
    }
    $inv.DevEsgOwnerStacks = @($owners | Select-Object -Unique)
    $inv.DevEsgOwnerStacksMissing = @($inv.DevEsgOwnerStacks | Where-Object { $c.Stacks -notcontains $_ })
    $inv.LambdaLayers = @(Get-List (Invoke-Aws @('lambda', 'list-layers')) 'Layers' | Where-Object { ($_.LayerName -like 'esg-*') -and (Keep 'layer' $_.LayerName) } | ForEach-Object { $_.LayerName })
    $sms = @(Get-List (Invoke-Aws @('stepfunctions', 'list-state-machines')) 'stateMachines' | Where-Object { $_.name -like 'esg*' })
    $inv.StateMachines = @($sms | Where-Object { Keep 'state machine' $_.name } | ForEach-Object { $_.name })
    $inv.StateMachineArns = @($sms | Where-Object { -not (Test-OtherEnv $_.name) } | ForEach-Object { $_.stateMachineArn })
    $inv.OtherEnvStateMachineArns = @($sms | Where-Object { Test-OtherEnv $_.name } | ForEach-Object { $_.stateMachineArn })
    $kbs = @(Get-List (Invoke-Aws @('bedrock-agent', 'list-knowledge-bases')) 'knowledgeBaseSummaries' | Where-Object { ($_.name -like 'esg*') -and (Keep 'knowledge base' $_.name) })
    $inv.KnowledgeBases = @($kbs | ForEach-Object { $_.name })
    $inv.KnowledgeBaseIds = @($kbs | ForEach-Object { $_.knowledgeBaseId })
    $inv.Guardrails = @(Get-List (Invoke-Aws @('bedrock', 'list-guardrails')) 'guardrails' | Where-Object { ($_.name -like 'esg*') -and (Keep 'guardrail' $_.name) } | ForEach-Object { $_.name })
    $inv.AgentRuntimes = @(Get-List (Invoke-Aws @('bedrock-agentcore-control', 'list-agent-runtimes')) 'agentRuntimes' | Where-Object { ($_.agentRuntimeName -like 'esg*') -and (Keep 'agentcore runtime' $_.agentRuntimeName) } | ForEach-Object { $_.agentRuntimeName })

    # RDS
    $r = Invoke-Aws @('rds', 'describe-db-instances')
    if ($script:AwsError) { Fail 'rds' $false }
    $inv.RdsInstances = @(Get-List $r 'DBInstances' | Where-Object { $_.DBInstanceIdentifier -like 'esg-*' } | ForEach-Object { [ordered]@{ Id = $_.DBInstanceIdentifier; DeletionProtection = $_.DeletionProtection; Status = $_.DBInstanceStatus } })
    $r = Invoke-Aws @('rds', 'describe-db-snapshots', '--snapshot-type', 'manual')
    $inv.RdsSnapshots = @(Get-List $r 'DBSnapshots' | Where-Object { $_.DBInstanceIdentifier -like 'esg-*' } | ForEach-Object { $_.DBSnapshotIdentifier })
    $inv.Vpcs = @(Get-List (Invoke-Aws @('ec2', 'describe-vpcs', '--filters', 'Name=tag:Name,Values=esg-vpc')) 'Vpcs' | ForEach-Object { $_.VpcId })

    # Log groups (Lambda keeps them after the stack is gone)
    $lg = @()
    foreach ($p in $c.LogPrefixes) {
        $lg += @(Get-List (Invoke-Aws @('logs', 'describe-log-groups', '--log-group-name-prefix', $p)) 'logGroups' | ForEach-Object { $_.logGroupName })
    }
    $inv.LogGroups = @($lg | Select-Object -Unique | Where-Object { Keep 'log group' $_ })
    $inv.OtherEnv = @($other | Select-Object -Unique)

    # IAM roles to delete: the ones you name, plus the dev-esg ones when dev-esg is included (a stack's own roles carry the stack name)
    $rr = Invoke-Aws @('iam', 'list-roles')
    if ($script:AwsError) { Fail 'iam' $false }
    $roleNames = @(Get-List $rr 'Roles' | ForEach-Object { $_.RoleName })
    $inv.IamRoles = @($roleNames | Where-Object {
            (-not $owned.ContainsKey("$_")) -and (($c.ExtraIamRoles -contains $_) -or ($c.IncludeDevEsg -and ($_ -match [regex]::Escape($c.OtherEnvPattern)) -and ($_ -notmatch $stackPrefix)))
        })

    # Sweep: things NAMED like ESG that this script does not delete (read only; to review). Stack-owned names are skipped.
    $sweep = [ordered]@{}
    function Sweep($label, $names) {
        $v = @($names | Where-Object { $_ -and ("$_" -match 'esg') -and ("$_" -notmatch $stackPrefix) -and (-not $owned.ContainsKey("$_")) } | Select-Object -Unique)
        if ($v.Count -gt 0) { $sweep[$label] = $v }
    }
    Sweep 'IAM roles (not stack-owned)' @($roleNames | Where-Object { ($inv.IamRoles -notcontains $_) -and ($_ -notlike 'AWSReservedSSO*') -and ($_ -notlike 'AWSServiceRole*') })
    Sweep 'IAM customer policies' @(Get-List (Invoke-Aws @('iam', 'list-policies', '--scope', 'Local')) 'Policies' | ForEach-Object { $_.PolicyName })
    Sweep 'SSM parameters' @(Get-List (Invoke-Aws @('ssm', 'describe-parameters')) 'Parameters' | ForEach-Object { $_.Name })
    Sweep 'CloudWatch alarms' @(Get-List (Invoke-Aws @('cloudwatch', 'describe-alarms')) 'MetricAlarms' | ForEach-Object { $_.AlarmName })
    Sweep 'CloudWatch dashboards' @(Get-List (Invoke-Aws @('cloudwatch', 'list-dashboards')) 'DashboardEntries' | ForEach-Object { $_.DashboardName })
    Sweep 'SNS topics' @(Get-List (Invoke-Aws @('sns', 'list-topics')) 'Topics' | ForEach-Object { $_.TopicArn })
    Sweep 'EventBridge rules' @(Get-List (Invoke-Aws @('events', 'list-rules')) 'Rules' | ForEach-Object { $_.Name })
    Sweep 'ECR repositories' @(Get-List (Invoke-Aws @('ecr', 'describe-repositories')) 'repositories' | ForEach-Object { $_.repositoryName })
    Sweep 'KMS aliases' @(Get-List (Invoke-Aws @('kms', 'list-aliases')) 'Aliases' | ForEach-Object { $_.AliasName })
    Sweep 'Bedrock agents' @(Get-List (Invoke-Aws @('bedrock-agent', 'list-agents')) 'agentSummaries' | ForEach-Object { $_.agentName })
    Sweep 'OpenSearch Serverless collections' @(Get-List (Invoke-Aws @('opensearchserverless', 'list-collections')) 'collectionSummaries' | ForEach-Object { $_.name })
    Sweep 'REST APIs' @(Get-List (Invoke-Aws @('apigateway', 'get-rest-apis')) 'items' | ForEach-Object { $_.name })
    Sweep 'Glue connections' @(Get-List (Invoke-Aws @('glue', 'get-connections')) 'ConnectionList' | ForEach-Object { $_.Name })
    Sweep 'Glue crawlers' @(Get-List (Invoke-Aws @('glue', 'get-crawlers')) 'Crawlers' | ForEach-Object { $_.Name })
    Sweep 'ACM certificates' @(Get-List (Invoke-Aws @('acm', 'list-certificates')) 'CertificateSummaryList' | ForEach-Object { $_.DomainName })
    Sweep 'SQS queues' @(Get-List (Invoke-Aws @('sqs', 'list-queues')) 'QueueUrls')
    $inv.Sweep = $sweep

    $inv.Notes = @($notes)
    $inv.CoreFailures = @($core)
    return [pscustomobject]$inv
}

function Write-InventorySummary {
    param($Inv)
    function Line($label, $items) {
        $n = @($items).Count
        $color = 'Gray'
        if ($n -gt 0) { $color = 'White' }
        Write-Host ("  {0,-34} {1,3}   {2}" -f $label, $n, ((@($items) | Select-Object -First 12) -join ', ')) -ForegroundColor $color
    }
    Write-Host ''
    Write-Host "Account $($Inv.Identity.Account) / $($Inv.Identity.Region) as $($Inv.Identity.Arn)" -ForegroundColor Cyan
    Write-Host 'WILL BE DELETED by the teardown (exact names):' -ForegroundColor Cyan
    Line 'CloudFormation stacks' @($Inv.Stacks | ForEach-Object { "$($_.Name) [$($_.Status)]" })
    Line 'Amplify apps' @($Inv.AmplifyApps | ForEach-Object { "$($_.Name) ($($_.Id)) repo=$($_.Repository)" })
    Line 'Amplify domains' @($Inv.AmplifyApps | ForEach-Object { $_.Domains })
    Line 'Route 53 records (ESG names only)' @($Inv.DnsRecords | ForEach-Object { "$($_.Name) $($_.Type)" })
    Line 'Cognito user pool' @($Inv.CognitoPools | ForEach-Object { "$($_.Name) ($($_.Id))" })
    Line 'S3 buckets (all versions)' $Inv.Buckets
    Line 'S3 vector buckets' $Inv.VectorBuckets
    Line 'DynamoDB tables' $Inv.Tables
    Line 'Secrets (no recovery window)' @($Inv.Secrets | ForEach-Object { $_.Name })
    Line 'Glue databases + tables' $Inv.GlueDatabases
    Line 'RDS instances' @($Inv.RdsInstances | ForEach-Object { "$($_.Id) protection=$($_.DeletionProtection)" })
    Line 'RDS manual snapshots' $Inv.RdsSnapshots
    Line 'Log groups' $Inv.LogGroups
    Line 'IAM roles (not owned by a stack)' $Inv.IamRoles
    Write-Host 'Deleted together with their stacks (listed for information):' -ForegroundColor Cyan
    Line 'Lambda functions' $Inv.LambdaFunctions
    Line 'Glue jobs' $Inv.GlueJobs
    Line 'Athena workgroups' $Inv.AthenaWorkgroups
    Line 'Step Functions' $Inv.StateMachines
    Line 'Bedrock knowledge bases' $Inv.KnowledgeBases
    Line 'Bedrock guardrails' $Inv.Guardrails
    Line 'AgentCore runtimes' $Inv.AgentRuntimes
    Line 'HTTP APIs' @($Inv.Apis | ForEach-Object { "$($_.Name) ($($_.Id))" })
    Line 'VPCs' $Inv.Vpcs
    if ($script:Cfg.IncludeDevEsg) {
        Write-Host ("  dev-esg included on request. Stacks that own dev-esg functions: {0}" -f ((@($Inv.DevEsgOwnerStacks) -join ', ')))
        if (@($Inv.DevEsgOwnerStacksMissing).Count) {
            Write-Host ("  ! owned by stacks that are NOT in the delete list: {0}. Add them with -ExtraStacks if they are ESG only; otherwise their resources stay." -f (@($Inv.DevEsgOwnerStacksMissing) -join ', ')) -ForegroundColor Yellow
        }
    }
    if ($Inv.Sweep -and $Inv.Sweep.Count -gt 0) {
        Write-Host 'Named like ESG, owned by no stack, and NOT deleted by this script (review; none of these are touched):' -ForegroundColor Yellow
        foreach ($k in $Inv.Sweep.Keys) { Write-Host ("  {0,-34} {1}" -f $k, ((@($Inv.Sweep[$k]) | Select-Object -First 10) -join ', ')) -ForegroundColor Yellow }
    }
    Write-Host 'NOT touched:' -ForegroundColor Green
    $ownIds = @($script:Cfg.AmplifyAppIds)
    $otherApps = @($Inv.AmplifyAllApps | Where-Object { $ownIds -notcontains $_.Id } | ForEach-Object { "$($_.Name) ($($_.Id))" })
    if ($otherApps.Count) { Write-Host ("  Other Amplify apps in the account: {0}" -f ($otherApps -join ', ')) }
    if (@($Inv.OtherEnv).Count) {
        Write-Host ("  Other environment ('{0}'): {1} resources found and left alone, for example:" -f $script:Cfg.OtherEnvPattern, @($Inv.OtherEnv).Count)
        @($Inv.OtherEnv | Select-Object -First 8) | ForEach-Object { Write-Host "    $_" }
    }
    Write-Host ("  Route 53 zone: {0} other records stay" -f $Inv.DnsOtherRecordCount)
    Write-Host ("  Other Cognito user pools: {0}" -f $Inv.CognitoPoolsOther)
    if (@($Inv.CognitoPoolsNotTouched).Count) { Write-Host ("  Cognito pools named like ESG but not in the allow-list: {0}" -f (@($Inv.CognitoPoolsNotTouched) -join ', ')) -ForegroundColor Yellow }
    if (@($Inv.StacksNotTouched).Count) { Write-Host ("  Stacks named like ESG but not in the allow-list: {0}" -f (@($Inv.StacksNotTouched) -join ', ')) -ForegroundColor Yellow }
    if (@($Inv.BucketsNotTouched).Count) { Write-Host ("  Buckets named esg-* but not in the allow-list: {0}" -f (@($Inv.BucketsNotTouched) -join ', ')) -ForegroundColor Yellow }
    if (@($Inv.SecretsProtected).Count) { Write-Host ("  Kept on purpose (input credential): {0}" -f (@($Inv.SecretsProtected) -join ', ')) }
    Write-Host '  CDK bootstrap (CDKToolkit stack and its assets bucket), other apps in the account'
    if (@($Inv.Notes).Count) {
        Write-Host 'Notes:' -ForegroundColor Yellow
        @($Inv.Notes) | ForEach-Object { Write-Host "  $_" -ForegroundColor Yellow }
    }
}

function Test-SharedDependencies {
    # Does anything of the other environment use what the teardown deletes? Reads the environment variables of its Lambda
    # functions and the definitions of its state machines (read only). IAM policies and event rules are not read.
    param($Inv)
    $c = $script:Cfg
    $names = @()
    $names += @($Inv.Buckets) + @($Inv.Tables) + @($Inv.GlueDatabases) + @($Inv.KnowledgeBaseIds) + @($Inv.VectorBuckets) + @($Inv.LambdaFunctions) + @($Inv.StateMachines)
    $names += @($Inv.Apis | ForEach-Object { $_.Id }) + @($Inv.CognitoPools | ForEach-Object { $_.Id }) + @($Inv.Secrets | ForEach-Object { $_.Name })
    $names = @($names | Where-Object { $_ -and ("$_".Length -ge 6) } | Select-Object -Unique)
    $hits = New-Object System.Collections.ArrayList
    function Scan($where, $text) {
        foreach ($n in $names) {
            if ($text -match ('(?<![A-Za-z0-9_-])' + [regex]::Escape($n) + '(?![A-Za-z0-9_-])')) { [void]$hits.Add("$where uses $n") }
        }
    }
    foreach ($fn in @($Inv.OtherEnvLambdas)) {
        $cfg = Invoke-Aws @('lambda', 'get-function-configuration', '--function-name', $fn)
        if ($script:AwsError) { [void]$hits.Add("$fn : configuration could not be read ($($script:AwsError))"); continue }
        if ($cfg.Environment -and $cfg.Environment.Variables) {
            foreach ($p in $cfg.Environment.Variables.PSObject.Properties) { Scan "$fn (variable $($p.Name))" "$($p.Value)" }
        }
    }
    foreach ($arn in @($Inv.OtherEnvStateMachineArns)) {
        $d = Invoke-Aws @('stepfunctions', 'describe-state-machine', '--state-machine-arn', $arn)
        if ($script:AwsError) { [void]$hits.Add("$arn : definition could not be read ($($script:AwsError))"); continue }
        Scan "state machine $($d.name)" "$($d.definition)"
    }
    return @($hits | Select-Object -Unique)
}

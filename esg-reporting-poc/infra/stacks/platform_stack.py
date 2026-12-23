"""ESG Intelligence Platform stack.

Creates (everything NEW; the existing report pipeline, Glue jobs, buckets and Lambdas are referenced by name):
    - DynamoDB usage table (token FinOps)
    - Cognito user pool (admin-created users, groups admin/viewer, hosted UI with PKCE) and a JWT-protected HTTP API
    - esg-platform-api Lambda (chat turns and scans run asynchronously, results are polled)
    - Secrets Manager secret for PII pseudonymisation, Bedrock Guardrail for PII
    - esg-agent-trigger Lambda + EventBridge rule (report state machine finished -> AgentCore supervise)
    - daily regulatory scan schedule
    - GHG inventory state machine (from step_functions/esg_ghg_inventory.asl.json)
    - AgentCore Runtime (container built from agentcore/Dockerfile, ARM64) with its execution role
    - IAM managed policy to attach to the EXISTING pipeline Lambda roles so they can write usage metering

Deploy:  cdk deploy EsgPlatformStack -c appUrl=https://<branch>.<appid>.amplifyapp.com   (see docs/DEPLOY_PLATFORM.md)
"""

from __future__ import annotations

from pathlib import Path

from aws_cdk import (
    CfnOutput, Duration, IgnoreMode, RemovalPolicy, Stack, Tags,
    aws_apigatewayv2 as apigw,
    aws_bedrock as bedrock,
    aws_bedrockagentcore as agentcore,
    aws_cognito as cognito,
    aws_dynamodb as ddb,
    aws_ecr_assets as ecr_assets,
    aws_s3_assets as s3_assets,
    aws_events as events,
    aws_events_targets as targets,
    aws_iam as iam,
    aws_lambda as _lambda,
    aws_logs as logs,
    aws_secretsmanager as secretsmanager,
    aws_sqs as sqs,
    aws_stepfunctions as sfn,
)
from aws_cdk.aws_apigatewayv2_authorizers import HttpJwtAuthorizer
from aws_cdk.aws_apigatewayv2_integrations import HttpLambdaIntegration
from constructs import Construct

POC = Path(__file__).resolve().parents[2]  # esg-reporting-poc/

PLATFORM_FN_NAME = "esg-platform-api"
TRIGGER_FN_NAME = "esg-agent-trigger"
GHG_SM_NAME = "ESGGhgInventoryStateMachine"
REPORT_SM_NAME = "ESGReportGenerationStateMachine"
GLUE_JOBS = ["esg-etl-scope1-direct", "esg-etl-scope2-indirect", "esg-etl-scope3-pcaf", "esg-etl-aggregation"]
PIPELINE_LAMBDAS = ["esg-validate-input", "esg-athena-query", "esg-section-gen", "esg-validation", "esg-filter-sections", "esg-assembly-doc"]
DATA_BUCKETS = ["esg-data-raw", "esg-data-curated", "esg-data-aggregated", "esg-output-reports", "esg-kb-documents"]
# Files that must not reach the container build context (keeps the asset small and the hash stable)
IMAGE_EXCLUDE = ["data", "result", "docs", "infra", "cdk.out", "tests", "glue_jobs", "sql", "step_functions", "templates", "prompts",
                 "benchmark_advisory", "scripts", "**/__pycache__", "**/*.pyc", ".git", "*.md", "build", ".pytest_cache", "agent", "config",
                 "lambda/section_gen", "lambda/validation", "lambda/athena_query", "lambda/assembly_doc", "lambda/filter_sections", "lambda/validate_input",
                 "lambda/dashboard_data", "lambda/history", "lambda/review_handler", "lambda/status_check", "lambda/platform_api", "lambda/agent_trigger", "lambda/rds_seed", "lambda/data_tools", "lambda/data_adjust"]


class EsgPlatformStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, *, app_url: str, kb_id: str, dev_origin: str | None = None,
                 company_name: str = "Bank Nusantara Sejahtera", routing_profile: str = "quality", agent_packaging: str = "zip", **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)
        acct, region = self.account, self.region
        output_bucket = f"esg-output-reports-{acct}"
        report_sm_arn = f"arn:aws:states:{region}:{acct}:stateMachine:{REPORT_SM_NAME}"
        ghg_sm_arn = f"arn:aws:states:{region}:{acct}:stateMachine:{GHG_SM_NAME}"
        sync_sm_arn = f"arn:aws:states:{region}:{acct}:stateMachine:ESGDataSyncStateMachine"  # created by EsgDataStack (referenced by name)
        platform_fn_arn = f"arn:aws:lambda:{region}:{acct}:function:{PLATFORM_FN_NAME}"
        bucket_arns = [f"arn:aws:s3:::{b}-{acct}" for b in DATA_BUCKETS]
        bucket_objs = [a + "/*" for a in bucket_arns]
        Tags.of(self).add("Project", "ESG")
        origins = [app_url.rstrip("/")] + ([dev_origin] if dev_origin else [])
        two_weeks = logs.RetentionDays.TWO_WEEKS
        model_arns = [f"arn:aws:bedrock:{region}:{acct}:inference-profile/us.anthropic.claude-*-4-5-*", "arn:aws:bedrock:*::foundation-model/anthropic.claude-*-4-5-*",
                      f"arn:aws:bedrock:{region}:{acct}:inference-profile/us.anthropic.claude-sonnet-5-5*", "arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-5-5*"]

        # ── identity: Cognito (users are created by an administrator, nobody can self-register) ─────
        pool = cognito.UserPool(
            self, "UserPool", user_pool_name="esg-intelligence", self_sign_up_enabled=False, sign_in_aliases=cognito.SignInAliases(email=True),
            standard_attributes=cognito.StandardAttributes(email=cognito.StandardAttribute(required=True, mutable=False)),
            password_policy=cognito.PasswordPolicy(min_length=12, require_lowercase=True, require_uppercase=True, require_digits=True, require_symbols=True),
            mfa=cognito.Mfa.OPTIONAL, mfa_second_factor=cognito.MfaSecondFactor(otp=True, sms=False),
            account_recovery=cognito.AccountRecovery.EMAIL_ONLY, removal_policy=RemovalPolicy.RETAIN_ON_UPDATE_OR_DELETE, deletion_protection=False)
        for g, d in (("admin", "Can run scans, attest compliance items and see everything"), ("viewer", "Read-only access plus chat and scenarios")):
            cognito.CfnUserPoolGroup(self, f"Group{g.title()}", user_pool_id=pool.user_pool_id, group_name=g, description=d)
        cognito.CfnUserPoolGroup(self, "GroupMasterAdministrator", user_pool_id=pool.user_pool_id, group_name="master-administrator", precedence=0,
                                 description="Every administrator right plus deleting users, resetting passwords and granting the master role")
        pool_domain = pool.add_domain("Domain", cognito_domain=cognito.CognitoDomainOptions(domain_prefix=f"esg-intel-{acct}"))
        web_client = pool.add_client(
            "WebClient", user_pool_client_name="esg-web", generate_secret=False, prevent_user_existence_errors=True, auth_flows=cognito.AuthFlow(),
            o_auth=cognito.OAuthSettings(flows=cognito.OAuthFlows(authorization_code_grant=True), scopes=[cognito.OAuthScope.OPENID, cognito.OAuthScope.EMAIL, cognito.OAuthScope.PROFILE],
                                         callback_urls=[o + "/" for o in origins], logout_urls=[o + "/" for o in origins]),
            access_token_validity=Duration.hours(1), id_token_validity=Duration.hours(1), refresh_token_validity=Duration.days(7),
            supported_identity_providers=[cognito.UserPoolClientIdentityProvider.COGNITO])

        # ── secrets and guardrail ──────────────────────────────────────────────────────────────────
        pii_secret = secretsmanager.Secret.from_secret_name_v2(self, "PiiTokenSecret", "esg/pii-token-secret")  # created by EsgFoundationStack
        guardrail = bedrock.CfnGuardrail(
            self, "PiiGuardrail", name="esg-pii-guardrail", description="Second layer behind the regex masker (UU PDP)",
            blocked_input_messaging="This request contains personal data that cannot be processed.", blocked_outputs_messaging="The response was withheld because it contained personal data.",
            sensitive_information_policy_config=bedrock.CfnGuardrail.SensitiveInformationPolicyConfigProperty(
                pii_entities_config=[bedrock.CfnGuardrail.PiiEntityConfigProperty(type=t, action="ANONYMIZE") for t in ("EMAIL", "PHONE", "NAME", "ADDRESS")],
                regexes_config=[bedrock.CfnGuardrail.RegexConfigProperty(name="NIK", pattern=r"\b\d{16}\b", action="ANONYMIZE", description="Indonesian national ID"),
                                bedrock.CfnGuardrail.RegexConfigProperty(name="NPWP", pattern=r"\d{2}\.\d{3}\.\d{3}\.\d-\d{3}\.\d{3}", action="ANONYMIZE", description="Indonesian tax ID")]))
        guardrail_version = bedrock.CfnGuardrailVersion(self, "PiiGuardrailVersion", guardrail_identifier=guardrail.attr_guardrail_id, description="v1")

        # ── usage table ────────────────────────────────────────────────────────────────────────────
        usage = ddb.Table(self, "UsageTable", table_name="esg-llm-usage", partition_key=ddb.Attribute(name="day", type=ddb.AttributeType.STRING),
                          sort_key=ddb.Attribute(name="sk", type=ddb.AttributeType.STRING), billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
                          removal_policy=RemovalPolicy.DESTROY, time_to_live_attribute="ttl")  # 14-day usage history by design
        # Learned success rates of correction strategies. Tiny, and valuable over time, so it is kept (no TTL).
        memory = ddb.Table(self, "AgentMemoryTable", partition_key=ddb.Attribute(name="key", type=ddb.AttributeType.STRING),
                           billing_mode=ddb.BillingMode.PAY_PER_REQUEST, removal_policy=RemovalPolicy.RETAIN_ON_UPDATE_OR_DELETE, point_in_time_recovery=True)
        # Chat history shown in the UI (list + transcript per user), 14-day TTL. The agent's own context lives in AgentCore Memory.
        convs = ddb.Table(self, "ConversationsTable", partition_key=ddb.Attribute(name="user", type=ddb.AttributeType.STRING),
                          sort_key=ddb.Attribute(name="sk", type=ddb.AttributeType.STRING), billing_mode=ddb.BillingMode.PAY_PER_REQUEST,
                          removal_policy=RemovalPolicy.DESTROY, time_to_live_attribute="ttl")
        jobs = ddb.Table(self, "ChatJobsTable", table_name="esg-chat-jobs", partition_key=ddb.Attribute(name="job_id", type=ddb.AttributeType.STRING),
                         billing_mode=ddb.BillingMode.PAY_PER_REQUEST, removal_policy=RemovalPolicy.DESTROY, time_to_live_attribute="ttl")

        # ── platform API Lambda ────────────────────────────────────────────────────────────────────
        layer_dir = POC / "build" / "layer"
        layers = [_lambda.LayerVersion(self, "Boto3Layer", code=_lambda.Code.from_asset(str(layer_dir)), compatible_runtimes=[_lambda.Runtime.PYTHON_3_12],
                                       description="Recent boto3 (bedrock-agentcore client). Built by scripts/build_layer.sh")] if layer_dir.exists() else []
        if not layers:
            raise RuntimeError("build/layer is missing. Run: bash scripts/build_layer.sh (the Lambda runtime's boto3 may not include bedrock-agentcore).")

        env = {
            "OUTPUT_BUCKET": output_bucket, "BANK_ID": "GENERIC_FI_001", "COMPANY_NAME": company_name, "BASE_YEAR": "2023", "AWS_ACCOUNT_ID": acct,
            "USAGE_TABLE": usage.table_name, "MODEL_ROUTING_PROFILE": routing_profile, "ALLOWED_ORIGIN": origins[0],
            "ATHENA_WORKGROUP": "esg-reporting-workgroup", "CHAT_JOBS_TABLE": jobs.table_name, "CHAT_WORKER_TIMEOUT_S": "600", "CONVERSATIONS_TABLE": convs.table_name, "USER_POOL_ID": pool.user_pool_id, "CONVERSATION_TTL_DAYS": "14", "USAGE_TTL_DAYS": "14", "JOB_TTL_DAYS": "14",
            "PII_TOKEN_SECRET_ARN": pii_secret.secret_name, "PII_REQUIRE_SECRET": "1",
            "PII_GUARDRAIL_ID": guardrail.attr_guardrail_id, "PII_GUARDRAIL_VERSION": guardrail_version.attr_version,
            "MASKING_POLICY_BUCKET": output_bucket,
        }
        platform_fn = _lambda.Function(
            self, "PlatformFn", function_name=PLATFORM_FN_NAME, runtime=_lambda.Runtime.PYTHON_3_12, handler="platform_api.handler.lambda_handler",
            code=_lambda.Code.from_asset(str(POC / "lambda"), ignore_mode=IgnoreMode.GIT,
                                         exclude=["/*", "!/_shared", "!/platform_api", "__pycache__", "*.pyc"]),
            # 600 s: a chat turn runs in an asynchronous self-invocation and may take several minutes (CHAT_WORKER_TIMEOUT_S).
            # retry_attempts=0: Lambda must not re-run a timed-out chat turn (that re-ran the same prompt on the agent).
            timeout=Duration.seconds(600), retry_attempts=0, memory_size=512, environment=env, layers=layers, log_retention=two_weeks, tracing=_lambda.Tracing.ACTIVE,
            description="ESG platform API: compliance, GHG inventory, portfolio, scenarios, governance, FinOps")
        usage.grant_read_write_data(platform_fn)  # read for FinOps, write for the regulatory classifier's own metering
        jobs.grant_read_write_data(platform_fn)
        convs.grant_read_write_data(platform_fn)
        kb_bucket_arn = f"arn:aws:s3:::esg-kb-documents-{acct}"
        platform_fn.add_to_role_policy(iam.PolicyStatement(actions=["s3:PutObject"],  # Report Builder: template versions and publishing
                                                           resources=[f"{kb_bucket_arn}/prompts/templates/*", f"{kb_bucket_arn}/template-versions/*"]))
        pii_secret.grant_read(platform_fn)
        platform_fn.add_to_role_policy(iam.PolicyStatement(  # in-app user management (lambda/platform_api/users.py checks the caller's role)
            actions=["cognito-idp:ListUsers", "cognito-idp:ListUsersInGroup", "cognito-idp:AdminCreateUser", "cognito-idp:AdminAddUserToGroup",
                     "cognito-idp:AdminRemoveUserFromGroup", "cognito-idp:AdminDisableUser", "cognito-idp:AdminEnableUser", "cognito-idp:AdminDeleteUser",
                     "cognito-idp:AdminResetUserPassword", "cognito-idp:AdminUserGlobalSignOut"],
            resources=[pool.user_pool_arn]))
        platform_fn.add_to_role_policy(iam.PolicyStatement(actions=["lambda:InvokeFunction"], resources=[platform_fn_arn]))  # asynchronous self-invocation (chat turns, scans)
        platform_fn.add_to_role_policy(iam.PolicyStatement(actions=["lambda:InvokeFunction"],  # approved data corrections (EsgDataStack)
                                                           resources=[f"arn:aws:lambda:{region}:{acct}:function:esg-data-adjust"]))
        platform_fn.add_to_role_policy(iam.PolicyStatement(actions=["athena:StartQueryExecution", "athena:GetQueryExecution", "athena:GetQueryResults", "athena:StopQueryExecution"],
                                                           resources=[f"arn:aws:athena:{region}:{acct}:workgroup/esg-reporting-workgroup"]))
        platform_fn.add_to_role_policy(iam.PolicyStatement(actions=["glue:GetTable", "glue:GetTables", "glue:GetDatabase", "glue:GetPartitions"],
                                                           resources=[f"arn:aws:glue:{region}:{acct}:catalog", f"arn:aws:glue:{region}:{acct}:database/esg_*",
                                                                      f"arn:aws:glue:{region}:{acct}:table/esg_*/*"]))
        platform_fn.add_to_role_policy(iam.PolicyStatement(actions=["s3:GetObject", "s3:ListBucket", "s3:GetBucketLocation"], resources=bucket_arns + bucket_objs))
        platform_fn.add_to_role_policy(iam.PolicyStatement(actions=["s3:PutObject", "s3:AbortMultipartUpload"], resources=[f"arn:aws:s3:::{output_bucket}/*"]))
        # Athena writes query results with the CALLER's permissions into the workgroup's result bucket
        athena_results = f"arn:aws:s3:::esg-athena-results-{acct}"
        platform_fn.add_to_role_policy(iam.PolicyStatement(actions=["s3:GetObject", "s3:PutObject", "s3:ListBucket", "s3:GetBucketLocation", "s3:AbortMultipartUpload"],
                                                           resources=[athena_results, athena_results + "/*"]))
        platform_fn.add_to_role_policy(iam.PolicyStatement(actions=["states:ListExecutions"], resources=[report_sm_arn]))
        platform_fn.add_to_role_policy(iam.PolicyStatement(actions=["states:DescribeExecution", "states:GetExecutionHistory"],  # history and run checkpoints
                                                           resources=[f"arn:aws:states:{region}:{acct}:execution:{n}:*" for n in (REPORT_SM_NAME, GHG_SM_NAME, "ESGDataSyncStateMachine")]))
        platform_fn.add_to_role_policy(iam.PolicyStatement(actions=["bedrock:InvokeModel"], resources=model_arns))
        platform_fn.add_to_role_policy(iam.PolicyStatement(actions=["bedrock:ApplyGuardrail"], resources=[guardrail.attr_guardrail_arn]))
        platform_fn.add_to_role_policy(iam.PolicyStatement(actions=["bedrock-agentcore:InvokeAgentRuntime"], resources=[f"arn:aws:bedrock-agentcore:{region}:{acct}:runtime/*"]))

        http_api = apigw.HttpApi(self, "PlatformApi", api_name="esg-platform-api", create_default_stage=False,
                                 cors_preflight=apigw.CorsPreflightOptions(allow_origins=origins, allow_methods=[apigw.CorsHttpMethod.GET, apigw.CorsHttpMethod.POST, apigw.CorsHttpMethod.OPTIONS],
                                                                           allow_headers=["Content-Type", "Authorization"], max_age=Duration.hours(1)))
        apigw.HttpStage(self, "ProdStage", http_api=http_api, stage_name="$default", auto_deploy=True, throttle=apigw.ThrottleSettings(rate_limit=30, burst_limit=60))
        authorizer = HttpJwtAuthorizer("CognitoJwt", f"https://cognito-idp.{region}.amazonaws.com/{pool.user_pool_id}", jwt_audience=[web_client.user_pool_client_id])
        integ = HttpLambdaIntegration("PlatformIntegration", platform_fn)
        http_api.add_routes(path="/{proxy+}", methods=[apigw.HttpMethod.GET, apigw.HttpMethod.POST], integration=integ, authorizer=authorizer)
        http_api.add_routes(path="/health", methods=[apigw.HttpMethod.GET], integration=integ)  # open on purpose: no data, used for smoke tests

        # ── GHG inventory state machine ────────────────────────────────────────────────────────────
        ghg_role = iam.Role(self, "GhgSfnRole", assumed_by=iam.ServicePrincipal("states.amazonaws.com"))
        ghg_role.add_to_policy(iam.PolicyStatement(actions=["glue:StartJobRun", "glue:GetJobRun", "glue:GetJobRuns", "glue:BatchStopJobRun"],
                                                   resources=[f"arn:aws:glue:{region}:{acct}:job/{j}" for j in GLUE_JOBS]))
        ghg_role.add_to_policy(iam.PolicyStatement(actions=["lambda:InvokeFunction"], resources=[platform_fn_arn, platform_fn_arn + ":*"]))
        ghg_role.add_to_policy(iam.PolicyStatement(actions=["events:PutTargets", "events:PutRule", "events:DescribeRule"],
                                                   resources=[f"arn:aws:events:{region}:{acct}:rule/StepFunctionsGetEventsForGlueJobsRule"]))
        asl = (POC / "step_functions" / "esg_ghg_inventory.asl.json").read_text()
        sfn.CfnStateMachine(self, "GhgStateMachine", state_machine_name=GHG_SM_NAME, role_arn=ghg_role.role_arn, definition_string=asl,
                            definition_substitutions={"PlatformFnArn": platform_fn_arn})

        # ── AgentCore Runtime ──────────────────────────────────────────────────────────────────────
        if agent_packaging not in ("zip", "container"):
            raise ValueError("agent_packaging must be 'zip' (direct code deployment, no Docker) or 'container'")
        rt_role = iam.Role(self, "RuntimeRole", assumed_by=iam.ServicePrincipal(
            "bedrock-agentcore.amazonaws.com", conditions={"StringEquals": {"aws:SourceAccount": acct}, "ArnLike": {"aws:SourceArn": f"arn:aws:bedrock-agentcore:{region}:{acct}:*"}}))
        if agent_packaging == "container":
            image = ecr_assets.DockerImageAsset(self, "OrchestratorImage", directory=str(POC), file="agentcore/Dockerfile",
                                                platform=ecr_assets.Platform.LINUX_ARM64, exclude=IMAGE_EXCLUDE)
            image.repository.grant_pull(rt_role)
            rt_role.add_to_policy(iam.PolicyStatement(actions=["ecr:GetAuthorizationToken"], resources=["*"]))
            artifact = agentcore.CfnRuntime.AgentRuntimeArtifactProperty(container_configuration=agentcore.CfnRuntime.ContainerConfigurationProperty(container_uri=image.image_uri))
        else:
            zip_path = POC / "build" / "agent.zip"
            if not zip_path.exists():
                raise RuntimeError("build/agent.zip is missing. Run: python scripts/build_agent_zip.py (no Docker needed), or deploy with -c agentPackaging=container.")
            code = s3_assets.Asset(self, "OrchestratorCode", path=str(zip_path))
            code.grant_read(rt_role)
            artifact = agentcore.CfnRuntime.AgentRuntimeArtifactProperty(code_configuration=agentcore.CfnRuntime.CodeConfigurationProperty(
                code=agentcore.CfnRuntime.CodeProperty(s3=agentcore.CfnRuntime.S3LocationProperty(bucket=code.s3_bucket_name, prefix=code.s3_object_key)),
                entry_point=["opentelemetry-instrument", "app.py"], runtime="PYTHON_3_12"))
        rt_role.add_to_policy(iam.PolicyStatement(actions=["logs:CreateLogGroup", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams", "logs:DescribeLogGroups"],
                                                  resources=[f"arn:aws:logs:{region}:{acct}:log-group:/aws/bedrock-agentcore/runtimes/*", f"arn:aws:logs:{region}:{acct}:log-group:/aws/bedrock-agentcore/runtimes/*:log-stream:*"]))
        rt_role.add_to_policy(iam.PolicyStatement(actions=["logs:PutResourcePolicy", "logs:DescribeResourcePolicies", "logs:PutRetentionPolicy"],
                                                  resources=[f"arn:aws:logs:{region}:{acct}:log-group:/aws/bedrock-agentcore/runtimes/*", f"arn:aws:logs:{region}:{acct}:*"]))
        rt_role.add_to_policy(iam.PolicyStatement(actions=["xray:PutTraceSegments", "xray:PutTelemetryRecords", "xray:GetSamplingRules", "xray:GetSamplingTargets", "cloudwatch:PutMetricData"], resources=["*"]))
        rt_role.add_to_policy(iam.PolicyStatement(actions=["bedrock-agentcore:GetWorkloadAccessToken", "bedrock-agentcore:GetWorkloadAccessTokenForJWT", "bedrock-agentcore:GetWorkloadAccessTokenForUserId"],
                                                  resources=[f"arn:aws:bedrock-agentcore:{region}:{acct}:workload-identity-directory/default", f"arn:aws:bedrock-agentcore:{region}:{acct}:workload-identity-directory/default/workload-identity/*"]))
        rt_role.add_to_policy(iam.PolicyStatement(actions=["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"], resources=model_arns))
        rt_role.add_to_policy(iam.PolicyStatement(actions=["secretsmanager:GetSecretValue"], resources=[pii_secret.secret_arn]))
        rt_role.add_to_policy(iam.PolicyStatement(actions=["states:StartExecution", "states:DescribeExecution", "states:GetExecutionHistory", "states:StopExecution"],
                                                  resources=[report_sm_arn, ghg_sm_arn, sync_sm_arn, f"arn:aws:states:{region}:{acct}:execution:{REPORT_SM_NAME}:*",
                                                             f"arn:aws:states:{region}:{acct}:execution:{GHG_SM_NAME}:*", f"arn:aws:states:{region}:{acct}:execution:ESGDataSyncStateMachine:*"]))
        fn_arns = [f"arn:aws:lambda:{region}:{acct}:function:{n}" for n in PIPELINE_LAMBDAS + [PLATFORM_FN_NAME, "esg-data-tools"]]
        rt_role.add_to_policy(iam.PolicyStatement(actions=["lambda:InvokeFunction"], resources=fn_arns))
        rt_role.add_to_policy(iam.PolicyStatement(actions=["s3:GetObject", "s3:ListBucket"], resources=bucket_arns + bucket_objs))
        rt_role.add_to_policy(iam.PolicyStatement(actions=["s3:PutObject", "s3:DeleteObject"], resources=[f"arn:aws:s3:::{output_bucket}/*"]))
        rt_role.add_to_policy(iam.PolicyStatement(actions=["bedrock:Retrieve"], resources=[f"arn:aws:bedrock:{region}:{acct}:knowledge-base/{kb_id}"]))

        # Short-term conversation memory for the agent (no long-term extraction strategies), events expire after 14 days
        chat_memory = agentcore.CfnMemory(self, "ChatMemory", name="esg_chat_memory", event_expiry_duration=14,
                                          description="Conversation context of the ESG orchestrator, per user and conversation")
        rt_role.add_to_policy(iam.PolicyStatement(actions=["bedrock-agentcore:CreateEvent", "bedrock-agentcore:ListEvents", "bedrock-agentcore:GetEvent",
                                                           "bedrock-agentcore:DeleteEvent", "bedrock-agentcore:ListSessions", "bedrock-agentcore:GetMemory",
                                                           "bedrock-agentcore:ListActors"], resources=[chat_memory.attr_memory_arn]))

        runtime = agentcore.CfnRuntime(
            self, "OrchestratorRuntime", agent_runtime_name="esg_orchestrator", description="ESG report orchestrator: routes requests, supervises Step Functions, self-corrects validation failures",
            role_arn=rt_role.role_arn, agent_runtime_artifact=artifact,
            network_configuration=agentcore.CfnRuntime.NetworkConfigurationProperty(network_mode="PUBLIC"),
            environment_variables={
                "AWS_REGION": region, "AWS_ACCOUNT_ID": acct, "REPORT_STATE_MACHINE_ARN": report_sm_arn, "GHG_STATE_MACHINE_ARN": ghg_sm_arn,
                "SYNC_STATE_MACHINE_ARN": sync_sm_arn, "DATA_TOOLS_FUNCTION": "esg-data-tools", "OUTPUT_BUCKET": output_bucket, "MASKING_POLICY_BUCKET": output_bucket, "PLATFORM_FUNCTION": PLATFORM_FN_NAME, "KB_ID": kb_id, "BANK_ID": "GENERIC_FI_001",
                "MAX_CORRECTION_ATTEMPTS": "2", "SECTION_BUDGET_USD": "0.40", "RUN_BUDGET_USD": "1.50", "AGENT_MEMORY_TABLE": memory.table_name, "MAX_PIPELINE_RESTARTS": "1", "MODEL_ROUTING_PROFILE": routing_profile, "USAGE_TABLE": usage.table_name,
                "VALIDATOR_CALIBRATION": "on", "AGENT_MEMORY_ID": chat_memory.attr_memory_id, "PII_TOKEN_SECRET_ARN": pii_secret.secret_name, "PII_REQUIRE_SECRET": "1", "USAGE_TTL_DAYS": "14"})
        # The runtime creates its own log group as soon as it starts, so the group cannot be created here (AlreadyExists).
        # LogRetention is a custom resource that creates the group if needed and sets the 14-day retention either way.
        logs.LogRetention(self, "RuntimeLogsRetention", log_group_name=f"/aws/bedrock-agentcore/runtimes/{runtime.attr_agent_runtime_id}-DEFAULT", retention=two_weeks)
        rt_role.add_to_policy(iam.PolicyStatement(actions=["dynamodb:PutItem"], resources=[usage.table_arn]))
        memory.grant_read_write_data(rt_role)
        runtime.node.add_dependency(rt_role)

        # ── wire the Lambda to the runtime (done with an escape hatch to avoid a circular reference) ──
        platform_fn.add_environment("AGENTCORE_RUNTIME_ARN", runtime.attr_agent_runtime_arn)

        # ── agent trigger ──────────────────────────────────────────────────────────────────────────
        trigger = _lambda.Function(
            self, "TriggerFn", function_name=TRIGGER_FN_NAME, runtime=_lambda.Runtime.PYTHON_3_12, handler="handler.lambda_handler",
            code=_lambda.Code.from_asset(str(POC / "lambda" / "agent_trigger")), timeout=Duration.seconds(60), memory_size=256, layers=layers,
            environment={"AGENTCORE_RUNTIME_ARN": runtime.attr_agent_runtime_arn, "REPORT_STATE_MACHINE_ARN": report_sm_arn}, log_retention=two_weeks, tracing=_lambda.Tracing.ACTIVE)
        trigger.add_to_role_policy(iam.PolicyStatement(actions=["bedrock-agentcore:InvokeAgentRuntime"], resources=[f"arn:aws:bedrock-agentcore:{region}:{acct}:runtime/*"]))
        dlq = sqs.Queue(self, "TriggerDlq", queue_name="esg-agent-trigger-dlq", retention_period=Duration.days(14), enforce_ssl=True)
        events.Rule(self, "ReportFinished", description="Report pipeline reached a terminal state: hand over to the AgentCore orchestrator",
                    event_pattern=events.EventPattern(source=["aws.states"], detail_type=["Step Functions Execution Status Change"],
                                                      detail={"stateMachineArn": [report_sm_arn], "status": ["SUCCEEDED", "FAILED", "TIMED_OUT", "ABORTED"]}),
                    targets=[targets.LambdaFunction(trigger, retry_attempts=2, dead_letter_queue=dlq)])
        events.Rule(self, "RegulatoryScan", description="Daily regulatory change scan", schedule=events.Schedule.cron(minute="0", hour="1"),
                    targets=[targets.LambdaFunction(platform_fn, retry_attempts=1)])

        # read by EsgFrontendStack (Amplify environment variables), so the frontend never needs hand-copied values
        self.api_url = http_api.api_endpoint
        self.cognito_client_id = web_client.user_pool_client_id
        self.cognito_domain_url = f"https://{pool_domain.domain_name}.auth.{region}.amazoncognito.com"
        CfnOutput(self, "PlatformApiUrl", value=http_api.api_endpoint, description="VITE_PLATFORM_API_URL")
        CfnOutput(self, "CognitoUserPoolId", value=pool.user_pool_id)
        CfnOutput(self, "CognitoClientId", value=web_client.user_pool_client_id, description="VITE_COGNITO_CLIENT_ID")
        CfnOutput(self, "CognitoDomain", value=f"https://{pool_domain.domain_name}.auth.{region}.amazoncognito.com", description="VITE_COGNITO_DOMAIN")
        CfnOutput(self, "AgentRuntimeArn", value=runtime.attr_agent_runtime_arn)
        CfnOutput(self, "GhgStateMachineArn", value=ghg_sm_arn)
        CfnOutput(self, "UsageTableName", value=usage.table_name)
        CfnOutput(self, "AgentMemoryTableName", value=memory.table_name)

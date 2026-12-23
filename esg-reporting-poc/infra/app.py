#!/usr/bin/env python3
# =============================================================================
# ESG Reporting POC - CDK App Entry Point
# =============================================================================

import aws_cdk as cdk
from stacks.esg_infra_stack import EsgInfraStack
from stacks.platform_stack import EsgPlatformStack
from stacks.network_stack import EsgNetworkStack
from stacks.database_stack import EsgDatabaseStack
from stacks.data_stack import EsgDataStack
from stacks.foundation_stack import EsgFoundationStack
from stacks.frontend_stack import EsgFrontendStack

app = cdk.App()

EsgInfraStack(app, "EsgReportingPocStack",
    env=cdk.Environment(
        region="us-east-1"  # N. Virginia
    ),
    tags={
        "Project": "ESG",
        "Env": "POC",
        "Team": "Sustainability"
    }
)

# Source database path: deploy in this order  EsgNetworkStack -> EsgDatabaseStack -> EsgDataStack
_env = cdk.Environment(account=app.node.try_get_context("account") or __import__("os").environ.get("CDK_DEFAULT_ACCOUNT"), region="us-east-1")
if _env.account:
    _foundation = EsgFoundationStack(app, "EsgFoundationStack", env=_env, routing_profile=app.node.try_get_context("routingProfile") or "quality")
    _net = EsgNetworkStack(app, "EsgNetworkStack", env=_env)
    _db = EsgDatabaseStack(app, "EsgDatabaseStack", env=_env, vpc=_net.vpc, db_sg=_net.db_sg)
    EsgDataStack(app, "EsgDataStack", env=_env, vpc=_net.vpc, glue_sg=_net.glue_sg, tools_sg=_net.tools_sg, db=_db.db,
                 master_secret=_db.master_secret, reader_secret=_db.reader_secret)

# Platform stack. Needs: -c appUrl=https://<branch>.<amplify-app-id>.amplifyapp.com  (the exact origin of the frontend)
_app_url = app.node.try_get_context("appUrl")
if _app_url:
    if not str(_app_url).startswith("https://") or str(_app_url).rstrip("/").count("/") > 2:
        raise SystemExit("appUrl must be an https origin without a path, e.g. https://main-agentcore.d1abc.amplifyapp.com")
    _platform = EsgPlatformStack(app, "EsgPlatformStack", kb_id=_foundation.kb_id, env=cdk.Environment(account=app.node.try_get_context("account") or __import__("os").environ.get("CDK_DEFAULT_ACCOUNT"), region="us-east-1"),
                     app_url=str(_app_url), dev_origin=app.node.try_get_context("devOrigin"),
                     routing_profile=app.node.try_get_context("routingProfile") or "quality",
                     agent_packaging=app.node.try_get_context("agentPackaging") or "zip")


# Frontend (Amplify app, branch, VITE_* variables, custom domain). Needs the platform stack and -c amplifyRepo=https://github.com/<owner>/<repo>.
# appUrl should then be the custom domain (https://esg.tmi.tokaicom-mitra.co.id): it is known before the Amplify app exists.
_amplify_repo = app.node.try_get_context("amplifyRepo")
if _app_url and _amplify_repo:
    EsgFrontendStack(app, "EsgFrontendStack", env=cdk.Environment(account=app.node.try_get_context("account") or __import__("os").environ.get("CDK_DEFAULT_ACCOUNT"), region="us-east-1"),
                     repository=str(_amplify_repo), branch=app.node.try_get_context("amplifyBranch") or "main-agentcore",
                     domain_name=app.node.try_get_context("customDomain"), api_url=_platform.api_url,
                     cognito_client_id=_platform.cognito_client_id, cognito_domain_url=_platform.cognito_domain_url)

app.synth()

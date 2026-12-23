"""Frontend hosting: the Amplify app, its branch, the three VITE_* variables and the custom domain.

Until now this lived only in the Amplify console. As code, a teardown and re-create is one deploy:

    cdk deploy EsgFrontendStack --app "python app.py" -c appUrl=https://esg.tmi.tokaicom-mitra.co.id \\
        -c amplifyRepo=https://github.com/<owner>/<repo> -c customDomain=esg.tmi.tokaicom-mitra.co.id

Prerequisite (once per account, outside CloudFormation): a GitHub personal access token with the scopes `repo` and
`admin:repo_hook`, stored as the Secrets Manager secret `esg/amplify-github-token` (docs/DEPLOY_PLATFORM.md, section 1.5).
The Route 53 records for the domain are written by scripts/esg-dns.ps1 after the deploy: CloudFormation does not expose
the CloudFront target that the domain must point to.
"""

from aws_cdk import CfnOutput, SecretValue, Stack, Tags
from aws_cdk import aws_amplify as amplify
from constructs import Construct

TOKEN_SECRET = "esg/amplify-github-token"
# Single-page app: every path without a file extension is served by index.html (react-router / auth redirects)
SPA_SOURCE = r"</^[^.]+$|\.(?!(css|gif|ico|jpg|js|png|txt|svg|woff|woff2|ttf|map|json|webp)$)([^.]+$)/>"


class EsgFrontendStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, *, repository: str, branch: str, domain_name: str | None,
                 api_url: str, cognito_client_id: str, cognito_domain_url: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)
        Tags.of(self).add("Project", "ESG")

        app = amplify.CfnApp(
            self, "App", name="esg-intelligence", repository=repository, platform="WEB",
            access_token=SecretValue.secrets_manager(TOKEN_SECRET).unsafe_unwrap(),  # dynamic reference, never in the template text
            enable_branch_auto_deletion=False,
            custom_rules=[amplify.CfnApp.CustomRuleProperty(source=SPA_SOURCE, target="/index.html", status="200")],
            environment_variables=[
                amplify.CfnApp.EnvironmentVariableProperty(name="VITE_PLATFORM_API_URL", value=api_url),
                amplify.CfnApp.EnvironmentVariableProperty(name="VITE_COGNITO_DOMAIN", value=cognito_domain_url),
                amplify.CfnApp.EnvironmentVariableProperty(name="VITE_COGNITO_CLIENT_ID", value=cognito_client_id),
            ])  # build settings come from amplify.yml at the repository root
        br = amplify.CfnBranch(self, "Branch", app_id=app.attr_app_id, branch_name=branch, stage="PRODUCTION",
                               enable_auto_build=True)

        if domain_name:
            dom = amplify.CfnDomain(
                self, "Domain", app_id=app.attr_app_id, domain_name=domain_name, enable_auto_sub_domain=False,
                sub_domain_settings=[amplify.CfnDomain.SubDomainSettingProperty(branch_name=br.branch_name, prefix=""),
                                     amplify.CfnDomain.SubDomainSettingProperty(branch_name=br.branch_name, prefix="www")])
            dom.node.add_dependency(br)
            CfnOutput(self, "DomainName", value=domain_name, description="run scripts/esg-dns.ps1 after the deploy")

        CfnOutput(self, "AmplifyAppId", value=app.attr_app_id)
        CfnOutput(self, "AmplifyDefaultUrl", value=f"https://{branch}.{app.attr_default_domain}")
        CfnOutput(self, "AmplifyBranch", value=branch)
